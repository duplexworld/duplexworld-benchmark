# command line for one HomeWorld call with the world's own options (the harness's run_call); see README.md
"""The same call as ``duplexworld run --world homeworld [--scenario ID] [--set k=v] [--live] [--save-to NAME]``, plus this
world's own options (the fake world's speed, the real sidecar offline, the user simulator,...)::

 PYTHONNOUSERSITE=1 var/envs/tau2av/bin/python -s scripts/run_call.py \\
 home_e03_first_light --set zoom=true --speed 6 --name offline_video_zoom

Offline unless ``--live`` (a real, billed call). ``--help`` lists every option.
"""
import sys
from pathlib import Path

from tau2.worlds import activate, load_world

WORLD = load_world(Path(__file__).resolve().parents[1])
activate(WORLD)

from homeworld.runtime.run import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(WORLD, sys.argv[1:]))
