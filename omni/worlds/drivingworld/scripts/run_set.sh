#!/bin/bash
# Run a list of In-car assistance tasks live (billed), one call at a time, on one model, then audit each call.
#   LOCK=<fingerprint> scripts/run_set.sh gpt|gemini <suffix> [task list file]
# The task list is one id per line (default ../../tasks/in_car.txt, the 45 final tasks). A task already recorded under the
# same call name is skipped, so a stopped set can be restarted. Create a file named STOP in $LOG to stop after the call
# in progress. Each call needs the harness lock CALIFORNIAWORLD_HARNESS_LOCK (set LOCK from
# `scripts/harness_lock.py lock`). `gpt` runs GPT Live through the local bridge on port 8790 (scripts/start_novision_bridge.sh
# shows how one is started); `gemini` runs the default Gemini Live model.
set -u
lane=${1:?gpt or gemini}; SUF=${2:-1}
W="$(cd "$(dirname "$0")/.." && pwd)"
LIST=${3:-$W/../../tasks/in_car.txt}
LOG=${LOG:-$W/experiments/logs}; mkdir -p "$LOG"
PY=${PY:-"env PYTHONNOUSERSITE=1 python -s"}
cd "$W" || exit 1
export CALIFORNIAWORLD_HARNESS_LOCK=${LOCK:?set LOCK}
export CALIFORNIAWORLD_LIVE_GO_AHEAD=1 CALIFORNIAWORLD_UPGRADES=all CALIFORNIAWORLD_RENDER=gpu DUPLEX_BLOB_BACKUP=0 CALIFORNIAWORLD_AUTO_PAGES=0 DWO_NL_JUDGE=live
if [ "$lane" = gpt ]; then
  export CALIFORNIAWORLD_ASSISTANT_MODEL=gpt-live-1-azastra-medium CALIFORNIAWORLD_SIDECAR_PORTS=5500-5503 CALIFORNIAWORLD_PILOT_PORTS=5504-5507; pre=gptlive
else
  unset CALIFORNIAWORLD_ASSISTANT_MODEL; export CALIFORNIAWORLD_SIDECAR_PORTS=5510-5513 CALIFORNIAWORLD_PILOT_PORTS=5514-5517; pre=gemini
fi
while read -r t; do
  [ -z "$t" ] && continue
  case "$t" in \#*) continue;; esac
  name=${pre}_${t}_${SUF}
  [ -e "$LOG/STOP" ] && { echo "stopped"; exit 0; }
  [ -d "$W/experiments/scenarios/$t/video/$name/record" ] && continue
  if [ "$lane" = gpt ]; then curl -sf 127.0.0.1:8790/healthz >/dev/null || { echo "$t: the bridge is down, skipped"; continue; }; fi
  timeout 1500 nice -n 5 $PY scripts/run_drive.py "$t" --live --name "$name" > "$LOG/$name.log" 2>&1
  rc=$?
  rec=$W/experiments/scenarios/$t/video/$name/record
  [ -d "$rec" ] && $PY scripts/audit_call.py "$rec" --tsv >> "$LOG/audit_${lane}_${SUF}.txt" 2>&1
  echo "$t $lane $name rc=$rc $(date +%H:%M)"
done < "$LIST"
echo "done $lane"
