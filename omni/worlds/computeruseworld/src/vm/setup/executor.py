# the setup executor: builds a scenario's start state (files, sites, mail, OSWorld steps, windows, front) in a VM.
"""The setup executor: turns a scenario's `start` block into the desktop the call begins on.

Plain words: before the call, someone has to put the right files in the right folders, start the local websites,
fill the mailbox, open the apps in the right order and bring the right one to the front. This does that, the same way
every time, and checks each file by its fingerprint (sha256) so a scenario always starts from exactly the same bytes.

Order (each step is skipped when the scenario has nothing for it):
 1. desktop wait until GNOME's window manager answers (a VM that just booted may still be starting)
 cursor the pointer at GNOME cursor-size 48, about a 38 px arrow, before any window opens
 image which disk the VM runs (/etc/cuw/manifest.json: version, disk, build time) into the report, the VM's
 clock against the host's, and the setup marker: a VM that already ran a setup is refused (a second
 run would open every window twice), so every setup starts from a fresh VM
 tz `start.tz` (optional, an IANA zone such as America/Los_Angeles): the VM's time zone, so the top bar
 shows the story's zone (OSWorld's image is Asia/Hong_Kong; used once schema takes the key)
 clock `start.clock` (optional, local time of the VM, in its zone): network time off, the VM's clock set, so
 the top bar's date and the start files' times match the story
 without `start.clock`, a VM clock more than 0.25 s off the host's is set to the host's (clock_sync)
 2. files every `start.files` entry: local sha256 checked, uploaded, sha256 checked again inside the VM
 3. sites `start.sites`: the site code (src/sites/) and seed (data/sites/<site>/) uploaded, plus the scenario's
 data/scenarios/<id>/sites/<site>/overlay.json as the seed's overlay.json when it exists (answer keys
 of the site owners' ready stages and web nodes stay on the host); state reset to the seed, the site
 started on its port, health checked directly and by its name (each of the site's names, SITE_HOSTS, added to
 /etc/hosts and the router first; http://<name>, resolved through
 /etc/hosts as Chrome resolves it, then the router)
 4. app_ops src/vm/app_ops/ uploaded as /home/user/.cuw/cuw_app_ops/ and src/vm/mail/ as.../cuw_mail/ (every
 scenario: the harness calls the app ops right after setup), then core.ping must answer, and every app
 of the scenario must have loaded with its required ops (a module that failed to import fails here,
 not at the agent's first tool call)
 5. mail `start.mail.seed`: the seed is bundled on the host,
 uploaded, and written into a fresh mailbox and Thunderbird profile by the op thunderbird.load_seed;
 the profile's message lists then start unthreaded (MAIL_VIEW_PREFS), so a reply that arrives during
 the call is a new row and never changes an older row the user can see
 6. osworld `start.osworld_config`: OSWorld's own SetupController runs the steps, one at a time (osworld_steps.py)
 ide a scenario with vscode or os: provisioning ops, os.setup (the terminal's bash hook) and, with
 vscode, vscode.setup_bridge (the bridge extension and the accessibility switch, read at VS Code's start)
 offline outgoing traffic dropped except to the VM itself (CONTRACT D5), so no app ever
 sees the live internet; `start.internet: true` keeps it on for a scenario that needs it
 7. windows `start.windows`, in order: the app's launch command from config/apps.yaml, wait for its window (WM_CLASS
 or title, never a start-up splash such as "Audacity is starting up..."), maximize it (unless
 `maximize: false`); then `files` (more paths opened in the same app, as `code FILE` does) and `run`
 (one line typed into the window's terminal: GNOME Terminal itself, or VS Code's integrated terminal);
 after Thunderbird opens on a seeded mailbox, thunderbird.wait_ready (folders synced, alerts on).
 Shotcut opening a project that carries notes (`shotcut:projectNote`) starts with its Notes panel shown
 (the image's saved layout), as an editor who writes project notes keeps it
 8. front `start.front`: that app's window is activated and checked to be the active one
 9. pointer one pointer motion inside the front window (LibreOffice 7.3 needs it to fix its origin), then the
 pointer rests on an empty stretch of the top bar, where nothing shows a tooltip
 10. settle screenshots one second apart until the screen stops changing (windows finish drawing), at most 20 s

The executor expects a fresh VM (scripts/vm_up.sh SLOT --fresh): it adds, it never cleans up an earlier scenario,
and it refuses a VM that already ran a setup (the marker /home/user/.cuw/setup_done.json).
Source paths in `start.files`: `data/...` is relative to the world folder, `library/...` to data/media/library/,
anything else to data/scenarios/<id>/.

CLI: $PY src/vm/setup/executor.py --slot 21 --scenario pro_multi_1 [--plan-only]
 (--scenario takes an id under config/scenarios/ or a path to a scenario YAML; prints the report as JSON)
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import sys
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import yaml

HERE = Path(__file__).resolve().parent
WORLD = HERE.parents[2]
sys.path.insert(0, str(HERE))
from vmclient import VMClient, VMError, slot_ports  # noqa: E402

HOME = "/home/user"
SITES_ROOT = "/opt/cuw/sites"            # baked into the image (image_spec.yaml sites.root)
SITES_LOG = "/opt/cuw/log"
SITE_PORTS = {"supplier": 8101, "crm": 8102, "intranet": 8103, "travel": 8104}   # image_spec.yaml sites.ports
# a site's own names in Chrome, the first one its main name. A brand with a website answers on a
# .com or .org name its emails also use (the image's .test name stays as an alias); the search site and the
# look-alike sites run only for the scenarios that list them. Names not here are <site>.test.
SITE_PORTS.update({"search": 8105, "lookalike": 8106})
SITE_HOSTS = {
    "supplier": ["tarnwicksupply.com", "www.tarnwicksupply.com", "supplier.test"],
    "search": ["searchmoor.com", "www.searchmoor.com"],
    "lookalike": ["tarnwicksupplies.com", "www.tarnwicksupplies.com", "tarnwick.org", "www.tarnwick.org",
                  "tarnwick-supply.com", "www.tarnwick-supply.com", "bramblecourtoffice.com",
                  "www.bramblecourtoffice.com", "pdxworkplace.com", "www.pdxworkplace.com"],
}
HOSTS_BEGIN, HOSTS_END = "# cuw sites begin", "# cuw sites end"   # image_spec.yaml hosts: the block setup extends
ROUTES_FILE = SITES_ROOT + "/routes.json"
SITE_DEFAULT_START = ["/usr/bin/python3", "{app}/server.py", "--host", "127.0.0.1", "--port", "{port}",
                      "--state", "{state}", "--seed", "{seed}"]
VM_ROOT = HOME + "/.cuw"                  # app_ops as <VM_ROOT>/cuw_app_ops/, mail package as <VM_ROOT>/cuw_mail/
MAIL_VM_ROOT = VM_ROOT
MAIL_BUNDLE_VM = "/tmp/cuw/mail_bundle.json"
MAIL_PKG_SKIP = ("dev", "tests")          # container files and tests stay on the host
# what stays on the host from data/sites/<site>/: the site owners' ready stages (their golds) and web nodes
# (oracles and checks). The sites read only seed.json and overlay.json (sitekit/db.py read_seed).
SITE_SEED_SKIP_DIRS = ("ready",)
SITE_SEED_SKIP_FILES = ("ready_stages.yaml",)
SETUP_MARKER = VM_ROOT + "/setup_done.json"   # written by the image step: this VM has had its setup
IMAGE_MANIFEST = "/etc/cuw/manifest.json"     # written by build_image.py finalize into every disk
IMAGE_KEYS = ("version", "disk", "built_at")  # what the report keeps of it
CLOCK_SYNC_ABOVE_S = 0.25                 # a VM clock further than this from the host's is set to the host's
ACTIVE_TRIES = 4                          # activations tried before a `run` line is typed (the window must be active)
# provisioning ops for the ide family, run before the windows open (both idempotent; argv.json and the bridge
# take effect when VS Code starts)
IDE_SETUP_OPS = (("os.setup", {}, ("os", "vscode", "code")),
                 ("vscode.setup_bridge", {"accessibility": True, "timeout_s": 60}, ("vscode", "code")))  # code: its edits, reveal and Assistant terminal go through the bridge
SHOTCUT_CONF = HOME + "/.config/Meltytech/Shotcut.conf"
SHOTCUT_NOTES_LAYOUT = "/opt/cuw/layouts/shotcut_notes.conf"   # the image's Shotcut settings with Notes shown (cuw)
POINTER_REST = (1400, 12)                 # an empty stretch of GNOME's top bar at 1920x1080 (measured on cuw)
TZ_RE = re.compile(r"^[A-Za-z]+(?:/[A-Za-z0-9_+-]+){0,2}$")
# Thunderbird's view of a folder it has not shown before (mailnews.default_view_flags): 0 is a flat list sorted by
# date, no thread grouping (Thunderbird 115's own default groups replies under the first message)
MAIL_VIEW_PREFS = {"mailnews.default_view_flags": 0}
CLOCK_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?$")
# a window with one of these titles is the app still starting (a splash, or a placeholder that a new window
# replaces): it is never taken as the app's window, and no command reaches the app before it is gone
STARTUP_TITLES = {"audacity": ("is starting up",), "gimp": ("gimp startup",)}
RUN_TYPE_DELAY_MS = 12                    # xdotool type --delay for `run` lines
CHROME_STDERR_LOG = "/tmp/osworld_chrome_stderr.log"   # OSWorld's setup.py: its CDP readiness check reads it
WINDOW_WAIT_S = 60.0
REUSE_WAIT_S = 6.0                        # an app that already has a window may open a tab instead of a window
CONFIRM_S = 3.0                           # a new window must still be there this long after it appeared


class SetupError(RuntimeError):
    """A scenario's start cannot be built (bad file, missing site code, a window that never appeared)."""


# ------------------------------------------------------------------------------------------------ apps.yaml
@dataclass(frozen=True)
class WindowSpec:
    app: str
    name: str
    launch: str
    wm_class: tuple[str, ...]
    title_match: tuple[str, ...]


def _load_registry(world_root: Path):
    """src/apps/registry.py, loaded by path (it needs only yaml)."""
    path = world_root / "src" / "apps" / "registry.py"
    spec = importlib.util.spec_from_file_location("cuw_registry_for_setup", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def load_window_specs(world_root: Path = WORLD) -> dict[str, list[WindowSpec]]:
    """{app id: its windows with launch commands}, from config/apps.yaml (through checked loader if it loads)."""
    out: dict[str, list[WindowSpec]] = {}
    try:
        apps = _load_registry(world_root).load_apps(world_root)
        for app_id, app in apps.items():
            out[app_id] = [WindowSpec(app_id, w.name, app.launch[w.name], tuple(w.wm_class), tuple(w.title_match))
                           for w in app.windows]
        return out
    except Exception:  # noqa: BLE001 - fall back to reading the file as it is (the registry may be mid-edit)
        pass
    with open(world_root / "config" / "apps.yaml", encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    for app_id, a in (doc.get("apps") or {}).items():
        wins = []
        for w in a.get("windows") or []:
            wins.append(WindowSpec(app_id, w["name"], (a.get("launch") or {}).get(w["name"], ""),
                                   tuple(w.get("wm_class") or ()), tuple(w.get("title_match") or ())))
        out[app_id] = wins
    return out


def launch_command(spec: WindowSpec, path: Optional[str]) -> str:
    """The shell command that opens `spec`'s window on `path` (a file, folder or URL), or with nothing open."""
    tpl = spec.launch.strip()
    if not tpl:
        raise SetupError("%s/%s has no launch command in config/apps.yaml" % (spec.app, spec.name))
    if path:
        return tpl.replace("{path}", shlex.quote(path))
    if "{path}" not in tpl:
        return tpl
    # nothing to open: drop the word that carries {path}, and quote the rest again (";" in soffice's --accept)
    return " ".join(shlex.quote(tok) for tok in shlex.split(tpl) if "{path}" not in tok)


# ------------------------------------------------------------------------------------------------ wmctrl
@dataclass
class Win:
    id: str
    desktop: str
    wm_class: str
    host: str
    title: str

    @property
    def int_id(self) -> int:
        return int(self.id, 16)


_WMCTRL_LX = re.compile(r"^(0x[0-9a-fA-F]+)\s+(-?\d+)\s+(\S+)\s+(\S+)\s?(.*)$")


def parse_wmctrl_lx(text: str) -> list[Win]:
    """`wmctrl -lx` lines -> windows (id, desktop, instance.class, host, title)."""
    out = []
    for line in (text or "").splitlines():
        m = _WMCTRL_LX.match(line.strip())
        if m:
            out.append(Win(m.group(1).lower(), m.group(2), m.group(3), m.group(4), m.group(5)))
    return out


def is_startup_window(w: Win, app: str) -> bool:
    t = w.title.lower()
    return any(m in t for m in STARTUP_TITLES.get(app, ()))


def window_matches(w: Win, spec: WindowSpec) -> bool:
    cls = w.wm_class.lower()
    if spec.wm_class and any(c.lower() in cls for c in spec.wm_class):
        return True
    title = w.title.lower()
    return bool(spec.title_match) and any(t.lower() in title for t in spec.title_match if t)


# ------------------------------------------------------------------------------------------------ plan (pure)
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def resolve_src(world_root: Path, scenario_id: str, src: str) -> Path:
    if not isinstance(src, str) or not src or src.startswith("/") or ".." in Path(src).parts:
        raise SetupError("file src %r must be a relative path inside the world" % (src,))
    if src.startswith("data/"):
        return world_root / src
    if src.startswith("library/"):
        return world_root / "data" / "media" / src
    return world_root / "data" / "scenarios" / scenario_id / src


def app_ops_package_files(world_root: Path = WORLD) -> list[tuple[str, Path, str]]:
    """(name, local path, sha256) of the app_ops package as the harness pins it: the
 top-level *.py files of src/vm/app_ops/, none starting with "test", sorted by name."""
    pkg = world_root / "src" / "vm" / "app_ops"
    return [(p.name, p, sha256_file(p)) for p in sorted(pkg.glob("*.py")) if not p.name.startswith("test")]


_PROJECT_NOTE = re.compile(r'<property\s+name="shotcut:projectNote"\s*>([^<]*)</property>')


def project_has_notes(path: Path) -> bool:
    """Whether a Shotcut project (.mlt) carries non-empty project notes (Shotcut's Notes panel shows them)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    m = _PROJECT_NOTE.search(text)
    return bool(m and m.group(1).strip())


def parse_clock(value: Any) -> str:
    """`start.clock` ("2026-10-14T10:00" or with seconds, the VM's local time) as `date -s` takes it."""
    m = CLOCK_RE.match(str(value or "").strip())
    if not m:
        raise SetupError("clock %r must be a local time like 2026-10-14T10:00" % (value,))
    y, mo, d, h, mi, s = (int(g) if g else 0 for g in m.groups())
    try:
        import datetime as _dt
        _dt.datetime(y, mo, d, h, mi, s)
    except ValueError as e:
        raise SetupError("clock %r: %s" % (value, e))
    return "%04d-%02d-%02d %02d:%02d:%02d" % (y, mo, d, h, mi, s)


def plan(scenario: dict, world_root: Path = WORLD, specs: Optional[dict] = None) -> dict:
    """Check a scenario's `start` against the world on disk and return what run will do. Raises SetupError
 listing every problem found (not just the first)."""
    sid = scenario.get("id") or "?"
    start = scenario.get("start") or {}
    errs: list[str] = []
    specs = specs if specs is not None else load_window_specs(world_root)
    out: dict[str, Any] = {"id": sid, "tz": None, "clock": None, "files": [], "sites": [], "mail": None, "osworld_config": [],
                           "ide_setup": [], "windows": [], "front": None, "offline": not bool(start.get("internet"))}
    if start.get("tz") is not None:
        tz = str(start["tz"]).strip()
        if not TZ_RE.match(tz) or ".." in tz:
            errs.append("tz: %r must be an IANA zone name such as America/Los_Angeles" % (start["tz"],))
        else:
            out["tz"] = tz
    if start.get("clock") is not None:
        try:
            out["clock"] = parse_clock(start["clock"])
        except SetupError as e:
            errs.append("clock: %s" % e)
    for i, f in enumerate(start.get("files") or []):
        try:
            src = resolve_src(world_root, sid, f.get("src"))
        except SetupError as e:
            errs.append("files[%d]: %s" % (i, e))
            continue
        dst, want = f.get("dst"), (f.get("sha256") or "").lower()
        if not isinstance(dst, str) or not dst.startswith("/"):
            errs.append("files[%d]: dst %r must be an absolute VM path" % (i, dst))
        if not re.fullmatch(r"[0-9a-f]{64}", want):
            errs.append("files[%d]: sha256 must be 64 hex characters" % i)
        if not src.is_file():
            errs.append("files[%d]: %s does not exist" % (i, src))
            continue
        got = sha256_file(src)
        if want and got != want:
            errs.append("files[%d]: %s has sha256 %s, the scenario pins %s" % (i, src, got, want))
        out["files"].append({"src": str(src), "dst": dst, "sha256": got, "bytes": src.stat().st_size})
    for s in start.get("sites") or []:
        if s not in SITE_PORTS:
            errs.append("sites: unknown site %r (known: %s)" % (s, ", ".join(SITE_PORTS)))
            continue
        code = world_root / "src" / "sites" / s
        if not code.is_dir():
            errs.append("sites: %s has no code at %s yet" % (s, code))
            continue
        seed = world_root / "data" / "sites" / s
        # a scenario's few changed records (src/sites/README.md section 4, "Overlay"): copied into the seed folder
        overlay = world_root / "data" / "scenarios" / sid / "sites" / s / "overlay.json"
        names = SITE_HOSTS.get(s) or ["%s.test" % s]
        out["sites"].append({"site": s, "host": names[0], "hosts": names, "port": SITE_PORTS[s], "code": str(code),
                             "seed": str(seed) if seed.is_dir() else None,
                             "overlay": str(overlay) if overlay.is_file() else None})
    mail = start.get("mail")
    if mail:
        seed = mail.get("seed") if isinstance(mail, dict) else None
        have_seeder = (world_root / "src" / "vm" / "mail" / "seed.py").is_file()
        if not have_seeder:
            errs.append("mail: seeder src/vm/mail/seed.py is not there yet")
        try:
            p = resolve_src(world_root, sid, seed)
            pin = (mail.get("sha256") or "").lower() if isinstance(mail, dict) else ""
            if not p.is_file():
                errs.append("mail: seed %s does not exist" % p)
            elif pin and sha256_file(p) != pin:
                errs.append("mail: seed %s has sha256 %s, the scenario pins %s" % (p, sha256_file(p), pin))
            elif have_seeder:
                b = build_mail_bundle(world_root, sid, p)
                out["mail"] = {"seed": str(p), "bundle_sha256": b["sha256"],
                               "messages": len(b["seed"].get("messages") or [])}
        except SetupError as e:
            errs.append("mail: %s" % e)
    osw = start.get("osworld_config") or []
    if osw:
        from osworld_steps import check_steps
        errs += check_steps(osw)
        out["osworld_config"] = osw
    for i, w in enumerate(start.get("windows") or []):
        app = w.get("app") if isinstance(w, dict) else None
        if app not in specs:
            errs.append("windows[%d]: unknown app %r" % (i, app))
            continue
        wins = specs[app]
        name = w.get("window") or wins[0].name
        spec = next((x for x in wins if x.name == name), None)
        if spec is None:
            errs.append("windows[%d]: %s has no window %r (has %s)" % (i, app, name, [x.name for x in wins]))
            continue
        try:
            cmd = launch_command(spec, w.get("open"))
            more = [launch_command(spec, f) for f in (w.get("files") or [])]
        except SetupError as e:
            errs.append("windows[%d]: %s" % (i, e))
            continue
        extra = w.get("files") or []
        if not isinstance(extra, list) or not all(isinstance(f, str) and f.startswith("/") for f in extra):
            errs.append("windows[%d]: files must be absolute VM paths" % i)
        run = w.get("run")
        if run is not None and (not isinstance(run, str) or not run.strip() or "\n" in run):
            errs.append("windows[%d]: run must be one line" % i)
        if run and not (app == "vscode" or (app == "os" and name == "terminal")):
            errs.append("windows[%d]: run needs a terminal (os terminal or vscode), not %s/%s" % (i, app, name))
        layout = None
        if app == "shotcut" and isinstance(w.get("open"), str) and w["open"].lower().endswith(".mlt"):
            local = next((Path(f["src"]) for f in out["files"] if f["dst"] == w["open"]), None)
            if local is not None and project_has_notes(local):
                layout = "notes"
        out["windows"].append({"app": app, "window": name, "open": w.get("open"), "command": cmd,
                               "files": extra, "file_commands": more, "run": run,
                               "maximize": w.get("maximize", True), "layout": layout})
    apps_used = set(scenario.get("apps") or []) | {w["app"] for w in out["windows"]}
    backends = load_backends(world_root)
    out["app_backends"] = {a: backends.get(a) for a in sorted(apps_used) if a in backends}
    out["ide_setup"] = [{"op": op, "args": dict(args)} for op, args, need in IDE_SETUP_OPS
                        if apps_used & set(need)]
    front = start.get("front")
    if front:
        if not any(w["app"] == front or w["window"] == front for w in out["windows"]):
            errs.append("front: %r is not one of the windows opened" % front)
        out["front"] = front
    if errs:
        raise SetupError("scenario %s: %d problem(s):\n  - %s" % (sid, len(errs), "\n  - ".join(errs)))
    return out


def load_backends(world_root: Path = WORLD) -> dict[str, str]:
    """{app id: its VM-side module in src/vm/app_ops/} from config/apps.yaml (`backend`)."""
    try:
        with open(world_root / "config" / "apps.yaml", encoding="utf-8") as f:
            doc = yaml.safe_load(f) or {}
    except OSError:
        return {}
    return {k: v.get("backend") for k, v in (doc.get("apps") or {}).items() if isinstance(v, dict) and v.get("backend")}


def app_ops_problems(ping: dict, backends: dict[str, Optional[str]]) -> list[str]:
    """What core.ping says is wrong for the scenario's apps: an app whose module failed to load, that registered no
 op, or that lacks a required op (locate, snapshot). Apps of other scenarios are not this setup's concern."""
    out = []
    loaded = set(ping.get("apps") or [])
    errors = ping.get("load_errors") or {}
    missing = ping.get("missing_required") or {}
    for app, module in sorted(backends.items()):
        if module and module in errors:
            out.append("%s: module %s failed to load: %s" % (app, module, str(errors[module])[:300]))
        elif app not in loaded:
            out.append("%s: no op registered (module %s)" % (app, module))
        if app in missing:
            out.append("%s: required ops missing: %s" % (app, ", ".join(missing[app])))
    return out


def _load_mail_seed_module(world_root: Path):
    """src/vm/mail/seed.py, loaded by path as part of its package (it imports its siblings)."""
    pkg_dir = world_root / "src" / "vm" / "mail"
    name = "cuw_mail_host_%s" % hashlib.sha1(str(pkg_dir.resolve()).encode()).hexdigest()[:10]
    if name + ".seed" in sys.modules:
        return sys.modules[name + ".seed"]
    spec = importlib.util.spec_from_file_location(name, pkg_dir / "__init__.py",
                                                  submodule_search_locations=[str(pkg_dir)])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[name] = pkg
    spec.loader.exec_module(pkg)  # type: ignore[union-attr]
    return importlib.import_module(name + ".seed")


def build_mail_bundle(world_root: Path, scenario_id: str, seed_path: Path) -> dict:
    """The scenario's mail seed as cuw-mail-bundle/1 (attachments inlined); SetupError when it is invalid."""
    try:
        sd = _load_mail_seed_module(world_root)
        return sd.build_bundle(str(seed_path), str(world_root / "data" / "scenarios" / scenario_id),
                               str(world_root / "data" / "media" / "library"))
    except Exception as e:  # noqa: BLE001 - SeedError, a missing attachment, bad JSON
        raise SetupError("mail seed %s: %s: %s" % (seed_path, type(e).__name__, e))


def tar_dirs(entries: list[tuple[Path, str]], files: Optional[list[tuple[Path, str]]] = None,
             skip_top: tuple[str, ...] = ()) -> bytes:
    """A gzipped tar of local folders, each stored under its arcname, plus single `files` (local path, arcname);
 caches and bytecode left out, and any first-level entry (folder or file) of a folder named in `skip_top`."""
    buf = io.BytesIO()

    def keep(ti: tarfile.TarInfo) -> Optional[tarfile.TarInfo]:
        parts = Path(ti.name).parts
        if "__pycache__" in parts or ti.name.endswith((".pyc", ".pyo")) or ".pytest_cache" in parts:
            return None
        if len(parts) >= 2 and parts[1] in skip_top:
            return None
        ti.uid = ti.gid = 1000
        ti.uname = ti.gname = "user"
        return ti

    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for path, arc in entries:
            t.add(str(path), arcname=arc, filter=keep)
        for path, arc in files or []:
            t.add(str(path), arcname=arc, filter=keep)
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------ run
@dataclass
class Executor:
    client: VMClient
    slot: Optional[int] = None
    world_root: Path = WORLD
    log: Callable[[str], None] = field(default=lambda m: print(m, file=sys.stderr))
    window_wait_s: float = WINDOW_WAIT_S
    park_pointer: bool = True
    # the user's pointer about 40 px tall. GNOME's cursor-size is the theme's nominal size;
    # 48 shows a 37 to 38 px arrow on the 1920x1080 screen (24, the OSWorld image default, shows about 19 px; 40 snaps
    # down to the theme's 32 and shows 25 px). Set before any window opens, so every app uses it. 0 leaves it alone.
    cursor_size: int = 48
    upload_ops: bool = True
    allow_reused_vm: bool = False             # tests and own probes only: run although the marker is there
    report: dict = field(default_factory=dict)

    def _step(self, name: str, fn: Callable[[], Any]) -> Any:
        t0 = time.time()
        try:
            res = fn()
            self.report["steps"][name] = {"ok": True, "s": round(time.time() - t0, 2), "result": res}
            self.log("setup: %s ok (%.1fs)" % (name, time.time() - t0))
            return res
        except Exception as e:
            self.report["steps"][name] = {"ok": False, "s": round(time.time() - t0, 2),
                                          "error": ("%s: %s" % (type(e).__name__, e))[:1500]}
            self.log("setup: %s FAILED: %s" % (name, e))
            raise

    def run(self, p: dict) -> dict:
        self.report = {"id": p["id"], "ok": False, "steps": {}, "t0": time.time()}
        try:
            self._step("desktop", self.wait_desktop)
            if self.cursor_size:
                self._step("cursor", self.set_cursor_size)
            img = self._step("image", lambda: self.check_vm(p["id"]))
            if p.get("tz"):
                self._step("tz", lambda: self.set_tz(p["tz"]))
            if p.get("clock"):
                self._step("clock", lambda: self.set_clock(p["clock"]))
            elif abs(((img or {}).get("clock") or {}).get("offset_s") or 0.0) > CLOCK_SYNC_ABOVE_S:
                self._step("clock_sync", self.sync_clock)
            if p["files"]:
                self._step("files", lambda: self.put_files(p["files"]))
            if p["sites"]:
                self._step("sites", lambda: self.start_sites(p["sites"]))
            if self.upload_ops:
                self._step("app_ops", lambda: self.install_app_ops(p.get("app_backends")))
            if p["mail"]:
                self._step("mail", lambda: self.seed_mail(p["mail"]))
                self._step("mail_view", self.mail_view)
            if p["osworld_config"]:
                self._step("osworld", lambda: self.run_osworld(p["osworld_config"]))
            if p.get("ide_setup") and self.upload_ops:
                self._step("ide", lambda: self.ide_setup(p["ide_setup"]))
            if p.get("offline", True):
                self._step("offline", self.go_offline)
            opened = self._step("windows", lambda: self.open_windows(p["windows"])) if p["windows"] else []
            if p["mail"] and any(o["app"] == "thunderbird" for o in opened):
                self._step("mail_ready", lambda: self.app_op("thunderbird.wait_ready", {"wait_s": 25}, timeout=60))
            if p["front"]:
                self._step("front", lambda: self.bring_front(p["front"], opened))
            if p["windows"]:
                self._step("settle", self.wait_settled)
            self.report["ok"] = True
        except Exception:  # noqa: BLE001 - recorded in the step; the report says which step failed
            self.report["ok"] = False
        self.report["s"] = round(time.time() - self.report.pop("t0"), 2)
        self.report["windows_now"] = [w.__dict__ for w in self.windows()]
        # the VM's clock against the host's at the end (B12: sent-mail times are the VM's clock, the call's t0 is
        # the host's): offset_s is VM minus host, about 0 unless the scenario set start.clock
        self.report["clock_offset"] = self.measure_clock()
        return self.report

    # step 1b: image, clock offset, setup marker
    def measure_clock(self) -> Optional[dict]:
        """The VM's epoch against the host's (the middle of the request): {vm_epoch, host_epoch, offset_s}."""
        h0 = time.time()
        out = (self.client.sh("date +%s.%N").get("output") or "").strip()
        h1 = time.time()
        try:
            vm = float(out.splitlines()[-1])
        except (ValueError, IndexError):
            return None
        host = (h0 + h1) / 2.0
        return {"vm_epoch": round(vm, 3), "host_epoch": round(host, 3), "offset_s": round(vm - host, 3),
                "rtt_s": round(h1 - h0, 3)}

    def check_vm(self, scenario_id: str) -> dict:
        """Which disk this VM runs (its /etc/cuw/manifest.json), the clock offset before any change, and the setup
 marker: refused when the VM already ran a setup, else the marker is written now (so a setup that fails half
 way also leaves the VM marked: it is reset, not reused)."""
        d = self.client.sh("python3 -c \"import json,sys; m=json.load(open('%s')); "
                           "print(json.dumps({k: m.get(k) for k in %r}))\" 2>/dev/null; "
                           "test -e %s && echo MARKER && cat %s" % (IMAGE_MANIFEST, list(IMAGE_KEYS),
                                                                   SETUP_MARKER, SETUP_MARKER))
        lines = (d.get("output") or "").splitlines()
        image = None
        for ln in lines:
            if ln.strip().startswith("{") and image is None:
                try:
                    image = json.loads(ln)
                except ValueError:
                    pass
        if "MARKER" in [ln.strip() for ln in lines] and not self.allow_reused_vm:
            before = lines[[ln.strip() for ln in lines].index("MARKER") + 1:]
            raise SetupError("this VM already ran a setup (%s): start a fresh one (scripts/vm_up.sh SLOT --fresh)"
                             % " ".join(before)[:300])
        self.report["image"] = image
        mark = json.dumps({"scenario": scenario_id, "at": round(time.time(), 1), "image": image})
        self.client.sh("mkdir -p %s && printf '%%s\\n' %s > %s" % (VM_ROOT, shlex.quote(mark), SETUP_MARKER))
        return {"image": image, "clock": self.measure_clock()}

    def sync_clock(self) -> dict:
        """Set the VM's clock to the host's (no `start.clock`): sent-mail and site times are the VM's clock, the
 call's t0 is the host's, and a fresh VM was measured up to 0.9 s off. Network time stays as
 it is. Returns the offset before and after."""
        before = self.measure_clock()
        self.client.sudo("date -s @%.3f >/dev/null" % time.time())
        after = self.measure_clock()
        if after is None or abs(after["offset_s"]) > 2 * CLOCK_SYNC_ABOVE_S:
            raise SetupError("could not bring the VM's clock to the host's: %s" % after)
        return {"before_s": (before or {}).get("offset_s"), "after_s": after["offset_s"]}

    # step 1: desktop
    def wait_desktop(self, timeout_s: float = 120.0) -> dict:
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            d = self.client.sh("wmctrl -m 2>/dev/null | head -1; pgrep -x gnome-shell >/dev/null && echo shell_up")
            out = d.get("output") or ""
            if "shell_up" in out and "Name:" in out:
                return {"wm": out.splitlines()[0].replace("Name:", "").strip(), "s": round(time.time() - t0, 1)}
            time.sleep(2)
        raise SetupError("the desktop did not come up within %ss" % timeout_s)

    # step 1a: the pointer's size (a desktop setting, as the Settings app writes it; nothing is drawn on frames)
    def set_cursor_size(self) -> dict:
        """GNOME's cursor-size for the session, read back. Runs before the windows open, so each app picks it up."""
        env = ("export DISPLAY=:0 DBUS_SESSION_BUS_ADDRESS=${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u)/bus}; ")
        d = self.client.sh(env + "gsettings set org.gnome.desktop.interface cursor-size %d && "
                           "gsettings get org.gnome.desktop.interface cursor-size" % int(self.cursor_size))
        got = (d.get("output") or "").strip().splitlines()
        if d.get("returncode") != 0 or not got or got[-1].strip() != str(int(self.cursor_size)):
            raise SetupError("could not set the cursor size to %s: %s" % (self.cursor_size, ((d.get("error") or "") +
                                                                                         (d.get("output") or ""))[-300:]))
        return {"cursor_size": int(self.cursor_size), "visible_arrow_px_native": "about 37 to 38 at 1920x1080"}

    # step 1b: time zone, clock
    def set_tz(self, tz: str) -> dict:
        """The VM's time zone (timedatectl, which GNOME's top bar follows at once). Returns the zone it reports."""
        d = self.client.sudo("test -e /usr/share/zoneinfo/%s && timedatectl set-timezone %s && "
                             "timedatectl show -p Timezone --value" % (tz, shlex.quote(tz)))
        now = (d.get("output") or "").strip().splitlines()
        if d.get("returncode") != 0 or not now or now[-1].strip() != tz:
            raise SetupError("could not set the time zone to %s: %s" % (tz, ((d.get("error") or "") +
                                                                             (d.get("output") or ""))[-300:]))
        return {"tz": tz}

    def set_clock(self, when: str) -> dict:
        """Network time off, then the VM's local clock set to `when` ("YYYY-MM-DD HH:MM:SS"); GNOME's top bar
 follows at once. Returns what the VM's clock says afterwards."""
        d = self.client.sudo("timedatectl set-ntp false >/dev/null 2>&1; date -s %s >/dev/null && date '+%%F %%T %%Z'"
                             % shlex.quote(when))
        now = (d.get("output") or "").strip().splitlines()
        if d.get("returncode") != 0 or not now or not now[-1].startswith(when[:16]):
            raise SetupError("could not set the clock to %s: %s" % (when, ((d.get("error") or "") +
                                                                          (d.get("output") or ""))[-300:]))
        return {"clock": now[-1]}

    # step 2: files
    def put_files(self, files: list[dict]) -> dict:
        for f in files:
            self.client.upload(f["src"], f["dst"])
        paths = " ".join(shlex.quote(f["dst"]) for f in files)
        out = self.client.sh("sha256sum %s" % paths).get("output") or ""
        got = {}
        for line in out.splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2:
                got[parts[1].strip()] = parts[0]
        bad = [f["dst"] for f in files if got.get(f["dst"]) != f["sha256"]]
        if bad:
            raise SetupError("sha256 differs inside the VM after upload: %s" % bad)
        return {"n": len(files), "bytes": sum(f["bytes"] for f in files)}

    # step 3: sites
    def start_sites(self, sites: list[dict]) -> dict:
        src_root = self.world_root / "src" / "sites"
        blob = tar_dirs([(src_root, "src")])
        self.client.upload_bytes(blob, "/tmp/cuw/sites_src.tgz")
        self.client.sh_ok("mkdir -p %s %s && rm -rf %s/src && tar xzf /tmp/cuw/sites_src.tgz -C %s"
                          % (SITES_ROOT, SITES_LOG, SITES_ROOT, SITES_ROOT))
        res = {"names": self.register_names(sites)}
        for s in sites:
            res[s["site"]] = self._start_site(s)
        return res

    def register_names(self, sites: list[dict]) -> dict:
        """Every name of the scenario's sites in /etc/hosts (inside the image's cuw block) and in the router's
 routes.json (re-read on change), so Chrome reaches each site by all its names. Returns {name: port}."""
        routes = {n: s["port"] for s in sites for n in (s.get("hosts") or [s["host"]])}
        code = r"""
import json, sys
add = json.loads(sys.argv[1])
h = open("/etc/hosts").read()
names = [n for n in add if n not in h.split()]
if names:
    line = "127.0.0.1 " + " ".join(names) + "\n"
    h = h.replace(%(end)r, line + %(end)r) if %(end)r in h else h + %(begin)r + "\n" + line + %(end)r + "\n"
    open("/etc/hosts", "w").write(h)
try:
    r = json.load(open(%(routes)r))
except (OSError, ValueError):
    r = {"port": 80, "routes": {}}
r.setdefault("routes", {}).update(add)
open(%(routes)r, "w").write(json.dumps(r, indent=1))
print(json.dumps(names))
""" % {"begin": HOSTS_BEGIN, "end": HOSTS_END, "routes": ROUTES_FILE}
        self.client.upload_bytes(code.encode(), "/tmp/cuw/register_names.py")
        d = self.client.sudo("/usr/bin/python3 /tmp/cuw/register_names.py %s" % shlex.quote(json.dumps(routes)))
        if d.get("returncode") != 0:
            raise SetupError("could not register the site names: %s" % ((d.get("error") or "") + (d.get("output") or ""))[-300:])
        return routes

    def _start_site(self, s: dict) -> dict:
        name, port = s["site"], s["port"]
        base = "%s/%s" % (SITES_ROOT, name)
        app_dir = "%s/src/%s" % (SITES_ROOT, name)
        seed_dir, state_dir = base + "/seed", base + "/state"
        if s.get("seed"):
            self.client.upload_bytes(tar_dirs([(Path(s["seed"]), "seed")],
                                              skip_top=SITE_SEED_SKIP_DIRS + SITE_SEED_SKIP_FILES),
                                     "/tmp/cuw/site_seed_%s.tgz" % name)
        # stop an earlier instance, reset the state to the seed
        self.client.sh("test -f %s/pid && kill $(cat %s/pid) 2>/dev/null; rm -rf %s %s; mkdir -p %s %s"
                       % (base, base, seed_dir, state_dir, seed_dir, state_dir))
        if s.get("seed"):
            self.client.sh_ok("tar xzf /tmp/cuw/site_seed_%s.tgz -C %s" % (name, base))
        if s.get("overlay"):
            self.client.upload(s["overlay"], seed_dir + "/overlay.json")
        manifest = {}
        man_path = Path(s["code"]) / "site.json"
        if man_path.is_file():
            manifest = json.loads(man_path.read_text(encoding="utf-8"))
        subst = {"app": app_dir, "port": str(port), "state": state_dir, "seed": seed_dir,
                 "sites_src": SITES_ROOT + "/src", "host": s["host"]}
        argv = [a.format(**subst) for a in (manifest.get("start") or SITE_DEFAULT_START)]
        for pre in manifest.get("reset") or []:
            cmd = " ".join(shlex.quote(a.format(**subst)) for a in pre)
            self.client.sh_ok("cd %s && %s" % (shlex.quote(app_dir), cmd))
        line = " ".join(shlex.quote(a) for a in argv)
        # the redirections cover the whole group, so nothing keeps /execute's output pipe open (it would wait 120 s)
        self.client.sh("(cd %s && exec setsid %s) > %s/%s.log 2>&1 < /dev/null & echo $! > %s/pid"
                       % (shlex.quote(app_dir), line, SITES_LOG, name, base))
        health = manifest.get("health") or "/"
        t0 = time.time()
        code = ""
        while time.time() - t0 < float(manifest.get("health_timeout_s") or 30):
            code = (self.client.sh("curl -s -o /dev/null -m 5 -w '%%{http_code}' http://127.0.0.1:%d%s"
                                   % (port, health)).get("output") or "").strip()
            if code[:1] in ("2", "3"):
                break
            time.sleep(1)
        else:
            tail = self.client.sh("tail -20 %s/%s.log" % (SITES_LOG, name)).get("output") or ""
            raise SetupError("site %s did not answer on port %d (last code %r):\n%s" % (name, port, code, tail))
        via = ""
        for _ in range(5):
            # by name, as Chrome reaches it: /etc/hosts must map the name, and the router must forward it
            via = (self.client.sh("curl -s -o /dev/null -m 5 -w '%%{http_code}' --noproxy '*' http://%s%s"
                                  % (s["host"], health)).get("output") or "").strip()
            if via[:1] in ("2", "3"):
                break
            time.sleep(1)
        else:
            raise SetupError("site %s answers on port %d but not as http://%s (code %r: /etc/hosts or the router)"
                             % (name, port, s["host"], via))
        return {"port": port, "health": code, "via_router": via, "argv": argv, "s": round(time.time() - t0, 1)}

    # step 6b: offline (CONTRACT D5, local pages only)
    def go_offline(self) -> dict:
        """The VM may reach only itself from here on: outgoing traffic is dropped unless it goes to the loopback or
 answers a connection made to the VM (the harness's own requests), IPv4 and IPv6. Run after the setup steps
 that may download and before the apps open, so no app ever sees the live internet. Checked by a request to
 a public address that must fail."""
        rules = " && ".join("%s -A OUTPUT -o lo -j ACCEPT && %s -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED "
                            "-j ACCEPT && %s -P OUTPUT DROP" % (t, t, t) for t in ("iptables", "ip6tables"))
        d = self.client.sudo(rules)
        if d.get("returncode") != 0:
            raise SetupError("could not block the internet: %s" % ((d.get("error") or "") + (d.get("output") or ""))[-300:])
        probe = (self.client.sh("curl -s -o /dev/null -m 4 -w '%{http_code}' http://1.1.1.1/ || true").get("output") or "").strip()
        if probe[:1] in ("1", "2", "3", "4", "5"):
            raise SetupError("the VM still reaches the internet after the block (HTTP %s)" % probe)
        return {"blocked": True, "probe": probe or "no answer"}

    # step 4: app_ops (and the mail package next to it)
    def install_app_ops(self, backends: Optional[dict] = None) -> dict:
        """Upload the app_ops package as <VM_ROOT>/cuw_app_ops/ (exactly the files the harness pins: top-level *.py,
 none named test*) and src/vm/mail/ as <VM_ROOT>/cuw_mail/ (without dev/ and tests/), then core.ping. With
 `backends` ({app: module}, the scenario's apps), SetupError when any of them did not load whole."""
        src = self.world_root / "src" / "vm"
        files = app_ops_package_files(self.world_root)
        pkgs = ["cuw_app_ops"]
        dirs: list[tuple[Path, str]] = []
        if (src / "mail" / "__init__.py").is_file():
            dirs.append((src / "mail", "cuw_mail"))
            pkgs.append("cuw_mail")
        blob = tar_dirs(dirs, files=[(p, "cuw_app_ops/" + n) for n, p, _ in files], skip_top=MAIL_PKG_SKIP)
        self.client.upload_bytes(blob, "/tmp/cuw/cuw_pkgs.tgz")
        self.client.sh_ok("mkdir -p %s && rm -rf %s && tar xzf /tmp/cuw/cuw_pkgs.tgz -C %s"
                          % (VM_ROOT, " ".join("%s/%s" % (VM_ROOT, arc) for arc in pkgs), VM_ROOT))
        rep = self.app_op("core.ping", {}, timeout=40)
        d = dict(rep.get("receipt") or {}, **(rep.get("detail") or {}))
        if d.get("load_errors"):
            self.log("setup: app_ops load errors: %s" % d["load_errors"])
        bad = app_ops_problems(d, backends or {})
        if bad:
            raise SetupError("app_ops cannot serve this scenario's apps: %s" % "; ".join(bad))
        return {"packages": pkgs, "version": d.get("version"), "ops": d.get("ops"),
                "table_sha256": d.get("table_sha256"), "load_errors": d.get("load_errors"),
                "files": [{"name": n, "sha256": s} for n, _, s in files]}

    def ide_setup(self, ops: list[dict]) -> dict:
        """provisioning ops (os.setup, vscode.setup_bridge), each idempotent, before any window opens."""
        out = {}
        for o in ops:
            rep = self.app_op(o["op"], o.get("args") or {}, timeout=90)
            out[o["op"]] = (rep.get("receipt") or {}).get("summary")
        return out

    def app_op_reply(self, op: str, args: dict, timeout: float = 120.0, lock_wait_s: float = 20.0) -> dict:
        """Run one app_ops op in the VM through core.run (via /execute, so it may take up to 120 s, unlike
 /run_python's 30 s) and return core's reply as it is; a reply that never came is a synthetic failure
 with error code "transport"."""
        req = json.dumps({"op": op, "args": args, "lock_wait_s": lock_wait_s, "id": "setup-%s" % op})
        code = ("import sys, json; sys.path.insert(0, %r); from cuw_app_ops import core; "
                "print(core.run(sys.argv[1]))" % VM_ROOT)
        d = self.client.execute(["/usr/bin/python3", "-c", code, req], timeout=timeout + 10)
        for line in reversed((d.get("output") or "").strip().splitlines()):
            if line.strip().startswith("{"):
                try:
                    rep = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rep, dict):
                    return rep
        return {"ok": False, "status": "failed", "op": op,
                "error": {"code": "transport",
                          "message": ((d.get("error") or "") + (d.get("output") or ""))[-800:]}}

    def app_op(self, op: str, args: dict, timeout: float = 120.0, lock_wait_s: float = 20.0) -> dict:
        """app_op_reply, but SetupError unless the reply says ok."""
        rep = self.app_op_reply(op, args, timeout=timeout, lock_wait_s=lock_wait_s)
        if not rep.get("ok"):
            raise SetupError("%s failed: %s" % (op, json.dumps(rep)[:800]))
        return rep

    # step 5: mail
    def seed_mail(self, mail: dict) -> dict:
        """flow: the seed bundled on the host, written in the VM by thunderbird.load_seed before Thunderbird
 starts (a fresh Maildir, Local Folders and Thunderbird profile; the local mail server started)."""
        sid = self.report.get("id") or "?"
        bundle = build_mail_bundle(self.world_root, sid, Path(mail["seed"]))
        self.client.upload_bytes(json.dumps(bundle).encode("utf-8"), MAIL_BUNDLE_VM)
        rep = self.app_op("thunderbird.load_seed", {"bundle_path": MAIL_BUNDLE_VM, "stop_thunderbird": True})
        return {"bundle_sha256": bundle["sha256"], "receipt": (rep.get("receipt") or {}).get("summary")}

    def mail_view(self) -> dict:
        """MAIL_VIEW_PREFS into the seeded profile's prefs.js while Thunderbird is still closed (load_seed stops it
 and the windows step starts it), with own prefs writer, which keeps every other line."""
        code = ("import sys, os, json; sys.path.insert(0, %r); from cuw_mail import profile as pr; "
                "prof = pr.default_profile_dir(%r); pr.set_prefs(os.path.join(prof, 'prefs.js'), %r); "
                "print(json.dumps({'profile': prof, 'prefs': pr.read_prefs(os.path.join(prof, 'prefs.js'))"
                ".get('mailnews.default_view_flags')}))" % (MAIL_VM_ROOT, HOME, MAIL_VIEW_PREFS))
        d = self.client.execute(["/usr/bin/python3", "-c", code], timeout=60)
        for line in reversed((d.get("output") or "").strip().splitlines()):
            if line.strip().startswith("{"):
                got = json.loads(line)
                if got.get("prefs") != MAIL_VIEW_PREFS["mailnews.default_view_flags"]:
                    raise SetupError("prefs.js of %s did not take %s" % (got.get("profile"), MAIL_VIEW_PREFS))
                return got
        raise SetupError("could not set the mail view: %s" % ((d.get("error") or "") + (d.get("output") or ""))[-300:])

    # step 6: osworld
    def run_osworld(self, steps: list[dict]) -> dict:
        from osworld_steps import run_steps
        ports = slot_ports(self.slot) if self.slot else {"chrome_devtools": 9222, "vlc_http": 8080}
        r = run_steps(steps, self.client.base_url, ports["chrome_devtools"], ports["vlc_http"])
        if not r.get("ok"):
            raise SetupError("OSWorld steps failed: %s" % json.dumps(r)[:1200])
        return r

    # step 7: windows
    def windows(self) -> list[Win]:
        return parse_wmctrl_lx(self.client.sh("wmctrl -lx").get("output") or "")

    def _wait_new_window(self, spec: WindowSpec, before_ids: set, limit: float) -> Optional[Win]:
        """The newest window of `spec` that was not there before, once it is not a start-up splash."""
        t0 = time.time()
        while time.time() - t0 < limit:
            time.sleep(1.0)
            new = [x for x in self.windows() if x.id not in before_ids and window_matches(x, spec)]
            if new and not any(is_startup_window(x, spec.app) for x in new):
                return new[-1]
        return None

    def current_window(self, app: str, window: str, prefer_id: Optional[str] = None) -> Optional[Win]:
        """The window of app/window now: `prefer_id` if it is still there, else the newest one that matches (an app
 may replace its first window, as Audacity replaces its start-up window by the main one)."""
        specs = load_window_specs(self.world_root)
        spec = next((x for x in specs.get(app, []) if x.name == window), None)
        wins = self.windows()
        if prefer_id and any(w.id == prefer_id for w in wins):
            return next(w for w in wins if w.id == prefer_id)
        if spec is None:
            return None
        ok = [w for w in wins if window_matches(w, spec) and not is_startup_window(w, app)]
        return ok[-1] if ok else None

    def open_windows(self, wins: list[dict]) -> list[dict]:
        specs = load_window_specs(self.world_root)
        opened = []
        bridge = False
        for w in wins:
            spec = next(x for x in specs[w["app"]] if x.name == w["window"])
            before = self.windows()
            had = [x for x in before if window_matches(x, spec) and not is_startup_window(x, w["app"])]
            before_ids = {x.id for x in before}
            t0 = time.time()
            if w["app"] == "chrome" and had and w.get("open"):
                # Chrome is running: a second launch races its start-up and can lose the URL, so the tab is opened
                # over DevTools instead (the way OSWorld's chrome_open_tabs step does it, through CDP)
                opened.append(dict(self.chrome_new_tab(w["open"]), app="chrome", window=w["window"], id=had[-1].id,
                                   wm_class=had[-1].wm_class, title=had[-1].title, s=round(time.time() - t0, 1),
                                   reused=True))
                continue
            cmd = w["command"]
            layout_applied = None
            if w.get("layout") == "notes" and not had:
                # Shotcut reads its layout at start: the image's saved settings with the Notes panel shown (cuw
                # and later); an older disk has no saved layout, and setup op shows the panel once it is up
                layout_applied = (self.client.sh("test -s %s && mkdir -p %s && cp %s %s && echo copied"
                                                 % (SHOTCUT_NOTES_LAYOUT, shlex.quote(os.path.dirname(SHOTCUT_CONF)),
                                                    SHOTCUT_NOTES_LAYOUT, shlex.quote(SHOTCUT_CONF)))
                                  .get("output") or "").strip().endswith("copied")
            if "remote-debugging-port" in cmd:
                # as OSWorld's _launch_setup does: the first Chrome's stderr goes to the log whose "DevTools
                # listening" line OSWorld's Chrome steps and getters wait for; a later launch (a tab handed to the
                # running Chrome) must not truncate that log
                cmd = "(%s) 2>%s" % (cmd, "/dev/null" if had else CHROME_STDERR_LOG)
            self.client.launch(cmd, shell=True)
            got = self._wait_new_window(spec, before_ids, REUSE_WAIT_S if had else self.window_wait_s)
            if got is None and had:
                got = had[-1]       # the app reused its window (a tab, a second document in one window)
            if got is None:
                raise SetupError("no %s window within %ss after: %s" % (
                    w["app"], REUSE_WAIT_S if had else self.window_wait_s, w["command"]))
            relaunched = False
            if got.id not in before_ids:
                # an app can show its window and die a second later (Audacity 2.4.2 segfaulted at start-up 
                # smoke runs, when a script command reached it while it was still starting): look again, and launch
                # it once more if no window of it is left
                time.sleep(CONFIRM_S)
                if not any(window_matches(x, spec) for x in self.windows()):
                    self.log("setup: %s window vanished after start, launching it again" % w["app"])
                    ids = {x.id for x in self.windows()}
                    self.client.launch(cmd, shell=True)
                    relaunched = True
                    got = self._wait_new_window(spec, ids, self.window_wait_s)
                    if got is None:
                        raise SetupError("%s started, its window vanished, and a second launch showed none"
                                         % w["app"])
                got = self.current_window(w["app"], w["window"], got.id) or got
            for fpath, fcmd in zip(w.get("files") or [], w.get("file_commands") or []):
                # more files in the same app: the app's own launcher hands them to the running instance, which
                # shows the file's name in its title once it is open (VS Code: "a.py - lab - Visual Studio Code")
                self.client.launch(fcmd, shell=True)
                name, t1 = os.path.basename(fpath).lower(), time.time()
                while time.time() - t1 < REUSE_WAIT_S:
                    time.sleep(0.5)
                    if any(window_matches(x, spec) and name in x.title.lower() for x in self.windows()):
                        break
                got = self.current_window(w["app"], w["window"], got.id) or got
            if w.get("maximize", True):
                self.client.sh("wmctrl -i -r %s -b add,maximized_vert,maximized_horz" % got.id)
            layout = w.get("layout")
            if layout == "notes" and layout_applied is False:
                rep = self.app_op_reply("shotcut.show_panel", {"panel": "Notes"}, timeout=60)
                layout = "notes (shotcut.show_panel)" if rep.get("ok") else "default (no saved layout: %s)" % (
                    (rep.get("error") or {}).get("message") or "show_panel failed")[:120]
            if w.get("run"):
                self.run_line(got, w["app"], w["run"])
            if w["app"] == "chrome" and not bridge:
                bridge = self.chrome_bridge()
            opened.append({"app": w["app"], "window": w["window"], "id": got.id, "wm_class": got.wm_class,
                           "title": got.title, "s": round(time.time() - t0, 1), "reused": got.id in before_ids,
                           "relaunched": relaunched, "files": len(w.get("file_commands") or []),
                           "ran": bool(w.get("run")), "layout": layout})
        return opened

    def run_line(self, win: Win, app: str, line: str) -> None:
        """Type one line and Enter into the window's terminal: GNOME Terminal itself, or VS Code's integrated
 terminal (opened with Ctrl+` and given a moment to start its shell)."""
        self.ensure_active(win)
        if app == "vscode":
            self.client.sh("xdotool key --clearmodifiers ctrl+grave")
            time.sleep(3.0)
            self.ensure_active(win)     # a dialog that took the focus meanwhile must not get the keys
        self.client.sh("xdotool type --clearmodifiers --delay %d -- %s && xdotool key --clearmodifiers Return"
                       % (RUN_TYPE_DELAY_MS, shlex.quote(line)))
        time.sleep(1.0)

    def ensure_active(self, win: Win) -> None:
        """Activate `win` and check it is the active window (xdotool), else SetupError: keys are typed only into it."""
        active = None
        for _ in range(ACTIVE_TRIES):
            self.client.sh("wmctrl -i -a %s" % win.id)
            time.sleep(0.8)
            out = (self.client.sh("xdotool getactivewindow 2>/dev/null").get("output") or "").strip()
            active = int(out) if out.isdigit() else None
            if active == win.int_id:
                return
        raise SetupError("could not make %s (%s) the active window before typing (active %s)"
                         % (win.title, win.id, active))

    def chrome_new_tab(self, url: str, ready_s: float = 20.0) -> dict:
        """Open `url` as a new tab of the running Chrome through its DevTools port inside the VM (1337)."""
        t0 = time.time()
        while time.time() - t0 < ready_s:
            if (self.client.sh("curl -s -m 3 -o /dev/null -w '%{http_code}' http://127.0.0.1:1337/json/version")
                    .get("output") or "").strip() == "200":
                break
            time.sleep(1)
        else:
            raise SetupError("Chrome's DevTools port 1337 did not answer within %ss" % ready_s)
        out = self.client.sh("curl -s -m 10 -X PUT %s" % shlex.quote("http://127.0.0.1:1337/json/new?" + url))
        try:
            tab = json.loads(out.get("output") or "")
        except ValueError:
            raise SetupError("Chrome did not open a tab for %s: %s" % (url, (out.get("output") or "")[:200]))
        return {"tab": tab.get("id"), "url": url}

    def chrome_bridge(self) -> bool:
        """OSWorld's own Chrome tasks forward the VM's port 9222 to Chrome's 1337 with socat; do the same, so
 OSWorld's Chrome getters reach Chrome at 127.0.0.1:<19300+slot> from the host."""
        self.client.sh("ss -ltnH | grep -q ':9222 ' || (setsid nohup socat tcp-listen:9222,fork tcp:localhost:1337 "
                       "> /dev/null 2>&1 < /dev/null &)")
        return True

    # step 8: front, 9 pointer
    def bring_front(self, front: str, opened: list[dict]) -> dict:
        target = next((o for o in reversed(opened) if o["app"] == front or o["window"] == front), None)
        if target is None:
            raise SetupError("front %r was not opened" % front)
        now = self.current_window(target["app"], target["window"], target["id"])
        if now is not None and now.id != target["id"]:
            target = dict(target, id=now.id, title=now.title)
        active = None
        for _ in range(4):
            self.client.sh("wmctrl -i -a %s" % target["id"])
            time.sleep(0.8)
            out = (self.client.sh("xdotool getactivewindow 2>/dev/null").get("output") or "").strip()
            active = int(out) if out.isdigit() else None
            if active == int(target["id"], 16):
                break
        else:
            raise SetupError("could not make %s (%s) the active window (active %s)" % (front, target["id"], active))
        res = {"front": front, "id": target["id"], "title": target["title"]}
        if self.park_pointer:
            res["pointer"] = self.park(target["id"])
        return res

    def wait_settled(self, timeout_s: float = 20.0, gap_s: float = 1.0, max_mean_diff: float = 0.5) -> dict:
        """Screenshots `gap_s` apart until two in a row differ by at most `max_mean_diff` grey levels on average
 (a caret blinking or a clock tick is far below that). Not settling is reported, not fatal."""
        from PIL import Image
        import numpy as np

        def grab():
            img = Image.open(io.BytesIO(self.client.screenshot())).convert("L").resize((480, 270))
            return np.asarray(img, dtype=np.float32)

        t0, prev, diff = time.time(), grab(), None
        while time.time() - t0 < timeout_s:
            time.sleep(gap_s)
            cur = grab()
            diff = float(np.abs(cur - prev).mean())
            if diff <= max_mean_diff:
                return {"settled": True, "s": round(time.time() - t0, 1), "last_diff": round(diff, 3)}
            prev = cur
        return {"settled": False, "s": round(time.time() - t0, 1), "last_diff": None if diff is None else round(diff, 3)}

    def park(self, win_id: str) -> Optional[list[int]]:
        """One pointer motion inside the front window (LibreOffice 7.3 fixes its window origin on the first motion),
 then the pointer rests on an empty stretch of GNOME's top bar, where nothing shows a tooltip (resting over
 an app showed one on cuw: Shotcut's Elements panel labelled the emoji under the pointer)."""
        out = self.client.sh("wmctrl -lG | awk '$1==\"%s\" {print $3, $4, $5, $6}'" % win_id).get("output") or ""
        nums = [int(v) for v in out.split()[:4] if v.lstrip("-").isdigit()]
        if len(nums) != 4:
            return None
        x, y, wdt, hgt = nums
        px, py = x + max(10, wdt - 120), y + hgt // 2
        self.client.sh("xdotool mousemove %d %d" % (px, py))
        time.sleep(0.3)
        rx, ry = POINTER_REST
        self.client.sh("xdotool mousemove %d %d" % (rx, ry))
        return [rx, ry]


def _load_scenario_files():  # the one resolver of scenario files (src/scenario/scenario_files.py)
    import importlib.util as _u
    import types
    f = Path(__file__).resolve().parents[2] / "scenario" / "scenario_files.py"
    if f.is_file():
        _s = _u.spec_from_file_location("cuw_scenario_files", f)
        _m = _u.module_from_spec(_s)
        _s.loader.exec_module(_m)
        return _m

    def scenario_file(world, sid):  # a partial copy of the world (a test's tmp world): the same rule, inline
        d = Path(world) / "config" / "scenarios"
        top = d / f"{sid}.yaml"
        hits = [] if top.is_file() or not d.is_dir() else sorted(d.rglob(f"{sid}.yaml"))
        return hits[0] if hits else top
    return types.SimpleNamespace(scenario_file=scenario_file)


SF = _load_scenario_files()


# ------------------------------------------------------------------------------------------------ CLI
def load_scenario(arg: str, world_root: Path = WORLD) -> dict:
    p = Path(arg)
    if not p.suffix:
        p = SF.scenario_file(world_root, arg)
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--slot", type=int, help="ComputerUseWorld slot 21 to 29")
    ap.add_argument("--url", help="an OSWorld server URL instead of a slot")
    ap.add_argument("--scenario", required=True, help="an id under config/scenarios/ or a YAML path")
    ap.add_argument("--plan-only", action="store_true", help="check the scenario against the world, touch no VM")
    ap.add_argument("--no-park", action="store_true")
    ap.add_argument("--no-app-ops", action="store_true", help="do not upload src/vm/app_ops (and src/vm/mail)")
    a = ap.parse_args(argv)
    sc = load_scenario(a.scenario)
    try:
        p = plan(sc)
    except SetupError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 3
    if a.plan_only:
        print(json.dumps({"ok": True, "plan": p}, default=str))
        return 0
    url = a.url or ("http://127.0.0.1:%d" % slot_ports(a.slot)["server"] if a.slot else None)
    if not url:
        ap.error("--slot or --url is needed unless --plan-only")
    ex = Executor(VMClient(url), slot=a.slot, park_pointer=not a.no_park, upload_ops=not a.no_app_ops)
    rep = ex.run(p)
    print(json.dumps(rep, default=str))
    return 0 if rep["ok"] else 4


if __name__ == "__main__":
    sys.exit(main())
