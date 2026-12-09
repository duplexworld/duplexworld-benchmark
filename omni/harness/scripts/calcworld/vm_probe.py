# host-side VM probes for a desktop-VM world (bring-up checks, apparatus facts, latency, the oracle on the real image).
"""Drive the OSWorld VM server from the host and measure the VM facts the desktop-VM harness relies on.

Run with OSWorld's own venv (SetupController and compare_table come from the unmodified clone):

 PYTHONPATH=third_party/OSWorld envs/osworld-calc/bin/python scripts/calcworld/vm_probe.py \
 --world calcworld --url http://127.0.0.1:15000 <command> [options]

``--world`` is a world name under the worlds folder ($DWO_WORLDS, else worlds/ next to the harness) or a world
folder (default: $DWO_WORLD, else calcworld). Everything is read from that world's folder: the seed table
(data/world/seeds.json), the seed's sidecar (data/scenarios/<scenario>/sidecar.json), the VM-side files
(src/vm/), the grader (scripts/probes/grade.py) and the notes (data/world/vm_notes.json).

Commands (each writes JSON evidence under <world>/experiments/world/vm_evidence/ and prints a one-line summary):
 endpoints probe every Flask route this server exposes
 setup run the seed's sidecar `config` through OSWorld's SetupController (README_VM Section 1)
 kit upload the world's VM probes into /home/user/.calcworld/probes (laid out as the probes expect)
 facts VM facts: LibreOffice, python3-uno, DISPLAY, bus, tools, screen, banners
 collect run vm/collect_vm_notes.py --where vm inside the VM (it runs probe_lo_behaviour.py)
 notify_probe run vm/probe_notify.py --where vm inside the VM (gdbus show and close, rects)
 notify_trials: 5 show and close trials observed through /screenshot (appear, persist, close)
 cursor: cursor sprite, template match in /screenshot at 10 commanded points
 pointer R-14 aim, pointer readback, get_view.pointer_cell, moved window plus real click
 pointer_lane: pointer_move through /execute (CalcActionCompiler argv shape) timing and landing
 geometry: cell_to_screen centre error against gridlines on 20 cells plus D1 and E1
 capture: /screenshot latency over N serial calls and a 2 fps run without gaps
 op_latency: per-op calc_ops latency through /run_python (plans of the world's pointer_test.py)
 safety through the server: VM file lock, SIGKILL mid-write then heal
 oracle on the real image: gold plan through /run_python, save, /file fetch, compare_table
 postconfig: the sidecar postconfig (activate, Ctrl+S) through SetupController, sha before and after
 reset_marker RV7 A-24 step 1 or 2: write a marker into the VM, or check it is gone after a reset
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import requests

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the harness
OSWORLD_ROOT = os.environ.get("CALC_OSWORLD_ROOT") or os.path.join(REPO, "third_party", "OSWorld")


def world_root(name_or_path: str) -> str:
    """A world folder by path, or by name in the worlds folder (this runs in OSWorld's venv: no tau2 import)."""
    p = os.path.abspath(os.path.expanduser(name_or_path))
    if os.path.isfile(os.path.join(p, "config", "world.yaml")):
        return p
    worlds = os.environ.get("DWO_WORLDS") or os.path.join(os.path.dirname(REPO), "worlds")
    p = os.path.join(os.path.abspath(os.path.expanduser(worlds)), name_or_path)
    if not os.path.isfile(os.path.join(p, "config", "world.yaml")):
        raise SystemExit("vm_probe: %r is not a world (no config/world.yaml)" % name_or_path)
    return p


def set_world(name_or_path: str) -> None:
    """Point every path of the probe at one world's folder."""
    global WORLD, SEEDS_PATH, SCENARIO_DATA, VM_SRC, GRADER, EVIDENCE, NOTES_PATH, LOCAL_NOTES
    WORLD = world_root(name_or_path)
    SEEDS_PATH = os.path.join(WORLD, "data", "world", "seeds.json")
    SCENARIO_DATA = os.path.join(WORLD, "data", "scenarios")
    VM_SRC = os.path.join(WORLD, "src", "vm")  # files that run inside the VM
    GRADER = os.path.join(WORLD, "scripts", "probes", "grade.py")
    EVIDENCE = os.path.join(WORLD, "experiments", "world", "vm_evidence")
    NOTES_PATH = os.path.join(WORLD, "data", "world", "vm_notes.json")
    LOCAL_NOTES = os.path.join(WORLD, "experiments", "world", "vm_local", "vm_notes.json")  # measured off the image


set_world(os.environ.get("DWO_WORLD") or "calcworld")

KIT_VM = "/home/user/.calcworld/probes"  # scratch copy of the world's probes inside the VM
VM_SIDE_HELPERS = ("cursor_sprite.py", "lo_window_probe.py")  # src/vm files that run inside the VM (the rest run on the host)
CALC_OPS_VM_DIR = "/home/user/.calcworld"  # where the sidecar deploys calc_ops.py and notify.py
TARGET = "Orders.xlsx"
VM_DOC = "/home/user/Orders.xlsx"
SHEET = "Orders"            # the seed's sheet and header cell for settle (_use_seed_target)
SETTLE_CELL = "E1"

# calc_pilot.yaml vm.timeouts: /execute argv is wrapped so the server side always exits first
EXECUTE_SERVER_KILL_S = 4.0


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def pct(xs: list[float], p: float) -> Optional[float]:
    """Nearest-rank percentile on a sorted copy (p in 0..1); None for an empty list."""
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, int(round(p * (len(s) - 1)))))]


def summarise_ms(xs: list[float]) -> dict:
    return {"n": len(xs), "p50_ms": round(pct(xs, 0.5), 1) if xs else None,
            "p90_ms": round(pct(xs, 0.9), 1) if xs else None, "p95_ms": round(pct(xs, 0.95), 1) if xs else None,
            "max_ms": round(max(xs), 1) if xs else None, "mean_ms": round(statistics.mean(xs), 1) if xs else None}


def calc_op_code(request: dict) -> str:
    """README_VM Section 1 step 3: the /run_python embedding of one calc_ops request."""
    return ("import sys; sys.path.insert(0,'%s'); import calc_ops; print(calc_ops.run(%r))"
            % (CALC_OPS_VM_DIR, json.dumps(request)))


def parse_calc_reply(http_json: Optional[dict]) -> dict:
    """Success is only the JSON ok of the single line in `output` (RV2 issue 4)."""
    if not isinstance(http_json, dict):
        return {"ok": False, "error": "transport: no JSON reply"}
    out = http_json.get("output") or ""
    lines = [ln for ln in out.strip().splitlines() if ln.strip().startswith("{")]
    if not lines:
        return {"ok": False, "error": "no JSON line in output (return_code %s): %s"
                % (http_json.get("return_code"), (http_json.get("error") or out)[-300:])}
    try:
        r = json.loads(lines[-1])
    except ValueError as e:
        return {"ok": False, "error": "bad JSON line: %s" % e}
    r["_return_code"] = http_json.get("return_code")
    return r


def pointer_move_argv(x: int, y: int, move_s: float) -> list[str]:
    """Same shape as CHANGES_TAUVOICE CalcActionCompiler.pointer_move_argv with backend pyautogui."""
    code = ("import pyautogui; pyautogui.PAUSE=0; pyautogui.FAILSAFE=False; "
            "pyautogui.moveTo(%d, %d, duration=%r, tween=pyautogui.linear)" % (x, y, float(move_s)))
    return ["timeout", "-k", "0.5", str(EXECUTE_SERVER_KILL_S), "/usr/bin/python3", "-c", code]


@dataclass
class VMClient:
    """Plain HTTP to the OSWorld VM server; never DesktopEnv.step (README Section 3.4)."""

    base_url: str
    timeout_s: float = 60.0
    session: requests.Session = field(default_factory=requests.Session)

    def get(self, path: str, timeout: Optional[float] = None) -> requests.Response:
        return self.session.get(self.base_url + path, timeout=timeout or self.timeout_s)

    def post_json(self, path: str, payload: dict, timeout: Optional[float] = None) -> requests.Response:
        return self.session.post(self.base_url + path, json=payload, timeout=timeout or self.timeout_s)

    def execute(self, command, shell: bool = False, timeout: float = 130.0) -> dict:
        r = self.post_json("/execute", {"command": command, "shell": shell}, timeout=timeout)
        try:
            d = r.json()
        except ValueError:
            d = {"status": "error", "message": r.text[:300]}
        d["_http"] = r.status_code
        return d

    def sh(self, script: str, timeout: float = 130.0) -> dict:
        return self.execute(["bash", "-c", script], timeout=timeout)

    def run_python(self, code: str, timeout: float = 35.0) -> dict:
        r = self.post_json("/run_python", {"code": code}, timeout=timeout)
        try:
            d = r.json()
        except ValueError:
            d = {"status": "error", "output": None, "error": r.text[:300]}
        d["_http"] = r.status_code
        return d

    def calc(self, op: str, timeout: float = 35.0, **args) -> dict:
        req = {"op": op, "args": args, "target": TARGET, "port": 2002, "lock_wait_s": 20}
        t0 = time.perf_counter()
        try:
            d = self.run_python(calc_op_code(req), timeout=timeout)
        except requests.RequestException as e:
            return {"ok": False, "error": "transport: %s" % e, "_wall_ms": (time.perf_counter() - t0) * 1000}
        r = parse_calc_reply(d)
        r["_wall_ms"] = (time.perf_counter() - t0) * 1000
        r["_http"] = d.get("_http")
        return r

    def screenshot(self, timeout: float = 10.0) -> bytes:
        r = self.get("/screenshot", timeout=timeout)
        r.raise_for_status()
        return r.content

    def fetch_file(self, path: str, timeout: float = 30.0) -> bytes:
        r = self.session.post(self.base_url + "/file", data={"file_path": path}, timeout=timeout)
        r.raise_for_status()
        return r.content

    def upload(self, local_path: str, vm_path: str) -> str:
        with open(local_path, "rb") as fp:
            r = self.session.post(self.base_url + "/setup/upload", data={"file_path": vm_path},
                                  files={"file_data": (os.path.basename(vm_path), fp)}, timeout=60)
        r.raise_for_status()
        return r.text

    def cursor_position(self) -> Optional[list[int]]:
        r = self.get("/cursor_position", timeout=5)
        try:
            v = r.json()
            return [int(v[0]), int(v[1])]
        except (ValueError, TypeError, IndexError):
            return None

    def run_bg(self, script: str, name: str, timeout_s: float = 900.0, poll_s: float = 2.0) -> dict:
        """Run a long script inside the VM detached from /execute's 120 s limit; poll for its exit code."""
        log, rcf = "/tmp/calcworld_probe_%s.log" % name, "/tmp/calcworld_probe_%s.rc" % name
        launch = ("rm -f %s %s; setsid bash -c %s > %s 2>&1 < /dev/null &"
                  % (log, rcf, json.dumps("( %s ) ; echo $? > %s" % (script, rcf)), log))
        self.sh(launch)
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            time.sleep(poll_s)
            d = self.sh("cat %s 2>/dev/null" % rcf)
            if (d.get("output") or "").strip():
                out = self.sh("cat %s" % log).get("output") or ""
                return {"rc": int(d["output"].strip()), "log": out, "s": round(time.time() - t0, 1)}
        out = self.sh("cat %s" % log).get("output") or ""
        return {"rc": None, "log": out, "s": round(time.time() - t0, 1), "error": "timeout"}


# ---------------------------------------------------------------- image helpers (pure, unit tested)

def load_png(data: bytes):
    from PIL import Image
    return Image.open(io.BytesIO(data)).convert("RGB")


def diff_bbox(a, b, thresh: int = 24, region: Optional[tuple] = None) -> Optional[list[int]]:
    """[x, y, w, h] of pixels whose max channel delta exceeds thresh (optionally inside region x0,y0,x1,y1)."""
    from PIL import ImageChops
    if region:
        a, b = a.crop(region), b.crop(region)
    d = ImageChops.difference(a, b).split()
    m = ImageChops.lighter(ImageChops.lighter(d[0], d[1]), d[2]).point(lambda v: 255 if v > thresh else 0)
    bb = m.getbbox()
    if bb is None:
        return None
    ox, oy = (region[0], region[1]) if region else (0, 0)
    return [bb[0] + ox, bb[1] + oy, bb[2] - bb[0], bb[3] - bb[1]]


def match_template(img, tmpl_rgba, around: tuple[int, int], radius: int = 40) -> dict:
    """Locate an RGBA sprite in an RGB image near `around` by masked sum of absolute differences.

 Only opaque sprite pixels count (alpha > 128), so the background under the cursor does not matter.
 Returns the best top-left position, its mean abs error per opaque pixel channel and the runner-up gap.
 """
    import numpy as np
    frame = np.asarray(img, dtype=np.int32)
    T = np.asarray(tmpl_rgba, dtype=np.int32)
    mask = T[:, :, 3] > 128
    if not mask.any():
        return {"found": False, "reason": "empty sprite"}
    rgb = T[:, :, :3]
    h, w = mask.shape
    H, W = frame.shape[:2]
    best, second = None, None
    for y in range(max(0, around[1] - radius), min(H - h, around[1] + radius) + 1):
        for x in range(max(0, around[0] - radius), min(W - w, around[0] + radius) + 1):
            win = frame[y:y + h, x:x + w, :]
            err = float(np.abs(win - rgb)[mask].mean())
            if best is None or err < best[0]:
                second, best = best, (err, x, y)
            elif second is None or err < second[0]:
                second = (err, x, y)
    if best is None:
        return {"found": False, "reason": "search window outside image"}
    return {"found": True, "xy": [best[1], best[2]], "mean_abs_err": round(best[0], 2),
            "n_opaque": int(mask.sum())}


MIN_LINE_QUALITY = 0.5  # fraction of a strip that must be grid grey for an edge to count as measured
GRID_GRAY = (140, 215)  # grid lines render as grey 192 on the image; the header borders as 156


def gridline_edges(img, rect: list[int], search: int = 6) -> dict:
    """Detect the 1 px grid lines that bound a cell near its reported rect.

 A grid line is a straight run of grid-grey pixels; anti-aliased digits next to a cell edge are dark
 and broken, so each candidate column (or row) within `search` px of the reported edge is scored by the
 fraction of its strip that is grid grey, and the best one wins (ties go to the nearer candidate).
 calc_ops reports a cell from just after its left and top grid lines up to the next cell's start, so
 the detected edges are the grid lines plus 1, and the detected centre is comparable to the reported one.
 """
    import numpy as np
    G = np.asarray(img.convert("L"), dtype=np.int32)
    x0, y0, w, h = rect
    x1, y1 = x0 + w, y0 + h
    H, W = G.shape
    lo, hi = GRID_GRAY

    def frac(strip):
        return float(((strip >= lo) & (strip <= hi)).mean()) if strip.size else 0.0

    def best(center, axis):
        cands = []
        for v in range(center - 1 - search, center - 1 + search + 1):
            if axis == "x" and 0 <= v < W:
                cands.append((-frac(G[y0 + 2:y1 - 2, v]), abs(v - (center - 1)), v))
            elif axis == "y" and 0 <= v < H:
                cands.append((-frac(G[v, x0 + 2:x1 - 2]), abs(v - (center - 1)), v))
        f, _, v = min(cands)
        return v + 1, -f

    (dx0, fx0), (dx1, fx1) = best(x0, "x"), best(x1, "x")
    (dy0, fy0), (dy1, fy1) = best(y0, "y"), best(y1, "y")
    return {"edges": [dx0, dy0, dx1, dy1], "center": [(dx0 + dx1) / 2.0, (dy0 + dy1) / 2.0],
            "line_quality": [round(fx0, 2), round(fy0, 2), round(fx1, 2), round(fy1, 2)]}


# ---------------------------------------------------------------- evidence

def write_json(name: str, obj: Any) -> str:
    os.makedirs(EVIDENCE, exist_ok=True)
    path = os.path.join(EVIDENCE, name)
    with open(path, "w") as f:
        json.dump(obj, f, indent=1, default=str)
    return path


def save_png(name: str, data: bytes) -> str:
    os.makedirs(os.path.join(EVIDENCE, "shots"), exist_ok=True)
    path = os.path.join(EVIDENCE, "shots", name)
    with open(path, "wb") as f:
        f.write(data)
    return os.path.relpath(path, WORLD)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- commands

ENDPOINTS = [
    # (method, path, payload or None, note); payloads are harmless
    ("GET", "/screenshot", None, "PNG with the cursor composited"),
    ("GET", "/platform", None, ""),
    ("GET", "/cursor_position", None, ""),
    ("GET", "/terminal", None, "a11y text of an active terminal"),
    ("GET", "/accessibility", None, "a11y tree (slow)"),
    ("POST", "/execute", {"command": ["true"]}, "argv or shell; key returncode; 120 s server timeout"),
    ("POST", "/setup/execute", {"command": ["true"]}, "alias of /execute"),
    ("POST", "/execute_with_verification", {"command": ["true"], "verification": {}, "max_wait_time": 1}, ""),
    ("POST", "/run_python", {"code": "print(1)"}, "key return_code; 30 s server timeout"),
    ("POST", "/run_bash_script", {"script": "true"}, ""),
    ("POST", "/screen_size", {}, ""),
    ("POST", "/window_size", {"app_class_name": "nonexistent"}, ""),
    ("POST", "/desktop_path", {}, ""),
    ("POST", "/list_directory", {"path": "/home/user/.calcworld"}, ""),
    ("FILE", "/file", {"file_path": "/etc/hostname"}, "form field file_path"),
    ("POST", "/setup/launch", None, "not called (starts a process)"),
    ("POST", "/setup/upload", None, "used by setup"),
    ("POST", "/setup/activate_window", {"window_name": "no-such-window-calcworld", "strict": False}, ""),
    ("POST", "/setup/close_window", None, "not called"),
    ("POST", "/setup/open_file", None, "not called"),
    ("POST", "/setup/download_file", None, "not called (needs network)"),
    ("POST", "/setup/change_wallpaper", None, "not called"),
    ("POST", "/wallpaper", None, "not called"),
    ("POST", "/start_recording", None, "not called"),
    ("POST", "/end_recording", None, "not called"),
]


def cmd_endpoints(c: VMClient, args) -> dict:
    out = []
    for method, path, payload, note in ENDPOINTS:
        rec = {"method": method, "path": path, "note": note}
        if payload is None and method == "POST":
            rec["called"] = False
            out.append(rec)
            continue
        t0 = time.perf_counter()
        try:
            if method == "GET":
                r = c.get(path, timeout=60)
            elif method == "FILE":
                r = c.session.post(c.base_url + path, data=payload, timeout=30)
            else:
                r = c.post_json(path, payload, timeout=60)
            rec.update({"called": True, "http": r.status_code, "ms": round((time.perf_counter() - t0) * 1000, 1),
                        "content_type": r.headers.get("Content-Type"), "bytes": len(r.content)})
            if "json" in (r.headers.get("Content-Type") or ""):
                try:
                    j = r.json()
                    rec["json_keys"] = sorted(j) if isinstance(j, dict) else type(j).__name__
                    if path in ("/platform", "/cursor_position", "/screen_size", "/desktop_path"):
                        rec["value"] = j
                except ValueError:
                    pass
            elif path in ("/platform",):
                rec["value"] = r.text[:100]
        except requests.RequestException as e:
            rec.update({"called": True, "error": str(e)[:200]})
        out.append(rec)
    # routes declared in the server source that actually runs in the VM
    src = c.fetch_file("/home/user/server/main.py").decode("utf-8", "replace")
    import re
    routes = re.findall(r"@app\.route\(\s*['\"]([^'\"]+)['\"]\s*,\s*methods=\[([^\]]*)\]", src)
    res = {"measured_at": now_iso(), "base_url": c.base_url, "probes": out,
           "server_source": "/home/user/server/main.py", "server_source_sha256": sha256_bytes(src.encode()),
           "declared_routes": [{"path": p, "methods": m.replace("'", "").replace('"', "").replace(" ", "")}
                               for p, m in routes]}
    write_json("endpoints.json", res)
    print(json.dumps({"declared": len(routes), "ok": [p["path"] for p in out if p.get("http") == 200]}))
    return res


def _load_sidecar(seed: str) -> dict:
    """The seed's sidecar with every local path absolute and its sha256 pins verified, as
 ``tau2.domains.calc.sidecar.load_sidecar`` does (that module needs tau2, which OSWorld's venv lacks)."""
    found = []
    for name in sorted(os.listdir(SCENARIO_DATA)):
        path = os.path.join(SCENARIO_DATA, name, "sidecar.json")
        if os.path.isfile(path):
            sc = json.load(open(path))
            if sc.get("calcworld", {}).get("seed") == seed:
                found.append((path, sc))
    if len(found) != 1:
        raise SystemExit("vm_probe: %d sidecars under %s hold seed %r" % (len(found), SCENARIO_DATA, seed))
    src, sc = found[0]

    def absolute(p: str) -> str:
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(WORLD, p))

    files = [f for st in sc["config"] if st.get("type") == "upload_file" for f in st["parameters"]["files"]]
    for f in files:
        f["local_path"] = absolute(f["local_path"])
    exp = sc.get("evaluator", {}).get("expected") or {}
    if exp.get("type") == "local_file":
        exp["path"] = absolute(exp["path"])
    cw = sc.get("calcworld", {})
    for key in ("calc_ops", "notify_script"):
        if "local_path" in cw.get(key, {}):
            cw[key]["local_path"] = absolute(cw[key]["local_path"])
    pins = [({f["path"]: f["local_path"] for f in files}.get(cw.get("file")), cw.get("input_sha256")),
            (exp.get("path"), cw.get("gold_sha256")),
            (cw.get("calc_ops", {}).get("local_path"), cw.get("calc_ops", {}).get("sha256")),
            (cw.get("notify_script", {}).get("local_path"), cw.get("notify_script", {}).get("sha256"))]
    bad = [p for p, pin in pins if not p or not pin or not os.path.exists(p)
           or hashlib.sha256(open(p, "rb").read()).hexdigest() != pin]
    if bad:
        raise SystemExit("vm_probe: %s: missing file or sha256 mismatch for %s" % (src, bad))
    cw["sidecar_source"] = src
    return sc


def _seed_rec(seed: str) -> dict:
    """the seed's record in the world's seeds.json."""
    return json.load(open(SEEDS_PATH))["seeds"][seed]


def _use_seed_target(seed: str) -> None:
    """Point the probe at the seed's own document: its file (the sidecar's calcworld.file), its first graded
 sheet and its pointed header cell (seeds.json), instead of the orders file every seed used to share."""
    global TARGET, VM_DOC, SHEET, SETTLE_CELL
    try:
        cw = _load_sidecar(seed).get("calcworld") or {}
        rec = _seed_rec(seed)
    except SystemExit:
        return  # no sidecar holds this seed (a CalcWorld default): keep the defaults
    if cw.get("file"):
        VM_DOC = cw["file"]
        TARGET = os.path.basename(VM_DOC)
    sheets = list((rec.get("graded_ranges") or {}).keys())
    if sheets:
        SHEET = sheets[0]
    SETTLE_CELL = rec.get("pointed_cell") or SETTLE_CELL


def _windows_check(c: VMClient, seed: str) -> Optional[dict]:
    """a seed with several windows (seeds.json "windows", ComputerUseWorld) must show each of them."""
    w = _seed_rec(seed).get("windows")
    if not w:
        return None
    lines = (c.sh("wmctrl -l").get("output") or "").splitlines()
    want = {k: w[k + "_title"] for k in ("calc", "writer") if w.get(k + "_title")}
    found = {k: any(t in ln for ln in lines) for k, t in want.items()}
    return {"want": want, "found": found, "ok": all(found.values())}


def _setup_controller(c: VMClient):
    from urllib.parse import urlparse

    from desktop_env.controllers.setup import SetupController  # unmodified OSWorld
    u = urlparse(c.base_url)
    cache = tempfile.mkdtemp(prefix="calcworld_setup_cache_", dir=os.environ.get("TMPDIR"))
    return SetupController(vm_ip=u.hostname, server_port=u.port, cache_dir=cache)


def cmd_setup(c: VMClient, args) -> dict:
    _use_seed_target(args.seed)
    sc = _load_sidecar(args.seed)
    ctl = _setup_controller(c)
    t0 = time.time()
    steps = []
    ok = True
    for st in sc["config"]:
        ts = time.time()
        try:
            r = ctl.setup([st])
            steps.append({"type": st["type"], "ok": bool(r), "s": round(time.time() - ts, 2)})
            ok = ok and bool(r)
        except Exception as e:  # recorded, the remaining steps still run
            steps.append({"type": st["type"], "ok": False, "error": "%s: %s" % (type(e).__name__, e)})
            ok = False
    ping = c.calc("ping")
    wm = c.sh("wmctrl -l").get("output", "")
    res = {"seed": args.seed, "measured_at": now_iso(), "ok": ok and bool(ping.get("ok")), "steps": steps,
           "setup_s": round(time.time() - t0, 2), "ping": ping, "wmctrl": wm.splitlines()}
    windows = _windows_check(c, args.seed)  # None for a seed with one window
    res["world"] = os.path.basename(WORLD)
    if windows is not None:
        res["windows"] = windows
        res["ok"] = res["ok"] and windows["ok"]
    write_json("setup_%s.json" % args.seed, res)
    print(json.dumps({"seed": args.seed, "ok": res["ok"], "setup_s": res["setup_s"],
                      "lo_version": ping.get("lo_version"), "title": ping.get("title")}))
    return res


KIT_FILES = [  # (world file, place in the VM kit): the probes find each other by these relative paths
    ("src/vm/calc_ops.py", "vm/calc_ops.py"), ("src/vm/notify.py", "vm/notify.py"),
    ("src/vm/probe_lo_behaviour.py", "vm/probe_lo_behaviour.py"),
    ("src/vm/collect_vm_notes.py", "vm/collect_vm_notes.py"),
    ("src/vm/probe_notify.py", "vm/probe_notify.py"), ("experiments/world/vm_local/vm_notes.json", "vm/vm_notes.json"),
    ("data/world/seeds.json", "fixtures/seeds.json"),
] + [("src/vm/" + n, "probes/" + n) for n in VM_SIDE_HELPERS]


def cmd_kit(c: VMClient, args) -> dict:
    """Scratch copy of the world's VM probes inside the VM. A file the world does not have is listed as missing."""
    up = []
    for src, dst in KIT_FILES:
        if not os.path.exists(os.path.join(WORLD, src)):
            up.append({"src": src, "missing": True})
            continue
        up.append({"src": src, "dst": "%s/%s" % (KIT_VM, dst),
                   "reply": c.upload(os.path.join(WORLD, src), "%s/%s" % (KIT_VM, dst))})
    # collect_vm_notes.py --osworld wants <root>/desktop_env/server/pyxcursor.py: point it at the VM's own server
    d = c.sh("mkdir -p %s/osw/desktop_env && ln -sfn /home/user/server %s/osw/desktop_env/server && "
             "ls -la %s/osw/desktop_env/server/" % (KIT_VM, KIT_VM, KIT_VM))
    res = {"uploaded": up, "osw_link": d.get("output")}
    print(json.dumps({"uploaded": len(up)}))
    return res


def cmd_facts(c: VMClient, args) -> dict:
    script = r"""
echo "## lo"; soffice --version 2>&1 | head -1
echo "## dpkg"; dpkg-query -W -f='${Package} ${Version}\n' libreoffice-calc libreoffice-core python3-uno gnome-shell \
  libnotify-bin libglib2.0-bin wmctrl xdotool x11-utils 2>&1
echo "## tools"; for t in xdotool wmctrl gdbus gsettings notify-send xwininfo xrandr import scrot; do printf '%s ' $t; command -v $t || echo MISSING; done
echo "## python3"; /usr/bin/python3 -V
echo "## uno"; /usr/bin/python3 -c 'import uno; print(uno.__file__)' 2>&1
echo "## pymods"; for m in PIL pyautogui Xlib numpy pyatspi; do /usr/bin/python3 -c "import $m; print('$m', getattr($m, '__version__', ''))" 2>&1 | tail -1; done
echo "## env"; echo "DISPLAY=$DISPLAY"; echo "DBUS_SESSION_BUS_ADDRESS=$DBUS_SESSION_BUS_ADDRESS"; echo "XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"
echo "## bus"; ls -la /run/user/1000/bus 2>&1
echo "## server_env"; tr '\0' '\n' < /proc/$(pgrep -f -o 'server/main.py')/environ | grep -E '^(DISPLAY|DBUS_SESSION_BUS_ADDRESS|XDG_RUNTIME_DIR)='
echo "## xrandr"; xrandr 2>&1 | head -3
echo "## banners"; gsettings get org.gnome.desktop.notifications show-banners 2>&1
echo "## dnd"; gsettings get org.gnome.desktop.notifications show-in-lock-screen 2>&1
echo "## notif_server"; gdbus call --session --dest org.freedesktop.Notifications --object-path /org/freedesktop/Notifications --method org.freedesktop.Notifications.GetServerInformation 2>&1
echo "## session"; echo "XDG_SESSION_TYPE=$XDG_SESSION_TYPE"; loginctl list-sessions 2>&1 | head -5; pgrep -a gnome-shell | head -2
echo "## os"; head -2 /etc/os-release; uname -r; nproc; free -m | head -2
echo "## lo_profile"; ls ~/.config/libreoffice/4/user/ 2>&1 | head; grep -o 'WarnAlienFormat[^/]*<value>[a-z]*' ~/.config/libreoffice/4/user/registrymodifications.xcu 2>&1 | head -2
grep -o 'oor:path="/org.openoffice.Setup/Office/Factories/org.openoffice.Setup:Factory\[.com.sun.star.sheet.SpreadsheetDocument.\]"><prop oor:name="ooSetupFactoryDefaultFilter"[^/]*<value>[^<]*' ~/.config/libreoffice/4/user/registrymodifications.xcu 2>&1 | head -2
echo "## vcl"; echo "SAL_USE_VCLPLUGIN=$SAL_USE_VCLPLUGIN"; ls /usr/lib/libreoffice/program/ | grep -E 'libvclplug' 2>&1
"""
    d = c.sh(script)
    text = d.get("output") or ""
    sections, cur = {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
            sections[cur] = []
        elif cur:
            sections[cur].append(line)
    res = {"measured_at": now_iso(), "sections": sections, "stderr": (d.get("error") or "")[-500:],
           "screen_size": c.post_json("/screen_size", {}).json(), "platform": c.get("/platform").text}
    write_json("facts.json", res)
    print(json.dumps({k: sections.get(k) for k in ("lo", "tools", "uno", "banners")})[:1500])
    return res


def cmd_settle(c: VMClient, args) -> dict:
    """Candidate post-setup step: one pointer motion inside the Calc window, then verify the geometry.

 On 7.3 under GNOME, right after the sidecar's launch and maximize, LibreOffice's window origin is 25 px
 stale (container Y equals X's client Y), so cell_to_screen and ui_rect are 25 px too high, until the
 pointer moves inside the window (evidence/lo_window_offset_trigger.json). Parking the pointer at
 calc_pilot.yaml vm.pointer.park_xy is that motion.
 """
    _use_seed_target(getattr(args, "seed", None) or "")
    w0 = lo_window(c)
    move_pointer(c, *PARK_XY)
    time.sleep(0.3)
    w1 = lo_window(c)
    e1 = c.calc("cell_to_screen", sheet=SHEET, range=SETTLE_CELL)
    img = load_png(c.screenshot())
    det = gridline_edges(img, e1["rect"])
    good = all(q >= MIN_LINE_QUALITY for q in det["line_quality"]) and \
        abs(det["edges"][0] - e1["rect"][0]) <= 3 and abs(det["edges"][1] - e1["rect"][1]) <= 3
    res = {"measured_at": now_iso(), "container_minus_x_client_y_before": w0.get("container_minus_x_client_y"),
           "container_minus_x_client_y_after": w1.get("container_minus_x_client_y"), "E1": e1.get("rect"),
           "E1_pixel_edges": det["edges"], "E1_line_quality": det["line_quality"], "ok": good}
    write_json("settle.json", res)
    print(json.dumps(res))
    return res


def cmd_collect(c: VMClient, args) -> dict:
    """Bundle collect_vm_notes.py unmodified, from the scratch kit in the VM; it also runs probe_lo_behaviour.py.
 The settle step runs first so the UI rects are not read in the stale-origin state."""
    settle = cmd_settle(c, args)
    r = c.run_bg("cd %s/vm && /usr/bin/python3 collect_vm_notes.py --where vm --osworld %s/osw"
                 % (KIT_VM, KIT_VM), "collect", timeout_s=400)
    notes = json.loads(c.fetch_file("%s/vm/vm_notes.json" % KIT_VM))
    try:
        lob = json.loads(c.fetch_file("%s/vm/lo_behaviour_vm.json" % KIT_VM))
    except (requests.RequestException, ValueError) as e:
        lob = {"error": str(e)}
    write_json("collect_vm_notes_run.json", {"run": r, "settle": settle, "measured_vm": notes.get("measured_vm")})
    write_json("lo_behaviour_vm.json", lob)
    print(json.dumps({"rc": r.get("rc"), "s": r.get("s"), "lo_version": notes.get("measured_vm", {}).get("lo_version")}))
    return {"run": r, "notes": notes, "lo_behaviour": lob}


def cmd_notify_probe(c: VMClient, args) -> dict:
    r = c.run_bg("cd %s/vm && /usr/bin/python3 probe_notify.py --where vm --backend %s"
                 % (KIT_VM, args.backend), "notify_%s" % args.backend, timeout_s=120)
    notes = json.loads(c.fetch_file("%s/vm/vm_notes.json" % KIT_VM))
    res = (notes.get("measured_vm", {}).get("notify") or {}).get(args.backend)
    shots = {}
    for nm in ("before", "during", "after"):
        try:
            png = c.fetch_file("%s/vm/notify_probe/vm_%s_%s.png" % (KIT_VM, args.backend, nm))
            shots[nm] = save_png("notify_probe_vm_%s_%s.png" % (args.backend, nm), png)
        except requests.RequestException:
            shots[nm] = None
    write_json("notify_probe_%s.json" % args.backend, {"run": r, "result": res, "shots": shots})
    print(json.dumps({"rc": r.get("rc"), "banner_rect": (res or {}).get("banner_rect"),
                      "mask_rect": (res or {}).get("mask_rect"), "residual_rect": (res or {}).get("residual_rect")}))
    return {"run": r, "result": res, "shots": shots}



# ---------------------------------------------------------------- pointer helpers

PARK_XY = (1800, 600)  # calc_pilot.yaml vm.pointer.park_xy


def move_pointer(c: VMClient, x: int, y: int, move_s: float = 0.0) -> dict:
    t0 = time.perf_counter()
    d = c.execute(pointer_move_argv(x, y, move_s), timeout=10)
    return {"wall_ms": round((time.perf_counter() - t0) * 1000, 1), "returncode": d.get("returncode"),
            "error": (d.get("error") or "")[-200:] or None}


def click_at(c: VMClient, x: int, y: int) -> dict:
    code = "import pyautogui; pyautogui.PAUSE=0; pyautogui.FAILSAFE=False; pyautogui.click(%d, %d)" % (x, y)
    d = c.execute(["timeout", "-k", "0.5", str(EXECUTE_SERVER_KILL_S), "/usr/bin/python3", "-c", code], timeout=10)
    return {"returncode": d.get("returncode"), "error": (d.get("error") or "")[-200:] or None}


def lo_window(c: VMClient) -> dict:
    d = c.execute(["/usr/bin/python3", "%s/probes/lo_window_probe.py" % KIT_VM], timeout=20)
    try:
        return json.loads((d.get("output") or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "error": (d.get("error") or d.get("output") or "")[-300:]}


def cursor_sprite(c: VMClient) -> dict:
    d = c.execute(["/usr/bin/python3", "%s/probes/cursor_sprite.py" % KIT_VM], timeout=20)
    try:
        return json.loads((d.get("output") or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "error": (d.get("error") or d.get("output") or "")[-300:]}


def sprite_image(sp: dict):
    from PIL import Image
    return Image.open(io.BytesIO(base64.b64decode(sp["png_b64"]))).convert("RGBA")


def ink(img, rect: list[int], level: int = 120) -> int:
    """Dark pixels inside a cell rect, inset 2 px (text painted or not; test_calc_ops_safety.ink)."""
    g = img.convert("L").crop((rect[0] + 2, rect[1] + 2, rect[0] + rect[2] - 2, rect[1] + rect[3] - 2))
    return sum(1 for b in g.tobytes() if b < level)


# ---------------------------------------------------------------- notification trials

def _sidecar_notification(seed: str = "s0") -> dict:
    return _load_sidecar(seed)["calcworld"]["notification"]


def cmd_notify_trials(c: VMClient, args) -> dict:
    """Real show and close through notify.py (the sidecar argv), observed through /screenshot."""
    n_trials = args.n or 5
    note = _sidecar_notification()
    show_argv = ["timeout", "-k", "0.5", str(EXECUTE_SERVER_KILL_S)] + note["show_argv"]
    close_tmpl = note["close_argv_template"]
    move_pointer(c, *PARK_XY)
    time.sleep(0.5)
    trials = []
    for t in range(n_trials):
        pre1 = load_png(c.screenshot())
        time.sleep(0.3)
        pre2 = load_png(c.screenshot())
        noise = diff_bbox(pre1, pre2)
        t_show = time.perf_counter()
        d = c.execute(show_argv, timeout=10)
        show_ms = (time.perf_counter() - t_show) * 1000
        try:
            shown = json.loads((d.get("output") or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            shown = {"ok": False, "error": (d.get("error") or "")[-300:]}
        first_ms, frames, during_png = None, [], None
        # appear: poll as fast as the capture path allows for 3 s, then 1 Hz up to 21 s
        while True:
            el = time.perf_counter() - t_show
            if el > 21.5:
                break
            png = c.screenshot()
            t_cap = (time.perf_counter() - t_show) * 1000
            bb = diff_bbox(load_png(png), pre1)
            frames.append({"t_ms": round(t_cap), "rect": bb})
            if bb and first_ms is None:
                first_ms = round(t_cap)
                during_png = png
            if el > 3.0:
                time.sleep(max(0.0, 1.0 - (time.perf_counter() - t_show - el)))
        nid = shown.get("id")
        close_argv = ["timeout", "-k", "0.5", str(EXECUTE_SERVER_KILL_S)] + \
            [str(nid) if a == "{id}" else a for a in close_tmpl]
        dc = c.execute(close_argv, timeout=10)
        try:
            closed = json.loads((dc.get("output") or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            closed = {"ok": False, "error": (dc.get("error") or "")[-300:]}
        time.sleep(1.0)
        post = load_png(c.screenshot())
        resid = diff_bbox(post, pre1)
        seen = [f for f in frames if f["rect"]]
        banner = None
        if seen:
            xs0 = min(f["rect"][0] for f in seen)
            ys0 = min(f["rect"][1] for f in seen)
            xs1 = max(f["rect"][0] + f["rect"][2] for f in seen)
            ys1 = max(f["rect"][1] + f["rect"][3] for f in seen)
            banner = [xs0, ys0, xs1 - xs0, ys1 - ys0]
        after_first = [f for f in frames if first_ms is not None and f["t_ms"] >= first_ms]
        persisted_s = None
        if after_first:
            gap = next((f for f in after_first if not f["rect"]), None)
            persisted_s = round(((gap["t_ms"] if gap else after_first[-1]["t_ms"]) - first_ms) / 1000.0, 2)
        rec = {"trial": t, "show": {k: shown.get(k) for k in ("ok", "id", "error")}, "show_wall_ms": round(show_ms, 1),
               "noise_rect": noise, "first_visible_ms": first_ms, "banner_rect": banner,
               "persisted_s": persisted_s, "n_frames": len(frames),
               "frames_with_banner": len(seen), "close": {k: closed.get(k) for k in ("ok", "error")},
               "residual_after_close_rect": resid,
               "appear_within_1500ms": first_ms is not None and first_ms <= 1500,
               "persist_ge_20s": persisted_s is not None and persisted_s >= 20.0,
               # GNOME's unread dot by the clock (about 8x10 px) may stay after the close; that is the
               # residual_rect the mask must cover, not a banner that failed to close
               "closed_by_id": bool(closed.get("ok")) and (resid is None or resid[2] * resid[3] <= RESIDUAL_MAX_PX2)}
        rec["pass"] = bool(shown.get("ok") and rec["appear_within_1500ms"] and rec["persist_ge_20s"]
                           and rec["closed_by_id"])
        if during_png is not None and t == 0:
            rec["during_shot"] = save_png("notify_trial0_during.png", during_png)
            if banner:
                im = load_png(during_png)
                b = [max(0, banner[0] - 24), max(0, banner[1] - 24), banner[0] + banner[2] + 24,
                     banner[1] + banner[3] + 24]
                buf = io.BytesIO()
                im.crop(b).save(buf, "PNG")
                rec["banner_crop"] = save_png("notify_trial0_banner_crop.png", buf.getvalue())
            buf = io.BytesIO()
            post.save(buf, "PNG")
            rec["after_close_shot"] = save_png("notify_trial0_after_close.png", buf.getvalue())
        trials.append(rec)
        print(json.dumps({k: rec[k] for k in ("trial", "first_visible_ms", "banner_rect", "persisted_s",
                                              "residual_after_close_rect", "pass")}))
        time.sleep(2.0)
    rects = [t["banner_rect"] for t in trials if t["banner_rect"]] + \
        [t["residual_after_close_rect"] for t in trials if t["residual_after_close_rect"]]
    union = None
    if rects:
        x0, y0 = min(r[0] for r in rects), min(r[1] for r in rects)
        x1, y1 = max(r[0] + r[2] for r in rects), max(r[1] + r[3] for r in rects)
        union = [x0, y0, x1 - x0, y1 - y0]
    W, H = 1920, 1080
    mask = None if union is None else [max(0, union[0] - 24), max(0, union[1] - 24),
                                       min(W, union[0] + union[2] + 24) - max(0, union[0] - 24),
                                       min(H, union[1] + union[3] + 24) - max(0, union[1] - 24)]
    res = {"measured_at": now_iso(), "show_argv": show_argv, "close_argv_template": close_tmpl,
           "trials": trials, "n_pass": sum(1 for t in trials if t["pass"]), "n": len(trials),
           "union_banner_and_residual_rect": union, "mask_rect_padded_24": mask,
           "first_visible_note": "first_visible_ms is quantised by the capture path (one /screenshot takes about 0.6 s)"}
    write_json("notify_trials.json", res)
    return res


RESIDUAL_MAX_PX2 = 400  # a residual above this area means the banner itself did not close


def _overlaps(a: list[int], b: list[int]) -> bool:
    return not (a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0] or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1])


# ---------------------------------------------------------------- cursor in frame

def cmd_cursor(c: VMClient, args) -> dict:
    e1 = c.calc("cell_to_screen", sheet="Orders", range="E1")
    d1 = c.calc("cell_to_screen", sheet="Orders", range="D1")
    pts = [tuple(e1["aim"]), tuple(d1["aim"]), (300, 400), (700, 500), (900, 650), (1200, 450), (1500, 800),
           (400, 900), (1100, 950), (1650, 350)][: (args.n or 10)]
    out = []
    for i, (x, y) in enumerate(pts):
        mv = move_pointer(c, x, y)
        time.sleep(0.3)
        sp = cursor_sprite(c)
        png = c.screenshot()
        img = load_png(png)
        rec = {"commanded": [x, y], "move": mv, "pointer_readback": sp.get("pointer"),
               "sprite_size": sp.get("size"), "hotspot": sp.get("hotspot")}
        if sp.get("ok"):
            m = match_template(img, sprite_image(sp), (x, y), radius=40)
            rec["match"] = m
            if m.get("found"):
                rec["err_px"] = round(((m["xy"][0] - x) ** 2 + (m["xy"][1] - y) ** 2) ** 0.5, 2)
                rec["visible_tip_xy"] = [m["xy"][0] + sp["hotspot"][0], m["xy"][1] + sp["hotspot"][1]]
                rec["pass"] = rec["err_px"] <= 3.0 and m["mean_abs_err"] <= 20.0
        rec.setdefault("pass", False)
        if i < 2:
            box = (max(0, x - 120), max(0, y - 60), x + 120, y + 60)
            buf = io.BytesIO()
            img.crop(box).resize(((box[2] - box[0]) * 2, (box[3] - box[1]) * 2)).save(buf, "PNG")
            rec["crop"] = save_png("cursor_%02d_%d_%d_crop.png" % (i, x, y), buf.getvalue())
            if sp.get("ok"):
                buf = io.BytesIO()
                sprite_image(sp).save(buf, "PNG")
                rec["sprite_png"] = save_png("cursor_sprite_%02d.png" % i, buf.getvalue())
        out.append(rec)
        print(json.dumps({k: rec.get(k) for k in ("commanded", "pointer_readback", "err_px", "hotspot", "pass")}))
    res = {"measured_at": now_iso(), "points": out, "n_pass": sum(1 for r in out if r["pass"]), "n": len(out),
           "note": "match position is the sprite top-left; the server pastes it at the pointer (hotspot ignored), "
                   "so the drawn tip sits at pointer + hotspot"}
    move_pointer(c, *PARK_XY)
    write_json("cursor_in_frame.json", res)
    return res


# ---------------------------------------------------------------- R-14 pointer checks (pointer_test.py through the server)

def cmd_pointer(c: VMClient, args) -> dict:
    seed = _seed_rec(args.seed)
    target = "%s1" % seed["pointed_column"]
    res = {"seed": args.seed, "target_cell": target, "measured_at": now_iso()}
    c2s = c.calc("cell_to_screen", sheet="Orders", range=target)
    res["cell_to_screen_maximized"] = {k: c2s.get(k) for k in ("rect", "center", "aim", "aim_frac", "fully_visible",
                                                                "grid_area", "method", "ms")}
    ax, ay = c2s["aim"]
    res["move"] = move_pointer(c, ax, ay)
    time.sleep(0.3)
    res["pointer_readback"] = c.cursor_position()
    v = c.calc("get_view")
    res["get_view_pointer_cell"] = (v.get("view") or {}).get("pointer_cell")
    res["get_view_pointer_xy"] = (v.get("view") or {}).get("pointer_xy")
    png = c.screenshot()
    res["shot"] = save_png("pointer_%s_screenshot.png" % target, png)
    x0, y0, w, h = c2s["rect"]
    box = (max(0, x0 - 250), max(0, y0 - 70), x0 + w + 250, y0 + h + 160)
    buf = io.BytesIO()
    im = load_png(png).crop(box)
    im.resize((im.width * 2, im.height * 2)).save(buf, "PNG")
    res["crop"] = save_png("pointer_%s_screenshot_crop.png" % target, buf.getvalue())
    sp = cursor_sprite(c)
    res["cursor_sprite"] = {"size": sp.get("size"), "hotspot": sp.get("hotspot")}
    # a real click at the aim: which cell does LibreOffice select?
    res["click"] = click_at(c, ax, ay)
    time.sleep(0.5)
    res["maximized_click_selected"] = (c.calc("get_view").get("view") or {}).get("selection")
    # un-maximized and moved window: are the coordinates screen absolute?
    c.sh("wmctrl -r Orders.xlsx -b remove,maximized_vert,maximized_horz")
    time.sleep(0.6)
    c.sh("wmctrl -r Orders.xlsx -e 0,180,140,1400,800")
    time.sleep(1.2)
    res["moved_window"] = (c.sh("xwininfo -id $(wmctrl -l | awk '/Orders.xlsx/{print $1; exit}') | "
                                "grep -E 'Absolute|Width|Height'").get("output") or "").split("\n")
    c2 = c.calc("cell_to_screen", sheet="Orders", range=target)
    res["cell_to_screen_moved"] = {k: c2.get(k) for k in ("rect", "center", "aim", "grid_area")}
    move_pointer(c, *c2["aim"])
    time.sleep(0.3)
    res["moved_get_view_pointer_cell"] = (c.calc("get_view").get("view") or {}).get("pointer_cell")
    res["moved_shot"] = save_png("pointer_moved_window.png", c.screenshot())
    click_at(c, *c2["aim"])
    time.sleep(0.5)
    res["moved_click_selected"] = (c.calc("get_view").get("view") or {}).get("selection")
    c.sh("wmctrl -r Orders.xlsx -b add,maximized_vert,maximized_horz")
    time.sleep(1.0)
    want = "Orders!%s" % target
    res["pass_readback"] = res["pointer_readback"] == [ax, ay] and res["get_view_pointer_cell"] == target
    res["pass_click"] = res["maximized_click_selected"] == want and res["moved_click_selected"] == want
    res["pass"] = bool(res["pass_readback"] and res["pass_click"]
                       and res["moved_get_view_pointer_cell"] == target)
    move_pointer(c, *PARK_XY)
    write_json("pointer_r14_%s.json" % args.seed, res)
    print(json.dumps({k: res.get(k) for k in ("pointer_readback", "get_view_pointer_cell", "maximized_click_selected",
                                              "moved_get_view_pointer_cell", "moved_click_selected", "pass")}))
    return res


# ---------------------------------------------------------------- pointer lane

def cmd_pointer_lane(c: VMClient, args) -> dict:
    n = args.n or 10
    pts = [(560, 300), (460, 300), (900, 600), (300, 700), (1500, 400)]
    rows = []
    for move_s in (0.4, 0.25, 0.0):  # plot.yaml point_at durations, plus an instant move
        for i in range(n):
            x, y = pts[i % len(pts)]
            mv = move_pointer(c, x, y, move_s)
            pos = c.cursor_position()
            err = None if pos is None else round(((pos[0] - x) ** 2 + (pos[1] - y) ** 2) ** 0.5, 2)
            rows.append({"move_s": move_s, "target": [x, y], "wall_ms": mv["wall_ms"], "rc": mv["returncode"],
                         "landed": pos, "err_px": err,
                         "pass": mv["returncode"] == 0 and mv["wall_ms"] <= 600 and err is not None and err <= 2})
    by = {}
    for ms in sorted({r["move_s"] for r in rows}):
        rs = [r for r in rows if r["move_s"] == ms]
        by[str(ms)] = {"wall": summarise_ms([r["wall_ms"] for r in rs]),
                       "overhead_beyond_move_s": summarise_ms([r["wall_ms"] - 1000 * ms for r in rs]),
                       "max_err_px": max((r["err_px"] or 0) for r in rs), "n_pass": sum(r["pass"] for r in rs),
                       "n": len(rs)}
    res = {"measured_at": now_iso(), "argv_example": pointer_move_argv(560, 300, 0.4), "rows": rows, "by_move_s": by,
           "backend": "pyautogui (xdotool is not installed in the image)"}
    move_pointer(c, *PARK_XY)
    write_json("pointer_lane.json", res)
    print(json.dumps(by))
    return res


# ---------------------------------------------------------------- geometry

GEOMETRY_CELLS = ["A2", "B3", "C4", "D5", "E6", "F7", "A8", "B9", "C10", "D11", "E12", "A13", "C2", "E3",
                  "B6", "D8", "F10", "C12", "H5", "J9", "D1", "E1"]


def cmd_geometry(c: VMClient, args) -> dict:
    move_pointer(c, 1700, 1000)  # inside the grid, away from every tested cell
    time.sleep(0.4)
    png = c.screenshot()
    img = load_png(png)
    save_png("geometry_frame.png", png)
    rows = []
    for cell in GEOMETRY_CELLS:
        r = c.calc("cell_to_screen", sheet="Orders", range=cell)
        if not r.get("ok"):
            rows.append({"cell": cell, "error": r.get("error"), "pass": False})
            continue
        det = gridline_edges(img, r["rect"])
        rx0, ry0, rw, rh = r["rect"]
        reported = [rx0, ry0, rx0 + rw, ry0 + rh]
        # an edge without a clean grid line (under the active-cell border, say) is not measured:
        # the reported value stands in for it and the edge is listed as unverified
        edges = [d if q >= MIN_LINE_QUALITY else rep for d, q, rep in zip(det["edges"], det["line_quality"], reported)]
        unverified = [n for n, q in zip(("left", "top", "right", "bottom"), det["line_quality"]) if q < MIN_LINE_QUALITY]
        det["edges"], det["center"] = edges, [(edges[0] + edges[2]) / 2.0, (edges[1] + edges[3]) / 2.0]
        cx, cy = (reported[0] + reported[2]) / 2.0, (reported[1] + reported[3]) / 2.0
        dx, dy = det["center"][0] - cx, det["center"][1] - cy
        err = round((dx ** 2 + dy ** 2) ** 0.5, 2)
        rec = {"cell": cell, "rect": r["rect"], "center": r["center"], "aim": r.get("aim"),
               "detected_edges": det["edges"], "detected_center": det["center"], "dx": dx, "dy": dy,
               "line_quality": det["line_quality"], "unverified_edges": unverified, "reported_center_int": r["center"],
               "center_err_px": err, "pass": err <= 3.0}
        if cell in ("D1", "E1"):
            ax, ay = r["aim"]
            e = det["edges"]
            rec["aim_inside_column_10px"] = e[0] + 10 <= ax <= e[2] - 10
            rec["aim_inside_detected_row"] = e[1] <= ay <= e[3]
        rows.append(rec)
    res = {"measured_at": now_iso(), "cells": rows, "n_pass": sum(1 for r in rows if r["pass"]), "n": len(rows),
           "median_dx": statistics.median([r["dx"] for r in rows if "dx" in r]) if rows else None,
           "median_dy": statistics.median([r["dy"] for r in rows if "dy" in r]) if rows else None,
           "method": "grid-line detection on one /screenshot: the most grid-grey 1 px line within 6 px of each "
                     "reported edge (scripts/calcworld/vm_probe.gridline_edges)"}
    res["aim_ok"] = all(r.get("aim_inside_column_10px") for r in rows if r["cell"] in ("D1", "E1"))
    res["pass"] = res["n_pass"] == res["n"] and res["aim_ok"]
    move_pointer(c, *PARK_XY)
    write_json("geometry.json", res)
    print(json.dumps({k: res[k] for k in ("n_pass", "n", "median_dx", "median_dy", "aim_ok", "pass")}))
    return res


A11Y_CELL = r"""
role_table = 58
def find_tables(ctx, depth=0, out=None):
    out = [] if out is None else out
    try:
        if ctx.getAccessibleRole() == role_table:
            out.append(ctx)
            return out
        n = ctx.getAccessibleChildCount()
        if depth >= 10 or n > 300 or ctx.getAccessibleName() == "Properties":
            return out
        for i in range(n):
            find_tables(ctx.getAccessibleChild(i).getAccessibleContext(), depth + 1, out)
    except Exception:
        pass
    return out
ctrl = doc.getCurrentController()
t = find_tables(ctrl.getFrame().getComponentWindow().getAccessibleContext())[0]
cell = t.getAccessibleCellAt(%d, %d).getAccessibleContext()
p, z = cell.getLocationOnScreen(), cell.getSize()
out["a11y_rect"] = [p.X, p.Y, z.Width, z.Height]
"""


def cmd_ui_check(c: VMClient, args) -> dict:
    """ui_rect on 7.3: how far the accessibility rects are from the pixel-verified grid geometry, and whether
 a click at the centre of the Summary tab's ui_rect switches the sheet (bundle test T7)."""
    res: dict[str, Any] = {"measured_at": now_iso()}
    c.calc("show_sheet", name="Orders")
    res["ui_rect"] = {}
    for name in ("sheet_tabs", "grid", "formula_bar", "name_box", "document"):
        r = c.calc("ui_rect", name=name)
        res["ui_rect"][name] = r.get("rect") if r.get("ok") else {"error": r.get("error")}
    geo = c.calc("cell_to_screen", sheet="Orders", range="E1")
    a11y = raw_uno(c, A11Y_CELL % (0, 4))  # row 0, column 4 = E1
    res["E1_geometry_rect"] = geo.get("rect")
    res["E1_a11y_rect"] = a11y.get("a11y_rect", a11y.get("error"))
    if isinstance(res["E1_a11y_rect"], list) and geo.get("rect"):
        res["a11y_minus_geometry_xy"] = [res["E1_a11y_rect"][0] - geo["rect"][0], res["E1_a11y_rect"][1] - geo["rect"][1]]
    if "Summary" not in (c.calc("ping").get("sheets") or []):
        c.calc("add_sheet", name="Summary")
    c.calc("show_sheet", name="Orders")
    st = c.calc("ui_rect", name="sheet_tabs")
    tabs = {t["name"]: t["rect"] for t in (st.get("tabs") or [])}
    res["tabs"] = tabs
    shot = c.screenshot()
    res["shot"] = save_png("ui_check_tabs.png", shot)
    if "Summary" in tabs:
        r = tabs["Summary"]
        cx, cy = r[0] + r[2] // 2, r[1] + r[3] // 2
        click_at(c, cx, cy)
        time.sleep(0.6)
        res["click_summary_tab_at"] = [cx, cy]
        res["click_summary_tab_selected"] = (c.calc("get_view").get("view") or {}).get("sheet")
        c.calc("show_sheet", name="Orders")
        if "a11y_minus_geometry_xy" in res:
            dx, dy = res["a11y_minus_geometry_xy"]
            click_at(c, cx - dx, cy - dy)
            time.sleep(0.6)
            res["click_corrected_at"] = [cx - dx, cy - dy]
            res["click_corrected_selected"] = (c.calc("get_view").get("view") or {}).get("sheet")
            c.calc("show_sheet", name="Orders")
    res["pass_tab_click"] = res.get("click_summary_tab_selected") == "Summary"
    write_json("ui_check.json", res)
    print(json.dumps({k: res.get(k) for k in ("a11y_minus_geometry_xy", "click_summary_tab_selected",
                                              "click_corrected_selected", "ui_rect")}))
    return res


def cmd_geom_stability(c: VMClient, args) -> dict:
    """Repeat the sidecar setup N times; after each, check cell_to_screen against grid-line pixels and
 whether a click at the centre of the Summary tab's ui_rect switches the sheet."""
    n = args.n or 8
    runs = []
    for i in range(n):
        st = cmd_setup(c, args)
        move_pointer(c, 1700, 1000)
        time.sleep(0.4)
        img = load_png(c.screenshot())
        cells = {}
        for cell in ("E1", "C4"):
            r = c.calc("cell_to_screen", sheet="Orders", range=cell)
            det = gridline_edges(img, r["rect"])
            ok_q = all(q >= MIN_LINE_QUALITY for q in det["line_quality"])
            rx0, ry0, rw, rh = r["rect"]
            cells[cell] = {"rect": r["rect"], "detected_edges": det["edges"], "line_quality": det["line_quality"],
                           "dy": (det["edges"][1] - ry0) if ok_q else None, "dx": (det["edges"][0] - rx0) if ok_q else None}
        c.calc("add_sheet", name="Summary")
        c.calc("show_sheet", name="Orders")
        tabs = {t["name"]: t["rect"] for t in (c.calc("ui_rect", name="sheet_tabs").get("tabs") or [])}
        sel = None
        if "Summary" in tabs:
            r = tabs["Summary"]
            click_at(c, r[0] + r[2] // 2, r[1] + r[3] // 2)
            time.sleep(0.6)
            sel = (c.calc("get_view").get("view") or {}).get("sheet")
        fb = c.calc("ui_rect", name="formula_bar").get("rect")
        win = lo_window(c)
        runs.append({"i": i, "setup_ok": st["ok"], "cells": cells, "summary_tab_rect": tabs.get("Summary"),
                     "lo_window": win, "container_minus_x_client_y": win.get("container_minus_x_client_y"),
                     "formula_bar_rect": fb, "tab_click_selected": sel,
                     "cell_to_screen_ok": all(v["dy"] is not None and abs(v["dy"]) <= 3 and abs(v["dx"]) <= 3
                                              for v in cells.values()),
                     "ui_rect_click_ok": sel == "Summary"})
        print(json.dumps({k: runs[-1][k] for k in ("i", "cell_to_screen_ok", "ui_rect_click_ok",
                                                   "container_minus_x_client_y")}),
              {k: (v["dx"], v["dy"]) for k, v in cells.items()}, tabs.get("Summary"))
    res = {"measured_at": now_iso(), "runs": runs,
           "n_cell_to_screen_ok": sum(r["cell_to_screen_ok"] for r in runs),
           "n_ui_rect_click_ok": sum(r["ui_rect_click_ok"] for r in runs), "n": len(runs)}
    write_json("geometry_stability.json", res)
    return res


# ---------------------------------------------------------------- capture

def server_x_sockets(c: VMClient) -> Optional[int]:
    """Open socket fds of the OSWorld server worker (the leak gauge, one per /screenshot on this image)."""
    d = c.sh("for p in $(pgrep -f 'server/main.py'); do echo $p $(ls -l /proc/$p/fd 2>/dev/null | grep -c socket); done")
    vals = []
    for line in (d.get("output") or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            vals.append(int(parts[1]))
    return max(vals) if vals else None


def cmd_capture(c: VMClient, args) -> dict:
    n = args.n or 100
    sock0 = server_x_sockets(c)
    serial, fails = [], 0
    for _ in range(n):
        t0 = time.perf_counter()
        try:
            c.screenshot(timeout=10)
            serial.append((time.perf_counter() - t0) * 1000)
        except requests.RequestException:
            fails += 1
    sock1 = server_x_sockets(c)
    # 60 s at 2 fps, one request in flight (the harness ScreenCapturer is single-flight)
    done_t, lat, fails2 = [], [], 0
    t_start = time.perf_counter()
    k = 0
    while time.perf_counter() - t_start < 60.0:
        due = t_start + 0.5 * k
        wait = due - time.perf_counter()
        if wait > 0:
            time.sleep(wait)
        t0 = time.perf_counter()
        try:
            c.screenshot(timeout=10)
            done_t.append(time.perf_counter() - t_start)
            lat.append((time.perf_counter() - t0) * 1000)
        except requests.RequestException:
            fails2 += 1
        k += 1
    gaps = [b - a for a, b in zip(done_t, done_t[1:])]
    sock2 = server_x_sockets(c)
    res = {"measured_at": now_iso(),
           "serial": dict(summarise_ms(serial), failures=fails),
           "pass_serial": bool(serial) and pct(serial, 0.5) <= 250 and pct(serial, 0.95) <= 400 and fails == 0,
           "fps2_60s": dict(summarise_ms(lat), failures=fails2, frames=len(done_t),
                            max_gap_s=round(max(gaps), 3) if gaps else None),
           "pass_fps2": bool(gaps) and max(gaps) <= 1.0 and fails2 == 0,
           "server_socket_fds": {"before": sock0, "after_serial": sock1, "after_fps2": sock2,
                                 "growth_per_screenshot": round((sock2 - sock0) / float(n + len(done_t) + fails2), 3)
                                 if None not in (sock0, sock2) else None}}
    res["pass"] = res["pass_serial"] and res["pass_fps2"]
    write_json("capture_latency.json", res)
    print(json.dumps({k: res[k] for k in ("serial", "fps2_60s", "server_socket_fds", "pass")}))
    return res


def cmd_xleak(c: VMClient, args) -> dict:
    """Call /screenshot until the server fails (or args.n calls) to find where the X client leak breaks it.

 Run right after `restart_server` so the count starts from a fresh server process. Afterwards the
 command waits for systemd (Restart=on-failure, RestartSec=5) to bring the unit back and records it.
 """
    limit = args.n or 600
    sock0 = _safe(lambda: server_x_sockets(c))
    calls_ok, first_fail, errors = 0, None, []
    t_start = time.time()
    for i in range(limit):
        try:
            r = c.get("/screenshot", timeout=15)
            if r.status_code == 200:
                calls_ok += 1
                continue
            first_fail = first_fail or {"call_index": i, "http": r.status_code, "body": r.text[:300]}
            errors.append("http %s" % r.status_code)
        except requests.RequestException as e:
            first_fail = first_fail or {"call_index": i, "error": str(e)[:300]}
            errors.append(type(e).__name__)
        if len(errors) >= 3:
            break
    t_fail = time.time()
    back_s = None
    while time.time() - t_fail < 90:
        time.sleep(1.0)
        try:
            if c.get("/screenshot", timeout=5).status_code == 200:
                back_s = round(time.time() - t_fail, 1)
                break
        except requests.RequestException:
            continue
    journal = _safe(lambda: (c.sh("journalctl -u osworld --no-pager -n 400 2>/dev/null | "
                                  "grep -E 'Maximum number of clients|Main process exited|Scheduled restart' | tail -6")
                             .get("output") or "").splitlines())
    res = {"measured_at": now_iso(), "socket_fds_at_start": sock0, "screenshots_ok_before_failure": calls_ok,
           "first_failure": first_fail, "errors": errors[:5], "seconds_to_failure": round(t_fail - t_start, 1),
           "server_back_after_s": back_s, "journal": journal,
           "socket_fds_after_restart": _safe(lambda: server_x_sockets(c)),
           "x_max_clients_note": "Xorg default LimitClients is 256; every /screenshot opens one X connection "
                                 "that the image's pyxcursor never closes"}
    write_json("x_client_leak.json", res)
    print(json.dumps(res)[:1500])
    return res


def cmd_leak_fix(c: VMClient, args) -> dict:
    """Candidate setup step: replace the image's server pyxcursor.py with the pinned OSWorld clone's copy.

 The clone's pyxcursor closes its display (close(), __del__, context manager); the image's never does,
 so each /screenshot leaks one X client. Only the running container's overlay changes, never the disk.
 The server is restarted through systemd (Restart=on-failure) and N screenshots are checked.
 """
    n = args.n or 300
    src = os.path.join(OSWORLD_ROOT, "desktop_env", "server", "pyxcursor.py")
    before = (c.sh("sha256sum /home/user/server/pyxcursor.py").get("output") or "").split()[:1]
    c.upload(src, "/home/user/server/pyxcursor.py")
    after = (c.sh("sha256sum /home/user/server/pyxcursor.py").get("output") or "").split()[:1]
    restart = cmd_restart_server(c, args)
    sock0 = server_x_sockets(c)
    codes: dict[str, int] = {}
    for _ in range(n):
        try:
            k = str(c.get("/screenshot", timeout=15).status_code)
        except requests.RequestException as e:
            k = type(e).__name__
        codes[k] = codes.get(k, 0) + 1
    sock1 = server_x_sockets(c)
    with open(src, "rb") as f:
        src_sha = sha256_bytes(f.read())
    res = {"measured_at": now_iso(), "image_pyxcursor_sha256": before[0] if before else None,
           "clone_pyxcursor_sha256": src_sha, "vm_pyxcursor_sha256_after": after[0] if after else None,
           "restart": restart, "screenshots": n, "http_codes": codes, "socket_fds_before": sock0,
           "socket_fds_after": sock1, "pass": codes.get("200") == n and sock1 is not None and sock0 is not None
           and sock1 - sock0 <= 2}
    write_json("x_client_leak_fix.json", res)
    print(json.dumps({k: res[k] for k in ("http_codes", "socket_fds_before", "socket_fds_after", "pass")}))
    return res


def dismiss_banners(c: VMClient) -> dict:
    """Open and close GNOME's message tray (Super+V, Escape): a standing banner moves into the tray."""
    code = ("import pyautogui, time; pyautogui.PAUSE=0; pyautogui.hotkey('super', 'v'); time.sleep(0.8); "
            "pyautogui.press('escape')")
    d = c.execute(["timeout", "-k", "0.5", "6", "/usr/bin/python3", "-c", code], timeout=10)
    time.sleep(1.0)
    return {"returncode": d.get("returncode"), "error": (d.get("error") or "")[-200:] or None}


def banner_card_bbox(img) -> Optional[list[int]]:
    """Bounding box of a GNOME notification card under the top bar, or None.

 A card (GNOME 42, Yaru) starts just below the top bar and its first text line sits about 25 px lower,
 so the strip y 34..48 across x 810..1110 is uniformly light only when a card is up: LibreOffice's
 maximized title bar puts its centred title text in that strip, and the wallpaper is dark.
 The returned box spans the light rows from y 30 down, for information only.
 """
    import numpy as np
    a = np.asarray(img.convert("L"), dtype=np.int32)[:, 810:1110]
    light = (a > 235).mean(axis=1)
    if not all(light[y] > 0.97 for y in range(34, 49)):
        return None
    y0 = next(y for y in range(30, 49) if light[y] > 0.97)
    y1 = y0
    while y1 + 1 < a.shape[0] and y1 < 200 and light[y1 + 1] > 0.5:
        y1 += 1
    return [810, y0, 300, y1 - y0 + 1]


def top_band_has_banner(c: VMClient) -> Optional[list[int]]:
    return banner_card_bbox(load_png(c.screenshot()))


def cmd_prep(c: VMClient, args) -> dict:
    """Candidate pre-setup steps (not in the sidecar): run BEFORE the sidecar setup,
 since restarting the server kills every process it launched (KillMode=control-group).
 1. leak fix: the clone's pyxcursor.py into /home/user/server, server restarted;
 2. stop snap-store's update notifier, whose critical banner holds GNOME's single banner slot;
 3. dismiss any standing banner through the message tray."""
    res: dict[str, Any] = {"measured_at": now_iso()}
    res["leak_fix"] = cmd_leak_fix(c, argparse.Namespace(n=20))
    res["banner_before"] = top_band_has_banner(c)
    res["stop_snap_store"] = (c.sh("pkill -f '/snap/snap-store/' ; pkill -x update-notifier; sleep 0.5; "
                                   "pgrep -a -f 'snap-store|update-notifier' | grep -v pgrep; true").get("output") or "")
    res["dismiss"] = []
    res["banner_after"] = top_band_has_banner(c)
    for attempt in range(3):  # the tray animation can take a moment; retry the toggle, poll up to 5 s each time
        if res["banner_after"] is None:
            break
        res["dismiss"].append(dismiss_banners(c))
        t0 = time.time()
        while time.time() - t0 < 5.0:
            res["banner_after"] = top_band_has_banner(c)
            if res["banner_after"] is None:
                break
            time.sleep(0.5)
    res["dismiss_attempts"] = len(res["dismiss"])
    res["ok"] = bool(res["leak_fix"].get("pass")) and res["banner_after"] is None
    write_json("prep.json", res)
    print(json.dumps({k: res[k] for k in ("banner_before", "banner_after", "dismiss_attempts", "ok")}))
    return res


def _safe(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except (requests.RequestException, ValueError) as e:
        return "error: %s" % str(e)[:200]


def cmd_restart_server(c: VMClient, args) -> dict:
    """Recover from the X client leak: kill the server worker; systemd (Restart=on-failure) restarts the unit."""
    sock0 = server_x_sockets(c)
    try:
        c.execute(["bash", "-c", "sleep 0.5; pkill -9 -f server/main.py"], timeout=5)
    except requests.RequestException:
        pass
    t0 = time.time()
    ok = False
    while time.time() - t0 < 60:
        time.sleep(1.0)
        try:
            if c.get("/screenshot", timeout=5).status_code == 200:
                ok = True
                break
        except requests.RequestException:
            continue
    res = {"measured_at": now_iso(), "socket_fds_before": sock0, "back_after_s": round(time.time() - t0, 1),
           "ok": ok, "socket_fds_after": server_x_sockets(c) if ok else None}
    write_json("server_restart.json", res)
    print(json.dumps(res))
    return res


# ---------------------------------------------------------------- op latency through /run_python

def latency_plans(col: str) -> dict[str, Callable[[int], dict]]:
    """The op plans of pointer_test.latency() (CalcWorld's scripts/probes), as /run_python requests."""
    state: dict[str, int] = {}

    def toggle(key, seq):
        state[key] = state.get(key, -1) + 1
        return seq[state[key] % len(seq)]

    return {
        "ping": lambda i: {"op": "ping"},
        "write_range": lambda i: {"op": "write_range", "args": {"sheet": "Orders", "top_left": "F1", "tsv": "Revenue"}},
        "fill_down": lambda i: {"op": "fill_down", "args": {"sheet": "Orders", "range": "F2:F13",
                                                            "formula": "=C2*%s2" % col}},
        "sort_range": lambda i: {"op": "sort_range", "args": {"sheet": "Orders", "range": "A1:F13", "key_column": "B",
                                                              "order": "ascending" if i % 2 else "descending",
                                                              "has_header": True}},
        "add_sheet": lambda i: {"op": "add_sheet", "args": {"name": "Tmp%03d" % i}},
        "show_sheet": lambda i: {"op": "show_sheet", "args": {"name": toggle("show", ["LatTmp", "Orders"])}},
        "rename_sheet": lambda i: {"op": "rename_sheet", "args": dict(zip(("old", "new"), toggle(
            "ren", [("LatTmp", "LatTmp2"), ("LatTmp2", "LatTmp")])))},
        "save_workbook": lambda i: {"op": "save_workbook"},
        "read_cells": lambda i: {"op": "read_cells", "args": {"range": "Orders!A1:F13", "what": "display"}},
        "get_view": lambda i: {"op": "get_view"},
        "cell_to_screen": lambda i: {"op": "cell_to_screen", "args": {"sheet": "Orders", "range": "%s1" % col}},
        "state_snapshot": lambda i: {"op": "state_snapshot"},
        "ui_rect": lambda i: {"op": "ui_rect", "args": {"name": "sheet_tabs"}},
        "heal": lambda i: {"op": "heal"},
    }


ACTION_TOOLS = ("write_range", "fill_down", "sort_range", "add_sheet", "show_sheet", "rename_sheet", "save_workbook")


def cmd_op_latency(c: VMClient, args) -> dict:
    n = args.n or 20  # 20 repetitions per tool
    seed = _seed_rec(args.seed)
    plans = latency_plans(seed["pointed_column"])
    c.calc("add_sheet", name="LatTmp")
    c.calc("show_sheet", name="Orders")
    out, k, errors = {}, 0, []
    for name, mk in plans.items():
        wall, opms = [], []
        for i in range(n):
            k += 1
            req = mk(k)
            r = c.calc(req["op"], **req.get("args", {}))
            if not r.get("ok"):
                errors.append({"op": name, "i": i, "error": r.get("error")})
            else:
                wall.append(r["_wall_ms"])
                opms.append(r.get("ms") or 0.0)
            if name in ("add_sheet", "show_sheet"):
                c.calc("show_sheet", name="Orders")
        out[name] = {"n": n, "n_ok": len(wall), "run_python_wall": summarise_ms(wall), "op_ms": summarise_ms(opms)}
        print("%-15s wall p50 %6.1f p95 %6.1f | op p50 %6.1f" % (
            name, out[name]["run_python_wall"]["p50_ms"] or -1, out[name]["run_python_wall"]["p95_ms"] or -1,
            out[name]["op_ms"]["p50_ms"] or -1))
    p95_ok = {t: (out[t]["run_python_wall"]["p95_ms"] or 1e9) < 1500 and out[t]["n_ok"] == n for t in ACTION_TOOLS}
    res = {"measured_at": now_iso(), "path": "host POST /run_python -> /usr/bin/python3 calc_ops.run (fresh process per call)",
           "ops": out, "errors": errors, "action_tools_p95_under_1500ms": p95_ok, "pass": all(p95_ok.values())}
    write_json("op_latency_run_python.json", res)
    return res


# ---------------------------------------------------------------- safety through the server 

RAW_UNO = r"""
import json, uno
local = uno.getComponentContext()
res = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
ctx = res.resolve("uno:socket,host=127.0.0.1,port=2002;urp;StarOffice.ComponentContext")
desk = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
en = desk.getComponents().createEnumeration()
doc = None
while en.hasMoreElements():
    cmp = en.nextElement()
    if cmp.getURL().endswith("/Orders.xlsx"):
        doc = cmp
sh = doc.Sheets.getByName("Orders")
out = {"controllers_locked": doc.hasControllersLocked()}
%s
print(json.dumps(out))
"""


def raw_uno(c: VMClient, body: str) -> dict:
    d = c.run_python(RAW_UNO % body, timeout=35)
    try:
        return json.loads((d.get("output") or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": (d.get("error") or d.get("output") or "")[-400:]}


def _big_tsv(tag: str) -> str:
    return "\n".join("\t".join("%s%d_%d" % (tag, r, cc) for cc in range(40)) for r in range(50))  # 2000 cells


def _clear_block(c: VMClient, top_left: str = "L1"):
    c.calc("write_range", sheet="Orders", top_left=top_left, tsv="\n".join("\t".join([""] * 40) for _ in range(50)))


def cmd_safety(c: VMClient, args) -> dict:
    res: dict[str, Any] = {"measured_at": now_iso()}
    move_pointer(c, *PARK_XY)
    c.calc("show_sheet", name="Orders")
    # ---- T1 SIGKILL mid-write, then heal on the next op
    rect = c.calc("cell_to_screen", sheet="Orders", range="H2")["rect"]
    t1 = None
    for delay in (0.8, 0.5, 0.3, 0.15):
        req = json.dumps({"op": "write_range", "args": {"sheet": "Orders", "top_left": "L1", "tsv": _big_tsv("k")},
                          "target": TARGET, "port": 2002, "lock_wait_s": 20})
        launch = c.execute(["bash", "-c", "setsid /usr/bin/python3 %s/calc_ops.py \"$1\" > /tmp/cw_t1.out 2>&1 & echo $!"
                            % CALC_OPS_VM_DIR, "x", req], timeout=10)
        pid = (launch.get("output") or "").strip()
        time.sleep(delay)
        c.execute(["kill", "-9", pid], timeout=10)
        marker = c.sh("cat /tmp/calcworld_calc_ops.lock.inflight 2>/dev/null").get("output") or ""
        if marker.strip():
            t1 = {"killed_after_s": delay, "pid": pid, "marker_after_kill": marker.strip()[:200]}
            break
        _clear_block(c)  # the write finished before the kill; clean up and retry sooner
    if t1 is None:
        res["T1_kill_mid_write"] = {"pass": False, "error": "write always finished before the kill (no in-flight marker)"}
    else:
        frozen = raw_uno(c, 'sh.getCellRangeByName("H2").setString("REPAINT")')
        time.sleep(0.6)
        shot_f = c.screenshot()
        ink_frozen = ink(load_png(shot_f), rect)
        rep = c.calc("get_view")  # any op heals first
        time.sleep(0.6)
        shot_h = c.screenshot()
        ink_healed = ink(load_png(shot_h), rect)
        after = raw_uno(c, 'out["partial"] = sum(1 for r in sh.getCellRangeByName("L1:AY50").getDataArray() for v in r if v != "")')
        again = c.calc("heal")
        healed = rep.get("healed") or {}
        t1.update({"controllers_locked_after_kill": frozen.get("controllers_locked"), "H2_ink_while_frozen": ink_frozen,
                   "next_op_healed": healed, "H2_ink_after_heal": ink_healed,
                   "controllers_locked_after_heal": after.get("controllers_locked"),
                   "partial_cells_written_by_killed_op": after.get("partial"), "explicit_heal_after": again.get("heal"),
                   "shot_frozen": save_png("safety_t1_frozen.png", shot_f),
                   "shot_healed": save_png("safety_t1_healed.png", shot_h)})
        t1["pass"] = bool(frozen.get("controllers_locked") and healed and healed.get("unlocked_controllers", 0) >= 1
                          and healed.get("left_undo_contexts", 0) >= 1 and ink_frozen == 0 and ink_healed > 0
                          and after.get("controllers_locked") is False)
        res["T1_kill_mid_write"] = t1
        _clear_block(c)
        c.calc("write_range", sheet="Orders", top_left="H2", tsv="")
    print("T1", res["T1_kill_mid_write"].get("pass"))
    # ---- T2a VM lock: a long write and a read started 0.3 s later, both through /run_python
    box: dict[str, Any] = {}

    def do(key, op, **kw):
        t0 = time.perf_counter()
        box[key] = c.calc(op, timeout=40, **kw)
        box[key + "_done"] = time.perf_counter() - t0 + (0.3 if key == "r" else 0.0)

    tw = threading.Thread(target=do, args=("w", "write_range"), kwargs={"sheet": "Orders", "top_left": "L1",
                                                                         "tsv": _big_tsv("w")})
    tr = threading.Thread(target=do, args=("r", "read_cells"), kwargs={"range": "Orders!L1:N3"})
    tw.start()
    time.sleep(0.3)
    tr.start()
    tw.join()
    tr.join()
    w, r = box["w"], box["r"]
    res["T2a_lock_through_server"] = {
        "write_ok": w.get("ok"), "write_op_ms": w.get("ms"), "write_done_s": round(box["w_done"], 2),
        "read_ok": r.get("ok"), "read_done_s": round(box["r_done"], 2), "read_lock_wait_ms": r.get("lock_wait_ms"),
        "read_tsv_head": (r.get("tsv") or "")[:80], "read_error": r.get("error"),
        "pass": bool(w.get("ok") and r.get("ok") and box["r_done"] >= box["w_done"] - 0.05
                     and "w0_0" in (r.get("tsv") or "") and (r.get("lock_wait_ms") or 0) > 200)}
    _clear_block(c)
    print("T2a", res["T2a_lock_through_server"]["pass"])
    # ---- T3 edit mode on 7.3 (README_VM Section 7: a11y state set handled, untested): a user cell edit in
    # progress is cancelled before a mutating op, and nothing typed lands
    d8 = c.calc("cell_to_screen", sheet="Orders", range="D8")
    click_at(c, *d8["center"])
    time.sleep(0.4)
    c.execute(["timeout", "-k", "0.5", "4", "/usr/bin/python3", "-c",
               "import pyautogui; pyautogui.PAUSE=0; pyautogui.write('TYPED_BY_USER', interval=0.01)"], timeout=10)
    time.sleep(0.5)
    before = (c.calc("get_view").get("view") or {}).get("edit_mode")
    shot_edit = c.screenshot()
    o = c.calc("write_range", sheet="Orders", top_left="H4", tsv="agent")
    time.sleep(0.3)
    d8_after = raw_uno(c, 'out["D8"] = sh.getCellRangeByName("D8").getString()').get("D8")
    c.execute(["timeout", "-k", "0.5", "4", "/usr/bin/python3", "-c",
               "import pyautogui; pyautogui.press('enter')"], timeout=10)
    time.sleep(0.4)
    d8_enter = raw_uno(c, 'out["D8"] = sh.getCellRangeByName("D8").getString()').get("D8")
    res["T3_edit_mode"] = {"edit_mode_before": before, "write_ok": o.get("ok"),
                           "cancelled_cell_edit": o.get("cancelled_cell_edit"), "D8_after": d8_after,
                           "D8_after_user_enter": d8_enter, "shot_editing": save_png("safety_t3_editing.png", shot_edit),
                           "pass": before is True and bool(o.get("ok")) and o.get("cancelled_cell_edit") is True
                           and "TYPED" not in (d8_after or "") and "TYPED" not in (d8_enter or "")}
    c.calc("write_range", sheet="Orders", top_left="H4", tsv="")
    print("T3", res["T3_edit_mode"]["pass"])
    # ---- in the VM: two graded-range writes back to back; neither state_after shows the other's effect
    box.clear()
    ta = threading.Thread(target=do, args=("a", "write_range"), kwargs={"sheet": "Orders", "top_left": "F1", "tsv": "ATOM_A"})
    tb = threading.Thread(target=do, args=("b", "write_range"), kwargs={"sheet": "Orders", "top_left": "F2", "tsv": "ATOM_B"})
    ta.start()
    tb.start()
    ta.join()
    tb.join()

    def f12(rep):
        vals = ((rep.get("state_after") or {}).get("ranges") or {}).get("Orders", {}).get("values") or []
        return [vals[0][5] if len(vals) > 0 and len(vals[0]) > 5 else None,
                vals[1][5] if len(vals) > 1 and len(vals[1]) > 5 else None]
    a_f, b_f = f12(box["a"]), f12(box["b"])
    first = "a" if (box["a"].get("lock_wait_ms") or 0) <= (box["b"].get("lock_wait_ms") or 0) else "b"
    first_vals = a_f if first == "a" else b_f
    other = "ATOM_B" if first == "a" else "ATOM_A"
    bad = c.calc("write_range", sheet="Orders", top_left="F3", tsv="=SUM(C2;C3)")
    res["atomic_state_after"] = {
        "a_F1_F2": a_f, "b_F1_F2": b_f, "first": first,
        "first_state_has_other_effect": other in first_vals,
        "failing_op_ok": bad.get("ok"), "failing_op_has_state_after": "state_after" in bad,
        "pass": bool(box["a"].get("ok") and box["b"].get("ok") and other not in first_vals
                     and not bad.get("ok") and "state_after" in bad)}
    c.calc("write_range", sheet="Orders", top_left="F1", tsv="\n\n")
    print("atomic_state_after", res["atomic_state_after"]["pass"])
    res["pass"] = all(v.get("pass") for v in res.values() if isinstance(v, dict))
    write_json("safety_through_server.json", res)
    return res


# ---------------------------------------------------------------- the oracle on the real image, and postconfig

def grade(result_path: str, seed: str, state_after: Optional[dict] = None) -> dict:
    """Grade with OSWorld's unmodified compare_table in this venv, imported as fixtures/validate_gold.py does."""
    cmd = [sys.executable, "-s", GRADER, result_path, seed]
    if state_after is not None:
        sp = result_path + ".state_after.json"
        with open(sp, "w") as f:
            json.dump(state_after, f)
        cmd.append(sp)
    env = dict(os.environ, CALC_OSWORLD_ROOT=OSWORLD_ROOT)
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, timeout=300)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": (p.stderr or p.stdout)[-800:]}


def _gold_plan(seed: str, path: str) -> list[dict]:
    """The oracle plan from the seed table: a = gold_plan, nofix = gold_plan_nofix, p = gold_plan
 without save_workbook (the postconfig Ctrl+S saves). Path c (the R-8 view and sheet tools) is built by the
 world's plan builder, ``src/build/calcworld_plot.py``, which only CalcWorld has."""
    rec = _seed_rec(seed)
    if path in ("a", "p", "nofix"):
        plan = rec["gold_plan_nofix"] if path == "nofix" else rec["gold_plan"]
        return [r for r in plan if r["op"] != "save_workbook"] if path == "p" else plan
    builder = os.path.join(WORLD, "src", "build", "calcworld_plot.py")
    if not os.path.exists(builder):
        raise SystemExit("vm_probe: oracle path %r needs %s" % (path, builder))
    sys.path.insert(0, os.path.dirname(builder))
    import calcworld_plot as CP  # the world's plan builder, unmodified
    return CP.gold_plan(CP.load_seeds()[seed], path=path)


def _oracle_op_tests(c: VMClient) -> list[dict]:
    tests = [({"op": "show_sheet", "args": {"name": "Nope"}}, False),
             ({"op": "rename_sheet", "args": {"old": "Summary", "new": "Orders"}}, False),
             ({"op": "rename_sheet", "args": {"old": "Summary", "new": "Bad/Name"}}, False),
             ({"op": "rename_sheet", "args": {"old": "Nope", "new": "X"}}, False),
             ({"op": "show_sheet", "args": {"name": "Orders"}}, True),
             ({"op": "get_view"}, True),
             ({"op": "show_sheet", "args": {"name": "Orders"}}, True)]  # fixtures/oracle_run.py OP_TESTS
    out = []
    for req, expect in tests:
        r = c.calc(req["op"], **req.get("args", {}))
        out.append({"op": req["op"], "args": req.get("args"), "expect_ok": expect, "ok": r.get("ok"),
                    "result": r.get("summary") or r.get("error"), "pass": r.get("ok") == expect})
    return out


_MUTATING_OPS = {"write_range", "fill_down", "sort_range", "add_sheet", "rename_sheet", "save_workbook"}


def cmd_oracle(c: VMClient, args) -> dict:
    seed, path = args.seed, args.path
    tag = "%s_%s" % (seed, path)
    setup = cmd_setup(c, args)
    plan = _gold_plan(seed, path)
    sc = _load_sidecar(seed)
    ops, last_state = [], None
    move_pointer(c, *PARK_XY)
    graded = _seed_rec(seed).get("graded_ranges")  # as the compiler sends it (None: the whole sheet)
    for i, req in enumerate(plan, start=1):
        args = dict(req["args"], graded=graded) if graded and req["op"] in _MUTATING_OPS else req["args"]
        r = c.calc(req["op"], **args)
        time.sleep(0.4)
        shot = save_png("oracle_%s_%02d_%s.png" % (tag, i, req["op"]), c.screenshot())
        ops.append({"i": i, "op": req["op"], "args": req["args"], "ok": r.get("ok"),
                    "summary": r.get("summary") or r.get("error"), "op_ms": r.get("ms"),
                    "wall_ms": round(r["_wall_ms"], 1), "return_code": r.get("_return_code"),
                    "healed": r.get("healed"), "state_after_present": "state_after" in r, "shot": shot})
        if "state_after" in r:
            last_state = r["state_after"]
        print("%s %d %-13s ok=%s wall=%.0f ms" % (tag, i, req["op"], r.get("ok"), r["_wall_ms"]))
    res: dict[str, Any] = {"seed": seed, "path": path, "measured_at": now_iso(), "setup_ok": setup["ok"], "ops": ops}
    if path == "c":
        res["op_tests"] = _oracle_op_tests(c)
    out_dir = os.path.join(EVIDENCE, "oracle", tag)
    os.makedirs(out_dir, exist_ok=True)
    if path == "p":
        res["sha_before_postconfig"] = sha256_bytes(c.fetch_file(VM_DOC))
        ctl = _setup_controller(c)
        t0 = time.time()
        res["postconfig_ok"] = bool(ctl.setup(sc["evaluator"]["postconfig"]))
        res["postconfig_s"] = round(time.time() - t0, 2)
        shot = c.screenshot()
        res["after_postconfig_shot"] = save_png("oracle_%s_after_postconfig.png" % tag, shot)
        view = c.calc("get_view").get("view") or {}
        res["dialog_after_postconfig"] = view.get("dialog")
        res["wmctrl_after_postconfig"] = (c.sh("wmctrl -l").get("output") or "").splitlines()
        res["sha_after_postconfig"] = sha256_bytes(c.fetch_file(VM_DOC))
        res["postconfig_saved_file"] = res["sha_after_postconfig"] != res["sha_before_postconfig"]
    data = c.fetch_file(VM_DOC)
    result_path = os.path.join(out_dir, "Orders.xlsx")
    with open(result_path, "wb") as f:
        f.write(data)
    res["result_file"] = os.path.relpath(result_path, WORLD)
    res["result_sha256"] = sha256_bytes(data)
    res["grade"] = grade(result_path, seed, last_state if path != "p" else None)
    g = res["grade"]
    res["pass"] = bool(all(o["ok"] for o in ops) and g.get("official") == 1.0
                       and g.get("per_rule") == [1] * len(g.get("rule_ids") or [1, 1, 1, 1])  # R0..Rn
                       and g.get("diagnostics_all_pass") and (path == "p" or g.get("state_after_matches_file"))
                       and (path != "c" or all(t["pass"] for t in res["op_tests"]))
                       and (path != "p" or (res["postconfig_saved_file"] and not res["dialog_after_postconfig"])))
    write_json("oracle_%s.json" % tag, res)
    print(json.dumps({"seed": seed, "path": path, "official": g.get("official"), "per_rule": g.get("per_rule"),
                      "diag": g.get("diagnostics_all_pass"), "state_after_match": g.get("state_after_matches_file"),
                      "pass": res["pass"]}))
    return res


# ---------------------------------------------------------------- RV7 A-24 reset check

RESET_MARKER = "/home/user/.calcworld_reset_marker"


def cmd_reset_marker(c: VMClient, args) -> dict:
    if args.step == "write":
        d = c.sh("date +%%s > %s && echo x >> /home/user/.config/libreoffice/4/user/calcworld_marker && "
                 "ls -la %s /home/user/.config/libreoffice/4/user/calcworld_marker" % (RESET_MARKER, RESET_MARKER))
        res = {"step": "write", "measured_at": now_iso(), "output": d.get("output"), "error": d.get("error")}
    else:
        d = c.sh("ls -la %s /home/user/.config/libreoffice/4/user/calcworld_marker 2>&1; true" % RESET_MARKER)
        out = d.get("output") or ""
        res = {"step": "check", "measured_at": now_iso(), "output": out,
               "marker_absent": "No such file" in out and out.count("No such file") == 2}
    path = os.path.join(EVIDENCE, "reset_marker.json")
    prev = json.load(open(path)) if os.path.exists(path) else {}
    prev[args.step] = res
    write_json("reset_marker.json", prev)
    print(json.dumps(res))
    return res

# ---------------------------------------------------------------- vm_notes.json assembly

QCOW2 = os.environ.get("CALCWORLD_VM_DIR", "var/tau2av_vm") + "/Ubuntu.qcow2"
EXTRA_FIELDS = {
    "qcow2": "{path, sha256, size_bytes, mtime}: the private disk copy the container mounts read only (host side)",
    "measured_at": "when this block was assembled from experiments/world/vm_evidence (ISO 8601 with offset)",
    "ui_rects_first_launch": "ui_rects in the first soffice launch after a fresh boot (two LibreOffice infobars "
                             "push the grid down 80 px); every episode starts from a fresh container",
    "e1_first_launch": "cell_to_screen(Orders!E1) in the first launch after a fresh boot",
    "screen": "/screen_size of the VM server",
    "tools": "presence of xdotool, wmctrl, gdbus, gsettings, notify-send, xwininfo, ImageMagick import, scrot",
    "server": "OSWorld server in the image: routes, source sha256, differences from the pinned clone",
    "hazards": "apparatus hazards found with the evidence file and the candidate mitigation",
}


def _ev(name: str) -> Any:
    path = os.path.join(EVIDENCE, name)
    return json.load(open(path)) if os.path.exists(path) else None


def _image_digest() -> Optional[str]:
    env = dict(os.environ, DOCKER_HOST=os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock"))
    p = subprocess.run(["docker", "image", "inspect", "happysixd/osworld-docker:latest", "--format",
                        "{{index .RepoDigests 0}} {{.Id}}"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       text=True, env=env)
    return p.stdout.strip() or None


def _qcow2_facts() -> dict:
    out = {"path": QCOW2}
    try:
        st = os.stat(QCOW2)
        out.update({"size_bytes": st.st_size, "mtime": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(st.st_mtime))})
    except OSError as e:
        out["error"] = str(e)
    side = os.path.join(os.path.dirname(QCOW2), "Ubuntu.qcow2.sha256")
    if os.path.exists(side):
        out["sha256"] = open(side).read().split()[0]
        out["sha256_source"] = side
    return out


def cmd_notes(c: Optional[VMClient], args) -> dict:
    """Assemble the world's data/world/vm_notes.json from its evidence files (no VM call). The schema and the
 measured_local block come from the notes measured off the image (experiments/world/vm_local/vm_notes.json)."""
    bundle_notes = json.load(open(LOCAL_NOTES))
    schema = json.loads(json.dumps(bundle_notes["schema"]))
    schema["fields"].update(EXTRA_FIELDS)
    col = (_ev("collect_vm_notes_run.json") or {}).get("measured_vm") or {}
    first = (_ev("collect_vm_notes_run_vm1_first_launch.json") or {}).get("measured_vm") or {}
    facts = _ev("facts.json") or {}
    sec = facts.get("sections", {})
    probe = (_ev("notify_probe_gdbus.json") or {}).get("result")
    blocked = (_ev("notify_probe_gdbus_blocked_by_update_banner.json") or {}).get("result")
    trials = _ev("notify_trials.json") or {}
    infobar = (_ev("notify_probe_infobar.json") or {}).get("result")
    cap = _ev("capture_latency.json") or {}
    cap0 = _ev("capture_latency_unpatched_server.json") or {}
    cur = _ev("cursor_in_frame.json") or {}
    lat = _ev("op_latency_run_python.json") or {}
    geo_first = _ev("geometry_first_launch.json") or {}
    uic_first = _ev("ui_check_first_launch.json") or {}
    leak = _ev("x_client_leak.json") or {}
    ends = _ev("endpoints.json") or {}

    def rect_union(rs):
        rs = [r for r in rs if r]
        if not rs:
            return None
        x0, y0 = min(r[0] for r in rs), min(r[1] for r in rs)
        x1, y1 = max(r[0] + r[2] for r in rs), max(r[1] + r[3] for r in rs)
        return [x0, y0, x1 - x0, y1 - y0]

    mask_used = rect_union([(probe or {}).get("mask_rect"), trials.get("mask_rect_padded_24")])
    e1_first = next((r for r in geo_first.get("cells", []) if r["cell"] == "E1"), None)
    m = {
        "measured_at": now_iso(),
        "image_digest": _image_digest(),
        "osworld_commit": "b138d348256078fa634fc3b73567a7337c793e6b (host clone third_party/OSWorld; the image runs "
                          "its own older server copy, see server)",
        "qcow2": _qcow2_facts(),
        "lo_version": col.get("lo_version"),
        "window_title": col.get("window_title"),
        "python3": col.get("python3"),
        "python3_uno": col.get("python3_uno"),
        "calc_ops_ping": col.get("calc_ops_ping"),
        "lo_behaviour": col.get("lo_behaviour"),
        "screenshot_local_grab": col.get("screenshot_local_grab"),
        "ui_rects": col.get("ui_rects"),
        "ui_rects_first_launch": uic_first.get("ui_rect") or first.get("ui_rects"),
        "e1": col.get("e1"),
        "e1_first_launch": None if not e1_first else {"rect": e1_first["rect"], "center": e1_first["reported_center_int"],
                                                      "aim": e1_first["aim"], "aim_frac": [0.5, 0.25]},
        "notify_check": col.get("notify_check"),
        "gnome_show_banners": col.get("gnome_show_banners"),
        "dbus_session_bus_address": col.get("dbus_session_bus_address"),
        "display": col.get("display"),
        "cursor_sprite": col.get("cursor_sprite"),
        "notify": {
            "gdbus": dict(probe or {}, **{
                "trials": {"n": trials.get("n"), "n_pass": trials.get("n_pass"),
                           "first_visible_ms": [t["first_visible_ms"] for t in trials.get("trials", [])],
                           "persisted_s": [t["persisted_s"] for t in trials.get("trials", [])],
                           "residual_after_close": [t["residual_after_close_rect"] for t in trials.get("trials", [])],
                           "union_banner_and_residual_rect": trials.get("union_banner_and_residual_rect"),
                           "mask_rect_padded_24": trials.get("mask_rect_padded_24"),
                           "source": "experiments/world/vm_evidence/notify_trials.json"},
                "notif_banner_rect": (probe or {}).get("banner_rect"),
                "mask_rect_used": mask_used,
                "blocked_while_update_banner_stands": {
                    "first_visible_ms": (blocked or {}).get("first_visible_ms"),
                    "banner_rect": (blocked or {}).get("banner_rect"),
                    "source": "experiments/world/vm_evidence/notify_probe_gdbus_blocked_by_update_banner.json"}}),
            "infobar": infobar,
        },
        "screen": facts.get("screen_size"),
        "tools": sec.get("tools"),
        "server": {
            "routes": [r["path"] for r in ends.get("declared_routes", [])],
            "source_sha256": ends.get("server_source_sha256"),
            "differs_from_clone": ["Xcursor not used as a context manager and pyxcursor.py has no close(): one X "
                                   "client leaks per /screenshot", "screen_size and window_size do not close their "
                                   "Xlib display", "open_file timeout message"],
            "run_python": "key return_code, 30 s timeout, /usr/bin/python3 on a temp file",
            "execute": "key returncode, 120 s timeout",
            "flask_debug_mode": True,
        },
        "host_side": {
            "screenshot_endpoint_latency_ms": {"serial_100": cap.get("serial"), "fps2_60s": cap.get("fps2_60s"),
                                               "unpatched_server_serial_100": cap0.get("serial"),
                                               "cause": "PNG encode at default compression in the server, about "
                                                        "586 ms of the 610 ms (evidence/capture_latency.json)"},
            "cursor_drawn_in_screenshot": {"n_pass": cur.get("n_pass"), "n": cur.get("n"),
                                           "max_err_px": max((p.get("err_px") or 0) for p in cur.get("points", [])) if cur.get("points") else None,
                                           "hotspot": (cur.get("points") or [{}])[0].get("hotspot"),
                                           "note": cur.get("note")},
            "run_python_latency_ms": {k: {"p50_ms": v["run_python_wall"]["p50_ms"], "p95_ms": v["run_python_wall"]["p95_ms"],
                                          "n": v["n"]} for k, v in (lat.get("ops") or {}).items()},
            "mask_rect_source": "data/world/vm_notes.json measured_vm.notify.gdbus.mask_rect_used",
        },
        "hazards": [
            {"id": "x_client_leak", "fact": "the image's /screenshot leaks one X client per call; after %s calls from a "
             "fresh server Xorg refuses clients, the server exits and systemd restarts it, killing soffice "
             "(KillMode=control-group)" % leak.get("screenshots_ok_before_failure"),
             "evidence": "evidence/x_client_leak.json", "mitigation": "upload the pinned clone's server/pyxcursor.py "
             "and restart the server before soffice starts (evidence/x_client_leak_fix.json)"},
            {"id": "update_banner", "fact": "snap-store posts a critical 'Software Updates Available to Download' "
             "banner within about 30 s of boot; while it stands, the B3 banner never shows",
             "evidence": "evidence/notify_probe_gdbus_blocked_by_update_banner.json",
             "mitigation": "stop snap-store and dismiss banners through the message tray before the episode (prep)"},
            {"id": "stale_window_origin", "fact": "right after launch and maximize, LibreOffice 7.3 reports screen "
             "coordinates 25 px too high (cell_to_screen and ui_rect) until the pointer moves inside its window",
             "evidence": "evidence/lo_window_offset_trigger.json",
             "mitigation": "park the pointer inside the window after setup and verify (settle)"},
            {"id": "first_launch_infobars", "fact": "the first soffice launch after a fresh boot shows two "
             "LibreOffice infobars (Get involved, Donate) that push the grid down 80 px",
             "evidence": "evidence/geometry_first_launch.json", "mitigation": "none needed for geometry (read live); "
             "record which layout the episode had"},
        ],
        "status": "measured on the real image (docs/; evidence under experiments/world/vm_evidence/",
    }
    notes = {"schema": schema, "measured_vm": m, "measured_local": bundle_notes["measured_local"]}
    with open(NOTES_PATH, "w") as f:
        json.dump(notes, f, indent=1)
    print(json.dumps({"written": os.path.relpath(NOTES_PATH, WORLD), "mask_rect_used": mask_used,
                      "image_digest": m["image_digest"]}))
    return notes


# ---------------------------------------------------------------- main (MAIN_MARKER)

def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--world", default=None, help="world name or folder (default: $DWO_WORLD, else calcworld)")
    ap.add_argument("--url", default=os.environ.get("CALCWORLD_VM_URL", "http://127.0.0.1:15000"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in COMMANDS:
        p = sub.add_parser(name)
        p.add_argument("--seed", default="s0")
        p.add_argument("--backend", default="gdbus", choices=["gdbus", "infobar"])
        p.add_argument("--n", type=int, default=0, help="sample count (0: the command's default)")
        p.add_argument("--step", default="write", choices=["write", "check"])
        p.add_argument("--path", default="a", help="oracle path: a, p, nofix (seed table) or c (CalcWorld's plan builder)")
    args = ap.parse_args(argv)
    if args.world:
        set_world(args.world)
    COMMANDS[args.cmd](VMClient(args.url), args)
    return 0


COMMANDS: dict[str, Callable[[VMClient, Any], dict]] = {
    "endpoints": cmd_endpoints, "setup": cmd_setup, "settle": cmd_settle, "kit": cmd_kit, "facts": cmd_facts, "collect": cmd_collect,
    "notify_probe": cmd_notify_probe, "notify_trials": cmd_notify_trials, "cursor": cmd_cursor,
    "pointer": cmd_pointer, "pointer_lane": cmd_pointer_lane, "geometry": cmd_geometry, "capture": cmd_capture,
    "xleak": cmd_xleak, "leak_fix": cmd_leak_fix, "prep": cmd_prep, "restart_server": cmd_restart_server, "op_latency": cmd_op_latency, "safety": cmd_safety,
    "oracle": cmd_oracle, "ui_check": cmd_ui_check, "notes": cmd_notes, "geom_stability": cmd_geom_stability, "reset_marker": cmd_reset_marker,
}

if __name__ == "__main__":
    sys.exit(main())
