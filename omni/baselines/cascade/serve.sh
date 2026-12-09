#!/usr/bin/env bash
#A1 cascade servers, vLLM 0.32.0 in envs/cascade-vllm, loopback only.
#serve.sh asr Qwen/Qwen3-ASR-1.7B @ 7278e1e7 on 127.0.0.1:8102
#serve.sh brain Qwen/Qwen3.8-27B-FP8 @ 017b9c7a on 127.0.0.1:8100 (thinking off per request, qwen3_coder or qwen3_xml)
# Memory caps (fractions of the 93.6 GiB card) sized to fit beside local Fish Drama 3 (about 48.5 GiB).
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
E=$DWO_ROOT/var/envs/cascade-vllm
export PYTHONNOUSERSITE=1 HF_HOME=$DWO_ROOT/var/hf_cache HF_HUB_OFFLINE=1 TMPDIR=$DWO_ROOT/var/tmp
export VLLM_CACHE_ROOT=$DWO_ROOT/var/tmp/vllm_cache TRITON_CACHE_DIR=$DWO_ROOT/var/tmp/triton_cache TORCHINDUCTOR_CACHE_DIR=$DWO_ROOT/var/tmp/inductor_cache
# no ninja or nvcc on PATH: keep vLLM off FlashInfer's JIT-compiled sampler (the PyTorch sampler is used)
export VLLM_USE_FLASHINFER_SAMPLER=0 PATH=$E/bin:$PATH
# the system nvcc is older than the 12.9 DeepGEMM's JIT asks for: FP8 GEMMs go to vLLM's CUTLASS / Triton kernels instead
export VLLM_USE_DEEP_GEMM=0
mkdir -p $TRITON_CACHE_DIR $TORCHINDUCTOR_CACHE_DIR $VLLM_CACHE_ROOT
case "$1" in
  asr)
    exec $E/bin/vllm serve Qwen/Qwen3-ASR-1.7B --revision 7278e1e70fe206f11671096ffdd38061171dd6e5 \
      --host 127.0.0.1 --port 8102 --gpu-memory-utilization ${ASR_UTIL:-0.075} --max-model-len 2048 \
      --max-num-seqs 2 --max-num-batched-tokens 2048 --limit-mm-per-prompt '{"audio": 1}' ;;
  brain)
    exec $E/bin/vllm serve Qwen/Qwen3.8-27B-FP8 --revision 017b9c7af6b5689d5dd426a76e0bc077eb5ca20a \
      --host 127.0.0.1 --port 8100 --max-model-len ${BRAIN_LEN:-32768} --gpu-memory-utilization ${BRAIN_UTIL:-0.385} \
      --max-num-seqs 4 --enable-auto-tool-choice --tool-call-parser ${TOOL_PARSER:-qwen3_coder} --reasoning-parser qwen3 \
      --limit-mm-per-prompt '{"image": 3, "video": 0}' --enable-prefix-caching --gdn-prefill-backend triton ;;
  *) echo "usage: serve.sh asr|brain"; exit 2 ;;
esac
