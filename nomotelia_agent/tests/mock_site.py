"""
Τοπικός ψευδο-διακομιστής (mock) με συμπεριφορά τύπου Apache Wicket, για δοκιμή του
agent χωρίς σύνδεση στη Νομοτέλεια:
  * login με cookie JSESSIONID και ;jsessionid= στο URL ανακατεύθυνσης
  * ονόματα πεδίων με πρόθεμα container (searchPanel:form:arithmos)
  * δυναμικά id (#id1a, #id2b) που αλλάζουν ανά αίτημα
  * σύνδεσμοι αποτελεσμάτων document?N&documentId=...
  * ΦΕΚ Β' με πολλές αποφάσεις (απαιτεί disambiguation)
ΔΕΝ αναπαράγει το πραγματικό περιεχόμενο ή τη διάταξη της Νομοτέλειας.
"""
from __future__ import annotations

import random
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DOCS = {
    "1001": {"title": "Ν. 5306/2026 — Κώδικας Χωροταξίας και Πολεοδομίας (ΦΕΚ Α' 88/08.06.2026) [Κωδικοποιημένο]",
             "type": "Νόμος", "number": "5306", "year": "2026", "fek": ("Α", "88", "2026"),
             "body": "<h2>Άρθρο 1</h2><p>Σκοπός του Κώδικα.</p><h2>Άρθρο 273</h2><p>Μεταβατικές διατάξεις.</p>"},
    "1002": {"title": "Ν. 5317/2026 — Τροποποίηση του ν. 5306/2026 (ΦΕΚ Α' 108/10.07.2026)",
             "type": "Νόμος", "number": "5317", "year": "2026", "fek": ("Α", "108", "2026"),
             "body": "<h2>Άρθρο 133</h2><p>Παράταση έως 30.06.2027.</p>"},
    "2001": {"title": "Υπουργική Απόφαση ΥΠΕΝ/ΔΑΟΚΑ/66006/2360/16.06.2023 — Έγκριση Κτιριοδομικού Κανονισμού",
             "type": "Υπουργική Απόφαση", "number": "66006/2360", "year": "2023", "fek": ("Β", "3985", "2023"),
             "body": "<h2>Άρθρο 1</h2><p>Ορισμοί.</p>"},
    "2002": {"title": "Υπουργική Απόφαση 12345/2023 — Άσχετη απόφαση στο ίδιο ΦΕΚ Β' 3985/2023",
             "type": "Υπουργική Απόφαση", "number": "12345", "year": "2023", "fek": ("Β", "3985", "2023"),
             "body": "<p>Άσχετο.</p>"},
    "3001": {"title": "ΣτΕ Ολ. 146/2025 — Κίνητρα ΝΟΚ", "court": "Συμβούλιο της Επικρατείας",
             "number": "146", "year": "2025", "body": "<p>Σκεπτικό απόφασης.</p>"},
}

SESSIONS: set[str] = set()
STATE = {"version": 1}


def _id() -> str:
    return f"id{random.randint(1, 999):x}"


def page(title: str, body: str, logged: bool) -> bytes:
    nav = ""
    if logged:
        nav = (f"<nav><a id='{_id()}' href='/nservice22/search?{STATE['version']}'>Αναζήτηση Νομοθεσίας</a> "
               f"<a id='{_id()}' href='/nservice22/jsearch'>Αναζήτηση Νομολογίας</a> "
               f"<a id='{_id()}' href='/nservice22/logout'>Έξοδος</a></nav>")
    html = (f"<!DOCTYPE html><html lang='el'><head><meta charset='utf-8'><title>{title}</title></head>"
            f"<body>{nav}{body}</body></html>")
    return html.encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # σιωπηλό
        pass

    def _session(self):
        c = self.headers.get("Cookie", "")
        for part in c.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "JSESSIONID" and v in SESSIONS:
                return v
        return None

    def _send(self, body: bytes, status=200, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, loc, headers=None):
        self.send_response(302)
        self.send_header("Location", loc)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path.split(";")[0]
        qs = parse_qs(u.query)
        sid = self._session()
        STATE["version"] += 1

        if path == "/nservice22/login":
            form = (f"<form method='post' action='/nservice22/login'>"
                    f"<input id='{_id()}' type='text' name='loginPanel:loginForm:username'>"
                    f"<input id='{_id()}' type='password' name='loginPanel:loginForm:password'>"
                    f"<button type='submit'>Είσοδος</button></form>")
            return self._send(page("Είσοδος", form, False))
        if not sid:
            return self._redirect("/nservice22/login")
        if path == "/nservice22/logout":
            SESSIONS.discard(sid)
            return self._redirect("/nservice22/login", {"Set-Cookie": "JSESSIONID=; Max-Age=0; Path=/"})
        if path in ("/nservice22/home", "/nservice22/"):
            return self._send(page("Αρχική", "<h1>Καλώς ήρθατε</h1>", True))
        if path == "/nservice22/search":
            opts = "".join(f"<option>{t}</option>" for t in ("", "Νόμος", "Προεδρικό Διάταγμα", "Υπουργική Απόφαση", "Εγκύκλιος"))
            iss = "".join(f"<option value='{v}'>{v}'</option>" for v in ("", "Α", "Β", "Δ"))
            form = (f"<form method='get' action='/nservice22/results'>"
                    f"<select id='{_id()}' name='searchPanel:form:eidos'>{opts}</select>"
                    f"<input id='{_id()}' name='searchPanel:form:arithmos'>"
                    f"<input id='{_id()}' name='searchPanel:form:etos'>"
                    f"<select id='{_id()}' name='searchPanel:form:teuxos'>{iss}</select>"
                    f"<input id='{_id()}' name='searchPanel:form:fekNumber'>"
                    f"<input id='{_id()}' name='searchPanel:form:fekYear'>"
                    f"<input id='{_id()}' name='searchPanel:form:freeText'>"
                    f"<button type='submit'>Αναζήτηση</button></form>")
            return self._send(page("Αναζήτηση Νομοθεσίας", form, True))
        if path == "/nservice22/jsearch":
            form = (f"<form method='get' action='/nservice22/jresults'>"
                    f"<select name='jPanel:form:court'><option></option><option>Συμβούλιο της Επικρατείας</option></select>"
                    f"<input name='jPanel:form:arithmos'><input name='jPanel:form:etos'>"
                    f"<button type='submit'>Αναζήτηση</button></form>")
            return self._send(page("Αναζήτηση Νομολογίας", form, True))
        if path in ("/nservice22/results", "/nservice22/jresults"):
            g = {k.split(":")[-1]: v[0] for k, v in qs.items()}
            hits = []
            for did, d in DOCS.items():
                if path.endswith("jresults"):
                    if "court" not in d:
                        continue
                    if g.get("arithmos") and g["arithmos"] != d["number"]:
                        continue
                    if g.get("etos") and g["etos"] != d["year"]:
                        continue
                    hits.append(did)
                    continue
                if "court" in d:
                    continue
                if g.get("fekNumber"):
                    if d["fek"][1] == g["fekNumber"] and d["fek"][0] == g.get("teuxos", d["fek"][0]):
                        hits.append(did)
                    continue
                if g.get("arithmos"):
                    if g["arithmos"] == d["number"] and (not g.get("etos") or g["etos"] == d["year"]):
                        hits.append(did)
                    continue
                if g.get("freeText") and g["freeText"].split("/")[0].split()[-1] in d["title"]:
                    hits.append(did)
            if not hits:
                return self._send(page("Αποτελέσματα", "<p>Δεν βρέθηκαν αποτελέσματα</p>", True))
            rows = "".join(
                f"<tr><td><a id='{_id()}' href='./document?{STATE['version']}&documentId={h}'>{DOCS[h]['title']}</a></td></tr>"
                for h in hits)
            return self._send(page("Αποτελέσματα", f"<table class='results'><tbody>{rows}</tbody></table>", True))
        if path == "/nservice22/document":
            did = qs.get("documentId", [""])[0]
            d = DOCS.get(did)
            if not d:
                return self._send(page("Σφάλμα", "<p>Page Expired</p>", True))
            body = (f"<div class='toolbar'><a href='#'>Κωδικοποιημένο κείμενο</a> <button>Εκτύπωση</button></div>"
                    f"<div class='document-body'><h1>{d['title']}</h1>{d['body']}"
                    f"<script>var x=1;</script></div>")
            return self._send(page(d["title"], body, True))
        return self._send(page("404", "<p>Not found</p>", bool(sid)), 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        data = parse_qs(self.rfile.read(n).decode("utf-8"))
        user = data.get("loginPanel:loginForm:username", [""])[0]
        pwd = data.get("loginPanel:loginForm:password", [""])[0]
        if user == "testuser" and pwd == "testpass":
            sid = secrets.token_hex(8)
            SESSIONS.add(sid)
            return self._redirect(f"/nservice22/home;jsessionid={sid}",
                                  {"Set-Cookie": f"JSESSIONID={sid}; Path=/"})
        return self._send(page("Είσοδος", "<p class='feedbackPanelERROR'>Λάθος στοιχεία</p>", False))


def serve(port: int = 0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


if __name__ == "__main__":
    s = serve(8765)
    print("Mock Νομοτέλεια στο http://127.0.0.1:8765/nservice22/login (testuser/testpass)")
    s.serve_forever()
