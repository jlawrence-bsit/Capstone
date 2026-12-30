"""Whether a description that does not say "printer" still names one: "EPSON L3210", "HP LaserJet Pro M404dn", "BROTHER DCP-T420W".

The brand alone is not enough by itself: Epson also makes projectors and scanners, Canon cameras, HP computers. So a model of a
printer decides (is_model), or a description that starts with a brand that is mostly printers and names nothing else (is_brand).
What only belongs to a printer (ink, toner, a cable, a table) is not one."""
import re

_ANY = re.compile("|".join((
    # families of models, whatever the brand
    r"\beco ?tank\b", r"laser ?jet", r"desk ?jet", r"design ?jet", r"office ?jet", r"\bpage ?wide\b", r"\bpixma\b", r"\bmaxify\b",
    r"\bimage ?(?:class|runner|press|prograf)\b", r"\bi-?sensys\b", r"\bsmart ?tank\b", r"\bink ?tank\b", r"\blaser mfp\b", r"\becosys\b",
    r"\btask ?alfa\b", r"\bwork ?centre\b", r"\bversalink\b", r"\baltalink\b", r"\bdocu(?:print|centre)\b", r"\bapeos", r"\bbizhub\b",
    r"\baficio\b", r"\bdot[- ]matrix\b",
    r"\bprint\w*\W+(?:and )?(?:scan|cop[iy]|fax)", r"\b(?:scan|cop[iy])\w*\W+(?:and )?(?:(?:scan|cop[iy])\w*\W+(?:and )?)?print",
    # models of one brand
    r"\bepson\b.{0,40}?\b(?:stylus|work ?force|sure ?color|(?:lq|lx|fx|wf|et|xp|l|m|c)[- ]?\d{3,5}[a-z]{0,3}|tm[- ]?[a-z]\d{2,3}[a-z]*)\b",
    r"\bl(?:3[12]\d\d|4[12]\d0|5[12]90|6[12]\d0|1110|12[15]0|1300|1800|8050|18050)\b",  # Epson, also without its name
    r"\bcanon\b.{0,40}?\b(?:mg|mp|mx|mf|lbp|ts|tr|ip|ix|ira?|g|e)[- ]?c?\d{2,5}[a-z]{0,3}\b",
    r"\b(?:mfc|dcp|hl)-?[a-z]?\d{3,4}[a-z]{0,3}\b",  # Brother
    r"\b(?:hp|hewlett[- ]packard)\b.{0,30}?\b(?:cp\d{4}|p[12]\d{3}|m\d{3})(?:dn|dw|fdw|fdn|fnw|nw|w|n|a|d)?\b",
    r"\bsamsung\b.{0,30}?\b(?:ml|scx|clp|clx|sl)-[a-z]?\d{3,4}[a-z]{0,3}\b",
    r"\bsharp\b.{0,30}?\b(?:mx|ar|bp)-[a-z]?\d{2,4}[a-z]{0,3}\b",
)))
_BRAND = re.compile(r"\W*(?:\d+\W+)?(?:units?\W+)?(?:brand\W+)?"
                    r"(?:epson|canon|brother|kyocera|ricoh|(?:fuji ?)?xerox|lexmark|konica|minolta|pantum|oki|riso)\b")
_OTHER = re.compile(r"projector|lumens|\bpower ?lite\b|\be[bh]-?[a-z]*\d|\bemp-?\d|camera|camcorder|\bpower ?shot\b|\beos\b|\blens\b|\blide\b"
                    r"|\bperfection\b|\bds-?\d{2,}|calculator|\bwatch\b|sewing|typewriter|binocular")
_SUPPLY = (r"(?:toners?|cartridges?|ribbons?|drums?|inks?(?![- ]?(?:tank|jet))|bottles?|refills?|cables?|cords?|adapt[eo]rs?|chargers?"
           r"|batter(?:y|ies)|bags?|tripods?|lamps?|tables?|stands?|cabinets?|papers?|films?|supplies|accessories|parts?)")
_BEFORE, _RIGHT_AFTER = re.compile(rf"\b(?:{_SUPPLY}|for)\b"), re.compile(rf"(?:\W+\w+)?\W+{_SUPPLY}\b")
_ANYWHERE = re.compile(rf"\b{_SUPPLY}\b|scanner|software|label")
_EXTRAS = re.compile(r"\bw/|\bwith\b|\bincl|\bfree\b")  # what comes with it is not what it is
_SERIAL = re.compile(r"\b(?:serial|s/n)\W*(?:no\b|number\b)?\W*\S*")  # letters and digits that say nothing


def _clean(description):
    return re.sub(r"\s+", " ", _SERIAL.sub(" ", (description or "").lower())).strip()


def is_model(description):
    text = _clean(description)
    if _OTHER.search(text):
        return False
    return any(not _BEFORE.search(text[:found.start()]) and not _RIGHT_AFTER.match(_EXTRAS.split(text[found.end():])[0])
               for found in _ANY.finditer(text))


def is_brand(description):
    text = _clean(description)
    return bool(_BRAND.match(text)) and not _OTHER.search(text) and not _ANYWHERE.search(_EXTRAS.split(text)[0])


def is_supply(description):
    """Whether a description starts as something for a printer: "Ink, black", "USB cable"."""
    return bool(_RIGHT_AFTER.match(" " + _clean(description)))
