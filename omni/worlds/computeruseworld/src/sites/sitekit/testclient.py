# sitekit test client: start a site on a free port, browse it with cookies, call /__state, read PDFs and audit labels
"""Helpers for testing a local site from the host (used by tests/test_sites_*.py; standard library only).

Plain words: this starts one of the sites as its own process on 127.0.0.1 with a free port and a throwaway state
folder, then acts like a small browser (it keeps the session cookie, follows redirects, submits forms) and like the
scorer (it calls /__state with the token). It also pulls the text out of the PDFs the sites make and checks that
every form field on a page has a label.
"""
import html as _html
import http.cookiejar
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

SITES_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def vm_python():
    """The VM runs python3.10; use it on the host when it exists, else this interpreter."""
    for p in ("/usr/bin/python3.10",):
        if os.path.exists(p):
            return p
    return sys.executable


class Resp:
    def __init__(self, status, url, headers, body):
        self.status, self.url, self.headers, self.body = status, url, headers, body

    @property
    def text(self):
        return self.body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.text)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class SiteProcess:
    def __init__(self, site, seed_dir=None, python=None, sites_src=SITES_SRC):
        self.site = site
        self.dir = os.path.join(sites_src, site)
        self.seed_dir = seed_dir
        self.python = python or vm_python()
        self.state_dir = tempfile.mkdtemp(prefix="cuw-test-%s-" % site, dir=os.environ.get("TMPDIR") or None)
        self.proc = None
        self.port = None
        self.token = None

    def start(self, timeout=30):
        cmd = [self.python, os.path.join(self.dir, "server.py"), "--host", "127.0.0.1", "--port", "0", "--state", self.state_dir]
        if self.seed_dir:
            cmd += ["--seed", self.seed_dir]
        self.log = open(os.path.join(self.state_dir, "server.log"), "w")
        self.proc = subprocess.Popen(cmd, stdout=self.log, stderr=subprocess.STDOUT, cwd=self.dir)
        t0 = time.time()
        sj = os.path.join(self.state_dir, "server.json")
        while time.time() - t0 < timeout:
            if self.proc.poll() is not None:
                raise RuntimeError("site %s exited: %s" % (self.site, open(os.path.join(self.state_dir, "server.log")).read()[-2000:]))
            if os.path.exists(sj):
                try:
                    self.port = json.load(open(sj))["port"]
                    with urllib.request.urlopen("http://127.0.0.1:%d/healthz" % self.port, timeout=5) as r:
                        if r.status == 200:
                            break
                except (ValueError, OSError):
                    pass
            time.sleep(0.1)
        else:
            raise RuntimeError("site %s did not start" % self.site)
        self.token = open(os.path.join(self.state_dir, "state.token")).read().strip()
        return self

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if getattr(self, "log", None):
            self.log.close()
        shutil.rmtree(self.state_dir, ignore_errors=True)

    def server_log(self):
        try:
            return open(os.path.join(self.state_dir, "server.log")).read()
        except OSError:
            return ""

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.port

    def browser(self):
        return Browser(self.base)

    def state_get(self, path, token=True, headers=None, post=False):
        h = dict(headers or {})
        if token:
            h["X-CUW-State"] = self.token if token is True else token
        path = path if path.startswith("/") else "/" + path
        parts = urllib.parse.urlsplit(path)
        q = urllib.parse.quote(parts.query, safe="=&%/,()*'<>!:") if parts.query else ""
        url = self.base + "/__state" + parts.path + ("?" + q if q else "")
        req = urllib.request.Request(url, data=b"" if post else None, method="POST" if post else "GET", headers=h)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return Resp(r.status, r.url, r.headers, r.read())
        except urllib.error.HTTPError as e:
            return Resp(e.code, url, e.headers, e.read())

    def state(self, path, post=False):
        r = self.state_get(path, post=post)
        if r.status != 200:
            raise AssertionError("state %s -> %d %s" % (path, r.status, r.text[:500]))
        out = r.json()
        assert out["ok"], out
        return out["result"]


class Browser:
    """A cookie-keeping client that follows redirects like a browser (303 after a POST becomes a GET)."""

    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect())
        self.last = None

    def _open(self, method, path, data=None, headers=None, follow=True):
        url = path if path.startswith("http") else self.base + path
        body = None
        h = dict(headers or {})
        if data is not None:
            if isinstance(data, dict):
                data = list(data.items())
            pairs = []
            for k, v in data:
                if isinstance(v, (list, tuple)):
                    pairs += [(k, x) for x in v]
                else:
                    pairs.append((k, v))
            body = urllib.parse.urlencode(pairs).encode("utf-8")
            h["Content-Type"] = "application/x-www-form-urlencoded"
        for _ in range(10):
            req = urllib.request.Request(url, data=body, method=method, headers=h)
            try:
                r = self.op.open(req, timeout=60)
                resp = Resp(r.status, r.url, r.headers, r.read())
            except urllib.error.HTTPError as e:
                resp = Resp(e.code, url, e.headers, e.read())
            if follow and resp.status in (301, 302, 303, 307) and resp.headers.get("Location"):
                url = urllib.parse.urljoin(url, resp.headers["Location"])
                if resp.status != 307:
                    method, body = "GET", None
                    h.pop("Content-Type", None)
                continue
            self.last = resp
            return resp
        raise RuntimeError("too many redirects")

    def get(self, path, **kw):
        return self._open("GET", path, **kw)

    def post_multipart(self, path, fields, files, follow=True):
        """A form with file fields, as a browser sends it: fields {name: value}, files {name: (filename, bytes, type)}."""
        boundary = "cuwtestboundary%d" % int(time.time() * 1000)
        dash = b"-" * 2
        parts = []
        for k, v in (fields or {}).items():
            for x in (v if isinstance(v, (list, tuple)) else [v]):
                parts.append(dash + boundary.encode() + b"\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n" % k.encode()
                             + str(x).encode("utf-8") + b"\r\n")
        for k, (fn, data, ctype) in (files or {}).items():
            parts.append(dash + boundary.encode() + b"\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                         b"Content-Type: %s\r\n\r\n" % (k.encode(), fn.encode(), ctype.encode()) + data + b"\r\n")
        body = b"".join(parts) + dash + boundary.encode() + dash + b"\r\n"
        url = self.base + path
        h = {"Content-Type": "multipart/form-data; boundary=" + boundary}
        req = urllib.request.Request(url, data=body, method="POST", headers=h)
        try:
            r = self.op.open(req, timeout=60)
            resp = Resp(r.status, r.url, r.headers, r.read())
        except urllib.error.HTTPError as e:
            resp = Resp(e.code, url, e.headers, e.read())
        if follow and resp.status in (301, 302, 303) and resp.headers.get("Location"):
            return self.get(urllib.parse.urljoin(url, resp.headers["Location"]))
        self.last = resp
        return resp

    def post(self, path, data, **kw):
        return self._open("POST", path, data=data, **kw)

    @property
    def path(self):
        p = urllib.parse.urlsplit(self.last.url)
        return p.path + ("?" + p.query if p.query else "")


# section: page checks
_FIELD_RX = re.compile(r"<(input|select|textarea)\b([^>]*)>", re.I)
_ATTR_RX = re.compile(r'([a-zA-Z-]+)\s*=\s*"([^"]*)"')


def unlabelled_fields(page_html):
    """Every visible form field without a <label for=...> or an aria-label (the Chrome tools find fields by label)."""
    labels = set(re.findall(r'<label[^>]*\bfor="([^"]+)"', page_html))
    bad = []
    for tag, attrs in _FIELD_RX.findall(page_html):
        a = dict((k.lower(), v) for k, v in _ATTR_RX.findall(attrs))
        if tag.lower() == "input" and a.get("type", "text").lower() in ("hidden", "submit", "button", "reset", "image"):
            continue
        if a.get("aria-label") or (a.get("id") and a["id"] in labels):
            continue
        bad.append("%s name=%s id=%s" % (tag, a.get("name"), a.get("id")))
    return bad


def links(page_html):
    return [_html.unescape(h) for h in re.findall(r'href="([^"#]+)"', page_html)]


def visible_text(page_html):
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page_html)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", _html.unescape(t)).strip()


def pdf_text(data):
    """The text drawn in a sitekit PDF: every string shown with Tj, from every (deflated) content stream, joined by spaces."""
    out = []
    for m in re.finditer(rb"stream\n(.*?)\nendstream", data, re.S):
        raw = m.group(1)
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            pass
        for s in re.findall(rb"\(((?:[^()\\]|\\.)*)\) Tj", raw):
            out.append(s.replace(b"\\(", b"(").replace(b"\\)", b")").replace(b"\\\\", b"\\").decode("latin-1"))
    return " ".join(out)


def forms(page_html):
    """The forms on a page: [{action, method, fields: {name: value}, files: [name], buttons: [(name, value, text)]}]."""
    out = []
    for m in re.finditer(r"(?is)<form\b([^>]*)>(.*?)</form>", page_html):
        a = dict((k.lower(), _html.unescape(v)) for k, v in _ATTR_RX.findall(m.group(1)))
        inner = m.group(2)
        f = {"action": a.get("action") or "", "method": (a.get("method") or "get").lower(), "fields": {}, "files": [], "buttons": []}
        for sm in re.finditer(r"(?is)<select\b([^>]*)>(.*?)</select>", inner):
            sa = dict((k.lower(), _html.unescape(v)) for k, v in _ATTR_RX.findall(sm.group(1)))
            opts = re.findall(r'(?is)<option\b([^>]*)>', sm.group(2))
            val = ""
            for i, o in enumerate(opts):
                oa = dict((k.lower(), _html.unescape(v)) for k, v in _ATTR_RX.findall(o))
                if i == 0 or re.search(r"\bselected\b", o):
                    val = oa.get("value", "")
                if re.search(r"\bselected\b", o):
                    break
            if sa.get("name"):
                f["fields"][sa["name"]] = val
        for tag, attrs in _FIELD_RX.findall(inner):
            ia = dict((k.lower(), _html.unescape(v)) for k, v in _ATTR_RX.findall(attrs))
            name = ia.get("name")
            if not name or tag.lower() == "select":
                continue
            ty = ia.get("type", "text").lower()
            if ty == "file":
                f["files"].append(name)
            elif ty in ("checkbox", "radio"):
                if re.search(r"\bchecked\b", attrs):
                    f["fields"][name] = ia.get("value", "on")
            elif ty not in ("submit", "button", "reset", "image"):
                f["fields"].setdefault(name, ia.get("value", ""))
        for bm in re.finditer(r"(?is)<button\b([^>]*)>(.*?)</button>", inner):
            ba = dict((k.lower(), _html.unescape(v)) for k, v in _ATTR_RX.findall(bm.group(1)))
            f["buttons"].append((ba.get("name"), ba.get("value"), visible_text(bm.group(2))))
        out.append(f)
    return out


# section: a real browser driven by the agent's own Chrome tools (opt-in tests)
def chrome_binary():
    """A Chrome or Chromium binary on the host for the opt-in browser tests: CUW_SITES_CHROME_BIN, else Playwright's."""
    import glob
    env = os.environ.get("CUW_SITES_CHROME_BIN")
    if env and os.path.exists(env):
        return env
    found = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
    return found[-1] if found else None


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class HeadlessChrome:
    """A throwaway headless Chrome on 127.0.0.1 with its DevTools port, its own profile and its own downloads folder.
 In a container, give it shared memory (docker run --shm-size=1g): with docker's default 64 MB, Chrome 130 hangs on
 the first file upload or download."""

    def __init__(self, binary=None, width=1920, height=1000):
        self.binary = binary or chrome_binary()
        # the profile lives on the system's /tmp: with a profile on the data disk (var) Chrome 156 never finished
        # a navigation (measured); it is a few MB and removed by stop
        self.dir = tempfile.mkdtemp(prefix="cuw-chrome-", dir="/tmp" if os.path.isdir("/tmp") else None)
        self.downloads = os.path.join(self.dir, "Downloads")
        os.makedirs(self.downloads)
        self.size = (width, height)
        self.proc = None
        self.port = None

    def start(self, timeout=30):
        if not self.binary:
            raise RuntimeError("no Chrome binary for the browser tests")
        self.port = free_port()
        cmd = [self.binary, "--headless=new", "--no-sandbox", "--remote-debugging-address=127.0.0.1",
               "--remote-debugging-port=%d" % self.port, "--user-data-dir=" + os.path.join(self.dir, "profile"),
               "--no-first-run", "--no-default-browser-check", "--no-proxy-server", "--disable-background-networking",
               "--disable-component-update", "--window-size=%d,%d" % self.size,
               "about:blank"]
        self.log = open(os.path.join(self.dir, "chrome.log"), "w")
        env = dict(os.environ)
        env.pop("TMPDIR", None)      # Chrome keeps its shared memory files there; a noexec data disk stops its renderers
        self.proc = subprocess.Popen(cmd, stdout=self.log, stderr=subprocess.STDOUT, env=env)
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % self.port, timeout=2) as r:
                    if any(t.get("type") == "page" for t in json.loads(r.read().decode("utf-8"))):
                        time.sleep(0.5)
                        return self
            except (OSError, ValueError):
                pass
            time.sleep(0.2)
        raise RuntimeError("Chrome did not start")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if getattr(self, "log", None):
            self.log.close()
        for _ in range(10):          # Chrome's helper processes may still write into the profile for a moment
            shutil.rmtree(self.dir, ignore_errors=True)
            if not os.path.exists(self.dir):
                break
            time.sleep(0.5)


class AgentChrome:
    """The agent's Chrome tools, pointed at a HeadlessChrome.

 agent.do("click", target="Add to cart", near="Arc Mesh") runs op chrome.click and returns its receipt, or raises
 AssertionError with the tool's error text; agent.try_("click",...) returns (ok, receipt or error text)."""

    def __init__(self, chrome):
        os.environ["CUW_CHROME_PORT"] = str(chrome.port)
        os.environ["CUW_CHROME_STATE"] = os.path.join(chrome.dir, "ops_state.json")
        app_ops = os.path.join(os.path.dirname(SITES_SRC), "vm", "app_ops")
        if app_ops not in sys.path:
            sys.path.insert(0, app_ops)
        import chrome as _chrome_ops  # module, used as is
        self.ops = _chrome_ops
        self.chrome = chrome
        # a fresh headless Chrome does not finish its first network navigation for about 15 s (measured with Chrome 156
        # on this host); a Chrome that has been running, like the VM's, answers at once, so warm it up here
        t0 = time.time()
        while time.time() - t0 < 90:
            ok, _ = self.try_("open_url", url="http://127.0.0.1:%d/json/version" % chrome.port)
            if ok:
                break

    def try_(self, name, **args):
        if name == "download" and "folder" not in args:
            args["folder"] = self.chrome.downloads
        fn = getattr(self.ops, "op_" + name)
        try:
            return True, fn(args)
        except self.ops.OpError as e:
            return False, str(e)

    def do(self, name, **args):
        ok, out = self.try_(name, **args)
        if not ok:
            raise AssertionError("chrome %s %r failed: %s" % (name, args, out))
        return out

    def js(self, expr):
        """Read the page directly (test side only, never an agent tool)."""
        with self.ops.Browser() as b:
            return b.active().eval_main(expr, timeout=10)

    def path(self):
        return self.js("location.pathname + location.search")

    def text(self):
        return self.js("document.body.innerText")

