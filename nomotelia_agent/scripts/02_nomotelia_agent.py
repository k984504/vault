"""
Στάδιο 2/3 — Playwright agent λήψης κωδικοποιημένων κειμένων από τη Νομοτέλεια.

Λειτουργίες:
  * Κλιμακωτή αναζήτηση: (1) ΦΕΚ, (2) Είδος/Αριθμός/Έτος, (3) ελεύθερο κείμενο·
    για νομολογία: Δικαστήριο/Αριθμός/Έτος.
  * Επιλογή αποτελέσματος: ντετερμινιστική βαθμολόγηση· μόνο σε ισοπαλία/αμφιβολία
    καλείται το Gemini (αν υπάρχει GEMINI_API_KEY), αλλιώς η πράξη σημειώνεται
    «ambiguous» με τους υποψηφίους, για χειροκίνητη απόφαση μέσω data/overrides.json.
  * Αποθήκευση ανά πράξη: .md (για RAG/σύγκριση), .html, .pdf (A4) και metadata.json
    με documentId και SHA-256.
  * Ανθεκτικότητα: checkpoint ανά πράξη στο data/manifest.json (resume), επανασύνδεση
    σε λήξη Wicket session, screenshot + HTML σφάλματος στο logs/errors/,
    τυχαίες καθυστερήσεις, όριο εγγράφων ανά εκτέλεση, εγγυημένο Logout (finally).
  * --update: εβδομαδιαίος έλεγχος τροποποιήσεων απευθείας με documentId, χωρίς
    νέα αναζήτηση· αναφορά αλλαγών στο data/changes_ΕΕΕΕΜΜΗΗ.md.

Χρήση:
  python scripts/02_nomotelia_agent.py                 # λήψη εκκρεμών (έως MAX_DOCS_PER_RUN)
  python scripts/02_nomotelia_agent.py --limit 5       # δοκιμαστικά 5 πράξεις
  python scripts/02_nomotelia_agent.py --only Ν_5306_2026 ΠΔ_41_2018
  python scripts/02_nomotelia_agent.py --retry-failed  # ξανά οι not_found/error/ambiguous
  python scripts/02_nomotelia_agent.py --update        # έλεγχος αλλαγών (π.χ. κάθε Δευτέρα)
  python scripts/02_nomotelia_agent.py --dry-run       # εμφανίζει το σχέδιο αναζήτησης χωρίς browser
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urljoin, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

from act_match import CITED, NONE, OWN, identify  # noqa: E402
from act_parser import norm_upper  # noqa: E402
from common import (  # noqa: E402
    CATALOG_NORM,
    CATEGORY_FOLDERS,
    DATA_DIR,
    ERR_DIR,
    MANIFEST,
    OUTPUT_DIR,
    SELECTORS,
    read_json,
    safe_filename,
    setup_logging,
    write_json_atomic,
)

log = setup_logging("agent")

OVERRIDES = DATA_DIR / "overrides.json"
HEAD_CHARS = 600         # αρχή εγγράφου στην οποία αναζητούνται αριθμός και έτος της πράξης
MAX_CHECK_FAILURES = 3   # διαδοχικές αποτυχίες ελέγχου πριν η πράξη πάψει να προηγείται

LEGISLATION_TYPES = {"Ν", "ΝΔ", "ΑΝ", "ΠΔ", "ΥΑ", "ΚΥΑ", "ΑΠΟΦΑΣΗ_ΑΑΔΕ", "ΚΥΑ_ΑΑΔΕ", "ΥΔ",
                     "ΑΓΝΩΣΤΟΣ_ΤΥΠΟΣ", "ΑΠΟΦΑΣΗ_ΡΑΕ", "ΟΔΗΓΙΑ_ΑΠΔΠΧ"}
CIRCULAR_TYPES = {"ΕΓΚΥΚΛΙΟΣ", "ΕΓΚΥΚΛΙΟΣ_ΑΑΔΕ", "ΠΟΛ", "ΓΕΝ_ΕΓΓΡΑΦΟ"}
CASE_TYPES = {"ΣΤΕ", "ΔΕΕ", "ΑΠΟΦΑΣΗ_ΑΠΔΠΧ"}

TYPE_WORDS = {  # λέξεις-κλειδιά για βαθμολόγηση αποτελεσμάτων (κεφαλαία χωρίς τόνους)
    "Ν": ["ΝΟΜΟΣ", "Ν."], "ΝΔ": ["ΝΟΜΟΘΕΤΙΚΟ ΔΙΑΤΑΓΜΑ", "Ν.Δ."], "ΑΝ": ["ΑΝΑΓΚΑΣΤΙΚΟΣ", "Α.Ν."],
    "ΠΔ": ["ΠΡΟΕΔΡΙΚΟ ΔΙΑΤΑΓΜΑ", "Π.Δ."], "ΥΑ": ["ΑΠΟΦΑΣΗ", "Υ.Α."], "ΚΥΑ": ["ΑΠΟΦΑΣΗ", "Κ.Υ.Α."],
    "ΕΓΚΥΚΛΙΟΣ": ["ΕΓΚΥΚΛΙΟΣ"], "ΣΤΕ": ["ΣΤΕ", "ΣΥΜΒΟΥΛΙΟ ΤΗΣ ΕΠΙΚΡΑΤΕΙΑΣ"],
}


# ---------------------------------------------------------------------------
# Ρυθμίσεις & βοηθητικά
# ---------------------------------------------------------------------------

def env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def human_sleep(scale: float = 1.0) -> None:
    low, high = env_float("DELAY_MIN_SEC", 5.0), env_float("DELAY_MAX_SEC", 10.0)
    time.sleep(random.uniform(low, high) * scale)


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def sha256_text(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def extract_document_id(url: str) -> Optional[str]:
    if not url:
        return None
    qs = parse_qs(urlparse(url).query)
    for k, v in qs.items():
        if k.lower() == "documentid" and v:
            return v[0]
    m = re.search(r"documentId=([\w-]+)", url, re.I)
    return m.group(1) if m else None


def strip_jsessionid(url: str) -> str:
    return re.sub(r";jsessionid=[^?#]*", "", url, flags=re.I).split("#")[0]


def doc_folder(act: dict) -> Path:
    cat = CATEGORY_FOLDERS.get(act["category"], "99_ΛΟΙΠΑ")
    name = act["canonical_id"]
    f = act.get("fek")
    if f:
        name += f"_ΦΕΚ_{f['issue']}_{f['number']}"
    return OUTPUT_DIR / cat / safe_filename(name)


# ---------------------------------------------------------------------------
# Σχέδιο αναζήτησης
# ---------------------------------------------------------------------------

def search_plan(act: dict) -> list[dict]:
    """Κλιμακωτή στρατηγική: από την ακριβέστερη (ΦΕΚ) στη γενικότερη (ελεύθερο κείμενο)."""
    t, cat = act["act_type"], act["category"]
    num, year, f = act["act_number"], act.get("act_year"), act.get("fek")
    plan: list[dict] = []

    if t in CASE_TYPES:
        if t in ("ΣΤΕ", "ΔΕΕ"):
            plan.append({"by": "court_number_year", "court": t, "number": num, "year": year})
        plan.append({"by": "jur_free_text", "text": f"{'ΣτΕ' if t == 'ΣΤΕ' else t} {num}/{year}"})
        return plan

    if f and cat != "ΕΥΡΩΠΑΙΚΟ_ΔΙΚΑΙΟ":
        plan.append({"by": "fek", "issue": f["issue"], "number": f["number"], "year": f["year"]})

    if t in LEGISLATION_TYPES or t in CIRCULAR_TYPES:
        if t != "ΑΓΝΩΣΤΟΣ_ΤΥΠΟΣ":
            # Για ΥΑ/ΚΥΑ/εγκυκλίους η Νομοτέλεια αναζητεί συνήθως με τον αριθμό πρωτοκόλλου
            # χωρίς πρόθεμα υπηρεσίας (π.χ. 66006/2360): κρατάμε τα αριθμητικά τμήματα.
            search_no = num
            if act.get("protocol"):
                parts = [p for p in re.split(r"[/\s]+", act["protocol"]) if re.search(r"\d{3,}", p)]
                search_no = "/".join(re.sub(r"^\D+\.?", "", p) for p in parts) or num
            plan.append({"by": "type_number_year", "type": t, "number": search_no, "year": year})
        free = act["raw_forms"][0] if act.get("raw_forms") else f"{num}/{year}"
        plan.append({"by": "free_text", "text": free})
    elif cat == "ΕΥΡΩΠΑΙΚΟ_ΔΙΚΑΙΟ":
        kind = "Κανονισμός" if t.startswith("ΚΑΝΟΝΙΣΜΟΣ") else ("Οδηγία" if t.startswith("ΟΔΗΓΙΑ") else "")
        plan.append({"by": "free_text", "text": f"{kind} {num}".strip()})
    else:
        plan.append({"by": "free_text", "text": act["raw_forms"][0] if act.get("raw_forms") else num})
    return plan


# ---------------------------------------------------------------------------
# Βαθμολόγηση / AI disambiguation
# ---------------------------------------------------------------------------

def score_candidate(act: dict, text: str) -> int:
    u = norm_upper(text)
    num, year = str(act["act_number"]), act.get("act_year")
    score = 0
    nums = [n for n in re.findall(r"\d+", num) if len(n) >= 2] or re.findall(r"\d+", num)
    seq = r"\s*/\s*".join(re.escape(n) for n in nums)
    if year and re.search(rf"(?<!\d){re.escape(nums[0])}\s*/\s*{year}(?!\d)", u):
        score += 6
    elif len(nums) >= 2 and re.search(rf"(?<!\d){seq}(?!\d)", u):
        score += 6  # πλήρης αριθμός πρωτοκόλλου ΥΑ/ΚΥΑ, π.χ. 66006/2360
    elif nums and all(re.search(rf"(?<!\d){re.escape(n)}(?!\d)", u) for n in nums):
        score += 3
    if year and str(year) in u:
        score += 1
    elif year:
        score -= 3
    f = act.get("fek")
    if f and re.search(rf"(?<!\d){f['number']}(?!\d)", u) and str(f["year"]) in u:
        score += 2
    for w in TYPE_WORDS.get(act["act_type"], []):
        if w in u:
            score += 1
            break
    if "ΚΩΔΙΚΟΠΟΙ" in u:
        score += 1
    # Επικάλυψη με το αντικείμενο της πράξης στον Κώδικα Αναφοράς (έως +2)
    words = {w for w in re.findall(r"[Α-ΩA-Z]{5,}", norm_upper(act.get("title_hint") or ""))}
    score += min(2, sum(1 for w in words if w in u))
    if re.search(r"ΤΡΟΠΟΠΟΙΗΣΗ|ΔΙΟΡΘΩΣΗ ΣΦΑΛΜΑΤ", u) and "ΤΡΟΠΟΠΟΙΗΣΗ" not in norm_upper(act.get("title_hint", "")):
        score -= 2
    return score


def pick_with_llm(act: dict, candidates: list[str]) -> tuple[int, str]:
    from google import genai
    from google.genai import types
    from pydantic import BaseModel, Field

    class Choice(BaseModel):
        selected_index: int = Field(description="Δείκτης (0..N-1) του σωστού αποτελέσματος ή -1")
        reason: str

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    listing = "\n".join(f"[{i}] {c[:300]}" for i, c in enumerate(candidates[:15]))
    act_view = {k: act.get(k) for k in ("canonical_id", "act_type", "act_number", "act_year", "fek", "title_hint")}
    prompt = (
        "Αναζητούμε το ΚΩΔΙΚΟΠΟΙΗΜΕΝΟ (ισχύον) κείμενο της πράξης:\n"
        f"{json.dumps(act_view, ensure_ascii=False)}\n\nΑποτελέσματα Νομοτέλειας:\n{listing}\n\n"
        "Επίλεξε τον δείκτη της ίδιας της πράξης (όχι τροποποιητικής πράξης, όχι απλής "
        "αναφοράς, όχι διόρθωσης σφαλμάτων). Αν κανένα δεν ταιριάζει ακριβώς, επέστρεψε -1."
    )
    resp = client.models.generate_content(
        model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json", response_schema=Choice, temperature=0.0
        ),
    )
    ch = Choice.model_validate_json(resp.text)
    idx = ch.selected_index if -1 <= ch.selected_index < min(len(candidates), 15) else -1
    return idx, ch.reason


def choose_result(act: dict, candidates: list[dict]) -> tuple[int, str]:
    """Επιστρέφει (δείκτης, αιτιολογία)· -1 = καμία επιλογή, -2 = αμφίσημο."""
    if not candidates:
        return -1, "Κανένα αποτέλεσμα"
    # Υποψήφια είναι μόνο τα αποτελέσματα που ΕΙΝΑΙ η πράξη· όσα απλώς την αναφέρουν
    # (εφαρμοστικές εγκύκλιοι, τροποποιητικοί νόμοι) δεν επιλέγονται, όσο υψηλό score κι αν έχουν.
    verdicts = [identify(act, c["text"]) for c in candidates]
    scored = sorted(((score_candidate(act, c["text"]), i) for i, c in enumerate(candidates)
                     if verdicts[i] == OWN), reverse=True)
    if len(scored) == 1:
        return scored[0][1], f"Ντετερμινιστική επιλογή (ταύτιση αριθμού/έτους, score {scored[0][0]})"
    if len(scored) > 1 and scored[0][0] - scored[1][0] >= 2:
        return scored[0][1], f"Ντετερμινιστική επιλογή (score {scored[0][0]} vs {scored[1][0]})"
    if os.getenv("GEMINI_API_KEY"):
        try:
            idx, reason = pick_with_llm(act, [c["text"] for c in candidates])
            if idx < 0 or verdicts[idx] != CITED:
                return idx, f"LLM: {reason}"
            log.warning("Απορρίφθηκε επιλογή LLM: το αποτέλεσμα απλώς αναφέρει την πράξη")
        except Exception as e:  # δίκτυο/ποσόστωση: δεν σταματάμε τη ροή
            log.warning("LLM disambiguation απέτυχε: %s", e)
    why = (f"{len(scored)} ισοδύναμα αποτελέσματα" if scored
           else "κανένα αποτέλεσμα δεν ταυτίζεται με την ίδια την πράξη")
    return -2, f"Αμφίσημο ({why}) — ορίστε documentId στο data/overrides.json"


# ---------------------------------------------------------------------------
# Browser agent
# ---------------------------------------------------------------------------

class SessionExpired(Exception):
    pass


class InvalidDocument(Exception):
    """Η σελίδα που άνοιξε δεν είναι (αποδεδειγμένα) το κείμενο της ζητούμενης πράξης."""


class NomoteliaAgent:
    def __init__(self, pw, selectors: dict, headless: bool):
        self.pw = pw
        self.sel = selectors
        self.headless = headless
        self.browser = pw.chromium.launch(headless=headless, **self._launch_kwargs())
        self.context = self.browser.new_context(
            locale="el-GR",
            accept_downloads=True,
            viewport={"width": 1366, "height": 900},
        )
        self.context.set_default_timeout(int(env_float("PAGE_TIMEOUT_MS", 30000)))
        self.page = self.context.new_page()
        self._pdf_browser = None
        self.logged_in = False

    @staticmethod
    def _launch_kwargs() -> dict:
        exe = os.getenv("CHROMIUM_EXECUTABLE")
        return {"executable_path": exe} if exe else {}

    # -- εντοπισμός στοιχείων --------------------------------------------------
    def find(self, key_path: str, timeout_ms: int = 2500, page=None):
        """Επιστρέφει τον πρώτο ορατό locator από τη λίστα selectors (ή None)."""
        page = page or self.page
        node = self.sel
        for k in key_path.split("."):
            node = node.get(k, {}) if isinstance(node, dict) else {}
        sels = node if isinstance(node, list) else ([node] if isinstance(node, str) and node else [])
        for i, s in enumerate(sels):
            loc = page.locator(s).first
            try:
                loc.wait_for(state="visible", timeout=timeout_ms if i == 0 else 600)
                return loc
            except Exception:
                continue
        return None

    def fill_field(self, key_path: str, value, labels: Optional[list[str]] = None) -> bool:
        if value in (None, ""):
            return False
        loc = self.find(key_path, timeout_ms=1200)
        if loc is None:
            return False
        tag = (loc.evaluate("e => e.tagName") or "").lower()
        if tag == "select":
            options = labels or [str(value)]
            for lab in options:
                for how in ("label", "value"):
                    try:
                        loc.select_option(**{how: lab}, timeout=1500)
                        return True
                    except Exception:
                        continue
            # Μερική αντιστοίχιση ετικέτας (π.χ. «Νόμος (Ν.)»)
            opts = loc.locator("option").all_inner_texts()
            for lab in options:
                for o in opts:
                    if norm_upper(lab) in norm_upper(o):
                        loc.select_option(label=o)
                        return True
            log.debug("Δεν βρέθηκε επιλογή %s στο %s", options, key_path)
            return False
        loc.fill(str(value))
        return True

    def check_expired(self, page=None) -> None:
        page = page or self.page
        url = page.url.lower()
        if "/login" in url and self.logged_in:
            raise SessionExpired("Ανακατεύθυνση στη σελίδα εισόδου")
        if self.find("session_expired_markers", timeout_ms=200, page=page) is not None:
            raise SessionExpired("Η σελίδα/συνεδρία έληξε")

    # -- είσοδος / έξοδος --------------------------------------------------------
    def login(self) -> None:
        user, pwd = os.getenv("NOMOTELIA_USER"), os.getenv("NOMOTELIA_PASS")
        if not user or not pwd:
            raise SystemExit("Λείπουν NOMOTELIA_USER / NOMOTELIA_PASS στο .env")
        url = os.getenv("NOMOTELIA_LOGIN_URL") or self.sel["urls"]["login"]
        url = strip_jsessionid(url)  # πάντα καθαρό URL -> νέο session cookie
        log.info("Σύνδεση: %s", url)
        self.page.goto(url, wait_until="domcontentloaded")
        u, p, s = self.find("login.username", 8000), self.find("login.password"), self.find("login.submit")
        if not (u and p and s):
            self.snapshot("login_form_not_found")
            raise RuntimeError("Δεν εντοπίστηκε η φόρμα εισόδου — ελέγξτε το config/selectors.json (login.*)")
        u.fill(user)
        p.fill(pwd)
        s.click()
        self.page.wait_for_load_state("domcontentloaded")
        confirm = self.find("login.already_logged_in_confirm", timeout_ms=1500)
        if confirm is not None:
            log.warning("Ενεργή συνεδρία σε άλλη συσκευή: επιβεβαίωση συνέχειας (όριο 1 session/συνδρομή)")
            confirm.click()
            self.page.wait_for_load_state("domcontentloaded")
        if self.find("login.logged_in_marker", timeout_ms=10000) is None:
            self.snapshot("login_failed")
            err = self.find("login.login_error_marker", timeout_ms=500)
            raise RuntimeError("Αποτυχία σύνδεσης" + (" (λάθος διαπιστευτήρια)" if err else ""))
        self.logged_in = True
        log.info("Επιτυχής σύνδεση")
        human_sleep(0.5)

    def logout(self) -> None:
        if not self.logged_in:
            return
        try:
            btn = self.find("navigation.logout", timeout_ms=3000)
            if btn is None:
                self.page.goto(self.sel["urls"]["login"].rsplit("/", 1)[0] + "/", wait_until="domcontentloaded")
                btn = self.find("navigation.logout", timeout_ms=3000)
            if btn is not None:
                btn.click()
                self.page.wait_for_load_state("domcontentloaded")
                log.info("Έξοδος (Logout) ολοκληρώθηκε")
            else:
                log.warning("Δεν βρέθηκε κουμπί Εξόδου — η συνεδρία θα λήξει από τον server")
        except Exception as e:
            log.warning("Σφάλμα κατά την έξοδο: %s", e)
        finally:
            self.logged_in = False

    def close(self) -> None:
        for b in (self._pdf_browser, self.browser):
            try:
                if b:
                    b.close()
            except Exception:
                pass

    # -- αναζήτηση -------------------------------------------------------------
    def open_search(self, kind: str) -> None:
        nav = "navigation.jurisprudence_search" if kind == "jur" else "navigation.legislation_search"
        link = self.find(nav, timeout_ms=5000)
        if link is None:
            self.check_expired()
            raise RuntimeError(f"Δεν εντοπίστηκε σύνδεσμος {nav}")
        link.click()
        self.page.wait_for_load_state("domcontentloaded")
        self.check_expired()
        reset = self.find(("search_jurisprudence" if kind == "jur" else "search_legislation") + ".reset", 800)
        if reset is not None:
            reset.click()
            self.page.wait_for_load_state("domcontentloaded")

    def run_strategy(self, step: dict) -> list[dict]:
        by = step["by"]
        kind = "jur" if by in ("court_number_year", "jur_free_text") else "leg"
        self.open_search(kind)
        ok = False
        if by == "fek":
            ok = self.fill_field("search_legislation.fek_issue", step["issue"],
                                 self.sel.get("fek_issue_labels", {}).get(step["issue"]))
            ok = self.fill_field("search_legislation.fek_number", step["number"]) and ok
            self.fill_field("search_legislation.fek_year", step["year"])
        elif by == "type_number_year":
            labels = self.sel.get("act_type_labels", {}).get(step["type"])
            typed = self.fill_field("search_legislation.act_type", step["type"], labels) if labels else False
            ok = self.fill_field("search_legislation.act_number", step["number"])
            self.fill_field("search_legislation.act_year", step["year"])
            ok = ok and (typed or not labels)
        elif by == "free_text":
            ok = self.fill_field("search_legislation.free_text", step["text"])
        elif by == "court_number_year":
            self.fill_field("search_jurisprudence.court", step["court"],
                            self.sel.get("court_labels", {}).get(step["court"]))
            ok = self.fill_field("search_jurisprudence.decision_number", step["number"])
            self.fill_field("search_jurisprudence.decision_year", step["year"])
        elif by == "jur_free_text":
            ok = self.fill_field("search_jurisprudence.free_text", step["text"])
        if not ok:
            log.info("   · στρατηγική %s: τα πεδία δεν εντοπίστηκαν — παράλειψη", by)
            return []
        submit = self.find(("search_jurisprudence" if kind == "jur" else "search_legislation") + ".submit")
        if submit is None:
            raise RuntimeError("Δεν εντοπίστηκε κουμπί Αναζήτησης")
        submit.click()
        self.page.wait_for_load_state("domcontentloaded")
        try:
            self.page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        self.check_expired()
        human_sleep(0.4)
        return self.collect_results()

    def collect_results(self) -> list[dict]:
        if self.find("results.no_results_marker", timeout_ms=400) is not None:
            return []
        rows = None
        for s in self.sel["results"]["row"]:
            loc = self.page.locator(s)
            if loc.count() > 0:
                rows = loc
                break
        if rows is None:
            return []
        out = []
        max_rows = int(self.sel["results"].get("max_rows", 25))
        for i in range(min(rows.count(), max_rows)):
            row = rows.nth(i)
            link = None
            for s in self.sel["results"]["link"]:
                cand = row.locator(s).first
                if cand.count() > 0:
                    link = cand
                    break
            if link is None:
                continue
            href = link.get_attribute("href") or ""
            out.append({
                "index": i,
                "text": re.sub(r"\s+", " ", row.inner_text()).strip(),
                "href": urljoin(self.page.url, href) if href else "",
                "document_id": extract_document_id(href),
                "_row_selector_index": i,
            })
        return out

    def open_result(self, rows_sel_index: int):
        """Ανοίγει αποτέλεσμα με ΚΛΙΚ (οι Wicket σύνδεσμοι είναι stateful). Χειρίζεται popup."""
        rows = None
        for s in self.sel["results"]["row"]:
            loc = self.page.locator(s)
            if loc.count() > 0:
                rows = loc
                break
        row = rows.nth(rows_sel_index)
        link = None
        for s in self.sel["results"]["link"]:
            cand = row.locator(s).first
            if cand.count() > 0:
                link = cand
                break
        before = len(self.context.pages)
        link.click()
        self.page.wait_for_load_state("domcontentloaded")
        time.sleep(1.0)
        if len(self.context.pages) > before:
            newp = self.context.pages[-1]
            newp.wait_for_load_state("domcontentloaded")
            return newp
        return self.page

    def open_by_document_id(self, document_id: str):
        url = self.sel["urls"]["document_by_id"].format(document_id=document_id)
        self.page.goto(url, wait_until="domcontentloaded")
        self.check_expired()
        return self.page

    # -- εξαγωγή εγγράφου -----------------------------------------------------
    def extract_document(self, page) -> dict:
        for key in ("document_view.codified_tab", "document_view.show_all"):
            el = self.find(key, timeout_ms=1500, page=page)
            if el is not None:
                el.click()
                page.wait_for_load_state("domcontentloaded")
                try:
                    page.wait_for_load_state("networkidle", timeout=8000)
                except Exception:
                    pass
        self.check_expired(page)
        content = self.find("document_view.content", timeout_ms=5000, page=page)
        if content is None or not content.inner_text().strip():
            raise InvalidDocument("Δεν εντοπίστηκε το κύριο κείμενο του εγγράφου — ελέγξτε το "
                                  "document_view.content στο config/selectors.json")
        heading = self.find("document_view.title", timeout_ms=500, page=page)
        return {"html": content.inner_html(), "title": page.title(), "url": page.url,
                "heading": heading.inner_text() if heading is not None else "",
                "head": content.inner_text()[:HEAD_CHARS]}

    def clean_html(self, html: str) -> str:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        for s in self.sel["document_view"].get("remove_from_content", []):
            for el in soup.select(s):
                el.decompose()
        for a in soup.find_all("a"):
            a.attrs = {k: v for k, v in a.attrs.items() if k == "href" and not str(v).startswith("javascript")}
        for el in soup.find_all(True):
            for attr in ("onclick", "id", "wicketpath"):
                el.attrs.pop(attr, None)
        return str(soup)

    def render_pdf(self, html: str, title: str, out: Path) -> None:
        """Το page.pdf() λειτουργεί μόνο σε headless Chromium: χρησιμοποιούμε ξεχωριστό
        headless browser, ώστε το PDF να παράγεται και όταν HEADLESS=false."""
        if self._pdf_browser is None:
            self._pdf_browser = self.pw.chromium.launch(headless=True, **self._launch_kwargs())
        pg = self._pdf_browser.new_page()
        try:
            doc = (
                "<!DOCTYPE html><html lang='el'><head><meta charset='utf-8'>"
                f"<title>{title}</title><style>"
                "body{font-family:'Times New Roman',serif;font-size:11pt;line-height:1.35;margin:0}"
                "h1{font-size:15pt;text-align:center}h2,h3{font-size:12pt}"
                "table{border-collapse:collapse;width:100%}td,th{border:1px solid #777;padding:3px}"
                "a{color:inherit;text-decoration:none}"
                f"</style></head><body><h1>{title}</h1>{html}</body></html>"
            )
            pg.set_content(doc, wait_until="load")
            pg.pdf(
                path=str(out), format="A4", print_background=True,
                margin={"top": "18mm", "bottom": "18mm", "left": "20mm", "right": "15mm"},
                display_header_footer=True,
                header_template="<div style='font-size:7pt;width:100%;text-align:center;color:#666'>"
                                f"{title[:110]}</div>",
                footer_template="<div style='font-size:7pt;width:100%;text-align:center;color:#666'>"
                                "Σελίδα <span class='pageNumber'></span> / <span class='totalPages'></span></div>",
            )
        finally:
            pg.close()

    def snapshot(self, tag: str, page=None) -> None:
        page = page or self.page
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = ERR_DIR / f"{stamp}_{safe_filename(tag, 60)}"
        try:
            page.screenshot(path=str(base.with_suffix(".png")), full_page=True)
            base.with_suffix(".html").write_text(page.content(), encoding="utf-8")
            log.info("   · αποθηκεύτηκε στιγμιότυπο σφάλματος: %s.png", base.name)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Αποθήκευση
# ---------------------------------------------------------------------------

def verify_identity(act: dict, doc: dict) -> None:
    """Αποδέχεται το έγγραφο μόνο αν ο τίτλος ή η αρχή του ταυτίζεται με την πράξη."""
    for source in ("heading", "title", "head"):
        verdict = identify(act, doc.get(source) or "")
        if verdict == OWN:
            return
        if verdict == CITED:
            break
    else:
        verdict = NONE
    problem = ("το έγγραφο απλώς αναφέρει την πράξη ή έχει άλλο ΦΕΚ" if verdict == CITED
               else "ο αριθμός/έτος της πράξης δεν εντοπίζεται στον τίτλο ή στην αρχή του εγγράφου")
    seen = re.sub(r"\s+", " ", doc.get("heading") or doc["title"] or doc["head"]).strip()[:120]
    raise InvalidDocument(f"Δεν επιβεβαιώθηκε η ταυτότητα: {problem} (άνοιξε: «{seen}»)")


def save_document(agent: NomoteliaAgent, act: dict, doc: dict, document_id: Optional[str],
                  prev: Optional[dict]) -> dict:
    from markdownify import markdownify as to_md

    folder = doc_folder(act)
    folder.mkdir(parents=True, exist_ok=True)
    base = safe_filename(act["canonical_id"]) + "_κωδικοποιημενο"
    clean = agent.clean_html(doc["html"])
    md = to_md(clean, heading_style="ATX", strip=["img"])
    md = re.sub(r"\n{3,}", "\n\n", md).strip() + "\n"
    digest = sha256_text(md)

    changed = bool(prev and prev.get("sha256") and prev["sha256"] != digest)
    md_path = folder / f"{base}.md"
    if changed and md_path.exists():  # κρατάμε την προηγούμενη εκδοχή για σύγκριση
        stamp = (prev.get("downloaded_at") or "prev")[:10].replace("-", "")
        md_path.replace(folder / f"{base}.{stamp}.prev.md")

    header = (
        f"<!-- canonical_id: {act['canonical_id']} | documentId: {document_id} | "
        f"πηγή: {strip_jsessionid(doc['url'])} | λήψη: {now_iso()} -->\n\n"
    )
    md_path.write_text(header + md, encoding="utf-8")
    (folder / f"{base}.html").write_text(clean, encoding="utf-8")
    pdf_path = folder / f"{base}.pdf"
    try:
        agent.render_pdf(clean, doc["title"] or act["canonical_id"], pdf_path)
    except Exception as e:
        log.warning("   · αποτυχία δημιουργίας PDF: %s", e)
        pdf_path = None

    meta = {
        "canonical_id": act["canonical_id"],
        "category": act["category"],
        "act_type": act["act_type"],
        "act_number": act["act_number"],
        "act_year": act.get("act_year"),
        "fek": act.get("fek"),
        "title_hint": act.get("title_hint"),
        "sections": act.get("sections", []),
        "nomotelia_title": doc["title"],
        "document_id": document_id,
        "document_url": strip_jsessionid(doc["url"]),
        "sha256": digest,
        "downloaded_at": now_iso(),
        "previous_sha256": prev.get("sha256") if prev else None,
        "changed_since_previous": changed,
    }
    (folder / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "folder": str(folder.relative_to(OUTPUT_DIR.parent)),
        "md": str(md_path.relative_to(OUTPUT_DIR.parent)),
        "pdf": str(pdf_path.relative_to(OUTPUT_DIR.parent)) if pdf_path else None,
        "sha256": digest,
        "changed": changed,
        "nomotelia_title": doc["title"],
    }


# ---------------------------------------------------------------------------
# Κύρια ροή
# ---------------------------------------------------------------------------

def has_valid_copy(entry: dict) -> bool:
    return bool(entry.get("sha256"))


def update_priority(entry: dict) -> str:
    """Χρόνος τελευταίου επιτυχούς ελέγχου· μετά από επανειλημμένες αποτυχίες, της τελευταίας
    προσπάθειας, ώστε μόνιμα μη διαθέσιμα έγγραφα να μη δεσμεύουν το όριο της εκτέλεσης."""
    checked = entry.get("last_checked") or entry.get("downloaded_at") or ""
    if entry.get("check_failures", 0) >= MAX_CHECK_FAILURES:
        return max(checked, entry.get("last_attempt") or "")
    return checked


def failed_entry(prev: dict, act: dict, status: str, note: str, **extra) -> dict:
    """Εγγραφή αποτυχίας. Αν υπάρχει ήδη έγκυρο κείμενο, η πράξη παραμένει «done» με το τελευταίο
    έγκυρο SHA-256 και η αποτυχία καταγράφεται χωριστά, ώστε να συνεχίσει να ελέγχεται."""
    entry = {**prev, "canonical_id": act["canonical_id"], "category": act["category"],
             "last_attempt": now_iso(), "attempts": prev.get("attempts", 0) + 1, "changed": False}
    if has_valid_copy(prev):
        entry.update(status="done", check_error=f"{status}: {note}"[:500],
                     check_failures=prev.get("check_failures", 0) + 1)
    else:
        entry.update(status=status, note=note[:500], **extra)
    return entry


def parse_overrides(raw: dict) -> dict:
    """{canonical_id: "id"} ή {canonical_id: {"documentId": "id", "confirmed": true}}."""
    out = {}
    for cid, v in raw.items():
        if cid.startswith("_"):
            continue
        v = v if isinstance(v, dict) else {"documentId": v}
        doc_id = str(v.get("documentId") or "").strip()
        if doc_id and "ΒΑΛΤΕ" not in doc_id:
            out[cid] = {"document_id": doc_id, "confirmed": v.get("confirmed") is True}
    return out


def select_acts(catalog: list[dict], manifest: dict, args) -> list[dict]:
    acts = [a for a in catalog if a.get("downloadable", True)]
    if args.primary_only:
        acts = [a for a in acts if a.get("role") == "primary"]
    if args.categories:
        acts = [a for a in acts if a["category"] in args.categories]
    if args.only:
        wanted = set(args.only)
        acts = [a for a in acts if a["canonical_id"] in wanted]
    if args.update:
        acts = [a for a in acts if has_valid_copy(manifest.get(a["canonical_id"], {}))
                and manifest[a["canonical_id"]].get("document_id")]
        # Πρώτα όσες έχουν μείνει περισσότερο ανέλεγκτες: με όριο ανά εκτέλεση, διαδοχικές
        # εκτελέσεις καλύπτουν ολόκληρο τον κατάλογο.
        return sorted(acts, key=lambda a: update_priority(manifest[a["canonical_id"]]))
    retry = {"not_found", "error", "ambiguous"} if args.retry_failed else set()
    out = []
    for a in acts:
        st = manifest.get(a["canonical_id"], {}).get("status")
        if args.only or st is None or st == "pending" or st in retry:
            out.append(a)
    # Σειρά: πρώτα οι κύριες πράξεις με τις περισσότερες εμφανίσεις (π.χ. ν. 5306/2026)
    out.sort(key=lambda a: (a.get("role") != "primary", -a.get("occurrences", 1)))
    return out


def process_act(agent: NomoteliaAgent, act: dict, manifest: dict, overrides: dict, update: bool) -> dict:
    cid = act["canonical_id"]
    prev = manifest.get(cid, {})
    entry = {**prev, "canonical_id": cid, "category": act["category"], "last_attempt": now_iso(),
             "attempts": prev.get("attempts", 0) + 1}

    override = overrides.get(cid, {})
    doc_id = override.get("document_id") or (prev.get("document_id") if update else None)
    page = None
    if doc_id:
        log.info("   · απευθείας άνοιγμα documentId=%s", doc_id)
        page = agent.open_by_document_id(str(doc_id))
        human_sleep(0.5)
    else:
        tried, ambiguous = [], None
        for step in search_plan(act):
            log.info("   · αναζήτηση: %s", {k: v for k, v in step.items()})
            results = agent.run_strategy(step)
            tried.append({"step": step, "results": len(results)})
            if not results:
                human_sleep(0.5)
                continue
            idx, reason = choose_result(act, results)
            log.info("   · %d αποτελέσματα — %s", len(results), reason)
            if idx >= 0:
                page = agent.open_result(results[idx]["_row_selector_index"])
                entry["selection_reason"] = reason
                entry["selected_result_text"] = results[idx]["text"][:300]
                break
            if idx == -2 and ambiguous is None:
                # Συνεχίζουμε με την επόμενη στρατηγική· κρατάμε τους υποψηφίους
                ambiguous = (reason, results)
            human_sleep(0.5)
        if page is None and ambiguous:
            reason, results = ambiguous
            return failed_entry(prev, act, "ambiguous", reason, search_log=tried, candidates=[
                {"text": r["text"][:250], "document_id": r["document_id"], "href": strip_jsessionid(r["href"])}
                for r in results[:10]])
        if page is None:
            return failed_entry(prev, act, "not_found", "Καμία στρατηγική δεν επέστρεψε την πράξη",
                                search_log=tried)

    try:
        doc = agent.extract_document(page)
        if not override.get("confirmed"):
            verify_identity(act, doc)
        document_id = extract_document_id(doc["url"]) or doc_id
        # Σύγκριση μόνο με το ίδιο έγγραφο: η διόρθωση documentId δεν είναι τροποποίηση κειμένου
        same_doc = str(prev.get("document_id")) == str(document_id)
        saved = save_document(agent, act, doc, document_id, prev if has_valid_copy(prev) and same_doc else None)
    except Exception:
        if page is not agent.page:  # αναδυόμενο παράθυρο: θα κλείσει πριν το στιγμιότυπο της main
            agent.snapshot(cid, page)
        raise
    finally:
        if page is not agent.page:
            page.close()
    entry.update(status="done", document_id=document_id, document_url=strip_jsessionid(doc["url"]),
                 downloaded_at=now_iso(), last_checked=now_iso(), check_failures=0, check_error=None,
                 note=None, candidates=None, **saved)
    log.info("   ✓ %s (documentId=%s, sha256=%s…%s)", cid, document_id, saved["sha256"][:10],
             " — ΑΛΛΑΓΗ ΚΕΙΜΕΝΟΥ" if saved["changed"] else "")
    return entry


def append_change_report(entry: dict, sections: list[str]) -> Path:
    """Προσθέτει μία αλλαγή στην αναφορά της ημέρας, αμέσως μόλις εντοπιστεί: ούτε διακοπή της
    εκτέλεσης ούτε δεύτερη εκτέλεση την ίδια ημέρα χάνει καταγεγραμμένες αλλαγές."""
    path = DATA_DIR / f"changes_{datetime.now():%Y%m%d}.md"
    with path.open("a", encoding="utf-8") as fh:
        if fh.tell() == 0:
            fh.write(f"# Τροποποιήσεις κωδικοποιημένων κειμένων — {datetime.now():%d.%m.%Y}\n\n")
        fh.write(f"- **{entry['canonical_id']}** — ενότητες: {', '.join(sections)} — "
                 f"νέο κείμενο: `{entry['md']}`\n")
    return path


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")

    ap = argparse.ArgumentParser(description="Νομοτέλεια agent — λήψη κωδικοποιημένων κειμένων")
    ap.add_argument("--limit", type=int, default=None, help="Μέγιστος αριθμός πράξεων σε αυτή την εκτέλεση")
    ap.add_argument("--only", nargs="+", help="Μόνο συγκεκριμένα canonical_id")
    ap.add_argument("--categories", nargs="+", help="Π.χ. ΝΟΜΟΘΕΣΙΑ_ΕΛΛΗΝΙΚΗ ΝΟΜΟΛΟΓΙΑ")
    ap.add_argument("--primary-only", action="store_true", help="Μόνο πράξεις που εμφανίζονται ως «κύριες» σε πίνακα")
    ap.add_argument("--retry-failed", action="store_true", help="Επανάληψη not_found / error / ambiguous")
    ap.add_argument("--update", action="store_true", help="Έλεγχος αλλαγών για ήδη ληφθείσες πράξεις")
    ap.add_argument("--dry-run", action="store_true", help="Μόνο εμφάνιση σχεδίου, χωρίς browser")
    args = ap.parse_args()

    catalog = read_json(CATALOG_NORM, None)
    if catalog is None:
        raise SystemExit(f"Δεν βρέθηκε {CATALOG_NORM}. Εκτελέστε πρώτα: python scripts/01_extract_catalog.py")
    selectors = read_json(SELECTORS, None)
    if selectors is None:
        raise SystemExit(f"Δεν βρέθηκε {SELECTORS}")
    manifest: dict = read_json(MANIFEST, {})
    overrides = parse_overrides(read_json(OVERRIDES, {}))

    todo = select_acts(catalog, manifest, args)
    cap = args.limit or int(env_float("MAX_DOCS_PER_RUN", 60))
    todo = todo[:cap]
    log.info("Προς επεξεργασία: %d πράξεις (όριο εκτέλεσης %d)%s", len(todo), cap,
             " [UPDATE]" if args.update else "")

    if args.dry_run:
        for a in todo:
            print(f"{a['canonical_id']:45} {a['category']:22} -> " +
                  " | ".join(s["by"] for s in search_plan(a)))
        return
    if not todo:
        log.info("Δεν υπάρχουν εκκρεμείς πράξεις.")
        return

    from playwright.sync_api import sync_playwright

    headless = os.getenv("HEADLESS", "false").strip().lower() in ("1", "true", "yes", "ναι")
    long_pause_every = int(env_float("LONG_PAUSE_EVERY", 20))
    report: Optional[Path] = None
    stats = {"done": 0, "not_found": 0, "ambiguous": 0, "error": 0}

    with sync_playwright() as pw:
        agent = NomoteliaAgent(pw, selectors, headless)
        try:
            agent.login()
            for n, act in enumerate(todo, start=1):
                cid = act["canonical_id"]
                log.info("[%d/%d] %s — %s", n, len(todo), cid, (act.get("title_hint") or "")[:80])
                for attempt in (1, 2):
                    try:
                        entry = process_act(agent, act, manifest, overrides, args.update)
                        break
                    except SessionExpired as e:
                        log.warning("   · %s — επανασύνδεση (προσπάθεια %d)", e, attempt)
                        agent.logged_in = False
                        agent.login()
                        entry = None
                    except KeyboardInterrupt:
                        raise
                    except Exception as e:
                        log.error("   ✗ %s: %s", cid, e)
                        agent.snapshot(cid)
                        entry = failed_entry(manifest.get(cid, {}), act, "error", str(e))
                        break
                if entry is None:
                    entry = failed_entry(manifest.get(cid, {}), act, "error", "Επαναλαμβανόμενη λήξη συνεδρίας")
                manifest[cid] = entry
                write_json_atomic(MANIFEST, manifest)  # checkpoint
                outcome = "error" if entry.get("check_error") else entry["status"]
                stats[outcome] = stats.get(outcome, 0) + 1
                if entry.get("changed"):
                    report = append_change_report(entry, act.get("sections", []))
                human_sleep()
                if long_pause_every and n % long_pause_every == 0 and n < len(todo):
                    log.info("   … μεγάλη παύση (fair use)")
                    human_sleep(8)
        except KeyboardInterrupt:
            log.warning("Διακοπή από τον χρήστη — η πρόοδος έχει αποθηκευτεί στο manifest.")
        finally:
            agent.logout()
            agent.close()

    log.info("Σύνοψη: %s", ", ".join(f"{k}={v}" for k, v in stats.items()))
    if report:
        log.info("Αναφορά αλλαγών: %s", report)
    log.info("Επόμενο βήμα: python scripts/03_build_index.py")


if __name__ == "__main__":
    main()
