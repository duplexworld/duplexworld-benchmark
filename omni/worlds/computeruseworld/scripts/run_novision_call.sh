#!/usr/bin/env bash
#one ComputerUseWorld call of the no-vision baseline: GPT Live with GPT-6 Astra
# at medium on the live bridge (127.0.0.1:8784, baselines/open_runs/start_gptlive_azure_bridge.sh), the paper's user unchanged, frames and
# zoom off, only the cue additions the user hears (config/no_vision_heard_cues.json; pop-ups and pointing are not fired), agent prompts
# from prompts/no_vision (DWO_AGENT_PROMPT_MODE=no_vision). A fresh VM on the paper's disk, the call, the VM down, then the score.
#usage: scripts/run_novision_call.sh <task> <call name> --slot K (K from 21 to 29; the bridge and the VAP listener must be up)
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT
set -uo pipefail
W="$DWO_ROOT/worlds/computeruseworld"; LAB="$DWO_ROOT/harness/duplex_user"
T=${1:?usage: run_novision_call.sh <task> <call name> --slot K}; NAME=${2:?call name}; shift 2
[ "${1:-}" = --slot ] && S=${2:?slot} || { echo "--slot K is required" >&2; exit 2; }
PY="env PYTHONNOUSERSITE=1 ${DWO_PY:-$DWO_ROOT/var/envs/tau2av/bin/python} -s"
LIVE=gpt-live-1-azastra-medium
curl -sf -m 3 http://127.0.0.1:8784/healthz >/dev/null || { echo "the GPT Live bridge on 127.0.0.1:8784 is down" >&2; exit 2; }
CUES=$(python3 -c "import json, sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$W/config/no_vision_heard_cues.json" "$T") || { echo "no heard cue list for $T" >&2; exit 2; }
export DWO_AGENT_PROMPT_MODE=no_vision LIVE_BRIDGE_KEY=local LAB_DUPLEX_USER=1 LAB_USER_TTS_MODEL=eleven_v4_turbo LAB_CUTIN_DEADLINE_S=inf \
       LAB_SOUND=0 LAB_BYSTANDERS=off LAB_LIVE_BYSTANDER=off LAB_EVENT_SCHEDULE=off
bash "$W/scripts/vm_up.sh" "$S" --owner me --fresh --disk cuw.qcow2 || { echo "the VM on slot $S did not start" >&2; exit 3; }
bash "$LAB/tools/run_lab_episode.sh" "$T" "$NAME" --slot "$S" --set video=false --set zoom=false --set cues="$CUES" \
  --audio-native-model $LIVE \
  --calc-set live.endpoint=ws://127.0.0.1:8784/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent \
  --calc-set live.model=$LIVE --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 \
  --calc-set prices.gemini_live.audio_in_per_mtok=0.8333 --calc-set prices.gemini_live.image_video_in_per_mtok=0.0 \
  --calc-set prices.gemini_live.text_in_per_mtok=10.0 --calc-set prices.gemini_live.audio_out_per_mtok=50.0 \
  --calc-set prices.gemini_live.text_out_per_mtok=50.0
rc=$?
bash "$W/scripts/vm_down.sh" "$S" --owner me || true
REC=$(ls -d "$W"/experiments/scenarios/"$T"/*/"$NAME" 2>/dev/null | head -1)
[ -n "$REC" ] && (cd "$DWO_ROOT/harness" && PYTHONPATH="$DWO_ROOT/harness/src" $PY "$W/scripts/evaluate.py" score "$REC")
echo "$T $NAME rc $rc record ${REC:-MISSING}"
exit $rc
