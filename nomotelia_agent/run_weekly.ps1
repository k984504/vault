# Εβδομαδιαίος έλεγχος τροποποιήσεων (π.χ. κάθε Δευτέρα 07:40 μέσω Task Scheduler).
# Δεν επαναλαμβάνει αναζητήσεις: ανοίγει απευθείας τα documentId του manifest.json.
Set-Location -Path $PSScriptRoot
.\.venv\Scripts\Activate.ps1
$env:HEADLESS = "true"
python scripts\02_nomotelia_agent.py --update
python scripts\03_build_index.py
