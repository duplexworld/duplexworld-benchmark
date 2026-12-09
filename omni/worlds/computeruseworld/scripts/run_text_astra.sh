#!/usr/bin/env bash
#one TEXT + VISION call of a ComputerUseWorld scenario with GPT-6 Astra (medium) as the agent, the scenario's pop-ups shown on the VM, then its score
#
# Usage: scripts/run_text_astra.sh <scenario id> <call name> --slot K [--agent astra|oracle] [--trial-seed N]
#[--cues all|declared|none|ids+ids] [--sound-notes on|off] [--agent-reasoning low|medium|high]
#[extra src/text/astra_episode.py args]
#--slot K a ComputerUseWorld slot, 21 to 29, with a fresh VM: scripts/vm_up.sh K --owner me --fresh
#--agent astra (default, BILLED: GPT-6 Astra at medium on Azure for the agent, GPT-6 Luna for the user simulator, both
#booked in the text ledger beside the voice one) or oracle (FREE: the scenario's own oracle calls, no model;
#the user's requests and the agent's reports are simulated so the pop-ups fire)
#--cues which cues run, default all (the full runs' own, docs/RUN_SETTINGS.md section 2). Pointing cues are left out.
#Same as run_text_episode.sh otherwise: zoom off, no tool call cap, the 10 minute horizon, record in
#experiments/scenarios/<id>/text/<call name>/record, log in $CALC_LOGDIR/<call name>.log, score printed and written to
#the record's post/evaluation.json. Keys are never printed.
set -euo pipefail
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
WORLD="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HARNESS="${DWO_HARNESS:-$WORLD/../../harness}"
PY="${DWO_PYTHON:-$DWO_ROOT/var/envs/tau2av/bin/python}"
SCEN="${1:?usage: run_text_astra.sh <scenario id> <call name> --slot K [--agent astra|oracle]}"; shift
NAME="${1:?usage: run_text_astra.sh <scenario id> <call name> --slot K [--agent astra|oracle]}"; shift
SLOT=""; TRIAL_SEED=0; AGENT=astra; REST=()
while [ $# -gt 0 ]; do
  case "$1" in
    --slot) SLOT="$2"; shift 2 ;;
    --trial-seed) TRIAL_SEED="$2"; shift 2 ;;
    --agent) AGENT="$2"; shift 2 ;;
    *) REST+=("$1"); shift ;;
  esac
done
case "$SLOT" in ''|*[!0-9]*) echo "run_text_astra: --slot K (21 to 29) is required" >&2; exit 2 ;; esac
if [ "$SLOT" -lt 21 ] || [ "$SLOT" -gt 29 ]; then echo "run_text_astra: slot must be 21 to 29" >&2; exit 2; fi
case "$AGENT" in astra|oracle) ;; *) echo "run_text_astra: --agent is astra or oracle" >&2; exit 2 ;; esac
python3 -I "$WORLD/src/scenario/scenario_files.py" "$WORLD" "$SCEN" > /dev/null || { echo "run_text_astra: no scenario $SCEN" >&2; exit 2; }
URL="http://127.0.0.1:$((15100 + SLOT))"
LOGDIR="${CALC_LOGDIR:-$DWO_ROOT/var/tmp/calc_live}"
LOCK_DIR="${CALCWORLD_LOCK_DIR:-$DWO_ROOT/var/tmp}"
mkdir -p "$LOGDIR" "$LOCK_DIR"
exec 9>"$LOCK_DIR/cuw_slot_${SLOT}.lock"
if ! flock -n 9; then echo "run_text_astra: slot $SLOT is busy (another command holds its lock)" >&2; exit 75; fi
cd "$HARNESS"
RC=0
env PYTHONNOUSERSITE=1 TMPDIR="${TMPDIR:-$DWO_ROOT/var/tmp}" CALC_VM_PROVIDER=urls CALC_VM_URLS="$URL" \
  CALC_OSWORLD_ROOT="${CALC_OSWORLD_ROOT:-$HARNESS/third_party/OSWorld}" \
  CALC_OSWORLD_PYTHON="${CALC_OSWORLD_PYTHON:-$DWO_ROOT/var/envs/osworld-calc/bin/python}" \
  "$PY" -s "$WORLD/scripts/run_text_astra.py" --world "$WORLD" --scenario "$SCEN" --save-to "$NAME" --agent "$AGENT" \
  --set zoom=false --seed "$TRIAL_SEED" --calc-cohort pilot \
  ${REST[@]+"${REST[@]}"} < /dev/null > "$LOGDIR/$NAME.log" 2>&1 || RC=$?
REC="$WORLD/experiments/scenarios/$SCEN/text/$NAME/record"
grep -A40 '^{' "$LOGDIR/$NAME.log" | tail -40 || true
if [ -d "$REC" ]; then
  env PYTHONNOUSERSITE=1 "$PY" -s "$WORLD/scripts/evaluate.py" score "$REC" --force || RC=$?
fi
exit $RC
