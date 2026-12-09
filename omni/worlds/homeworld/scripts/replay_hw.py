# run a free replay (oracle or do-nothing) and write its score; no model, no billed call
""" PY scripts/replay_hw.py <task id> oracle|nothing [--world fake|thor] [--frames DIR] [--out FILE]

The fake world is the default (offline, instant). ``--world thor`` starts the real AI2-THOR sidecar (CPU, one instance,
server_timeout 300) and can write a start and an end picture with the cues drawn (``--frames``).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tau2.worlds import activate, load_world

ROOT = Path(__file__).resolve().parents[1]
activate(load_world(ROOT))

from homeworld.overlay.replay import replay  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("mode", choices=["oracle", "nothing"])
    ap.add_argument("--world", choices=["fake", "thor"], default="fake")
    ap.add_argument("--frames", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args()
    pose = {"x": 0.25, "y": 0.9101, "z": -0.75, "yaw": 0.0, "horizon": 0.0}
    if a.world == "thor":
        from homeworld.sim.sidecar import ThorSidecarClient
        from homeworld.sim.geometry import CAMERA_DY, aim

        w = ThorSidecarClient()
        w.start(width=768, height=432, scene="ArchitecTHOR-Test-03", fov=60.0, server_timeout=300.0, depth=True)
        pose["yaw"], pose["horizon"] = aim(pose, {"x": 0.7, "y": 0.45, "z": -2.3}, pose["y"] + CAMERA_DY)
    else:
        from homeworld.sim.fake import FakeWorld

        w = FakeWorld(width=768, height=432)
        w.start(768, 432)
    try:
        out = replay(a.scenario, a.mode, w, frames=a.frames, pose=pose if a.frames else None)
    finally:
        w.stop()
    txt = json.dumps(out, indent=1, default=str)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(txt + "\n")
    print(txt)
    return 0 if (a.mode == "oracle") == bool(out["passed"]) else 1


if __name__ == "__main__":
    sys.exit(main())
