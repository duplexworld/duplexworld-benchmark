#!/usr/bin/env bash
# Start upstream Gander's own ASR server (Gander/minicpm_ft/mcpmft/infer/asr.py, the module RT asr_process.py runs in
# its managed mode) for the bridge's brain=on path. Bound to 127.0.0.1 only. Deviation from upstream: the weights are
# faster-whisper-large-v3-turbo (the only faster-whisper model on this box) instead of large-v3.
# Env: tau2av has faster_whisper, fastapi and uvicorn; the CUDA libs come from the asr-whisper env.
#Usage: live_bridge/gander_asr.sh [--device cuda|cpu] [--port 8995] (cpu uses int8; no GPU needed)
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
ROOT=$DWO_ROOT/baselines
ENVS=$DWO_ROOT/var/envs
SNAP=$(ls -d $DWO_ROOT/var/hf_cache/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo/snapshots/* | head -1)
DEVICE=cuda; PORT=8995
while [ $# -gt 0 ]; do case "$1" in --device) DEVICE=$2; shift 2;; --port) PORT=$2; shift 2;; *) echo "unknown $1" >&2; exit 2;; esac; done
COMPUTE=float16; [ "$DEVICE" = cpu ] && COMPUTE=int8
NV=$(ls -d $ENVS/asr-whisper/lib/python3*/site-packages/nvidia/*/lib 2>/dev/null | tr '\n' ':')
export PYTHONNOUSERSITE=1 PYTHONPATH=$ROOT/Gander/minicpm_ft LD_LIBRARY_PATH="${NV}${LD_LIBRARY_PATH:-}"
exec $ENVS/tau2av/bin/python -s -m mcpmft.infer.asr --model "$SNAP" --host 127.0.0.1 --port "$PORT" \
  --device "$DEVICE" --compute-type "$COMPUTE" --beam-size 3 --vad-threshold 0.6 --min-frame-rms 0.0035 \
  --min-peak 0.01 --min-active-speech-ms 210
