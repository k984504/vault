"""
Ντετερμινιστικός αναλυτής (parser) παραπομπών σε νομοθετικές / κανονιστικές πράξεις.

Αναγνωρίζει στο ελληνικό κείμενο:
  - Ν., Ν.Δ., Α.Ν., Π.Δ. (αριθμητικά και «ημερομηνιακά» π.δ. π.χ. π.δ. 24.4.1985)
  - ΥΑ / ΚΥΑ (με ή χωρίς πρόθεμα Υπουργείου/Διεύθυνσης, π.χ. ΥΑ ΥΠΕΝ/ΔΑΟΚΑ/66006/2360/16.06.2023)
  - Εγκυκλίους, Γενικά έγγραφα e-ΕΦΚΑ, ΠΟΛ, αποφάσεις ΑΑΔΕ (Α.xxxx, Ε.xxxx, Ο.xxxx), ΡΑΕ, ΑΠΔΠΧ
  - Υγειονομικές Διατάξεις
  - Αποφάσεις ΣτΕ (με ανάπτυξη λιστών «146, 147, 148, 149/2025» και ευρών «146–149/2025»)
  - Κανονισμούς / Οδηγίες ΕΕ, αποφάσεις ΔΕΕ
  - Τεχνικά πρότυπα (ΕΛΟΤ, ΤΟΤΕΕ) -> κατηγορία ΠΡΟΤΥΠΟ_ΜΗ_ΝΟΜΟΤΕΛΕΙΑ
και στοιχεία ΦΕΚ (Α' 88/08.06.2026, Β' 3985/2023, Δ' 580/27.07.1999, ΑΑΠ ...).

Το module ΔΕΝ έχει εξωτερικές εξαρτήσεις, ώστε να ελέγχεται με unit tests.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Optional

# ---------------------------------------------------------------------------
# Βοηθητικά κανονικοποίησης
# ---------------------------------------------------------------------------

_APOSTROPHES = "'΄’`´ʹ"


def strip_accents(s: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn"
    )


def norm_upper(s: str) -> str:
    """Κεφαλαία χωρίς τόνους (ώστε 'οικ.' == 'ΟΙΚ.' και 'Ά' == 'Α')."""
    return strip_accents(s).upper()


def clean_text(s: str) -> str:
    s = s.replace(" ", " ").replace("‑", "-")
    for a in _APOSTROPHES:
        s = s.replace(a, "'")
    return re.sub(r"\s+", " ", s).strip()


def slug_token(s: str) -> str:
    """Ασφαλές τμήμα αναγνωριστικού: κεφαλαία Ελληνικά/Λατινικά/ψηφία και '_'."""
    s = norm_upper(s)
    s = re.sub(r"[^A-Z0-9Α-Ω]+", "_", s)
    return s.strip("_")


# ---------------------------------------------------------------------------
# Μοντέλο
# ---------------------------------------------------------------------------

CATEGORY_GR = "ΝΟΜΟΘΕΣΙΑ_ΕΛΛΗΝΙΚΗ"
CATEGORY_CIRC = "ΕΓΚΥΚΛΙΟΣ_ΕΓΓΡΑΦΟ"
CATEGORY_CASE = "ΝΟΜΟΛΟΓΙΑ"
CATEGORY_EU = "ΕΥΡΩΠΑΙΚΟ_ΔΙΚΑΙΟ"
CATEGORY_STD = "ΠΡΟΤΥΠΟ_ΜΗ_ΝΟΜΟΤΕΛΕΙΑ"

# Οικογένειες τύπων για αποδιπλασιασμό: στο κείμενο η ίδια πράξη εμφανίζεται
# άλλοτε ως «ΥΑ» και άλλοτε ως «ΚΥΑ» (π.χ. 189533/2011) -> ίδιο κλειδί.
_FAMILY = {"ΥΑ": "ΑΠΟΦ", "ΚΥΑ": "ΑΠΟΦ", "ΚΥΑ_ΑΑΔΕ": "ΑΑΔΕ", "ΑΠΟΦΑΣΗ_ΑΑΔΕ": "ΑΑΔΕ"}


@dataclass
class Fek:
    issue: str            # Α, Β, Γ, Δ, ΑΑΠ, ΥΟΔΔ
    number: int
    year: int
    date: Optional[str] = None  # dd.mm.yyyy

    def label(self) -> str:
        d = f"/{self.date}" if self.date else f"/{self.year}"
        return f"{self.issue}' {self.number}{d}"


@dataclass
class ActRef:
    act_type: str                 # Ν, ΝΔ, ΑΝ, ΠΔ, ΥΑ, ΚΥΑ, ΕΓΚΥΚΛΙΟΣ, ...
    category: str
    act_number: str               # όπως θα χρησιμοποιηθεί στην αναζήτηση
    act_year: Optional[int]
    act_date: Optional[str] = None
    protocol: Optional[str] = None  # πλήρης αριθμός πρωτοκόλλου (ΥΑ/ΚΥΑ/εγκύκλιοι)
    issuer: Optional[str] = None    # ΥΠΕΝ, e-ΕΦΚΑ, ΑΑΔΕ ...
    raw: str = ""
    fek: Optional[Fek] = None
    ada_code: Optional[str] = None
    span: tuple[int, int] = (0, 0)
    extra: dict = field(default_factory=dict)

    # -- αναγνωριστικά ------------------------------------------------------
    @property
    def canonical_id(self) -> str:
        if self.act_type in ("ΥΑ", "ΚΥΑ", "ΕΓΚΥΚΛΙΟΣ", "ΓΕΝ_ΕΓΓΡΑΦΟ", "ΥΔ") and self.protocol:
            return f"{self.act_type}_{slug_token(self.protocol)}_{self.act_year or 'ΧΩΡΙΣ_ΕΤΟΣ'}"
        num = slug_token(self.act_number)
        yr = str(self.act_year) if self.act_year else ""
        if yr and yr in num.split("_"):
            yr = ""  # π.χ. Οδηγία 2024/1275 ή π.δ. 24.4.1985: το έτος περιέχεται ήδη
        return "_".join(x for x in (self.act_type, num, yr) if x)

    @property
    def dedup_key(self) -> str:
        """Κλειδί αποδιπλασιασμού, ανεκτικό σε σύντομες/πλήρεις γραφές.

        Για αποφάσεις/εγκυκλίους κρατάμε μόνο τις αριθμητικές ακολουθίες >=3 ψηφίων
        του πρωτοκόλλου + έτος, ώστε «ΥΑ ΥΠΕΝ/ΔΑΟΚΑ/5852/111/20.01.2026» και
        «ΥΑ 5852/111/2026» να ταυτίζονται.
        """
        fam = _FAMILY.get(self.act_type, self.act_type)
        if self.protocol and self.act_type in ("ΥΑ", "ΚΥΑ", "ΕΓΚΥΚΛΙΟΣ", "ΓΕΝ_ΕΓΓΡΑΦΟ", "ΥΔ"):
            nums = [n for n in re.findall(r"\d+", self.protocol) if len(n) >= 3]
            if not nums:
                nums = re.findall(r"\d+", self.protocol)
            return f"{fam}|{'/'.join(nums)}|{self.act_year}"
        return f"{fam}|{norm_upper(self.act_number)}|{self.act_year}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("span", None)
        d["canonical_id"] = self.canonical_id
        d["dedup_key"] = self.dedup_key
        if self.fek:
            d["fek"] = asdict(self.fek)
        return d


# ---------------------------------------------------------------------------
# ΦΕΚ
# ---------------------------------------------------------------------------

_FEK_RE = re.compile(
    r"(?<![Α-Ωα-ωA-Za-z])(ΑΑΠ|ΥΟΔΔ|Α|Β|Γ|Δ)\s?'\s*(\d{1,5})\s*/\s*"
    r"(?:(\d{1,2})\.(\d{1,2})\.(\d{4})|(\d{4}))"
)

_EU_OJ_RE = re.compile(r"ΕΕ\s*L\s*(\d+)\s*/\s*([\d.]+)")
_ADA_RE = re.compile(r"ΑΔΑ\s*:?\s*([0-9Α-ΩA-Z]{6,}-[0-9Α-ΩA-Z]{2,})")


def find_feks(text: str) -> list[tuple[Fek, tuple[int, int]]]:
    text = clean_text(text)
    out = []
    for m in _FEK_RE.finditer(text):
        issue, number = m.group(1), int(m.group(2))
        if m.group(5):
            date = f"{int(m.group(3)):02d}.{int(m.group(4)):02d}.{m.group(5)}"
            year = int(m.group(5))
        else:
            date, year = None, int(m.group(6))
        out.append((Fek(issue, number, year, date), m.span()))
    return out


def find_ada(text: str) -> Optional[str]:
    m = _ADA_RE.search(clean_text(text))
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# Πράξεις
# ---------------------------------------------------------------------------

_YEAR = r"(1[89]\d{2}|20\d{2})"
_DATE = r"(\d{1,2})\.(\d{1,2})\.(\d{4})"

# Τερματιστές «σύντομου» πρωτοκόλλου μετά από ΥΑ/ΚΥΑ/Εγκύκλιο
_PROTO_STOP = re.compile(r"[,;«»·—]| – | - | και | όπως | με | \(|\)(?=\s|$)")


def _ymd(d: str, m: str, y: str) -> str:
    return f"{int(d):02d}.{int(m):02d}.{y}"


def _split_protocol(chunk: str) -> tuple[Optional[str], Optional[int], Optional[str]]:
    """Από «ΥΠΕΝ/ΔΑΟΚΑ/66006/2360/16.06.2023» -> ('ΥΠΕΝ/ΔΑΟΚΑ/66006/2360', 2023, '16.06.2023')."""
    chunk = chunk.strip().rstrip(".")
    # «86272 ΕΞ 2026», «Ο. 3027 ΕΞ 2026/18.06.2026»
    m = re.match(rf"^(.*?\d+)\s+ΕΞ\s+{_YEAR}(?:\s*/\s*{_DATE})?$", chunk)
    if m:
        date = _ymd(m.group(3), m.group(4), m.group(5)) if m.group(3) else None
        return f"{m.group(1)} ΕΞ", int(m.group(2)), date
    m = re.match(rf"^(.*?)\s*/\s*{_DATE}$", chunk)
    if m and m.group(1):
        return m.group(1), int(m.group(4)), _ymd(m.group(2), m.group(3), m.group(4))
    m = re.match(rf"^(.*?)\s*/\s*{_YEAR}$", chunk)
    if m and m.group(1):
        return m.group(1), int(m.group(2)), None
    return None, None, None


def _protocol_chunk(text: str, start: int) -> tuple[str, int]:
    """Επιστρέφει το τμήμα πρωτοκόλλου που αρχίζει στη θέση start (έως 90 χαρ.)."""
    tail = text[start : start + 90]
    m = _PROTO_STOP.search(tail)
    chunk = tail[: m.start()] if m else tail
    # Κόψε στο πρώτο κενό που ακολουθεί έτος/ημερομηνία (π.χ. «... /2023 «Έγκριση»»)
    m2 = re.search(rf"(?:/{_DATE}|/{_YEAR}|ΕΞ {_YEAR}(?:/{_DATE})?)(?=\s|$)", chunk)
    if m2:
        chunk = chunk[: m2.end()]
    return chunk.strip(), start + len(chunk)


_ISSUER_WORDS = ("ΥΠΕΝ", "e-ΕΦΚΑ", "ΑΑΔΕ", "ΤΕΕ", "ΥΠΑΝ", "ΡΑΕ", "ΑΠΔΠΧ")


def _decision_like(text: str, m: re.Match, act_type: str, category: str, prefix_issuer=None):
    start = m.end()
    chunk, end = _protocol_chunk(text, start)
    issuer = prefix_issuer
    # Πρόθεμα φορέα πριν από τον αριθμό (π.χ. «e-ΕΦΚΑ 38/2023», «ΑΑΔΕ Ο. 3027 ΕΞ 2026»)
    for w in _ISSUER_WORDS:
        if chunk.startswith(w + " "):
            issuer = w
            chunk = chunk[len(w) + 1 :]
            break
    chunk = re.sub(r"^(?:ΥΠ|οικ\.?)\s+", "", chunk)
    proto, year, date = _split_protocol(chunk)
    if not proto or not re.search(r"\d", proto):
        return None
    proto = re.sub(r"^οικ\.?\s*", "", proto).strip()
    return ActRef(
        act_type=act_type,
        category=category,
        act_number=proto,
        act_year=year,
        act_date=date,
        protocol=proto,
        issuer=issuer,
        raw=text[m.start() : end].strip(),
        span=(m.start(), end),
    )


def _expand_numbers(seq: str) -> list[int]:
    """'146, 147, 148, 149' -> [...], '146–149' -> [146..149], '1182 και 1183' -> [...]"""
    seq = seq.replace("–", "-").replace("—", "-")
    nums: list[int] = []
    for part in re.split(r"\s*(?:,|και|&)\s*", seq):
        part = part.strip()
        if not part:
            continue
        r = re.match(r"^(\d+)\s*-\s*(\d+)$", part)
        if r:
            a, b = int(r.group(1)), int(r.group(2))
            if 0 <= b - a <= 20:
                nums.extend(range(a, b + 1))
            else:
                nums.extend([a, b])
        elif part.isdigit():
            nums.append(int(part))
    return nums


def find_acts(text: str) -> list[ActRef]:
    """Εντοπίζει όλες τις πράξεις σε ένα κείμενο (κελί πίνακα ή παράγραφο)."""
    text = clean_text(text)
    found: list[ActRef] = []
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    def add(ref: Optional[ActRef]):
        if ref and free(*ref.span):
            found.append(ref)
            taken.append(ref.span)

    # --- ΣτΕ (πριν από τα υπόλοιπα, επειδή περιέχει λίστες αριθμών) -------
    for m in re.finditer(
        rf"ΣτΕ\s*(?:\(?Ολ\.?\)?\s*)?((?:\d+\s*(?:,|και|–|-|&)\s*)*\d+)\s*/\s*{_YEAR}", text
    ):
        plenary = "Ολ" in m.group(0)
        for n in _expand_numbers(m.group(1)):
            ref = ActRef("ΣΤΕ", CATEGORY_CASE, str(n), int(m.group(2)), raw=m.group(0),
                         span=m.span(), extra={"plenary": plenary})
            found.append(ref)
        taken.append(m.span())

    # --- ΔΕΕ ------------------------------------------------------------------
    for m in re.finditer(r"ΔΕΕ\s+(C-\d+/\d{2})", text):
        yy = int(m.group(1).split("/")[1])
        add(ActRef("ΔΕΕ", CATEGORY_CASE, m.group(1), 2000 + yy if yy < 50 else 1900 + yy,
                   raw=m.group(0), span=m.span()))

    # --- ΕΕ: Κανονισμοί / Οδηγίες (ΕΕ)/(ΕΚ) με πιθανή λίστα «X και Y» ---------
    for m in re.finditer(
        r"(?:Κατ' εξουσιοδότηση\s+)?(Κανονισμ(?:ός|οί|ού|ών)|Οδηγία|Οδηγίες|Απόφαση)\s*\((ΕΕ|ΕΚ|ΕΟΚ)\)\s*(?:αριθ\.\s*)?"
        r"(\d{1,4}/\d{1,4}(?:\s*(?:,|και)\s*\d{1,4}/\d{1,4})*)",
        text,
    ):
        kind = "ΚΑΝΟΝΙΣΜΟΣ_ΕΕ" if m.group(1).startswith("Κανονισμ") else (
            "ΟΔΗΓΙΑ_ΕΕ" if m.group(1).startswith("Οδηγ") else "ΑΠΟΦΑΣΗ_ΕΕ")
        delegated = m.group(0).startswith("Κατ'")
        if not free(*m.span()):
            continue
        for num in re.findall(r"\d{1,4}/\d{1,4}", m.group(3)):
            a, b = num.split("/")
            year = int(a) if len(a) == 4 and int(a) > 1950 else (int(b) if len(b) == 4 else None)
            found.append(ActRef(kind, CATEGORY_EU, num, year, issuer=m.group(2), raw=m.group(0),
                                span=m.span(), extra={"delegated": delegated}))
        taken.append(m.span())

    for m in re.finditer(r"Κατευθυντήριες γραμμές ΕΣΠΔ\s+(\d+)/(\d{4})", text):
        add(ActRef("ΚΑΤΕΥΘ_ΕΣΠΔ", CATEGORY_EU, m.group(1), int(m.group(2)), raw=m.group(0), span=m.span()))
    for m in re.finditer(r"C\((\d{4})\)\s*(\d+)", text):
        add(ActRef("ΠΡΑΞΗ_ΕΠΙΤΡΟΠΗΣ", CATEGORY_EU, f"C({m.group(1)}) {m.group(2)}", int(m.group(1)),
                   raw=m.group(0), span=m.span()))

    # --- Πρότυπα / τεχνικές οδηγίες (μη Νομοτέλεια) -------------------------
    for m in re.finditer(r"ΕΛΟΤ\s+(?:ΕΝ\s+)?(?:ISO\s+)?[\d\-]+(?:\s*και\s*-\d+)?", text):
        add(ActRef("ΠΡΟΤΥΠΟ", CATEGORY_STD, m.group(0).replace("ΕΛΟΤ", "").strip(), None,
                   raw=m.group(0), span=m.span()))
    for m in re.finditer(r"ΤΟΤΕΕ\s+([\d\-]+(?:/\d{4})?)", text):
        # Εντός παρένθεσης ΥΑ (π.χ. «ΥΑ ... (ΤΟΤΕΕ 20701-2/2017)») -> απλώς παραπομπή
        add(ActRef("ΠΡΟΤΥΠΟ", CATEGORY_STD, "ΤΟΤΕΕ " + m.group(1), None, raw=m.group(0), span=m.span()))

    # --- Νόμοι, ΝΔ, ΑΝ, ΠΔ ----------------------------------------------------
    patterns = [
        ("ΝΔ", rf"(?<![Α-Ωα-ωά-ώ])ν\.\s?δ\.\s*(\d+)\s*/\s*{_YEAR}"),
        ("ΑΝ", rf"(?<![Α-Ωα-ωά-ώ])α\.\s?ν\.\s*(\d+)\s*/\s*{_YEAR}"),
        ("Ν", rf"(?<![Α-Ωα-ωά-ώ.])[νΝ]\.\s*(\d{{1,4}})\s*/\s*{_YEAR}"),
    ]
    for act_type, pat in patterns:
        for m in re.finditer(pat, text):
            add(ActRef(act_type, CATEGORY_GR, m.group(1), int(m.group(2)), raw=m.group(0), span=m.span()))

    # π.δ. «ημερομηνιακά» (π.δ. 14.7.1999, π.δ. 24.4.1985, π.δ. 24/31.5.1985)
    for m in re.finditer(rf"(?<![Α-Ωα-ωά-ώ])π\.\s?δ\.\s*(\d{{1,2}})\s*/\s*{_DATE}", text):
        d, mo, y = m.group(1), m.group(3), m.group(4)
        add(ActRef("ΠΔ", CATEGORY_GR, f"{int(d)}.{int(mo)}.{y}", int(y), act_date=_ymd(d, mo, y),
                   raw=m.group(0), span=m.span(), extra={"date_style": True}))
    for m in re.finditer(rf"(?<![Α-Ωα-ωά-ώ])π\.\s?δ\.\s*{_DATE}", text):
        d, mo, y = m.group(1), m.group(2), m.group(3)
        add(ActRef("ΠΔ", CATEGORY_GR, f"{int(d)}.{int(mo)}.{y}", int(y), act_date=_ymd(d, mo, y),
                   raw=m.group(0), span=m.span(), extra={"date_style": True}))
    for m in re.finditer(rf"(?<![Α-Ωα-ωά-ώ])π\.\s?δ\.\s*(\d{{1,4}})\s*/\s*{_YEAR}", text):
        add(ActRef("ΠΔ", CATEGORY_GR, m.group(1), int(m.group(2)), raw=m.group(0), span=m.span()))

    # --- Αποφάσεις ΑΑΔΕ τύπου Α.1201/2026, Ε.2002/02.02.2026, Ο.3027 ΕΞ 2026, ΠΟΛ.1277/1994
    for m in re.finditer(
        rf"(?<![Α-Ωα-ωA-Za-z.])(ΠΟΛ|Α|Ε|Ο|Δ)\.\s?(\d{{4}})(?:\s*ΕΞ\s*{_YEAR})?\s*/\s*(?:{_DATE}|{_YEAR})",
        text,
    ):
        letter = m.group(1)
        date = _ymd(m.group(4), m.group(5), m.group(6)) if m.group(4) else None
        before = text[max(0, m.start() - 25) : m.start()]
        if letter == "ΠΟΛ":
            act_type, cat = "ΠΟΛ", CATEGORY_CIRC
        elif letter in ("Ε", "Ο"):
            act_type, cat = "ΕΓΚΥΚΛΙΟΣ_ΑΑΔΕ", CATEGORY_CIRC
        elif "ΚΥΑ" in before:
            act_type, cat = "ΚΥΑ_ΑΑΔΕ", CATEGORY_GR
        else:
            act_type, cat = "ΑΠΟΦΑΣΗ_ΑΑΔΕ", CATEGORY_GR
        # Το έτος σε μορφή Α.1201/2026 χωρίς ΕΞ -> group(7) ή date year
        if m.group(3):
            year = int(m.group(3))
        elif m.group(4):
            year = int(m.group(6))
        else:
            year = int(m.group(7))
        number = m.group(2) if letter == "ΠΟΛ" else f"{letter}.{m.group(2)}"
        add(ActRef(act_type, cat, number, year, act_date=date, issuer="ΑΑΔΕ",
                   raw=m.group(0), span=m.span()))

    # --- Αποφάσεις ΡΑΕ / ΑΠΔΠΧ, Οδηγίες ΑΠΔΠΧ -------------------------------
    for m in re.finditer(rf"(Απόφαση|Οδηγία)\s+(ΡΑΕ|ΡΑΑΕΥ|ΑΠΔΠΧ)\s+(\d+)\s*/\s*{_YEAR}", text):
        kind = "ΟΔΗΓΙΑ" if m.group(1) == "Οδηγία" else "ΑΠΟΦΑΣΗ"
        cat = CATEGORY_CASE if m.group(2) == "ΑΠΔΠΧ" and kind == "ΑΠΟΦΑΣΗ" else CATEGORY_GR
        add(ActRef(f"{kind}_{m.group(2)}", cat, m.group(3), int(m.group(4)), issuer=m.group(2),
                   raw=m.group(0), span=m.span()))
    for m in re.finditer(rf"(?<!Απόφαση )(?<!Οδηγία )(ΑΠΔΠΧ)\s+(\d+)\s*/\s*{_YEAR}", text):
        add(ActRef("ΑΠΟΦΑΣΗ_ΑΠΔΠΧ", CATEGORY_CASE, m.group(2), int(m.group(3)), issuer="ΑΠΔΠΧ",
                   raw=m.group(0), span=m.span()))

    # --- Εγκύκλιοι / Γενικά έγγραφα / Υγειονομικές διατάξεις / ΥΑ / ΚΥΑ ------
    decision_patterns = [
        (r"Γενικό έγγραφο\s+", "ΓΕΝ_ΕΓΓΡΑΦΟ", CATEGORY_CIRC),
        (r"[Εε]γκ[ύυ]κλιος\s+(?:ΤΕΕ\s+)?(?:αρ\.\s*πρωτ\.\s*)?", "ΕΓΚΥΚΛΙΟΣ", CATEGORY_CIRC),
        (r"(?:Υγειονομική Διάταξη|Υ\.Δ\.)\s+", "ΥΔ", CATEGORY_GR),
        (r"(?<![Α-Ωα-ω])ΚΥΑ\s+", "ΚΥΑ", CATEGORY_GR),
        (r"(?<![Α-Ωα-ωΚ])ΥΑ\s+", "ΥΑ", CATEGORY_GR),
    ]
    for pat, act_type, cat in decision_patterns:
        for m in re.finditer(pat, text):
            if not free(m.start(), m.end()):
                continue
            ref = _decision_like(text, m, act_type, cat)
            add(ref)

    # Σκέτα «e-ΕΦΚΑ 612126/2026» σε παραγράφους πηγών
    for m in re.finditer(rf"e-ΕΦΚΑ\s+(\d{{5,}})\s*/\s*{_YEAR}", text):
        add(ActRef("ΓΕΝ_ΕΓΓΡΑΦΟ", CATEGORY_CIRC, m.group(1), int(m.group(2)), protocol=m.group(1),
                   issuer="e-ΕΦΚΑ", raw=m.group(0), span=m.span()))

    # --- «Γυμνά» πρωτόκολλα αποφάσεων που ακολουθούνται από ΦΕΚ σε παρένθεση,
    #     π.χ. «αρχική Δ17α/04/5/ΦΝ429.1/13.01.2012 (Β' 42/2012)» (ΚΑΝΕΠΕ)
    for m in re.finditer(
        r"(?<![\w/])([0-9Α-Ωα-ωA-Za-z.]+(?:\([α-ω]\))?(?:/[0-9Α-Ωα-ωA-Za-z.]+){2,})\s*\((?=(?:ΑΑΠ|Α|Β|Δ)\s?')",
        text,
    ):
        a, b = m.span(1)
        if not free(a, b):
            continue
        proto, year, date = _split_protocol(m.group(1))
        if proto and year and re.search(r"\d{2,}", proto):
            add(ActRef("ΥΑ", CATEGORY_GR, proto, year, act_date=date, protocol=proto,
                       raw=m.group(1), span=(a, b), extra={"type_inferred": True}))

    # --- Σύνδεση ΦΕΚ που ακολουθεί αμέσως σε παρένθεση: «π.δ. 11/2025 (Δ' 194/15.04.2025)»
    for fek, (a, b) in find_feks(text):
        prev = [r for r in found if r.span[1] <= a and r.fek is None]
        if not prev:
            continue
        r = max(prev, key=lambda x: x.span[1])
        gap = text[r.span[1] : a]
        if len(gap) <= 12 and re.fullmatch(r"\s*(?:\(|,)?\s*(?:ΦΕΚ\s*)?", gap):
            r.fek = fek

    found.sort(key=lambda r: r.span[0])
    return found
