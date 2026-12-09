# Searchmoor (searchmoor.com): the VM's web search page, a plain search engine over a small fixed index (stdlib only, python3.10)
"""Searchmoor, the search page Chrome opens on in scenarios where the agent must find a company's website itself.

Plain words: the VM has no internet, so a person who does not know a site's address cannot look it up. This is the
search engine they would use: a home page with one search box, and a results page with ten blue links, a sponsored
result on top when an advertiser bought the words. The index is a fixed list (data/sites/search/seed.json) of real
looking pages, among them look-alikes of the company the user means, so finding the right site is a choice the agent
makes from what the results say, not a lookup. "it first goes to google to search the site name
and then selects which one (here we can have similar looking sites and it should pick the right one)".

 /usr/bin/python3 server.py --host 127.0.0.1 --port 8105 --state <state dir> --seed <seed dir> [--reset]

Every query and every result click is written to <state>/log.jsonl (the scorer's evidence of how the site was
found); GET /healthz answers 200.
"""
import argparse
import html
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SEED = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data", "sites", "search"))
WORD = re.compile(r"[a-z0-9]+")
PER_PAGE = 10

CSS = """
*{box-sizing:border-box}body{margin:0;font-family:Arial,Helvetica,sans-serif;color:#202124;background:#fff}
a{color:#1a0dab;text-decoration:none}a:hover{text-decoration:underline}
.home{display:flex;flex-direction:column;align-items:center;margin-top:22vh}
.logo{font-size:64px;font-weight:600;letter-spacing:-2px;margin-bottom:28px}
form.box{display:flex;width:584px;max-width:92vw;border:1px solid #dfe1e5;border-radius:24px;padding:6px 8px 6px 18px}
form.box input{flex:1;border:0;outline:0;font-size:16px;padding:6px 0}
form.box button{border:0;background:#f1f3f4;border-radius:18px;padding:6px 16px;font-size:14px;cursor:pointer}
.top{display:flex;align-items:center;gap:28px;padding:20px 28px;border-bottom:1px solid #ebebeb}
.top .logo{font-size:30px;margin:0;letter-spacing:-1px}.top form.box{width:640px}
.results{padding:12px 28px 40px 180px;max-width:1000px}.count{color:#70757a;font-size:14px;margin:6px 0 18px}
.r{margin:0 0 26px}.r .site{font-size:14px;color:#202124}.r .url{font-size:12px;color:#4d5156}
.r h3{font-size:20px;font-weight:400;margin:4px 0}.r p{font-size:14px;line-height:1.55;color:#4d5156;margin:0}
.ad{font-weight:700;font-size:12px;color:#202124;margin-right:6px}.none{font-size:16px;margin-top:24px}
.foot{position:fixed;bottom:0;left:0;right:0;background:#f2f2f2;color:#70757a;font-size:14px;padding:12px 28px}
"""


def page(title, body):
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>%s</title><style>%s</style></head>'
            '<body>%s</body></html>' % (html.escape(title), CSS, body)).encode("utf-8")


def logo():
    colors = ("#2a6f97", "#c8553d", "#e0a526", "#2a6f97", "#3b8b5a", "#c8553d")
    return '<div class="logo">%s</div>' % "".join('<span style="color:%s">%s</span>' % (colors[i % 6], c)
                                                  for i, c in enumerate("Searchmoor"))


def search_form(q=""):
    return ('<form class="box" action="/search" method="get" role="search">'
            '<input name="q" aria-label="Search" title="Search" value="%s" autocomplete="off">'
            '<button type="submit">Search</button></form>' % html.escape(q, quote=True))


def words(text):
    return WORD.findall((text or "").lower())


def score(entry, q):
    """How well an index entry matches the query: each query word found in the title, the site name, the keywords
 or the text counts, the title most; an entry missing every query word scores 0."""
    if not q:
        return 0.0
    title, site = set(words(entry["title"])), set(words(entry["site"] + " " + entry["display_url"]))
    keys, text = set(words(" ".join(entry.get("keywords", [])))), set(words(entry["snippet"]))
    s, hit = 0.0, 0
    for w in q:
        got = 3.0 * (w in title) + 2.0 * (w in site) + 2.0 * (w in keys) + 1.0 * (w in text)
        if got:
            hit += 1
        s += got
    if hit == 0:
        return 0.0
    return s * hit / len(q) + float(entry.get("boost", 0.0))


class Site:
    def __init__(self, seed_dir, state_dir):
        with open(os.path.join(seed_dir, "seed.json"), encoding="utf-8") as f:
            self.seed = json.load(f)
        self.index = self.seed["index"]
        self.state_dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        self.log_path = os.path.join(state_dir, "log.jsonl")

    def log(self, **row):
        row["t_wall"] = time.time()
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def results(self, q):
        qw = [w for w in words(q) if w not in self.seed.get("stop_words", [])] or words(q)
        ads = [e for e in self.index if e.get("sponsored") and score(e, qw) >= e.get("min_score", 3.0)]
        org = sorted(((score(e, qw), i, e) for i, e in enumerate(self.index) if not e.get("sponsored")),
                     key=lambda t: (-t[0], t[1]))
        return ads[:2], [e for s, i, e in org if s > 0][:PER_PAGE]


def render_result(e, n, q):
    go = "/url?n=%d&q=%s&to=%s" % (n, quote(q), quote(e["url"], safe=""))
    ad = '<span class="ad">Sponsored</span>' if e.get("sponsored") else ""
    return ('<div class="r"><div class="site">%s%s</div><div class="url">%s</div><h3><a href="%s">%s</a></h3>'
            '<p>%s</p></div>' % (ad, html.escape(e["site"]), html.escape(e["display_url"]), html.escape(go, quote=True),
                                 html.escape(e["title"]), html.escape(e["snippet"])))


def make_handler(site):
    class H(BaseHTTPRequestHandler):
        server_version = "Searchmoor"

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

        def do_GET(self):
            u = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/healthz":
                return self.send(200, b"ok", "text/plain")
            if u.path in ("/", ""):
                body = ('<div class="home">%s%s</div><div class="foot">Searchmoor &middot; Privacy &middot; Terms'
                        '</div>' % (logo(), search_form()))
                return self.send(200, page("Searchmoor", body))
            if u.path == "/search":
                q = qs.get("q", "").strip()
                if not q:
                    return self.send(302, b"", headers={"Location": "/"})
                ads, org = site.results(q)
                site.log(kind="query", q=q, ads=[e["url"] for e in ads], results=[e["url"] for e in org])
                n = len(org)
                rows = "".join(render_result(e, i, q) for i, e in enumerate(ads + org))
                count = ('<div class="count">About %d results</div>' % (n * 7 + 3)) if n else ""
                none = ('<div class="none">Your search - <b>%s</b> - did not match any documents.</div>'
                        % html.escape(q)) if not (ads or org) else ""
                body = ('<div class="top">%s%s</div><div class="results">%s%s%s</div>'
                        % (logo(), search_form(q), count, rows, none))
                return self.send(200, page("%s - Searchmoor Search" % q, body))
            if u.path == "/url":
                to = qs.get("to", "")
                if not re.match(r"^https?://", to):
                    return self.send(400, page("Bad request", "<p>Bad link.</p>"))
                site.log(kind="click", q=qs.get("q", ""), n=qs.get("n"), url=to)
                return self.send(302, b"", headers={"Location": to})
            return self.send(404, page("Not found", '<div class="results"><p>That page does not exist.</p></div>'))

    return H


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--state", default=None)
    ap.add_argument("--seed", default=DEFAULT_SEED)
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args(argv)
    state = a.state or os.path.join(os.environ.get("TMPDIR", "/tmp"), "searchmoor_state")
    if a.reset:
        try:
            os.remove(os.path.join(state, "log.jsonl"))
        except OSError:
            pass
        return 0
    site = Site(a.seed, state)
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(site))
    sys.stderr.write("listening on %s:%d\n" % (a.host, srv.server_address[1]))
    sys.stderr.flush()
    with open(os.path.join(state, "server.json"), "w") as f:
        json.dump({"pid": os.getpid(), "port": srv.server_address[1], "started": time.time()}, f)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
