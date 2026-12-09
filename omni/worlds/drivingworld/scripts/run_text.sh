#!/usr/bin/env bash
#the no audio baseline of the driving world: one text + vision drive per task (GPT-6 Astra, medium effort).
#Usage: scripts/run_text.sh <name suffix> <task> [more tasks...] BILLED: run only with the go-ahead.
# One call at a time per shell; calls in separate shells are independent (see docs/TEXT_MODE.md, "Running many").
set -uo pipefail
W="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DWO_ROOT="${DWO_ROOT:-$(cd "$W/../.." && pwd)}"
PY="${DWO_PYTHON:-$DWO_ROOT/var/envs/tau2av/bin/python}"
L="${DRIVING_TEXT_LOGS:-$DWO_ROOT/var/tmp/driving_text_logs}"
mkdir -p "$L"; cd "$W"
suffix=$1; shift
for t in "$@"; do
  CALIFORNIAWORLD_LIVE_GO_AHEAD=1 CALIFORNIAWORLD_ASSISTANT_MODEL=azure/gpt-6-astra-medium DWO_NL_JUDGE=live DUPLEX_BLOB_BACKUP=0 \
    TMPDIR="${TMPDIR:-$DWO_ROOT/var/tmp}" timeout 7200 nice -n 5 env PYTHONNOUSERSITE=1 "$PY" -s scripts/run_drive.py "$t" --live \
    --name "textastra_${t}_$suffix" > "$L/${t}_$suffix.log" 2>&1
  echo "$t: exit $? $(tail -1 "$L/${t}_$suffix.log" | cut -c1-200)"
done
