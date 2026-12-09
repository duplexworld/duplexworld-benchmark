#!/usr/bin/env bash
#one live desktop-VM episode on the urls provider: full VM reset (down, up, seed setup), then duplexworld run
#
# Usage: scripts/calcworld/run_live_episode.sh <name> [--world calcworld] [--scenario ID] [--set NAME=VALUE]...
#[--trial-seed 300] [extra duplexworld run args...]
#--world W a world name under the worlds folder or a world folder (default: calcworld)
#--scenario ID the world's scenario (default: the world's pilot scenario); its seed sets the VM up
#--set NAME=VALUE one of the world's settings (for example --set zoom=false), repeatable
# The record goes to <world>/experiments/scenarios/<scenario>/<settings label>/<name>/record; the logs go to
# $LOGDIR/<name>.log. Keys come from .env.calcworld through the harness loader (tau2.domains.calc.envfile);
# nothing is echoed. Another machine sets DWO_PYTHON (the harness's python; duplexworld is taken from the same
# folder), CALC_OSWORLD_PYTHON and TMPDIR; the defaults are the project's VM.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${DWO_PYTHON:-$DWO_ROOT/var/envs/tau2av/bin/python}"
#refuse to start unless every world holds the one 10 minute call cap (harness/src/tau2/worlds/call_caps.py)
CAPS_OUT=$(env PYTHONNOUSERSITE=1 $DWO_ROOT/var/envs/tau2av/bin/python -s "$REPO/src/tau2/worlds/call_caps.py" 2>&1) || { echo "$CAPS_OUT" >&2; exit 3; }
NAME="$1"; shift
WORLD=calcworld; SCENARIO=""; TRIAL_SEED=300
SETS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --world) WORLD="$2"; shift 2 ;;
    --scenario) SCENARIO="$2"; shift 2 ;;
    --set) SETS+=("$2"); shift 2 ;;
    --trial-seed) TRIAL_SEED="$2"; shift 2 ;;
    *) break ;;
  esac
done
# the call: its seed (for the VM setup), its scenario and its record folder, read from the world (no network)
read -r SEED SCENARIO RECORD < <(PYTHONNOUSERSITE=1 "$PY" -s - "$WORLD" "$SCENARIO" "$NAME" ${SETS[@]+"${SETS[@]}"} <<'PYEOF'
import sys
from tau2.desktop import open_call
world, scenario, name, *sets = sys.argv[1:]
c = open_call(world)
c = open_call(c.world, scenario or c.desktop_value("pilot_scenario"), sets)
print(c.seed, c.scenario, c.record_dir(name))
PYEOF
)
if [ -e "$RECORD" ]; then echo "refusing: $RECORD exists" >&2; exit 2; fi
SET_ARGS=()
for s in ${SETS[@]+"${SETS[@]}"}; do SET_ARGS+=(--set "$s"); done
LOGDIR="${CALC_LOGDIR:-$DWO_ROOT/var/tmp/calc_live}"
mkdir -p "$LOGDIR"
LOG="$LOGDIR/$NAME.log"
cd "$REPO"
# a full reset: the container is removed and recreated from the read-only disk (the reset marker check needs this);
# slot-aware: CALC_VM_URLS may come from scripts/calcworld/vm_slot.sh
scripts/calcworld/vm_down.sh > "$LOG.vm" 2>&1 || true
#one retry of the whole reset: vm_up's prep step can exit non-zero right after boot (seen A_s1_3);
# no billed call has been made at this point
if ! scripts/calcworld/vm_up.sh --world "$WORLD" --setup "$SEED" >> "$LOG.vm" 2>&1; then
  echo "run_live_episode: vm_up failed, one full reset retry" >> "$LOG.vm"
  scripts/calcworld/vm_down.sh >> "$LOG.vm" 2>&1 || true
  scripts/calcworld/vm_up.sh --world "$WORLD" --setup "$SEED" >> "$LOG.vm" 2>&1
fi
env PYTHONNOUSERSITE=1 TMPDIR="${TMPDIR:-$DWO_ROOT/var/tmp}" \
  CALC_LUNA_AZURE_DEPLOYMENT="${CALC_LUNA_AZURE_DEPLOYMENT:-gpt-5.6-luna}" \
  USER_LLM_MODEL="azure/${CALC_LUNA_AZURE_DEPLOYMENT:-gpt-5.6-luna}" \
  CALC_VM_PROVIDER=urls CALC_VM_URLS="${CALC_VM_URLS:-http://127.0.0.1:15000}" \
  CALC_OSWORLD_ROOT="$REPO/third_party/OSWorld" \
  CALC_OSWORLD_PYTHON="${CALC_OSWORLD_PYTHON:-$DWO_ROOT/var/envs/osworld-calc/bin/python}" \
  "$(dirname "$PY")/duplexworld" run --world "$WORLD" --scenario "$SCENARIO" \
  ${SET_ARGS[@]+"${SET_ARGS[@]}"} --task-split-name base \
  --audio-native --audio-native-provider gemini --audio-native-model gemini-3.8-live \
  --user-llm "azure/${CALC_LUNA_AZURE_DEPLOYMENT:-gpt-5.6-luna}" --speech-complexity control --tick-duration 0.2 \
  --max-steps-seconds 610 --timeout 1400 --max-concurrency 1 --num-trials 1 --seed "$TRIAL_SEED" \
  --hallucination-retries 0 --calc-cohort pilot --save-to "$NAME" \
  "$@" \
  < /dev/null > "$LOG" 2>&1
