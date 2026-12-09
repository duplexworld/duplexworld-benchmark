#!/usr/bin/env bash
# start the VAP sidecar on 127.0.0.1:${PORT:-8890} (CPU only), PID to var/runs/sidecar.pid
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${PORT:-8890}"
LOG=$DWO_ROOT/var/runs/sidecar_logs; mkdir -p "$LOG"
if curl -sf -m 2 "http://127.0.0.1:$PORT/healthz" >/dev/null; then echo "already up on 127.0.0.1:$PORT"; exit 0; fi
VAP_THREADS="${VAP_THREADS:-4}"   # [tau2-av] CPU threads for the VAP model (default 4, as before)
CUDA_VISIBLE_DEVICES="" OMP_NUM_THREADS=$VAP_THREADS HF_HOME=$DWO_ROOT/var/cache/hf HF_HUB_OFFLINE=1 \
  nohup $DWO_ROOT/var/envs/maai/bin/python -s "$HERE/vap_sidecar.py" --port "$PORT" --threads "$VAP_THREADS" \
  > "$LOG/sidecar_$PORT.out" 2>&1 &
echo $! > $DWO_ROOT/var/runs/sidecar.pid
for i in $(seq 1 60); do curl -sf -m 2 "http://127.0.0.1:$PORT/healthz" >/dev/null && { echo "up on 127.0.0.1:$PORT pid $(cat $DWO_ROOT/var/runs/sidecar.pid)"; exit 0; }; sleep 1; done
echo "sidecar did not come up; see $LOG/sidecar_$PORT.out" >&2; exit 1
