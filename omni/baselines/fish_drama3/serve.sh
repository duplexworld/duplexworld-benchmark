#!/usr/bin/env bash
#Fish Audio Drama 3 (fishaudio/drama-3, FP8 experts) on SGLang-Omni 0.2.0, 127.0.0.1:8870 only (rebuilt after the
# scratch wipe). Sized to sit beside one native model on the H100: engine 0.45 of the card, vocoder 0.08, max_new_tokens 1024 (one sentence at a time), preprocessing 3 GiB.
#Usage: serve.sh (foreground; logs to serve.log; pid in serve.pid). Stop: stop.sh
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
D=$DWO_ROOT/baselines/fish_drama3
E=$DWO_ROOT/var/envs/fish-drama3
M=$(ls -d $DWO_ROOT/var/hf_cache/hub/models--fishaudio--drama-3/snapshots/*/ | head -1)
export HF_HOME=$DWO_ROOT/var/hf_cache HF_HUB_OFFLINE=1 TMPDIR=$DWO_ROOT/var/tmp PYTHONNOUSERSITE=1
export SGLANG_ENABLE_JIT_DEEPGEMM=0   # DeepGEMM JIT needs nvcc 12.9+, this box has 12.5
export XDG_CACHE_HOME=$DWO_ROOT/var/tmp/xdg TRITON_CACHE_DIR=$DWO_ROOT/var/tmp/triton_cache
export CUDA_HOME="$E/lib/python3.12/site-packages/nvidia/cu13"   # the venv's CUDA 13 nvcc for sglang's JIT kernels (system nvcc is 12.5)
export PATH="$E/bin:$CUDA_HOME/bin:$PATH"   # ninja and nvcc live in the venv
cd "$D"
echo $$ > "$D/serve.pid"
exec "$E/bin/sgl-omni" serve --model-path "$M" --host 127.0.0.1 --port ${FISH_PORT:-8870} \
  --allowed-local-media-path "$D/voices" \
  --tts_engine.gpu_memory_fraction ${FISH_ENGINE_FRAC:-0.45} --vocoder.gpu_memory_fraction ${FISH_VOCODER_FRAC:-0.08} \
  --preprocessing.total_reserve_bytes 3GiB --vocoder.factory.codec_path "$M" \
  --tts_engine.factory.max_running_requests 4 --tts_engine.factory.context_length 8192 --tts_engine.factory.max_new_tokens 1024
