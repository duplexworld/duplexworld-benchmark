#!/usr/bin/env bash
#one live call of a ComputerUseWorld scenario task on a CUW VM slot (BILLED: Gemini Live, the user's model, ElevenLabs)
#
# Usage: scripts/run_scenario_episode.sh <scenario id> <call name> --slot K [--trial-seed N] [extra duplexworld run args]
#--slot K a ComputerUseWorld slot, 21 to 29, with a fresh VM: scripts/vm_up.sh K --owner me --fresh
#The harness builds the scenario's start at P2 (desktop.scenario_tasks.setup). One call per slot; reset
#the slot before the next call.
#Settings: video on, zoom off, screen_text off. The user is the benchmark user: ElevenLabs eleven_v4_turbo
#(priced 0.04 USD per 1000 characters), the listening layer on (backchannels, fillers, cut-ins decided by the VAP sidecar
#on 127.0.0.1:8890, no forced cut-in deadline; LAB_DUPLEX_USER=0 runs the plain user), and the turn-taking waits: the
#user answers 0.4 s after the agent stops, never sooner than 2.0 s after its own last line, and checks for an
#interruption every 0.6 s.
# The record goes to experiments/scenarios/<scenario id>/video/<call name>; the log to
# $CALC_LOGDIR/<call name>.log (default var/tmp/calc_live). Keys are never printed.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
WORLD="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HARNESS="${DWO_HARNESS:-$WORLD/../../harness}"
SCEN="${1:?usage: run_scenario_episode.sh <scenario id> <call name> --slot K}"; shift
NAME="${1:?usage: run_scenario_episode.sh <scenario id> <call name> --slot K}"; shift
SLOT=""; TRIAL_SEED=0; REST=()
while [ $# -gt 0 ]; do
  case "$1" in
    --slot) SLOT="$2"; shift 2 ;;
    --trial-seed) TRIAL_SEED="$2"; shift 2 ;;
    *) REST+=("$1"); shift ;;
  esac
done
case "$SLOT" in ''|*[!0-9]*) echo "run_scenario_episode: --slot K (21 to 29) is required" >&2; exit 2 ;; esac
if [ "$SLOT" -lt 21 ] || [ "$SLOT" -gt 29 ]; then echo "run_scenario_episode: slot must be 21 to 29" >&2; exit 2; fi
# the scenario may sit in a subfolder of config/scenarios/; src/scenario/scenario_files.py is the one resolver
python3 -I "$WORLD/src/scenario/scenario_files.py" "$WORLD" "$SCEN" > /dev/null || { echo "run_scenario_episode: no scenario $SCEN" >&2; exit 2; }
URL="http://127.0.0.1:$((15100 + SLOT))"
LOGDIR="${CALC_LOGDIR:-$DWO_ROOT/var/tmp/calc_live}"
LOCK_DIR="${CALCWORLD_LOCK_DIR:-$DWO_ROOT/var/tmp}"
mkdir -p "$LOGDIR" "$LOCK_DIR"
exec 9>"$LOCK_DIR/cuw_slot_${SLOT}.lock"
if ! flock -n 9; then echo "run_scenario_episode: slot $SLOT is busy (another command holds its lock)" >&2; exit 75; fi
# the default user voice (ElevenLabs eleven_v4_turbo at 0.04 USD per 1000 characters) unless the caller sets those keys
# itself, e.g. --calc-set user.tts.model=fish-drama-3 --calc-set prices.tts.per_kchar_usd=0.0 (duplexworld refuses a key given twice)
DEFAULTS=()
has_key() { local k=$1 a; for a in ${REST[@]+"${REST[@]}"}; do [[ "$a" == "$k="* ]] && return 0; done; return 1; }
has_key user.tts.model || DEFAULTS+=(--calc-set user.tts.model=eleven_v4_turbo)
has_key prices.tts.per_kchar_usd || DEFAULTS+=(--calc-set prices.tts.per_kchar_usd=0.04)
#[lab_duplex] refuse to start unless the one 10 minute call cap holds (harness/src/tau2/worlds/call_caps.py)
CAPS_OUT=$(env PYTHONNOUSERSITE=1 $DWO_ROOT/var/envs/tau2av/bin/python -s "$HARNESS/src/tau2/worlds/call_caps.py" 2>&1) || { echo "$CAPS_OUT" >&2; exit 3; }
cd "$HARNESS"
USER_LLM="azure/${CALC_LUNA_AZURE_DEPLOYMENT:-gpt-5.6-luna}"
exec env PYTHONNOUSERSITE=1 TMPDIR="${TMPDIR:-$DWO_ROOT/var/tmp}" CALC_VM_PROVIDER=urls CALC_VM_URLS="$URL" \
  CALC_OSWORLD_ROOT="${CALC_OSWORLD_ROOT:-$HARNESS/third_party/OSWorld}" USER_LLM_MODEL="$USER_LLM" \
  CALC_OSWORLD_PYTHON="${CALC_OSWORLD_PYTHON:-$DWO_ROOT/var/envs/osworld-calc/bin/python}" \
  "${DWO_DUPLEXWORLD:-$DWO_ROOT/var/envs/tau2av/bin/duplexworld}" run --world "$WORLD" \
  --scenario "$SCEN" --set zoom=false --save-to "$NAME" --audio-native --audio-native-provider gemini \
  --audio-native-model gemini-3.8-live --user-llm "$USER_LLM" --speech-complexity control --tick-duration 0.2 \
  --max-steps-seconds 610 --wait-to-respond-other 0.4 --wait-to-respond-self 2.0 --interruption-check-interval 0.6 \
  --timeout 1400 --max-concurrency 1 --num-trials 1 --seed "$TRIAL_SEED" --hallucination-retries 0 \
  --calc-cohort pilot ${DEFAULTS[@]+"${DEFAULTS[@]}"} \
  ${REST[@]+"${REST[@]}"} < /dev/null > "$LOGDIR/$NAME.log" 2>&1
