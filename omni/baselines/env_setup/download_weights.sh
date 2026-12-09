#!/usr/bin/env bash
# Download model weights at the exact revisions the benchmark used. Weights are not shipped.
#bash baselines/env_setup/download_weights.sh gander|venus|duplexomni|a1|vap|whisper|all
# Weights land in the Hugging Face cache var/hf_cache (the VAP models in var/cache/hf, as the listener expects).
# Needs huggingface_hub in the Python that runs this (tau2av has it). Set HF_TOKEN if a repo needs a login.
set -euo pipefail
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
cd "$DWO_ROOT"
PY="${DWO_PYTHON:-var/envs/tau2av/bin/python}"
get() {  # cache_dir repo revision
  HF_HOME="$1" "$PY" -s -c "import sys; from huggingface_hub import snapshot_download as d; print(d(sys.argv[1], revision=sys.argv[2], max_workers=8))" "$2" "$3"
}
H=var/hf_cache; V=var/cache/hf
case "${1:-all}" in
  gander)     get $H Gander-Omni/Gander 24fc4cc8543f95daf99be53b6199403a7732688f
              get $H mobiuslabsgmbh/faster-whisper-large-v3-turbo 0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf ;;
  venus)      get $H inclusionAI/Realtime-Venus ad42af5f6c77936377626e016cccb7147b6a723f ;;
  duplexomni) get $H MuyeHuang/DuplexOmni b8a5ff6395ae51460d0402424fbd3359614a901a ;;
  a1)         get $H Qwen/Qwen3-ASR-1.7B 7278e1e70fe206f11671096ffdd38061171dd6e5
              get $H Qwen/Qwen3.8-27B-FP8 017b9c7af6b5689d5dd426a76e0bc077eb5ca20a
              get $H fishaudio/drama-3 78e5ab79e49aa9a25abe8799eff2c4d73a1c3216 ;;
  vap)        get $V maai-kyoto/vap_en_kyoto 8450d1d8bba95f1e240a82667b29cbc105b4ef78
              get $V maai-kyoto/vap_bc_en 3ff203ce14de279045eb1b145a1dd24caa8f1c9d
              get $V maai-kyoto/continuous-mimi-onnx 303ef4ec0c70e4c71b67ea166acd26dd0d96655c
              get $V maai-kyoto/vap_en 7135e1b30e2e660e8f40076df1872e055eaf8ddc
              get $V maai-kyoto/vap_tri b317a29563d1a0b4288cf1f55e99c266c255f52f ;;
  whisper)    get $H mobiuslabsgmbh/faster-whisper-large-v3-turbo 0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf ;;
  all)        for m in vap whisper gander venus duplexomni a1; do bash "$0" "$m"; done ;;
  *) echo "unknown model set: $1" >&2; exit 2 ;;
esac
