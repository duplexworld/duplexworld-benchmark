# hero task: the client of the night-bedroom sidecar (objathor's THOR build b92 and the assets objects)
"""``BedroomWorld`` is the ``ThorSidecarClient`` started on ``src/sim/bedroom_sidecar.py`` with the ``thor_b92``
interpreter and objathor's build (``scripts/assets/run_b92.sh`` sets the same environment). A call of a task whose
home is the assets bedroom (``uses_bedroom``) needs it: run.py picks it.

``build``: ``b92`` (objathor's build, the one the bedroom assets load on today, CreateRuntimeAsset) or ``500`` (our own
ai2thor 5.0.0 in the homeworld env, the robot hand's CreateObjectPrefab route, sidecar.py; usable once
``assets.bedroom.setup`` loads the bedroom that way). Default: ``HW_BEDROOM_BUILD`` or 500 (the assets load on our own build).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from homeworld.sim.sidecar import ThorSidecarClient

A = Path(os.environ.get("HW_ASSETS", str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data/assets")))
BUILD = "thor-CloudRendering-b92f8068d993d8242fb920808a2814cdb5f7ed6e"
PYTHON = A / "envs" / "thor_b92" / "bin" / "python"
SIDECAR = Path(__file__).resolve().with_name("bedroom_sidecar.py")
BEDROOM_IDS = ("hw_bedside_lamp", "hw_corner_lamp", "hw_speaker")
# the house extras (house_extras.py) and the thermostat (an
# app, a virtual row) run on the same sidecar; a task whose stations are not the bed seats walks the house standing
EXTRA_IDS = ("hw_hood", "hw_speaker_living", "hw_speaker_kitchen")
VIRTUAL_IDS = ("hw_thermostat",)
SEATS_XZ = ((-5.45, -2.35), (-5.25, -1.85))  # assets.bedroom.SEATS (centre, edge)


def bedroom_env() -> dict:
    home = A / "thor_home"
    return {"THOR_HOME": str(home), "HW_EXE": str(home / ".ai2thor" / "releases" / BUILD / BUILD), "HW_UNITY_ARGS": "-force-glcore"}


def uses_bedroom(cfg: Optional[dict]) -> bool:
    """A task whose devices are the assets bedroom's objects."""
    ids = {d.get("object_id") for d in (cfg or {}).get("extra_devices") or []}
    return bool(ids & set(BEDROOM_IDS + EXTRA_IDS + VIRTUAL_IDS))


def needs_extras(cfg: Optional[dict]) -> bool:
    """the task lists the kitchen hood or a living-room or kitchen speaker."""
    return bool({d.get("object_id") for d in (cfg or {}).get("extra_devices") or []} & set(EXTRA_IDS))


def standing(cfg: Optional[dict]) -> bool:
    """no station stands at a bed seat (stand_at within 0.3 m of one): she walks the house."""
    for st in (cfg or {}).get("stages") or []:
        sa = (st.get("station") or {}).get("stand_at") or {}
        if sa and any(abs(float(sa.get("x", 99)) - x) < 0.3 and abs(float(sa.get("z", 99)) - z) < 0.3 for x, z in SEATS_XZ):
            return False
    return bool((cfg or {}).get("stages"))


class BedroomWorld(ThorSidecarClient):
    kind = "thor"

    def __init__(self, stderr_path: Optional[Path] = None, night: bool = False, build: Optional[str] = None,
                 cfg: Optional[dict] = None) -> None:
        self.build = str(build or os.environ.get("HW_BEDROOM_BUILD") or "500")
        self.extras, self.standing = needs_extras(cfg), standing(cfg)  # from the task (None: the bedroom alone, seated)
        if self.build not in ("b92", "500"):
            raise ValueError(f"bedroom build must be b92 or 500, got {self.build!r}")
        env = bedroom_env() if self.build == "b92" else {}
        keep = {k: os.environ.get(k) for k in list(bedroom_env()) + ["HW_NIGHT", "HW_EXTRAS", "HW_STANDING"]}
        for k in bedroom_env():  # 500: our own build and THOR_HOME (machine paths), no b92 executable
            os.environ.pop(k, None)
        os.environ.update(env, HW_NIGHT="1" if night else "0", HW_EXTRAS="1" if self.extras else "0",
                          HW_STANDING="1" if self.standing else "0")
        try:
            super().__init__(python=str(PYTHON) if self.build == "b92" else None, main=SIDECAR, stderr_path=stderr_path)
        finally:
            for k, v in keep.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def bedroom(self) -> dict:
        return self._ok("bedroom")

    # the robot hand's plug-in motion (src/pointer/live_plug.py binds ``plug_source``): every
    # render carries the motion of that moment for the camera pose last sent, as the replay does for its frames
    plug_source = None
    sent_pose = None

    def reset(self, scene: str, seed: Optional[int]) -> dict:
        """The bedroom's reset loads its assets and the plug motion's props and draws them once: more than the client's 60 s on a busy CPU."""
        return self._ok("reset", timeout_s=420.0, scene=scene, seed=seed)

    def pose(self, x: float, y: float, z: float, yaw: float, horizon: float, force: bool = False) -> dict:
        from homeworld.sim.geometry import CAMERA_DY

        self.sent_pose = {"x": float(x), "y": float(y) + CAMERA_DY, "z": float(z), "yaw": float(yaw), "horizon": float(horizon)}
        return super().pose(x, y, z, yaw, horizon, force)

    def render(self, path: str, quality: int = 95, fov: Optional[float] = None, yaw: Optional[float] = None,
                  horizon: Optional[float] = None, with_objects: bool = False, masks: Optional[list] = None) -> dict:
        if self.plug_source is None:
            return super().render(path, quality, fov, yaw, horizon, with_objects, masks)
        kw: dict = {"path": str(path), "quality": quality}
        if masks:
            kw["masks"] = list(masks)
        for k, v in (("fov", fov), ("yaw", yaw), ("horizon", horizon)):
            if v is not None:
                kw[k] = float(v)
        if with_objects:
            kw["with_objects"] = True
        try:
            kw["plug_motion"] = self.plug_source(self.sent_pose)
        except Exception as e:  # the motion never stops a call: the props stay down and the error is kept
            kw["plug_motion"] = None
            self.plug_errors = getattr(self, "plug_errors", 0) + 1
            self.plug_last_error = repr(e)[:200]
        return self._ok("render", **kw)
