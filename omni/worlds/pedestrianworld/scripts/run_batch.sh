#!/usr/bin/env bash
# The batch runner for live calls: every task you name, a few at a time, each call named <PREFIX>_<id without ped_>.
# usage: PREFIX=r1 PAR=5 OUT=/path/results.tsv scripts/run_batch.sh ped_e01 ped_e02 ...
# MODEL:     the agent (default gpt-live-1-azastra-medium; gemini-3.8-live; gander, whose bridge must be up, src/call/transports.py)
# CALL_ARGS: extra flags for every scripts/run_call.py
# SKIP_TESTS=1 skips the offline tests that run before the batch.
# Each call: the pre-flight, the live call, the audit, one line in OUT with the harness fingerprint. The batch locks the harness
# at its start: a call whose code differs refuses to start (src/harness_version.py), so one batch is one code version.
# Every live call is billed. A call stops at 10 minutes; there is no money cap per call.
set -u
W=$(cd "$(dirname "$0")/.." && pwd)
E=${PEDESTRIANWORLD_EXPERIMENTS:-$W/experiments}/scenarios
OUT=${OUT:?set OUT to the results file}
LOG=$(dirname "$OUT")/logs_${PREFIX:?set PREFIX}; mkdir -p "$LOG"
DWO_ROOT=${DWO_ROOT:-$(cd "$W/../.." && pwd)}
PY="env PYTHONNOUSERSITE=1 TMPDIR=${TMPDIR:-$DWO_ROOT/var/tmp} DWO_NL_JUDGE=live ${DWO_PY:-$DWO_ROOT/var/envs/tau2av/bin/python} -s"
cd "$W"
if [ -z "${SKIP_TESTS:-}" ]; then
  fails=$($PY -m pytest tests -q -p no:cacheprovider 2>&1 | grep "^FAILED")
  if [ -n "$fails" ]; then echo "tests fail, no batch:"; echo "$fails"; exit 2; fi
fi
FP=$($PY src/harness_version.py --short)
export PEDESTRIANWORLD_HARNESS_LOCK=$FP
echo "$(date +%H:%M:%S) batch $PREFIX locked at harness $FP, model ${MODEL:-gpt-live-1-azastra-medium}, $# tasks" | tee -a "$OUT.batches"
cpu_idle() {   # percent of the CPU idle over 5 s, from /proc/stat
  local a b; a=($(head -1 /proc/stat)); sleep 5; b=($(head -1 /proc/stat))
  local t=0 i; for i in 1 2 3 4 5 6 7 8; do t=$((t + ${b[$i]} - ${a[$i]})); done
  echo $(( 100 * (${b[4]} - ${a[4]} + ${b[5]} - ${a[5]}) / (t > 0 ? t : 1) ))
}
one() {
  local t=$1; local n=${PREFIX}_${t#ped_}
  if ! $PY scripts/preflight_live.py $t > $LOG/$n.preflight 2>&1 && grep -q "^$t: FAIL\|^page: STALE" $LOG/$n.preflight; then
    echo -e "$(date +%H:%M:%S)\t$n\t$FP\tSKIPPED (preflight failed)\t$(grep -A3 "^$t: FAIL" $LOG/$n.preflight | tr '\n' ' ')" >> "$OUT"
    return
  fi
  # a call starts when at least IDLE_MIN percent (default 25) of the CPU is idle
  while [ "$(cpu_idle)" -lt "${IDLE_MIN:-25}" ]; do sleep 20; done
  nice -n 5 $PY scripts/run_call.py $t --live --model ${MODEL:-gpt-live-1-azastra-medium} --no-render --name $n ${CALL_ARGS:-} > $LOG/$n.log 2>&1
  local rc=$?
  local sub=video_hud; [ "${DWO_AGENT_PROMPT_MODE:-}" = no_vision ] && sub=no_vision   # the no-vision baseline records under no_vision/
  local rec=$E/$t/$sub/$n/record
  local audit
  if [ $rc -ne 0 ] && [ ! -f $rec/stages.json ]; then
    audit="NOT RUN: $(grep -E 'WorldError|Error' $LOG/$n.log | tail -1 | cut -c1-200)"
  else
    audit=$(python3 scripts/audit_call.py $rec 2>&1 | tr '\n' ' ' | sed 's/   */ /g')
  fi
  echo -e "$(date +%H:%M:%S)\t$n\t$FP\texit $rc\t$audit" >> "$OUT"
}
for t in "$@"; do
  one $t &
  sleep 5
  while [ $(jobs -r | wc -l) -ge ${PAR:-5} ]; do sleep 5; done
done
wait
echo "$(date +%H:%M:%S) batch $PREFIX done" | tee -a "$OUT.batches"
