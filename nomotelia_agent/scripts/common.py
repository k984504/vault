"""Κοινές ρυθμίσεις διαδρομών, logging και βοηθητικές συναρτήσεις όλων των σταδίων."""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path

# Όλες οι διαδρομές είναι σχετικές με τη ρίζα του project (nomotelia_agent/),
# ανεξάρτητα από τον φάκελο από τον οποίο εκτελείται το script.
ROOT = Path(os.getenv("NOMOTELIA_AGENT_ROOT", Path(__file__).resolve().parent.parent))

INPUT_DIR = ROOT / "input"
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
LOG_DIR = ROOT / "logs"
ERR_DIR = LOG_DIR / "errors"
OUTPUT_DIR = ROOT / "output"

CATALOG_RAW = DATA_DIR / "catalog_raw.json"
CATALOG_NORM = DATA_DIR / "catalog_normalized.json"
CATALOG_REVIEW = DATA_DIR / "catalog_review.csv"
MANIFEST = DATA_DIR / "manifest.json"
SELECTORS = CONFIG_DIR / "selectors.json"

CATEGORY_FOLDERS = {
    "ΝΟΜΟΘΕΣΙΑ_ΕΛΛΗΝΙΚΗ": "01_ΝΟΜΟΘΕΣΙΑ_ΕΛΛΗΝΙΚΗ",
    "ΕΓΚΥΚΛΙΟΣ_ΕΓΓΡΑΦΟ": "02_ΕΓΚΥΚΛΙΟΙ_ΕΓΓΡΑΦΑ",
    "ΝΟΜΟΛΟΓΙΑ": "03_ΝΟΜΟΛΟΓΙΑ",
    "ΕΥΡΩΠΑΙΚΟ_ΔΙΚΑΙΟ": "04_ΕΥΡΩΠΑΙΚΟ_ΔΙΚΑΙΟ",
    # Τα πρότυπα ΕΛΟΤ/ΤΟΤΕΕ δεν υπάρχουν στη Νομοτέλεια: δεν κατεβαίνουν.
}


def ensure_dirs() -> None:
    for d in (INPUT_DIR, CONFIG_DIR, DATA_DIR, LOG_DIR, ERR_DIR, OUTPUT_DIR):
        d.mkdir(parents=True, exist_ok=True)


def setup_logging(name: str) -> logging.Logger:
    ensure_dirs()
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.FileHandler(LOG_DIR / "run.log", encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    # Κονσόλα Windows: εξασφάλιση UTF-8 για ελληνικούς χαρακτήρες
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    return logger


def read_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def write_json_atomic(path: Path, data) -> None:
    """Ατομική εγγραφή (tmp + replace): ένα Ctrl+C δεν καταστρέφει το manifest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def safe_filename(name: str, max_len: int = 100) -> str:
    """Όνομα αρχείου/φακέλου ασφαλές για Windows (χωρίς <>:"/\\|?* και τελικές τελείες)."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\s]+', "_", name)
    name = re.sub(r"_+", "_", name).strip("._ ")
    return name[:max_len] or "unnamed"


def find_input_docx() -> Path:
    """Επιστρέφει το (μοναδικό ή νεότερο) .docx του φακέλου input/."""
    cands = sorted(
        (p for p in INPUT_DIR.glob("*.docx") if not p.name.startswith("~$")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not cands:
        raise FileNotFoundError(
            f"Δεν βρέθηκε .docx στον φάκελο {INPUT_DIR}. Αντιγράψτε εκεί τον Κώδικα Αναφοράς."
        )
    return cands[0]
