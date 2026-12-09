#!/usr/bin/env bash
# Open model behind the live bridge in brain mode (each open model with the back brain its design
# expects, Azure GPT-6 Luna or Astra). The brain model is chosen per call by the URL prefix /brain/<model>/ (run_full.sh
# AGENT=<model>-luna|<model>-astra); --brain-model gpt-6-luna is only the fallback. Binds 127.0.0.1. Writes the PID.
# Usage: start_bridge.sh gander|venus|duplexomni [extra --backend-opt K=V ...]
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -uo pipefail
M=$1; shift
D=$DWO_ROOT/baselines/open_runs
H=$DWO_ROOT/harness
PYB=$DWO_ROOT/var/envs/minicpmo/bin/python
case "$M" in gander) PORT=8765; EXTRA=(--backend-opt context_max_units=128) ;; venus) PORT=8766; EXTRA=() ;; duplexomni) PORT=8768; EXTRA=() ;; *) echo "model?" >&2; exit 2 ;; esac
curl -sf -m 3 http://127.0.0.1:$PORT/healthz >/dev/null && { echo "port $PORT already serves something"; exit 2; }
BLOG=$DWO_ROOT/var/runs/bridge_logs/brain_$M; mkdir -p $BLOG   # persistent disk, pushed with dwo-lab-duplex
cd $DWO_ROOT/baselines
setsid nohup env PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp \
  HF_HOME=$DWO_ROOT/var/hf_cache HF_HUB_OFFLINE=1 \
  $PYB -s -m live_bridge.server --backend $M --host 127.0.0.1 --port $PORT --env-file $H/.env.calcworld --log-dir $BLOG \
  --brain-model gpt-6-luna --backend-opt brain=on "${EXTRA[@]}" "$@" > $BLOG/server.log 2>&1 < /dev/null &
echo $! > $D/pid_bridge_$M.txt; echo "bridge $M pid $! port $PORT log $BLOG/server.log"
