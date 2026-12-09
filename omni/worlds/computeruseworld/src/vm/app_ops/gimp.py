#!/usr/bin/env python3
# ComputerUseWorld gimp backend (VM side): GIMP 2.10 Script-Fu server; open, scale, crop, text, colours, layers (new, move, fill, color to alpha), mode, export, locate, snapshot
"""gimp: the VM-side backend of the `gimp` app (GIMP 2.10.30, live, through the Script-Fu server).

Plain version. The agent's GIMP tools land here. Each one is a short Script-Fu program sent to the GIMP on screen
(its own "Script-Fu server", Filters > Script-Fu > Start Server), so the picture in GIMP changes at once and every
action is one step on GIMP's undo list (Edit > Undo). The reply is a receipt ("scaled thumb_raw.png to 1280 x
720"), never what the agent should read from the screen.

Control. GIMP 2.10 in Ubuntu 22.04 has no Python-Fu (Python 2 is gone), so Script-Fu is the live channel. The
server listens on 127.0.0.1:10008 (protocol: 'G', a 2-byte length, the program; reply 'G', an error byte, a 2-byte
length, the printed result; app/plug-ins/script-fu/script-fu-server.c). When it is not running, an op starts it in
the running GIMP through GIMP's own D-Bus service (org.gimp.GIMP.UI BatchRun, what `gimp -b` does when a GIMP is
already open), so no second GIMP starts. Every program runs with GIMP's message handler set to the console and
inside a `catch`, so a failed call never pops up an error dialog on the shared screen.

Tool ops (tool `gimp_<verb>` is op `gimp.<verb>`):
 open_image scale_image crop_image add_text_layer adjust_colors edit_layer convert_mode export_image
Other ops (internal, never agent tools): undo (Edit > Undo in the image window; the contract has no undo tool,
so it serves setup and tests only), locate, snapshot.

Targets are as on screen: an image by the file name in GIMP's title bar or image tab (thumb_raw.png), a layer by
its name in the Layers panel, positions and sizes in image pixels (GIMP's rulers and pointer read-out).

locate. GIMP's PDB cannot read a display's zoom or scroll position, so locate reads the screen: GIMP draws the
active layer's boundary as a yellow and black dashed rectangle; its box on screen, with the layer's offsets and
size from the PDB, gives the zoom and the origin, and so any image point on screen.

Python >= 3.8, standard library; Pillow (in the OSWorld VM) for locate; python-xlib or xdotool for undo (through
audacity.py's shared desktop helpers).
"""
import json
import os
import re
import socket
import struct
import subprocess
import time

if __package__:
    from . import core
else:
    try:
        import core  # noqa: F401
    except ImportError:
        core = None

APP = "gimp"
VERSION = "gimp_ops-1.2"
HOST = "127.0.0.1"
PORT = int(os.environ.get("CUW_GIMP_SF_PORT", "10008"))
SERVER_LOG = os.environ.get("CUW_GIMP_SF_LOG", "/tmp/cuw_gimp_sf_server.log")
SF_TIMEOUT_S = 20.0
IMAGE_OUT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif", ".xcf")
IMAGE_IN = IMAGE_OUT + (".xcf", ".svg", ".ico", ".tga", ".ppm", ".pnm", ".psd", ".pdf", ".raw")
NO_ALPHA = (".jpg", ".jpeg", ".bmp")
LAYER_ACTIONS = ("flip_horizontal", "flip_vertical", "rotate_90", "rotate_180", "rotate_270", "move", "center",
                 "fill", "color_to_alpha", "new")
MODES = ("rgb", "grayscale", "indexed")   # Image > Mode; GIMP's base types 0, 1, 2
MAX_COLORS = 256
MAX_PIXELS = 12000

if core is not None:
    OpError = core.OpError
    _op = core.op
else:
    class OpError(Exception):
        def __init__(self, code, message, effect="none", **extra):
            Exception.__init__(self, message)
            self.code, self.message, self.effect, self.extra = code, message, effect, extra

    LOCAL_OPS = {}

    def _op(name, cls, args=(), optional=(), internal=False, long_running=False):
        def reg(fn):
            LOCAL_OPS[name] = fn
            return fn
        return reg


# == Scheme values
def sq(s):
    """A Scheme string literal."""
    s = str(s)
    if "\x00" in s:
        raise OpError("bad_argument", "text may not contain a NUL character")
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse_scheme(text):
    """Script-Fu's printed result -> Python: lists and vectors -> list, strings -> str, numbers -> int/float,
 #t/#f -> bool, other symbols -> str."""
    s = text.strip()
    pos = [0]

    def skip():
        while pos[0] < len(s) and s[pos[0]] in " \t\r\n":
            pos[0] += 1

    def val():
        skip()
        if pos[0] >= len(s):
            raise ValueError("unexpected end")
        c = s[pos[0]]
        if c == "(" or s.startswith("#(", pos[0]):
            pos[0] += 1 if c == "(" else 2
            out = []
            while True:
                skip()
                if pos[0] >= len(s):
                    raise ValueError("unclosed list")
                if s[pos[0]] == ")":
                    pos[0] += 1
                    return out
                out.append(val())
        if c == '"':
            pos[0] += 1
            buf = []
            while pos[0] < len(s):
                ch = s[pos[0]]
                if ch == "\\" and pos[0] + 1 < len(s):
                    nxt = s[pos[0] + 1]
                    buf.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                    pos[0] += 2
                    continue
                if ch == '"':
                    pos[0] += 1
                    return "".join(buf)
                buf.append(ch)
                pos[0] += 1
            raise ValueError("unclosed string")
        m = re.compile(r'[^\s()"]+').match(s, pos[0])
        if not m:
            raise ValueError("bad token at %d" % pos[0])
        pos[0] = m.end()
        tok = m.group(0)
        if tok in ("#t", "TRUE"):
            return True
        if tok in ("#f", "FALSE"):
            return False
        try:
            return int(tok)
        except ValueError:
            pass
        try:
            return float(tok)
        except ValueError:
            return tok

    v = val()
    skip()
    return v


# == the Script-Fu link
class Link(object):
    """One request to the Script-Fu server (tests replace it with a fake)."""

    def __init__(self, host=HOST, port=PORT):
        self.host, self.port = host, port

    def raw(self, code, timeout=SF_TIMEOUT_S):
        b = code.encode("utf-8")
        if len(b) > 65535:
            raise OpError("too_large", "the Script-Fu program is too long")
        s = socket.create_connection((self.host, self.port), timeout=timeout)
        try:
            s.sendall(b"G" + struct.pack(">H", len(b)) + b)
            hdr = b""
            while len(hdr) < 4:
                chunk = s.recv(4 - len(hdr))
                if not chunk:
                    raise ConnectionError("the Script-Fu server closed the connection")
                hdr += chunk
            if hdr[0:1] != b"G":
                raise ConnectionError("not a Script-Fu server reply")
            err, n = hdr[1], struct.unpack(">H", hdr[2:4])[0]
            data = b""
            while len(data) < n:
                chunk = s.recv(n - len(data))
                if not chunk:
                    break
                data += chunk
        finally:
            s.close()
        return err, data.decode("utf-8", "replace")

    def up(self):
        try:
            s = socket.create_connection((self.host, self.port), timeout=1.0)
            s.close()
            return True
        except OSError:
            return False


LINK = Link()
_LOG = []


def gimp_running():
    """True when a GIMP process runs for this user (gimp-2.10 or gimp)."""
    uid = os.getuid()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            if os.stat("/proc/" + pid).st_uid != uid:
                continue
            with open("/proc/%s/comm" % pid) as f:
                comm = f.read().strip()
        except (OSError, IOError):
            continue
        if comm in ("gimp", "gimp-2.10"):
            return True
    return False


def _session_env():
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    if "DBUS_SESSION_BUS_ADDRESS" not in env:
        bus = "/run/user/%d/bus" % os.getuid()
        if os.path.exists(bus):
            env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + bus
    return env


SERVER_CMD = '(plug-in-script-fu-server RUN-NONINTERACTIVE "%s" %d "%s")'


def start_server(wait_s=15.0):
    """Start the Script-Fu server inside the running GIMP (D-Bus BatchRun), then wait for its port."""
    if LINK.up():
        return "running"
    if not gimp_running():
        raise OpError("unavailable", "GIMP is not open")
    cmd = SERVER_CMD % (HOST, PORT, SERVER_LOG)
    env = _session_env()
    tries = [["gdbus", "call", "--session", "--dest", "org.gimp.GIMP.UI", "--object-path", "/org/gimp/GIMP/UI",
              "--method", "org.gimp.GIMP.UI.BatchRun", "plug-in-script-fu-eval", cmd],
             ["dbus-send", "--session", "--print-reply", "--dest=org.gimp.GIMP.UI", "/org/gimp/GIMP/UI",
              "org.gimp.GIMP.UI.BatchRun", "string:plug-in-script-fu-eval", "string:" + cmd]]
    last = ""
    for argv in tries:
        try:
            p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                               timeout=10, env=env)
        except (OSError, subprocess.TimeoutExpired) as e:
            last = str(e)
            continue
        if p.returncode == 0:
            break
        last = (p.stderr or p.stdout).strip()[:200]
    else:
        raise OpError("unavailable", "could not reach GIMP over D-Bus to start its Script-Fu server: %s" % last)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if LINK.up():
            return "started"
        time.sleep(0.2)
    dialogs = gimp_dialogs()
    if dialogs:  # a modal window (Image Recovery after a crash, a message) holds GIMP's main loop
        raise OpError("unavailable", "GIMP shows a dialog and is not ready", detail={"dialogs": dialogs})
    raise OpError("unavailable", "GIMP's Script-Fu server did not start")


def gimp_dialogs():
    """Titles of GIMP's windows other than its image window and start-up splash (dialogs that may hold it)."""
    out = []
    for w in _wm_windows():
        if "gimp" not in w["wm_class"].lower():
            continue
        t = w["title"] or ""
        if not t or "GIMP" in t and ("GNU Image Manipulation Program" in t or t.rstrip().endswith("GIMP")):
            continue
        if t == "GIMP Startup":
            continue
        out.append(t)
    return out


def run(body, timeout=SF_TIMEOUT_S, ensure=True):
    """Run a Script-Fu expression; returns its parsed value. Errors never show a dialog in GIMP."""
    prog = ("(let* ((cuw-h (car (gimp-message-get-handler)))) (gimp-message-set-handler CONSOLE) "
            "(let ((cuw-r (catch (list \"CUW-ERROR\") %s))) (gimp-message-set-handler cuw-h) cuw-r))" % body)
    t0 = time.time()
    try:
        err, text = LINK.raw(prog, timeout)
    except (ConnectionRefusedError, ConnectionError, OSError) as e:
        if not ensure or isinstance(e, socket.timeout):
            if isinstance(e, socket.timeout):
                raise OpError("timeout", "GIMP did not answer within %.0f s" % timeout, effect="unknown")
            raise OpError("unavailable", "GIMP's Script-Fu server is not reachable: %s" % e)
        start_server()
        err, text = LINK.raw(prog, timeout)
    _LOG.append({"sf": body[:160], "ms": round((time.time() - t0) * 1000.0, 1), "err": err})
    if err:
        raise OpError("app_error", "GIMP refused the action: %s" % text.strip()[:200], effect="unknown")
    try:
        val = parse_scheme(text)
    except ValueError:
        raise OpError("app_error", "GIMP's reply could not be read: %r" % text[:120])
    if isinstance(val, list) and val[:1] == ["CUW-ERROR"]:
        raise OpError("app_error", "GIMP could not do that", effect="unknown")
    return val


# == targets
IMAGES_EXPR = ("(map (lambda (i) (list i (car (gimp-image-get-name i)) "
               "(catch \"\" (car (gimp-image-get-filename i))) (car (gimp-image-width i)) (car (gimp-image-height i)) "
               "(car (gimp-image-is-dirty i)) (car (gimp-image-get-active-layer i)) (car (gimp-image-base-type i)))) "
               "(vector->list (cadr (gimp-image-list))))")


def images():
    rows = run(IMAGES_EXPR)
    out = []
    for r in rows or []:
        if not isinstance(r, list) or len(r) < 7:
            continue
        row = {"id": r[0], "name": r[1], "filename": r[2] or "", "width": r[3], "height": r[4],
               "dirty": bool(r[5]), "active_layer": r[6]}
        if len(r) > 7 and isinstance(r[7], int) and 0 <= r[7] < len(MODES):
            row["mode"] = MODES[r[7]]
        out.append(row)
    return out


def display_name(img):
    """What GIMP shows for an image: the file name, else its title name without brackets."""
    if img.get("filename"):
        return os.path.basename(img["filename"])
    n = re.sub(r"\s*\((imported|exported|overwritten)\)", "", img.get("name", "")).strip()
    return n.strip("[]") or "Untitled"


def _image_keys(img):
    keys = set()
    fn = img.get("filename") or ""
    if fn:
        b = os.path.basename(fn)
        keys.update({b.lower(), os.path.splitext(b)[0].lower(), fn.lower()})
    n = re.sub(r"\s*\((imported|exported|overwritten)\)", "", img.get("name", "")).strip()
    n = n.strip("[]").strip()
    if n:
        keys.update({n.lower(), os.path.splitext(n)[0].lower()})
    return keys


def find_image(imgs, name):
    if not imgs:
        raise OpError("not_found", "no image is open in GIMP")
    if name is None or (isinstance(name, str) and not name.strip()):
        if len(imgs) == 1:
            return imgs[0]
        raise OpError("ambiguous", "more than one image is open in GIMP; name the image")
    if not isinstance(name, str):
        raise OpError("bad_argument", "image is the file name GIMP shows, for example thumb_raw.png")
    want = name.strip().lower()
    hits = [i for i in imgs if want in _image_keys(i)]
    if not hits:
        raise OpError("not_found", "no open image named %r in GIMP" % name)
    if len(hits) > 1:
        raise OpError("ambiguous", "more than one open image is named %r" % name)
    return hits[0]


LAYERS_EXPR = ("(map (lambda (l) (list l (car (gimp-item-get-name l)) (car (gimp-drawable-width l)) "
               "(car (gimp-drawable-height l)) (car (gimp-drawable-offsets l)) (cadr (gimp-drawable-offsets l)) "
               "(car (gimp-item-get-visible l)) (car (gimp-item-is-text-layer l)) "
               "(if (= (car (gimp-item-is-text-layer l)) TRUE) (car (gimp-text-layer-get-text l)) \"\") "
               "(car (gimp-layer-get-opacity l)) (car (gimp-drawable-has-alpha l)))) "
               "(vector->list (cadr (gimp-image-get-layers %d))))")


def layers(img_id):
    rows = run(LAYERS_EXPR % int(img_id))
    out = []
    for r in rows or []:
        if isinstance(r, list) and len(r) >= 11:
            out.append({"id": r[0], "name": r[1], "width": r[2], "height": r[3], "x": r[4], "y": r[5],
                        "visible": bool(r[6]), "text_layer": bool(r[7]), "text": r[8] if r[7] else None,
                        "opacity": r[9], "alpha": bool(r[10])})
    return out


def find_layer(lays, name, active_id=None):
    if name is None or (isinstance(name, str) and not name.strip()):
        act = [l for l in lays if l["id"] == active_id]
        if act:
            return act[0]
        if len(lays) == 1:
            return lays[0]
        raise OpError("ambiguous", "name the layer as the Layers panel shows it")
    want = " ".join(str(name).split()).lower()
    hits = [l for l in lays if " ".join(l["name"].split()).lower() == want]
    if not hits:
        raise OpError("not_found", "no layer named %r in this image" % name)
    if len(hits) > 1:
        raise OpError("ambiguous", "more than one layer is named %r" % name)
    return hits[0]


def _int(a, key, lo=None, hi=None, required=True):
    v = a.get(key)
    if v is None:
        if required:
            raise OpError("bad_argument", "%s is required" % key)
        return None
    if isinstance(v, bool):
        raise OpError("bad_argument", "%s must be a number" % key)
    try:
        f = float(str(v).lower().replace("px", "").strip()) if isinstance(v, str) else float(v)
    except ValueError:
        raise OpError("bad_argument", "%s must be a number of pixels" % key)
    i = int(round(f))
    if lo is not None and i < lo or hi is not None and i > hi:
        raise OpError("bad_argument", "%s %s is out of range (%s to %s)" % (key, i, lo, hi))
    return i


def _num(a, key, lo, hi, required=False):
    v = a.get(key)
    if v is None:
        if required:
            raise OpError("bad_argument", "%s is required" % key)
        return None
    if isinstance(v, bool):
        raise OpError("bad_argument", "%s must be a number" % key)
    try:
        f = float(str(v).strip().rstrip("%")) if isinstance(v, str) else float(v)
    except ValueError:
        raise OpError("bad_argument", "%s must be a number" % key)
    if not lo <= f <= hi:
        raise OpError("bad_argument", "%s must be from %s to %s" % (key, _n(lo), _n(hi)))
    return f


def _n(v):
    return ("%.4f" % float(v)).rstrip("0").rstrip(".") or "0"


COLOR_NAMES = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0), "green": (0, 128, 0), "lime": (0, 255, 0),
    "blue": (0, 0, 255), "yellow": (255, 255, 0), "orange": (255, 165, 0), "purple": (128, 0, 128),
    "pink": (255, 192, 203), "gray": (128, 128, 128), "grey": (128, 128, 128), "light gray": (211, 211, 211),
    "dark gray": (64, 64, 64), "brown": (165, 42, 42), "navy": (0, 0, 128), "teal": (0, 128, 128),
    "cyan": (0, 255, 255), "magenta": (255, 0, 255), "gold": (255, 215, 0), "dark blue": (0, 0, 139),
    "light blue": (173, 216, 230), "dark green": (0, 100, 0), "dark red": (139, 0, 0), "maroon": (128, 0, 0),
    "olive": (128, 128, 0), "silver": (192, 192, 192), "beige": (245, 245, 220), "coral": (255, 127, 80),
    "crimson": (220, 20, 60), "indigo": (75, 0, 130), "violet": (238, 130, 238), "sky blue": (135, 206, 235)}


def parse_color(v, key="color"):
    """'#RRGGBB', 'RRGGBB', '#RGB', 'rgb(r, g, b)' or a common colour name -> (r, g, b)."""
    if not isinstance(v, str) or not v.strip():
        raise OpError("bad_argument", "%s is a colour: #RRGGBB or a name such as white" % key)
    s = " ".join(v.strip().lower().replace("-", " ").replace("_", " ").split())
    if s in COLOR_NAMES:
        return COLOR_NAMES[s]
    m = re.match(r"^#?([0-9a-f]{6})$", s)
    if m:
        h = m.group(1)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = re.match(r"^#([0-9a-f]{3})$", s)
    if m:
        h = m.group(1)
        return tuple(int(c * 2, 16) for c in h)
    m = re.match(r"^rgb\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$", s)
    if m:
        rgb = tuple(int(x) for x in m.groups())
        if all(0 <= c <= 255 for c in rgb):
            return rgb
    raise OpError("bad_argument", "%s %r is not a colour; use #RRGGBB or a name such as white" % (key, v))


def scm_color(rgb):
    return "'(%d %d %d)" % tuple(rgb)


def hexcolor(rgb):
    return "#%02X%02X%02X" % tuple(rgb)


def _rid(*parts):
    import hashlib
    h = hashlib.sha1(("|".join(str(p) for p in parts) + "|%f" % time.time()).encode("utf-8")).hexdigest()
    return "gimp-" + h[:6]


def _begin():
    del _LOG[:]


def _done(summary, extra=None):
    out = {"summary": summary, "id": _rid(summary)}
    if extra:
        out.update(extra)
    out["_detail"] = {"scriptfu": list(_LOG)}
    return out


def _target(a, key="image"):
    imgs = images()
    return find_image(imgs, a.get(key))


def _grouped(img_id, body):
    """body inside one undo group, then a display flush."""
    i = int(img_id)
    return ("(begin (gimp-image-undo-group-start %d) (let ((cuw-x (catch (list \"CUW-ERROR\") %s))) "
            "(gimp-image-undo-group-end %d) (gimp-displays-flush) cuw-x))" % (i, body, i))


def _check(val):
    if isinstance(val, list) and val[:1] == ["CUW-ERROR"]:
        raise OpError("app_error", "GIMP could not do that", effect="unknown")
    return val


# == tool ops
@_op("gimp.open_image", "mutating", args=["path"])
def open_image(a, ctx):
    """Open an image file in GIMP in a new image window (File > Open)."""
    _begin()
    path = a["path"]
    if not isinstance(path, str) or not path.strip():
        raise OpError("bad_argument", "path is the image file's full path")
    path = os.path.expanduser(path.strip())
    if not os.path.isabs(path):
        raise OpError("bad_argument", "path must be a full path, for example /home/user/Studio/thumb_raw.png")
    if not os.path.isfile(path):
        raise OpError("not_found", "there is no file %s" % path)
    if not path.lower().endswith(IMAGE_IN):
        raise OpError("bad_argument", "%s is not an image file GIMP opens" % os.path.basename(path))
    if not LINK.up() and not gimp_running():
        _launch_gimp(path)
        return _done("Opened %s in GIMP." % os.path.basename(path))
    imgs = images()
    if any(os.path.abspath(i["filename"]) == os.path.abspath(path) for i in imgs if i["filename"]):
        return _done("%s is already open in GIMP." % os.path.basename(path))
    val = run("(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE %s %s))) (d (car (gimp-display-new img)))) "
              "(gimp-displays-flush) (list img d))" % (sq(path), sq(path)), timeout=_budget(ctx))
    _check(val)
    return _done("Opened %s in GIMP." % os.path.basename(path))


# The window title also shows the image's full path (%F): GIMP never shows a file's folder, and agents exported to the
# wrong one (gimp_t3). config/apps.yaml's launch line writes the same gimprc line; image_shown reads the
# "-<id>.<view> (" part, which stays.
TITLE_FORMAT = '(image-title-format "%D*%f-%p.%i (%t, %L) %wx%h, %F")'


def _ensure_title_format():
    path = os.path.expanduser("~/.config/GIMP/2.10/gimprc")
    try:
        with open(path, encoding="utf-8") as f:
            if any(ln.startswith("(image-title-format") for ln in f):
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(TITLE_FORMAT + "\n")


def _launch_gimp(path):
    """GIMP is not running: start it with the file and its Script-Fu server, then wait for the server."""
    _ensure_title_format()
    env = _session_env()
    with open(os.devnull, "rb") as dn, open(SERVER_LOG + ".launch", "ab") as log:
        subprocess.Popen(["gimp", path, "-b", SERVER_CMD % (HOST, PORT, SERVER_LOG)], stdin=dn, stdout=log,
                         stderr=log, close_fds=True, start_new_session=True, env=env)
    deadline = time.time() + 60.0
    while time.time() < deadline:
        if LINK.up():
            return
        time.sleep(0.5)
    raise OpError("timeout", "GIMP did not start within 60 s", effect="unknown")


@_op("gimp.scale_image", "mutating", optional=["image", "width", "height", "layer"])
def scale_image(a, ctx):
    """Scale the whole image (Image > Scale Image) or one layer (Layer > Scale Layer); one side keeps the ratio."""
    _begin()
    img = _target(a)
    w = _int(a, "width", 1, MAX_PIXELS, required=False)
    h = _int(a, "height", 1, MAX_PIXELS, required=False)
    if w is None and h is None:
        raise OpError("bad_argument", "give the new width, the new height, or both, in pixels")
    if a.get("layer") is not None:
        lays = layers(img["id"])
        lay = find_layer(lays, a.get("layer"), img["active_layer"])
        cw, ch = lay["width"], lay["height"]
        w = w if w is not None else max(1, int(round(cw * h / float(ch))))
        h = h if h is not None else max(1, int(round(ch * w / float(cw))))
        _check(run(_grouped(img["id"], "(gimp-layer-scale %d %d %d TRUE)" % (lay["id"], w, h)),
                   timeout=_budget(ctx)))
        return _done("Scaled layer %s of %s to %d x %d pixels." % (lay["name"], display_name(img), w, h))
    cw, ch = img["width"], img["height"]
    w = w if w is not None else max(1, int(round(cw * h / float(ch))))
    h = h if h is not None else max(1, int(round(ch * w / float(cw))))
    _check(run(_grouped(img["id"], "(gimp-image-scale %d %d %d)" % (img["id"], w, h)), timeout=_budget(ctx)))
    return _done("Scaled %s to %d x %d pixels." % (display_name(img), w, h))


@_op("gimp.crop_image", "mutating", args=["x", "y", "width", "height"], optional=["image"])
def crop_image(a, ctx):
    """Crop the image to a box (Image > Crop to Selection with that box): x, y is the box's top-left corner."""
    _begin()
    img = _target(a)
    x = _int(a, "x", 0, MAX_PIXELS)
    y = _int(a, "y", 0, MAX_PIXELS)
    w = _int(a, "width", 1, MAX_PIXELS)
    h = _int(a, "height", 1, MAX_PIXELS)
    if x + w > img["width"] or y + h > img["height"]:
        raise OpError("bad_argument", "the box %d,%d %dx%d goes past the image's edge (%d x %d)" % (
            x, y, w, h, img["width"], img["height"]))
    _check(run(_grouped(img["id"], "(gimp-image-crop %d %d %d %d %d)" % (img["id"], w, h, x, y)),
               timeout=_budget(ctx)))
    return _done("Cropped %s to %d x %d pixels from %d,%d." % (display_name(img), w, h, x, y))


@_op("gimp.add_text_layer", "mutating", args=["text", "x", "y"], optional=["image", "size", "color", "font"])
def add_text_layer(a, ctx):
    """Add a text layer (the Text tool): its top-left corner at x, y, size in pixels, a colour and a font."""
    _begin()
    img = _target(a)
    text = a.get("text")
    if not isinstance(text, str) or not text.strip():
        raise OpError("bad_argument", "text is the words to write")
    if len(text) > 2000:
        raise OpError("too_large", "the text is longer than 2000 characters")
    x = _int(a, "x", -MAX_PIXELS, MAX_PIXELS)
    y = _int(a, "y", -MAX_PIXELS, MAX_PIXELS)
    size = _num(a, "size", 1, 2000) or 64.0
    rgb = parse_color(a["color"]) if a.get("color") is not None else (255, 255, 255)
    font = a.get("font") or "Sans-serif Bold"
    if not isinstance(font, str):
        raise OpError("bad_argument", "font is a font name, for example Sans-serif Bold")
    body = ("(let* ((l (car (gimp-text-layer-new %d %s %s %s UNIT-PIXEL)))) "
            "(gimp-image-insert-layer %d l 0 0) (gimp-layer-set-offsets l %d %d) "
            "(gimp-text-layer-set-color l %s) l)" % (
                img["id"], sq(text), sq(font), _n(size), img["id"], x, y, scm_color(rgb)))
    _check(run(_grouped(img["id"], body), timeout=_budget(ctx)))
    short = text if len(text) <= 40 else text[:37] + "..."
    return _done("Added a text layer %r to %s at %d,%d (%s px, %s)." % (short, display_name(img), x, y, _n(size),
                                                                      hexcolor(rgb)))


@_op("gimp.adjust_colors", "mutating", optional=["image", "layer", "brightness", "contrast", "saturation",
                                                   "levels_black", "levels_white", "levels_gamma"])
def adjust_colors(a, ctx):
    """Colors > Brightness-Contrast, Hue-Saturation (saturation) and Levels (input black, white, gamma)."""
    _begin()
    img = _target(a)
    b = _num(a, "brightness", -127, 127)
    c = _num(a, "contrast", -127, 127)
    s = _num(a, "saturation", -100, 100)
    lb = _num(a, "levels_black", 0, 255)
    lw = _num(a, "levels_white", 0, 255)
    lg = _num(a, "levels_gamma", 0.1, 10)
    if all(v is None for v in (b, c, s, lb, lw, lg)):
        raise OpError("bad_argument", "give at least one of brightness, contrast, saturation or a levels value")
    lays = layers(img["id"])
    lay = find_layer(lays, a.get("layer"), img["active_layer"])
    if lay["text_layer"]:
        raise OpError("bad_argument", "layer %s is a text layer; colour adjustments work on picture layers" %
                      lay["name"])
    parts, did = [], []
    if lb is not None or lw is not None or lg is not None:
        lo = 0.0 if lb is None else lb
        hi = 255.0 if lw is None else lw
        if hi <= lo:
            raise OpError("bad_argument", "levels_white must be above levels_black")
        parts.append("(gimp-drawable-levels %d HISTOGRAM-VALUE %s %s TRUE %s 0 1 TRUE)" % (
            lay["id"], _n(lo / 255.0), _n(hi / 255.0), _n(1.0 if lg is None else lg)))
        did.append("levels %s to %s, gamma %s" % (_n(lo), _n(hi), _n(1.0 if lg is None else lg)))
    if b is not None or c is not None:
        parts.append("(gimp-drawable-brightness-contrast %d %s %s)" % (
            lay["id"], _n((b or 0.0) / 127.0), _n((c or 0.0) / 127.0)))
        if b is not None:
            did.append("brightness %+d" % int(round(b)))
        if c is not None:
            did.append("contrast %+d" % int(round(c)))
    if s is not None:
        parts.append("(gimp-drawable-hue-saturation %d HUE-RANGE-ALL 0 0 %s 0)" % (lay["id"], _n(s)))
        did.append("saturation %+d" % int(round(s)))
    _check(run(_grouped(img["id"], "(begin %s #t)" % " ".join(parts)), timeout=_budget(ctx)))
    where = display_name(img) if len(lays) == 1 else "layer %s of %s" % (lay["name"], display_name(img))
    return _done("Adjusted %s: %s." % (where, ", ".join(did)))


@_op("gimp.edit_layer", "mutating", args=["action"], optional=["image", "layer", "x", "y", "color"])
def edit_layer(a, ctx):
    """Flip, rotate, move, center or fill a layer, or make one of its colours see-through (Colors > Color to Alpha);
 flip or rotate the whole image when no layer is named; or add a new layer (Layer > New Layer) named `layer`,
 the image's size, see-through or filled with `color`, above the active layer."""
    _begin()
    action = str(a.get("action", "")).strip().lower().replace(" ", "_").replace("-", "_")
    if action not in LAYER_ACTIONS:
        raise OpError("bad_argument", "action must be one of %s" % ", ".join(LAYER_ACTIONS))
    img = _target(a)
    named = a.get("layer") is not None and str(a.get("layer")).strip() != ""
    if action.startswith(("flip", "rotate")) and not named:
        if action.startswith("flip"):
            body = "(gimp-image-flip %d %s)" % (img["id"], "ORIENTATION-HORIZONTAL" if action.endswith(
                "horizontal") else "ORIENTATION-VERTICAL")
        else:
            body = "(gimp-image-rotate %d ROTATE-%s)" % (img["id"], action.split("_")[1])
        _check(run(_grouped(img["id"], body), timeout=_budget(ctx)))
        if action.startswith("flip"):
            return _done("Flipped %s %s." % (display_name(img), "horizontally" if action.endswith("horizontal")
                                              else "vertically"))
        return _done("Rotated %s by %s degrees." % (display_name(img), action.split("_")[1]))
    lays = layers(img["id"])
    if action == "new":
        return _new_layer(a, ctx, img, lays, named)
    lay = find_layer(lays, a.get("layer"), img["active_layer"])
    L = lay["id"]
    if action.startswith("flip"):
        body = "(gimp-item-transform-flip-simple %d %s TRUE 0)" % (L, "ORIENTATION-HORIZONTAL" if action.endswith(
            "horizontal") else "ORIENTATION-VERTICAL")
        did = "Flipped layer %s %s" % (lay["name"], "horizontally" if action.endswith("horizontal") else "vertically")
    elif action.startswith("rotate"):
        body = "(gimp-item-transform-rotate-simple %d ROTATE-%s TRUE 0 0)" % (L, action.split("_")[1])
        did = "Rotated layer %s by %s degrees" % (lay["name"], action.split("_")[1])
    elif action == "move":
        x = _int(a, "x", -MAX_PIXELS, MAX_PIXELS, required=False)
        y = _int(a, "y", -MAX_PIXELS, MAX_PIXELS, required=False)
        if x is None and y is None:
            raise OpError("bad_argument", "move needs x, y or both")
        body = "(gimp-layer-set-offsets %d %d %d)" % (L, lay["x"] if x is None else x, lay["y"] if y is None else y)
        if x is not None and y is not None:
            did = "Moved layer %s so its top-left corner is at %d,%d" % (lay["name"], x, y)
        elif x is not None:
            did = "Moved layer %s so its left edge is at x %d" % (lay["name"], x)
        else:
            did = "Moved layer %s so its top edge is at y %d" % (lay["name"], y)
    elif action == "center":
        x = int(round((img["width"] - lay["width"]) / 2.0))
        y = int(round((img["height"] - lay["height"]) / 2.0))
        body = "(gimp-layer-set-offsets %d %d %d)" % (L, x, y)
        did = "Centered layer %s in %s" % (lay["name"], display_name(img))
    elif action == "color_to_alpha":
        rgb = parse_color(a.get("color"))
        if lay["text_layer"]:
            raise OpError("bad_argument", "layer %s is a text layer; Color to Alpha works on picture layers" %
                          lay["name"])
        body = ("(begin (if (= (car (gimp-drawable-has-alpha %d)) FALSE) (gimp-layer-add-alpha %d)) "
                "(plug-in-colortoalpha RUN-NONINTERACTIVE %d %d %s) #t)" % (L, L, img["id"], L, scm_color(rgb)))
        where = display_name(img) if len(lays) == 1 else "layer %s of %s" % (lay["name"], display_name(img))
        did = "Made %s see-through in %s" % (hexcolor(rgb), where)
    else:  # fill
        rgb = parse_color(a.get("color"))
        if lay["text_layer"]:
            body = "(gimp-text-layer-set-color %d %s)" % (L, scm_color(rgb))
            did = "Set the colour of text layer %s to %s" % (lay["name"], hexcolor(rgb))
        else:
            body = ("(let ((lk (car (gimp-layer-get-lock-alpha %d)))) (gimp-context-push) "
                    "(gimp-context-set-foreground %s) (if (= (car (gimp-drawable-has-alpha %d)) TRUE) "
                    "(gimp-layer-set-lock-alpha %d TRUE)) (gimp-drawable-edit-fill %d FILL-FOREGROUND) "
                    "(if (= (car (gimp-drawable-has-alpha %d)) TRUE) (gimp-layer-set-lock-alpha %d lk)) "
                    "(gimp-context-pop) #t)" % (L, scm_color(rgb), L, L, L, L, L))
            did = "Filled layer %s with %s (its transparent parts kept)" % (lay["name"], hexcolor(rgb))
    _check(run(_grouped(img["id"], body), timeout=_budget(ctx)))
    return _done(did + ".")


def _new_layer(a, ctx, img, lays, named):
    """Layer > New Layer: a layer of the image's size named `layer`, above the active one, see-through (Fill with:
 Transparency) or filled with `color`; it becomes the active layer, as GIMP's dialog leaves it."""
    if not named:
        raise OpError("bad_argument", "for new, layer is the new layer's name, for example Square")
    name = " ".join(str(a.get("layer")).split())
    if len(name) > 100:
        raise OpError("bad_argument", "the layer name is too long")
    if any(" ".join(l["name"].split()).lower() == name.lower() for l in lays):
        raise OpError("bad_argument", "a layer named %r is already in this image" % name)
    for k in ("x", "y"):
        if a.get(k) is not None:
            raise OpError("bad_argument", "%s is for move; a new layer covers the whole image" % k)
    col = a.get("color")
    rgb = parse_color(col) if col is not None and str(col).strip() else None
    fill = ("(gimp-context-push) (gimp-context-set-foreground %s) (gimp-drawable-fill l FILL-FOREGROUND) "
            "(gimp-context-pop)" % scm_color(rgb)) if rgb is not None else "(gimp-drawable-fill l FILL-TRANSPARENT)"
    i = int(img["id"])
    body = ("(let* ((l (car (gimp-layer-new %d %d %d (+ 1 (* 2 (car (gimp-image-base-type %d)))) %s 100 "
            "LAYER-MODE-NORMAL)))) (gimp-image-insert-layer %d l 0 -1) %s (gimp-image-set-active-layer %d l) #t)" % (
                i, int(img["width"]), int(img["height"]), i, sq(name), i, fill, i))
    _check(run(_grouped(i, body), timeout=_budget(ctx)))
    how = "filled with %s" % hexcolor(rgb) if rgb is not None else "see-through"
    return _done("Added a new layer %s to %s (%s)." % (name, display_name(img), how))


@_op("gimp.convert_mode", "mutating", args=["mode"], optional=["image", "colors"])
def convert_mode(a, ctx):
    """Image > Mode: RGB, Grayscale, or Indexed with an optimum palette of at most `colors` colours (default 255,
 as GIMP's Indexed Color Conversion window), no dithering."""
    _begin()
    mode = str(a.get("mode", "")).strip().lower().replace(" ", "_").replace("-", "_")
    mode = {"gray": "grayscale", "greyscale": "grayscale", "grey": "grayscale", "palette": "indexed",
            "palette_based": "indexed", "rgb_color": "rgb"}.get(mode, mode)
    if mode not in MODES:
        raise OpError("bad_argument", "mode must be one of %s" % ", ".join(MODES))
    img = _target(a)
    n = _int(a, "colors", 2, MAX_COLORS, required=False)
    if n is not None and mode != "indexed":
        raise OpError("bad_argument", "colors is for the indexed mode only")
    if img.get("mode") == mode:
        return _done("%s is already in %s mode; nothing changed." % (display_name(img), _MODE_TEXT[mode]))
    if mode == "indexed":
        n = 255 if n is None else n
        # (image dither-type palette-type num-cols alpha-dither remove-unused palette): no dither, an optimum palette
        body = "(gimp-image-convert-indexed %d 0 0 %d FALSE TRUE \"\")" % (img["id"], n)
    elif mode == "grayscale":
        body = "(gimp-image-convert-grayscale %d)" % img["id"]
    else:
        body = "(gimp-image-convert-rgb %d)" % img["id"]
    _check(run(_grouped(img["id"], "(begin %s #t)" % body), timeout=_budget(ctx)))
    extra = " with at most %d colours" % n if mode == "indexed" else ""
    return _done("Converted %s to %s mode%s." % (display_name(img), _MODE_TEXT[mode], extra))


_MODE_TEXT = {"rgb": "RGB", "grayscale": "Grayscale", "indexed": "Indexed"}


@_op("gimp.export_image", "mutating", args=["path"], optional=["image", "width", "height", "quality"])
def export_image(a, ctx):
    """File > Export As (format from the extension, optionally scaled and with a JPEG quality), or .xcf to save."""
    _begin()
    img = _target(a)
    path = a["path"]
    if not isinstance(path, str) or not path.strip():
        raise OpError("bad_argument", "path is the full path of the file to write")
    path = os.path.expanduser(path.strip())
    if not os.path.isabs(path):
        raise OpError("bad_argument", "path must be a full path, for example /home/user/Studio/thumb.png")
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        raise OpError("not_found", "there is no folder %s" % folder)
    if not os.access(folder, os.W_OK):
        raise OpError("app_error", "the folder %s is not writable" % folder)
    low = path.lower()
    if not low.endswith(IMAGE_OUT):
        raise OpError("bad_argument", "the file must end in one of %s" % ", ".join(IMAGE_OUT))
    w = _int(a, "width", 1, MAX_PIXELS, required=False)
    h = _int(a, "height", 1, MAX_PIXELS, required=False)
    q = _num(a, "quality", 1, 100)
    if low.endswith(".xcf"):
        if w is not None or h is not None:
            raise OpError("bad_argument", "an .xcf keeps the image as it is; scale it first")
        # as File > Save As: the image now belongs to the .xcf (title and filename) and is clean
        _check(run("(begin (gimp-xcf-save RUN-NONINTERACTIVE %d (car (gimp-image-get-active-drawable %d)) %s %s) "
                   "(gimp-image-set-filename %d %s) (gimp-image-clean-all %d) (gimp-displays-flush) #t)" % (
                       img["id"], img["id"], sq(path), sq(path), img["id"], sq(path), img["id"]),
                   timeout=_budget(ctx)))
        if not os.path.isfile(path):
            raise OpError("app_error", "GIMP did not write %s" % path, effect="unknown")
        return _done("Saved %s as %s." % (display_name(img), path))
    if w is not None or h is not None:
        cw, ch = img["width"], img["height"]
        w = w if w is not None else max(1, int(round(cw * h / float(ch))))
        h = h if h is not None else max(1, int(round(ch * w / float(cw))))
    flatten = low.endswith(NO_ALPHA)
    if low.endswith((".jpg", ".jpeg")):
        qq = (q if q is not None else 90.0) / 100.0
        save = ("(file-jpeg-save RUN-NONINTERACTIVE dup lay %s %s %s 0 1 0 \"\" 2 1 0 2)" % (sq(path), sq(path),
                                                                                           _n(qq)))
    elif low.endswith(".png"):
        save = "(file-png-save-defaults RUN-NONINTERACTIVE dup lay %s %s)" % (sq(path), sq(path))
    else:
        save = "(gimp-file-save RUN-NONINTERACTIVE dup lay %s %s)" % (sq(path), sq(path))
    mtime = os.path.getmtime(path) if os.path.exists(path) else None
    body = ("(let* ((dup (car (gimp-image-duplicate %d))) (lay (car (%s)))) %s %s (gimp-image-delete dup) #t)" % (
        img["id"], "gimp-image-flatten dup" if flatten else "gimp-image-merge-visible-layers dup CLIP-TO-IMAGE",
        ("(gimp-image-scale dup %d %d) (set! lay (car (gimp-image-get-active-drawable dup)))" % (w, h))
        if w is not None else "", save))
    _check(run(body, timeout=_budget(ctx)))
    if not os.path.isfile(path) or (mtime is not None and os.path.getmtime(path) == mtime):
        raise OpError("app_error", "GIMP did not write %s" % path, effect="unknown")
    size = " at %d x %d" % (w, h) if w is not None else ""
    qual = " (quality %d)" % int(round(q)) if (q is not None and low.endswith((".jpg", ".jpeg"))) else ""
    return _done("Exported %s to %s%s%s." % (display_name(img), path, size, qual))


@_op("gimp.properties", "read", optional=["image"])
def properties(a, ctx):
    """Image > Image Properties: each open image's file (its full path), size, colour mode, layers and unsaved
 changes; one image when `image` is given. Reads only (gimp_t3: the title hides an imported file's
 extension, and an agent took the file name for a folder)."""
    _begin()
    imgs = [_target(a)] if a.get("image") is not None else images()
    if not imgs:
        return _done("No image is open in GIMP.")
    rows = []
    for img in imgs:
        fn = img.get("filename") or ""
        where = ("file %s, in the folder %s" % (fn, os.path.dirname(fn))) if fn else "not saved to a file yet"
        n = len(layers(img["id"]))
        rows.append("%s: %s; %dx%d pixels; %s; %d layer%s; %s" % (
            display_name(img), where, img["width"], img["height"], img.get("mode", "unknown mode").upper()
            if img.get("mode") == "rgb" else img.get("mode", "unknown mode"), n, "" if n == 1 else "s",
            "unsaved changes" if img.get("dirty") else "no unsaved changes"))
    return _done("Image properties. " + " | ".join(rows) + ".")


@_op("gimp.undo", "mutating", optional=["image"])  # an agent tool (a bad crop could not be taken back)
def undo(a, ctx):
    """Edit > Undo in the image's own GIMP window (one GIMP tool call is one undo step). GIMP 2.10 has no undo
 procedure, so this is Ctrl+Z: pressed only while the window showing this image is in front (raised and checked
 right before the key, refused with nothing pressed otherwise); the window in front before gets the front back."""
    _begin()
    img = _target(a)
    win = _gimp_window(img)
    if win is None:
        raise OpError("unavailable", "the GIMP window is not on screen")
    if not image_shown(img, win["title"]):
        raise OpError("unavailable", "%s is not the image GIMP's window shows, so Undo would reach another image" %
                      display_name(img), effect="none")
    d = _desk()
    prev = d.bring_to_front(win["id"], "GIMP's window")
    try:
        d.press_in(win["id"], "ctrl+z", "GIMP's window")
        time.sleep(0.3)
    finally:
        back = d.give_front_back(prev, win["id"])
    out = _done("Undid the last change to %s." % display_name(img))
    out["_detail"]["front_given_back"] = back
    return out


# == screen helpers (one implementation with audacity.py's: core's wmctrl parser, keys only into the front window)
def _desk():
    """shared desktop helpers (audacity.py: window list, window in front, keys, give the front back)."""
    if __package__:
        from . import audacity as d
    else:
        import audacity as d
    return d


def _wm_windows():
    return _desk()._wm_windows()


def _gimp_window(img=None):
    """The GIMP image window (single-window mode: the main window; its title names the image shown)."""
    wins = [w for w in _wm_windows() if "gimp" in w["wm_class"].lower() and "GIMP" in w["title"]]
    if img is not None:
        mine = [w for w in wins if image_shown(img, w["title"])]
        if mine:
            return mine[0]
    big = sorted(wins, key=lambda w: -(w["rect"][2] - w["rect"][0]) * (w["rect"][3] - w["rect"][1]))
    return big[0] if big else None


_TITLE_ID = re.compile(r"-(\d+)\.\d+ \(")


def image_shown(img, title):
    """True when GIMP's window title is that of this image's display: GIMP's default title has
 "<name>-<image id>.<view> (<mode>...)", for example "*logo.png-4.0 (RGB color 8-bit...) 600x400 - GIMP"."""
    m = _TITLE_ID.search(title or "")
    return bool(m) and int(m.group(1)) == int(img["id"])


def _abs_geometry(wid):
    try:
        p = subprocess.run(["xwininfo", "-id", "0x%08x" % wid], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    vals = {}
    for k, pat in (("x", r"Absolute upper-left X:\s*(-?\d+)"), ("y", r"Absolute upper-left Y:\s*(-?\d+)"),
                   ("w", r"Width:\s*(\d+)"), ("h", r"Height:\s*(\d+)")):
        m = re.search(pat, p.stdout)
        if not m:
            return None
        vals[k] = int(m.group(1))
    return [vals["x"], vals["y"], vals["x"] + vals["w"], vals["y"] + vals["h"]]


def find_boundary(pixels, width, height):
    """The active layer's dashed boundary (pure yellow and black dashes) in an RGB pixel grid -> (x0, y0, x1, y1)
 or None. pixels: a function (x, y) -> (r, g, b), or a numpy array of shape (height, width, 3)."""
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None and hasattr(pixels, "shape"):
        arr = pixels
        yel = (arr[:, :, 0] >= 250) & (arr[:, :, 1] >= 250) & (arr[:, :, 2] <= 5)
        ys, xs = np.nonzero(yel)
        if len(xs) < 8:
            return None
        x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
        edges = [yel[y0, x0:x1 + 1].mean(), yel[y1, x0:x1 + 1].mean(), yel[y0:y1 + 1, x0].mean(),
                 yel[y0:y1 + 1, x1].mean()]
    else:
        get = pixels
        xs, ys = [], []
        for y in range(height):
            for x in range(width):
                r, g, b = get(x, y)[:3]
                if r >= 250 and g >= 250 and b <= 5:
                    xs.append(x)
                    ys.append(y)
        if len(xs) < 8:
            return None
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        pts = set(zip(xs, ys))
        edges = [sum((x, y0) in pts for x in range(x0, x1 + 1)) / float(x1 - x0 + 1),
                 sum((x, y1) in pts for x in range(x0, x1 + 1)) / float(x1 - x0 + 1),
                 sum((x0, y) in pts for y in range(y0, y1 + 1)) / float(y1 - y0 + 1),
                 sum((x1, y) in pts for y in range(y0, y1 + 1)) / float(y1 - y0 + 1)]
    if x1 - x0 < 4 or y1 - y0 < 4 or min(edges) < 0.25:
        return None
    return x0, y0, x1, y1


def image_to_screen(box, lay, ix, iy):
    """Map an image pixel to the screen from the layer boundary box (x0, y0, x1, y1 inclusive) of layer lay."""
    x0, y0, x1, y1 = box
    zx = (x1 - x0 + 1) / float(lay["width"])
    zy = (y1 - y0 + 1) / float(lay["height"])
    return x0 + (ix - lay["x"]) * zx, y0 + (iy - lay["y"]) * zy, zx, zy


@_op("gimp.locate", "read", args=["anchor"], internal=True)
def locate(a, ctx):
    """An image point, box or layer -> its screen rectangle [x0, y0, x1, y1], from the active layer's boundary."""
    _begin()
    anchor = a["anchor"]
    if not isinstance(anchor, dict):
        raise OpError("bad_argument", "anchor is {x, y}, {box: [x, y, w, h]}, {layer} or {image}")
    img = find_image(images(), anchor.get("image"))
    lays = layers(img["id"])
    act = next((l for l in lays if l["id"] == img["active_layer"]), None)
    if act is None:
        raise OpError("unavailable", "the image has no active layer to measure the view by")
    win = _gimp_window(img)
    if win is None:
        raise OpError("unavailable", "the GIMP window is not on screen")
    if not image_shown(img, win["title"]):
        raise OpError("unavailable", "%s is not the image GIMP's window shows" % display_name(img))
    geo = _abs_geometry(win["id"]) or win["rect"]
    try:
        from PIL import ImageGrab
    except ImportError:
        raise OpError("unavailable", "Pillow is not installed in the VM")
    shot = ImageGrab.grab(bbox=tuple(geo)).convert("RGB")
    try:
        import numpy as np
        px = np.asarray(shot).astype("int16")
        box = find_boundary(px, shot.size[0], shot.size[1])
    except ImportError:
        load = shot.load()
        box = find_boundary(lambda x, y: load[x, y], shot.size[0], shot.size[1])
    if box is None:
        raise OpError("unavailable", "the image is not fully in view in GIMP (its layer boundary is not visible)")
    box = (box[0] + geo[0], box[1] + geo[1], box[2] + geo[0], box[3] + geo[1])
    if "box" in anchor:
        b = anchor["box"]
        if not (isinstance(b, (list, tuple)) and len(b) == 4):
            raise OpError("bad_argument", "box is [x, y, width, height] in image pixels")
        ix0, iy0, ix1, iy1 = float(b[0]), float(b[1]), float(b[0]) + float(b[2]), float(b[1]) + float(b[3])
    elif "layer" in anchor:
        lay = find_layer(lays, anchor["layer"])
        ix0, iy0, ix1, iy1 = lay["x"], lay["y"], lay["x"] + lay["width"], lay["y"] + lay["height"]
    elif "x" in anchor and "y" in anchor:
        ix0, iy0 = float(anchor["x"]), float(anchor["y"])
        ix1, iy1 = ix0, iy0
    else:
        ix0, iy0, ix1, iy1 = 0, 0, img["width"], img["height"]
    sx0, sy0, zx, zy = image_to_screen(box, act, ix0, iy0)
    sx1, sy1, _, _ = image_to_screen(box, act, ix1, iy1)
    if sx1 - sx0 < 6:
        sx0, sx1 = sx0 - 3, sx1 + 3
    if sy1 - sy0 < 6:
        sy0, sy1 = sy0 - 3, sy1 + 3
    rect = [int(round(sx0)), int(round(sy0)), int(round(sx1)), int(round(sy1))]
    visible = geo[0] <= rect[0] and rect[2] <= geo[2] and geo[1] <= rect[1] and rect[3] <= geo[3]
    return {"summary": "Located %s in %s." % ("a point" if ix0 == ix1 else "a box", display_name(img)),
            "rect": rect, "visible": visible, "zoom": round((zx + zy) / 2.0, 4),
            "_detail": {"boundary": list(box), "active_layer": act["name"], "window": geo}}


@_op("gimp.snapshot", "read", internal=True)
def snapshot(a, ctx):
    """GIMP's state for the checker and the state probe: images, their layers and text (never the agent)."""
    _begin()
    out = {"app": APP, "version": VERSION}
    try:
        imgs = images()
    except OpError as e:
        out.update(running=gimp_running(), reachable=False, error=e.message, summary="GIMP is not reachable.")
        return out
    out["running"] = True
    out["reachable"] = True
    for i in imgs:
        i["display_name"] = display_name(i)
        try:
            i["layers"] = layers(i["id"])
        except OpError as e:
            i["layers"] = {"error": e.message}
    out["images"] = imgs
    win = _gimp_window()
    out["window"] = win["title"] if win else None
    out["summary"] = "GIMP: %d images." % len(imgs)
    return out


def _budget(ctx):
    try:
        return max(1.0, ctx.budget_s() - 1.0) if ctx is not None else SF_TIMEOUT_S
    except Exception:
        return SF_TIMEOUT_S
