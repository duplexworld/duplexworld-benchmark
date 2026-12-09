#!/usr/bin/env bash
# One live Smart home call for a baseline (GPT Live, GPT-Realtime, the cascades, Qwen3-Omni), behind the live lock and the CPU gate.
# Usage: scripts/run_baseline.sh <task_id> <model> <call_name>
# The call is S2 (video plus zoom) with --thor-timeout-s 120. The live lock serialises calls; the call starts only when the
# 1-minute load is under MAX_LOAD (default 30) and the model's bridge answers on 127.0.0.1. BRIDGE_PORT=<port> picks another
# bridge instance. One-session bridges (cascade-a1-open, cascade-a2-closed, qwen3omni-bf16-orfish) also hold the bridge's lock.
# A second live slot (hw_live2.lock) is used only while slot 1 is busy and the load is under SLOT2_LOAD (default 16).
# Writes the record to experiments/scenarios/<task>/video_zoom/<call_name>/record and prints START, END and STAGES lines.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -uo pipefail
# refuse to start unless every world holds the one 10 minute call cap
CAPS_OUT=$(env PYTHONNOUSERSITE=1 $DWO_ROOT/var/envs/tau2av/bin/python -s $DWO_ROOT/harness/src/tau2/worlds/call_caps.py 2>&1) || { echo "$CAPS_OUT" >&2; exit 3; }
BLOCK=
W=$DWO_ROOT/worlds/homeworld
ID=$1; MODEL=$2; NAME=$3
CAP=${CAP:-4.0}; MAX_LOAD=${MAX_LOAD:-30}
case $MODEL in
  gpt-realtime-2.1-medium) PORT=8781; ONE=0 ;;
  gpt-live-1-astra-medium) PORT=8782; ONE=0 ;;
  gpt-live-1-azastra-medium) PORT=8784; ONE=0 ;;  # GPT Live with gpt-6-astra on Azure
  cascade-a1-open) PORT=8774; ONE=1; BLOCK=bridge_a1 ;;
  cascade-a2-closed) PORT=8775; ONE=1; BLOCK=bridge_a2 ;;
  qwen3omni-bf16-orfish) PORT=8767; ONE=1; BLOCK=bridge_qwen ;;
  *) echo "unknown model $MODEL"; exit 2 ;;
esac
# BRIDGE_PORT: a second instance of the same bridge on another 127.0.0.1 port (passed as --bridge-port)
[ -n "${BRIDGE_PORT:-}" ] && PORT=$BRIDGE_PORT
PY="env PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp $DWO_ROOT/var/envs/tau2av/bin/python -s"
ARGS=("$ID" --set zoom=true --live --thor-timeout-s 120 --model "$MODEL" --name "$NAME")  # no per-call money cap
# EXTRA_SET="key=value" adds one --set
[ -n "${EXTRA_SET:-}" ] && ARGS+=(--set "$EXTRA_SET")
[ -n "${BRIDGE_PORT:-}" ] && ARGS+=(--bridge-port "$BRIDGE_PORT")
cd $W
mkdir -p $DWO_ROOT/var/locks
# gate: 1-minute load under MAX_LOAD and the bridge answers ok (a one-session bridge: with no active session)
gate() {
  local l h ok
  l=$(cut -d" " -f1 /proc/loadavg)
  h=$(curl -s -m 5 http://127.0.0.1:$PORT/healthz || true)
  ok=$(python3 -I -c 'import json,sys
try: d=json.loads(sys.argv[1])
except Exception: print(0); sys.exit()
print(1 if d.get("ok") and (sys.argv[2]=="0" or not d.get("active_sessions")) else 0)' "$h" "$ONE")
  if awk -v l="$l" -v m="$MAX_LOAD" 'BEGIN{exit !(l<m)}' && [ "$ok" = 1 ]; then return 0; fi
  echo "$(date -u +%T) waiting: load $l bridge_ok $ok"; return 1
}
export -f gate; export PORT ONE MAX_LOAD ID NAME MODEL
# the inner part runs while the lock is held: re-check the gate (up to 5 min), else give the lock back and wait outside
INNER='for i in $(seq 1 20); do gate && break; sleep 15; done
gate >/dev/null || exit 75
date +%s > $LK/hw_last_start; [ -n "${WF:-}" ] && rm -f "$WF"
echo "START $(date -u +%FT%TZ) $ID $NAME model=$MODEL load=$(cut -d" " -f1 /proc/loadavg) slot=$SLOT"
exec "$@"'
LOGF=$(readlink -f /proc/$$/fd/1 2>/dev/null || true)
LK=${LK:-$DWO_ROOT/var/locks}; SLOT2_LOAD=${SLOT2_LOAD:-16}; export LK
slot2_ok() {  # slot 1 is busy (the caller just failed to take it), load under SLOT2_LOAD, no THOR render, 30 s since the last start
  [ -f $LK/hw_slot2_off ] && return 1
  awk -v l="$(cut -d" " -f1 /proc/loadavg)" -v m="$SLOT2_LOAD" 'BEGIN{exit !(l<m)}' || return 1
  pgrep -f "^[^ ]*/python[0-9.]* -s scripts/([s]tation_frames_hw|[r]eplay_hw)\.py" >/dev/null && return 1  # a render running, not one waiting in flock
  local last; last=$(cat $LK/hw_last_start 2>/dev/null || echo 0); [ $(( $(date +%s) - last )) -ge 30 ] || return 1
  return 0
}
WD=$LK/hw_wait; mkdir -p $WD; WF=
my_turn() {  # true when this wrapper is the oldest live waiter
  local f p
  for f in $(ls $WD 2>/dev/null | sort); do
    p=${f##*_}
    if ! kill -0 "$p" 2>/dev/null; then rm -f "$WD/$f"; continue; fi
    [ "$p" = "$$" ]; return
  done
  return 0
}
trap '[ -n "$WF" ] && rm -f "$WF"' EXIT
rc=75; SLOT=0
for attempt in $(seq 1 30); do
  until gate; do sleep 30; done
  # one-session bridges: the bridge lock first (shared with that bridge's CUW calls), held on fd 8 until the call ends
  if [ -n "${BLOCK:-}" ]; then exec 8>>$LK/$BLOCK.lock; flock -w 7200 8 || { echo "$(date -u +%T) no bridge lock in 2 h"; rc=75; break; }; fi
  # then a live slot: poll slot 1, and slot 2 under its guards, for up to 2 h (exit 76 = slot busy)
  t0=$(date +%s); rc=76
  WF=$WD/$(date +%s%N)_$$; : > "$WF"; export WF
  while [ $rc -eq 76 ] && [ $(( $(date +%s) - t0 )) -lt 7200 ]; do
    my_turn || { sleep 10; continue; }
    SLOT=1; export SLOT
    flock -n -E 76 $LK/hw_live.lock bash -c "$INNER" inner $PY scripts/run_call.py "${ARGS[@]}"; rc=$?
    if [ $rc -eq 76 ] && slot2_ok; then
      SLOT=2; export SLOT
      MAX_LOAD=$SLOT2_LOAD flock -n -E 76 $LK/hw_live2.lock bash -c "$INNER" inner $PY scripts/run_call.py "${ARGS[@]}"; rc=$?
    fi
    [ $rc -eq 76 ] && sleep 15
  done
  rm -f "$WF"; WF=
  [ -n "${BLOCK:-}" ] && exec 8>&-
  [ $rc -eq 76 ] && rc=75
  echo "$(date -u +%T) attempt $attempt rc=$rc slot=$SLOT"
  # never a second billed call: once a START was logged or a record exists, this call is over whatever rc says
  if [ $rc -ne 75 ] || [ -d "$W/experiments/scenarios/$ID/video_zoom/$NAME/record" ] || grep -q "^START " "$LOGF" 2>/dev/null; then break; fi
  echo "$(date -u +%T) gate closed while holding the lock, released it, waiting again"
done
echo "END $(date -u +%FT%TZ) $NAME rc=$rc"
REC=$W/experiments/scenarios/$ID/video_zoom/$NAME/record
if [ -d "$REC" ] && [ -f "$REC/stages.json" ]; then
  # the stage verdicts are written by the call itself (stages.json, outcome.json); print the summary
  python3 -I -c 'import json,sys
st=json.load(open(sys.argv[1]))
print("STAGES %s/%s held" % (st.get("n_stages_passed"), len(st.get("stages") or [])))
for s in st.get("stages") or []:
    print("  %s %s%s" % (s["id"], "held" if s.get("passed") else "not held", " (not reached)" if s.get("not_reached") else ""))
rs = st.get("rubrics") or []
print("RUBRICS %s/%s yes" % (sum(1 for r in rs if r.get("yes")), len(rs)))' "$REC/stages.json" || true
  echo "SCORED $(date -u +%FT%TZ) $NAME"
else
  echo "NO_RECORD $NAME"
fi
exit $rc
