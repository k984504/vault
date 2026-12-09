"""
Δοκιμές:
  1. Unit tests του act_parser (διάσπαση κελιών, ΣτΕ εύρη, ΦΕΚ, αποδιπλασιασμός).
  2. End-to-end του agent έναντι τοπικού mock τύπου Wicket (χωρίς Νομοτέλεια):
     login -> αναζήτηση ΦΕΚ/αριθμού -> disambiguation -> MD/PDF/metadata -> logout,
     και --update χωρίς αλλαγή κειμένου.

Εκτέλεση:  python -m pytest -q tests
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(HERE))

from act_parser import find_acts, find_feks  # noqa: E402


# ---------------------------------------------------------------------------
# 1. Parser
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("ν. 5306/2026, άρθρα 366–399", ["Ν_5306_2026"]),
    ("ν.δ. 8/1973 (ΓΟΚ 1973)", ["ΝΔ_8_1973"]),
    ("α.ν. 1846/1951 (Κανονισμός Ασφάλισης τ. ΙΚΑ)", ["ΑΝ_1846_1951"]),
    ("π.δ. 24.4.1985", ["ΠΔ_24_4_1985"]),
    ("π.δ. 24/31.5.1985", ["ΠΔ_24_5_1985"]),
    ("ΣτΕ Ολ. 146, 147, 148, 149/2025", ["ΣΤΕ_146_2025", "ΣΤΕ_147_2025", "ΣΤΕ_148_2025", "ΣΤΕ_149_2025"]),
    ("ΣτΕ Ολ. 1182–1183/2026", ["ΣΤΕ_1182_2026", "ΣΤΕ_1183_2026"]),
    ("Κανονισμοί (ΕΕ) 813/2013 και 811/2013", ["ΚΑΝΟΝΙΣΜΟΣ_ΕΕ_813_2013", "ΚΑΝΟΝΙΣΜΟΣ_ΕΕ_811_2013"]),
    ("Οδηγία (ΕΕ) 2024/1275 (EPBD)", ["ΟΔΗΓΙΑ_ΕΕ_2024_1275"]),
    ("ΥΑ ΥΠΕΝ/ΔΑΟΚΑ/66006/2360/16.06.2023 «Έγκριση Κτιριοδομικού Κανονισμού»", ["ΥΑ_ΥΠΕΝ_ΔΑΟΚΑ_66006_2360_2023"]),
    ("ΚΥΑ 86272 ΕΞ 2026", ["ΚΥΑ_86272_ΕΞ_2026"]),
    ("Απόφαση ΑΑΔΕ Α.1201/01.10.2026", ["ΑΠΟΦΑΣΗ_ΑΑΔΕ_Α_1201_2026"]),
    ("ΠΟΛ.1277/05.12.1994", ["ΠΟΛ_1277_1994"]),
    ("ΚΥΑ Δ1(δ)/ΓΠοικ.27829/15.05.2023", ["ΚΥΑ_Δ1_Δ_ΓΠΟΙΚ_27829_2023"]),
    ("ΔΕΕ C-708/18", ["ΔΕΕ_C_708_18_2018"]),
])
def test_find_acts(text, expected):
    assert [a.canonical_id for a in find_acts(text)] == expected


def test_kanepe_cell_versions_and_fek():
    cell = ("Ισχύουσα 3η αναθεώρηση: ΥΑ ΥΠ 449/2022 (Β' 3197/22.06.2022). Προηγούμενες: αρχική "
            "Δ17α/04/5/ΦΝ429.1/13.01.2012 (Β' 42/2012)· 1η αναθ. Δ17α/239/1/ΦΝ429.1/27.08.2013 (Β' 2187/2013)")
    acts = find_acts(cell)
    assert len(acts) == 3
    assert acts[0].fek.number == 3197 and acts[0].fek.date == "22.06.2022"
    assert [a.fek.number for a in acts[1:]] == [42, 2187]


def test_short_and_long_forms_share_dedup_key():
    long_ = find_acts("ΥΑ ΥΠΕΝ/ΔΑΟΚΑ/5852/111/20.01.2026")[0]
    short = find_acts("Πηγές: ΥΑ 5852/111/2026, κ.λπ.")[0]
    assert long_.dedup_key == short.dedup_key
    # ΥΑ και ΚΥΑ με ίδιο αριθμό/έτος θεωρούνται η ίδια πράξη (συχνή ασυνέπεια γραφής)
    assert find_acts("ΥΑ οικ. 189533/07.11.2011")[0].dedup_key == find_acts("ΚΥΑ 189533/2011")[0].dedup_key


def test_fek_parsing():
    feks = [f for f, _ in find_feks("Β' 5802/31.10.2025· τροποποίηση Β' 3044/28.05.2026")]
    assert [(f.issue, f.number, f.year) for f in feks] == [("Β", 5802, 2025), ("Β", 3044, 2026)]
    assert find_feks("Α΄ 88/08.06.2026")[0][0].issue == "Α"  # τονισμένος απόστροφος


# ---------------------------------------------------------------------------
# 2. End-to-end έναντι mock
# ---------------------------------------------------------------------------

def _chromium_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            kw = {"executable_path": os.environ["CHROMIUM_EXECUTABLE"]} if os.getenv("CHROMIUM_EXECUTABLE") else {}
            pw.chromium.launch(headless=True, **kw).close()
        return True
    except Exception:
        return False


@pytest.fixture()
def sandbox(tmp_path):
    import mock_site

    srv = mock_site.serve(0)
    port = srv.server_address[1]
    root = tmp_path / "agent"
    for d in ("scripts", "config", "data", "output", "logs/errors", "input"):
        (root / d).mkdir(parents=True, exist_ok=True)
    for f in (ROOT / "scripts").glob("*.py"):
        shutil.copy(f, root / "scripts" / f.name)
    sel = json.loads((ROOT / "config" / "selectors.json").read_text(encoding="utf-8"))
    base = f"http://127.0.0.1:{port}/nservice22"
    sel["urls"] = {"login": f"{base}/login", "document_by_id": base + "/document?documentId={document_id}"}
    (root / "config" / "selectors.json").write_text(json.dumps(sel, ensure_ascii=False), encoding="utf-8")
    catalog = [
        {"canonical_id": "Ν_5306_2026", "category": "ΝΟΜΟΘΕΣΙΑ_ΕΛΛΗΝΙΚΗ", "act_type": "Ν", "act_number": "5306",
         "act_year": 2026, "fek": {"issue": "Α", "number": 88, "year": 2026, "date": "08.06.2026"},
         "role": "primary", "occurrences": 38, "sections": ["Α", "Γ.3"], "section_titles": {"Α": "Α. Βασικό", "Γ.3": "Γ.3 ΕΕΔΜΚ"},
         "raw_forms": ["ν. 5306/2026"], "title_hint": "Κώδικας", "downloadable": True},
        {"canonical_id": "ΥΑ_ΥΠΕΝ_ΔΑΟΚΑ_66006_2360_2023", "category": "ΝΟΜΟΘΕΣΙΑ_ΕΛΛΗΝΙΚΗ", "act_type": "ΥΑ",
         "act_number": "ΥΠΕΝ/ΔΑΟΚΑ/66006/2360", "protocol": "ΥΠΕΝ/ΔΑΟΚΑ/66006/2360", "act_year": 2023,
         "fek": {"issue": "Β", "number": 3985, "year": 2023}, "role": "primary", "occurrences": 3,
         "sections": ["Β.4"], "section_titles": {"Β.4": "Β.4 Κτιριοδομικός"},
         "raw_forms": ["ΥΑ ΥΠΕΝ/ΔΑΟΚΑ/66006/2360/16.06.2023"], "title_hint": "Έγκριση Κτιριοδομικού Κανονισμού",
         "downloadable": True},
        {"canonical_id": "ΣΤΕ_146_2025", "category": "ΝΟΜΟΛΟΓΙΑ", "act_type": "ΣΤΕ", "act_number": "146",
         "act_year": 2025, "fek": None, "role": "primary", "occurrences": 4, "sections": ["Β.3"],
         "section_titles": {"Β.3": "Β.3 Κίνητρα ΝΟΚ"}, "raw_forms": ["ΣτΕ Ολ. 146/2025"], "title_hint": "", "downloadable": True},
        {"canonical_id": "Ν_9999_2026", "category": "ΝΟΜΟΘΕΣΙΑ_ΕΛΛΗΝΙΚΗ", "act_type": "Ν", "act_number": "9999",
         "act_year": 2026, "fek": None, "role": "primary", "occurrences": 1, "sections": ["Α"],
         "section_titles": {"Α": "Α. Βασικό"}, "raw_forms": ["ν. 9999/2026"], "title_hint": "", "downloadable": True},
    ]
    (root / "data" / "catalog_normalized.json").write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
    (root / ".env").write_text(
        f"NOMOTELIA_LOGIN_URL={base}/login;jsessionid=EXPIRED123\nNOMOTELIA_USER=testuser\nNOMOTELIA_PASS=testpass\n"
        "DELAY_MIN_SEC=0\nDELAY_MAX_SEC=0.05\nHEADLESS=true\n", encoding="utf-8")
    yield root
    srv.shutdown()


def _run(root: Path, *args) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, str(root / "scripts" / "02_nomotelia_agent.py"), *args],
                          cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=300)


@pytest.mark.skipif(not _chromium_available(), reason="Δεν υπάρχει διαθέσιμος Chromium για Playwright")
def test_agent_end_to_end(sandbox):
    r = _run(sandbox)
    assert r.returncode == 0, r.stdout + r.stderr
    manifest = json.loads((sandbox / "data" / "manifest.json").read_text(encoding="utf-8"))

    law = manifest["Ν_5306_2026"]
    assert law["status"] == "done" and law["document_id"] == "1001"
    md = (sandbox / law["md"]).read_text(encoding="utf-8")
    assert "Άρθρο 273" in md and "var x" not in md and "Εκτύπωση" not in md
    assert (sandbox / law["pdf"]).read_bytes()[:4] == b"%PDF"
    meta = json.loads((sandbox / law["folder"] / "metadata.json").read_text(encoding="utf-8"))
    assert meta["sha256"] == law["sha256"] and len(meta["sha256"]) == 64

    # ΦΕΚ Β' 3985/2023 περιέχει 2 αποφάσεις -> σωστή επιλογή μέσω βαθμολόγησης
    assert manifest["ΥΑ_ΥΠΕΝ_ΔΑΟΚΑ_66006_2360_2023"]["document_id"] == "2001"
    assert manifest["ΣΤΕ_146_2025"]["document_id"] == "3001"
    assert manifest["Ν_9999_2026"]["status"] == "not_found"
    assert "Έξοδος (Logout) ολοκληρώθηκε" in r.stdout

    # Εβδομαδιαίος έλεγχος: απευθείας με documentId, χωρίς αλλαγή κειμένου
    r2 = _run(sandbox, "--update")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    m2 = json.loads((sandbox / "data" / "manifest.json").read_text(encoding="utf-8"))
    assert m2["Ν_5306_2026"]["changed"] is False
    assert "απευθείας άνοιγμα documentId=1001" in r2.stdout

    # Ευρετήριο
    subprocess.run([sys.executable, str(sandbox / "scripts" / "03_build_index.py")], cwd=sandbox, check=True,
                   capture_output=True)
    idx = (sandbox / "output" / "INDEX_ΑΝΑ_ΕΝΟΤΗΤΑ.md").read_text(encoding="utf-8")
    assert "Γ.3 ΕΕΔΜΚ" in idx and "✓" in idx and "✗" in idx
