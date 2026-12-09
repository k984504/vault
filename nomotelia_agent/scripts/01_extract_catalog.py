"""
Στάδιο 1 — Εξαγωγή, διάσπαση, αποδιπλασιασμός και κατηγοριοποίηση πράξεων από το .docx.

Ροή:
  1. Ανάγνωση παραγράφων και πινάκων με τη σειρά εμφάνισης, ώστε κάθε εγγραφή να
     συνδέεται με την ενότητα (Α.2, Γ.3, ΙΔ.1 ...) στην οποία ανήκει.
  2. Ντετερμινιστική ανάλυση (act_parser) κάθε κελιού «Πράξη» και του κελιού «ΦΕΚ»:
     διάσπαση σύνθετων κελιών, ανάπτυξη ΣτΕ 146–149/2025, σύζευξη πράξης–ΦΕΚ.
  3. Αποδιπλασιασμός με ανεκτικό κλειδί (π.χ. «ΥΑ ΥΠΕΝ/ΔΑΟΚΑ/5852/111/20.01.2026» ==
     «ΥΑ 5852/111/2026»), συγκέντρωση όλων των ενοτήτων όπου εμφανίζεται κάθε πράξη.
  4. (Προαιρετικά, --llm) Gemini Structured Outputs ΜΟΝΟ για τις γραμμές που ο
     parser δεν μπόρεσε να αναλύσει (needs_review). Χωρίς --llm δεν απαιτείται API key.

Έξοδοι:
  data/catalog_raw.json         ωμές γραμμές/παράγραφοι με την ενότητά τους
  data/catalog_normalized.json  αποδιπλασιασμένος κατάλογος πράξεων
  data/catalog_review.csv       ίδιος κατάλογος για έλεγχο σε Excel (UTF-8 BOM, ';')

Χρήση:
  python scripts/01_extract_catalog.py [--docx PATH] [--llm]
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from act_parser import (  # noqa: E402
    CATEGORY_STD,
    ActRef,
    Fek,
    clean_text,
    find_acts,
    find_ada,
    find_feks,
)
from common import (  # noqa: E402
    CATALOG_NORM,
    CATALOG_RAW,
    CATALOG_REVIEW,
    find_input_docx,
    setup_logging,
    write_json_atomic,
)

log = setup_logging("extract")

# Πίνακες που ΔΕΝ περιέχουν αυτοτελείς πράξεις (χάρτες άρθρων, προθεσμίες, πηγές).
# Από αυτούς κρατάμε μόνο παραπομπές (role=reference), όχι «κύριες» εγγραφές.
NON_ACT_TABLE_SECTIONS = ("Α.1", "Β.2", "Γ.1", "ΚΔ", "ΚΕ")

SECTION_CODE_RE = re.compile(r"^([Α-Ω]{1,3}(?:\.\d+)?)\.?\s+\S")

# Αναμενόμενο τεύχος ΦΕΚ ανά τύπο πράξης (έλεγχος συνέπειας)
EXPECTED_ISSUE = {
    "Ν": {"Α"}, "ΝΔ": {"Α"}, "ΑΝ": {"Α"},
    "ΠΔ": {"Α", "Δ", "ΑΑΠ"},
    "ΥΑ": {"Β", "Δ", "ΑΑΠ", "ΥΟΔΔ"}, "ΚΥΑ": {"Β", "Δ", "ΑΑΠ"},
    "ΑΠΟΦΑΣΗ_ΑΑΔΕ": {"Β"}, "ΚΥΑ_ΑΑΔΕ": {"Β"},
}


# ---------------------------------------------------------------------------
# Ανάγνωση .docx
# ---------------------------------------------------------------------------

def iter_blocks(doc):
    """Παράγραφοι και πίνακες με την ακριβή σειρά εμφάνισης."""
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, doc)
        elif isinstance(child, CT_Tbl):
            yield Table(child, doc)


def row_cells(row) -> list[str]:
    """Κείμενα κελιών χωρίς τις επαναλήψεις που προκαλούν τα συγχωνευμένα κελιά."""
    out, seen = [], set()
    for c in row.cells:
        key = id(c._tc)
        if key in seen:
            continue
        seen.add(key)
        out.append(clean_text(c.text))
    return out


def section_of(text: str) -> Optional[str]:
    m = SECTION_CODE_RE.match(text)
    return m.group(1) if m else None


def extract_raw(docx_path: Path) -> list[dict]:
    from docx import Document
    from docx.table import Table

    doc = Document(str(docx_path))
    h2_code, h2_title = "ΓΕΝΙΚΑ", "Γενικά"
    sec_code, sec_title = "ΓΕΝΙΚΑ", "Γενικά"
    blocks: list[dict] = []

    for block in iter_blocks(doc):
        if isinstance(block, Table):
            rows = [row_cells(r) for r in block.rows]
            if not rows:
                continue
            blocks.append({
                "kind": "table",
                "section": sec_code,
                "section_title": sec_title,
                "header": rows[0],
                "rows": rows[1:],
            })
            continue

        txt = clean_text(block.text)
        if not txt:
            continue
        style = (block.style.name or "") if block.style is not None else ""
        if style.startswith("Heading") or style.startswith("Επικεφαλίδα"):
            level = re.sub(r"\D", "", style) or "9"
            code = section_of(txt)
            if level in ("1",):
                continue
            if level == "2":
                h2_code = code or txt[:40]
                h2_title = txt
                sec_code, sec_title = h2_code, h2_title
            else:
                sec_code = code or h2_code
                sec_title = txt
            continue
        blocks.append({"kind": "paragraph", "section": sec_code, "section_title": sec_title, "text": txt})

    write_json_atomic(CATALOG_RAW, blocks)
    n_t = sum(1 for b in blocks if b["kind"] == "table")
    log.info("Ωμή εξαγωγή: %d πίνακες, %d παράγραφοι -> %s", n_t, len(blocks) - n_t, CATALOG_RAW)
    return blocks


# ---------------------------------------------------------------------------
# Ανάλυση πινάκων / παραγράφων
# ---------------------------------------------------------------------------

def _col(header: list[str], *names: str) -> Optional[int]:
    for i, h in enumerate(header):
        hn = h.strip().lower()
        for n in names:
            if hn == n.lower() or hn.startswith(n.lower()):
                return i
    return None


def _quoted_title(text: str) -> Optional[str]:
    m = re.search(r"«([^»]{4,})»", text)
    return m.group(1) if m else None


def _paren_note(text: str) -> Optional[str]:
    m = re.search(r"\(([^()]{2,60})\)", text)
    return m.group(1) if m else None


def analyse_table(block: dict, review: list[dict]) -> list[dict]:
    """Επιστρέφει «παρατηρήσεις» πράξεων (πριν από τον αποδιπλασιασμό)."""
    header, rows, sec = block["header"], block["rows"], block["section"]
    obs: list[dict] = []
    act_col = _col(header, "Πράξη")
    fek_col = _col(header, "ΦΕΚ")
    subj_col = _col(header, "Αντικείμενο", "Ρύθμιση", "Χρήση σήμερα")
    stat_col = _col(header, "Θέση σήμερα", "Καθεστώς")
    non_act_table = act_col is None or any(
        sec == p or sec.startswith(p + ".") for p in NON_ACT_TABLE_SECTIONS
    )

    for ri, cells in enumerate(rows):
        def cell(i):
            return cells[i] if i is not None and i < len(cells) else ""

        if non_act_table:
            for ci, txt in enumerate(cells):
                for a in find_acts(txt):
                    obs.append(_obs(a, block, "reference", context=txt))
            continue

        act_txt, fek_txt = cell(act_col), cell(fek_col)
        subject, status = cell(subj_col), cell(stat_col)
        title = _quoted_title(act_txt) or subject
        primaries = find_acts(act_txt)
        fek_cell_acts = find_acts(fek_txt)
        source = "act_cell"

        if not primaries and fek_cell_acts:
            # π.χ. ΚΑΝΕΠΕ / ΚΑΔΕΤ: οι πράξεις βρίσκονται στο κελί ΦΕΚ
            primaries, fek_cell_acts = fek_cell_acts, []
            source = "fek_cell"
            title = f"{act_txt} — {subject}" if subject else act_txt

        if not primaries:
            feks = find_feks(fek_txt)
            if feks:
                fek = feks[0][0]
                ref = ActRef("ΑΓΝΩΣΤΟΣ_ΤΥΠΟΣ", "ΝΟΜΟΘΕΣΙΑ_ΕΛΛΗΝΙΚΗ",
                             f"ΦΕΚ_{fek.issue}_{fek.number}", fek.year, raw=act_txt, fek=fek)
                o = _obs(ref, block, "primary", context=act_txt, title=f"{act_txt} — {subject}")
                o["needs_review"] = True
                o["review_reason"] = "Χωρίς αναγνωρίσιμη πράξη· αναζήτηση μόνο με ΦΕΚ"
                obs.append(o)
            review.append({"section": sec, "row": cells, "reason": "Δεν αναγνωρίστηκε πράξη"})
            continue

        # --- Σύζευξη ΦΕΚ ---------------------------------------------------
        feks = [f for f, _ in find_feks(fek_txt)] if source == "act_cell" else []
        missing = [a for a in primaries if a.fek is None]
        if feks and missing:
            if len(missing) == len(feks):
                for a, f in zip(missing, feks):
                    a.fek = f
            else:
                missing[0].fek = feks[0]
        ada = find_ada(fek_txt) or find_ada(act_txt)
        oj = re.search(r"ΕΕ\s*L\s*[\d/.]+(?:,\s*[\d.]+)?", fek_txt)

        for i, a in enumerate(primaries):
            role = "primary" if (i == 0 or source == "fek_cell" or _is_listed(act_txt, a)) else "reference"
            o = _obs(a, block, role, context=act_txt, title=title, status=status)
            if ada and i == 0:
                o["ada_code"] = ada
            if oj and a.category == "ΕΥΡΩΠΑΙΚΟ_ΔΙΚΑΙΟ":
                o["eu_oj"] = oj.group(0)
            if "χωρίς ΦΕΚ" in fek_txt or fek_txt.strip().startswith("Εγκύκλιος"):
                o["no_fek"] = True
            obs.append(o)
        for a in fek_cell_acts:
            obs.append(_obs(a, block, "reference", context=fek_txt))
        for ci, txt in enumerate(cells):
            if ci in (act_col, fek_col):
                continue
            for a in find_acts(txt):
                obs.append(_obs(a, block, "reference", context=txt))
    return obs


def _is_listed(act_txt: str, a: ActRef) -> bool:
    """Δεύτερη πράξη στο ίδιο κελί είναι «κύρια» αν συνδέεται με «και»/κόμμα/«όπως
    τροποποιήθηκε» (π.χ. «Κανονισμοί (ΕΕ) 813/2013 και 811/2013», «ΣτΕ 146, 147/2025»),
    ενώ είναι απλή παραπομπή αν βρίσκεται μέσα σε παρένθεση."""
    before = act_txt[: a.span[0]]
    return before.count("(") <= before.count(")")


def _obs(a: ActRef, block: dict, role: str, context: str = "", title: Optional[str] = None,
         status: Optional[str] = None) -> dict:
    d = a.to_dict()
    d.update({
        "role": role,
        "section": block["section"],
        "section_title": block["section_title"],
        "title_hint": (title or "")[:200],
        "status_note": status or None,
        "context": context[:300],
    })
    return d


def analyse_paragraph(block: dict) -> list[dict]:
    return [_obs(a, block, "mention", context=block["text"]) for a in find_acts(block["text"])]


# ---------------------------------------------------------------------------
# Αποδιπλασιασμός
# ---------------------------------------------------------------------------

ROLE_RANK = {"primary": 0, "reference": 1, "mention": 2}


def deduplicate(observations: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    order: list[str] = []
    for o in observations:
        key = o["dedup_key"]
        if key not in merged:
            rec = {
                "canonical_id": o["canonical_id"],
                "dedup_key": key,
                "category": o["category"],
                "act_type": o["act_type"],
                "act_number": o["act_number"],
                "act_year": o["act_year"],
                "act_date": o.get("act_date"),
                "protocol": o.get("protocol"),
                "issuer": o.get("issuer"),
                "fek": o.get("fek"),
                "ada_code": o.get("ada_code"),
                "eu_oj": o.get("eu_oj"),
                "no_fek": bool(o.get("no_fek")),
                "role": o["role"],
                "title_hint": o.get("title_hint") or "",
                "status_note": o.get("status_note"),
                "sections": [],
                "section_titles": {},
                "section_subjects": {},
                "raw_forms": [],
                "occurrences": 0,
                "needs_review": bool(o.get("needs_review")),
                "review_reasons": [o["review_reason"]] if o.get("review_reason") else [],
                "warnings": [],
                "extra": o.get("extra") or {},
            }
            merged[key] = rec
            order.append(key)
        rec = merged[key]
        rec["occurrences"] += 1
        if o["section"] not in rec["sections"]:
            rec["sections"].append(o["section"])
            rec["section_titles"][o["section"]] = o["section_title"]
        if o.get("title_hint") and o["role"] != "mention":
            rec.setdefault("section_subjects", {}).setdefault(o["section"], o["title_hint"])
        if o["raw"] and o["raw"] not in rec["raw_forms"]:
            rec["raw_forms"].append(o["raw"])
        # Προτίμηση της «ισχυρότερης» εμφάνισης (κύρια > παραπομπή > αναφορά)
        if ROLE_RANK[o["role"]] < ROLE_RANK[rec["role"]]:
            rec["role"] = o["role"]
            if o.get("title_hint"):
                rec["title_hint"] = o["title_hint"]
            if o.get("status_note"):
                rec["status_note"] = o["status_note"]
        elif not rec["title_hint"] and o.get("title_hint"):
            rec["title_hint"] = o["title_hint"]
        # Πληρέστερο πρωτόκολλο -> canonical_id (π.χ. ΥΑ_ΥΠΕΝ_ΔΑΟΚΑ_66006_2360_2023)
        if o.get("protocol") and len(o["protocol"]) > len(rec.get("protocol") or ""):
            rec["protocol"] = o["protocol"]
            rec["act_number"] = o["act_number"]
            rec["canonical_id"] = o["canonical_id"]
        if not rec.get("act_date") and o.get("act_date"):
            rec["act_date"] = o["act_date"]
        # Συμπλήρωση / έλεγχος ΦΕΚ
        f = o.get("fek")
        if f:
            if not rec["fek"]:
                rec["fek"] = f
            elif (rec["fek"]["issue"], rec["fek"]["number"], rec["fek"]["year"]) != (
                f["issue"], f["number"], f["year"]
            ):
                w = f"Ασυμφωνία ΦΕΚ: {rec['fek']['issue']}' {rec['fek']['number']}/{rec['fek']['year']} vs {f['issue']}' {f['number']}/{f['year']} ({o['section']})"
                if w not in rec["warnings"]:
                    rec["warnings"].append(w)
            elif not rec["fek"].get("date") and f.get("date"):
                rec["fek"]["date"] = f["date"]
        for k in ("ada_code", "eu_oj"):
            if not rec.get(k) and o.get(k):
                rec[k] = o[k]
        if o.get("no_fek"):
            rec["no_fek"] = True

    result = _merge_short_forms([merged[k] for k in order])
    for rec in result:
        f = rec["fek"]
        exp = EXPECTED_ISSUE.get(rec["act_type"])
        if f and exp and f["issue"] not in exp:
            rec["warnings"].append(f"Ασυνήθες τεύχος ΦΕΚ {f['issue']}' για {rec['act_type']}")
        if f and rec["act_year"] and rec["act_type"] in ("Ν", "ΠΔ", "ΝΔ", "ΑΝ") and abs(f["year"] - rec["act_year"]) > 1:
            rec["warnings"].append(f"Έτος ΦΕΚ {f['year']} ≠ έτος πράξης {rec['act_year']}")
        rec["downloadable"] = rec["category"] != CATEGORY_STD
        if rec["warnings"]:
            rec["needs_review"] = True
    return result


def _merge_short_forms(records: list[dict]) -> list[dict]:
    """Δεύτερο πέρασμα: η σύντομη γραφή «ΚΥΑ 28425/2008» συγχωνεύεται στην πλήρη
    «ΚΥΑ Φ.Α/9.2/οικ.28425/1245/22.12.2008» (ίδια οικογένεια, ίδιο έτος, ίδιος
    πρώτος αριθμός πρωτοκόλλου και υποσύνολο αριθμών)."""
    def parts(rec):
        fam, nums, year = rec["dedup_key"].split("|")
        return fam, [n for n in nums.split("/") if n], year

    absorbed: set[int] = set()
    for i, a in enumerate(records):
        fa, na, ya = parts(a)
        if fa not in ("ΑΠΟΦ", "ΕΓΚΥΚΛΙΟΣ") or not na:
            continue
        for j, b in enumerate(records):
            if i == j or j in absorbed:
                continue
            fb, nb, yb = parts(b)
            if fb == fa and yb == ya and len(nb) > len(na) and nb[0] == na[0] and set(na) <= set(nb):
                for s in a["sections"]:
                    if s not in b["sections"]:
                        b["sections"].append(s)
                        b["section_titles"][s] = a["section_titles"][s]
                b["raw_forms"] += [r for r in a["raw_forms"] if r not in b["raw_forms"]]
                b["occurrences"] += a["occurrences"]
                if ROLE_RANK[a["role"]] < ROLE_RANK[b["role"]]:
                    b["role"] = a["role"]
                if not b["fek"] and a["fek"]:
                    b["fek"] = a["fek"]
                absorbed.add(i)
                break
    return [r for k, r in enumerate(records) if k not in absorbed]


# ---------------------------------------------------------------------------
# Προαιρετικό LLM (Gemini) για τις δύσκολες γραμμές
# ---------------------------------------------------------------------------

def llm_resolve(review_rows: list[dict]) -> list[dict]:
    """Αποστέλλει ΜΟΝΟ τις μη αναλυμένες γραμμές στο Gemini με αυστηρό JSON schema."""
    from typing import Literal

    from google import genai
    from google.genai import types
    from pydantic import BaseModel, Field

    class LegalAct(BaseModel):
        act_type: str = Field(description="Ν, ΠΔ, ΥΑ, ΚΥΑ, ΝΔ, ΑΝ, ΕΓΚΥΚΛΙΟΣ, ΣΤΕ, ΚΑΝΟΝΙΣΜΟΣ_ΕΕ, ΟΔΗΓΙΑ_ΕΕ, ΠΡΟΤΥΠΟ")
        category: Literal["ΝΟΜΟΘΕΣΙΑ_ΕΛΛΗΝΙΚΗ", "ΕΓΚΥΚΛΙΟΣ_ΕΓΓΡΑΦΟ", "ΝΟΜΟΛΟΓΙΑ",
                          "ΕΥΡΩΠΑΙΚΟ_ΔΙΚΑΙΟ", "ΠΡΟΤΥΠΟ_ΜΗ_ΝΟΜΟΤΕΛΕΙΑ"]
        act_number: str = Field(description="Αριθμός πράξης ή πλήρες πρωτόκολλο χωρίς ημερομηνία")
        act_year: Optional[int] = None
        fek_issue: Optional[Literal["Α", "Β", "Γ", "Δ", "ΑΑΠ", "ΥΟΔΔ"]] = None
        fek_number: Optional[int] = None
        fek_year: Optional[int] = None
        title_hint: str = Field(description="Σύντομο αντικείμενο έως 120 χαρακτήρες")

    class Result(BaseModel):
        acts: list[LegalAct]

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    sys_prompt = (
        "Είσαι ειδικός νομικής πληροφορικής ελληνικής νομοθεσίας. Από τη γραμμή πίνακα "
        "εξάγεις ΚΑΘΕ διακριτή πράξη ως ξεχωριστή εγγραφή. Μην επινοείς στοιχεία ΦΕΚ: "
        "αν δεν αναγράφονται, άφησέ τα κενά. Αν δεν υπάρχει καμία πράξη, επέστρεψε κενή λίστα."
    )
    out: list[dict] = []
    for r in review_rows:
        resp = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            contents=f"Ενότητα: {r['section']}\nΓραμμή: {' | '.join(r['row'])}",
            config=types.GenerateContentConfig(
                system_instruction=sys_prompt,
                response_mime_type="application/json",
                response_schema=Result,
                temperature=0.0,
            ),
        )
        parsed = Result.model_validate_json(resp.text)
        for a in parsed.acts:
            fek = Fek(a.fek_issue, a.fek_number, a.fek_year or a.act_year or 0) if a.fek_issue and a.fek_number else None
            ref = ActRef(a.act_type, a.category, a.act_number, a.act_year, raw=" | ".join(r["row"])[:120], fek=fek,
                         protocol=a.act_number if "/" in a.act_number else None)
            o = _obs(ref, {"section": r["section"], "section_title": r["section"]}, "primary",
                     title=a.title_hint)
            o["needs_review"] = True
            o["review_reason"] = "Εξήχθη από LLM — απαιτείται έλεγχος"
            out.append(o)
        log.info("LLM: %s -> %d πράξεις", r["row"][0][:60], len(parsed.acts))
    return out


# ---------------------------------------------------------------------------
# Έξοδοι
# ---------------------------------------------------------------------------

def write_review_csv(catalog: list[dict]) -> None:
    with CATALOG_REVIEW.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["canonical_id", "κατηγορία", "τύπος", "αριθμός", "έτος", "ΦΕΚ", "ρόλος",
                    "ενότητες", "εμφανίσεις", "προς_λήψη", "έλεγχος", "παρατηρήσεις", "τίτλος"])
        for r in catalog:
            f = r["fek"]
            fek = f"{f['issue']}' {f['number']}/{f.get('date') or f['year']}" if f else (r.get("eu_oj") or "")
            w.writerow([r["canonical_id"], r["category"], r["act_type"], r["act_number"], r["act_year"] or "",
                        fek, r["role"], ", ".join(r["sections"]), r["occurrences"],
                        "ΝΑΙ" if r["downloadable"] else "ΟΧΙ", "ΝΑΙ" if r["needs_review"] else "",
                        " | ".join(r["warnings"] + r["review_reasons"]), r["title_hint"]])


def main() -> None:
    ap = argparse.ArgumentParser(description="Στάδιο 1: κατάλογος πράξεων από το .docx")
    ap.add_argument("--docx", type=Path, default=None, help="Διαδρομή .docx (προεπιλογή: input/*.docx)")
    ap.add_argument("--llm", action="store_true", help="Χρήση Gemini για τις μη αναλυμένες γραμμές")
    args = ap.parse_args()

    docx_path = args.docx or find_input_docx()
    log.info("Είσοδος: %s", docx_path)
    blocks = extract_raw(docx_path)

    observations: list[dict] = []
    review_rows: list[dict] = []
    for b in blocks:
        if b["kind"] == "table":
            observations.extend(analyse_table(b, review_rows))
        else:
            observations.extend(analyse_paragraph(b))

    if args.llm and review_rows:
        from dotenv import load_dotenv

        load_dotenv()
        if os.getenv("GEMINI_API_KEY"):
            observations.extend(llm_resolve(review_rows))
        else:
            log.warning("--llm ζητήθηκε αλλά δεν υπάρχει GEMINI_API_KEY στο .env· παραλείπεται.")

    catalog = deduplicate(observations)
    write_json_atomic(CATALOG_NORM, catalog)
    write_review_csv(catalog)

    by_cat: dict[str, int] = {}
    for r in catalog:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    log.info("Παρατηρήσεις: %d -> μοναδικές πράξεις: %d", len(observations), len(catalog))
    for k, v in sorted(by_cat.items()):
        log.info("  %-24s %4d", k, v)
    log.info("Κύριες (primary): %d | προς λήψη: %d | προς έλεγχο: %d",
             sum(r["role"] == "primary" for r in catalog),
             sum(r["downloadable"] for r in catalog),
             sum(r["needs_review"] for r in catalog))
    for r in review_rows:
        log.warning("Μη αναλυμένη γραμμή [%s]: %s", r["section"], " | ".join(r["row"])[:150])
    log.info("Έξοδοι: %s, %s", CATALOG_NORM, CATALOG_REVIEW)


if __name__ == "__main__":
    main()
