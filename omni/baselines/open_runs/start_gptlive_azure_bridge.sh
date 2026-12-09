#!/usr/bin/env bash
#GPT Live bridge, client delegation: GPT Live (OpenAI, prepaid) is the voice; the work it delegates is
# done by our own agent loop on Azure OpenAI gpt-6-astra (postpaid), not by OpenAI's Responses back end.
# Same frame and stall settings as start_gptlive_bridge.sh (frame_moments=user_turn_end, frame_max_side=768, stall_s=120).
# In client mode the frames go to the Azure loop (newest at delegation time and after each tool result, window of 3
# images), not to Live. Binds 127.0.0.1:8784. Azure variables come from the harness env file, the Live key from
#var/keys/openai_live.env (S2S_OPENAI_LIVE_API_KEY). BRIDGE_FRAMES=off drops any frame a call sends (the no-vision baseline).
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -uo pipefail
H=$DWO_ROOT/harness
PYB=${BRIDGE_PY:-$DWO_ROOT/var/envs/minicpmo/bin/python}   # BRIDGE_PY: the OpenAI backend also runs in the harness env, var/envs/tau2av
BLOG=$DWO_ROOT/var/tmp/live_bridge/gptlive_azure_full1; mkdir -p $BLOG
cd $DWO_ROOT/baselines
curl -sf http://127.0.0.1:8784/healthz >/dev/null && { echo "8784 already serves something"; exit 2; }
setsid nohup env -u OPENAI_API_KEY PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp \
  $PYB -s -m live_bridge.server --backend openai --host 127.0.0.1 --port 8784 \
  --no-delegation --env-file $DWO_ROOT/var/keys/openai_live.env --env-file $H/.env.calcworld --log-dir $BLOG \
  --backend-opt protocol=live --backend-opt model=gpt-live-1 --backend-opt api_key_env=S2S_OPENAI_LIVE_API_KEY \
  --backend-opt delegation=client --backend-opt client_brain=azure --backend-opt client_model=gpt-6-astra \
  --backend-opt reasoning_effort=medium --backend-opt frames=${BRIDGE_FRAMES:-on} --backend-opt frame_detail=low \
  --backend-opt frame_moments=user_turn_end,tool_result --backend-opt frame_max_side=768 --backend-opt frame_quality=75 \
  --backend-opt client_frame_window=3 --backend-opt silence_rms=50 --backend-opt stall_s=120 \
  > $BLOG/server.log 2>&1 < /dev/null &
echo $! > $DWO_ROOT/baselines/open_runs/pid_gptlive_azure_bridge.txt; echo "gptlive azure bridge pid $!"
