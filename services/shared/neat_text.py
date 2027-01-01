"""The words of imported files in one style on every page: "TEST", "test" and "Test" all read "Test". Only how they are shown: what is
saved, and what an export gives, stays as the file has it. Codes, serial numbers, models and abbreviations are never changed."""
import re
import unicodedata
from functools import lru_cache

_SMALL = {"of", "the", "and", "or", "to", "in", "on", "by", "for", "per", "with", "from", "at", "as", "is", "a", "an"}
# Short words that are words; any other of up to three capital letters is an abbreviation (CPU, LCD, HP, GC).
_WORDS = {"new", "old", "lab", "com", "no", "nos", "set", "red", "fan", "bag", "box", "pen", "pad", "tag", "key", "car", "air", "day", "end", "use", "not",
          "for", "is", "are", "has", "was", "be", "can", "out", "off", "low", "top", "big", "all", "one", "two", "six", "ten", "gas", "oil", "ink", "tin",
          "de", "la", "del", "san", "sta", "sto", "st", "mr", "mrs", "ms", "dr", "jr", "sr", "ma", "rm", "ok", "yes", "and", "pcs", "pc/s", "qty", "bed", "cup", "mop",
          "bldg", "dept", "govt", "mfg", "kybd", "mdse"} | _SMALL
_CAPITALS = {"ccsfp", "cctv", "hdmi", "mooe", "rfid", "imei", "ppmp", "ssid", "bios", "asus", "sata", "nvme", "qled", "oled", "voip", "dslr", "vram", "wlan", "viii",
             "bsit", "bscs", "bsed", "beed", "ched", "tesda", "nvidia", "uefi", "cmos", "rohs"}
_TECH = {"cpu", "avr", "ups", "lcd", "led", "ssd", "hdd", "ram", "usb", "hp", "lg", "aoc", "tv", "pc", "dvd", "vga", "lan", "ict", "mis", "apc"}  # also when written small
_OWN = {"deped": "DepEd", "imac": "iMac", "macbook": "MacBook", "ipad": "iPad", "iphone": "iPhone", "wifi": "WiFi", "benq": "BenQ", "viewsonic": "ViewSonic",
        "displayport": "DisplayPort", "playstation": "PlayStation", "powerpoint": "PowerPoint"}
_PEOPLE = {"accountableperson", "accountableofficer", "assignedto", "enduser", "custodian", "nameofaccountableofficer", "accountable", "assignee", "issuedto",
           "personaccountable", "personresponsible", "propertycustodian", "user", "accountablepersonnel", "receivedby", "deliveredby", "issuedby", "requestedby", "approvedby", "preparedby",
           "checkedby", "notedby", "inspectedby", "certifiedby", "representative"}
_CODE_COLUMN = re.compile(r"serial|barcode|(property|prop|inventory|item|asset|tag|sticker|par|ics|stock)_?(no|num|number|code|id|tag)$|^(old|new|code)$|model(no|num|number)?$|(no|num|number)$")
_LABELS = {"brand", "color", "colour", "model", "serial", "processor", "monitor", "keyboard", "mouse", "memory", "storage", "type", "size"}


def _fancy(text):
    """Letters of a decorated alphabet (𝐓𝐄𝐒𝐓, ＴＥＳＴ) as plain ones."""
    return "".join(unicodedata.normalize("NFKC", ch) if 0x1D400 <= ord(ch) <= 0x1D7FF or 0xFF01 <= ord(ch) <= 0xFF5E else ch for ch in text)


def _capital(word):
    return word[:1].upper() + word[1:].lower()


def _word(word, first, person, all_small, sentence):
    low = word.lower()
    if low in _OWN and not person:
        return _OWN[low]
    if len(word) > 1 and (word.isupper() or word[0].islower() and word[1:].isupper()):
        if person:
            return word.upper() if low in ("ii", "iii", "iv") else _capital(word)
        if low in _CAPITALS or low not in _WORDS and (len(word) <= 3 or not re.search(r"[aeiouy]", low)):
            return word.upper()
        return low if low in _SMALL and not first else _capital(word)
    if word.islower() and all_small:
        if person:
            return word.upper() if low in ("ii", "iii", "iv") else _capital(word)
        if low in _CAPITALS or low in _TECH:
            return word.upper()
        return word if not first and (sentence or low in _SMALL) else _capital(word)
    return word


@lru_cache(maxsize=20000)
def _neat(text, person):
    text = _fancy(text)
    all_small = text == text.lower()
    sentence = all_small and len(text.split()) > 5
    out, code, first = [], False, True
    pieces = re.split(r"([\s/(),;:]+)", text)
    for at, piece in enumerate(pieces):
        if at % 2:  # what is between the words
            out.append("\n".join(re.sub(r"[^\S\n]+", " ", part) for part in piece.split("\n")))
            first = first or "(" in piece
            continue
        plain = re.sub(r"[^a-z0-9]", "", piece.lower())
        if not plain:
            out.append(piece)
            continue
        slashed = pieces[at + 1].startswith("/") if at + 1 < len(pieces) else False
        if piece in ("W", "w") and slashed:
            out.append("w")  # W/ is "with"
        elif re.search(r"\d|@|^www\.", piece) or code and plain not in _LABELS | {"no", "number", "num", "n"}:
            out.append(piece)  # a code, a size, or what stands after "Serial No."
            code = False
        else:
            out.append(re.sub(r"[^\W\d_]+(?:['’][^\W\d_]+)*", lambda m, f=first: _word(m[0], f and m.start() == 0 or m.start() > 0, person, all_small, sentence), piece))
            code = not person and (plain in ("serial", "model", "sn") or plain == "s" and slashed or code and plain in ("no", "number", "num", "n"))
        first = False
    return "".join(out).strip()


GOOD_CONDITION, GOOD_SHORT = "Good Condition", ("gc", "g.c.", "g.c")


def good_condition(value):
    """A condition as it is called everywhere: GC, as many files write it, is Good Condition."""
    return GOOD_CONDITION if isinstance(value, str) and value.strip().lower() in GOOD_SHORT else value


def of_column(column):
    """neat() for the values of one column."""
    return lambda value: neat(value, column)


def neat(value, column=""):
    """A value of an imported file as the pages show it. column: the name (or key) of its column, which tells people and codes."""
    if not isinstance(value, str) or not value.strip():
        return value
    name = re.sub(r"[^a-z0-9]+", "", str(column or "").lower().replace("#", "no"))
    if _CODE_COLUMN.search(name):
        return value
    if "condition" in name or name == "status":
        value = good_condition(value)
    if name in ("unit", "units", "uom", "unitofmeasure", "unitofissue"):
        return _capital(value.strip())
    return _neat(value, name in _PEOPLE or "accountable" in name)
