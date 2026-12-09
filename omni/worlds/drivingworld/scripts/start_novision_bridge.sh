#!/usr/bin/env bash
#the GPT Live bridge for the no-vision baseline's drives (docs/NO_VISION_BASELINE.md): the driving bridge's
# settings (forward_text on) with frames=off, on 127.0.0.1:8795, so no picture can reach gpt-live-1 or the delegated gpt-6-astra.
# src/cardrive/transports.py routes gpt-live-1-azastra-medium here when DWO_AGENT_PROMPT_MODE=no_vision. Starting it bills nothing.
# Keys: S2S_OPENAI_LIVE_API_KEY in var/keys/openai_live.env, the AZURE_* variables in harness/.env.calcworld (never printed).
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT
set -uo pipefail
PYB=${BRIDGE_PY:-$DWO_ROOT/var/envs/minicpmo/bin/python}   # the OpenAI backend also runs in the harness env, var/envs/tau2av
BLOG=$DWO_ROOT/var/tmp/live_bridge/novision_8795; mkdir -p "$BLOG"
cd "$DWO_ROOT/baselines"
curl -sf http://127.0.0.1:8795/healthz >/dev/null && { echo "8795 already serves something"; exit 2; }
setsid nohup env -u OPENAI_API_KEY PYTHONNOUSERSITE=1 TMPDIR=${TMPDIR:-$DWO_ROOT/var/tmp} \
  "$PYB" -s -m live_bridge.server --backend openai --host 127.0.0.1 --port 8795 \
  --no-delegation --env-file "$DWO_ROOT/var/keys/openai_live.env" --env-file "$DWO_ROOT/harness/.env.calcworld" --log-dir "$BLOG" \
  --backend-opt protocol=live --backend-opt model=gpt-live-1 --backend-opt api_key_env=S2S_OPENAI_LIVE_API_KEY \
  --backend-opt delegation=client --backend-opt client_brain=azure --backend-opt client_model=gpt-6-astra \
  --backend-opt reasoning_effort=medium --backend-opt frames=off \
  --backend-opt forward_text=on --backend-opt silence_rms=50 --backend-opt stall_s=120 \
  > "$BLOG/server.log" 2>&1 < /dev/null &
echo $! > "$BLOG/pid"; echo "no-vision driving bridge pid $!"
