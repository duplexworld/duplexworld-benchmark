# the owner Chrome test kit (no tests here): a fake Chrome debugging port, the local test site, the throwaway container
"""Helpers for the test_chrome_* files.

Plain words: the offline tests talk to a pretend Chrome (FakeChrome) that answers the DevTools Protocol from a script,
so they need no browser, no VM and no network beyond 127.0.0.1 inside this process. The live tests (opt in with
CUW_B04_LIVE=1) drive a real Chrome in a throwaway container, serving a small test site on 127.0.0.1 inside it, and
call chrome.py through core.py the way OSWorld's /run_python does in the VM; the OSWorld replay scores with OSWorld's
own getters and metrics in OSWorld's venv (OSWORLD_RUNNER below).

The container image (cuw/b04-chrome:22.04, built by hand from var/cuw/b04/docker/Dockerfile):
ubuntu:22.04 with xvfb, openbox, wmctrl, x11-utils, xdotool, imagemagick, socat, python3, python3-xlib, fonts,
Google Chrome stable (155, .deb), and Chrome for Testing 124 and 130 (the VM's version) under /opt/cft124 and
/opt/cft130, user `user` (uid 1000) with /home/user. The container (cuw-b04-chrome, label cuw=1) publishes its 9222
on the host's 127.0.0.1:19494 only. CUW_B04_CHROME picks the Chrome (default cft130).
"""

import base64
import hashlib
import json
import os
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1]
APP_OPS = WORLD / "src" / "vm" / "app_ops"
TOOLS_FILE = WORLD / "tools" / "apps" / "chrome" / "agent" / "tools.json"
COVERAGE_FILE = WORLD / "data" / "apps" / "coverage_chrome.json"
OSWORLD = WORLD.parents[1] / "harness" / "third_party" / "OSWorld"

LIVE = os.environ.get("CUW_B04_LIVE") == "1"
DOCKER_HOST = os.environ.get("CUW_B04_DOCKER_HOST", "unix:///var/run/docker.sock")
CONTAINER = os.environ.get("CUW_B04_CONTAINER", "cuw-b04-chrome")
IMAGE = os.environ.get("CUW_B04_IMAGE", "cuw/b04-chrome:22.04")
CHROME_VARIANT = os.environ.get("CUW_B04_CHROME", "cft130")  # cft130 (the VM's Chrome version), cft124 or stable (155)
OSWORLD_PY = os.environ.get("CUW_B04_OSWORLD_PY", "var/envs/osworld-calc/bin/python")
SITE_URL = "http://127.0.0.1:8000/"


# == fake Chrome (offline)
def _ws_accept(key):
    return base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()


def server_frame(text, opcode=0x1, fin=True):
    """An unmasked server frame (servers never mask)."""
    payload = text.encode("utf-8") if isinstance(text, str) else text
    head = bytearray([(0x80 if fin else 0) | opcode])
    n = len(payload)
    if n < 126:
        head.append(n)
    elif n < 65536:
        head.append(126)
        head += struct.pack(">H", n)
    else:
        head.append(127)
        head += struct.pack(">Q", n)
    return bytes(head) + payload


def _read_client_frame(conn, buf):
    """(opcode, payload, rest of buffer) of one masked client frame; None when the client went away."""
    def need(n):
        nonlocal buf
        while len(buf) < n:
            chunk = conn.recv(65536)
            if not chunk:
                return False
            buf += chunk
        return True

    if not need(2):
        return None
    b0, b1 = buf[0], buf[1]
    n, pos = b1 & 0x7F, 2
    if n == 126:
        if not need(4):
            return None
        n, pos = struct.unpack(">H", buf[2:4])[0], 4
    elif n == 127:
        if not need(10):
            return None
        n, pos = struct.unpack(">Q", buf[2:10])[0], 10
    if not need(pos + 4 + n):
        return None
    key = buf[pos:pos + 4]
    data = bytes(b ^ key[i % 4] for i, b in enumerate(buf[pos + 4:pos + 4 + n]))
    return b0 & 0x0F, data, buf[pos + 4 + n:]


class FakeChrome(object):
    """Chrome's debugging port, scripted: GET /json/version and /json/list, and one browser websocket whose CDP
 messages go to ``handler(msg) -> list of messages to send back`` (replies with the same id, and events).
 A handler that returns [] leaves the call unanswered (a page blocked by a dialog box)."""

    def __init__(self, handler, targets=None, version="Chrome/999.0.0.0"):
        self.handler = handler
        self.targets = targets or []  # /json/list rows: {"id", "type", "title", "url"}
        self.version = version
        self.received = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def close(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass

    def _accept(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buf += chunk
            head, rest = buf.split(b"\r\n\r\n", 1)
            lines = head.decode("latin-1").split("\r\n")
            path = lines[0].split()[1]
            headers = {k.strip().lower(): v.strip() for k, v in (l.split(":", 1) for l in lines[1:] if ":" in l)}
            if headers.get("upgrade", "").lower() == "websocket":
                conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                              "Sec-WebSocket-Accept: %s\r\n\r\n" % _ws_accept(headers["sec-websocket-key"])).encode())
                self._ws_loop(conn, rest)
                return
            if path == "/json/version":
                body = {"Browser": self.version, "Protocol-Version": "1.3",
                        "webSocketDebuggerUrl": "ws://127.0.0.1:%d/devtools/browser/fake" % self.port}
            elif path in ("/json/list", "/json"):
                body = self.targets
            else:
                conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
                return
            data = json.dumps(body).encode()
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n%s"
                         % (len(data), data))
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _ws_loop(self, conn, buf):
        while True:
            got = _read_client_frame(conn, buf)
            if got is None:
                return
            opcode, data, buf = got
            if opcode == 0x8:
                return
            if opcode != 0x1:
                continue
            msg = json.loads(data.decode())
            self.received.append(msg)
            for out in self.handler(msg) or []:
                conn.sendall(server_frame(json.dumps(out)))


def reply(msg, result=None):
    out = {"id": msg["id"], "result": result or {}}
    if msg.get("sessionId"):
        out["sessionId"] = msg["sessionId"]
    return out


def page_info(tid, title, url, type_="page"):
    return {"targetId": tid, "type": type_, "title": title, "url": url, "attached": False}


class ScriptedBrowser(object):
    """A small model of a browser for FakeChrome: tabs with a visibility state; sessions map to tabs."""

    def __init__(self, tabs, blocked=()):
        self.tabs = list(tabs)  # [{"targetId", "title", "url", "visible"}]
        self.blocked = set(blocked)
        self.sessions = {}
        self.activated = []
        self.closed = []

    def infos(self):
        return [page_info(t["targetId"], t["title"], t["url"], t.get("type", "page")) for t in self.tabs]

    def json_list(self):
        return [{"id": t["targetId"], "type": t.get("type", "page"), "title": t["title"], "url": t["url"]}
                for t in self.tabs]

    def __call__(self, msg):
        m, p = msg["method"], msg.get("params", {})
        sid = msg.get("sessionId")
        tab = self.sessions.get(sid)
        if m == "Target.getTargets":
            return [reply(msg, {"targetInfos": self.infos()})]
        if m == "Target.attachToTarget":
            sid_new = "S-" + p["targetId"]
            self.sessions[sid_new] = p["targetId"]
            return [reply(msg, {"sessionId": sid_new})]
        if m == "Target.activateTarget":
            self.activated.append(p["targetId"])
            return [reply(msg)]
        if m == "Target.closeTarget":
            self.closed.append(p["targetId"])
            self.tabs = [t for t in self.tabs if t["targetId"] != p["targetId"]]
            return [reply(msg, {"success": True})]
        if tab in self.blocked:
            return []
        if m == "Runtime.evaluate":
            t = next(x for x in self.tabs if x["targetId"] == tab)
            if p.get("expression") == "document.visibilityState":
                return [reply(msg, {"result": {"type": "string", "value": "visible" if t.get("visible") else "hidden"}})]
            return [reply(msg, {"result": {"type": "undefined"}})]
        if m in ("Page.enable", "Network.enable"):
            return [reply(msg)]
        return [{"id": msg["id"], "error": {"code": -32601, "message": "'%s' wasn't found" % m}}]


# == the local test site (live)
SITE = {
    "index.html": """<!doctype html>
<html><head><meta charset="utf-8"><title>CUW Test Shop</title>
<style>
body { font-family: sans-serif; margin: 0; padding: 16px; }
nav a { margin-right: 12px; }
table { border-collapse: collapse; margin: 12px 0; }
td, th { border: 1px solid #ccc; padding: 6px 10px; }
#magenta { position: absolute; left: 700px; top: 40px; width: 120px; height: 40px; background: #ff00ff; color: #fff; border: 0; }
.banner { position: fixed; left: 0; right: 0; bottom: 0; height: 60px; background: #333; color: #fff; z-index: 10; }
.tall { height: 2200px; }
.card { display: inline-block; border: 1px solid #aaa; padding: 8px; margin: 4px; }
.pointer { cursor: pointer; color: #06c; }
.fake-check input { opacity: 0; position: absolute; }
</style></head>
<body>
<nav><a href="/">Home</a><a href="/catalog.html">Catalog</a><a href="/invoices.html">Invoices</a><a href="/help.html" target="_blank">Help</a></nav>
<button onclick="document.getElementById('modal').style.display='block'">Show modal</button>
<button id="magenta" onclick="document.getElementById('status').textContent='magenta clicked'">Magenta</button>
<h1>Welcome to the test shop</h1>
<p>Cart: <span id="cart">0</span> items. Status: <span id="status">idle</span></p>
<table id="products">
<tr><th>Product</th><th>Price</th><th></th></tr>
<tr><td>Blue Mug</td><td>$12.00</td><td><button onclick="add('blue')">Add to cart</button></td></tr>
<tr><td>Red Mug</td><td>$11.50</td><td><button onclick="add('red')">Add to cart</button></td></tr>
<tr><td>Green Mug</td><td>$13.25</td><td><button onclick="add('green')">Add to cart</button></td></tr>
</table>
<div class="card"><div>Teapot</div><div class="pointer" id="details">Open details</div></div>
<p><button onclick="if (confirm('Really delete the account?')) { document.getElementById('status').textContent='deleted'; } else { document.getElementById('status').textContent='kept'; }">Delete account</button>
<a href="/files/invoice-1047.pdf">Invoice 1047 (PDF)</a>
<a href="/files/orders.csv">Export CSV</a></p>
<form id="order" action="/done.html" method="get">
<p><label for="fullname">Full name</label> <input id="fullname" name="fullname"></p>
<p><label>Email <input name="email" type="email"></label></p>
<p><input name="q" placeholder="Search catalog"></p>
<p><label for="country">Country</label> <select id="country" name="country"><option value="">Choose</option><option value="IN">India</option><option value="IE">Ireland</option><option value="IS">Iceland</option></select></p>
<p class="fake-check"><label><input type="checkbox" name="news" value="yes"><span>Subscribe to newsletter</span></label></p>
<fieldset><legend>Shipping</legend>
<label><input type="radio" name="ship" value="std" checked> Standard</label>
<label><input type="radio" name="ship" value="exp"> Express</label></fieldset>
<table><tr><td>Quantity</td><td><input name="qty" type="number" value="1"></td></tr></table>
<p><label for="notes">Notes</label><textarea id="notes" name="notes"></textarea></p>
<p><label for="when">Delivery date</label> <input id="when" name="when" type="date"></p>
<p><label for="receipt">Receipt</label> <input id="receipt" name="receipt" type="file"></p>
<p><button type="submit">Place order</button> <button type="button" onclick="document.getElementById('status').textContent='saved draft'">Save draft</button></p>
</form>
<iframe id="frm" src="/frame.html" width="400" height="80"></iframe>
<div class="tall"></div>
<h2 id="terms">Terms and conditions</h2>
<p>All mugs ship within three days.</p>
<div class="banner">Cookie banner <button onclick="document.getElementById('status').textContent='banner ok'">Accept cookies</button></div>
<div id="modal" style="display:none; position:fixed; inset:0; background:rgba(0,0,0,0.4); z-index:50"><div style="background:#fff; margin:200px auto; width:300px; padding:20px">Modal dialog <button onclick="document.getElementById('modal').style.display='none'">Close modal</button></div></div>
<script>
function add(c) { const el = document.getElementById('cart'); el.textContent = String(Number(el.textContent) + 1); document.getElementById('status').textContent = 'added ' + c; }
document.getElementById('details').addEventListener('click', () => { document.getElementById('status').textContent = 'details opened'; });
document.cookie = 'sid=abc123; path=/; max-age=86400';
</script>
</body></html>
""",
    "frame.html": "<!doctype html><html><head><title>Frame</title></head><body><button onclick=\"parent.document.getElementById('status').textContent='frame clicked'\">Frame button</button></body></html>\n",
    "invoices.html": "<!doctype html><html><head><meta charset=\"utf-8\"><title>Invoices</title></head><body><h1>Invoices</h1><ul><li><a href=\"/files/invoice-1047.pdf\">Invoice 1047</a></li><li><a href=\"/files/invoice-1048.pdf\">Invoice 1048</a></li></ul><a href=\"/\">Back to shop</a></body></html>\n",
    "contacts.html": "<!doctype html><html><head><meta charset=\"utf-8\"><title>Contacts</title></head><body><h1>Contacts</h1><form><fieldset><legend>Home</legend><label>Phone <input name=\"phone_home\"></label></fieldset><fieldset><legend>Work</legend><label>Phone <input name=\"phone_work\"></label></fieldset><fieldset><legend>Other</legend><label>Phone <input name=\"phone_other\"></label></fieldset></form></body></html>\n",
    "catalog.html": "<!doctype html><html><head><meta charset=\"utf-8\"><title>Catalog</title></head><body><h1>Catalog</h1><p>Mugs and teapots.</p></body></html>\n",
    "help.html": "<!doctype html><html><head><meta charset=\"utf-8\"><title>Help Center</title></head><body><h1>Help</h1></body></html>\n",
    "done.html": "<!doctype html><html><head><meta charset=\"utf-8\"><title>Order placed</title></head><body><h1>Thanks</h1><pre id=\"q\"></pre><script>document.getElementById('q').textContent = location.search;</script></body></html>\n",
    "files/orders.csv": "order,total\n1047,500\n",
    "files/invoice-1047.pdf": "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n",
    "files/invoice-1048.pdf": "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n",
}


def stand_in_page(title, body=None):
    body = body or "<h1>%s</h1><p>A local stand-in page for a live web page in an OSWorld task.</p>" % title
    return "<!doctype html><html><head><meta charset=\"utf-8\"><title>%s</title></head><body>%s</body></html>\n" % (
        title.replace("&", "&amp;").replace("<", "&lt;"), body)


# == the throwaway container (live)
# Chrome variants: cft130 is the VM's version (Google Chrome 130.0.6723.58 in cuw, docs/VM.md), as Chrome for
# Testing; cft124 and stable (Google Chrome 155 from the .deb) bracket it. 130 and 124 run on the profile folder the
# VM uses (~/.config/google-chrome). Chrome 136 and later refuse remote debugging on their default folder, so stable
# runs on ~/.config/cuw-real with ~/.config/google-chrome a link to it (OSWorld's getters read the default path).
START_SH = r"""#!/bin/bash
# start X, a window manager, the local site, OSWorld's 9222 bridge and Chrome on debugging port 1337 (the owner live tests)
VARIANT=${1:-cft130}
URL=${2:-}
FLAGS=${3:-}
export DISPLAY=:0
# the VM's locale and time zone (docs/VM.md): Chrome picks its search engine list from the locale's country
export LANG=${CUW_B04_LANG:-en_HK.UTF-8} TZ=${CUW_B04_TZ:-Asia/Hong_Kong}
pgrep -x Xvfb >/dev/null || (Xvfb :0 -screen 0 1920x1080x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &)
for i in $(seq 1 30); do xdpyinfo >/dev/null 2>&1 && break; sleep 0.2; done
pgrep -x openbox >/dev/null || (openbox >/tmp/openbox.log 2>&1 &)
pgrep -f "[h]ttp.server 8000" >/dev/null || (cd /tmp/b04site && python3 -m http.server 8000 --bind 127.0.0.1 >/tmp/http.log 2>&1 &)
# OSWorld's bridge (socat 9222 to 1337); docker publishes the container's 9222 on the host's 127.0.0.1 only
pgrep -f "[s]ocat tcp-listen:9222" >/dev/null || (socat tcp-listen:9222,fork,reuseaddr tcp:127.0.0.1:1337 >/tmp/socat.log 2>&1 &)
# Chrome for Testing gets no country from Google's field-trial seed and then lists Google as its only search engine;
# the switch gives it the VM's country (Hong Kong), whose list has Microsoft Bing, as the real Chrome 130 does
EXTRA=""
case "$VARIANT" in
  cft124) BIN=/opt/cft124/chrome; EXTRA="--search-engine-choice-country=${CUW_B04_COUNTRY:-HK}" ;;
  cft130) BIN=/opt/cft130/chrome; EXTRA="--search-engine-choice-country=${CUW_B04_COUNTRY:-HK}" ;;
  stable) BIN=google-chrome ;;
  *) echo "unknown variant $VARIANT" >&2; exit 2 ;;
esac
if [ "$VARIANT" = stable ]; then
  UDD=/home/user/.config/cuw-real
  mkdir -p "$UDD"
  [ -L /home/user/.config/google-chrome ] || { rm -rf /home/user/.config/google-chrome; ln -s "$UDD" /home/user/.config/google-chrome; }
else
  UDD=/home/user/.config/google-chrome
  [ -L "$UDD" ] && rm -f "$UDD"
  mkdir -p "$UDD"
fi
nohup $BIN --remote-debugging-port=1337 --user-data-dir="$UDD" --no-sandbox --no-first-run \
   --no-default-browser-check --password-store=basic --disable-dev-shm-usage --window-position=0,0 \
   --window-size=1920,1080 --start-maximized $EXTRA $FLAGS $URL >/tmp/chrome.log 2>&1 &
for i in $(seq 1 80); do python3 -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:1337/json/version',timeout=1)" 2>/dev/null && exit 0; sleep 0.25; done
echo "chrome did not open its debugging port" >&2; exit 1
"""

CDP_HOST_PORT = int(os.environ.get("CUW_B04_CDP_PORT", "19494"))  # the container's 9222, on the host's 127.0.0.1
SITES_ROOT = "/opt/cuw/sites"  # as in the VM (src/sites/README.md, executor)
SITE_PORTS = {"supplier": 8101, "crm": 8102, "intranet": 8103, "travel": 8104}
ROUTER_SRC = WORLD / "src" / "vm" / "provision" / "site_router.py"


def tar_dirs(pairs):
    """A gzipped tar of [(folder, name in the archive)], without __pycache__ folders."""
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for src, arc in pairs:
            tf.add(str(src), arcname=arc, filter=lambda ti: None if "__pycache__" in ti.name else ti)
    return buf.getvalue()


def docker(*argv, input_bytes=None, timeout=120, check=True):
    env = dict(os.environ, DOCKER_HOST=DOCKER_HOST)
    p = subprocess.run(["docker"] + list(argv), input=input_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=timeout, env=env)
    if check and p.returncode != 0:
        raise RuntimeError("docker %s failed: %s" % (" ".join(argv[:3]), p.stderr.decode()[-800:]))
    return p


class Box(object):
    """The throwaway Chrome container (created on demand from IMAGE, labelled cuw=1, its 9222 on 127.0.0.1 only)."""

    def __init__(self, name=CONTAINER, variant=CHROME_VARIANT):
        self.name = name
        self.variant = variant

    def ensure(self):
        p = docker("inspect", "-f", "{{.State.Running}} {{json .HostConfig.PortBindings}}", self.name, check=False)
        if p.returncode == 0 and ('"%d"' % CDP_HOST_PORT) not in p.stdout.decode():
            docker("rm", "-f", self.name)  # an older container of this kit, without the published port
            p = docker("inspect", "-f", "{{.State.Running}}", self.name, check=False)
        if p.returncode != 0:
            docker("run", "-d", "--init", "--name", self.name, "--label", "cuw=1", "--shm-size=1g",
                   "-p", "127.0.0.1:%d:9222" % CDP_HOST_PORT,
                   "-v", "%s:/opt/cuw/app_ops:ro" % APP_OPS, IMAGE, "sleep", "infinity")
        elif not p.stdout.decode().startswith("true"):
            docker("start", self.name)
        self.write("/tmp/b04start.sh", START_SH.encode(), mode="755")
        for rel, text in SITE.items():
            self.write("/tmp/b04site/" + rel, text.encode())
        return self

    def remove(self):
        docker("rm", "-f", self.name, check=False)

    def sh(self, cmd, timeout=60, check=True):
        p = docker("exec", "-e", "DISPLAY=:0", self.name, "bash", "-c", cmd, timeout=timeout, check=False)
        if check and p.returncode != 0:
            raise RuntimeError("in %s: %s failed: %s %s" % (self.name, cmd[:80], p.stdout.decode()[-400:],
                                                            p.stderr.decode()[-800:]))
        return p.stdout.decode()

    def write(self, path, data, mode=None):
        d = os.path.dirname(path)
        cmd = "mkdir -p %s && cat > %s" % (_q(d), _q(path))
        if mode:
            cmd += " && chmod %s %s" % (mode, _q(path))
        docker("exec", "-i", self.name, "bash", "-c", cmd, input_bytes=data)

    def read(self, path):
        p = docker("exec", self.name, "cat", path, check=False)
        return p.stdout if p.returncode == 0 else None

    def py(self, code, timeout=60):
        p = docker("exec", "-i", "-e", "DISPLAY=:0", self.name, "python3", "-", input_bytes=code.encode(),
                   timeout=timeout, check=False)
        if p.returncode != 0:
            raise RuntimeError("python in %s failed: %s" % (self.name, p.stderr.decode()[-1200:]))
        return p.stdout.decode()

    def op(self, op, timeout=120, **args):
        """One op through core.py, as /run_python runs it in the VM (package app_ops under /opt/cuw)."""
        req = json.dumps({"op": op, "args": args})
        p = docker("exec", "-e", "DISPLAY=:0", "-e", "CUW_OPS_LOCK=/tmp/cuw_b04_ops.lock", self.name, "python3", "-c",
                   "import sys; sys.path.insert(0, '/opt/cuw'); from app_ops import core; print(core.run(sys.argv[1]))",
                   req, timeout=timeout, check=False)
        lines = [l for l in p.stdout.decode().splitlines() if l.startswith("{")]
        if not lines:
            raise RuntimeError("no reply from %s: %s" % (op, p.stderr.decode()[-800:]))
        return json.loads(lines[-1])

    def tool(self, call):
        """An oracle step {tool, args} as the bridge sends it: chrome_<verb> -> chrome.<verb>."""
        name = call["tool"]
        assert name.startswith("chrome_")
        return self.op("chrome." + name[len("chrome_"):], **call.get("args", {}))

    def chrome_running(self):
        return bool(self.sh("pgrep -f '[r]emote-debugging-port=1337' || true").strip())

    def stop_chrome(self, timeout=20, how="term"):
        """SIGTERM Chrome and wait until it has written its files and exited. how=pkill is OSWorld's postconfig
 step `pkill chrome` word for word (every process named chrome)."""
        if how == "pkill":
            self.sh("pkill chrome || true")
        else:
            self.sh("pkill -TERM -f '[r]emote-debugging-port=1337' || true")
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.chrome_running():
                return True
            time.sleep(0.3)
        self.sh("pkill -KILL -f '[r]emote-debugging-port=1337' || true")
        return False

    def start_chrome(self, variant=None, url="", fresh=False, flags=""):
        variant = variant or self.variant
        self.stop_chrome()
        if fresh:
            self.sh("rm -rf /home/user/.config/cuw-real /home/user/.config/google-chrome /home/user/Desktop"
                    " /home/user/Downloads /tmp/cuw_chrome_ops_state.json;"
                    " mkdir -p /home/user/Desktop /home/user/Downloads /home/user/Documents")
        self.sh("/tmp/b04start.sh %s %s %s" % (_q(variant), _q(url), _q(flags)), timeout=60)
        time.sleep(1.5)

    def fresh_profile(self, variant=None):
        """A used profile, as the VM's is: Chrome started once on an empty folder, its search engine list loaded
 (a profile closed before that keeps only Google on the next start), and closed again."""
        self.start_chrome(variant, fresh=True)
        self.py("import json, urllib.request\n"
                "req = urllib.request.Request('http://127.0.0.1:1337/json/new?chrome://settings/search', method='PUT')\n"
                "print(json.load(urllib.request.urlopen(req, timeout=10))['id'])\n")
        time.sleep(4.0)
        self.stop_chrome()

    def fetch(self, src, dst):
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        docker("cp", "%s:%s" % (self.name, src), str(dst))

    def screenshot(self, dst):
        self.sh("import -window root /tmp/b04shot.png")
        self.fetch("/tmp/b04shot.png", dst)

    def pixel(self, x, y):
        """The screen colour at (x, y) as (r, g, b), read from X (ImageMagick)."""
        out = self.sh("import -window root -crop 1x1+%d+%d +repage -depth 8 txt:- | tail -1" % (x, y))
        m = __import__("re").search(r"\((\d+),(\d+),(\d+)", out)
        return tuple(int(v) for v in m.groups()) if m else None

    # == the local sites, as executor runs them in the VM (src/sites/README.md sections 2 and 3)
    def root_sh(self, cmd, timeout=60):
        """A shell command as root in this kit's own container (the router's port 80 and /etc/hosts need it)."""
        p = docker("exec", "-u", "root", self.name, "bash", "-c", cmd, timeout=timeout, check=False)
        if p.returncode != 0:
            raise RuntimeError("as root in %s: %s failed: %s" % (self.name, cmd[:80], p.stderr.decode()[-800:]))
        return p.stdout.decode()

    def untar(self, blob, dest):
        self.sh("mkdir -p %s" % _q(dest))
        docker("exec", "-i", self.name, "tar", "xzf", "-", "-C", dest, input_bytes=blob, timeout=120)

    def sites_up(self, sites=None):
        """Every named site from its seed: code in /opt/cuw/sites/src, seed in /opt/cuw/sites/<site>/seed, an empty
 state folder, the server on its own port, router on 127.0.0.1:80 and the.test names in /etc/hosts.
 Returns {site: base url}."""
        sites = list(sites or SITE_PORTS)
        self.root_sh("mkdir -p %s && chown user:user %s && (grep -q ' supplier.test' /etc/hosts || echo '127.0.0.1 %s'"
                     " >> /etc/hosts)" % (SITES_ROOT, SITES_ROOT, " ".join("%s.test" % s for s in SITE_PORTS)))
        self.untar(tar_dirs([(WORLD / "src" / "sites", "src")]), SITES_ROOT)
        for s in sites:
            self._stop_site(s)
            self.sh("rm -rf %s/%s; mkdir -p %s/%s/state" % (SITES_ROOT, s, SITES_ROOT, s))
            self.untar(tar_dirs([(WORLD / "data" / "sites" / s, "seed")]), "%s/%s" % (SITES_ROOT, s))
            self.sh("cd %s/src/%s && (setsid nohup /usr/bin/python3 %s/src/%s/server.py --host 127.0.0.1 --port %d"
                    " --state %s/%s/state --seed %s/%s/seed > /tmp/site_%s.log 2>&1 < /dev/null &)"
                    % (SITES_ROOT, s, SITES_ROOT, s, SITE_PORTS[s], SITES_ROOT, s, SITES_ROOT, s, s))
        routes = {"port": 80, "routes": {"%s.test" % s: p for s, p in SITE_PORTS.items()}, "block_prefixes": ["/__state"]}
        self.write(SITES_ROOT + "/routes.json", json.dumps(routes).encode())
        self.write(SITES_ROOT + "/site_router.py", ROUTER_SRC.read_bytes())
        if not self.sh("pgrep -f '[s]ite_router.py' || true").strip():
            self.root_sh("(setsid nohup /usr/bin/python3 %s/site_router.py --config %s/routes.json > /tmp/router.log 2>&1"
                         " < /dev/null &)" % (SITES_ROOT, SITES_ROOT))
        deadline = time.time() + 40
        waiting = set(sites)
        probe = ("import sys, urllib.request\nfor s in sys.argv[1:]:\n    try:\n"
                 "        urllib.request.urlopen('http://%s.test/healthz' % s, timeout=2).read(); print(s)\n"
                 "    except Exception:\n        pass\n")
        while waiting and time.time() < deadline:
            p = docker("exec", self.name, "python3", "-c", probe, *sorted(waiting), check=False)
            waiting -= set(p.stdout.decode().split())
            if waiting:
                time.sleep(0.5)
        if waiting:
            logs = {s: self.sh("tail -5 /tmp/site_%s.log || true" % s) for s in waiting}
            raise RuntimeError("sites not healthy behind the router: %s" % logs)
        return {s: "http://%s.test" % s for s in sites}

    def _stop_site(self, site, timeout=10):
        """Stop the site's server (matched by its port, however it was started) and wait for the port to free."""
        pat = "[s]erver.py --host 127.0.0.1 --port %d" % SITE_PORTS[site]
        self.sh("pkill -f '%s' || true" % pat)
        deadline = time.time() + timeout
        while time.time() < deadline and self.sh("pgrep -f '%s' || true" % pat).strip():
            time.sleep(0.2)

    def sites_down(self):
        for s in SITE_PORTS:
            self._stop_site(s)
        self.root_sh("pkill -f '[s]ite_router.py' || true")

    def state(self, site, query, post=False):
        """A site's /__state answer, asked from inside the container as checks ask it in the VM."""
        out = self.sh("/usr/bin/python3 %s/src/sitekit/state_query.py %s %s%s"
                      % (SITES_ROOT, site, _q(query), " --post" if post else ""))
        reply_ = json.loads(out)
        if not reply_.get("ok"):
            raise RuntimeError("state %s %s: %s" % (site, query, reply_))
        return reply_["result"]

    def file_size(self, path):
        out = self.sh("stat -c %%s %s 2>/dev/null || echo -1" % _q(path)).strip()
        return int(out or -1)


def _q(s):
    return "'" + str(s).replace("'", "'\"'\"'") + "'"


def docker_ready():
    """The private docker daemon answers and the image exists."""
    try:
        return docker("image", "inspect", IMAGE, check=False, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# == OSWorld's own getters and metrics
# Run in OSWorld's venv (it has playwright, fitz, the evaluator modules). The getters see a stand-in for OSWorld's
# env: files and python commands go to the container (docker exec), the DevTools endpoint is the container's 9222 on
# the host's 127.0.0.1, as the VM's 9222 is. One substitution: OSWorld reads the address bar from the accessibility
# tree (active_url_from_accessTree), which the container lacks; the stand-in reads the shown tab's address over the
# debugging port (/json/list lists the most recently used tab first).
OSWORLD_RUNNER = r'''
import json, os, subprocess, sys, time, logging
logging.disable(logging.CRITICAL)
job = json.loads(sys.stdin.read())
sys.path.insert(0, job["osworld"])
os.chdir(job["osworld"])
import requests
from desktop_env.evaluators import getters, metrics

DOCKER = dict(os.environ, DOCKER_HOST=job["docker_host"])
BOX = job["container"]
CDP = "http://127.0.0.1:%d" % job["cdp_port"]


def dexec(argv, stdin=None):
    return subprocess.run(["docker", "exec", "-i", BOX] + argv, input=stdin, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=DOCKER, timeout=120)


class Controller(object):
    def execute_python_command(self, command):
        p = dexec(["python3", "-c", command])
        return {"status": "success" if p.returncode == 0 else "error", "output": p.stdout.decode(),
                "error": p.stderr.decode(), "returncode": p.returncode}

    def get_file(self, path):
        p = dexec(["cat", path])
        return p.stdout if p.returncode == 0 else None

    def get_vm_platform(self):
        return "Linux"

    def get_vm_desktop_path(self):
        return "/home/user/Desktop"

    def get_vm_directory_tree(self, path):
        p = dexec(["python3", "-c", "import os, json, sys; p = sys.argv[1]; print(json.dumps([[n, os.path.isdir(os.path.join(p, n))] for n in sorted(os.listdir(p))]))", path])
        kids = json.loads(p.stdout.decode() or "[]")
        return {"name": os.path.basename(path), "type": "directory",
                "children": [{"name": n, "type": "directory" if d else "file"} for n, d in kids]}


class Env(object):
    vm_platform = "Linux"
    vm_machine = "x86_64"
    vm_ip = "127.0.0.1"
    server_port = 5000

    def __init__(self):
        self.chromium_port = job["cdp_port"]
        self.cache_dir = job["cache_dir"]
        self.controller = Controller()


def active_url_from_cdp(env, config):
    tabs = [t for t in requests.get(CDP + "/json/list", timeout=10).json() if t.get("type") == "page"
            and not t.get("url", "").startswith("devtools://")]
    return tabs[0]["url"] if tabs else None


import desktop_env.evaluators.getters.chrome as _chrome_getters
_chrome_getters.get_active_url_from_accessTree = active_url_from_cdp  # no accessibility tree in the container


def get_state(env, cfg):
    t = cfg["type"]
    if t == "rule":
        return cfg["rules"]
    if t == "active_url_from_accessTree":
        return active_url_from_cdp(env, cfg)
    return getattr(getters, "get_" + t)(env, cfg)


def evaluate(ev):
    env = Env()
    funcs = ev["func"] if isinstance(ev["func"], list) else [ev["func"]]
    results = ev["result"] if isinstance(ev["result"], list) else [ev["result"]]
    expected = ev.get("expected")
    expecteds = expected if isinstance(expected, list) else [expected] * len(funcs)
    options = ev.get("options", {})
    optionss = options if isinstance(options, list) else [options] * len(funcs)
    conj = ev.get("conj", "and")
    parts = []
    for f, r, e, o in zip(funcs, results, expecteds, optionss):
        got = get_state(env, r)
        want = get_state(env, e) if e else None
        score = float(getattr(metrics, f)(got, want, **(o or {})) if e else getattr(metrics, f)(got, **(o or {})))
        parts.append({"func": f, "result_type": r["type"], "score": score, "got": repr(got)[:400]})
        if conj == "and" and score == 0:
            break
    scores = [p["score"] for p in parts]
    if conj == "and" and (len(scores) < len(funcs) or 0.0 in scores):
        total = 0.0
    elif conj == "or":
        total = max(scores)
    else:
        total = sum(scores) / len(scores)
    return {"score": total, "parts": parts}


def open_tabs(urls):
    """OSWorld's chrome_open_tabs: a new tab per address in the first context, then the start tab closed."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(CDP)
        context = browser.contexts[0]
        for i, url in enumerate(urls):
            page = context.new_page()
            try:
                page.goto(url, timeout=60000, wait_until="commit")
            except Exception:
                pass
            if i == 0:
                context.pages[0].close()
        browser.close()


def close_tabs(urls):
    """OSWorld's chrome_close_tabs: /json/list, then /json/close/<id> for each matching tab."""
    from desktop_env.evaluators.metrics.utils import compare_urls
    tabs = requests.get(CDP + "/json/list", timeout=10).json()
    for url in urls:
        for tab in list(tabs):
            if compare_urls(tab.get("url", ""), url):
                requests.get(CDP + "/json/close/" + tab["id"], timeout=10).raise_for_status()
                tabs.remove(tab)
                break


def inject_js(js):
    """OSWorld's chrome_inject_js (wait_for_load false): evaluate in the first page."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(CDP)
        pages = [pg for c in browser.contexts for pg in c.pages]
        if pages:
            try:
                pages[0].evaluate(js)
            except Exception:
                pass
        browser.close()


def set_cookies(cookies):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(CDP)
        browser.contexts[0].add_cookies(cookies)
        browser.close()


def history_db(items, src, dst):
    """OSWorld's update_browse_history, on its own template database (history_empty.sqlite)."""
    import shutil, sqlite3
    from datetime import datetime, timedelta
    shutil.copy(src, dst)
    for it in items:
        visit_time = datetime.now() - timedelta(seconds=it["visit_time_from_now_in_seconds"])
        ts = int((visit_time - datetime(1601, 1, 1)).total_seconds() * 1000000)
        con = sqlite3.connect(dst)
        cur = con.cursor()
        cur.execute("INSERT INTO urls (url, title, visit_count, typed_count, last_visit_time, hidden) VALUES (?, ?, ?, ?, ?, ?)",
                    (it["url"], it["title"], 1, 0, ts, 0))
        cur.execute("INSERT INTO visits (url, visit_time, from_visit, transition, segment_id, visit_duration) VALUES (?, ?, ?, ?, ?, ?)",
                    (cur.lastrowid, ts, 0, 805306368, 0, 0))
        con.commit()
        con.close()
    return dst


out = {}
try:
    kind = job["kind"]
    if kind == "evaluate":
        out = evaluate(job["evaluator"])
    elif kind == "open_tabs":
        open_tabs(job["urls"])
    elif kind == "close_tabs":
        close_tabs(job["urls"])
    elif kind == "inject_js":
        inject_js(job["js"])
    elif kind == "set_cookies":
        set_cookies(job["cookies"])
    elif kind == "history_db":
        out = {"path": history_db(job["history"], job["src"], job["dst"])}
    out["ok"] = True
except Exception as e:
    import traceback
    out = {"ok": False, "error": "%s: %s" % (type(e).__name__, e), "trace": traceback.format_exc()[-1500:]}
print("@@RESULT@@" + json.dumps(out))
'''


def osworld(job, cache_dir, timeout=300):
    """Run one OSWORLD_RUNNER job in OSWorld's venv; returns its result dict."""
    full = dict(job, osworld=str(OSWORLD), docker_host=DOCKER_HOST, container=CONTAINER, cdp_port=CDP_HOST_PORT,
                cache_dir=str(cache_dir))
    env = dict(os.environ, PYTHONNOUSERSITE="1", TMPDIR=os.environ.get("TMPDIR", "var/tmp"))
    p = subprocess.run([OSWORLD_PY, "-s", "-c", OSWORLD_RUNNER], input=json.dumps(full).encode(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, env=env)
    for line in p.stdout.decode(errors="replace").splitlines()[::-1]:
        if line.startswith("@@RESULT@@"):
            return json.loads(line[len("@@RESULT@@"):])
    raise RuntimeError("OSWorld runner gave no result: %s" % p.stderr.decode(errors="replace")[-1500:])
