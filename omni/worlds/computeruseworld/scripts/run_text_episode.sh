#!/usr/bin/env bash
#one TEXT call of a ComputerUseWorld scenario on a CUW VM slot (no voice, no audio), then its score
#
# Usage: scripts/run_text_episode.sh <scenario id> <call name> --slot K [--agent luna|oracle] [--trial-seed N]
#[--agent-reasoning low|medium|high] [extra tau2.runner.text_episode args]
#--slot K a ComputerUseWorld slot, 21 to 29, with a fresh VM: scripts/vm_up.sh K --owner me --fresh
#The harness builds the scenario's start at P2 (desktop.scenario_tasks.setup), as a voice call does.
#One call per slot; reset the slot (vm_up.sh K --owner me --fresh) before the next call.
#--agent luna (default, BILLED: GPT-5.6 Luna on Azure for the agent and the user simulator, booked in the
#budget ledger) or oracle (FREE: the scenario's own oracle calls through the lane, no model, no user).
#Settings: audio_visual prompts, video frames to both sides, zoom off, pop-ups and pointing off, no tool call cap
#(a runaway safety at 300 calls), the 10 minute horizon (calc.run.horizon_s).
# The record goes to experiments/scenarios/<scenario id>/text/<call name>/record; the log to
# $CALC_LOGDIR/<call name>.log (default var/tmp/calc_live); the score is printed and written
# to the record's post/evaluation.json. Keys are never printed.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
WORLD="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HARNESS="${DWO_HARNESS:-$WORLD/../../harness}"
PY="${DWO_PYTHON:-$DWO_ROOT/var/envs/tau2av/bin/python}"
SCEN="${1:?usage: run_text_episode.sh <scenario id> <call name> --slot K [--agent luna|oracle]}"; shift
NAME="${1:?usage: run_text_episode.sh <scenario id> <call name> --slot K [--agent luna|oracle]}"; shift
SLOT=""; TRIAL_SEED=0; AGENT=luna; REST=()
while [ $# -gt 0 ]; do
  case "$1" in
    --slot) SLOT="$2"; shift 2 ;;
    --trial-seed) TRIAL_SEED="$2"; shift 2 ;;
    --agent) AGENT="$2"; shift 2 ;;
    *) REST+=("$1"); shift ;;
  esac
done
case "$SLOT" in ''|*[!0-9]*) echo "run_text_episode: --slot K (21 to 29) is required" >&2; exit 2 ;; esac
if [ "$SLOT" -lt 21 ] || [ "$SLOT" -gt 29 ]; then echo "run_text_episode: slot must be 21 to 29" >&2; exit 2; fi
case "$AGENT" in luna|oracle) ;; *) echo "run_text_episode: --agent is luna or oracle" >&2; exit 2 ;; esac
# the scenario may sit in a subfolder of config/scenarios/; src/scenario/scenario_files.py is the one resolver
python3 -I "$WORLD/src/scenario/scenario_files.py" "$WORLD" "$SCEN" > /dev/null || { echo "run_text_episode: no scenario $SCEN" >&2; exit 2; }
URL="http://127.0.0.1:$((15100 + SLOT))"
LOGDIR="${CALC_LOGDIR:-$DWO_ROOT/var/tmp/calc_live}"
LOCK_DIR="${CALCWORLD_LOCK_DIR:-$DWO_ROOT/var/tmp}"
mkdir -p "$LOGDIR" "$LOCK_DIR"
exec 9>"$LOCK_DIR/cuw_slot_${SLOT}.lock"
if ! flock -n 9; then echo "run_text_episode: slot $SLOT is busy (another command holds its lock)" >&2; exit 75; fi
cd "$HARNESS"
USER_LLM="azure/${CALC_LUNA_AZURE_DEPLOYMENT:-gpt-5.6-luna}"
RC=0
env PYTHONNOUSERSITE=1 TMPDIR="${TMPDIR:-$DWO_ROOT/var/tmp}" CALC_VM_PROVIDER=urls CALC_VM_URLS="$URL" \
  CALC_OSWORLD_ROOT="${CALC_OSWORLD_ROOT:-$HARNESS/third_party/OSWorld}" USER_LLM_MODEL="$USER_LLM" \
  CALC_OSWORLD_PYTHON="${CALC_OSWORLD_PYTHON:-$DWO_ROOT/var/envs/osworld-calc/bin/python}" \
  "$PY" -s -m tau2.runner.text_episode --world "$WORLD" --scenario "$SCEN" --save-to "$NAME" --agent "$AGENT" \
  --set zoom=false --seed "$TRIAL_SEED" --calc-cohort pilot \
  ${REST[@]+"${REST[@]}"} < /dev/null > "$LOGDIR/$NAME.log" 2>&1 || RC=$?
REC="$WORLD/experiments/scenarios/$SCEN/text/$NAME/record"
grep -A40 '^{' "$LOGDIR/$NAME.log" | tail -40 || true
if [ -d "$REC" ]; then
  env PYTHONNOUSERSITE=1 "$PY" -s "$WORLD/scripts/evaluate.py" score "$REC" --force || RC=$?
fi
exit $RC
