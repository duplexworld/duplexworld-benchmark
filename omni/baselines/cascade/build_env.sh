#!/usr/bin/env bash
#cascade-vllm env: vLLM 0.32.0 serving Qwen/Qwen3.8-27B-FP8 and Qwen/Qwen3-ASR-1.7B. Exact pins only..
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail
export UV_CACHE_DIR=$DWO_ROOT/var/tmp/uv_cache TMPDIR=$DWO_ROOT/var/tmp
uv venv --python 3.12 $DWO_ROOT/var/envs/cascade-vllm
uv pip install --python $DWO_ROOT/var/envs/cascade-vllm/bin/python "vllm[audio]==0.32.0" "transformers==5.19.0"
uv pip freeze --python $DWO_ROOT/var/envs/cascade-vllm/bin/python > $DWO_ROOT/var/envs/cascade-vllm/requirements.lock.txt
echo BUILD_OK
