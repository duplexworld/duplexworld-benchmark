# ComputerUseWorld Chrome backend (VM side): agent tools over the Chrome DevTools Protocol, stdlib only
"""chrome: the Chrome app module of ComputerUseWorld's VM-side dispatcher.

Plain words. The agent asks Chrome for things the way a person names them on screen: "open the
supplier site", "click Add to cart next to the blue mug", "fill Quantity with 4", "bookmark this
page". This module does each one inside the VM by talking to the Chrome window that is already
on screen, through Chrome's own remote-control port (the DevTools Protocol), and answers with a
short receipt: what was done and whether it worked. It never sends page text back: the agent reads
pages from the screen.

One line: the Chrome module turns a spoken-style request into a real change in the Chrome window
on screen, and answers with a receipt, never with what the page says.

How it connects. OSWorld starts Chrome as `google-chrome --remote-debugging-port=1337` and forwards
9222 to it with socat. This module runs inside the VM (it is uploaded and run through OSWorld's
`/run_python`, one process per request, like SheetsWorld's calc_ops.py) and connects to
127.0.0.1:1337, then 9222, unless CUW_CHROME_PORT names another port. It speaks the protocol over a
small built-in websocket client (RFC 6455), so it needs nothing beyond Python 3.8's standard
library. Keystrokes are used only where Chrome has no protocol call, the way a person uses the
keyboard there: reopening the last closed tab (Ctrl+Shift+T), answering a page's dialog box (Enter
or Escape), confirming an extension's removal (Enter) and the folder chooser of Load unpacked and of
the download folder. They go through XTEST (python3-xlib) or xdotool to the window in front, so
Chrome (or its chooser) is brought to the front first; the receipt says when that was needed.
Every op keeps inside /run_python's 30 s (OP_BUDGET_S); waits for Chrome to save a change to disk
are bounded by it.

Interface for core.py:
 OPS: {"chrome.<verb>": fn(args: dict) -> receipt dict}; fn raises OpError on failure.
 register(table): adds OPS to a dict or to an object with.register(name, fn).
 run(request) -> str: standalone use, {"op", "args"} in, {"status", "receipt", "error", "detail"} out.
A receipt goes to the agent; what only the harness needs (a downloaded file's path when the site named it) is
under the receipt's "_detail", which core.py moves to the reply's "detail".
Agent tools (tools/apps/chrome/agent/tools.json) map chrome_<verb> to op chrome.<verb>.
Non-agent ops: chrome.locate (an anchor to a screen rectangle, for the user's pointer and the
deixis checks), chrome.snapshot (state for the checker and the state probe, never sent to the
agent), chrome.ping.

Chrome versions: the VM has Google Chrome 130.0.6723.58 (docs/VM.md), tested live there and 
container with Chrome for Testing 124 and 130 and Google Chrome 155. Chrome 136 and later refuse
remote debugging on the default profile folder (~/.config/google-chrome): a newer VM Chrome must be
started with another --user-data-dir. This module finds the profile folder of the running Chrome
from its command line, so it works either way.
"""
import base64
import hashlib
import http.client
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlsplit

APP = "chrome"
VERSION = "chrome_ops-1.0"
DEFAULT_PORTS = (1337, 9222)
HOST = os.environ.get("CUW_CHROME_HOST", "127.0.0.1")
CALL_TIMEOUT_S = 10.0
LOAD_TIMEOUT_S = float(os.environ.get("CUW_CHROME_LOAD_TIMEOUT_S", "15"))
DOWNLOAD_TIMEOUT_S = float(os.environ.get("CUW_CHROME_DOWNLOAD_TIMEOUT_S", "20"))
OP_BUDGET_S = float(os.environ.get("CUW_CHROME_OP_BUDGET_S", "24"))  # within core.py's 25 s of /run_python's 30 s
_T0 = [time.time()]  # when the running op started (set by _budgeted)
HOME = os.path.expanduser("~")
MAX_TEXT = 2000           # longest value one form field takes
MAX_FIELDS = 30           # most fields in one fill_form call
FONT_SIZES = {"very small": 9, "small": 12, "medium": 16, "large": 20, "very large": 24}
TRUE_WORDS = {"on", "true", "yes", "enable", "enabled", "checked", "check", "tick", "ticked",
              "selected", "select", "1", "allow", "allowed"}
FALSE_WORDS = {"off", "false", "no", "disable", "disabled", "unchecked", "uncheck", "untick",
               "unticked", "clear", "cleared", "0", "block", "blocked", "deselect"}


# This module's failure reasons, mapped to core.py's error codes (core.ERROR_CODES).
_CODE_OF = {"no_chrome": "unavailable", "unsupported": "unavailable", "no_tab": "not_found",
            "bad_args": "bad_argument", "bad_op": "bad_argument", "not_found": "not_found",
            "ambiguous": "ambiguous", "too_large": "too_large", "timeout": "timeout", "internal": "internal"}


class OpError(Exception):
    """A failed op. `message` is short and safe to show the agent (it never quotes the page). `reason` is this
 module's own word for it, `code` the dispatcher's (core.ERROR_CODES), `effect` what the failure left behind:
 none (nothing changed) or unknown (it may have changed something)."""

    def __init__(self, message, code="failed", effect=None, **extra):
        Exception.__init__(self, message)
        self.message = message
        self.reason = code
        self.code = _CODE_OF.get(code, "app_error")
        self.effect = effect or ("unknown" if code in ("timeout", "failed") else "none")
        self.extra = extra


class _Timeout(OpError):
    pass


class _DialogOpened(Exception):
    def __init__(self, event):
        Exception.__init__(self, "dialog opened")
        self.event = event


# == websocket client
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _mask(data, key):
    if not data:
        return b""
    n = len(data)
    k = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "little") ^ int.from_bytes(k, "little")).to_bytes(n, "little")


def _frame(opcode, payload, mask_key=None):
    """One final client frame (always masked, as RFC 6455 requires of clients)."""
    head = bytearray([0x80 | opcode])
    n = len(payload)
    if n < 126:
        head.append(0x80 | n)
    elif n < 65536:
        head.append(0x80 | 126)
        head += struct.pack(">H", n)
    else:
        head.append(0x80 | 127)
        head += struct.pack(">Q", n)
    key = mask_key if mask_key is not None else os.urandom(4)
    head += key
    return bytes(head) + _mask(payload, key)


class WebSocket(object):
    """Minimal RFC 6455 client: text frames, fragmentation, ping/pong, close."""

    def __init__(self, host, port, path, timeout=CALL_TIMEOUT_S):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        self._buf = bytearray()
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, host, port, key))
        self.sock.sendall(req.encode("ascii"))
        head = self._read_until(b"\r\n\r\n").decode("latin-1").split("\r\n")
        if len(head[0].split()) < 2 or head[0].split()[1] != "101":
            raise OpError("Chrome refused the control connection (%s)" % head[0][:60], "no_chrome")
        headers = {}
        for line in head[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        want = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
        if headers.get("sec-websocket-accept") != want:
            raise OpError("Chrome's control connection answered with a bad handshake", "no_chrome")

    def _recv_some(self):
        try:
            chunk = self.sock.recv(1 << 16)
        except socket.timeout:
            raise _Timeout("Chrome did not answer in time", "timeout")
        if not chunk:
            raise OpError("Chrome closed the control connection", "no_chrome")
        self._buf += chunk

    def _read_exact(self, n):
        while len(self._buf) < n:
            self._recv_some()
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _read_until(self, marker):
        while True:
            i = self._buf.find(marker)
            if i >= 0:
                out = bytes(self._buf[:i])
                del self._buf[:i + len(marker)]
                return out
            if len(self._buf) > 1 << 16:
                raise OpError("Chrome's control connection sent an oversized header", "no_chrome")
            self._recv_some()

    def send_text(self, text):
        self.sock.sendall(_frame(0x1, text.encode("utf-8")))

    def _parse_frame(self):
        """One whole frame from the buffer, or None if it has not fully arrived (nothing consumed)."""
        buf = self._buf
        if len(buf) < 2:
            return None
        b0, b1 = buf[0], buf[1]
        n, pos = b1 & 0x7F, 2
        if n == 126:
            if len(buf) < 4:
                return None
            n, pos = struct.unpack(">H", bytes(buf[2:4]))[0], 4
        elif n == 127:
            if len(buf) < 10:
                return None
            n, pos = struct.unpack(">Q", bytes(buf[2:10]))[0], 10
        key = None
        if b1 & 0x80:
            if len(buf) < pos + 4:
                return None
            key, pos = bytes(buf[pos:pos + 4]), pos + 4
        if len(buf) < pos + n:
            return None
        payload = bytes(buf[pos:pos + n])
        del buf[:pos + n]
        if key:
            payload = _mask(payload, key)
        return b0 & 0x80, b0 & 0x0F, payload

    def recv_text(self, timeout):
        deadline = time.time() + timeout
        parts = []
        while True:
            fr = self._parse_frame()
            while fr is None:
                left = deadline - time.time()
                if left <= 0:
                    raise _Timeout("Chrome did not answer in time", "timeout")
                self.sock.settimeout(max(0.01, left))
                self._recv_some()
                fr = self._parse_frame()
            fin, opcode, payload = fr
            if opcode == 0x9:
                self.sock.sendall(_frame(0xA, payload))
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x8:
                raise OpError("Chrome closed the control connection", "no_chrome")
            parts.append(payload)
            if fin:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        try:
            self.sock.sendall(_frame(0x8, b"\x03\xe8"))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# == DevTools Protocol
def _http_json(host, port, path, timeout=3.0):
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        if resp.status != 200:
            raise OpError("Chrome's control port answered %d" % resp.status, "no_chrome")
        return json.loads(body.decode("utf-8"))
    finally:
        conn.close()


def _candidate_ports():
    env = os.environ.get("CUW_CHROME_PORT", "").strip()
    if env:
        return [int(p) for p in re.split(r"[,\s]+", env) if p]
    return list(DEFAULT_PORTS)


class CDP(object):
    """One browser-level DevTools connection; page sessions are attached with flatten=true."""

    def __init__(self, host=HOST, ports=None, timeout=CALL_TIMEOUT_S):
        self.host = host
        self.timeout = timeout
        last = None
        for port in (ports or _candidate_ports()):
            try:
                self.version = _http_json(host, port, "/json/version")
                self.port = port
                break
            except (OSError, ValueError, OpError) as e:
                last = e
        else:
            raise OpError("Chrome is not running with its control port open (tried %s)"
                          % ", ".join(str(p) for p in (ports or _candidate_ports())), "no_chrome",
                          detail=str(last))
        path = urlsplit(self.version.get("webSocketDebuggerUrl", "")).path or "/devtools/browser"
        self.ws = WebSocket(host, self.port, path, timeout)
        self.next_id = 0
        self.events = []

    def call(self, method, params=None, session=None, timeout=None, stop_on=None):
        self.next_id += 1
        mid = self.next_id
        msg = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send_text(json.dumps(msg))
        deadline = time.time() + (timeout or self.timeout)
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise _Timeout("Chrome did not answer %s in time" % method, "timeout")
            reply = json.loads(self.ws.recv_text(left))
            if reply.get("id") == mid:
                if "error" in reply:
                    err = reply["error"]
                    raise OpError("Chrome refused %s: %s" % (method, err.get("message", "")), "cdp_error",
                                  cdp_code=err.get("code"))
                return reply.get("result", {})
            if "method" in reply:
                self.events.append(reply)
                if stop_on is not None and stop_on(reply):
                    raise _DialogOpened(reply)

    def wait_event(self, pred, timeout):
        """Return the first buffered or new event with pred(event) true, or None after timeout."""
        for i, ev in enumerate(self.events):
            if pred(ev):
                return self.events.pop(i)
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                return None
            try:
                msg = json.loads(self.ws.recv_text(left))
            except _Timeout:
                return None
            if "method" in msg:
                if pred(msg):
                    return msg
                self.events.append(msg)

    def drain(self, wait=0.0):
        self.wait_event(lambda ev: False, wait)

    def close(self):
        self.ws.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# == text matching
_SYMBOLS = re.compile(u"[←-⇿•·›‹»«▶▸▾▼…*]")
_EDGE_PUNCT = re.compile(r"^[\s\"'`.:;,!?()\[\]]+|[\s\"'`.:;,!?()\[\]]+$")


_QUOTES = re.compile(u"[\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f\"'`\u00b4]")


def norm(s):
    """Text as the matching compares it: quote marks folded away (Chrome shows \u2018Do Not Track\u2019, the agent may
 type plain quotes or none), symbols to spaces, spaces collapsed, lower case, edge punctuation off."""
    s = _QUOTES.sub("", "" if s is None else str(s))
    s = _SYMBOLS.sub(" ", s)
    s = re.sub(u"[\\s ​]+", " ", s).strip().lower()
    return _EDGE_PUNCT.sub("", s)


def score(name, q, min_contains=3):
    """4 exact, 3 starts or ends with the words, 2 contains the words, 1 contains the letters."""
    if not name or not q:
        return 0
    if name == q:
        return 4
    if name.startswith(q + " ") or name.endswith(" " + q):
        return 3
    if (" " + q + " ") in (" " + name + " "):
        return 2
    if len(q) >= min_contains and q in name:
        return 1
    return 0


def _quote(s, n=60):
    s = str(s)
    return "'" + (s if len(s) <= n else s[:n - 3] + "...") + "'"


def _sanitize_filename(name, fallback="download"):
    """Chrome's rule for a file name made from a page title: characters illegal in file names become _."""
    s = re.sub(r'[\\/:*?"<>|~\x00-\x1f\x7f]', "_", name or "").strip().strip(".")
    return (s or fallback)[:200]


def _unique_path(folder, name):
    base, ext = os.path.splitext(name)
    path = os.path.join(folder, name)
    k = 1
    while os.path.exists(path):
        path = os.path.join(folder, "%s (%d)%s" % (base, k, ext))
        k += 1
    return path


_STATE_PATH = os.environ.get("CUW_CHROME_STATE", "/tmp/cuw_chrome_ops_state.json")
DIALOG_MSG = "a dialog box is open on the page; answer it first with chrome_click OK or Cancel"


def _state_all():
    try:
        with open(_STATE_PATH) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _state_set(key, value):
    """Keep one key in this module's state file (requests are separate processes); other keys are kept."""
    d = _state_all()
    d[key] = value
    try:
        tmp = _STATE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, _STATE_PATH)
    except OSError:
        pass


def _dialog_state():
    return _state_all().get("dialog") or {}


def _set_dialog_state(dialog):
    _state_set("dialog", dialog)


def _left(margin=1.5):
    """Seconds the running op may still wait, keeping it inside /run_python's kill (see OP_BUDGET_S)."""
    return max(0.5, OP_BUDGET_S - (time.time() - _T0[0]) - margin)


def _truthy(value, what):
    v = norm(value)
    if v in TRUE_WORDS:
        return True
    if v in FALSE_WORDS:
        return False
    raise OpError("%s takes on or off, not %s" % (what, _quote(value)), "bad_args")


def normalize_url(url):
    """An address as typed in the address bar: add http:// to a bare host; refuse searches."""
    u = (url or "").strip()
    if not u:
        raise OpError("give the address to open", "bad_args")
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:", u) and not re.match(r"^[^/:]+:\d+(/|$)", u):
        return u
    if " " in u or ("." not in u and not u.startswith("localhost") and ":" not in u):
        raise OpError("%s is not a web address; give the address of the page" % _quote(u), "bad_args")
    return "http://" + u


# == page-side library
# Runs in an isolated world of the page (the page's own scripts cannot see or change it). It finds
# elements the way a person names them on screen: by visible text, accessible name or label.
_JS_LIB = r"""
(() => {
if (globalThis.__cuw && globalThis.__cuw.v === 11) return;
const C = {v: 11};
const SYM = /[←-⇿•·›‹»«▶▸▾▼…*]/g;
const EDGE = /^[\s"'`.:;,!?()\[\]]+|[\s"'`.:;,!?()\[\]]+$/g;
const QUOTES = /[\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f"'`\u00b4]/g;  // quote marks fold away
const norm = (s) => String(s == null ? '' : s).replace(QUOTES, '').replace(SYM, ' ').replace(/[\s ​]+/g, ' ').trim().toLowerCase().replace(EDGE, '');
C.norm = norm;
const parentOf = (el) => {
  if (el.parentElement) return el.parentElement;
  const r = el.getRootNode && el.getRootNode();
  return (r && r.host) ? r.host : null;
};
const styleOf = (el) => (el.ownerDocument.defaultView || window).getComputedStyle(el);
function* walk(root, ox, oy, depth) {
  for (const el of root.querySelectorAll('*')) {
    yield [el, ox, oy];
    if (el.shadowRoot) yield* walk(el.shadowRoot, ox, oy, depth);
    if ((el.tagName === 'IFRAME' || el.tagName === 'FRAME') && depth < 3) {
      let doc = null;
      try { doc = el.contentDocument; } catch (e) { doc = null; }
      if (doc && doc.documentElement) {
        const r = el.getBoundingClientRect();
        const cs = styleOf(el);
        yield* walk(doc, ox + r.left + (parseFloat(cs.borderLeftWidth) || 0) + (parseFloat(cs.paddingLeft) || 0),
                    oy + r.top + (parseFloat(cs.borderTopWidth) || 0) + (parseFloat(cs.paddingTop) || 0), depth + 1);
      }
    }
  }
}
C.walk = walk;
function isVisible(el) {
  if (!el || !el.isConnected || !el.getBoundingClientRect) return false;
  const r = el.getBoundingClientRect();
  if (r.width < 1 || r.height < 1) return false;
  const cs = styleOf(el);
  if (cs.visibility !== 'visible' || cs.display === 'none') return false;
  if (el.checkVisibility && !el.checkVisibility({opacityProperty: true, visibilityProperty: true})) return false;
  return true;
}
C.isVisible = isVisible;
const textOf = (el) => {
  const t = (el.innerText !== undefined && el.innerText !== null) ? el.innerText : el.textContent;
  return t || '';
};
function byIds(el, attr) {
  const ids = (el.getAttribute(attr) || '').split(/\s+/).filter(Boolean);
  if (!ids.length) return '';
  const root = el.getRootNode();
  return ids.map((id) => {
    const n = (root.getElementById ? root.getElementById(id) : null) || el.ownerDocument.getElementById(id);
    return n ? textOf(n) : '';
  }).join(' ');
}
function labelOwnText(label) {
  const c = label.cloneNode(true);
  c.querySelectorAll('select,textarea,input,option,button').forEach((n) => n.remove());
  return c.textContent || '';
}
function nearbyLabel(el) {
  const prevText = el.previousSibling;
  if (prevText && prevText.nodeType === 3 && norm(prevText.data) && norm(prevText.data).length <= 80) return prevText.data;
  let node = el;
  for (let lvl = 0; lvl < 3 && node; lvl += 1) {
    let p = node.previousElementSibling;
    while (p) {
      if (p.matches && p.matches('input,select,textarea,button')) break;
      if (isVisible(p)) {
        const t = norm(textOf(p));
        if (t && t.length <= 80) return textOf(p);
        if (t) break;
      }
      p = p.previousElementSibling;
    }
    node = node.parentElement;
    if (!node) break;
    if (node.tagName === 'TD' || node.tagName === 'DD') {
      const prev = node.previousElementSibling;
      if (prev) { const t = norm(textOf(prev)); if (t && t.length <= 80) return textOf(prev); }
    }
    if (node.matches('form,fieldset,body,table,tr,ul,ol')) break;
  }
  return '';
}
function fieldLabel(el) {
  let t = byIds(el, 'aria-labelledby'); if (norm(t)) return t;
  t = el.getAttribute('aria-label'); if (norm(t)) return t;
  if (el.labels && el.labels.length) { t = Array.from(el.labels).map(labelOwnText).join(' '); if (norm(t)) return t; }
  if (el.tagName && el.tagName.startsWith('CR-')) { t = el.getAttribute('label'); if (norm(t)) return t; }
  t = el.getAttribute('placeholder'); if (norm(t)) return t;
  t = el.getAttribute('title'); if (norm(t)) return t;
  return nearbyLabel(el);
}
C.fieldLabel = fieldLabel;
function accName(el) {
  let t = byIds(el, 'aria-labelledby'); if (norm(t)) return t;
  t = el.getAttribute('aria-label'); if (norm(t)) return t;
  const tag = el.tagName;
  if (tag === 'INPUT') {
    const ty = (el.type || '').toLowerCase();
    if (ty === 'submit' || ty === 'button' || ty === 'reset') return el.value || (ty === 'submit' ? 'Submit' : (ty === 'reset' ? 'Reset' : ''));
    if (ty === 'image') return el.alt || el.value || '';
    return fieldLabel(el);
  }
  if (tag === 'SELECT' || tag === 'TEXTAREA') return fieldLabel(el);
  if (tag === 'IMG') return el.alt || el.title || '';
  t = textOf(el);
  if (!norm(t) && el.shadowRoot) t = el.shadowRoot.textContent || '';
  if (!norm(t)) { const img = el.querySelector('img[alt]'); if (img) t = img.alt; }
  if (!norm(t)) { const s = el.querySelector('svg title'); if (s) t = s.textContent; }
  if (!norm(t)) t = el.getAttribute('title') || '';
  return t || '';
}
const CLICK_SEL = ['a[href]', 'button', 'input[type=button]', 'input[type=submit]', 'input[type=reset]',
  'input[type=image]', 'input[type=checkbox]', 'input[type=radio]', 'summary', 'select', 'label',
  '[role=button]', '[role=link]', '[role=tab]', '[role=menuitem]', '[role=menuitemcheckbox]',
  '[role=menuitemradio]', '[role=option]', '[role=checkbox]', '[role=radio]', '[role=switch]',
  '[role=treeitem]', '[onclick]', '[tabindex]:not([tabindex="-1"])', 'cr-button', 'cr-icon-button',
  'cr-link-row', 'cr-toggle', 'cr-checkbox', 'cr-radio-button', 'cr-expand-button',
  'controlled-radio-button', 'settings-toggle-button'].join(',');
const isClickable = (el) => !!(el.matches && el.matches(CLICK_SEL));
function clickableAncestor(el) {
  let e = el;
  for (let n = 0; e && n < 12; n += 1) {
    if (isClickable(e)) return e;
    if (e.tagName === 'BODY') break;
    e = parentOf(e);
  }
  e = el;
  for (let n = 0; e && n < 6; n += 1) {
    if (e.nodeType === 1 && styleOf(e).cursor === 'pointer') {
      let top = e;
      let p = parentOf(e);
      while (p && p.nodeType === 1 && p.tagName !== 'BODY' && styleOf(p).cursor === 'pointer') { top = p; p = parentOf(p); }
      return top;
    }
    e = parentOf(e);
  }
  return null;
}
function kindOf(el) {
  const tag = el.tagName; const role = (el.getAttribute('role') || '').toLowerCase();
  if (tag === 'A' || role === 'link') return 'link';
  if (tag === 'INPUT' && el.type === 'checkbox') return 'checkbox';
  if (tag === 'INPUT' && el.type === 'radio') return 'radio';
  if (tag === 'SELECT') return 'list';
  if (role) return role;
  if (tag === 'BUTTON' || tag === 'INPUT' || tag === 'SUMMARY' || tag.startsWith('CR-')) return 'button';
  if (tag === 'LABEL') return 'label';
  return 'item';
}
function hasOwnText(el) {
  for (const n of el.childNodes) if (n.nodeType === 3 && n.data.trim()) return true;
  return false;
}
function score(name, q, minContains) {
  if (!name || !q) return 0;
  if (name === q) return 4;
  if (name.startsWith(q + ' ') || name.endsWith(' ' + q)) return 3;
  if ((' ' + name + ' ').indexOf(' ' + q + ' ') >= 0) return 2;
  if (q.length >= (minContains || 3) && name.indexOf(q) >= 0) return 1;
  return 0;
}
const FIELD_SEL = 'input,textarea,select,[contenteditable=""],[contenteditable="true"],[role=textbox],[role=searchbox],[role=combobox],[role=spinbutton],[role=checkbox],[role=radio],[role=switch],cr-input,cr-textarea,cr-toggle,cr-checkbox';
function isField(el) {
  if (!el.matches || !el.matches(FIELD_SEL)) return false;
  if (el.tagName === 'INPUT') {
    const ty = (el.type || 'text').toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image'].includes(ty)) return false;
  }
  return true;
}
function fieldKind(el) {
  const tag = el.tagName; const role = (el.getAttribute('role') || '').toLowerCase();
  if (tag === 'SELECT') return el.multiple ? 'multiselect' : 'select';
  if (tag === 'TEXTAREA') return 'text';
  if (tag === 'INPUT') {
    const ty = (el.type || 'text').toLowerCase();
    if (ty === 'checkbox') return 'checkbox';
    if (ty === 'radio') return 'radio';
    if (ty === 'file') return 'file';
    if (['date', 'time', 'datetime-local', 'month', 'week', 'color', 'range'].includes(ty)) return 'setter';
    if (ty === 'password') return 'password';
    return 'text';
  }
  if (tag === 'CR-TOGGLE' || tag === 'CR-CHECKBOX' || role === 'checkbox' || role === 'switch') return 'checkbox';
  if (role === 'radio') return 'radio';
  if (tag === 'CR-INPUT' || tag === 'CR-TEXTAREA') return 'crinput';
  return 'text';
}
function fieldVisible(el) {
  if (isVisible(el)) return true;
  if (el.labels) for (const l of el.labels) if (isVisible(l)) return true;
  return false;
}
function rectOf(el, ox, oy) {
  const r = el.getBoundingClientRect();
  return {x: r.left + ox, y: r.top + oy, w: r.width, h: r.height};
}
function frameOffset(el) {
  let ox = 0; let oy = 0;
  let win = el.ownerDocument.defaultView;
  for (let n = 0; win && n < 5; n += 1) {
    let fe = null;
    try { fe = win.frameElement; } catch (e) { fe = null; }
    if (!fe) break;
    const r = fe.getBoundingClientRect();
    const cs = styleOf(fe);
    ox += r.left + (parseFloat(cs.borderLeftWidth) || 0) + (parseFloat(cs.paddingLeft) || 0);
    oy += r.top + (parseFloat(cs.borderTopWidth) || 0) + (parseFloat(cs.paddingTop) || 0);
    win = fe.ownerDocument.defaultView;
  }
  return [ox, oy];
}
function deepContains(a, b) {
  let e = b;
  for (let n = 0; e && n < 200; n += 1) { if (e === a) return true; e = parentOf(e); }
  return false;
}
function chain(el) {
  const out = [];
  let e = el;
  for (let n = 0; e && n < 400; n += 1) { out.push(e); e = parentOf(e) || (e.ownerDocument && e.ownerDocument.defaultView && e.ownerDocument.defaultView.frameElement) || null; }
  return out.reverse();
}
function lcaDepth(a, b) {
  const ca = chain(a); const cb = chain(b);
  let i = 0;
  while (i < ca.length && i < cb.length && ca[i] === cb[i]) i += 1;
  return i;
}
function inViewport(r) {
  return r.y + r.h > 0 && r.y < innerHeight && r.x + r.w > 0 && r.x < innerWidth;
}
function collect(q, mode, minContains) {
  const out = [];
  for (const [el, ox, oy] of walk(document, 0, 0, 0)) {
    let name = null; let kind = null;
    if (mode === 'field') {
      if (!isField(el) || !fieldVisible(el)) continue;
      name = fieldLabel(el); kind = fieldKind(el);
    } else if (isClickable(el)) {
      const toggle = el.tagName === 'INPUT' && (el.type === 'checkbox' || el.type === 'radio');
      if (!isVisible(el) && !(toggle && fieldVisible(el))) continue;
      name = accName(el); kind = kindOf(el);
    } else if (mode === 'any' && hasOwnText(el)) {
      if (!isVisible(el)) continue;
      name = textOf(el); kind = 'text';
    } else continue;
    const n = norm(name);
    if (!n || n.length > 400) continue;
    const s = score(n, q, minContains);
    if (s) out.push({el, ox, oy, s, len: n.length, kind});
  }
  return out;
}
function dedupe(cands) {
  const keep = cands.filter((a) => !cands.some((b) => b !== a && b.el !== a.el &&
      (deepContains(a.el, b.el) || (a.el.tagName === 'LABEL' && a.el.control === b.el))));
  return keep.filter((c, i) => keep.findIndex((d) => d.el === c.el) === i);
}
function byPosition(list) {
  list.forEach((c) => { c.r = rectOf(c.el, c.ox, c.oy); });
  list.sort((a, b) => (Math.abs(a.r.y - b.r.y) > 4 ? a.r.y - b.r.y : a.r.x - b.r.x));
  return list;
}
function narrowNear(top, near) {
  const nq = norm(near);
  let anchors = collect(nq, 'any', 1);
  if (!anchors.length) return null;
  const nb = Math.max(...anchors.map((a) => a.s));
  anchors = dedupe(anchors.filter((a) => a.s === nb));
  const scored = top.map((c) => {
    let d = -1; let dist = 1e12;
    const cr = rectOf(c.el, c.ox, c.oy);
    for (const a of anchors) {
      if (a.el === c.el || deepContains(c.el, a.el) && c.el.tagName === 'BODY') continue;
      const ad = lcaDepth(c.el, a.el);
      const ar = rectOf(a.el, a.ox, a.oy);
      const dd = Math.hypot((ar.x + ar.w / 2) - (cr.x + cr.w / 2), (ar.y + ar.h / 2) - (cr.y + cr.h / 2));
      if (ad > d || (ad === d && dd < dist)) { d = ad; dist = dd; }
    }
    return {c, d, dist};
  });
  const maxD = Math.max(...scored.map((s) => s.d));
  let tied = scored.filter((s) => s.d === maxD);
  if (tied.length > 1) {
    const minDist = Math.min(...tied.map((s) => s.dist));
    tied = tied.filter((s) => s.dist - minDist < 2);
  }
  return tied.map((s) => s.c);
}
C.pick = function (text, opts) {
  opts = opts || {};
  const q = norm(text);
  if (!q) return {found: 0, error: 'empty'};
  const mode = opts.mode || 'click';
  let cands = collect(q, mode === 'click' ? 'click' : mode, opts.minContains || 3);
  if (mode === 'click' && !cands.length) {
    cands = collect(q, 'any', opts.minContains || 3).map((c) => Object.assign(c, {el: clickableAncestor(c.el) || c.el}));
  }
  if (opts.within) cands = cands.filter((c) => C.within && deepContains(C.within, c.el));
  if (!cands.length) return {found: 0};
  const best = Math.max(...cands.map((c) => c.s));
  let top = dedupe(cands.filter((c) => c.s === best));
  if (opts.near) {
    const narrowed = narrowNear(top, opts.near);
    if (narrowed === null) return {found: top.length, near_missing: true};
    top = narrowed;
  }
  byPosition(top);
  let chosen = null;
  if (opts.occurrence) {
    if (opts.occurrence > top.length) return {found: top.length, occurrence_missing: true};
    chosen = top[opts.occurrence - 1];
  } else if (top.length === 1) {
    chosen = top[0];
  } else {
    const inView = top.filter((c) => inViewport(c.r));
    if (inView.length === 1) chosen = inView[0];
    else return {found: top.length, ambiguous: true};
  }
  C.last = chosen.el; C.lastOff = [chosen.ox, chosen.oy]; C.lastRange = null;
  const el = chosen.el;
  if (opts.tight && chosen.kind === 'text') C.lastRange = textRange(el, text);
  return {found: top.length, kind: chosen.kind, tag: el.tagName.toLowerCase(), score: best,
    href: (el.tagName === 'A' && el.href) ? String(el.href) : null,
    same_origin: (el.tagName === 'A' && el.href) ? (new URL(el.href, location.href).origin === location.origin) : null,
    rect: rectOf(el, chosen.ox, chosen.oy), in_view: inViewport(rectOf(el, chosen.ox, chosen.oy))};
};
function textRange(el, text) {
  const want = String(text).trim().toLowerCase();
  if (!want) return null;
  try {
    const doc = el.ownerDocument;
    const w = doc.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = w.nextNode())) {
      const idx = node.data.toLowerCase().indexOf(want);
      if (idx >= 0) {
        const r = doc.createRange();
        r.setStart(node, idx); r.setEnd(node, idx + want.length);
        return r;
      }
    }
  } catch (e) { /* the element rectangle is used instead */ }
  return null;
}
C.prepareClick = function () {
  const el = C.last;
  if (!el || !el.isConnected) return {gone: true};
  el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
  const off = frameOffset(el);
  const r = rectOf(el, off[0], off[1]);
  const cr = el.getBoundingClientRect();
  const x = cr.left + Math.min(cr.width / 2, Math.max(2, cr.width - 2));
  const y = cr.top + cr.height / 2;
  let root = el.ownerDocument;
  let hit = root.elementFromPoint(x, y);
  for (let n = 0; hit && hit.shadowRoot && n < 30; n += 1) {
    const inner = hit.shadowRoot.elementFromPoint(x, y);
    if (!inner || inner === hit) break;
    hit = inner;
  }
  let ok = false;
  if (hit) {
    if (hit === el || deepContains(el, hit)) ok = true;
    else if (deepContains(hit, el)) ok = (chain(el).length - chain(hit).length) <= 3;
    else {
      const lab = hit.closest ? hit.closest('label') : null;
      if (lab && (lab.control === el || deepContains(lab, el))) ok = true;
      if (el.labels) for (const l of el.labels) if (l === hit || deepContains(l, hit)) ok = true;
    }
  }
  return {x: r.x + (x - cr.left), y: r.y + (y - cr.top), hit: ok, hit_tag: hit ? hit.tagName.toLowerCase() : null,
    frame: el.ownerDocument !== document};
};
C.clickLast = function () { C.last.click(); return true; };
C.markDownload = function () { if (C.last && C.last.tagName === 'A') { C.last.setAttribute('download', ''); return true; } return false; };
function radioGroup(el) {
  const fs = el.closest('fieldset');
  const rg = el.closest('[role=radiogroup]');
  let label = '';
  let members = [];
  if (rg) { label = accName(rg) || nearbyLabel(rg); members = Array.from(rg.querySelectorAll('input[type=radio],[role=radio]')); }
  else if (fs) { const lg = fs.querySelector('legend'); label = lg ? textOf(lg) : (fs.getAttribute('aria-label') || ''); members = Array.from(fs.querySelectorAll('input[type=radio]')).filter((r) => !el.name || r.name === el.name); }
  if ((!members.length) && el.name) {
    const scope = el.form || el.ownerDocument;
    members = Array.from(scope.querySelectorAll('input[type=radio]')).filter((r) => r.name === el.name);
  }
  if (!norm(label) && members.length) {
    const first = members[0];
    let p = first.parentElement;
    for (let n = 0; p && n < 4 && !norm(label); n += 1) {
      const prev = p.previousElementSibling;
      if (prev && isVisible(prev)) { const t = norm(textOf(prev)); if (t && t.length <= 80) label = textOf(prev); }
      if (p.contains(members[members.length - 1]) && !norm(label)) { const lt = nearbyLabel(p); if (norm(lt)) label = lt; }
      p = p.parentElement;
    }
  }
  return {label, members};
}
C.planFill = function (fields) {
  C.fill = [];
  const plan = [];
  for (let i = 0; i < fields.length; i += 1) {
    const want = fields[i].field; const value = fields[i].value;
    const q = norm(want);
    let cands = collect(q, 'field', 3);
    const groups = [];
    const seen = new Set();
    for (const [el] of walk(document, 0, 0, 0)) {
      if (!(el.tagName === 'INPUT' && el.type === 'radio') && (el.getAttribute && el.getAttribute('role')) !== 'radio') continue;
      if (seen.has(el) || !fieldVisible(el)) continue;
      const g = radioGroup(el);
      g.members.forEach((m) => seen.add(m));
      const s = score(norm(g.label), q, 3);
      if (s) groups.push({s, g});
    }
    const best = cands.length ? Math.max(...cands.map((c) => c.s)) : 0;
    const gbest = groups.length ? Math.max(...groups.map((g) => g.s)) : 0;
    if (gbest && gbest >= best) {
      const gs = groups.filter((g) => g.s === gbest);
      if (gs.length > 1) { plan.push({i, error: 'ambiguous', found: gs.length}); continue; }
      const vq = norm(value);
      const opts = gs[0].g.members.map((m) => ({m, s: score(norm(fieldLabel(m) || m.value), vq, 1)})).filter((o) => o.s);
      if (!opts.length) { plan.push({i, error: 'no_option', choices: gs[0].g.members.map((m) => (fieldLabel(m) || m.value || '').trim()).filter(Boolean).slice(0, 20)}); continue; }
      const ob = Math.max(...opts.map((o) => o.s));
      const os = opts.filter((o) => o.s === ob);
      if (os.length > 1) { plan.push({i, error: 'option_ambiguous'}); continue; }
      C.fill[i] = os[0].m;
      plan.push({i, kind: 'radio_option'});
      continue;
    }
    if (!cands.length) {
      if (/^\//.test(String(value || ''))) {
        const btns = collect(q, 'click', 3);
        if (btns.length) {
          const b = btns[0].el;
          const form = b.closest ? b.closest('form') : null;
          const files = Array.from((form || b.ownerDocument).querySelectorAll('input[type=file]'));
          if (files.length === 1) { C.fill[i] = files[0]; plan.push({i, kind: 'file'}); continue; }
        }
      }
      plan.push({i, error: 'not_found'}); continue;
    }
    let top = dedupe(cands.filter((c) => c.s === best));
    if (top.length > 1 && fields[i].occurrence) {
      byPosition(top);
      if (fields[i].occurrence <= top.length) top = [top[fields[i].occurrence - 1]];
      else { plan.push({i, error: 'occurrence_missing'}); continue; }
    }
    if (top.length > 1) {
      byPosition(top);
      const inView = top.filter((c) => inViewport(c.r));
      if (inView.length === 1) top = inView;
    }
    if (top.length > 1) { plan.push({i, error: 'ambiguous', found: top.length}); continue; }
    const el = top[0].el;
    const kind = fieldKind(el);
    C.fill[i] = el;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') { plan.push({i, error: 'disabled', kind}); continue; }
    if ((el.readOnly && kind !== 'checkbox' && kind !== 'radio' && kind !== 'file')) { plan.push({i, error: 'readonly', kind}); continue; }
    if (kind === 'select' || kind === 'multiselect') {
      const vq = norm(value);
      const opts = Array.from(el.options).map((o) => ({o, s: Math.max(score(norm(o.text), vq, 1), (o.value === value ? 4 : 0))})).filter((x) => x.s && !x.o.disabled);
      if (!opts.length) { plan.push({i, error: 'no_option', kind, choices: Array.from(el.options).filter((o) => !o.disabled && o.value !== '').map((o) => o.text.trim()).filter(Boolean).slice(0, 20)}); continue; }
      const ob = Math.max(...opts.map((x) => x.s));
      const os = opts.filter((x) => x.s === ob);
      if (os.length > 1) { plan.push({i, error: 'option_ambiguous', kind}); continue; }
      C.fillOption = C.fillOption || {};
      C.fillOption[i] = os[0].o;
    }
    plan.push({i, kind, input_type: (el.type || '').toLowerCase()});
  }
  if (fields.length) {
    const f0 = C.fill.find((x) => x);
    C.within = f0 ? (f0.closest ? f0.closest('form') : null) : null;
  }
  return plan;
};
C.applyFill = function (i, value, truth) {
  const el = C.fill[i];
  const kind = fieldKind(el);
  const fire = (t) => el.dispatchEvent(new Event(t, {bubbles: true, composed: true}));
  if (kind === 'select' || kind === 'multiselect') {
    const o = C.fillOption[i];
    if (kind === 'multiselect') o.selected = true; else el.value = o.value;
    if (!o.selected) o.selected = true;
    fire('input'); fire('change');
    return {ok: true};
  }
  if (kind === 'checkbox') {
    const isOn = () => !!(el.checked || el.getAttribute('aria-checked') === 'true' || (el.tagName.startsWith('CR-') && el.hasAttribute('checked')));
    if (isOn() !== truth) el.click();
    return {ok: isOn() === truth};
  }
  if (kind === 'radio') {
    if (truth === false) return {ok: false, error: 'radio_off'};
    el.click();
    return {ok: !!(el.checked || el.getAttribute('aria-checked') === 'true')};
  }
  if (kind === 'setter' || kind === 'text' || kind === 'password' || kind === 'crinput') {
    let target = el;
    if (kind === 'crinput') target = (el.inputElement || (el.shadowRoot && el.shadowRoot.querySelector('input,textarea'))) || el;
    let v = String(value);
    if (target.type === 'date' && !/^\d{4}-\d{2}-\d{2}$/.test(v)) {
      const d = new Date(v);
      if (!isNaN(d)) v = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    }
    const win = target.ownerDocument.defaultView;
    const proto = target.tagName === 'TEXTAREA' ? win.HTMLTextAreaElement.prototype : win.HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) desc.set.call(target, v);
    else if (target.isContentEditable) target.textContent = v;
    else target.value = v;
    target.dispatchEvent(new Event('input', {bubbles: true, composed: true}));
    target.dispatchEvent(new Event('change', {bubbles: true, composed: true}));
    return {ok: true};
  }
  return {ok: false, error: 'kind'};
};
C.focusSelect = function (i) {
  let el = C.fill[i];
  if (fieldKind(el) === 'crinput') el = (el.inputElement || (el.shadowRoot && el.shadowRoot.querySelector('input,textarea'))) || el;
  el.scrollIntoView({block: 'center', behavior: 'instant'});
  el.focus();
  if (el.isContentEditable) {
    const sel = el.ownerDocument.getSelection();
    const range = el.ownerDocument.createRange();
    range.selectNodeContents(el);
    sel.removeAllRanges(); sel.addRange(range);
  } else {
    try { el.select(); } catch (e) { /* number inputs */ }
  }
  const active = el.getRootNode().activeElement;
  return {focused: active === el};
};
C.valueOf = function (i) {
  let el = C.fill[i];
  if (fieldKind(el) === 'crinput') el = (el.inputElement || (el.shadowRoot && el.shadowRoot.querySelector('input,textarea'))) || el;
  return el.isContentEditable ? el.innerText : String(el.value);
};
C.scroller = function () {
  const se = document.scrollingElement || document.documentElement;
  const bodyStyle = styleOf(document.body || se);
  if (se.scrollHeight > se.clientHeight + 2 && bodyStyle.overflowY !== 'hidden') return se;
  let best = null; let area = 0;
  for (const [el] of walk(document, 0, 0, 0)) {
    if (el.scrollHeight > el.clientHeight + 2 && /(auto|scroll|overlay)/.test(styleOf(el).overflowY) && isVisible(el)) {
      const r = el.getBoundingClientRect();
      const a = Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0)) * Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0));
      if (a > area) { best = el; area = a; }
    }
  }
  return best || se;
};
C.scroll = function (where) {
  const s = C.scroller();
  const isDoc = s === (document.scrollingElement || document.documentElement);
  const before = s.scrollTop;
  const page = (isDoc ? innerHeight : s.clientHeight) * 0.85;
  if (where === 'page_down') s.scrollBy({top: page, behavior: 'instant'});
  else if (where === 'page_up') s.scrollBy({top: -page, behavior: 'instant'});
  else if (where === 'top') s.scrollTo({top: 0, behavior: 'instant'});
  else if (where === 'bottom') s.scrollTo({top: s.scrollHeight, behavior: 'instant'});
  return {moved: Math.abs(s.scrollTop - before) > 1, at_top: s.scrollTop <= 1,
    at_bottom: s.scrollTop + s.clientHeight >= s.scrollHeight - 2};
};
C.findText = function (text, occurrence) {
  const q = norm(text);
  if (!q) return {found: 0};
  const cands = dedupe(collect(q, 'any', 1).filter((c) => c.kind === 'text' || hasOwnText(c.el)));
  if (!cands.length) return {found: 0};
  byPosition(cands);
  const n = occurrence || 1;
  if (n > cands.length) return {found: cands.length, occurrence_missing: true};
  const el = cands[n - 1].el;
  el.scrollIntoView({block: 'center', behavior: 'instant'});
  try {
    const doc = el.ownerDocument;
    const w = doc.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node; let done = false;
    while (!done && (node = w.nextNode())) {
      const idx = node.data.toLowerCase().indexOf(String(text).trim().toLowerCase());
      if (idx >= 0) {
        const r = doc.createRange(); r.setStart(node, idx); r.setEnd(node, idx + String(text).trim().length);
        const sel = doc.getSelection(); sel.removeAllRanges(); sel.addRange(r); done = true;
      }
    }
    if (!done) { const r = doc.createRange(); r.selectNodeContents(el); const sel = doc.getSelection(); sel.removeAllRanges(); sel.addRange(r); }
  } catch (e) { /* selection is a nicety */ }
  C.last = el; C.lastOff = [cands[n - 1].ox, cands[n - 1].oy];
  return {found: cands.length};
};
C.lastRect = function (scroll) {
  const el = C.last;
  if (!el || !el.isConnected) return null;
  if (scroll) el.scrollIntoView({block: 'center', behavior: 'instant'});
  const off = frameOffset(el);
  let r = rectOf(el, off[0], off[1]);
  if (C.lastRange) {
    const rr = C.lastRange.getBoundingClientRect();
    if (rr.width >= 1 && rr.height >= 1) r = {x: rr.left + off[0], y: rr.top + off[1], w: rr.width, h: rr.height};
  }
  return {rect: r, in_view: inViewport(r)};
};
C.pickCss = function (css) {
  let el = null;
  try { el = document.querySelector(css); } catch (e) { return {found: 0, bad_css: true}; }
  if (!el) return {found: 0};
  C.last = el; C.lastOff = [0, 0];
  const r = rectOf(el, 0, 0);
  return {found: 1, rect: r, in_view: inViewport(r), visible: isVisible(el)};
};
C.metrics = function () {
  return {sx: window.screenX, sy: window.screenY, ow: window.outerWidth, oh: window.outerHeight,
    iw: window.innerWidth, ih: window.innerHeight, dpr: window.devicePixelRatio,
    scr: [window.screen.width, window.screen.height], vv: window.visualViewport ? {
      x: window.visualViewport.offsetLeft, y: window.visualViewport.offsetTop, s: window.visualViewport.scale} : null};
};
C.formState = function () {
  const out = [];
  for (const [el] of walk(document, 0, 0, 0)) {
    if (!isField(el) || !fieldVisible(el)) continue;
    const kind = fieldKind(el);
    const item = {label: norm(fieldLabel(el)).slice(0, 120), kind, name: el.getAttribute('name') || el.id || ''};
    if (kind === 'checkbox' || kind === 'radio') item.checked = !!(el.checked || el.getAttribute('aria-checked') === 'true' || (el.tagName.startsWith('CR-') && el.hasAttribute('checked')));
    else if (kind === 'select') item.value = el.selectedOptions && el.selectedOptions[0] ? el.selectedOptions[0].text.trim() : '';
    else if (kind === 'multiselect') item.value = Array.from(el.selectedOptions || []).map((o) => o.text.trim());
    else if (kind === 'password') item.value = el.value ? '***' : '';
    else if (kind === 'file') item.value = Array.from(el.files || []).map((f) => f.name);
    else if (kind === 'crinput') item.value = String(el.value || '');
    else item.value = el.isContentEditable ? el.innerText.slice(0, 500) : String(el.value == null ? '' : el.value).slice(0, 500);
    out.push(item);
    if (out.length >= 200) break;
  }
  return out;
};
globalThis.__cuw = C;
})();
"""


# == pages and tabs
def _is_user_tab(info):
    url = info.get("url", "")
    if info.get("type") != "page" or info.get("subtype"):
        return False
    if url.startswith("devtools://") or url.startswith("chrome-untrusted://") or ".top-chrome" in url:
        return False
    if url.startswith("chrome://newtab-footer") or url.startswith("chrome-search://"):
        return False
    return True


class Page(object):
    """One tab with an attached flat session."""

    def __init__(self, cdp, info, enable=True):
        self.cdp = cdp
        self.info = info
        self.tid = info["targetId"]
        self.sid = cdp.call("Target.attachToTarget", {"targetId": self.tid, "flatten": True})["sessionId"]
        self._ctx = None
        self._frame = None
        self.blocked = False
        if enable:
            self.call("Page.enable")

    def call(self, method, params=None, timeout=None, stop_on=None):
        return self.cdp.call(method, params, session=self.sid, timeout=timeout, stop_on=stop_on)

    def _mine(self, ev):
        return ev.get("sessionId") == self.sid

    def main_frame(self):
        if self._frame is None:
            self._frame = self.call("Page.getFrameTree")["frameTree"]["frame"]["id"]
        return self._frame

    def eval_main(self, expr, await_promise=False, timeout=None, by_value=True):
        r = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": by_value,
                                           "awaitPromise": await_promise, "userGesture": True},
                      timeout=timeout)
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            msg = (d.get("exception") or {}).get("description") or d.get("text") or "script error"
            raise OpError("Chrome could not run the action on this page (%s)" % msg.split("\n")[0][:160], "page_script")
        res = r.get("result", {})
        return res.get("value") if by_value else res

    def js(self, call_expr, timeout=None, by_value=True, _retry=True):
        if self._ctx is None:
            self._frame = None
            fid = self.main_frame()
            self._ctx = self.call("Page.createIsolatedWorld", {"frameId": fid, "worldName": "cuw_b04"})["executionContextId"]
        try:
            r = self.call("Runtime.evaluate", {"expression": _JS_LIB + "\n;(" + call_expr + ")", "contextId": self._ctx,
                                               "returnByValue": by_value, "awaitPromise": True, "userGesture": True},
                          timeout=timeout)
        except OpError as e:
            if _retry and ("context" in e.message.lower() or "frame" in e.message.lower()):
                self._ctx = None
                return self.js(call_expr, timeout, by_value, _retry=False)
            raise
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            msg = (d.get("exception") or {}).get("description") or d.get("text") or "script error"
            raise OpError("Chrome could not run the action on this page (%s)" % msg.split("\n")[0][:160], "page_script")
        res = r.get("result", {})
        return res.get("value") if by_value else res

    def shown(self):
        """(title, address) as Chrome shows them on the tab and in the address bar; for a page that
 failed to load this is the address that was asked for, not Chrome's error page."""
        try:
            h = self.call("Page.getNavigationHistory", timeout=4)
            e = h["entries"][h["currentIndex"]]
            return e.get("title") or e.get("url", ""), e.get("url", "")
        except (OpError, KeyError, IndexError):
            return tuple(self.eval_main("[document.title, location.href]", timeout=4))

    def reset_world(self):
        self._ctx = None
        self._frame = None

    def state(self):
        try:
            return self.eval_main("[location.href, document.readyState, document.title, window.__cuwNav || null]", timeout=3)
        except OpError:
            return None

    def wait_loaded(self, timeout=LOAD_TIMEOUT_S, want_url=None):
        """Poll until the document is complete (and not the blank start page, unless asked for)."""
        deadline = time.time() + timeout
        st = None
        while time.time() < deadline:
            st = self.state()
            if st and st[1] == "complete" and (want_url == "about:blank" or st[0] != "about:blank"):
                self.reset_world()
                return True
            time.sleep(0.12)
        self.reset_world()
        return False

    def mark(self):
        m = "%08x" % random.getrandbits(32)
        try:
            url = self.eval_main("(window.__cuwNav = %s, location.href)" % json.dumps(m), timeout=3)
        except OpError:
            url = None
        self.cdp.events = [ev for ev in self.cdp.events if not self._mine(ev)]
        return {"m": m, "url": url}

    def wait_after_action(self, mark, quiet=0.6, timeout=LOAD_TIMEOUT_S):
        """After a click or submit: wait for a navigation that the action started, if any."""
        fid = self.main_frame()

        def started(ev):
            if not self._mine(ev):
                return False
            m, p = ev.get("method"), ev.get("params", {})
            if m in ("Page.frameRequestedNavigation", "Page.frameStartedLoading", "Page.frameStartedNavigating"):
                return p.get("frameId") == fid
            if m == "Page.javascriptDialogOpening":
                return True
            return False

        ev = self.cdp.wait_event(started, quiet)
        if ev and ev.get("method") == "Page.javascriptDialogOpening":
            _set_dialog_state({"target": self.tid, "type": ev.get("params", {}).get("type"), "at": time.time()})
            return {"navigated": False, "dialog": True}
        if ev is None:
            st = self.state()
            if st and (st[3] != mark["m"] or st[0] != mark["url"]):
                self.wait_loaded(timeout)
                return {"navigated": True}
            return {"navigated": False}
        deadline = time.time() + timeout

        def stopped(e):
            return self._mine(e) and (
                (e.get("method") in ("Page.loadEventFired",)) or
                (e.get("method") == "Page.frameStoppedLoading" and e.get("params", {}).get("frameId") == fid) or
                e.get("method") == "Page.javascriptDialogOpening")

        ev2 = self.cdp.wait_event(stopped, max(0.1, deadline - time.time()))
        if ev2 and ev2.get("method") == "Page.javascriptDialogOpening":
            _set_dialog_state({"target": self.tid, "type": ev2.get("params", {}).get("type"), "at": time.time()})
            return {"navigated": True, "dialog": True}
        ok = self.wait_loaded(max(0.5, deadline - time.time()))
        st = self.state()
        navigated = bool(st and (st[3] != mark["m"] or st[0] != mark["url"]))
        return {"navigated": navigated, "loaded": ok}


def page_targets(cdp):
    infos = [t for t in cdp.call("Target.getTargets").get("targetInfos", []) if _is_user_tab(t)]
    try:
        order = [t.get("id") for t in _http_json(cdp.host, cdp.port, "/json/list")]
    except Exception:
        order = []
    rank = dict((tid, i) for i, tid in enumerate(order))
    infos.sort(key=lambda t: rank.get(t["targetId"], 10 ** 6))
    return infos


def active_page(cdp, pages=None):
    """The tab shown in Chrome's front window: the most recently used tab whose page is visible.
 A tab whose page does not answer (a dialog box such as confirm is open on it) comes back
 with blocked = True and without the Page domain enabled."""
    pages = pages if pages is not None else page_targets(cdp)
    if not pages:
        raise OpError("Chrome has no open tab", "no_tab")
    blocked = None
    for info in pages[:12]:
        try:
            p = Page(cdp, info, enable=False)
            vis = p.eval_main("document.visibilityState", timeout=1.5)
        except _Timeout:
            if blocked is None:
                blocked = p
            continue
        except OpError:
            continue
        if vis == "visible":
            if blocked is not None and _dialog_state().get("target") == blocked.tid:
                break
            p.call("Page.enable")
            return p
    if blocked is not None:
        blocked.blocked = True
        return blocked
    return Page(cdp, pages[0])


def _tab_name(info):
    return info.get("title") or info.get("url") or ""


def match_tab(pages, name):
    q = norm(name)
    if not q:
        raise OpError("say which tab, by the title shown on it", "bad_args")
    scored = []
    for info in pages:
        s = score(norm(_tab_name(info)), q)
        host = (urlsplit(info.get("url", "")).hostname or "").lower()
        if host and (q == host or q == host.replace("www.", "")):
            s = max(s, 4)
        elif host and q in host:
            s = max(s, 2)
        if norm(info.get("url")) == q:
            s = 4
        if s:
            scored.append((s, info))
    if not scored:
        raise OpError("no open tab is titled %s" % _quote(name), "not_found")
    best = max(s for s, _ in scored)
    top = [i for s, i in scored if s == best]
    if len(top) > 1:
        raise OpError("more than one open tab matches %s; say more of the title" % _quote(name), "ambiguous")
    return top[0]


def _searched(page):
    """Where a failed search looked, as the tab shows it: " (searched the tab 'Title', address)"; empty if unknown."""
    if page is None:
        return ""
    try:
        title, url = page.shown()
    except (OpError, TypeError, ValueError):
        return ""
    if title and title != url:
        return " (searched the tab %s, %s)" % (_quote(title), url)
    return " (searched the tab at %s)" % url if url else ""


def _pick_error(info, target, near=None, what="on the page", page=None):
    if info.get("near_missing"):
        raise OpError("nothing %s reads %s, so the target next to it could not be found%s"
                      % (what, _quote(near), _searched(page)), "not_found")
    if info.get("occurrence_missing"):
        raise OpError("there are not that many items %s matching %s; give a smaller occurrence or use near"
                      % (what, _quote(target)), "not_found")
    if info.get("ambiguous"):
        raise OpError("more than one item %s matches %s; add near (text next to the one you mean) or occurrence"
                      " (1 = first from the top)" % (what, _quote(target)), "ambiguous")
    if not info.get("found"):
        raise OpError("nothing %s matches %s%s" % (what, _quote(target), _searched(page)), "not_found")


def _click_picked(page):
    """Click the element the last pick chose: a real mouse click at its centre, as a person would."""
    pos = page.js("__cuw.prepareClick()")
    if not pos or pos.get("gone"):
        raise OpError("the element went away before it could be clicked", "stale")
    if not pos.get("hit"):
        raise OpError("it is covered by something else on the page (for example a dialog or a banner)", "covered",
                      hit=pos.get("hit_tag"))
    x, y = float(pos["x"]), float(pos["y"])

    def is_dialog(ev):
        return ev.get("sessionId") == page.sid and ev.get("method") == "Page.javascriptDialogOpening"

    try:
        page.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y, "button": "none"}, timeout=4, stop_on=is_dialog)
        page.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "buttons": 1,
                                               "clickCount": 1}, timeout=4, stop_on=is_dialog)
        page.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "buttons": 0,
                                               "clickCount": 1}, timeout=4, stop_on=is_dialog)
        return "mouse"
    except _DialogOpened as d:
        page.cdp.events.append(d.event)
        return "mouse"
    except _Timeout:
        page.js("__cuw.clickLast()", timeout=4)
        return "script"


# == the browser session
class Browser(object):
    def __init__(self):
        self.cdp = CDP()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.cdp.close()

    def pages(self):
        return page_targets(self.cdp)

    def active(self, allow_blocked=False):
        page = active_page(self.cdp)
        if page.blocked and not allow_blocked:
            raise OpError(DIALOG_MSG, "dialog_open")
        return page

    def page_ids(self):
        return set(t["targetId"] for t in self.pages())

    def page(self, info, enable=True):
        return Page(self.cdp, info, enable=enable)

    def helper_page(self, url):
        """Chrome's own page in a background tab, closed again by the caller when done. (A hidden
 target would not show in the tab strip, but Chrome 155 crashes when a hidden target loads
 a chrome:// page, so a background tab it is; it shows in the strip for about a second.)"""
        try:
            tid = self.cdp.call("Target.createTarget", {"url": url, "background": True})["targetId"]
        except OpError:
            raise OpError("Chrome could not open its own %s page" % url, "cdp_error")
        p = Page(self.cdp, {"targetId": tid, "url": url, "type": "page"})
        p.wait_loaded(10)
        return p

    def close_page(self, page):
        try:
            self.cdp.call("Target.closeTarget", {"targetId": page.tid}, timeout=4)
        except OpError:
            pass

    def close_helper(self, page):
        """Close a helper_page so that it leaves no entry in Chrome's recently closed tabs: Chrome skips a closed
 tab whose only history entry is the New Tab page, so the tab is sent there and its history pruned first.
 Without this, chrome_tab reopen_closed (Ctrl+Shift+T) reopened the helper, not the person's last closed tab
 (measured in loop 3)."""
        try:
            page.call("Page.navigate", {"url": "chrome://newtab/"}, timeout=4)
            page.wait_loaded(4)
            page.call("Page.resetNavigationHistory", timeout=3)
        except OpError:
            pass
        self.close_page(page)

    def activate(self, page):
        self.cdp.call("Target.activateTarget", {"targetId": page.tid})

    def open_tab(self, url, background=False):
        params = {"url": url}
        if background:
            params["background"] = True
        tid = self.cdp.call("Target.createTarget", params)["targetId"]
        return Page(self.cdp, {"targetId": tid, "url": url, "type": "page"})

    def ui_page(self, url, prefix, ready_js, timeout=10.0):
        """Chrome's own page (settings, history, extensions) in a visible tab: reuse a tab that
 already shows that page, else open a new tab; the tab is brought to the front."""
        page = None
        for info in self.pages():
            if info.get("url", "").startswith(prefix):
                page = Page(self.cdp, info)
                break
        if page is None:
            page = self.open_tab(url)
        else:
            page.call("Page.navigate", {"url": url})
        self.activate(page)
        page.wait_loaded(timeout)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if page.eval_main(ready_js, timeout=3):
                    return page
            except OpError:
                pass
            time.sleep(0.15)
        raise OpError("Chrome's %s page did not open" % prefix, "timeout")


# == argument helpers
def _s(args, key, required=False, default=""):
    v = args.get(key, default)
    if v is None:
        v = default
    if not isinstance(v, (str, int, float)):
        raise OpError("%s must be text" % key, "bad_args")
    v = str(v).strip()
    if required and not v:
        raise OpError("%s is required" % key, "bad_args")
    return v


def _i(args, key):
    v = args.get(key)
    if v in (None, "", 0, "0"):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise OpError("%s must be a whole number" % key, "bad_args")
    if n < 1:
        raise OpError("%s counts from 1" % key, "bad_args")
    return n


def _folder(path, default):
    p = os.path.expanduser(path or default)
    if not os.path.isabs(p):
        p = os.path.join(HOME, p)
    if not os.path.isdir(p):
        if os.path.isdir(os.path.dirname(p.rstrip("/"))):
            os.makedirs(p)
        else:
            raise OpError("the folder %s does not exist" % _quote(p), "not_found")
    return p


_NAME_ERRORS = ("NAME_NOT_RESOLVED", "NAME_RESOLUTION_FAILED", "DNS_")
_CONNECT_ERRORS = ("CONNECTION_", "ADDRESS_UNREACHABLE", "INTERNET_DISCONNECTED", "TIMED_OUT", "NETWORK_CHANGED")


_NO_ANSWER = "no answer"   # the address never answered: no page, no error page, only the old one or a blank tab


def _no_answer(page, before):
    """After a load that timed out: _NO_ANSWER when the tab still shows what it showed before (or a blank new tab)
 and no new document arrived in it, so the site never answered (a name or a connection that hangs); None when the
 new page started to arrive, which is a slow page, not an unreachable site."""
    if any(page._mine(ev) and ev.get("method") == "Page.frameNavigated"
           and not ev.get("params", {}).get("frame", {}).get("parentId") for ev in page.cdp.events):
        return None
    st = page.state()
    if st is None:    # the old document no longer answers either: nothing new committed (checked above)
        return _NO_ANSWER
    return _NO_ANSWER if st[0] in ("about:blank", "", before) else None


def _error_page_code(page):
    """The net error a tab shows instead of the page (Chrome's "This site can't be reached"), or None."""
    try:
        r = page.eval_main("location.href.indexOf('chrome-error:') === 0 ? ((document.querySelector('.error-code')"
                           " || {}).textContent || 'ERR_FAILED') : null", timeout=3)
    except OpError:
        return None
    return (r or "").strip() or None


def _unreachable_note(code):
    """A net error as a person reads it on the error page; None for an aborted load (a download, a stopped page)."""
    code = (code or "").replace("net::", "").strip()
    if not code or code == "ERR_ABORTED":
        return None
    if code == _NO_ANSWER:
        return "the site can't be reached: it did not answer in %d s" % LOAD_TIMEOUT_S
    if any(k in code for k in _NAME_ERRORS):
        why = "its address was not found"
    elif any(k in code for k in _CONNECT_ERRORS):
        why = "the connection failed"
    else:
        why = "Chrome showed an error page"
    return "the site can't be reached: %s (%s)" % (why, code)


# == agent ops
def op_open_url(args):
    url = normalize_url(_s(args, "url", required=True))
    new_tab = args.get("new_tab") in (True, "true", "yes", 1)
    with Browser() as b:
        if not b.pages():
            # Chrome runs without a window (OSWorld starts it with --no-startup-window in some tasks): the address
            # opens one, as clicking a link in another app does
            new_tab = True
        if new_tab:
            page = b.open_tab(url)
            b.activate(page)
            loaded = page.wait_loaded(LOAD_TIMEOUT_S, want_url=url if url == "about:blank" else None)
            net_error = _error_page_code(page) if loaded or url == "about:blank" else _no_answer(page, "about:blank")
            where = "a new tab"
        else:
            page = b.active()
            before = (page.state() or [None])[0]
            page.cdp.events = [ev for ev in page.cdp.events if not page._mine(ev)]
            slow = False
            try:
                net_error = page.call("Page.navigate", {"url": url}, timeout=LOAD_TIMEOUT_S).get("errorText")
            except _Timeout:     # no answer in time: never reached, or a slow page that has started to arrive
                net_error = _no_answer(page, before)
                slow = not net_error
            loaded = (not net_error and not slow and
                      page.wait_loaded(LOAD_TIMEOUT_S, want_url=url if url == "about:blank" else None))
            if loaded:
                net_error = _error_page_code(page)
            where = "the current tab"
            b.activate(page)
        unreachable = _unreachable_note(net_error)
        if unreachable:
            return {"summary": "could not open %s in %s" % (url, where), "loaded": False, "note": unreachable}
        rec = {"summary": "opened %s in %s" % (url, where), "loaded": bool(loaded)}
        if not loaded:
            rec["note"] = "the page did not finish loading"
        return rec


def op_click(args):
    target = _s(args, "target", required=True)
    near = _s(args, "near")
    occ = _i(args, "occurrence")
    with Browser() as b:
        page = b.active(allow_blocked=True)
        if page.blocked:
            return _answer_dialog(b, page, target)
        info = page.js("__cuw.pick(%s, %s)" % (json.dumps(target), json.dumps({"mode": "click", "near": near or None,
                                                                              "occurrence": occ})))
        _pick_error(info, target, near, page=page)
        if info.get("tag") == "select":
            raise OpError("%s is a drop-down list; choose from it with chrome_fill_form" % _quote(target), "use_fill_form")
        before = b.page_ids()
        mark = page.mark()
        how = _click_picked(page)
        after = page.wait_after_action(mark)
        rec = {"summary": "clicked %s" % _quote(target), "navigated": bool(after.get("navigated"))}
        if after.get("dialog"):
            rec["dialog_opened"] = True
        new = b.page_ids() - before
        if new:
            rec["new_tab"] = True
            nt = [t for t in b.pages() if t["targetId"] in new][0]
            Page(b.cdp, nt, enable=False).wait_loaded(LOAD_TIMEOUT_S)
        if how == "script":
            rec["note"] = "clicked through the page because the window did not take the mouse click"
        return rec


def _answer_dialog(b, page, target):
    """A JavaScript dialog (alert, confirm, prompt, leave page) blocks the page; it is answered
 the way a person answers it from the keyboard: Enter for OK, Escape for Cancel."""
    t = norm(target)
    if t in ("ok", "okay", "yes", "accept", "confirm", "leave", "reload", "continue", "allow", "close"):
        key, label = "Return", "OK"
    elif t in ("cancel", "no", "dismiss", "stay", "don't leave", "do not leave"):
        key, label = "Escape", "Cancel"
    else:
        raise OpError(DIALOG_MSG, "dialog_open")
    raised = _raise_chrome(b, page)
    time.sleep(0.25)
    xkeys([key])
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            page.eval_main("1", timeout=1.0)
            _set_dialog_state({})
            rec = {"summary": "answered the dialog box with %s" % label}
            if raised:
                rec["note"] = "brought Chrome to the front first"
            return rec
        except _Timeout:
            time.sleep(0.2)
        except OpError:
            break
    raise OpError("the dialog box did not close", "failed")


def op_fill_form(args):
    fields = args.get("fields")
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except ValueError:
            raise OpError("fields must be a list of {field, value}", "bad_args")
    if isinstance(fields, dict):
        fields = [{"field": k, "value": v} for k, v in fields.items()]
    if not isinstance(fields, list) or not fields:
        raise OpError("fields must be a non-empty list of {field, value}", "bad_args")
    if len(fields) > MAX_FIELDS:
        raise OpError("at most %d fields in one call" % MAX_FIELDS, "too_large")
    clean = []
    for f in fields:
        if not isinstance(f, dict):
            raise OpError("each field is {field, value}", "bad_args")
        name = _s(f, "field", required=True)
        value = f.get("value", "")
        value = "" if value is None else (("true" if value else "false") if isinstance(value, bool) else str(value))
        if len(value) > MAX_TEXT:
            raise OpError("the value for %s is longer than %d characters" % (_quote(name), MAX_TEXT), "too_large")
        clean.append({"field": name, "value": value, "occurrence": _i(f, "occurrence")})
    submit = _s(args, "submit")
    with Browser() as b:
        page = b.active()
        plan = page.js("__cuw.planFill(%s)" % json.dumps(clean))
        problems, kinds = [], set()
        for p in plan:
            err = p.get("error")
            if not err:
                continue
            kinds.add(err)
            name = clean[p["i"]]["field"]
            problems.append({
                "not_found": "no field labelled %s" % _quote(name),
                "occurrence_missing": "there are not that many fields labelled %s" % _quote(name),
                "ambiguous": "more than one field is labelled %s; give occurrence for it (1 = first from the top)" % _quote(name),
                # the choices, as an opened drop-down shows them
                "no_option": "%s has no choice %s%s" % (_quote(name), _quote(clean[p["i"]]["value"]),
                                                       (" (its choices: %s)" % ", ".join(_quote(c) for c in p["choices"])
                                                        if p.get("choices") else "")),
                "option_ambiguous": "more than one choice of %s matches %s" % (_quote(name), _quote(clean[p["i"]]["value"])),
                "disabled": "%s is greyed out" % _quote(name),
                "readonly": "%s cannot be edited" % _quote(name),
            }.get(err, "%s could not be filled" % _quote(name)))
        if problems:
            raise OpError("; ".join(problems) + "; nothing was filled" + (_searched(page) if "not_found" in kinds else ""),
                          "ambiguous" if kinds <= {"ambiguous", "option_ambiguous"} else "not_found")
        files = {}
        for p in plan:
            if p.get("kind") == "file":
                paths = [x.strip() for x in re.split(r"[;\n]", clean[p["i"]]["value"]) if x.strip()]
                for x in paths:
                    if not os.path.isfile(x):
                        raise OpError("the file %s does not exist; nothing was filled" % _quote(x), "not_found")
                files[p["i"]] = paths
        sub = None
        sub_opts = {"mode": "click", "within": True}
        if submit:
            sub = page.js("__cuw.pick(%s, %s)" % (json.dumps(submit), json.dumps(sub_opts)))
            if not sub.get("found"):
                sub_opts = {"mode": "click"}
                sub = page.js("__cuw.pick(%s, %s)" % (json.dumps(submit), json.dumps(sub_opts)))
            _pick_error(sub, submit, what="to submit with", page=page)
        for p in plan:
            i, kind = p["i"], p.get("kind")
            value = clean[i]["value"]
            if kind == "file":
                obj = page.js("__cuw.fill[%d]" % i, by_value=False)
                page.call("DOM.setFileInputFiles", {"files": files[i], "objectId": obj["objectId"]})
            elif kind in ("checkbox", "radio", "radio_option"):
                truth = True if kind == "radio_option" else (_truthy(value, clean[i]["field"]) if value else True)
                r = page.js("__cuw.applyFill(%d, %s, %s)" % (i, json.dumps(value), json.dumps(truth)))
                if not r.get("ok"):
                    raise OpError("%s did not change" % _quote(clean[i]["field"]), "failed")
            elif kind in ("text", "password", "crinput") and value != "" and "\n" not in value:
                foc = page.js("__cuw.focusSelect(%d)" % i)
                if foc.get("focused"):
                    page.call("Input.insertText", {"text": value})
                if page.js("__cuw.valueOf(%d)" % i) != value:
                    page.js("__cuw.applyFill(%d, %s, true)" % (i, json.dumps(value)))
            else:
                r = page.js("__cuw.applyFill(%d, %s, true)" % (i, json.dumps(value)))
                if not r.get("ok"):
                    raise OpError("%s could not be filled" % _quote(clean[i]["field"]), "failed")
        rec = {"summary": "filled %d field%s" % (len(clean), "" if len(clean) == 1 else "s"),
               "fields": [c["field"] for c in clean], "submitted": False}
        if sub:
            again = page.js("__cuw.pick(%s, %s)" % (json.dumps(submit), json.dumps(sub_opts)))
            _pick_error(again, submit, what="to submit with")
            mark = page.mark()
            _click_picked(page)
            after = page.wait_after_action(mark)
            rec["submitted"] = True
            rec["summary"] += " and clicked %s" % _quote(submit)
            rec["navigated"] = bool(after.get("navigated"))
            if after.get("dialog"):
                rec["dialog_opened"] = True
        return rec


def op_tab(args):
    action = _s(args, "action", required=True).lower()
    name = _s(args, "tab")
    if action not in ("switch", "close", "back", "forward", "reload", "reopen_closed"):
        raise OpError("action is one of switch, close, back, forward, reload, reopen_closed", "bad_args")
    with Browser() as b:
        pages = b.pages()
        if action == "reopen_closed":
            return _reopen_closed(b, pages)
        if action == "switch" and not name:
            raise OpError("say which tab to switch to, by the title shown on it", "bad_args")
        info = match_tab(pages, name) if name else None
        page = Page(b.cdp, info) if info else b.active()
        label = _quote(name) if name else "the current tab"
        if action == "switch":
            b.activate(page)
            return {"summary": "switched to the tab %s" % label}
        if action == "close":
            if len(pages) == 1:
                raise OpError("that is the last open tab; closing it would close Chrome", "refused")
            b.cdp.call("Target.closeTarget", {"targetId": page.tid})
            return {"summary": "closed %s" % label}
        if action == "reload":
            page.call("Page.reload")
            ok = page.wait_loaded()
            return {"summary": "reloaded %s" % label, "loaded": ok}
        hist = page.call("Page.getNavigationHistory")
        idx = hist["currentIndex"] + (-1 if action == "back" else 1)
        entries = hist.get("entries", [])
        if idx < 0 or idx >= len(entries):
            raise OpError("there is no page to go %s to in %s" % (action, label), "not_found")
        mark = page.mark()
        page.call("Page.navigateToHistoryEntry", {"entryId": entries[idx]["id"]})
        page.wait_after_action(mark)
        page.wait_loaded()
        return {"summary": "went %s in %s" % (action, label)}


def _reopen_closed(b, pages):
    raised = _raise_chrome(b, active_page(b.cdp, pages) if pages else None)
    before = set(t["targetId"] for t in pages)
    time.sleep(0.3)
    xkeys(["ctrl", "shift", "t"])
    deadline = time.time() + 6
    while time.time() < deadline:
        new = [t for t in b.pages() if t["targetId"] not in before]
        if new:
            Page(b.cdp, new[0], enable=False).wait_loaded(min(LOAD_TIMEOUT_S, _left()))
            rec = {"summary": "reopened the last closed tab"}
            if raised:
                rec["note"] = "brought Chrome to the front first"
            return rec
        time.sleep(0.2)
    raise OpError("no closed tab came back (Chrome has none to reopen)", "not_found")


def op_scroll(args):
    to = _s(args, "to", required=True).lower().replace(" ", "_")
    text = _s(args, "text")
    occ = _i(args, "occurrence")
    if to in ("down", "page_down"):
        to = "page_down"
    elif to in ("up", "page_up"):
        to = "page_up"
    if to not in ("page_down", "page_up", "top", "bottom", "text"):
        raise OpError("to is one of page_down, page_up, top, bottom, text", "bad_args")
    with Browser() as b:
        page = b.active()
        if to == "text":
            if not text:
                raise OpError("give the text to find", "bad_args")
            r = page.js("__cuw.findText(%s, %s)" % (json.dumps(text), json.dumps(occ)))
            # Like Ctrl+F, the receipt never says whether or how often the words are there: the screen shows it
            #. The harness keeps the answer for the record.
            return {"summary": "searched the page for %s" % _quote(text),
                    "_detail": {"found": bool(r.get("found")), "occurrence_missing": bool(r.get("occurrence_missing"))}}
        r = page.js("__cuw.scroll(%s)" % json.dumps(to))
        words = {"page_down": "down one screen", "page_up": "up one screen", "top": "to the top", "bottom": "to the bottom"}[to]
        rec = {"summary": "scrolled %s" % words, "moved": bool(r.get("moved"))}
        if not r.get("moved"):
            rec["note"] = "the page did not move: it is already at the %s" % ("top" if to in ("page_up", "top") else "bottom")
        return rec


def op_download(args):
    what = (_s(args, "what") or "link").lower()
    if what not in ("link", "page_pdf", "page_shortcut"):
        raise OpError("what is one of link, page_pdf, page_shortcut", "bad_args")
    file_name = _s(args, "file_name")
    with Browser() as b:
        page = b.active()
        if what == "page_pdf":
            return _save_pdf(page, _folder(_s(args, "folder"), os.path.join(HOME, "Downloads")), file_name,
                             _s(args, "margins") or "default")
        if what == "page_shortcut":
            return _save_shortcut(page, _folder(_s(args, "folder"), os.path.join(HOME, "Desktop")), file_name)
        link = _s(args, "link", required=True)
        near = _s(args, "near")
        chrome_dir, _ask = _download_prefs()
        folder = _folder(_s(args, "folder"), chrome_dir)
        info = page.js("__cuw.pick(%s, %s)" % (json.dumps(link), json.dumps({"mode": "click", "near": near or None,
                                                                            "occurrence": _i(args, "occurrence")})))
        _pick_error(info, link, near, page=page)
        if info.get("tag") == "a" and info.get("same_origin"):
            page.js("__cuw.markDownload()")
        # DevTools' download path (behavior allow): Chrome names the file and saves it straight into the folder, so
        # its bubble and chrome://downloads show the real name and place, with no Save dialog and no insecure-download
        # block (Chrome 130 blocks plain-HTTP downloads from the .test sites otherwise). That path replaces a file of
        # the same name, so the files already there are hard-linked aside first: a taken name ends up as "name (1)",
        # as Chrome's own path does, and the earlier file is put back.
        guard = _Guard(folder)
        try:
            b.cdp.call("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": folder, "eventsEnabled": True})
            try:
                _click_picked(page)
                begin = b.cdp.wait_event(lambda e: e.get("method") == "Browser.downloadWillBegin", 6)
                if begin is None:
                    raise OpError("%s did not start a download (it may have opened a page instead)" % _quote(link),
                                  "no_download")
                guid = begin["params"]["guid"]
                suggested = begin["params"].get("suggestedFilename") or "download"
                done = b.cdp.wait_event(lambda e: e.get("method") == "Browser.downloadProgress" and
                                        e["params"].get("guid") == guid and
                                        e["params"].get("state") in ("completed", "canceled"),
                                        min(DOWNLOAD_TIMEOUT_S, _left()))
            finally:
                try:
                    b.cdp.call("Browser.setDownloadBehavior", {"behavior": "default"})
                except OpError:
                    pass
            if done is None:
                raise OpError("the download of %s did not finish in time" % _quote(link), "timeout")
            if done["params"]["state"] != "completed":
                raise OpError("the download of %s was cancelled" % _quote(link), "failed")
            saved = guard.settle(suggested, timeout=min(3.0, _left()))
        finally:
            guard.close()
        if saved is None:
            raise OpError("the download finished but no new file appeared in %s" % folder, "failed", effect="unknown")
        if not file_name:
            # the site's file name is on screen (Chrome's download bubble and list); the receipt does not repeat it
            return {"summary": "downloaded the file into %s, under the name the site gave it" % folder, "folder": folder,
                    "_detail": {"path": saved, "named_by": "site", "kept_aside": guard.restored}}
        name = _sanitize_filename(file_name)
        if not os.path.splitext(name)[1]:
            name += os.path.splitext(saved)[1]
        dst = os.path.join(folder, name)
        if dst != saved:
            dst = _unique_path(folder, name)
            os.rename(saved, dst)  # as a person renames the downloaded file afterwards
        return {"summary": "downloaded the file and saved it as %s" % dst, "path": dst,
                "_detail": {"path": dst, "named_by": "agent", "kept_aside": guard.restored}}


def _xdg_download_dir():
    try:
        with open(os.path.join(HOME, ".config", "user-dirs.dirs")) as f:
            for line in f:
                m = re.match(r'\s*XDG_DOWNLOAD_DIR="?([^"\n]+)"?', line)
                if m:
                    return m.group(1).replace("$HOME", HOME)
    except OSError:
        pass
    return os.path.join(HOME, "Downloads")


def _download_prefs():
    """Chrome's download folder and whether it asks where to save each file: the profile's Preferences (Chrome
 writes a change there within about 10 s), unless this module changed either more recently (state file);
 the folder defaults to the XDG Downloads folder, as Chrome's does."""
    path = os.path.join(profile_dir(), "Preferences")
    prefs = _read_json(path) or {}
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0.0
    folder = _dig(prefs, "download.default_directory")
    ask = bool(_dig(prefs, "download.prompt_for_download"))
    st = _state_all()
    rec = st.get("download_folder")
    if isinstance(rec, dict) and rec.get("t", 0) > mtime and rec.get("value"):
        folder = rec["value"]
    rec = st.get("ask_where_to_save")
    if isinstance(rec, dict) and rec.get("t", 0) > mtime:
        ask = bool(rec.get("value"))
    return (folder or _xdg_download_dir()), ask


def _listing(folder):
    try:
        return set(os.listdir(folder))
    except OSError:
        return set()


class _Guard(object):
    """The files of a download folder, kept safe while Chrome's DevTools download (which replaces a file of the same
 name) runs: each is hard-linked into a hidden folder beside them. settle finds the downloaded file (a new name,
 or a name whose file changed) and, when Chrome replaced an earlier file, renames the download to "name (1)" and
 puts the earlier file back. Without hard links (another file system), the folder is only watched."""

    def __init__(self, folder):
        self.folder = folder
        self.before = {}  # name -> (inode, device)
        self.keep = None
        self.restored = None
        for n in _listing(folder):
            path = os.path.join(folder, n)
            if n.startswith(".cuw_keep_") or not os.path.isfile(path) or os.path.islink(path):
                continue
            st = os.stat(path)
            self.before[n] = (st.st_ino, st.st_dev)
        if self.before:
            try:
                self.keep = tempfile.mkdtemp(prefix=".cuw_keep_", dir=folder)
                for n in self.before:
                    os.link(os.path.join(folder, n), os.path.join(self.keep, n))
            except OSError:
                self.close()

    def _changed(self):
        out = []
        for n in _listing(self.folder):
            path = os.path.join(self.folder, n)
            if n.startswith(".") or n.endswith(".crdownload") or not os.path.isfile(path):
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            if self.before.get(n) != (st.st_ino, st.st_dev):
                out.append(n)
        return sorted(out)

    def settle(self, suggested, timeout=3.0):
        stem, ext = os.path.splitext(suggested)
        deadline = time.time() + max(0.2, timeout)
        while True:
            new = self._changed()
            if new:
                like = [n for n in new if n == suggested or (n.startswith(stem) and n.endswith(ext))]
                name = sorted(like or new, key=len)[0]
                break
            if time.time() >= deadline:
                return None
            time.sleep(0.1)
        path = os.path.join(self.folder, name)
        if name in self.before and self.keep and os.path.exists(os.path.join(self.keep, name)):
            dst = _unique_path(self.folder, name)  # the earlier file still holds the name until it is put back
            os.rename(path, dst)
            os.rename(os.path.join(self.keep, name), path)
            self.restored = path
            return dst
        return path

    def close(self):
        if self.keep:
            shutil.rmtree(self.keep, ignore_errors=True)
            self.keep = None


def _save_pdf(page, folder, file_name, margins):
    title, url = page.shown()
    inches = {"default": 0.4, "none": 0.0, "minimum": 0.25}.get(margins.lower())
    if inches is None:
        raise OpError("margins is one of default, none, minimum", "bad_args")
    try:
        r = page.call("Page.printToPDF", {"printBackground": False, "marginTop": inches, "marginBottom": inches,
                                          "marginLeft": inches, "marginRight": inches, "paperWidth": 8.5,
                                          "paperHeight": 11, "preferCSSPageSize": False}, timeout=_left())
    except OpError as e:
        raise OpError("Chrome could not print this page to PDF (%s)" % e.message[:80], "failed")
    name = _sanitize_filename(file_name or title or urlsplit(url).hostname or "page")
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    path = os.path.join(folder, name)
    with open(path, "wb") as f:
        f.write(base64.b64decode(r["data"]))
    if not file_name:
        return {"summary": "saved the page as a PDF in %s, named after the page title" % folder, "folder": folder,
                "_detail": {"path": path, "named_by": "title"}}
    return {"summary": "saved the page as %s" % path, "path": path, "_detail": {"path": path, "named_by": "agent"}}


def _save_shortcut(page, folder, file_name):
    title, url = page.shown()
    name = file_name or title or urlsplit(url).hostname or "Shortcut"
    exe = _chrome_exe() or "/usr/bin/google-chrome-stable"
    fname = _sanitize_filename(name) + ".desktop"
    path = os.path.join(folder, fname)
    body = ("#!/usr/bin/env xdg-open\n[Desktop Entry]\nVersion=1.0\nTerminal=false\nType=Application\n"
            "Name=%s\nExec=%s %s\nIcon=google-chrome\nStartupWMClass=Google-chrome\n" % (name.replace("\n", " "), exe, url))
    with open(path, "w") as f:
        f.write(body)
    os.chmod(path, 0o755)
    try:
        subprocess.run(["gio", "set", path, "metadata::trusted", "true"], timeout=5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass
    if not file_name:
        return {"summary": "made a shortcut to the page in %s, named after the page title" % folder, "folder": folder,
                "_detail": {"path": path, "named_by": "title"}}
    return {"summary": "made a shortcut to the page named %s" % _quote(name), "path": path,
            "_detail": {"path": path, "named_by": "agent"}}


# == bookmarks
_BM_READY = "typeof chrome !== 'undefined' && !!(chrome.bookmarks && chrome.bookmarks.getTree)"
_BM_LIB = r"""
const BM = {
  tree: () => new Promise((res) => chrome.bookmarks.getTree((t) => res(t))),
  create: (o) => new Promise((res, rej) => chrome.bookmarks.create(o, (n) => n ? res(n) : rej(new Error('create failed')))),
  remove: (id) => new Promise((res) => chrome.bookmarks.remove(id, () => res(true))),
  removeTree: (id) => new Promise((res) => chrome.bookmarks.removeTree(id, () => res(true))),
};
"""


def _bm_nodes(tree):
    """Flatten the bookmark tree: (node, parent, path of folder titles)."""
    out = []

    def rec(node, parent, path):
        out.append((node, parent, path))
        for ch in node.get("children", []) or []:
            rec(ch, node, path + [node.get("title", "")])

    for root in tree:
        rec(root, None, [])
    return out


def _bm_root(tree, which):
    roots = (tree[0].get("children") or []) if tree else []
    want = {"bar": ("1", "bookmarks-bar", "bookmarks bar"), "other": ("2", "other", "other bookmarks"),
            "mobile": ("3", "mobile", "mobile bookmarks")}[which]
    for r in roots:
        if r.get("id") == want[0] or r.get("folderType") == want[1] or norm(r.get("title")) == want[2]:
            return r
    return roots[0] if roots else None


def _where(folder):
    """Where a bookmark went, in the agent's own words (never a folder title read from Chrome)."""
    return _quote(folder) if (folder or "").strip() else "the bookmarks bar"


def _bm_folder(tree, name):
    n = norm(name)
    if n in ("", "bookmarks bar", "bookmark bar", "bar", "the bookmarks bar"):
        return _bm_root(tree, "bar")
    if n in ("other bookmarks", "other"):
        return _bm_root(tree, "other")
    hits = [node for node, parent, path in _bm_nodes(tree) if "url" not in node and parent is not None
            and norm(node.get("title")) == n]
    if not hits:
        raise OpError("there is no bookmark folder named %s" % _quote(name), "not_found")
    if len(hits) > 1:
        raise OpError("more than one bookmark folder is named %s" % _quote(name), "ambiguous")
    return hits[0]


def _bookmarks_saved(node_id, present, timeout):
    """Wait (bounded) until Chrome's Bookmarks file has (or no longer has) the node: Chrome saves bookmarks about
 2.5 s after a change, and a checker that stops Chrome at once must find the change on disk."""
    path = os.path.join(profile_dir(), "Bookmarks")
    want = '"id": "%s"' % node_id
    deadline = time.time() + timeout
    while True:
        try:
            with open(path, "r", encoding="utf-8") as f:
                has = want in f.read()
        except OSError:
            has = False
        if has == present:
            return True
        if time.time() > deadline:
            return False
        time.sleep(0.25)


def op_bookmark(args):
    action = _s(args, "action", required=True).lower()
    name = _s(args, "name")
    folder = _s(args, "folder")
    if action not in ("add_page", "add_folder", "open", "remove"):
        raise OpError("action is one of add_page, add_folder, open, remove", "bad_args")
    with Browser() as b:
        active = b.active()
        title, url = active.shown()
        bm = b.helper_page("chrome://bookmarks/")
        try:
            deadline = time.time() + 8
            while not bm.eval_main(_BM_READY, timeout=3):
                if time.time() > deadline:
                    raise OpError("Chrome's bookmarks are not available", "failed")
                time.sleep(0.15)
            tree = bm.eval_main("(async () => { %s return await BM.tree(); })()" % _BM_LIB, await_promise=True)
            if action == "add_page":
                parent = _bm_folder(tree, folder)
                for node, par, _ in _bm_nodes(tree):
                    if par is parent or (par and par.get("id") == parent.get("id")):
                        if node.get("url") == url:
                            return {"summary": "this page is already bookmarked there", "existed": True}
                label = name or title or url
                node = bm.eval_main("(async () => { %s return await BM.create(%s); })()" % (
                    _BM_LIB, json.dumps({"parentId": parent["id"], "title": label, "url": url})), await_promise=True)
                _bookmarks_saved(node.get("id"), True, min(6.0, _left()))
                return {"summary": "bookmarked this page in %s" % _where(folder), "id": "bm%s" % node.get("id")}
            if not name:
                raise OpError("give the name of the bookmark or folder", "bad_args")
            if action == "add_folder":
                parent = _bm_folder(tree, folder)
                for ch in parent.get("children", []) or []:
                    if "url" not in ch and norm(ch.get("title")) == norm(name):
                        return {"summary": "the folder %s is already there" % _quote(name), "existed": True}
                node = bm.eval_main("(async () => { %s return await BM.create(%s); })()" % (
                    _BM_LIB, json.dumps({"parentId": parent["id"], "title": name})), await_promise=True)
                _bookmarks_saved(node.get("id"), True, min(6.0, _left()))
                return {"summary": "made the bookmark folder %s in %s" % (_quote(name), _where(folder)),
                        "id": "bm%s" % node.get("id")}
            nodes = [(node, par) for node, par, _ in _bm_nodes(tree) if par is not None and par.get("id") != "0"]
            if folder:
                fnode = _bm_folder(tree, folder)
                nodes = [(n_, p) for n_, p in nodes if p.get("id") == fnode.get("id")]
            q = norm(name)
            scored = [(score(norm(n_.get("title")), q), n_) for n_, p in nodes if n_.get("id") not in ("1", "2", "3")]
            if action == "open":
                scored = [(s, n_) for s, n_ in scored if "url" in n_]
            best = max([s for s, _ in scored] or [0])
            hits = [n_ for s, n_ in scored if s == best and s]
            if not hits:
                raise OpError("no bookmark is named %s" % _quote(name), "not_found")
            if len(hits) > 1:
                raise OpError("more than one bookmark is named %s; give the folder" % _quote(name), "ambiguous")
            node = hits[0]
            if action == "remove":
                fn = "BM.remove" if "url" in node else "BM.removeTree"
                bm.eval_main("(async () => { %s return await %s(%s); })()" % (_BM_LIB, fn, json.dumps(node["id"])),
                             await_promise=True)
                _bookmarks_saved(node["id"], False, min(6.0, _left()))
                return {"summary": "removed the bookmark%s %s" % ("" if "url" in node else " folder", _quote(name))}
            # open
            mark = active.mark()
            active.call("Page.navigate", {"url": node["url"]})
            active.wait_after_action(mark)
            active.wait_loaded()
            return {"summary": "opened the bookmark %s in the current tab" % _quote(name)}
        finally:
            b.close_helper(bm)


# == settings
_SETTINGS_READY = "typeof chrome !== 'undefined' && !!chrome.settingsPrivate && !!document.querySelector('settings-ui')"
_SP_LIB = r"""
const SP = {
  get: (k) => new Promise((res) => { try { chrome.settingsPrivate.getPref(k, (p) => res(p === undefined ? null : p)); } catch (e) { res(null); } }),
  set: (k, v) => new Promise((res) => { try { chrome.settingsPrivate.setPref(k, v, '', (ok) => res(!!ok)); } catch (e) { res(false); } }),
  mod: async () => { try { return await import('chrome://settings/settings.js'); } catch (e) { return null; } },
  lazy: async () => { try { return await import('chrome://settings/lazy_load.js'); } catch (e) { return null; } },
  proxy: async (name) => {
    for (const f of [SP.mod, SP.lazy]) {
      const m = await f();
      if (m && m[name]) return m[name].getInstance ? m[name].getInstance() : m[name];
    }
    return null;
  },
};
"""
SETTINGS = {
    # setting: (section path, what the value is)
    "search_engine": ("search", "the engine's name as Chrome lists it, for example Bing"),
    "homepage": ("appearance", "an address, or new tab page"),
    "startup_pages": ("onStartup", "new tab page, continue where you left off, or one or more addresses separated by |"),
    "do_not_track": ("cookies", "on or off"),
    "safe_browsing": ("security", "enhanced, standard or off"),
    "font_size": ("appearance", "very small, small, medium, large, very large, or a size in pixels"),
    "appearance_mode": ("appearance", "light, dark or device"),
    "show_bookmarks_bar": ("appearance", "on or off"),
    "show_home_button": ("appearance", "on or off, or the page the button opens: new tab page or an address"),
    "clear_cookies_on_close": ("content/siteData", "on or off"),
    "profile_name": ("manageProfile", "the new name"),
    "download_folder": ("downloads", "a folder path"),
    "ask_where_to_save": ("downloads", "on or off"),
    "delete_site_data": ("content/all", "a site, for example amazon.com"),
    "delete_history": ("", "a word or site; every history entry whose address or title contains it is deleted"),
    "add_extension": ("", "the folder of an unpacked extension"),
    "remove_extension": ("", "the extension's name"),
}


# The name each setting carries on Chrome's own pages (Chrome 130, en-US; the VM's English shows the same words, a
# British locale spells some differently, which the matching below absorbs). The agent names a setting this way
# (CONTRACT section 6: targets as the screen shows them); the ids above stay accepted as aliases.
SETTING_LABELS = [
    ("search_engine", "Search engine", ["search engine used in the address bar", "default search engine"]),
    ("show_home_button", "Show home button", ["home button", "homepage", "home page"]),
    ("startup_pages", "On startup", ["on start-up", "startup pages", "startup"]),
    ("do_not_track", "Send a Do Not Track request with your browsing traffic",
     ["send a do not track request", "do not track"]),
    ("safe_browsing", "Safe Browsing", []),
    ("font_size", "Font size", []),
    ("appearance_mode", "Mode", ["appearance mode", "dark mode", "light mode"]),
    ("show_bookmarks_bar", "Show bookmarks bar", ["bookmarks bar"]),
    ("clear_cookies_on_close", "Delete data sites have saved to your device when you close all windows",
     ["delete data sites that have been saved to your device when you close all windows",
      "clear cookies and site data when you close all windows", "clear cookies on close"]),
    ("profile_name", "Name your Chrome profile", ["name your chromium profile", "profile name"]),
    ("download_folder", "Download location", ["location", "downloads location", "download folder"]),
    ("ask_where_to_save", "Ask where to save each file before downloading", ["ask where to save"]),
    ("delete_site_data", "Delete site data", ["see all site data and permissions", "delete data",
                                             "delete cookies and site data"]),
    ("delete_history", "Delete history", ["delete browsing history", "delete from history"]),
    ("add_extension", "Load unpacked", ["load unpacked extension", "add extension"]),
    ("remove_extension", "Remove extension", ["remove the extension"]),
]


def _setting_key(name):
    s = (name or "").lower().replace("chromium", "chrome").replace("google chrome", "chrome")
    return re.sub(r"[^a-z0-9]+", "", s)


_SETTING_BY_KEY = {}
for _sid, _label, _aliases in SETTING_LABELS:
    for _n in [_sid, _sid.replace("_", " "), _label] + _aliases:
        _SETTING_BY_KEY.setdefault(_setting_key(_n), _sid)
_SETTING_BY_KEY[_setting_key("homepage")] = "homepage"  # the loop 1 id: an address only


def setting_id(name):
    """The setting the agent named, by its label on Chrome's pages or by its id; None when none matches."""
    return _SETTING_BY_KEY.get(_setting_key(name))


def setting_label(sid):
    for i, label, _ in SETTING_LABELS:
        if i == sid:
            return label
    return sid.replace("_", " ")


def _sp(page, body):
    """Run an async body with SP (settingsPrivate helpers) in the settings page's own world."""
    return page.eval_main("(async () => { %s %s })()" % (_SP_LIB, body), await_promise=True, timeout=15)


def _sp_set(page, key, value):
    ok = _sp(page, "return await SP.set(%s, %s);" % (json.dumps(key), json.dumps(value)))
    if not ok:
        return False
    got = _sp(page, "const p = await SP.get(%s); return p ? p.value : null;" % json.dumps(key))
    return got == value


def _sp_has(page, key):
    return bool(_sp(page, "return !!(await SP.get(%s));" % json.dumps(key)))


def op_change_setting(args):
    named = _s(args, "setting", required=True)
    value = _s(args, "value")
    setting = setting_id(named)
    if setting not in SETTINGS:
        raise OpError("setting is one of: " + "; ".join(label for _, label, _ in SETTING_LABELS), "bad_args")
    if setting == "show_home_button" and value and not _is_switch_word(value):
        setting = "homepage"  # Show home button with a page: the button shows and opens that page
    elif setting == "homepage" and value and _is_switch_word(value):
        setting = "show_home_button"
    if not value:
        raise OpError("give the value: %s" % SETTINGS[setting][1], "bad_args")
    with Browser() as b:
        if setting == "delete_history":
            return _delete_history(b, value)
        if setting == "delete_site_data":
            return _delete_site_data(b, value)
        if setting in ("add_extension", "remove_extension"):
            return _extension(b, setting, value)
        section = SETTINGS[setting][0]
        page = b.ui_page("chrome://settings/" + section, "chrome://settings", _SETTINGS_READY)
        fn = globals()["_set_" + setting]
        rec = fn(page, value)
        rec.setdefault("summary", "changed %s" % setting.replace("_", " "))
        return rec


def _is_switch_word(value):
    v = norm(value)
    return v in TRUE_WORDS or v in FALSE_WORDS


def _set_bool(page, keys, value, label):
    truth = _truthy(value, label)
    for key in keys:
        if _sp_has(page, key):
            if not _sp_set(page, key, truth):
                raise OpError("Chrome did not accept the change to %s" % label, "failed")
            return {"summary": "turned %s %s" % (label, "on" if truth else "off")}
    raise OpError("this Chrome has no %s setting" % label, "unsupported")


def _set_do_not_track(page, value):
    return _set_bool(page, ["enable_do_not_track"], value, "Do Not Track")


def _set_show_bookmarks_bar(page, value):
    return _set_bool(page, ["bookmark_bar.show_on_all_tabs"], value, "the bookmarks bar")


def _set_show_home_button(page, value):
    return _set_bool(page, ["browser.show_home_button"], value, "the home button")


def _set_ask_where_to_save(page, value):
    rec = _set_bool(page, ["download.prompt_for_download"], value, "asking where to save each file")
    _state_set("ask_where_to_save", {"value": _truthy(value, "ask_where_to_save"), "t": time.time()})
    return rec


def _set_safe_browsing(page, value):
    v = norm(value).replace(" protection", "")
    if v in ("enhanced",):
        level = 0
    elif v in ("standard", "on", "yes", "true", "enable", "enabled"):
        level = 1
    elif v in ("off", "no protection", "none", "no", "false", "disable", "disabled"):
        level = 2
    else:
        raise OpError("safe_browsing takes enhanced, standard or off", "bad_args")
    if _sp_has(page, "generated.safe_browsing"):
        ok = _sp_set(page, "generated.safe_browsing", level)
    else:
        ok = _sp_set(page, "safebrowsing.enabled", level != 2) and _sp_set(page, "safebrowsing.enhanced", level == 0)
    if not ok:
        raise OpError("Chrome did not accept the Safe Browsing change", "failed")
    return {"summary": "set Safe Browsing to %s" % ("enhanced", "standard", "off")[level]}


def _set_font_size(page, value):
    v = norm(value).replace("px", "").strip()
    size = FONT_SIZES.get(v)
    if size is None:
        try:
            size = int(float(v))
        except ValueError:
            raise OpError("font_size takes very small, small, medium, large, very large or a number", "bad_args")
    if not 6 <= size <= 72:
        raise OpError("font_size must be between 6 and 72", "bad_args")
    if not _sp_set(page, "webkit.webprefs.default_font_size", size):
        raise OpError("Chrome did not accept the font size", "failed")
    return {"summary": "set the font size to %d" % size}


def _set_appearance_mode(page, value):
    v = norm(value)
    mode = {"light": 1, "dark": 2, "device": 0, "system": 0, "default": 0, "auto": 0}.get(v)
    if mode is None:
        raise OpError("appearance_mode takes light, dark or device", "bad_args")
    # With the GTK or QT theme (Ubuntu's Chrome starts on GTK) the Appearance page has no Mode menu and Chrome
    # follows the desktop; a person first presses Use Classic, then the Mode menu appears (seen in Chrome 130).
    note = None
    theme = _sp(page, "const p = await SP.get('extensions.theme.system_theme'); return p ? p.value : null;")
    if theme not in (None, 0):
        _sp(page, "const a = await SP.proxy('AppearanceBrowserProxyImpl'); if (a && a.useDefaultTheme) a.useDefaultTheme(); return true;")
        deadline = time.time() + 3
        while time.time() < deadline:
            if _sp(page, "const p = await SP.get('extensions.theme.system_theme'); return p ? p.value : null;") == 0:
                break
            time.sleep(0.2)
        else:
            raise OpError("Chrome did not switch to its Classic theme, which has the Mode menu", "failed")
        note = "switched Chrome's theme from %s to Classic first, which has the Mode menu" % ("GTK" if theme == 1 else "QT")
    done = False
    for key in ("browser.theme.color_scheme2", "browser.theme.color_scheme"):
        if _sp_has(page, key):
            done = _sp_set(page, key, mode) or done
    if not done:
        # Chrome 13x and later: the Mode menu talks to the customize-color-scheme-mode handler
        # (ColorSchemeMode: 0 system, 1 light, 2 dark), and reports the mode back to its client.
        r = _sp(page, """
const f = (await SP.proxy('customizeColorSchemeModeBrowserProxyFactory')) || (await SP.proxy('CustomizeColorSchemeModeBrowserProxy'));
if (!f || !f.handler || !f.handler.setColorSchemeMode) return 'none';
f.handler.setColorSchemeMode(%d);
const got = await new Promise((res) => {
  let id = null;
  const t = setTimeout(() => res(null), 2500);
  try {
    id = f.callbackRouter.setColorSchemeMode.addListener((m) => { clearTimeout(t); res(m); });
    f.handler.initializeColorSchemeMode();
  } catch (e) { clearTimeout(t); res(null); }
});
return got === %d ? 'ok' : ('got ' + got);
""" % (mode, mode))
        done = r == "ok"
    if not done:
        raise OpError("Chrome did not accept the mode change", "failed")
    rec = {"summary": "set Chrome's mode to %s" % ("device", "light", "dark")[mode]}
    if note:
        rec["note"] = note
    return rec


def _set_homepage(page, value):
    v = norm(value)
    if v in ("new tab page", "new tab", "ntp"):
        ok = _sp_set(page, "homepage_is_newtabpage", True)
        what = "the new tab page"
    else:
        url = normalize_url(value)
        ok = _sp_set(page, "homepage", url) and _sp_set(page, "homepage_is_newtabpage", False)
        what = url
    _sp_set(page, "browser.show_home_button", True)
    if not ok:
        raise OpError("Chrome did not accept the home page", "failed")
    return {"summary": "set the home page to %s and showed the home button" % what}


def _set_startup_pages(page, value):
    v = norm(value)
    if v in ("new tab page", "new tab", "open the new tab page"):
        ok = _sp_set(page, "session.restore_on_startup", 5)
        what = "open the new tab page"
    elif v in ("continue where you left off", "continue", "restore", "last session"):
        ok = _sp_set(page, "session.restore_on_startup", 1)
        what = "continue where you left off"
    else:
        urls = [normalize_url(u) for u in value.split("|") if u.strip()]
        ok = _sp_set(page, "session.startup_urls", urls) if _sp_has(page, "session.startup_urls") else False
        if not ok:
            r = _sp(page, "const m = await SP.mod(); if (!m || !m.StartupUrlsPageBrowserProxyImpl) return false;"
                          " const p = m.StartupUrlsPageBrowserProxyImpl.getInstance();"
                          " for (const u of %s) { await p.addStartupPage(u); } return true;" % json.dumps(urls))
            ok = bool(r)
        ok = ok and _sp_set(page, "session.restore_on_startup", 4)
        what = "open %s" % ", ".join(urls)
    if not ok:
        raise OpError("Chrome did not accept the startup change", "failed")
    return {"summary": "set Chrome to %s on startup" % what}


def _set_clear_cookies_on_close(page, value):
    truth = _truthy(value, "clearing cookies on close")
    if _sp_has(page, "generated.cookie_session_only"):
        if _sp_set(page, "generated.cookie_session_only", truth):
            return {"summary": "turned %s deleting site data when Chrome closes" % ("on" if truth else "off")}
    want = "session_only" if truth else "allow"
    r = _sp(page, """
const p = (await SP.proxy('SiteSettingsBrowserProxyImpl')) || (await SP.proxy('SiteSettingsPrefsBrowserProxyImpl'));
if (!p || !p.setDefaultValueForContentType) return 'none';
p.setDefaultValueForContentType('cookies', %s);
for (let n = 0; n < 20; n += 1) {
  const d = await p.getDefaultValueForContentType('cookies');
  if (d && d.setting === %s) return 'ok';
  await new Promise((res) => setTimeout(res, 100));
}
return 'unchanged';
""" % (json.dumps(want), json.dumps(want)))
    if r != "ok":
        raise OpError("Chrome did not accept the change", "failed")
    return {"summary": "turned %s deleting site data when Chrome closes" % ("on" if truth else "off")}


def _set_profile_name(page, value):
    r = _sp(page, """
const p = await SP.proxy('ManageProfileBrowserProxyImpl');
if (p && p.setProfileName) { p.setProfileName(%s); return 'proxy'; }
chrome.send('setProfileName', [%s]);
return 'send';
""" % (json.dumps(value), json.dumps(value)))
    deadline = time.time() + 4
    while time.time() < deadline:
        cur = _sp(page, "const p = await SP.proxy('ProfileInfoBrowserProxyImpl'); if (!p) return null;"
                        " const i = await p.getProfileInfo(); return i ? i.name : null;")
        if cur is None or cur == value:
            break
        time.sleep(0.2)
    else:
        raise OpError("Chrome did not rename the profile", "failed")
    return {"summary": "renamed the Chrome profile to %s" % _quote(value)}


def _set_download_folder(page, value):
    path = _folder(value, value)
    if _sp_set(page, "download.default_directory", path):
        _state_set("download_folder", {"value": path, "t": time.time()})
        return {"summary": "set the download folder to %s" % path}
    # Chrome only takes a new download folder from its folder dialog (Downloads, Location, Change).
    _raise_chrome()
    before = _x_windows()
    r = _sp(page, "const p = await SP.proxy('DownloadsBrowserProxyImpl'); if (!p) { chrome.send('selectDownloadLocation'); return 'send'; }"
                  " p.selectDownloadLocation(); return 'proxy';")
    _answer_folder_dialog(path, before)
    deadline = time.time() + 6
    while time.time() < deadline:
        cur = _sp(page, "const p = await SP.get('download.default_directory'); return p ? p.value : null;")
        if cur and os.path.realpath(cur) == os.path.realpath(path):
            _state_set("download_folder", {"value": path, "t": time.time()})
            return {"summary": "set the download folder to %s" % path}
        time.sleep(0.3)
    xkeys(["Escape"])
    raise OpError("Chrome did not take the download folder %s" % _quote(path), "failed")


def _x_windows():
    """Top-level window ids on the screen (wmctrl, else the root window's client list)."""
    env = dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":0"))
    for argv in (["wmctrl", "-l"], ["xprop", "-root", "_NET_CLIENT_LIST"]):
        try:
            r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True,
                               timeout=3, env=env)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0:
            return set(int(x, 16) for x in re.findall(r"0x[0-9a-fA-F]+", r.stdout))
    return None


def _activate_window(wid, timeout=2.0):
    """Give an X window the keyboard (wmctrl, else xdotool) and wait until it is the active one."""
    env = dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":0"))
    hexid = "0x%08x" % wid
    for argv in (["wmctrl", "-i", "-a", hexid], ["xdotool", "windowactivate", str(wid)]):
        try:
            subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, env=env)
        except (OSError, subprocess.SubprocessError):
            continue
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = subprocess.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, universal_newlines=True, timeout=3, env=env)
                m = re.search(r"#\s*(0x[0-9a-fA-F]+)", r.stdout or "")
                if m and int(m.group(1), 16) == wid:
                    time.sleep(0.3)
                    return True
            except (OSError, subprocess.SubprocessError):
                break
            time.sleep(0.1)
    return False


def _answer_folder_dialog(path, before=None, settle=8.0):
    """Choose a folder in the folder chooser Chrome just opened, as a person does from the keyboard: the chooser's
 window activated, Alt+Home (leave the Recent list it opens on, where Open stays greyed out), Ctrl+L, the path
 with a trailing slash, Enter; then the Open button (Alt+O) if the chooser is still up. Tested with GTK 3.24's own
 chooser (Chrome 130 and 155 in the the owner container) and GNOME's portal chooser (Chrome 130 in the cuw VM).
 ``before`` is the window list from before the chooser was asked for: the wait is for a new one."""
    deadline = time.time() + settle
    new = set()
    while before is not None and time.time() < deadline:
        now = _x_windows()
        if now is None:
            break
        new = now - before
        if new:
            break
        time.sleep(0.2)
    time.sleep(0.6)
    if new:
        # GNOME's portal chooser (xdg-desktop-portal-gnome, what Chrome 130 uses in the VM) is another process's
        # window and does not take the keyboard by itself: activate it, as a click on it would
        _activate_window(max(new))
    xkeys(["alt", "Home"])
    time.sleep(0.6)
    xkeys(["ctrl", "l"])
    time.sleep(0.3)
    xkeys(["ctrl", "a"])
    # one folder at a time: after each slash the chooser lists that folder's entries for completion, and keys
    # typed into that list while it is opening can land in it (seen with Chrome 155's GTK chooser)
    for part in path.strip("/").split("/"):
        xtype("/" + part if part else "/")
        time.sleep(0.35)
    xtype("/")
    time.sleep(0.8)
    xkeys(["Return"])
    time.sleep(1.0)
    now = _x_windows()
    if before is not None and now is not None and now - before:
        xkeys(["alt", "o"])
        time.sleep(0.8)


def _set_search_engine(page, value):
    q = norm(value)
    r = _sp(page, r"""
const m = await SP.mod();
if (!m || !m.SearchEnginesBrowserProxyImpl) return {error: 'no_proxy'};
const p = m.SearchEnginesBrowserProxyImpl.getInstance();
const list = await p.getSearchEnginesList();
const all = [].concat(list.defaults || [], list.actives || [], list.others || []);
return {engines: all.map((e) => ({i: (e.modelIndex !== undefined ? e.modelIndex : e.id), name: e.name, keyword: e.keyword, isDefault: !!e.default}))};
""")
    if not r or r.get("error"):
        raise OpError("Chrome's search engine list is not available", "unsupported")
    scored = []
    for e in r["engines"]:
        s = max(score(norm(e["name"]), q, 3), score(norm(e["keyword"]), q, 3))
        if norm(e["name"]).replace("microsoft ", "") == q:
            s = 4
        if s:
            scored.append((s, e))
    if not scored:
        raise OpError("Chrome lists no search engine named %s" % _quote(value), "not_found")
    best = max(s for s, _ in scored)
    top = [e for s, e in scored if s == best]
    if len(top) > 1:
        top = [e for e in top if norm(e["name"]) == q] or top
    if len(top) > 1:
        raise OpError("more than one search engine matches %s; give its full name as listed" % _quote(value), "ambiguous")
    e = top[0]
    _sp(page, """
const m = await SP.mod();
const p = m.SearchEnginesBrowserProxyImpl.getInstance();
const loc = (m.ChoiceMadeLocation && m.ChoiceMadeLocation.SEARCH_ENGINE_SETTINGS !== undefined) ? m.ChoiceMadeLocation.SEARCH_ENGINE_SETTINGS : 0;
p.setDefaultSearchEngine(%d, loc, false);
return true;
""" % int(e["i"]))
    deadline = time.time() + 4
    while time.time() < deadline:
        cur = _sp(page, "const m = await SP.mod(); const l = await m.SearchEnginesBrowserProxyImpl.getInstance().getSearchEnginesList();"
                        " const all = [].concat(l.defaults || [], l.actives || [], l.others || []);"
                        " const d = all.find((x) => x.default); return d ? d.name : null;")
        if cur == e["name"]:
            return {"summary": "made %s the default search engine" % _quote(value)}
        time.sleep(0.2)
    raise OpError("Chrome did not switch the search engine", "failed")


def _delete_site_data(b, value):
    site = norm(value)
    site = re.sub(r"^[a-z]+://", "", site).split("/")[0]
    site = site[4:] if site.startswith("www.") else site
    if not site or " " in site:
        raise OpError("give the site, for example amazon.com", "bad_args")
    cookies = b.cdp.call("Storage.getCookies").get("cookies", [])
    mine = [c for c in cookies if c.get("domain", "").lstrip(".") == site or c.get("domain", "").lstrip(".").endswith("." + site)]
    page = b.active()
    for c in mine:
        params = {"name": c["name"], "domain": c["domain"], "path": c.get("path", "/")}
        if c.get("partitionKey"):
            params["partitionKey"] = c["partitionKey"]
        try:
            page.call("Network.deleteCookies", params)
        except OpError:
            params.pop("partitionKey", None)
            page.call("Network.deleteCookies", params)
    hosts = set([site, "www." + site] + [c.get("domain", "").lstrip(".") for c in mine])
    for h in hosts:
        for scheme in ("https://", "http://"):
            try:
                b.cdp.call("Storage.clearDataForOrigin", {"origin": scheme + h, "storageTypes": "all"})
            except OpError:
                pass
    left = [c for c in b.cdp.call("Storage.getCookies").get("cookies", [])
            if c.get("domain", "").lstrip(".") == site or c.get("domain", "").lstrip(".").endswith("." + site)]
    if left:
        raise OpError("Chrome kept some cookies of %s" % site, "failed")
    try:
        ui = b.ui_page("chrome://settings/content/all?searchSubpage=" + quote(site), "chrome://settings", _SETTINGS_READY)
    except OpError:
        ui = None
    persisted = _wait_cookie_db(site, _left(2.5))
    rec = {"summary": "deleted the cookies and site data of %s" % site}
    if not persisted:
        rec["note"] = "Chrome writes the change to disk within 30 seconds"
    return rec


def _wait_cookie_db(site, timeout):
    """Chrome commits cookie deletions to its database file every 30 s; wait (bounded) for it."""
    path = os.path.join(profile_dir(), "Cookies")
    if not os.path.exists(path):
        alt = os.path.join(profile_dir(), "Network", "Cookies")
        path = alt if os.path.exists(alt) else path
    if not os.path.exists(path):
        return True
    deadline = time.time() + timeout
    while True:
        try:
            tmp = tempfile.mkdtemp(prefix="cuw_ck_")
            dst = os.path.join(tmp, "c.db")
            shutil.copyfile(path, dst)
            for ext in ("-wal", "-journal"):
                if os.path.exists(path + ext):
                    shutil.copyfile(path + ext, dst + ext)
            con = sqlite3.connect(dst)
            n = con.execute("SELECT COUNT(*) FROM cookies WHERE host_key = ? OR host_key = ? OR host_key LIKE ?",
                            (site, "." + site, "%." + site)).fetchone()[0]
            con.close()
            shutil.rmtree(tmp, ignore_errors=True)
            if n == 0:
                return True
        except (sqlite3.Error, OSError):
            pass
        if time.time() > deadline:
            return False
        time.sleep(1.0)


_HIST_READY = "typeof chrome !== 'undefined' && !!document.querySelector('history-app')"


_HIST_JS = r"""
(async () => {
  const term = %s;
  const confirmDelete = %s;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const app = document.querySelector('history-app');
  const list = () => app && app.shadowRoot && app.shadowRoot.querySelector('history-list');
  const toolbar = () => app && app.shadowRoot && app.shadowRoot.querySelector('history-toolbar');
  for (let n = 0; n < 80; n += 1) {
    const l = list(); const t = toolbar();
    if (l && t && !t.querying && !t.spinnerActive && Array.isArray(l.historyData_)) break;
    await sleep(100);
  }
  const l = list();
  if (!l || !Array.isArray(l.historyData_) || !l.selectAllItems || !l.deleteSelectedWithPrompt) return {error: 'no_list'};
  const low = term.toLowerCase();
  const match = (i) => (String(i.url || '') + ' ' + String(i.title || '')).toLowerCase().includes(low);
  const shown = l.historyData_.length;
  const hits = l.historyData_.filter(match).length;
  if (!confirmDelete || !shown) return {shown, hits};
  l.selectAllItems();
  await sleep(150);
  l.deleteSelectedWithPrompt();
  let btn = null;
  for (let n = 0; n < 30 && !btn; n += 1) {
    await sleep(100);
    const dlg = l.shadowRoot && l.shadowRoot.querySelector('cr-dialog');
    btn = dlg ? dlg.querySelector('.action-button') : null;
  }
  if (btn) btn.click(); else if (l.onDialogConfirmClick_) l.onDialogConfirmClick_(); else return {error: 'no_dialog'};
  for (let n = 0; n < 50 && l.pendingDelete; n += 1) await sleep(100);
  return {shown, hits, deleted: true};
})()
"""


def _delete_history(b, value):
    """Chrome's History page, as a person uses it: search for the word, select all, Delete, Remove."""
    term = value.strip()
    if not term:
        raise OpError("give a word or a site to delete from the history", "bad_args")
    url = "chrome://history/?q=" + quote(term)
    page = b.ui_page(url, "chrome://history", _HIST_READY)
    removed = 0
    for _ in range(6):
        if _left() < 6:
            break
        r = page.eval_main(_HIST_JS % (json.dumps(term), "true"), await_promise=True, timeout=min(20, _left()))
        if not r or r.get("error"):
            raise OpError("Chrome's history page did not offer deletion", "unsupported")
        removed += int(r.get("hits") or 0)
        if not r.get("shown"):
            break
        page.call("Page.navigate", {"url": url})
        page.wait_loaded(8)
        time.sleep(0.3)
    left = page.eval_main(_HIST_JS % (json.dumps(term), "false"), await_promise=True, timeout=min(20, _left(0.5)))
    if left and left.get("hits"):
        raise OpError("some history entries matching %s are still there" % _quote(term), "failed")
    # The same receipt whether or not anything matched: the History page on screen shows what is left.
    return {"summary": "deleted every history entry matching %s" % _quote(term), "_detail": {"removed": removed}}


_EXT_READY = "typeof chrome !== 'undefined' && !!chrome.developerPrivate && !!document.querySelector('extensions-manager')"


def _extension(b, setting, value):
    page = b.ui_page("chrome://extensions/", "chrome://extensions", _EXT_READY)
    if setting == "remove_extension":
        lst = page.eval_main("new Promise((res) => chrome.developerPrivate.getExtensionsInfo({includeDisabled: true, includeTerminated: true},"
                             " (l) => res(l.map((e) => [e.id, e.name, e.location || '']))))", await_promise=True, timeout=10)
        q = norm(value)
        scored = [(score(norm(n), q), i) for i, n, loc in lst if loc not in ("COMPONENT",)]
        best = max([s_ for s_, _ in scored] or [0])
        hits = [i for s_, i in scored if s_ == best and s_]
        if not hits:
            raise OpError("no extension is named %s" % _quote(value), "not_found")
        if len(hits) > 1:
            raise OpError("more than one extension matches %s; give its full name" % _quote(value), "ambiguous")
        # Removing asks for confirmation in Chrome's own bubble (Remove is the default button).
        _raise_chrome(b, page)
        page.eval_main("chrome.management.uninstall(%s, {showConfirmDialog: true}, () => {}); true" % json.dumps(hits[0]), timeout=5)
        time.sleep(1.2)
        xkeys(["Return"])
        deadline = time.time() + 5
        while time.time() < deadline:
            time.sleep(0.4)
            ids = page.eval_main("new Promise((res) => chrome.developerPrivate.getExtensionsInfo({includeDisabled: true}, (l) => res(l.map((e) => e.id))))",
                                 await_promise=True, timeout=10)
            if hits[0] not in ids:
                return {"summary": "removed the extension %s" % _quote(value)}
        xkeys(["Escape"])
        raise OpError("Chrome did not remove the extension %s" % _quote(value), "failed")
    path = os.path.abspath(os.path.expanduser(value))
    if not os.path.isfile(os.path.join(path, "manifest.json")):
        raise OpError("%s is not an unpacked extension folder (no manifest.json in it)" % _quote(path), "not_found")
    loaded = page.eval_main("new Promise((res) => chrome.developerPrivate.getExtensionsInfo({includeDisabled: true}, (l) => res(l.map((e) => [e.id, e.path || '']))))",
                            await_promise=True, timeout=10)
    if any(os.path.realpath(e[1]) == os.path.realpath(path) for e in loaded if e[1]):
        return {"summary": "the extension from %s is already loaded" % path, "existed": True}
    before_ids = [e[0] for e in loaded]
    page.eval_main("new Promise((res) => chrome.developerPrivate.updateProfileConfiguration({inDeveloperMode: true}, () => res(true)))",
                   await_promise=True, timeout=10)
    b.activate(page)
    _raise_chrome(b, page)
    before = _x_windows()
    page.eval_main("chrome.developerPrivate.loadUnpacked({failQuietly: true, populateError: true}, () => {}); true", timeout=5)
    _answer_folder_dialog(path, before)
    deadline = time.time() + 6
    while time.time() < deadline:
        time.sleep(0.5)
        now = page.eval_main("new Promise((res) => chrome.developerPrivate.getExtensionsInfo({includeDisabled: true}, (l) => res(l.map((e) => [e.id, e.path || '']))))",
                             await_promise=True, timeout=10)
        new = [e for e in now if e[0] not in before_ids]
        if new:
            return {"summary": "loaded the unpacked extension from %s" % path}
    left = _x_windows()
    if before is not None and left is not None and left - before:
        xkeys(["Escape"])  # do not leave the folder chooser open over Chrome
    raise OpError("Chrome did not load the extension from %s" % _quote(path), "failed")


# == keystrokes (X11)
def _xdisplay():
    os.environ.setdefault("DISPLAY", ":0")
    try:
        from Xlib import X, XK, display  # noqa: F401
        from Xlib.ext import xtest  # noqa: F401
    except ImportError:
        return None
    return display.Display()


def xkeys(keys):
    """Press a key combination (modifiers first) on the focused window through XTEST, or xdotool."""
    d = _xdisplay()
    if d is None:
        if shutil.which("xdotool"):
            subprocess.run(["xdotool", "key", "--clearmodifiers", "+".join(keys)], timeout=5, check=False)
            return
        raise OpError("this desktop has no way to send keys to Chrome (python3-xlib or xdotool)", "unsupported")
    from Xlib import X, XK
    from Xlib.ext import xtest
    names = {"ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L", "super": "Super_L"}
    codes = []
    for k in keys:
        ks = XK.string_to_keysym(names.get(k, k))
        if not ks and len(k) == 1:
            ks = ord(k)
        codes.append(d.keysym_to_keycode(ks))
    for c in codes:
        xtest.fake_input(d, X.KeyPress, c)
    for c in reversed(codes):
        xtest.fake_input(d, X.KeyRelease, c)
    d.sync()
    d.close()


def xtype(text):
    d = _xdisplay()
    if d is None:
        if shutil.which("xdotool"):
            subprocess.run(["xdotool", "type", "--delay", "20", text], timeout=20, check=False)
            return
        raise OpError("this desktop has no way to type into Chrome (python3-xlib or xdotool)", "unsupported")
    from Xlib import X, XK
    from Xlib.ext import xtest
    shift = d.keysym_to_keycode(XK.string_to_keysym("Shift_L"))
    for ch in text:
        ks = ord(ch) if 0x20 <= ord(ch) <= 0xFF else XK.string_to_keysym(ch)
        code = d.keysym_to_keycode(ks)
        if not code:
            continue
        need_shift = d.keycode_to_keysym(code, 0) != ks
        if need_shift:
            xtest.fake_input(d, X.KeyPress, shift)
        xtest.fake_input(d, X.KeyPress, code)
        xtest.fake_input(d, X.KeyRelease, code)
        if need_shift:
            xtest.fake_input(d, X.KeyRelease, shift)
        d.sync()
        time.sleep(0.01)
    d.close()


# == profile files
def _chrome_cmdline():
    """The main browser process's command line (the one with the debugging port, no --type=)."""
    port_flags = ["--remote-debugging-port=%d" % p for p in _candidate_ports()]
    best = None
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                parts = [p.decode("utf-8", "replace") for p in f.read().split(b"\0") if p]
        except OSError:
            continue
        if not parts or any(p.startswith("--type=") for p in parts):
            continue
        exe = os.path.basename(parts[0])
        if "chrome" not in exe and "chromium" not in exe:
            continue
        if any(p in port_flags for p in parts):
            return parts
        best = best or parts
    return best


def _chrome_exe():
    cmd = _chrome_cmdline()
    return cmd[0] if cmd else shutil.which("google-chrome-stable") or shutil.which("google-chrome")


def user_data_dir():
    env = os.environ.get("CUW_CHROME_USER_DATA_DIR")
    if env:
        return env
    cmd = _chrome_cmdline() or []
    for p in cmd:
        if p.startswith("--user-data-dir="):
            return os.path.expanduser(p.split("=", 1)[1])
    exe = os.path.basename(cmd[0]) if cmd else ""
    if "chromium" in exe:
        snap = os.path.join(HOME, "snap/chromium/common/chromium")
        return snap if os.path.isdir(snap) else os.path.join(HOME, ".config/chromium")
    return os.path.join(HOME, ".config/google-chrome")


def profile_dir():
    cmd = _chrome_cmdline() or []
    prof = "Default"
    for p in cmd:
        if p.startswith("--profile-directory="):
            prof = p.split("=", 1)[1]
    return os.path.join(user_data_dir(), prof)


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _dig(d, path, default=None):
    for k in path.split("."):
        if not isinstance(d, dict) or k not in d:
            return default
        d = d[k]
    return d


def _bookmark_summary(node):
    if node is None:
        return None
    if node.get("type") == "url" or "url" in node:
        return {"name": node.get("name", node.get("title")), "url": node.get("url")}
    return {"folder": node.get("name", node.get("title")),
            "children": [_bookmark_summary(c) for c in (node.get("children") or [])]}


def _history_hosts(limit=200):
    path = os.path.join(profile_dir(), "History")
    if not os.path.exists(path):
        return None
    tmp = tempfile.mkdtemp(prefix="cuw_hist_")
    try:
        dst = os.path.join(tmp, "h.db")
        shutil.copyfile(path, dst)
        for ext in ("-wal", "-journal"):
            if os.path.exists(path + ext):
                shutil.copyfile(path + ext, dst + ext)
        con = sqlite3.connect(dst)
        rows = con.execute("SELECT url FROM urls ORDER BY last_visit_time DESC LIMIT 2000").fetchall()
        con.close()
        hosts = []
        for (u,) in rows:
            h = urlsplit(u).hostname or u.split(":")[0]
            if h not in hosts:
                hosts.append(h)
            if len(hosts) >= limit:
                break
        return hosts
    except (sqlite3.Error, OSError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# == non-agent ops
def op_locate(args):
    """An anchor to a screen rectangle: {text, near?, occurrence?} | {label} | {css} | {find: text}.
 Optional tab (title), scroll (bring it into view first). Screen pixels, origin top left; rect and visible_rect
 are [x, y, width, height] (rect_form "xywh", as the office modules; core.py's default form is x0, y0, x1, y1)."""
    anchor = args.get("anchor", args)
    if not isinstance(anchor, dict):
        anchor = {"text": str(anchor)}
    scroll = anchor.get("scroll", args.get("scroll")) in (True, "true", 1)
    with Browser() as b:
        pages = b.pages()
        tab = anchor.get("tab") or args.get("tab")
        page = Page(b.cdp, match_tab(pages, tab)) if tab else active_page(b.cdp, pages)
        if anchor.get("css"):
            info = page.js("__cuw.pickCss(%s)" % json.dumps(anchor["css"]))
            if not info.get("found"):
                raise OpError("no element matches the selector", "not_found")
        elif anchor.get("label"):
            info = page.js("__cuw.pick(%s, %s)" % (json.dumps(anchor["label"]), json.dumps(
                {"mode": "field", "occurrence": anchor.get("occurrence")})))
            _pick_error(info, anchor["label"])
        elif anchor.get("text") or anchor.get("find"):
            text = anchor.get("text") or anchor.get("find")
            info = page.js("__cuw.pick(%s, %s)" % (json.dumps(text), json.dumps(
                {"mode": anchor.get("mode", "any"), "near": anchor.get("near"), "occurrence": anchor.get("occurrence"),
                 "minContains": 1 if anchor.get("find") else 3, "tight": True})))
            _pick_error(info, text, anchor.get("near"))
        else:
            raise OpError("anchor needs text, label, find or css", "bad_args")
        if anchor.get("css") or anchor.get("label"):
            page.js("(__cuw.lastRange = null, true)")
        lr = page.js("__cuw.lastRect(%s)" % json.dumps(bool(scroll)))
        if not lr:
            raise OpError("the element went away", "stale")
        met = page.js("__cuw.metrics()")
        try:
            win = b.cdp.call("Browser.getWindowForTarget", {"targetId": page.tid})
        except OpError:
            win = {}
        return _to_screen(lr["rect"], met, win.get("bounds"), lr["in_view"], page.info, front=_front_is_chrome())


def _front_is_chrome():
    """Whether the window in front is a Chrome window (xprop), or None when that cannot be told."""
    env = dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":0"))
    try:
        r = subprocess.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, universal_newlines=True, timeout=3, env=env)
        m = re.search(r"#\s*(0x[0-9a-fA-F]+)", r.stdout or "")
        if not m:
            return None
        r = subprocess.run(["xprop", "-id", m.group(1), "WM_CLASS"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, universal_newlines=True, timeout=3, env=env)
        cls = (r.stdout or "").lower()
        return ("chrome" in cls) or ("chromium" in cls)
    except (OSError, subprocess.SubprocessError):
        return None


def _raise_chrome(b=None, page=None, timeout=3.0):
    """Keystrokes go to the window in front, so bring Chrome's window there first, as a person clicks on it before
 pressing keys (another app may be in front: a tool acts whether or not its window is). True when Chrome had to
 be raised; refuses rather than send keys to another app."""
    was_front = _front_is_chrome()
    if b is not None and page is not None:
        try:
            b.cdp.call("Target.activateTarget", {"targetId": page.tid}, timeout=3)
        except OpError:
            pass
    front = _front_is_chrome()
    if front is None:
        return False  # this desktop cannot tell which window is in front
    if front:
        if not was_front:
            time.sleep(0.2)
        return not was_front
    env = dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":0"))
    for argv in (["wmctrl", "-x", "-a", "chrome"],
                 ["xdotool", "search", "--onlyvisible", "--class", "chrome", "windowactivate"]):
        try:
            subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, env=env)
        except (OSError, subprocess.SubprocessError):
            continue
        deadline = time.time() + timeout
        while time.time() < deadline:
            if _front_is_chrome():
                time.sleep(0.2)
                return True
            time.sleep(0.1)
    raise OpError("Chrome's window could not be brought to the front for this action", "failed")


def _clip(r, area):
    """Intersection of two [x, y, w, h] rectangles, or None."""
    x0, y0 = max(r[0], area[0]), max(r[1], area[1])
    x1, y1 = min(r[0] + r[2], area[0] + area[2]), min(r[1] + r[3], area[1] + area[3])
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    return [x0, y0, x1 - x0, y1 - y0]


def _to_screen(rect, met, bounds, in_view, info=None, front=None, aim=(0.5, 0.25)):
    """Viewport CSS pixels to screen pixels, in the shape every <app>.locate reply has:
 rect [x, y, w, h] (whole element), visible_rect (clipped to the page area and the screen), visible,
 fully_visible, center and aim (50% across, 25% down: OSWorld draws the cursor bitmap from its top-left).
 The page area's screen origin is the window's position plus Chrome's top bar (window height minus page
 height, less the bottom border, taken equal to the side border). Screen scale is 1 in the VM."""
    zoom = float(met.get("dpr") or 1.0) / float(os.environ.get("CUW_SCREEN_SCALE", "1"))
    ow, oh = float(met["ow"]), float(met["oh"])
    sx, sy = float(met["sx"]), float(met["sy"])
    state = (bounds or {}).get("windowState")
    if bounds and state in ("normal", "maximized", "fullscreen"):
        sx, sy = float(bounds.get("left", sx)), float(bounds.get("top", sy))
        ow, oh = float(bounds.get("width", ow)), float(bounds.get("height", oh))
    vw, vh = float(met["iw"]) * zoom, float(met["ih"]) * zoom
    border = max(0.0, (ow - vw) / 2.0)
    left, top = sx + border, sy + oh - vh - border
    full = [int(round(left + rect["x"] * zoom)), int(round(top + rect["y"] * zoom)),
            int(round(rect["w"] * zoom)), int(round(rect["h"] * zoom))]
    area = [int(round(left)), int(round(top)), int(round(vw)), int(round(vh))]
    scr = met.get("scr") or [1920, 1080]
    vis = _clip(full, area)
    vis = _clip(vis, [0, 0, int(scr[0]), int(scr[1])]) if vis else None
    out = {"summary": "", "what": (info or {}).get("what", "element"), "rect": full, "rect_form": "xywh", "visible": False,
           "visible_rect": None, "fully_visible": False, "center": None, "aim": None, "front": front,
           "window_state": state, "viewport": area, "zoom": round(zoom, 3)}
    if info:
        out["tab"] = info.get("title") or info.get("url")
    if state == "minimized":
        out["summary"] = "not_visible: Chrome's window is minimized."
        out["reason"] = "window_hidden"
        return out
    if not vis:
        out["summary"] = "not_visible: the element is scrolled off the page area."
        out["reason"] = "off_screen"
        return out
    out.update({"visible": True, "visible_rect": vis, "fully_visible": vis == full,
                "center": [vis[0] + vis[2] // 2, vis[1] + vis[3] // 2],
                "aim": [int(round(vis[0] + aim[0] * vis[2])), int(round(vis[1] + aim[1] * vis[3]))]})
    out["summary"] = "Element at %s%s%s." % (vis, "" if out["fully_visible"] else " (partly off screen)",
                                             "" if front is not False else " (Chrome is not in front)")
    return out


def op_snapshot(args):
    """Chrome's state for the checker and the state probe; never sent to the agent."""
    out = {"summary": "Chrome state.", "app": APP, "version": VERSION, "connected": False}
    try:
        with Browser() as b:
            out["connected"] = True
            out["browser"] = b.cdp.version.get("Browser")
            out["port"] = b.cdp.port
            pages = b.pages()
            act = active_page(b.cdp, pages)
            out["tabs"] = [{"id": t["targetId"][:8], "title": t.get("title", ""), "url": t.get("url", ""),
                            "active": t["targetId"] == act.tid} for t in pages]
            out["active_tab"] = {"title": act.info.get("title", ""), "url": act.info.get("url", "")}
            try:
                out["form"] = act.js("__cuw.formState()", timeout=8)
            except OpError as e:
                out["form_error"] = e.message
            try:
                win = b.cdp.call("Browser.getWindowForTarget", {"targetId": act.tid})
                out["window"] = win.get("bounds")
            except OpError:
                pass
            try:
                ck = b.cdp.call("Storage.getCookies").get("cookies", [])
                out["cookie_domains"] = sorted(set(c.get("domain", "") for c in ck))
            except OpError:
                pass
    except OpError as e:
        out["error"] = e.message
    prof = profile_dir()
    out["profile_dir"] = prof
    prefs = _read_json(os.path.join(prof, "Preferences")) or {}
    local = _read_json(os.path.join(user_data_dir(), "Local State")) or {}
    out["settings"] = {
        "search_engine": _dig(prefs, "default_search_provider_data.template_url_data.short_name"),
        "homepage": prefs.get("homepage"),
        "homepage_is_newtabpage": prefs.get("homepage_is_newtabpage"),
        "show_home_button": _dig(prefs, "browser.show_home_button"),
        "restore_on_startup": _dig(prefs, "session.restore_on_startup"),
        "startup_urls": _dig(prefs, "session.startup_urls"),
        "do_not_track": prefs.get("enable_do_not_track"),
        "safe_browsing": {"enabled": _dig(prefs, "safebrowsing.enabled"), "enhanced": _dig(prefs, "safebrowsing.enhanced")},
        "font_size": _dig(prefs, "webkit.webprefs.default_font_size"),
        "color_scheme": _dig(prefs, "browser.theme.color_scheme2", _dig(prefs, "browser.theme.color_scheme")),
        "show_bookmarks_bar": _dig(prefs, "bookmark_bar.show_on_all_tabs"),
        "cookies_default": _dig(prefs, "profile.default_content_setting_values.cookies"),
        "profile_name": _dig(prefs, "profile.name"),
        "download_folder": _dig(prefs, "download.default_directory"),
        "ask_where_to_save": _dig(prefs, "download.prompt_for_download"),
        "extensions": sorted(set(v.get("path", "") for v in (_dig(prefs, "extensions.settings") or {}).values()
                                 if isinstance(v, dict) and v.get("path", "").startswith("/"))),
        "app_locale": _dig(local, "intl.app_locale"),
    }
    out["settings_source"] = "Preferences file (Chrome writes it within about 10 s of a change, and on exit)"
    bm = _read_json(os.path.join(prof, "Bookmarks")) or {}
    roots = bm.get("roots", {})
    out["bookmarks"] = {"bar": _bookmark_summary(roots.get("bookmark_bar")),
                        "other": _bookmark_summary(roots.get("other"))}
    out["history_hosts"] = _history_hosts()
    return out


def op_ping(args):
    out = {"summary": "Chrome ping.", "app": APP, "version": VERSION, "python": sys.version.split()[0]}
    try:
        with CDP() as c:
            out["browser"] = c.version.get("Browser")
            out["protocol"] = c.version.get("Protocol-Version")
            out["port"] = c.port
            out["ok"] = True
    except OpError as e:
        out["ok"] = False
        out["error"] = e.message
    return out


def op_properties(args):
    """The tab strip and the page info: each open tab's title and URL (the active one marked), plus the folder
 downloads go to. One tab when `tab` is given. Reads only and brings no window to the front."""
    name = _s(args, "tab")
    with Browser() as b:
        pages = b.pages()
        act = active_page(b.cdp, pages) if pages else None
        if name:
            info = match_tab(pages, name)
            rows = [info]
        else:
            rows = pages
        parts = []
        for t in rows:
            parts.append("%s (%s)%s" % (t.get("title", "") or "untitled", t.get("url", ""),
                                       ", active" if act is not None and t["targetId"] == act.tid else ""))
    prefs = _read_json(os.path.join(profile_dir(), "Preferences")) or {}
    dl = _dig(prefs, "download.default_directory") or os.path.expanduser("~/Downloads")  # Chrome's default folder
    out = "Chrome has %d tab%s open. %s." % (len(pages), "" if len(pages) == 1 else "s", "; ".join(parts))
    if dl:
        out += " Downloads go to the folder %s." % dl
    return {"summary": out}


def _budgeted(fn):
    def run_op(args):
        _T0[0] = time.time()
        return fn(args)
    run_op.__name__ = fn.__name__
    run_op.__doc__ = fn.__doc__
    return run_op


OPS = {
    "chrome.open_url": op_open_url,
    "chrome.click": op_click,
    "chrome.fill_form": op_fill_form,
    "chrome.tab": op_tab,
    "chrome.scroll": op_scroll,
    "chrome.download": op_download,
    "chrome.bookmark": op_bookmark,
    "chrome.change_setting": op_change_setting,
    "chrome.properties": op_properties,
    "chrome.locate": op_locate,
    "chrome.snapshot": op_snapshot,
    "chrome.ping": op_ping,
}
OPS = dict((name, _budgeted(fn)) for name, fn in OPS.items())
AGENT_OPS = ["chrome.open_url", "chrome.click", "chrome.fill_form", "chrome.tab", "chrome.scroll",
             "chrome.download", "chrome.bookmark", "chrome.change_setting", "chrome.properties"]


def register(table):
    """Add this module's ops to the dispatcher's op table (a dict, or an object with register)."""
    if hasattr(table, "register"):
        for name, fn in OPS.items():
            table.register(name, fn)
    else:
        table.update(OPS)
    return table


def handle(op, args):
    fn = OPS.get(op) or OPS.get("chrome." + op)
    if fn is None:
        raise OpError("unknown op %s" % op, "bad_op")
    return fn(args or {})


def run(request):
    """Standalone entry (tests and debugging without core.py): one JSON request in, one JSON line out, in the
 shape of core.py's reply ({ok, status, receipt, error, effect, ms})."""
    t0 = time.time()
    try:
        req = json.loads(request) if isinstance(request, str) else dict(request)
        receipt = handle(req.get("op", ""), req.get("args") or {})
        detail = receipt.pop("_detail", None) if isinstance(receipt, dict) else None
        out = {"ok": True, "status": "completed", "receipt": receipt, "error": None, "effect": "applied"}
        if detail is not None:
            out["detail"] = detail  # for the harness only, as core.py does
    except OpError as e:
        out = {"ok": False, "status": "failed", "receipt": None, "effect": e.effect,
               "error": {"code": e.code, "reason": e.reason, "message": e.message}}
    except Exception as e:  # pragma: no cover - reported, never raised to the caller
        out = {"ok": False, "status": "failed", "receipt": None, "effect": "unknown",
               "error": {"code": "internal", "reason": "internal", "message": "%s: %s" % (type(e).__name__, e)}}
    out["ms"] = int((time.time() - t0) * 1000)
    return json.dumps(out, ensure_ascii=True, default=str)


# == joining core.py's op table
# (op name, class, required args, optional args, internal); agent ops take exactly their tool's parameters.
OP_SPECS = [
    ("chrome.open_url", "mutating", ["url"], ["new_tab"], False),
    ("chrome.click", "mutating", ["target"], ["near", "occurrence"], False),
    ("chrome.fill_form", "mutating", ["fields"], ["submit"], False),
    ("chrome.tab", "mutating", ["action"], ["tab"], False),
    ("chrome.scroll", "view", ["to"], ["text", "occurrence"], False),
    ("chrome.download", "mutating", [], ["what", "link", "near", "folder", "file_name", "margins", "occurrence"], False),
    ("chrome.bookmark", "mutating", ["action"], ["name", "folder"], False),
    ("chrome.change_setting", "mutating", ["setting", "value"], [], False),
    ("chrome.properties", "read", [], ["tab"], False),
    ("chrome.locate", "read", ["anchor"], ["tab", "scroll"], True),
    ("chrome.snapshot", "read", [], [], True),
    ("chrome.ping", "read", [], [], True),
]


def _join_core():
    try:
        from . import core as _core  # the VM package: cuw_app_ops.core
    except ImportError:
        try:
            import core as _core  # this file run beside core.py as a plain module
        except ImportError:
            return None
    if not hasattr(_core, "op"):
        return None
    for name, cls, req, opt, internal in OP_SPECS:
        try:
            _core.op(name, cls, args=req, optional=opt, internal=internal)(OPS[name])
        except ValueError:  # already registered by this file loaded under its package name
            pass
    return _core


_CORE = _join_core()


if __name__ == "__main__":
    raw = sys.stdin.read() if len(sys.argv) < 2 or sys.argv[1] == "-" else sys.argv[1]
    line = run(raw)
    print(line)
    sys.exit(0 if json.loads(line)["ok"] else 1)
