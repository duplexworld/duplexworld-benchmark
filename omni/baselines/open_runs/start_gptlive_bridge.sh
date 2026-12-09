#!/usr/bin/env bash
#GPT Live bridge for the full1 run. The project lead first chose "end of user turn + every tool call", then (17:15) "stick to the after user turn only way... these agents tend to call too many tools".
# So these are exactly the dw_pilot_b settings (open_runs/dw_pilot_b/start_gpt_bridges.sh): frame_moments=user_turn_end
# (a low-detail snapshot at the end of each user turn, plus zoom crops). Binds 127.0.0.1:8782.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -uo pipefail
H=$DWO_ROOT/harness
PYB=$DWO_ROOT/var/envs/minicpmo/bin/python
BLOG=$DWO_ROOT/var/tmp/live_bridge/gptlive_full1; mkdir -p $BLOG
cd $DWO_ROOT/baselines
curl -sf http://127.0.0.1:8782/healthz >/dev/null && { echo "8782 already serves something"; exit 2; }
setsid nohup env -u OPENAI_API_KEY PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp \
  $PYB -s -m live_bridge.server --backend openai --host 127.0.0.1 --port 8782 \
  --no-delegation --env-file $DWO_ROOT/var/keys/openai_live.env --log-dir $BLOG \
  --backend-opt protocol=live --backend-opt model=gpt-live-1 --backend-opt api_key_env=S2S_OPENAI_LIVE_API_KEY \
  --backend-opt reasoning_model=gpt-6-astra --backend-opt reasoning_effort=medium --backend-opt frames=on --backend-opt frame_detail=low \
  --backend-opt frame_moments=user_turn_end --backend-opt frame_max_side=768 --backend-opt frame_quality=75 \
  --backend-opt frame_item_budget=110 --backend-opt frame_byte_budget=3800000 --backend-opt silence_rms=50 --backend-opt stall_s=120 \
  > $BLOG/server.log 2>&1 < /dev/null &
echo $! > $DWO_ROOT/baselines/open_runs/pid_gptlive_bridge.txt; echo "gptlive bridge pid $!"
