# shared AI2-THOR launch helpers for the HomeWorld feasibility probes (runs in the homeworld env)
"""Start an AI2-THOR controller on one of the render paths tried on this VM.

Runs only inside the homeworld env (config/world.yaml paths.thor_python), never inside tau2av. The Unity builds
and logs live under paths.thor_home ($THOR_HOME), because ai2thor caches under ~/.ai2thor.

Render paths:
 cloud_nvidia CloudRendering platform, Vulkan on the NVIDIA ICD
 cloud_lvp CloudRendering platform, Vulkan on lavapipe (llvmpipe, CPU)
 xvfb_mesa Linux64 platform under a private Xvfb, Mesa software OpenGL (llvmpipe)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

try:  # the harness process
    from homeworld.sim import world_paths
except ImportError:  # the sidecar and the probes, with src/sim on sys.path
    import world_paths

THOR_HOME = str(world_paths.machine_path("thor_home"))
if any(_c.isspace() for _c in THOR_HOME):  # ai2thor splits the Unity command on spaces: use a space-free link
    import hashlib as _hl
    os.makedirs(THOR_HOME, exist_ok=True)
    _alias = "/tmp/dwo-thor-home-%d-%s" % (os.getuid(), _hl.sha1(THOR_HOME.encode()).hexdigest()[:12])
    if os.path.realpath(_alias) != os.path.realpath(THOR_HOME):
        try:
            os.remove(_alias)
        except FileNotFoundError:
            pass
        try:
            os.symlink(THOR_HOME, _alias)
        except FileExistsError:  # another sidecar made it at the same moment
            pass
    THOR_HOME = _alias
ICD_DIR = "/usr/share/vulkan/icd.d"
RUNS = world_paths.WORLD_ROOT / "experiments" / "world" / "feasibility"  # the probes' results

# Width fixed by the plan (768 px); 16:9 so frames match a phone or glasses camera.
WIDTH, HEIGHT = 768, 432


def set_home() -> None:
    """Point ai2thor's cache (~/.ai2thor) and Unity's Player.log (~/.config) at THOR_HOME."""
    os.makedirs(THOR_HOME, exist_ok=True)
    os.environ["HOME"] = THOR_HOME


def start_xvfb(display: int, width: int = 1280, height: int = 720) -> subprocess.Popen:
    """Private Xvfb with GLX on :display. -nolisten tcp, so no network port is opened."""
    lock = Path(f"/tmp/.X{display}-lock")
    if lock.exists():
        raise RuntimeError(f"display :{display} is taken")
    proc = subprocess.Popen(  # noqa: S603
        ["Xvfb", f":{display}", "-screen", "0", f"{width}x{height}x24", "-nolisten", "tcp", "+extension", "GLX", "-noreset"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(300):  # was 50 (5 s): at load 30 Xvfb took 6 s to come up and two live calls failed to start
        if Path(f"/tmp/.X11-unix/X{display}").exists():
            return proc
        if proc.poll() is not None:  # Xvfb exited (display taken in the gap): fail fast
            break
        time.sleep(0.1)
    proc.kill()
    raise RuntimeError(f"Xvfb :{display} did not come up")


def _reclaim_stale(d: int) -> None:
    """Remove our own lock and socket of an Xvfb that is gone (a killed sidecar leaves both behind; by
 they had used up:77 to:113). Locks of other users or of live processes are never touched."""
    lock, sock = Path(f"/tmp/.X{d}-lock"), Path(f"/tmp/.X11-unix/X{d}")
    try:
        if not lock.exists() or lock.stat().st_uid != os.getuid():
            return
        pid = int(lock.read_text().strip() or "0")
        os.kill(pid, 0)
        return  # alive
    except ProcessLookupError:
        pass
    except (OSError, ValueError):
        return
    for f in (lock, sock):
        try:
            if f.exists() and f.stat().st_uid == os.getuid():
                f.unlink()
        except OSError:
            pass


def free_display(start: int = 77) -> int:
    """First display number with no lock and no socket. Not atomic on its own: use ``start_xvfb_locked``."""
    for d in range(start, start + 40):
        _reclaim_stale(d)
        if not Path(f"/tmp/.X{d}-lock").exists() and not Path(f"/tmp/.X11-unix/X{d}").exists():
            return d
    raise RuntimeError("no free X display number")


# atomic display allocation. Two sidecars started together both saw :N free and collided
# ; the pick and the Xvfb start now happen under one flock, held until the X socket exists.
DISPLAY_LOCK = Path(os.environ.get("THOR_DISPLAY_LOCK") or world_paths.machine_path("scratch") / "thor_display.lock")


def start_xvfb_locked(start: int = 77, width: int = 1280, height: int = 720, tries: int = 6) -> tuple:
    """(display, Xvfb process). Pick a free display and start Xvfb on it while holding an exclusive flock, so
 parallel sidecars on this machine never pick the same number. A display that another user's X server takes
 in the gap is skipped."""
    import fcntl

    DISPLAY_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(DISPLAY_LOCK, "a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            d = start
            last = None
            for _ in range(tries):
                d = free_display(d)
                try:
                    return d, start_xvfb(d, width, height)
                except RuntimeError as e:
                    last = e
                    d += 1
            raise RuntimeError(f"no X display after {tries} tries: {last}")
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def make_controller(mode: str, width: int = WIDTH, height: int = HEIGHT, xvfb_display: int | None = None, **kw):
    """Return (controller, xvfb_proc_or_None). Extra kwargs go to Controller (scene, renderInstanceSegmentation...)."""
    set_home()
    from ai2thor.controller import Controller
    from ai2thor.platform import CloudRendering, Linux64

    xproc = None
    if mode == "cloud_nvidia":
        os.environ["VK_ICD_FILENAMES"] = f"{ICD_DIR}/nvidia_icd.json"
        plat = CloudRendering
        extra = {}
    elif mode == "cloud_lvp":
        os.environ["VK_ICD_FILENAMES"] = f"{ICD_DIR}/lvp_icd.json"
        plat = CloudRendering
        extra = {}
    elif mode == "xvfb_mesa":
        os.environ.pop("VK_ICD_FILENAMES", None)
        # Force Mesa's GLX vendor and the llvmpipe software rasteriser, never the NVIDIA GLX.
        os.environ["__GLX_VENDOR_LIBRARY_NAME"] = "mesa"
        os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
        os.environ["GALLIUM_DRIVER"] = "llvmpipe"
        sw, sh = max(1280, int(width)), max(720, int(height))  # the screen fits the frame (2x renders need 2560x1440)
        if xvfb_display is not None:
            d, xproc = xvfb_display, start_xvfb(xvfb_display, sw, sh)
        else:
            d, xproc = start_xvfb_locked(width=sw, height=sh)  # atomic (flock)
        plat = Linux64
        extra = {"x_display": f":{d}.0"}
    else:
        raise ValueError(mode)
    os.environ.setdefault("LP_NUM_THREADS", str(min(16, os.cpu_count() or 8)))
    try:
        c = Controller(platform=plat, width=width, height=height, **extra, **kw)
    except BaseException:
        if xproc:
            xproc.kill()
        raise
    return c, xproc


def stop(controller, xproc) -> None:
    try:
        controller.stop()
    except Exception:
        pass
    if xproc is not None:
        xproc.kill()
        xproc.wait(timeout=10)


def player_log_tail(n: int = 40) -> str:
    """Last lines of Unity's Player.log (where Vulkan and GL errors land)."""
    logs = sorted(Path(THOR_HOME, ".config", "unity3d").rglob("Player.log"), key=lambda p: p.stat().st_mtime)
    if not logs:
        return "(no Player.log)"
    return "\n".join(logs[-1].read_text(errors="replace").splitlines()[-n:])


def save_frame(arr, path: Path) -> None:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr).save(path)


def which(name: str) -> str | None:
    return shutil.which(name)


# Gaze helpers shared by the probes (and, later, the waypoint author).
def obj(meta, object_id: str) -> dict:
    return next(o for o in meta["objects"] if o["objectId"] == object_id)


def obj_centre(o: dict) -> dict:
    bb = o.get("axisAlignedBoundingBox") or {}
    return bb.get("center") or o["position"]


def at_centre(c, x: float = 0.5, y: float = 0.5) -> str | None:
    """Oracle query without rendering: object id under normalised image point (x right, y down)."""
    e = c.step(action="GetObjectInFrame", x=x, y=y, checkVisible=False, renderImage=False)
    return e.metadata["actionReturn"] if e.metadata["lastActionSuccess"] else None


def aim(c, pos: dict, target: dict, render: bool = False):
    """Teleport to pos and turn so the camera centre points at target (world xyz). Returns the event."""
    import math

    dx, dz = target["x"] - pos["x"], target["z"] - pos["z"]
    yaw = math.degrees(math.atan2(dx, dz)) % 360
    e = c.step(action="TeleportFull", x=pos["x"], y=pos["y"], z=pos["z"], rotation={"x": 0, "y": yaw, "z": 0}, horizon=0, standing=True, renderImage=False)
    if not e.metadata["lastActionSuccess"]:
        return e
    cam = e.metadata["cameraPosition"]
    hz = math.degrees(math.atan2(cam["y"] - target["y"], math.hypot(dx, dz)))  # positive horizon looks down
    hz = max(-30.0, min(60.0, hz))
    return c.step(action="TeleportFull", x=pos["x"], y=pos["y"], z=pos["z"], rotation={"x": 0, "y": yaw, "z": 0}, horizon=hz, standing=True, renderImage=render)


def find_view(c, object_id: str, dmin: float, dmax: float, reachable: list, prefer: float | None = None, max_tries: int = 40):
    """First reachable standpoint in [dmin, dmax] metres whose centre ray hits object_id. Returns (pos, dist) or (None, None).

 Tries at most max_tries standpoints, ordered by closeness to the preferred distance (each try is two
 teleports and one oracle query, about 0.1 to 0.5 s)."""
    import math

    o = obj(c.last_event.metadata, object_id)
    t = obj_centre(o)
    cands = []
    for p in reachable:
        d = math.hypot(p["x"] - t["x"], p["z"] - t["z"])
        if dmin <= d <= dmax:
            cands.append((abs(d - prefer) if prefer is not None else d, d, p))
    for _, d, p in sorted(cands, key=lambda r: r[0])[:max_tries]:
        e = aim(c, p, t)
        if e.metadata["lastActionSuccess"] and at_centre(c) == object_id:
            return p, d
    return None, None
