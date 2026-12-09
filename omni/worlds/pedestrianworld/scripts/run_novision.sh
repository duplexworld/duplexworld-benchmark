#!/usr/bin/env bash
# The no-vision baseline's batch runner (omni docs/NO_VISION_BASELINE.md): GPT Live with GPT-6 Astra at
# medium on the live bridge (127.0.0.1:8784, src/call/transports.py), the paper's user unchanged, frames drawn and kept in the record
# but never sent to the agent, zoom_map off, the glasses' silent cards not fired (DWO_AGENT_PROMPT_MODE=no_vision). No spend cap: the
# only per-call limit is the 600 s call cap.
#usage: OUT=/path/results.tsv PAR=3 scripts/run_novision.sh ped_e10 ped_e11... (calls are named novision1_<id without ped_>)
#PEDESTRIANWORLD_RENDER=soft on a machine without a GPU (software WebGL, SwiftShader); the default, gpu, needs Vulkan
#PEDESTRIANWORLD_EXPERIMENTS: where the records go (default worlds/pedestrianworld/experiments)
#PEDESTRIANWORLD_SPEND_LEDGER: the spend ledger (default experiments/spend.tsv)
#DWO_PY: the harness Python (default $DWO_ROOT/var/envs/tau2av/bin/python); TMPDIR: scratch space
set -u
export DWO_AGENT_PROMPT_MODE=no_vision
export PREFIX=${PREFIX:-novision1}
export CALL_ARGS="${CALL_ARGS:---ledger-cap-usd 1000000}"
exec bash "$(dirname "$0")/run_batch.sh" "$@"
