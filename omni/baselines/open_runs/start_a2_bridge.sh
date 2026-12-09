#!/usr/bin/env bash
#voice policy: A2 speaks as Will (bIHbv24MWmeRgasZH58o, young American man) on ElevenLabs eleven_v4_turbo at 0.04 USD per 1,000 characters (el_usd_per_char 0.00004); was Sarah on eleven_v3 at 0.0001 per character. Sarah is now a user persona voice (tau2.user.voices)
#A2 closed cascade bridge for the full1 run: the exact command of the bridge that ran the dw_pilot A2 calls
#(process 197326, started), with one frame policy for every model that cannot take video: the newest
# frame only (frames_per_turn=1, was 3) and only with turns the user started (frame_turns=all, new option in
# backends/qwen3omni.py); zoom crops still go in with their tool results. Binds 127.0.0.1:8775.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -uo pipefail
cd $DWO_ROOT/baselines
curl -sf http://127.0.0.1:8775/healthz >/dev/null && { echo "8775 already serves something"; exit 2; }
BLOG=$DWO_ROOT/var/tmp/live_bridge/a2_full1; mkdir -p $BLOG
setsid nohup env PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp $DWO_ROOT/var/envs/minicpmo/bin/python -s -m live_bridge.server --backend cascade --no-delegation --host 127.0.0.1 --port 8775 --env-file $DWO_ROOT/harness/.env.calcworld --env-file $DWO_ROOT/var/keys/openrouter.env --log-dir $DWO_ROOT/var/tmp/live_bridge/cascade_a2 --backend-opt label=A2-closed --backend-opt turn=smart_turn --backend-opt frames_per_turn=1 --backend-opt max_new_tokens=1024 --backend-opt asr=scribe --backend-opt scribe_usd_per_min=0.0065 --backend-opt brain=openai --backend-opt brain_url=https://openrouter.ai/api/v1 --backend-opt brain_model=anthropic/claude-sonnet-5.5 --backend-opt brain_thinking=default --backend-opt brain_sampling=none --backend-opt brain_key_var=OPENROUTER_API_KEY --backend-opt 'brain_extra={"reasoning": {"effort": "low"}, "usage": {"include": true}}' --backend-opt brain_cache=anthropic --backend-opt brain_usd_in_per_m=2.0 --backend-opt brain_usd_out_per_m=10.0 --backend-opt brain_usd_cache_read_per_m=0.10 --backend-opt brain_usd_cache_write_per_m=2.50 --backend-opt voice=elevenlabs --backend-opt el_model=eleven_v4_turbo --backend-opt el_voice=bIHbv24MWmeRgasZH58o --backend-opt el_usd_per_char=0.00004 --backend-opt metrics_path=$DWO_ROOT/var/tmp/live_bridge/cascade_a2/turns.jsonl --backend-opt frame_turns=all > $BLOG/server.log 2>&1 < /dev/null &
echo $! > $DWO_ROOT/baselines/open_runs/pid_a2_bridge.txt; echo "a2 bridge pid $!"
