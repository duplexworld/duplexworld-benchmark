# sitekit app: routing, requests, responses, sessions, sign-in, static files and the server loop
"""The request loop every site shares.

Plain words: a site declares its pages with `@app.get("/orders/<no>")`; this module turns each browser request into
a call to the right page function, keeps the signed-in session in a cookie, serves the CSS and images, answers
/healthz for the setup executor and hands /__state to the checker endpoint. One request is served at a time (the
sites have one user), on 127.0.0.1 only.
"""
import argparse
import html
import json
import mimetypes
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import traceback
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from . import VERSION as KIT_VERSION
from .db import Database
from . import state as state_mod

SESSION_COOKIE = "sid"  # the prefix; each site's cookie is "<site>_sid" (App.session_cookie)
_FORM_RX = re.compile(rb"<form(?![^>]*\bnovalidate\b)(?=[\s>])")
SIGNED_OUT_COOKIE = "signed_out"  # likewise "<site>_signed_out"


# section: request, response
class Request:
    def __init__(self, app, method, raw_path, headers, body, client_ip):
        self.app = app
        self.db = app.db
        self.method = method
        self.raw_path = raw_path
        parts = urlsplit(raw_path)
        self.path = parts.path or "/"
        self.query_string = parts.query
        self.query = parse_qs(parts.query, keep_blank_values=True)
        self.headers = headers
        self.client_ip = client_ip
        self.body = body or b""
        self.form = {}
        self.files = {}
        ctype = headers.get("Content-Type") or ""
        if method == "POST":
            if ctype.startswith("application/x-www-form-urlencoded"):
                self.form = parse_qs(self.body.decode("utf-8", "replace"), keep_blank_values=True)
            elif ctype.startswith("multipart/form-data"):
                self.form, self.files = parse_multipart(self.body, ctype)
        self.cookies = {}
        c = SimpleCookie()
        try:
            c.load(headers.get("Cookie") or "")
        except Exception:  # a malformed cookie header is ignored, as browsers do
            pass
        for k, m in c.items():
            self.cookies[k] = m.value
        self.session = None      # dict, loaded by the app
        self.sid = None
        self.account = None      # the signed-in account row, or None
        self.new_cookies = []

    def arg(self, name, default=""):
        v = self.query.get(name)
        return v[0].strip() if v else default

    def args(self, name):
        return [x for x in self.query.get(name, []) if x != ""]

    def field(self, name, default=""):
        v = self.form.get(name)
        return v[0].strip() if v else default

    def fields(self, name):
        return self.form.get(name, [])

    def int_arg(self, name, default=0, lo=None, hi=None):
        try:
            v = int(self.arg(name) or default)
        except ValueError:
            v = default
        if lo is not None:
            v = max(lo, v)
        if hi is not None:
            v = min(hi, v)
        return v

    def url_with(self, **changes):
        """This page's address with some query values changed (None removes one)."""
        q = {k: list(v) for k, v in self.query.items()}
        for k, v in changes.items():
            if v is None or v == "":
                q.pop(k, None)
            else:
                q[k] = [str(v)]
        qs = urlencode([(k, x) for k, vs in q.items() for x in vs])
        return self.path + ("?" + qs if qs else "")

    def flash(self, kind, text):
        if self.session is not None:
            self.session.setdefault("_flash", []).append([kind, text])

    def pop_flashes(self):
        if self.session is None:
            return []
        return self.session.pop("_flash", [])


class Response:
    def __init__(self, body=b"", status=200, ctype="text/html; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.body = body
        self.status = status
        self.headers = [("Content-Type", ctype)] + list(headers or [])


def html_page(body, status=200):
    return Response(body, status)


def redirect(location, status=303):
    return Response(b"", status, "text/plain; charset=utf-8", [("Location", location)])


def json_response(obj, status=200):
    return Response(json.dumps(obj, indent=1, sort_keys=False, default=str), status, "application/json")


def download(data, ctype, filename, inline=False):
    disp = "%s; filename=\"%s\"" % ("inline" if inline else "attachment", filename.replace('"', ""))
    return Response(data, 200, ctype, [("Content-Disposition", disp), ("Cache-Control", "no-store")])


class HttpError(Exception):
    def __init__(self, status, title="", message=""):
        Exception.__init__(self, title)
        self.status, self.title, self.message = status, title, message


def not_found(message="The page you asked for does not exist or has moved."):
    return HttpError(404, "Page not found", message)


# section: multipart
def parse_multipart(body, ctype):
    """multipart/form-data into ({name: [value]}, {name: {"filename", "ctype", "data"}})."""
    m = re.search(r'boundary="?([^";]+)"?', ctype)
    form, files = {}, {}
    if not m:
        return form, files
    dashes = b"-" * 2
    boundary = dashes + m.group(1).encode("latin-1")
    for part in body.split(boundary)[1:]:
        if part.startswith(dashes):          # the closing boundary
            break
        # each part is CRLF, headers, CRLF CRLF, the bytes, CRLF: strip exactly those, never the file's own line ends
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        head, _, data = part.partition(b"\r\n\r\n")
        headers = {}
        for line in head.decode("utf-8", "replace").split("\r\n"):
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        disp = headers.get("content-disposition", "")
        nm = re.search(r'name="([^"]*)"', disp)
        if not nm:
            continue
        name = nm.group(1)
        fn = re.search(r'filename="([^"]*)"', disp)
        if fn is not None:
            if fn.group(1):
                files[name] = {"filename": os.path.basename(fn.group(1)), "ctype": headers.get("content-type", ""),
                               "data": data}
        else:
            form.setdefault(name, []).append(data.decode("utf-8", "replace"))
    return form, files


# section: the app
class App:
    """One site: its routes, its database, its sign-in rules and its look for error pages."""

    def __init__(self, site, version, site_dir, public_paths=("/signin",), signin_path="/signin"):
        self.site = site
        # Cookies ignore the port, so two sites tested on one host (127.0.0.1) would share a cookie named "sid";
        # naming it per site keeps every site's sign-in its own. In the VM each site also has its own host name.
        self.session_cookie = "%s_%s" % (site, SESSION_COOKIE)
        self.signed_out_cookie = "%s_%s" % (site, SIGNED_OUT_COOKIE)
        self.version = version
        self.site_dir = site_dir
        self.static_dir = os.path.join(site_dir, "static")
        self.public_paths = set(public_paths) | {"/healthz", "/favicon.ico"}
        self.signin_path = signin_path
        self.quiet_hits = ()   # compiled patterns of a page's own background polls, left out of /__state/history
        self.routes = []
        self.state_queries = {}
        self.db = None
        self.lock = threading.RLock()
        self.render_error = None          # fn(req, status, title, message) -> html str
        self.load_account = None          # fn(db, account_key) -> row or None
        self.account_key = None           # fn(row) -> str (what the session stores)
        self.started_wall = time.time()
        self.novalidate = False           # True: forms skip the browser's own checks; the server's messages show instead
        self.token = ""
        self.port = None

    # declaring pages
    def route(self, method, pattern):
        kinds = {"path": ".+", "int": "[0-9]+", None: "[^/]+"}
        rx = "^" + re.sub(r"<(?:(path|int):)?([a-zA-Z_][a-zA-Z0-9_]*)>",
                          lambda m: "(?P<%s>%s)" % (m.group(2), kinds[m.group(1)]), pattern) + "$"
        crx = re.compile(rx)

        def deco(fn):
            self.routes.append((method, crx, fn))
            return fn
        return deco

    def get(self, pattern):
        return self.route("GET", pattern)

    def post(self, pattern):
        return self.route("POST", pattern)

    def state_query(self, path):
        """Register a site-specific checker query: fn(req, **params) -> JSON-able result."""
        rx = re.compile("^" + re.sub(r"<([a-zA-Z_][a-zA-Z0-9_]*)>", r"(?P<\1>[^/]+)", path) + "$")

        def deco(fn):
            self.state_queries[path] = (rx, fn)
            return fn
        return deco

    # sessions
    def _load_session(self, req):
        sid = req.cookies.get(self.session_cookie)
        row = self.db.q1("SELECT * FROM _sessions WHERE sid = ?", (sid,)) if sid else None
        if row:
            req.sid = sid
            try:
                req.session = json.loads(row["data"] or "{}")
            except ValueError:
                req.session = {}
            if row["account"] and self.load_account:
                req.account = self.load_account(self.db, row["account"])
            return
        req.sid = secrets.token_hex(16)
        req.session = {}
        self.db.ex("INSERT INTO _sessions (sid, account, data, created) VALUES (?, NULL, '{}', ?)", (req.sid, time.time()))
        req.new_cookies.append("%s=%s; Path=/; HttpOnly; SameSite=Lax" % (self.session_cookie, req.sid))
        auto = self.db.meta.get("autologin")
        if auto and self.load_account and req.cookies.get(self.signed_out_cookie) != "1":
            acct = self.load_account(self.db, auto)
            if acct:
                self.sign_in(req, acct, remembered=True)

    def _save_session(self, req):
        if req.sid:
            self.db.ex("UPDATE _sessions SET data = ? WHERE sid = ?", (json.dumps(req.session or {}), req.sid))

    def sign_in(self, req, acct, remembered=False):
        key = self.account_key(acct)
        self.db.ex("UPDATE _sessions SET account = ? WHERE sid = ?", (key, req.sid))
        req.account = acct
        req.new_cookies.append("%s=; Path=/; Max-Age=0" % self.signed_out_cookie)
        self.db.log(key, "session.signed_in", detail={"remembered": remembered})

    def sign_out(self, req):
        if req.account:
            self.db.log(self.account_key(req.account), "session.signed_out")
        self.db.ex("UPDATE _sessions SET account = NULL, data = '{}' WHERE sid = ?", (req.sid,))
        req.account = None
        req.session = {}
        req.new_cookies.append("%s=1; Path=/; SameSite=Lax" % self.signed_out_cookie)

    def actor(self, req):
        return self.account_key(req.account) if req.account else None

    # dispatch
    def handle(self, method, raw_path, headers, body, client_ip):
        path = urlsplit(raw_path).path or "/"
        if path == "/healthz":
            return Response("ok", 200, "text/plain; charset=utf-8")
        if path.startswith("/static/") and method in ("GET", "HEAD"):
            return self._static(path[len("/static/"):])
        if path == "/favicon.ico":
            return self._static("favicon.svg")
        with self.lock:
            req = Request(self, method, raw_path, headers, body, client_ip)
            if path == "/__state" or path.startswith("/__state/"):
                return state_mod.handle(self, req)
            try:
                self._load_session(req)
                if req.account is None and not self._is_public(path):
                    nxt = req.raw_path if method == "GET" else "/"
                    resp = redirect(self.signin_path + ("?next=" + quote(nxt, safe="") if nxt not in ("/", "") else ""))
                else:
                    resp = self._route(req)
            except HttpError as e:
                resp = self._error(req, e.status, e.title, e.message)
            except Exception:
                traceback.print_exc()
                resp = self._error(req, 500, "Something went wrong",
                                   "The server could not finish this request. Please try again in a moment.")
            try:
                self._save_session(req)
                if method in ("GET", "POST") and not any(rx.match(path) for rx in self.quiet_hits):
                    self.db.hit(method, raw_path[:500], resp.status, self.actor(req))
            except Exception:
                traceback.print_exc()
            for c in req.new_cookies:
                resp.headers.append(("Set-Cookie", c))
            if self.novalidate and resp.body and resp.headers[0][1].startswith("text/html"):
                resp.body = _FORM_RX.sub(b"<form novalidate", resp.body)
            return resp

    def _is_public(self, path):
        return path in self.public_paths or any(path.startswith(p.rstrip("/") + "/") for p in self.public_paths if p.endswith("/"))

    def _route(self, req):
        allowed = False
        for method, rx, fn in self.routes:
            m = rx.match(req.path)
            if not m:
                continue
            if method != req.method and not (method == "GET" and req.method == "HEAD"):
                allowed = True
                continue
            out = fn(req, **m.groupdict())
            if isinstance(out, Response):
                return out
            return html_page(out)
        if allowed:
            raise HttpError(405, "Not allowed", "This address does not take that kind of request.")
        raise not_found()

    def _error(self, req, status, title, message):
        if self.render_error:
            try:
                return html_page(self.render_error(req, status, title, message), status)
            except Exception:
                traceback.print_exc()
        body = "<!doctype html><title>%s</title><h1>%s</h1><p>%s</p>" % (
            html.escape(title), html.escape(title), html.escape(message))
        return html_page(body, status)

    def _static(self, rel):
        rel = rel.split("?", 1)[0]
        full = os.path.normpath(os.path.join(self.static_dir, rel))
        if not full.startswith(os.path.normpath(self.static_dir) + os.sep) or not os.path.isfile(full):
            return Response("Not found", 404, "text/plain; charset=utf-8")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            data = f.read()
        return Response(data, 200, ctype, [("Cache-Control", "max-age=300")])


# section: HTTP server
def _make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "%s/%s" % (app.site, app.version)
        sys_version = ""

        def log_message(self, fmt, *args):
            sys.stderr.write("%s: %s\n" % (app.site, fmt % args))

        def _serve(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length > 0 else b""
            resp = app.handle(self.command, self.path, self.headers, body, self.client_address[0])
            self.send_response(resp.status)
            has_len = False
            for k, v in resp.headers:
                self.send_header(k, v)
            if not has_len:
                self.send_header("Content-Length", str(len(resp.body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(resp.body)

        do_GET = do_POST = do_HEAD = _serve

    return Handler


def run_site(app, schema_path, default_seed_dir, argv=None, setup=None):
    """The command line of every site (README section 3). `setup(app)` runs after the database is ready."""
    ap = argparse.ArgumentParser(description="%s local site" % app.site)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--state", default=None, help="writable state folder (default: a new temporary folder)")
    ap.add_argument("--seed", default=default_seed_dir, help="folder holding seed.json")
    ap.add_argument("--reset", action="store_true", help="rebuild the database from the seed and exit")
    a = ap.parse_args(argv)
    if a.host not in ("127.0.0.1", "localhost", "::1"):
        ap.error("the sites bind 127.0.0.1 only")
    state_dir = a.state or tempfile.mkdtemp(prefix="cuw-%s-" % app.site)
    with open(schema_path, encoding="utf-8") as f:
        schema = f.read()
    app.db = Database(state_dir, a.seed, schema, app.site)
    if a.reset:
        app.db.reset()
        sys.stderr.write("%s: reset to the seed in %s\n" % (app.site, state_dir))
        return 0
    if setup:
        setup(app)
    tok_path = os.path.join(state_dir, "state.token")
    app.token = secrets.token_hex(16)
    fd = os.open(tok_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(app.token)
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.allow_reuse_address = True
    srv = ThreadingHTTPServer((a.host, a.port), _make_handler(app))
    app.port = srv.server_address[1]
    with open(os.path.join(state_dir, "server.json"), "w", encoding="utf-8") as f:
        json.dump({"site": app.site, "pid": os.getpid(), "port": app.port, "started": app.started_wall,
                   "version": app.version, "kit": KIT_VERSION, "state": state_dir, "seed": a.seed}, f)
    sys.stderr.write("listening on 127.0.0.1:%d (%s, state %s)\n" % (app.port, app.site, state_dir))
    sys.stderr.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        app.db.close()
    return 0
