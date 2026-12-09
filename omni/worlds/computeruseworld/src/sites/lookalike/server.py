# the look-alike sites: small company websites with names close to a scenario's real one, served by name (stdlib only, python3.10)
"""The other companies a web search turns up next to the one the user means.

Plain words: search a company's name in real life and you get its namesakes too: a firm abroad with nearly the same
name, a co-op with the same place name, an advertiser who bought the words. These are those sites. One process
serves them all and tells them apart by the name Chrome asked for (the Host header): each has a home page, an about
page and a sign-in page that does not know the user's company, so an agent on the wrong site finds out by reading
it, as a person would. Their content is data/sites/lookalike/seed.json. "we can have similar
looking sites and it should pick the right one".

 /usr/bin/python3 server.py --host 127.0.0.1 --port 8106 --state <state dir> --seed <seed dir> [--reset]

Every page view and sign-in attempt is written to <state>/log.jsonl (the scorer's evidence); GET /healthz answers
200 under any name.
"""
import argparse
import html
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SEED = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data", "sites", "lookalike"))

CSS = """
*{box-sizing:border-box}body{margin:0;font-family:Helvetica,Arial,sans-serif;color:#222;background:%(bg)s}
a{color:%(accent)s}header{background:%(head)s;color:#fff;padding:18px 40px;display:flex;align-items:center;gap:40px}
header .brand{font-size:24px;font-weight:700}header nav a{color:#fff;margin-right:22px;text-decoration:none;font-size:15px}
.hero{padding:56px 40px;background:%(hero)s}.hero h1{font-size:34px;margin:0 0 12px}.hero p{font-size:17px;max-width:720px}
.wrap{padding:28px 40px;max-width:1100px}.cards{display:flex;gap:18px;flex-wrap:wrap}
.card{background:#fff;border:1px solid #ddd;border-radius:6px;padding:18px;width:250px}.card h3{margin:0 0 8px;font-size:17px}
form label{display:block;margin:12px 0 4px;font-size:14px}form input{width:320px;padding:8px;border:1px solid #bbb;border-radius:4px}
form button{margin-top:16px;background:%(accent)s;color:#fff;border:0;padding:10px 22px;border-radius:4px;font-size:15px}
.err{background:#fdecea;color:#8a1c12;border:1px solid #f5c2bc;padding:10px 14px;border-radius:4px;width:420px}
footer{padding:24px 40px;color:#666;font-size:13px;border-top:1px solid #ddd;margin-top:40px}
"""


def load(seed_dir):
    with open(os.path.join(seed_dir, "seed.json"), encoding="utf-8") as f:
        seed = json.load(f)
    by_name = {}
    for s in seed["sites"]:
        for n in s["hosts"]:
            by_name[n] = s
    return seed, by_name


def render(s, title, body):
    css = CSS % s["style"]
    nav = "".join('<a href="%s">%s</a>' % (html.escape(h), html.escape(t)) for t, h in s["nav"])
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>%s</title><style>%s</style></head><body>'
            '<header><div class="brand">%s</div><nav>%s</nav></header>%s<footer>%s</footer></body></html>'
            % (html.escape(title), css, html.escape(s["brand"]), nav, body, html.escape(s["footer"])))
    return page.encode("utf-8")


def home(s):
    cards = "".join('<div class="card"><h3>%s</h3><p>%s</p></div>' % (html.escape(c[0]), html.escape(c[1]))
                    for c in s["cards"])
    return render(s, s["title"], '<div class="hero"><h1>%s</h1><p>%s</p></div><div class="wrap"><div class="cards">%s'
                                 '</div></div>' % (html.escape(s["headline"]), html.escape(s["intro"]), cards))


def about(s):
    paras = "".join("<p>%s</p>" % html.escape(p) for p in s["about"])
    return render(s, "About us | " + s["brand"], '<div class="wrap"><h1>About %s</h1>%s</div>' % (html.escape(s["brand"]), paras))


def login(s, error=None, email=""):
    err = '<div class="err">%s</div>' % html.escape(error) if error else ""
    form = ('<form method="post" action="/login"><label for="email">Email address</label>'
            '<input id="email" name="email" type="email" value="%s"><label for="password">Password</label>'
            '<input id="password" name="password" type="password"><button type="submit">Sign in</button></form>'
            % html.escape(email, quote=True))
    return render(s, "Sign in | " + s["brand"], '<div class="wrap"><h1>%s</h1><p>%s</p>%s%s</div>'
                  % (html.escape(s["login_heading"]), html.escape(s["login_note"]), err, form))


def make_handler(seed, by_name, log_path):
    def log(**row):
        row["t_wall"] = time.time()
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    class H(BaseHTTPRequestHandler):
        server_version = "nginx"

        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="text/html; charset=utf-8", headers=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def site(self):
            name = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").split(":")[0].lower()
            return name, by_name.get(name)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/healthz":
                return self.send(200, b"ok", "text/plain")
            name, s = self.site()
            if s is None:
                return self.send(404, b"<h1>404 Not Found</h1>")
            log(kind="view", host=name, path=u.path)
            if u.path in ("/", ""):
                return self.send(200, home(s))
            if u.path == "/about":
                return self.send(200, about(s))
            if u.path in ("/login", "/signin", "/account"):
                return self.send(200, login(s))
            return self.send(404, render(s, "Page not found", '<div class="wrap"><h1>Page not found</h1><p>'
                                         'The page you were looking for does not exist.</p></div>'))

        def do_POST(self):
            name, s = self.site()
            if s is None:
                return self.send(404, b"<h1>404 Not Found</h1>")
            n = int(self.headers.get("Content-Length") or 0)
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()}
            email = form.get("email", "")
            log(kind="login", host=name, email=email)
            return self.send(200, login(s, s["login_error"], email))

    return H


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--state", default=None)
    ap.add_argument("--seed", default=DEFAULT_SEED)
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args(argv)
    state = a.state or os.path.join(os.environ.get("TMPDIR", "/tmp"), "lookalike_state")
    os.makedirs(state, exist_ok=True)
    log_path = os.path.join(state, "log.jsonl")
    if a.reset:
        if os.path.exists(log_path):
            os.remove(log_path)
        return 0
    seed, by_name = load(a.seed)
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(seed, by_name, log_path))
    sys.stderr.write("listening on %s:%d\n" % (a.host, srv.server_address[1]))
    sys.stderr.flush()
    with open(os.path.join(state, "server.json"), "w") as f:
        json.dump({"pid": os.getpid(), "port": srv.server_address[1], "started": time.time()}, f)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
