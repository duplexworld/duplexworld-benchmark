#!/bin/bash
# Start the GPT Live bridge with client delegation to gpt-6-astra (medium) on Azure, written down once instead of
# retyped per run.
#
# Plain version: GPT Live is the voice and the ear; gpt-6-astra writes the answers and runs the tools.
#
#BRIDGE_ENV_FILES="<openai live env> <azure env>" bash start_gptlive_azastra.sh <log_dir> [port]   # default port 8789
#
# The env files must define S2S_OPENAI_LIVE_API_KEY (GPT Live) and AZURE_API_BASE, AZURE_API_KEY (Azure Astra); they are
# passed in, not named here, so this tree does not depend on the harness tree. Binds 127.0.0.1 only. Prints the PID.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
LOG=${1:?log dir}
PORT=${2:-8789}
: "${BRIDGE_ENV_FILES:?set BRIDGE_ENV_FILES to the env files with the GPT Live and Azure keys}"
ENVARGS=()
for f in $BRIDGE_ENV_FILES; do [ -f "$f" ] || { echo "no env file $f" >&2; exit 2; }; ENVARGS+=(--env-file "$f"); done
if ss -ltn | grep -q "127.0.0.1:$PORT "; then echo "port $PORT is already in use" >&2; exit 3; fi
PY=${BRIDGE_PY:-$DWO_ROOT/var/envs/minicpmo/bin/python}
mkdir -p "$LOG/audio"
cd "$(dirname "$0")/.."
PYTHONNOUSERSITE=1 nohup "$PY" -s -m live_bridge.server --backend openai --host 127.0.0.1 --port "$PORT" --no-delegation \
  "${ENVARGS[@]}" --log-dir "$LOG" \
  --backend-opt protocol=live --backend-opt model=gpt-live-1 --backend-opt api_key_env=S2S_OPENAI_LIVE_API_KEY \
  --backend-opt delegation=client --backend-opt client_brain=azure --backend-opt client_model=gpt-6-astra \
  --backend-opt reasoning_effort=medium --backend-opt frames=on --backend-opt frame_detail=low \
  --backend-opt frame_moments=user_turn_end,tool_result --backend-opt frame_max_side=768 --backend-opt frame_quality=75 \
  --backend-opt client_frame_window=3 --backend-opt silence_rms=50 --backend-opt stall_s=120 \
  --backend-opt input_dump="$LOG/audio" > "$LOG/server.out" 2>&1 &
echo $! > "$LOG/bridge.pid"
for i in $(seq 1 30); do
  curl -sf -m 2 "http://127.0.0.1:$PORT/healthz" > /dev/null && { echo "bridge up on 127.0.0.1:$PORT, pid $(cat "$LOG/bridge.pid")"; exit 0; }
  sleep 1
done
echo "bridge did not answer /healthz in 30 s; see $LOG/server.out" >&2
exit 1
