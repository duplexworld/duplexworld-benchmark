#!/usr/bin/env bash
# fetch every model the audio metrics use into var/ (open weights only, nothing billed, no keys)
#bash metrics/fetch_models.sh (after: bash baselines/env_setup/setup_envs.sh metrics-audio)
#
#var/models/mos/dnsmos/ DNSMOS P.835 sig_bak_ovr.onnx and P.808 model_v8.onnx (microsoft/DNS-Challenge)
#var/models/mos/NISQA/ NISQA v2 code and weights (gabrielmittag/NISQA, pinned commit, plus nisqa_long_input.patch)
#var/models/utmosv2/ UTMOSv2 fusion_stage3 weights (sarulab-speech/UTMOSv2; the library's own downloader)
#var/cache/torch_hub/ UTMOS22 strong (tarepan/SpeechMOS v1.2.0, torch.hub)
#var/hf_cache/ speechbrain/spkrec-ecapa-voxceleb, audeering/wav2vec2-large-robust-24-ft-age-gender
# Each step is skipped when its files are already there; checksums are verified where the files are fixed.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PY="var/envs/metrics-audio/bin/python"
[ -x "$PY" ] || { echo "build the env first: bash baselines/env_setup/setup_envs.sh metrics-audio" >&2; exit 2; }
M=var/models/mos
mkdir -p "$M/dnsmos" var/models/utmosv2 var/cache/torch_hub var/hf_cache

DNS=https://github.com/microsoft/DNS-Challenge/raw/master/DNSMOS/DNSMOS
for f in sig_bak_ovr.onnx model_v8.onnx; do
  [ -s "$M/dnsmos/$f" ] || curl -sSfL "$DNS/$f" -o "$M/dnsmos/$f"
done
( cd "$M/dnsmos" && sha256sum -c --quiet - <<'EOF'
269fbebdb513aa23cddfbb593542ecc540284a91849ac50516870e1ac78f6edd  sig_bak_ovr.onnx
9246480c58567bc6affd4200938e77eef49468c8bc7ed3776d109c07456f6e91  model_v8.onnx
EOF
)

[ -d "$M/NISQA/.git" ] || git clone -q https://github.com/gabrielmittag/NISQA.git "$M/NISQA"
git -C "$M/NISQA" checkout -q fe84f0f252abec382b24367d5b22498a7ce34dbb
# lift the checkpoint's 1300-window input cap (long agent turns); NISQA_MS_MAX_SEGMENTS overrides the new 20000
git -C "$M/NISQA" apply --reverse --check "$ROOT/metrics/nisqa_long_input.patch" 2>/dev/null \
  || git -C "$M/NISQA" apply "$ROOT/metrics/nisqa_long_input.patch"
( cd "$M/NISQA" && echo "7ec4cf937514dd3f8860b21e66fabd8ca87a168572675ef8d979c4c4ad2e805c  weights/nisqa.tar" | sha256sum -c --quiet - )

#the Python side: the library downloaders, pointed into var/ by dwmetrics.paths.model_env
(cd metrics && env PYTHONNOUSERSITE=1 PYTHONPATH=. "../$PY" -s - <<'EOF'
from dwmetrics.paths import model_env
model_env()
import torch
import utmosv2
utmosv2.create_model(pretrained=True)                                     # UTMOSv2 weights
torch.hub.load("tarepan/SpeechMOS:v1.2.0", "utmos22_strong", trust_repo=True)  # UTMOS22
from huggingface_hub import snapshot_download
for repo in ("speechbrain/spkrec-ecapa-voxceleb", "audeering/wav2vec2-large-robust-24-ft-age-gender"):
    snapshot_download(repo)
print("audio metric models ready")
EOF
)
