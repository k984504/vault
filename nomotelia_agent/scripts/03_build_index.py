"""
Στάδιο 4 — Ευρετήριο output/INDEX_ΑΝΑ_ΕΝΟΤΗΤΑ.md

Κάθε πράξη αποθηκεύεται ΜΙΑ φορά στον φάκελο της κατηγορίας της· το ευρετήριο δείχνει,
ανά ενότητα του Κώδικα Αναφοράς (Α – ΚΓ), ποιες πράξεις αφορά και πού βρίσκεται το
αρχείο τους, μαζί με την κατάσταση λήψης (✓ / ✗ / ?).

Χρήση:  python scripts/03_build_index.py
"""
from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import CATALOG_NORM, MANIFEST, OUTPUT_DIR, read_json, setup_logging  # noqa: E402

log = setup_logging("index")

STATUS_ICON = {"done": "✓", "not_found": "✗", "error": "⚠", "ambiguous": "?"}

# Σειρά ενοτήτων όπως στο έγγραφο
GREEK_ORDER = ["Α", "Β", "Γ", "Δ", "Ε", "ΣΤ", "Ζ", "Η", "Θ", "Ι", "ΙΑ", "ΙΒ", "ΙΓ", "ΙΔ", "ΙΕ",
               "ΙΣΤ", "ΙΖ", "ΙΗ", "ΙΘ", "Κ", "ΚΑ", "ΚΒ", "ΚΓ", "ΚΔ", "ΚΕ"]


def section_sort_key(code: str):
    m = re.match(r"^([Α-Ω]{1,3})(?:\.(\d+))?$", code)
    if not m or m.group(1) not in GREEK_ORDER:
        return (999, 0, code)
    return (GREEK_ORDER.index(m.group(1)), int(m.group(2) or 0), code)


def fek_label(a: dict) -> str:
    f = a.get("fek")
    if f:
        return f"ΦΕΚ {f['issue']}' {f['number']}/{f.get('date') or f['year']}"
    return a.get("eu_oj") or ""


def main() -> None:
    catalog = read_json(CATALOG_NORM, [])
    manifest = read_json(MANIFEST, {})
    if not catalog:
        raise SystemExit("Λείπει ο κατάλογος — εκτελέστε πρώτα το 01_extract_catalog.py")

    by_section: dict[str, list[dict]] = {}
    titles: dict[str, str] = {}
    for a in catalog:
        for s in a["sections"]:
            by_section.setdefault(s, []).append(a)
            titles.setdefault(s, a.get("section_titles", {}).get(s, s))

    done = sum(1 for a in catalog if manifest.get(a["canonical_id"], {}).get("status") == "done")
    lines = [
        "# Ευρετήριο κωδικοποιημένων κειμένων ανά ενότητα του Κώδικα Αναφοράς",
        "",
        f"Ενημέρωση: {datetime.now():%d.%m.%Y %H:%M} · Πράξεις καταλόγου: {len(catalog)} · "
        f"Ληφθείσες: {done}",
        "",
        "Υπόμνημα: ✓ ελήφθη · ✗ δεν βρέθηκε · ? αμφίσημο (βλ. data/overrides.json) · "
        "⚠ σφάλμα · — δεν έχει επιχειρηθεί · ⊘ εκτός Νομοτέλειας (πρότυπο)",
        "",
    ]
    for sec in sorted(by_section, key=section_sort_key):
        lines += [f"## {titles[sec]}", "", "| | Πράξη | ΦΕΚ | Αντικείμενο | Αρχείο |", "|---|---|---|---|---|"]
        seen = set()
        for a in by_section[sec]:
            cid = a["canonical_id"]
            if cid in seen:
                continue
            seen.add(cid)
            m = manifest.get(cid, {})
            icon = "⊘" if not a.get("downloadable", True) else STATUS_ICON.get(m.get("status"), "—")
            link = ""
            if m.get("md"):
                rel = Path(m["md"]).relative_to("output") if m["md"].startswith("output") else Path(m["md"])
                link = f"[{rel.name}]({quote(rel.as_posix())})"
            raw = a["raw_forms"][0] if a.get("raw_forms") else cid
            subj = (a.get("section_subjects") or {}).get(sec) or a.get("title_hint") or ""
            title = subj.replace("|", "/")[:110]
            lines.append(f"| {icon} | {raw} | {fek_label(a)} | {title} | {link} |")
        lines.append("")

    out = OUTPUT_DIR / "INDEX_ΑΝΑ_ΕΝΟΤΗΤΑ.md"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    log.info("Ευρετήριο: %s (%d ενότητες)", out, len(by_section))


if __name__ == "__main__":
    main()
