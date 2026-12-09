#!/usr/bin/env bash
# Start or stop DuplexOmni's own serving stack (thinker vLLM, talker vLLM with its MTP worker,
# orchestrator) on ONE GPU, from the vanilla clone in omni-baselines/DuplexOmni.
#
#live_bridge/duplexomni_stack.sh start # waits until all three answer /health
#live_bridge/duplexomni_stack.sh stop # SIGTERM to each wrapper (never the EngineCore), then waits
#live_bridge/duplexomni_stack.sh status
#
# Upstream's start_thinker_talker_stack.sh hard-codes 8 GPUs (thinker TP 4 on 0-3, talker TP 4 on
# 4-7). Every setting it passes is an environment variable of the upstream servers, so this script
# sets the same ones for one device instead, and changes no upstream file:
#thinker TP 1, gpu_memory_utilization 0.72; talker TP 1, 0.10; MTP worker 0.10.
# The MTP worker loads the 6.2 GiB talker again and needs about 7.1 GiB before any KV cache, so 0.04 failed
#(KV -3.37 GiB); 0.10 leaves it and the talker about 2.2 GiB of KV each (over 100k tokens).
# The weights are about 70.5 GB in bf16, so this needs about 88 GB of the 95.8 GB card free.
# Every server binds 127.0.0.1 (upstream defaults to 0.0.0.0). Bytecode writing is off so the clone
# stays untouched; logs and pids go to $STACK_DIR.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail

: "${FD_SCRATCH:=$DWO_ROOT/var}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(dirname "$HERE")/DuplexOmni"
CORE="$REPO/inference_framework/realtime_serving/serving_core"
PY="$FD_SCRATCH/envs/duplexomni/bin/python"
MODEL="${DUPLEXOMNI_MODEL:-$FD_SCRATCH/hf_cache/hub/models--MuyeHuang--DuplexOmni/snapshots/b8a5ff6395ae51460d0402424fbd3359614a901a}"
STACK_DIR="${STACK_DIR:-$DWO_ROOT/var/tmp/duplexomni/stack}"
THINKER_PORT="${THINKER_PORT:-19999}"
TALKER_PORT="${TALKER_PORT:-20000}"
ORCH_PORT="${ORCH_PORT:-21000}"
GPU="${DUPLEXOMNI_GPU:-0}"
mkdir -p "$STACK_DIR"

COMMON=(env PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 TMPDIR=$DWO_ROOT/var/tmp
        HF_HOME="$FD_SCRATCH/hf_cache" HF_HUB_OFFLINE=1 VLLM_WORKER_MULTIPROC_METHOD=spawn
        PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
        VLLM_CACHE_ROOT="$STACK_DIR/cache/vllm" TORCHINDUCTOR_CACHE_DIR="$STACK_DIR/cache/inductor"
        TRITON_CACHE_DIR="$STACK_DIR/cache/triton" XDG_CACHE_HOME="$STACK_DIR/cache/xdg"
        VLLM_ROOT="$FD_SCRATCH/envs/duplexomni/lib/python3.11/site-packages")
#VLLM_ROOT: the servers put VLLM_ROOT first on sys.path, by default the clone's vllm_qwen3_omni source,
# which has no compiled vllm._C. The env installs the same fork with the precompiled kernels, so point at it.
#The compile caches default to the root disk (~/.cache and /tmp), which was 100% full.

healthy() { curl -sf "http://127.0.0.1:$1/health" > /dev/null 2>&1; }

wait_health() {  # name port pidfile minutes
  local i
  for i in $(seq 1 $(( $4 * 12 ))); do
    healthy "$2" && { echo "$1 ready on 127.0.0.1:$2"; return 0; }
    kill -0 "$(cat "$3")" 2>/dev/null || { echo "$1 died, see $STACK_DIR/$1.log" >&2; return 1; }
    sleep 5
  done
  echo "$1 not healthy after $4 min" >&2; return 1
}

start_one() {  # name then command
  local name=$1; shift
  if [ -f "$STACK_DIR/$name.pid" ] && kill -0 "$(cat "$STACK_DIR/$name.pid")" 2>/dev/null; then
    echo "$name already running (pid $(cat "$STACK_DIR/$name.pid"))" >&2; return 1
  fi
  # The server writes its own pid (bash -c then exec keeps it). $! is the pid of a process setsid may fork
  #away from, so a recorded $! can be dead while the real wrapper runs on (seen stop then missed
  # a thinker holding 70 GB for 20 h).
  rm -f "$STACK_DIR/$name.pid"
  # keep the previous log (a restart used to overwrite the evidence of the last run)
  [ -s "$STACK_DIR/$name.log" ] && mv "$STACK_DIR/$name.log" "$STACK_DIR/$name.$(date -u +%Y%m%dT%H%M%SZ).log"
  (cd "$STACK_DIR" && nohup setsid bash -c 'echo $$ > "$0"; exec "$@"' "$STACK_DIR/$name.pid" "$@" > "$STACK_DIR/$name.log" 2>&1 &)
  local i; for i in $(seq 1 20); do [ -s "$STACK_DIR/$name.pid" ] && break; sleep 0.5; done
  echo "started $name pid $(cat "$STACK_DIR/$name.pid")"
}

stop_one() {
  local f="$STACK_DIR/$1.pid" pid i
  [ -f "$f" ] || return 0
  pid="$(cat "$f")"
  if kill -0 "$pid" 2>/dev/null; then
    kill -TERM "$pid"  # the wrapper only: it shuts its own EngineCore down
    for i in $(seq 1 60); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    kill -0 "$pid" 2>/dev/null && echo "$1 (pid $pid) still alive after 60 s; not escalating" >&2
  fi
  rm -f "$f"; echo "stopped $1"
}

case "${1:-}" in
  start)
    [ -x "$PY" ] || { echo "missing env $PY (run avfd/tools/setup_duplexomni_env.sh)" >&2; exit 1; }
    [ -f "$MODEL/model.safetensors.index.json" ] || { echo "missing weights at $MODEL" >&2; exit 1; }
    start_one thinker "${COMMON[@]}" CUDA_VISIBLE_DEVICES="$GPU" THINKER_HOST=127.0.0.1 THINKER_PORT="$THINKER_PORT" \
      THINKER_MODEL="$MODEL" THINKER_TP=1 THINKER_GPU_MEM_UTIL="${THINKER_GPU_MEM_UTIL:-0.72}" \
      THINKER_HIDDEN_STORE_DIR=0 "$PY" -s "$CORE/server_thinker.py"
    wait_health thinker "$THINKER_PORT" "$STACK_DIR/thinker.pid" 30
    start_one talker "${COMMON[@]}" CUDA_VISIBLE_DEVICES="$GPU" TALKER_HOST=127.0.0.1 TALKER_PORT="$TALKER_PORT" \
      TALKER_MODEL="$MODEL" TALKER_TEMPERATURE=1.0 TALKER_TOP_P=0.9 TALKER_TOP_K=50 TALKER_TP=1 \
      TALKER_GPU_MEM_UTIL="${TALKER_GPU_MEM_UTIL:-0.10}" TALKER_MTP_SUBPROC_CUDA_VISIBLE_DEVICES="$GPU" \
      TALKER_MTP_SUBPROC_TP=1 TALKER_MTP_GPU_MEM_UTIL="${TALKER_MTP_GPU_MEM_UTIL:-0.10}" TALKER_MTP_PROFILE=0 \
      "$PY" -s "$CORE/server_talker.py" --host 127.0.0.1 --port "$TALKER_PORT" --tp 1
    wait_health talker "$TALKER_PORT" "$STACK_DIR/talker.pid" 30
    start_one orchestrator "${COMMON[@]}" ORCH_HOST=127.0.0.1 ORCH_PORT="$ORCH_PORT" \
      THINKER_INTERNAL_URL="http://127.0.0.1:$THINKER_PORT/internal/chat_turn" \
      TALKER_INTERNAL_URL_BASE="http://127.0.0.1:$TALKER_PORT/internal/talker/turn" \
      TALKER_DELETE_URL_BASE="http://127.0.0.1:$TALKER_PORT/v1/talker/session" \
      "$PY" -s "$CORE/server_orchestrator.py"
    wait_health orchestrator "$ORCH_PORT" "$STACK_DIR/orchestrator.pid" 5
    ;;
  stop) stop_one orchestrator; stop_one talker; stop_one thinker ;;
  status)
    for n in thinker:$THINKER_PORT talker:$TALKER_PORT orchestrator:$ORCH_PORT; do
      healthy "${n#*:}" && echo "${n%%:*} up" || echo "${n%%:*} down"
    done ;;
  *) echo "usage: $0 start|stop|status" >&2; exit 2 ;;
esac
