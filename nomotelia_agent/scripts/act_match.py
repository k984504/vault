"""
Ταυτοποίηση πράξης σε κείμενο (γραμμή αποτελέσματος, τίτλος ή αρχή εγγράφου).

Απαντά στο ερώτημα: «αυτό το κείμενο ΕΙΝΑΙ η πράξη ή απλώς την ΑΝΑΦΕΡΕΙ;»
  «Ν. 5306/2026 — Κώδικας ...»                      -> OWN
  «Εγκύκλιος 777/2026 — Εφαρμογή του ν. 5306/2026»  -> CITED
  «Ν. 5317/2026 — Τροποποίηση του ν. 5306/2026»     -> CITED (για τον ν. 5306/2026)

Σε κάθε αμφιβολία η απάντηση ΔΕΝ είναι OWN: η πράξη παραπέμπεται σε χειροκίνητη επιλογή.
Το module δεν έχει εξωτερικές εξαρτήσεις.
"""
from __future__ import annotations

import re

from act_parser import clean_text, norm_upper

OWN, CITED, NONE = "own", "cited", "none"

# Λατινικά ομοιόγραφα -> ελληνικά (π.χ. «A.1201» με λατινικό A)
_HOMOGLYPHS = str.maketrans("ABEZHIKMNOPTYX", "ΑΒΕΖΗΙΚΜΝΟΡΤΥΧ")

_DATE = r"\d{1,2}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{4}"
_FEK_RES = [
    # ΦΕΚ Α' 88/08.06.2026, ΦΕΚ 88/Α/08.06.2026, ΦΕΚ 88 Α'/2026
    re.compile(rf"ΦΕΚ\s*:?\s*(?:ΤΕΥΧΟΣ\s*)?(?:(?:ΑΑΠ|ΥΟΔΔ|[ΑΒΓΔ])\s*'?\s*)?(\d{{1,5}})"
               rf"(?:\s*/?\s*(?:ΑΑΠ|ΥΟΔΔ|[ΑΒΓΔ])(?![Α-Ω])\s*'?)?(?:\s*/\s*(?:{_DATE}|\d{{4}}))?"),
    # Α' 88/08.06.2026
    re.compile(rf"(?<![Α-Ω])(?:ΑΑΠ|ΥΟΔΔ|[ΑΒΓΔ])\s*'\s*(\d{{1,5}})\s*/\s*(?:{_DATE}|\d{{4}})"),
]

_TYPE_RES = {  # δηλώσεις είδους πράξης (ονομαστική ή συντομογραφία)
    "ΑΝ": r"(?<![Α-Ω.])Α\.\s?Ν\.|ΑΝΑΓΚΑΣΤΙΚΟΣ ΝΟΜΟΣ",
    "ΝΔ": r"(?<![Α-Ω.])Ν\.\s?Δ\.|(?<![Α-Ω.])ΝΔ(?![Α-Ω])|ΝΟΜΟΘΕΤΙΚΟ ΔΙΑΤΑΓΜΑ",
    "ΠΔ": r"(?<![Α-Ω.])Π\.\s?Δ\.|(?<![Α-Ω.])ΠΔ(?![Α-Ω])|ΠΡΟΕΔΡΙΚΟ ΔΙΑΤΑΓΜΑ",
    "Ν": r"(?<![Α-Ω.])(?<!Α\. )Ν\.(?!\s?Δ\.)|(?<![Α-Ω.])Ν(?=\s*\d)|(?<!ΑΝΑΓΚΑΣΤΙΚΟΣ )ΝΟΜΟΣ(?![Α-Ω])",
    "ΑΠΟΦ": r"ΑΠΟΦΑΣΗ(?!Σ)|(?<![Α-Ω.])(?:Κ\.?)?Υ\.?Α\.?(?![Α-Ω])|ΥΓΕΙΟΝΟΜΙΚΗ ΔΙΑΤΑΞΗ|(?<![Α-Ω.])Υ\.Δ\.",
    "ΕΓΚ": r"ΕΓΚΥΚΛΙΟΣ|ΕΓΓΡΑΦΟ(?!Υ)|(?<![Α-Ω])ΠΟΛ(?![Α-Ω])",
    "ΚΑΝ": r"ΚΑΝΟΝΙΣΜΟΣ(?=[^Α-Ω]*(?:\((?:ΕΕ|ΕΚ|ΕΟΚ)|\d))",
    "ΟΔΗΓ": r"ΟΔΗΓΙΑ(?![Α-Ω])",
    "ΝΟΜΟΛ": r"(?<![Α-Ω])ΣΤΕ(?![Α-Ω])|ΣΥΜΒΟΥΛΙΟ ΤΗΣ ΕΠΙΚΡΑΤΕΙΑΣ|(?<![Α-Ω])ΔΕΕ(?![Α-Ω])|ΔΙΚΑΣΤΗΡΙΟ",
}
_TYPE_RES = {k: re.compile(v) for k, v in _TYPE_RES.items()}

_COMPATIBLE = {
    "Ν": {"Ν"}, "ΝΔ": {"ΝΔ"}, "ΑΝ": {"ΑΝ"}, "ΠΔ": {"ΠΔ"},
    "ΥΑ": {"ΑΠΟΦ"}, "ΚΥΑ": {"ΑΠΟΦ"}, "ΥΔ": {"ΑΠΟΦ"},
    "ΑΠΟΦΑΣΗ_ΑΑΔΕ": {"ΑΠΟΦ"}, "ΚΥΑ_ΑΑΔΕ": {"ΑΠΟΦ"}, "ΑΠΟΦΑΣΗ_ΡΑΕ": {"ΑΠΟΦ"}, "ΑΠΟΦΑΣΗ_ΑΠΔΠΧ": {"ΑΠΟΦ"},
    "ΕΓΚΥΚΛΙΟΣ": {"ΕΓΚ"}, "ΕΓΚΥΚΛΙΟΣ_ΑΑΔΕ": {"ΕΓΚ"}, "ΠΟΛ": {"ΕΓΚ"}, "ΓΕΝ_ΕΓΓΡΑΦΟ": {"ΕΓΚ"},
    "ΣΤΕ": {"ΝΟΜΟΛ", "ΑΠΟΦ"}, "ΔΕΕ": {"ΝΟΜΟΛ", "ΑΠΟΦ"},
    "ΚΑΝΟΝΙΣΜΟΣ_ΕΕ": {"ΚΑΝ"}, "ΟΔΗΓΙΑ_ΕΕ": {"ΟΔΗΓ"}, "ΟΔΗΓΙΑ_ΑΠΔΠΧ": {"ΟΔΗΓ"}, "ΑΠΟΦΑΣΗ_ΕΕ": {"ΑΠΟΦ"},
}

# Εκφράσεις που, πριν από τον αριθμό, δείχνουν παραπομπή και όχι την ίδια την πράξη
_CITATION = re.compile(
    r"ΤΡΟΠΟΠΟΙ|ΕΦΑΡΜΟΓ|ΔΙΟΡΘΩΣ|ΣΥΜΠΛΗΡΩΣ|ΚΑΤΑΡΓ|ΕΡΜΗΝΕΙ|ΔΙΕΥΚΡΙΝ|ΟΔΗΓΙΕΣ|ΕΞΟΥΣΙΟΔΟΤ|ΣΥΜΦΩΝΑ ΜΕ"
    r"|ΑΡΘΡ|ΝΟΜΟΥ(?![Α-Ω])|ΔΙΑΤΑΓΜΑΤΟΣ|ΑΠΟΦΑΣΗΣ|ΚΑΝΟΝΙΣΜΟΥ(?=[^Α-Ω]*\()|ΟΔΗΓΙΑΣ|ΕΓΚΥΚΛΙΟΥ"
    r"|(?<![Α-Ω])(?:ΤΟΥ|ΤΟΝ|ΣΤΟΝ?|ΤΟ|ΤΗΣ|ΤΗΝ|ΣΤΗΝ?|ΤΩΝ)\s+(?:Ν|Α\.?\s?Ν|Ν\.?\s?Δ|Π\.?\s?Δ|Κ?\.?Υ\.?\s?Α|ΣΤΕ)\.?\s*$"
)


def normalize(text: str) -> str:
    return norm_upper(clean_text(text or "")).translate(_HOMOGLYPHS)


def _mask(u: str, rx: re.Pattern) -> str:
    return rx.sub(lambda m: " " * len(m.group(0)), u)


def fek_status(act: dict, u: str) -> str:
    """match / conflict / absent για το ΦΕΚ της πράξης στο κανονικοποιημένο κείμενο."""
    f = act.get("fek")
    found = [(int(m.group(1)), m.group(0)) for rx in _FEK_RES for m in rx.finditer(u)]
    if not f or not found:
        return "absent"
    year = str(f["year"])
    for number, raw in found:
        if number == int(f["number"]) and (year in raw or not re.search(r"\d{4}\s*$", raw)):
            return "match"
    return "conflict"


def _number_regexes(act: dict) -> list[str]:
    """Εναλλακτικές γραφές του αριθμού, από την αυστηρότερη στην ανεκτικότερη."""
    num = normalize(str(act["act_number"]))
    t = act["act_type"]
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", num)
    if m:  # «ημερομηνιακά» π.δ.: 24.5.1985, 24/31.5.1985, 24.4/3.5.1985
        d, mo, y = (int(x) for x in m.groups())
        s = r"\s*[./-]\s*"
        return [rf"(?<!\d)0?{d}(?:\s*/\s*\d{{1,2}})?{s}0?{mo}{s}{y}(?!\d)",
                rf"(?<!\d)0?{d}\s*\.\s*0?{mo}\s*/\s*\d{{1,2}}\s*\.\s*\d{{1,2}}\s*\.\s*{y}(?!\d)"]
    m = re.fullmatch(r"([ΑΕΟΔ])\.(\d{4})", num)
    if m:  # ΑΑΔΕ: το γράμμα είναι μέρος του αριθμού (Α.1201 ≠ Ε.1201)
        return [rf"(?<![Α-Ω]){m.group(1)}\s?\.?\s?{m.group(2)}(?!\d)"]
    groups = re.findall(r"\d+", num)
    if not groups:
        return []
    if act.get("protocol") or t in ("ΥΑ", "ΚΥΑ", "ΥΔ", "ΕΓΚΥΚΛΙΟΣ", "ΓΕΝ_ΕΓΓΡΑΦΟ", "ΔΕΕ", "ΠΡΑΞΗ_ΕΠΙΤΡΟΠΗΣ"):
        variants = [groups]
        long_ = [g for g in groups if len(g) >= 4]
        if long_ and long_ != groups:  # χωρίς πρόθεμα υπηρεσίας: Δ3/Α/11346 -> 11346
            variants.append(long_)
        return [r"(?<!\d)(?<!\d/)" + r"[^0-9«»;]{1,12}".join(map(re.escape, v)) + r"(?!\d)" for v in variants]
    return [r"(?<![\d/])" + r"\s*/\s*".join(map(re.escape, groups)) + r"(?!\d)(?!/\d{1,3}(?!\d|\s*[./-]))"]


def _year_ok(act: dict, u: str, end: int) -> bool:
    year = act.get("act_year")
    if not year or str(year) in str(act["act_number"]) or act["act_type"] == "ΔΕΕ":
        return True
    tail = u[end:]
    if re.match(rf"\s*(?:ΕΞ\s*)?[/-]?\s*(?:\d{{1,2}}\s*[./-]\s*\d{{1,2}}\s*[./-]\s*)?{year}(?!\d)", tail):
        return True
    if re.match(r"\s*(?:ΕΞ\s*)?/\s*\d", tail):  # ακολουθεί άλλο έτος ή άλλο πρωτόκολλο
        return False
    return bool(re.search(rf"(?<!\d){year}(?!\d)", u))  # στήλες πίνακα: «Νόμος | 5306 | 2026»


def _occurrences(act: dict, u: str) -> list[tuple[int, int]]:
    masked = u
    for rx in _FEK_RES:  # ο αριθμός ΦΕΚ δεν είναι αριθμός πράξης
        masked = _mask(masked, rx)
    for rx in _number_regexes(act):
        hits = [m.span() for m in re.finditer(rx, masked) if _year_ok(act, u, m.end())]
        if hits:
            return hits
    return []


def identify(act: dict, text: str) -> str:
    """OWN αν το κείμενο αφορά την ίδια την πράξη, CITED αν απλώς την αναφέρει, αλλιώς NONE."""
    u = normalize(text)
    fek = fek_status(act, u)
    if act["act_type"] == "ΑΓΝΩΣΤΟΣ_ΤΥΠΟΣ":  # γνωστό μόνο το ΦΕΚ: ποτέ αυτόματη ταυτοποίηση
        return CITED if fek == "match" else NONE
    hits = _occurrences(act, u)
    if not hits:
        return NONE
    prefix = u[: hits[0][0]]
    for rx in _FEK_RES:
        prefix = _mask(prefix, rx)
    prefix = _mask(prefix, re.compile(_DATE))
    if _CITATION.search(prefix) or re.search(r"\d\s*/\s*\d", prefix):
        return CITED
    types = {k for k, rx in _TYPE_RES.items() if rx.search(u[: hits[0][1]])
             and any(m.start() < hits[0][0] for m in rx.finditer(u[: hits[0][1]]))}
    allowed = _COMPATIBLE.get(act["act_type"])
    if allowed is not None and types - allowed:
        return CITED
    if fek == "conflict":  # ίδιος αριθμός/έτος, άλλο ΦΕΚ: πιθανόν άλλη πράξη
        return CITED
    groups = re.findall(r"\d+", str(act["act_number"]))
    distinctive = bool(act.get("protocol")) and (len(groups) >= 2 or len(groups[0]) >= 5)
    letter_number = act["act_type"] in ("ΑΠΟΦΑΣΗ_ΑΑΔΕ", "ΚΥΑ_ΑΑΔΕ", "ΕΓΚΥΚΛΙΟΣ_ΑΑΔΕ")
    if types or fek == "match" or distinctive or letter_number or allowed is None:
        return OWN
    return NONE  # σκέτος αριθμός/έτος χωρίς είδος ή ΦΕΚ: δεν αρκεί (ν. 41/2018 ≠ π.δ. 41/2018)
