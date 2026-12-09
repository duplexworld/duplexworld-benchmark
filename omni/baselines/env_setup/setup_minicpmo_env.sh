#!/usr/bin/env bash
# Build the MiniCPM-o 4.5 environment.
#
# Separate from envs/voicechat on purpose and permanently. VoiceChat is pinned to
# torch 2.10 with compiled mamba_ssm and causal_conv1d; this needs torch 2.8 and
# transformers 4.51.0 exactly. They cannot share.
#
# The env goes on var because it is rebuildable by this script. The demo
# code and every output stay on var/external. See tools/check_storage.sh.
#
# We do NOT call the demo's own install.sh: it hardcodes VENV_DIR=".venv/base",
# which would put a 10 GB env inside the git checkout on the persistent disk.
# The pip steps below are the same ones it runs.
#
# Usage: bash tools/setup_minicpmo_env.sh
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it

# Paths are derived, not hard-coded, so this runs from any clone on any disk.
# FD is this repo; FD_SCRATCH is the big disk and can be overridden by exporting
# it before the call.
FD="$(d="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; \
      while [ "$d" != / ] && [ ! -e "$d/.git" ] && [ ! -e "$d/SETUP.md" ]; do d="$(dirname "$d")"; done; \
      echo "$d")"
: "${FD_SCRATCH:=$DWO_ROOT/var}"
set -euo pipefail

ENV_PREFIX="$FD_SCRATCH"/envs/minicpmo
DEMO_DIR="$DWO_ROOT"/baselines/MiniCPM-o-Demo
export PIP_CACHE_DIR="$FD_SCRATCH"/pip_cache
export HF_HOME="$FD_SCRATCH"/hf_cache
export PYTHONNOUSERSITE=1

step() { echo; echo "=========== $* ==========="; date -Is; }
die()  { echo "ERROR: $*" >&2; exit 1; }

[ -d "$DEMO_DIR" ] || die "$DEMO_DIR missing. Clone OpenBMB/MiniCPM-o-Demo first."

step "1. python 3.10 venv at $ENV_PREFIX"
# Upstream pins python 3.10. Do not substitute: transformers 4.51.0 is itself a
# hard pin and the combination is what they test.
if [ ! -x "$ENV_PREFIX/bin/python" ]; then
  python3.10 -m venv "$ENV_PREFIX"
fi
PY="$ENV_PREFIX/bin/python"
PIP="$PY -s -m pip"
$PY --version
$PIP install --upgrade pip setuptools wheel

step "2. torch 2.8.0 stack"
$PIP install "torch==2.8.0" "torchaudio==2.8.0"

step "3. demo requirements, minus librosa"
# transformers==4.51.0 is exact. The model README warns other versions have
# compatibility issues, and minicpmo-utils caps at <4.53.0 anyway.
#
# minicpmo-utils MUST carry the [all] extra. Without it the import succeeds and
#then init_tts dies with "Please install Token2wav via: pip install
# minicpmo-utils[all]", which is a confusing place to discover a missing extra.
#
# Why librosa is stripped out here: the demo's requirements.txt asks for both
# minicpmo-utils[all] and librosa>=0.10.2, but every published minicpmo-utils
# (checked 1.0.5 and 1.0.6, and 1.0.6 is latest) hard-pins librosa==0.9.0. Pip's
# resolver cannot satisfy both in one invocation and exits ResolutionImpossible.
# Upstream's own install.sh runs exactly that one command, so it fails the same
# way. Two invocations is the fix, and the second one is deliberate, see step 4.
REQ_TMP=$(mktemp)
grep -viE '^\s*librosa' "$DEMO_DIR/requirements.txt" > "$REQ_TMP"
$PIP install -r "$REQ_TMP"
rm -f "$REQ_TMP"

step "3b. minicpmo-utils exact pin 1.0.6"
# The demo requirements say >=1.0.5, which resolves to 1.0.7 (2026-10). 1.0.7 Token2wav needs
# config.yaml and hift_original.pt, absent from the pinned MiniCPM-o snapshot 503e7542, so loading
# dies with FileNotFoundError. 1.0.6 is what Gander (>=1.0.6) and Realtime-Venus (==1.0.6) record.
$PIP install --no-deps "minicpmo-utils==1.0.6"

step "4. librosa override, on purpose"
# This intentionally breaks minicpmo-utils' declared librosa==0.9.0 pin, and pip
# will warn about it. Do not "fix" the warning by reverting.
#
# librosa 0.9.0 imports pkg_resources, which modern setuptools no longer ships,
# so it crashes on import. The demo's requirements.txt carries a comment saying
# exactly this: 0.9.x breaks preset loading, which makes the system-prompt entry
# point vanish. Upstream wants >=0.10.2; their pin metadata just never caught up.
$PIP install "librosa>=0.10.2"

# flash-attn is deliberately not installed. The model defaults to sdpa, upstream
# measures flash-attn at only 5 to 15 percent faster, their install.sh has the
# step commented out under "Not Recommended", and the Whisper audio encoder falls
# back to sdpa regardless. For an audio-only demo the payoff is about zero, and
# skipping it avoids the nvcc 12.0 versus torch cu128 mismatch on this box.

step "5. verify"
$PY -s - <<'PYEOF'
import torch, transformers
print("torch", torch.__version__, "cuda", torch.cuda.is_available(),
      torch.cuda.get_device_name(0) if torch.cuda.is_available() else "")
print("transformers", transformers.__version__)
assert transformers.__version__ == "4.51.0", "transformers must be exactly 4.51.0"
import librosa; print("librosa", librosa.__version__)
assert tuple(int(x) for x in librosa.__version__.split(".")[:2]) >= (0, 10), "librosa must be >= 0.10.2"
import soundfile, fastapi, uvicorn, yaml, numpy
print("soundfile", soundfile.__version__, "fastapi", fastapi.__version__, "numpy", numpy.__version__)
try:
    import stepaudio2  # ships with minicpmo-utils[all]; init_tts() needs it
    print("stepaudio2 ok (Token2wav available)")
except ImportError as e:
    raise SystemExit(f"minicpmo-utils[all] extra missing, speech output will fail: {e}")
PYEOF

step "DONE"
echo "env: $ENV_PREFIX"
