#!/usr/bin/env bash
# A1 open cascade bridge: cascade/bridge.sh a1 (local Qwen3-ASR-1.7B on:8102, Qwen3.8-27B-FP8
# thinking off on :8100, local Fish Drama 3 on :8870) with the frame rule for models that cannot take video, the same as A2: the newest frame only (frames_per_turn=1, bridge.sh has 3) and only with turns the user
# started (frame_turns=all); zoom crops still go in with their tool results. Binds 127.0.0.1:8774.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -uo pipefail
cd $DWO_ROOT/baselines
curl -sf http://127.0.0.1:8774/healthz >/dev/null && { echo "8774 already serves something"; exit 2; }
L=$DWO_ROOT/var/tmp/live_bridge/cascade_a1_full1; mkdir -p $L
setsid nohup env -u OPENAI_API_KEY PYTHONNOUSERSITE=1 HF_HUB_OFFLINE=1 TMPDIR=$DWO_ROOT/var/tmp $DWO_ROOT/var/envs/minicpmo/bin/python -s -m live_bridge.server --backend cascade --no-delegation --host 127.0.0.1 --port 8774 \
  --env-file $DWO_ROOT/harness/.env.calcworld --log-dir $L \
  --backend-opt voice=fish_local --backend-opt fish_voice=synthetic_female_adult \
  --backend-opt label=A1-open --backend-opt turn=smart_turn --backend-opt frames_per_turn=1 --backend-opt frame_turns=all --backend-opt max_new_tokens=1024 \
  --backend-opt asr=qwen3_asr --backend-opt asr_url=http://127.0.0.1:8102/v1 --backend-opt asr_model=Qwen/Qwen3-ASR-1.7B \
  --backend-opt brain=openai --backend-opt brain_url=http://127.0.0.1:8100/v1 --backend-opt brain_model=Qwen/Qwen3.8-27B-FP8 \
  --backend-opt brain_thinking=off --backend-opt metrics_path=$L/turns.jsonl > $L/server.log 2>&1 < /dev/null &
echo $! > $DWO_ROOT/baselines/open_runs/pid_a1_bridge.txt; echo "a1 bridge pid $!"
