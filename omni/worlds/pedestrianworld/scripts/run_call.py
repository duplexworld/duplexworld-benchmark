# Pedestrian world's call command line (src/runtime/run.py main)
"""One call (offline unless --live; a live call is billed).

 PY="env PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp $DWO_ROOT/var/envs/tau2av/bin/python -s"
 nice -n 10 $PY scripts/run_call.py ped_m01 --assistant perfect --name dry_perfect
 nice -n 10 $PY scripts/run_call.py ped_m01 --assistant silent --name dry_silent
 nice -n 10 $PY scripts/run_call.py ped_m01 --live --model gpt-live-1-azastra-medium --bridge-port 8784 --name my_first_call
"""
import sys
from pathlib import Path

from tau2.worlds import activate, load_world

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    world = load_world(ROOT)
    activate(world)
    from pedestrianworld.runtime.run import main

    sys.exit(main(world, sys.argv[1:]))
