#!/usr/bin/env bash
# scripts/run_call.py in the game's interpreter (config/world.yaml paths.engine_python) under a
# private Xvfb (software GL), unbuffered. Arguments pass through.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${MCW_ENGINE_PY:-$(cd "$(dirname "$0")/../../.." && pwd)/var/envs/minestudio/bin/python}"   # the game's venv (SETUP.md section 14)
export PYTHONUNBUFFERED=1
exec xvfb-run -a -s "-screen 0 1280x720x24" nice -n 5 "$PY" scripts/run_call.py "$@"
