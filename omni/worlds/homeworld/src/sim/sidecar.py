# HomeWorld world interface and the JSON-lines client of the AI2-THOR sidecar
"""Talk to the AI2-THOR sidecar (``src/sim/thor_sidecar_main.py``) over stdin and stdout.

The harness process never imports ai2thor. ``ThorSidecarClient`` starts the sidecar under the homeworld interpreter
(``config/world.yaml`` paths.thor_python) with HOME on paths.thor_home (thor_common sets it) and exchanges one JSON
object per line. The same method set is implemented in process by ``fake.FakeWorld`` for offline calls and tests,
so the call loop never knows which world it drives.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any, Optional, Protocol

SIDECAR_MAIN = Path(__file__).resolve().parent / "thor_sidecar_main.py"
START_TIMEOUT_S = 240.0  # a dead Unity start blocks for 300 s inside ai2thor (FEASIBILITY gotcha 12)
CALL_TIMEOUT_S = 60.0


class World(Protocol):
    """What the call loop needs from a world (the real sidecar or the fake)."""

    kind: str

    def start(self, width: int = 1280, height: int = 720, visibility: float = 8.0, scene: Optional[str] = None,
                 fov: Optional[float] = None, **kw: Any) -> dict: ...
    def reset(self, scene: str, seed: Optional[int]) -> dict: ...
    def objects(self, types: Optional[list] = None) -> list: ...
    def pose(self, x: float, y: float, z: float, yaw: float, horizon: float, force: bool = False) -> dict: ...
    def render(self, path: str, quality: int = 95, fov: Optional[float] = None, yaw: Optional[float] = None,
                  horizon: Optional[float] = None, with_objects: bool = False) -> dict: ...
    def act(self, op: str, object_id: Optional[str] = None, **args: Any) -> dict: ...
    def set_overlay(self, items: list) -> dict: ...
    def reachable(self) -> list: ...
    def stop(self) -> None: ...


class SidecarError(RuntimeError):
    pass


class ThorSidecarClient:
    """JSON-lines client; one request in flight at a time (a lock), each with a timeout."""

    kind = "thor"

    def __init__(self, python: Optional[str] = None, main: Path = SIDECAR_MAIN, stderr_path: Optional[Path] = None) -> None:
        from homeworld.sim.world_paths import machine_path

        python = python or str(machine_path("thor_python"))
        if not Path(python).is_file():
            raise SidecarError(f"no AI2-THOR interpreter at {python} (config/world.yaml paths.thor_python)")
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}  # the sidecar needs no keys
        env["PYTHONNOUSERSITE"] = "1"
        env.setdefault("TMPDIR", str(machine_path("scratch")))
        env.setdefault("THOR_HOME", str(machine_path("thor_home")))
        self._stderr = open(stderr_path, "ab") if stderr_path else subprocess.DEVNULL
        self.proc = subprocess.Popen([python, "-s", "-u", str(main)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self._stderr, env=env, text=True, bufsize=1)
        self._lock = threading.Lock()
        self._n = 0
        self.versions: dict = {}

    def call(self, cmd: str, timeout_s: float = CALL_TIMEOUT_S, **kw: Any) -> dict:
        with self._lock:
            self._n += 1
            rid = self._n
            assert self.proc.stdin is not None and self.proc.stdout is not None
            self.proc.stdin.write(json.dumps({"id": rid, "cmd": cmd, **kw}) + "\n")
            self.proc.stdin.flush()
            box: dict = {}

            def _read() -> None:
                box["line"] = self.proc.stdout.readline()

            th = threading.Thread(target=_read, daemon=True)
            th.start()
            th.join(timeout_s)
            if th.is_alive():
                self.proc.kill()
                raise SidecarError(f"sidecar {cmd} timed out after {timeout_s} s")
            line = box.get("line") or ""
            if not line:
                raise SidecarError(f"sidecar exited during {cmd} (code {self.proc.poll()})")
            rep = json.loads(line)
            if rep.get("id") != rid:
                raise SidecarError(f"sidecar reply id {rep.get('id')} for request {rid}")
            return rep

    def _ok(self, cmd: str, **kw: Any) -> dict:
        rep = self.call(cmd, **kw)
        if not rep.get("ok"):
            raise SidecarError(f"{cmd}: {rep.get('error')}")
        return rep

    def start(self, width: int = 1280, height: int = 720, visibility: float = 8.0, scene: Optional[str] = None,
                 fov: Optional[float] = None, **kw: Any) -> dict:
        """Start the renderer with the call's defaults (ArchitecTHOR-Test-03, Ultra, vertical field of view 60, lazy
 poses: a pose is stored and taken in the next render's own step); the reply carries ``fov``."""
        args: dict = {"width": width, "height": height, "visibilityDistance": visibility}
        if scene and not procthor_ref(scene):  # a ProcTHOR home starts on the default scene; reset loads the house
            args["scene"] = scene
        if fov is not None:
            args["fieldOfView"] = float(fov)
        args.update(kw)
        rep = self._ok("start", timeout_s=START_TIMEOUT_S, **args)
        self.versions = rep.get("versions") or {}
        return rep

    def reset(self, scene: str, seed: Optional[int]) -> dict:
        ref = procthor_ref(scene) if isinstance(scene, str) else None
        if ref is not None:  # B1: a ProcTHOR home card (scene null, house_ref): the house JSON from the dataset
            return self._ok("reset", timeout_s=420.0, scene=procthor_house(ref), seed=seed)
        return self._ok("reset", scene=scene, seed=seed)

    def objects(self, types: Optional[list] = None) -> list:
        return self._ok("objects", types=types)["objects"]

    def pose(self, x: float, y: float, z: float, yaw: float, horizon: float, force: bool = False) -> dict:
        return self.call("pose", x=x, y=y, z=z, yaw=yaw, horizon=horizon, force=force)

    def place(self, object_id: str, on: str, offset: Optional[list] = None) -> dict:
        """Move an object onto a receptacle (SetObjectPoses); the reply's ``objectId`` is the object's new id (AI2-THOR
 ids encode the position)."""
        kw: dict = {"objectId": object_id, "on": on}
        if offset is not None:
            kw["offset"] = list(offset)
        return self.call("place", **kw)

    def warmup(self, poses: list, on_ids: Optional[list] = None, open_ids: Optional[list] = None, timeout_s: float = 600.0) -> dict:
        """Render the walk once with the given devices on (and opened), restore them, render again: Unity compiles the
 lit shader variants before the call instead of in it (3 to 4 s frames otherwise)."""
        return self._ok("warmup", timeout_s=timeout_s, poses=list(poses), on_ids=list(on_ids or []), open_ids=list(open_ids or []))

    def render(self, path: str, quality: int = 95, fov: Optional[float] = None, yaw: Optional[float] = None,
                  horizon: Optional[float] = None, with_objects: bool = False, masks: Optional[list] = None) -> dict:
        """One image, optionally with a temporary field of view and aim (the zoom) and the object metadata of the same
 step. A sidecar that ignores the extra keys leaves ``fov_applied`` out and the caller falls back. ``masks``
 (): object ids whose instance-mask boxes in this frame come back as ``masks``."""
        kw: dict = {"path": str(path), "quality": quality}
        if masks:
            kw["masks"] = list(masks)
        for k, v in (("fov", fov), ("yaw", yaw), ("horizon", horizon)):
            if v is not None:
                kw[k] = float(v)
        if with_objects:
            kw["with_objects"] = True
        return self._ok("render", **kw)

    def snapshot(self, rgb_path: str, mask_path: str, ids: list) -> dict:
        """Harness-only RGB still plus instance label mask (see the sidecar's snapshot command)."""
        return self.call("snapshot", rgb_path=str(rgb_path), mask_path=str(mask_path), ids=list(ids))

    def set_overlay(self, items: list) -> dict:
        """Replace the virtual fault cues drawn on every later frame (``overlay_draw`` items; [] clears them)."""
        return self._ok("set_overlay", items=list(items))

    def act(self, op: str, object_id: Optional[str] = None, **args: Any) -> dict:
        return self.call("act", op=op, objectId=object_id, args=args)

    def reachable(self) -> list:
        return self._ok("reachable")["positions"]

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                self.call("stop", timeout_s=30.0)
            except Exception:
                pass
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._stderr not in (None, subprocess.DEVNULL):
            self._stderr.close()


class AsyncWorld:
    """Every world call off the event loop (``asyncio.to_thread``), one at a time.

 The sidecar pipe takes one request at a time; an ``asyncio.Lock`` queues callers on the loop instead of
 blocking it, so the open microphone, the frame pump and the Live reader keep running while a render or an
 action is in flight (a call stalled when ``ThorSidecarClient.call`` ran on the loop). Each call's duration is
 kept in ``slow`` when it passes ``slow_s``.
 """

    def __init__(self, world: Any, slow_s: float = 1.0) -> None:
        import asyncio

        self.world = world
        self.kind = getattr(world, "kind", "?")
        self._lock = asyncio.Lock()
        self.slow_s = slow_s
        self.slow: list = []
        self.n_calls = 0

    async def call(self, method: str, *args: Any, **kw: Any) -> Any:
        import asyncio
        import time

        fn = getattr(self.world, method)
        async with self._lock:
            t0 = time.perf_counter()
            try:
                return await asyncio.to_thread(fn, *args, **kw)
            finally:
                dt = time.perf_counter() - t0
                self.n_calls += 1
                if dt > self.slow_s:
                    self.slow.append({"method": method, "s": round(dt, 3)})


def procthor_ref(home: Any) -> Optional[dict]:
    """B1: the ``house_ref`` of a ProcTHOR home card named ``home`` (``procthor_train_<n>``), else None."""
    if not isinstance(home, str) or not home.startswith("procthor_"):
        return None
    import yaml

    p = Path(__file__).resolve().parents[2] / "config" / "homes" / f"{home}.yaml"
    if not p.is_file():
        return None
    return (yaml.safe_load(p.read_text()) or {}).get("house_ref")


def procthor_house(ref: dict) -> dict:
    """The house JSON at ``ref`` (dataset procthor-10k, split, index) from the local prior cache under paths.thor_home,
 read as plain gzip JSON lines (as src/build/make_home_cards.py does)."""
    import gzip

    from homeworld.sim.world_paths import machine_path

    base = machine_path("thor_home") / ".prior" / "datasets" / "allenai" / "procthor-10k"
    f = next(base.glob(f"*/{ref.get('split', 'train')}.jsonl.gz"))
    with gzip.open(f, "rt") as fh:
        for i, line in enumerate(fh):
            if i == int(ref["index"]):
                return json.loads(line)
    raise KeyError(f"procthor-10k {ref}: no such house")
