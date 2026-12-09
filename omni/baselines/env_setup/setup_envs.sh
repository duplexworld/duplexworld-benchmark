#!/usr/bin/env bash
# Build one Python environment under var/envs/<name> from the pinned requirements in requirements/<name>.txt.
#bash baselines/env_setup/setup_envs.sh tau2av|osworld-calc|maai|asr-whisper|minicpmo|duplexomni|cascade-vllm|fish-drama3|qwen3omni|metrics-audio
# Needs uv (https://docs.astral.sh/uv/). uv downloads the Python version itself.
set -euo pipefail
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT
cd "$DWO_ROOT"
E="${1:?usage: setup_envs.sh <env name>}"
ENV="var/envs/$E"; PY="$ENV/bin/python"; REQ="requirements/$E.txt"
torch_index() { echo "--extra-index-url https://download.pytorch.org/whl/$1 --index-strategy unsafe-best-match"; }
case "$E" in
  tau2av)
    uv venv -q --python 3.12 "$ENV"
    uv pip install --python "$PY" -r harness/requirements-cuw.txt
    uv pip install --python "$PY" --no-deps -e harness ;;
  osworld-calc)
    uv venv -q --python 3.11 "$ENV"
    uv pip install --python "$PY" -r "$REQ" $(torch_index cu124) ;;
  maai)
    uv venv -q --python 3.11 "$ENV"
    grep -v '^maai' "$REQ" > var/tmp/maai_req.txt
    uv pip install --python "$PY" -r var/tmp/maai_req.txt $(torch_index cpu)
    [ -d var/cache/MaAI/.git ] || git clone https://github.com/MaAI-Kyoto/MaAI var/cache/MaAI
    git -C var/cache/MaAI checkout -q 113efb75293f166ad4a15240d7a3b145886ad37f
    uv pip install --python "$PY" --no-deps var/cache/MaAI ;;
  asr-whisper)
    uv venv -q --python 3.12 "$ENV"
    uv pip install --python "$PY" -r "$REQ" ;;
  minicpmo)
    # the builder (from the upstream demo's own recipe) needs baselines/MiniCPM-o-Demo: clone_model_repos.sh first
    uv venv -q --seed --python 3.10 "$ENV"
    bash baselines/env_setup/setup_minicpmo_env.sh ;;
  duplexomni)
    # builds the DuplexOmni vllm fork on top of the stock vllm 0.16.0 kernels; needs baselines/DuplexOmni
    bash baselines/env_setup/setup_duplexomni_env.sh ;;
  cascade-vllm)
    bash baselines/cascade/build_env.sh ;;
  fish-drama3)
    uv venv -q --python 3.12 "$ENV"
    grep -v '^sglang-omni' "$REQ" > var/tmp/fish_req.txt
    uv pip install --python "$PY" --prerelease=allow -r var/tmp/fish_req.txt $(torch_index cu130)
    [ -d var/cache/sglang-omni/.git ] || git clone https://github.com/sgl-project/sglang-omni.git var/cache/sglang-omni
    git -C var/cache/sglang-omni checkout -q b1097644c09fd3dbe00c26e46d114dbec87f923d
    uv pip install --python "$PY" --no-deps --override baselines/fish_drama3/uv_overrides.txt var/cache/sglang-omni ;;
  qwen3omni)
    uv venv -q --python 3.11 "$ENV"
    uv pip install --python "$PY" -r "$REQ" $(torch_index cu132) ;;
  metrics-audio)
    # the audio metrics (UTMOSv2 and the other MOS predictors, voice flip); UTMOSv2 from its repo at a pinned commit.
    # Then fetch the model files: bash metrics/fetch_models.sh
    uv venv -q --python 3.11 "$ENV"
    grep -v '^utmosv2' "$REQ" > var/tmp/metrics_audio_req.txt
    uv pip install --python "$PY" -r var/tmp/metrics_audio_req.txt
    uv pip install --python "$PY" --no-deps "git+https://github.com/sarulab-speech/UTMOSv2.git@cc2700db57bb83ee13dc31ebe1b868c254e15d09" ;;
  *) echo "unknown env: $E" >&2; exit 2 ;;
esac
"$PY" -c "import sys; print('$E ok, python', sys.version.split()[0])"
