#!/usr/bin/env bash
# Build the DuplexOmni serving environment (arXiv 2606.09186).
#
#tools/setup_duplexomni_env.sh
#
# DuplexOmni serves through a fork of vLLM 0.16.0 that ships in its repo under
# inference_framework/vllm_qwen3_omni. The fork changes Python files only: its
#csrc/ is byte-identical to upstream v0.16.0 (checked against the
# v0.16.0 tag, 0 differing files), so the compiled kernels of the official
# vllm-0.16.0 wheel are reused through VLLM_USE_PRECOMPILED instead of a
# multi-hour CUDA build.
#
# The clone under omni-baselines/DuplexOmni stays vanilla. The fork is copied to
# a scratch directory and installed from the copy, so no build artefacts are
# written into the clone.
#
# Exact pins, never a lower bound:
#vllm 0.16.0 (the fork's base), torch 2.9.1 / torchaudio 2.9.1 /
#torchvision 0.24.1 (the fork's requirements/cuda.txt),
#transformers 4.57.6 (the checkpoint's config.json transformers_version).
#
# Nothing here touches the GPU.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -euo pipefail

: "${FD_SCRATCH:=$DWO_ROOT/var}"
FD="$(d="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; \
      while [ "$d" != / ] && [ ! -e "$d/.git" ] && [ ! -e "$d/SETUP.md" ]; do d="$(dirname "$d")"; done; \
      echo "$d")"
REPO="$DWO_ROOT/baselines/DuplexOmni"
ENV="$FD_SCRATCH/envs/duplexomni"
WORK="${DUPLEXOMNI_BUILD_DIR:-$DWO_ROOT/var/tmp/duplexomni/build}"

export PYTHONNOUSERSITE=1
export UV_CACHE_DIR="$FD_SCRATCH/pip_cache/uv"
export TMPDIR="${TMPDIR:-$DWO_ROOT/var/tmp/tmpdir}"
mkdir -p "$WORK" "$TMPDIR"

[ -d "$REPO/inference_framework/vllm_qwen3_omni" ] || { echo "missing $REPO" >&2; exit 1; }

if [ ! -x "$ENV/bin/python" ]; then
  uv venv --python 3.11 "$ENV"
fi
PY="$ENV/bin/python"

# 1. Upstream vllm 0.16.0 and its exact dependency set (pulls torch 2.9.1).
uv pip install --python "$PY" "vllm==0.16.0"
uv pip install --python "$PY" "torch==2.9.1" "torchaudio==2.9.1" "torchvision==0.24.1" \
  "transformers==4.57.6" "soundfile==0.13.1" "av==15.1.0" "librosa==0.11.0" "websockets==15.0.1"

# 2. The fork, from a scratch copy, reusing the 0.16.0 wheel's compiled kernels.
WHEEL_DIR="$WORK/wheel"
mkdir -p "$WHEEL_DIR"
WHEEL="$WHEEL_DIR/vllm-0.16.0-cp38-abi3-manylinux_2_31_x86_64.whl"
if [ ! -f "$WHEEL" ]; then
  URL="$(curl -sf https://pypi.org/pypi/vllm/0.16.0/json | "$PY" -s -I -c "import sys,json;print([u['url'] for u in json.load(sys.stdin)['urls'] if u['filename'].endswith('x86_64.whl')][0])")"
  curl -sfL "$URL" -o "$WHEEL.part" && mv "$WHEEL.part" "$WHEEL"
fi
COPY="$WORK/vllm_qwen3_omni"
rm -rf "$COPY"
cp -r "$REPO/inference_framework/vllm_qwen3_omni" "$COPY"
VLLM_USE_PRECOMPILED=1 VLLM_PRECOMPILED_WHEEL_LOCATION="$WHEEL" VLLM_VERSION_OVERRIDE=0.16.0 \
  uv pip install --python "$PY" --no-deps --no-build-isolation "$COPY" || \
VLLM_USE_PRECOMPILED=1 VLLM_PRECOMPILED_WHEEL_LOCATION="$WHEEL" VLLM_VERSION_OVERRIDE=0.16.0 \
  uv pip install --python "$PY" --no-deps "$COPY"

# 3. Verify, without a CUDA context: the fork's talker model is registered.
cd "$WORK"
"$PY" -s -I -c "
import vllm, torch, transformers
from vllm.model_executor.models.registry import _VLLM_MODELS
assert vllm.__version__.startswith('0.16.0'), vllm.__version__
assert torch.__version__.startswith('2.9.1'), torch.__version__
assert transformers.__version__ == '4.57.6', transformers.__version__
assert 'Qwen3OmniMoeTalkerForConditionalGeneration' in _VLLM_MODELS, 'fork not installed'
print('ok vllm', vllm.__version__, 'torch', torch.__version__, 'transformers', transformers.__version__)
"
