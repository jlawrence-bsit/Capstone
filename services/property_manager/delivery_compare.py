"""Delivery and Acquisition: comparing the Delivered Items List with the Expected Items List.

Descriptions and units are standardised first (case, spacing, punctuation, abbreviations, pc / pcs / pc(s) / piece),
so the same item written two ways is still the same item. Each delivered row is then paired with at most one expected
item: by item number and description together, the closest pairs first; a pair the officer chose by hand ("Match to")
always stands. What is left over is not guessed at:

  MATCH      the item and its quantity are as expected
  SHORT      fewer than still expected                  -> Incomplete Delivery
  OVER       more than still expected                   -> Excess Delivery
  DIFFERENT  paired with an item, but the description or unit differs  -> Item Discrepancy
  EXCESS     a delivered row with no expected item      -> Excess Delivery
  MISSING    an expected item not on the delivered list -> Incomplete Delivery

Quantities are compared with what is still expected (the quantity less what earlier acquisitions received). Nothing is
saved here.
"""

import re
from difflib import SequenceMatcher

from services.property_manager.delivery_reading import plain, unit_key

PAIR_AT = 0.55  # the least similarity for two rows to be taken as the same item
SAME_AT = 0.86  # from here the descriptions are taken as the same, written differently
_ABBREVIATIONS = {
    "w/": "with ", "w/o": "without ", "&": " and ", "blk": "black", "wht": "white", "lng": "long", "sht": "short",
    "pcs": "pc", "pc(s)": "pc", "approx": "approximately", "asst": "assorted", "ltr": "liter", "med": "medium",
    "lg": "large", "sm": "small", "hd": "heavy duty", "no": "number",
}
_STOP = {"the", "a", "an", "of", "and", "with", "for", "color", "colour", "size", "quality", "brand", "type"}
_RESULTS = {
    "MATCH": "Complete", "SHORT": "Incomplete", "OVER": "Excess", "DIFFERENT": "Item discrepancy",
    "EXCESS": "Not expected", "MISSING": "Not delivered",
}
FINDINGS = {"INCOMPLETE": "Incomplete Delivery", "EXCESS": "Excess Delivery", "DIFFERENT": "Item Discrepancy"}


def standard(text):
    """The description in one standard form: lower case, abbreviations spelled out, no punctuation or extra spaces."""
    words = []
    for word in str(text or "").lower().replace("(", " (").split():
        word = _ABBREVIATIONS.get(word, _ABBREVIATIONS.get(word.strip(".,;:"), word))
        words.append(word)
    text = " ".join(words)
    text = re.sub(r"(\d)\s*(mm|cm|ml|kg|g|l|m|in|ft)\b", r"\1\2", text)  # 70 ml -> 70ml
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _tokens(text):
    return {w for w in standard(text).split() if w not in _STOP and len(w) > 1 or w.isdigit()}


def similarity(a, b):
    """0..1: how alike two descriptions are, by their characters and by their words."""
    first, second = standard(a), standard(b)
    if not first or not second:
        return 0.0
    if first == second:
        return 1.0
    ratio = SequenceMatcher(None, first, second).ratio()
    ta, tb = _tokens(a), _tokens(b)
    words = len(ta & tb) / max(1, min(len(ta), len(tb))) if ta and tb else 0.0
    contains = 0.9 if (first in second or second in first) and min(len(first), len(second)) >= 6 else 0.0
    return max(ratio, 0.5 * ratio + 0.5 * words, contains)


def same_unit(a, b):
    if not a or not b:
        return True  # one list does not give the unit: not a difference
    return (unit_key(a) or plain(a)) == (unit_key(b) or plain(b))


def compare(expected, delivered, manual=None):
    """expected: [{id, no, description, quantity, unit, outstanding}]; delivered: [{no, description, quantity, unit}]
    in their order. manual: {delivered index: expected id, or 0 for "not on the expected list"}.

    Returns {"rows": [...], "summary": {...}, "result": COMPLETE | DISCREPANCY, "findings": [...]}; each row has the
    delivered index (or None for MISSING), the expected item (or None), status, label, score and note."""
    manual = manual or {}
    by_id = {e["id"]: e for e in expected}
    pairs, taken = {}, set()
    for index, chosen in manual.items():
        if index < len(delivered) and (chosen == 0 or (chosen in by_id and chosen not in taken)):
            pairs[index] = chosen or None
            if chosen:
                taken.add(chosen)
    candidates = []
    for index, row in enumerate(delivered):
        if index in pairs:
            continue
        for item in expected:
            if item["id"] in taken:
                continue
            score = similarity(row["description"], item["description"])
            if row.get("no") and item.get("no") and plain(row["no"]) == plain(item["no"]):
                score = min(1.0, score + 0.15) if score >= 0.35 else score
            if score >= PAIR_AT:
                candidates.append((score, -index, item["id"], index))
    for score, _, item_id, index in sorted(candidates, reverse=True):
        if index not in pairs and item_id not in taken:
            pairs[index] = item_id
            taken.add(item_id)

    rows = []
    for index, row in enumerate(delivered):
        item = by_id.get(pairs.get(index))
        quantity = row.get("quantity") or 0
        if item is None:
            rows.append(_row(index, row, None, "EXCESS", 0.0, f"Not on the expected list ({quantity} delivered)."))
            continue
        score = similarity(row["description"], item["description"])
        outstanding = item["outstanding"]
        worded = score < SAME_AT and index not in manual  # a pair chosen by hand is the same item, however written
        if worded or not same_unit(row.get("unit"), item.get("unit")):
            differs = []
            if worded:
                differs.append("the description differs")
            if not same_unit(row.get("unit"), item.get("unit")):
                differs.append(f"the unit is {row.get('unit')} instead of {item.get('unit')}")
            status, note = "DIFFERENT", (" and ".join(differs)).capitalize() + "."
        elif quantity < outstanding:
            status, note = "SHORT", f"{outstanding - quantity} short of the {outstanding} expected."
        elif quantity > outstanding:
            status, note = "OVER", f"{quantity - outstanding} more than the {outstanding} expected."
        else:
            status, note = "MATCH", ""
        rows.append(_row(index, row, item, status, score, note))
    for item in expected:
        if item["id"] not in taken and item["outstanding"] > 0:
            rows.append(_row(None, None, item, "MISSING", 0.0, f"{item['outstanding']} expected, none delivered."))
    return _summary(rows, expected)


def _row(index, row, item, status, score, note):
    return {"index": index, "delivered": row, "expected": item, "status": status, "label": _RESULTS[status],
            "score": round(score, 2), "note": note}


def _summary(rows, expected):
    count = {status: sum(r["status"] == status for r in rows) for status in _RESULTS}
    outstanding = sum(e["outstanding"] for e in expected)
    accounted = sum(min(r["delivered"].get("quantity") or 0, r["expected"]["outstanding"]) for r in rows
                    if r["expected"] and r["delivered"] and r["status"] != "DIFFERENT")
    findings = []
    if count["SHORT"] or count["MISSING"]:
        findings.append("INCOMPLETE")
    if count["OVER"] or count["EXCESS"]:
        findings.append("EXCESS")
    if count["DIFFERENT"]:
        findings.append("DIFFERENT")
    summary = {
        "expected_items": len(expected), "delivered_rows": sum(r["delivered"] is not None for r in rows),
        "matched": count["MATCH"], "short": count["SHORT"], "over": count["OVER"], "different": count["DIFFERENT"],
        "not_expected": count["EXCESS"], "missing": count["MISSING"], "outstanding": outstanding,
        "accounted": accounted, "percent": round(100 * accounted / outstanding) if outstanding else 100,
    }
    return {"rows": rows, "summary": summary, "result": "DISCREPANCY" if findings else "COMPLETE",
            "findings": findings, "finding_labels": [FINDINGS[f] for f in findings]}
