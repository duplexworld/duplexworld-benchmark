#!/usr/bin/env bash
#GPT-Realtime-2.1 (Azure) bridge for the full1 run,. The dw_pilot_b settings (open_runs/dw_pilot_b/
# start_gpt_bridges.sh gptrt): one frame at the end of each user turn and one after each tool result, high detail, as
# the 13 calls run earlier ( 23:20: that rule for every model without video, no reruns).
# Binds 127.0.0.1:8781.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -uo pipefail
H=$DWO_ROOT/harness
PYB=$DWO_ROOT/var/envs/minicpmo/bin/python
BLOG=$DWO_ROOT/var/tmp/live_bridge/gptrt_full1; mkdir -p $BLOG
cd $DWO_ROOT/baselines
curl -sf http://127.0.0.1:8781/healthz >/dev/null && { echo "8781 already serves something"; exit 2; }
setsid nohup env -u OPENAI_API_KEY PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp \
  $PYB -s -m live_bridge.server --backend openai --host 127.0.0.1 --port 8781 \
  --no-delegation --env-file $H/.env.calcworld --log-dir $BLOG \
  --backend-opt protocol=realtime --backend-opt provider=azure --backend-opt model=gpt-realtime-2.1 \
  --backend-opt reasoning_effort=medium --backend-opt frames=on --backend-opt frame_detail=high \
  --backend-opt frame_moments=user_turn_end,tool_result \
  --backend-opt vad=semantic_vad --backend-opt barge_in=on \
  > $BLOG/server.log 2>&1 < /dev/null &
echo $! > $DWO_ROOT/baselines/open_runs/pid_gptrt_bridge.txt; echo "gptrt bridge pid $!"
