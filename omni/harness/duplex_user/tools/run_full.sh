#!/usr/bin/env bash
# The full-scale run, batch by batch, with the standard settings (BILLED when --go)
#
# Plain version: runs the tasks of one or more batches of tasks/computer_use.txt (batch 1 is its first 30 tasks, batch 2 the
# next 30, and so on), each call
# with the standard settings: Gemini 3.8 Live, video plus the zoom tool, no screen text, every
# cue on, room sound off, the user's voice ElevenLabs v4 Turbo, a fresh VM per call on the current VM disk. Then it scores
# each call, builds its page Without --go it only prints what it would do.
#
#bash harness/duplex_user/tools/run_full.sh 1 # dry run of batch 1
#bash harness/duplex_user/tools/run_full.sh 1 --go # batch 1, one call at a time
#PAR=3 bash harness/duplex_user/tools/run_full.sh 1 2 --go # batches 1 and 2, three calls at once (slots 21..23)
#
# Before anything starts it checks: the shared spend ledger (room for every call of the
# batches at the 7 USD reservation), the VAP sidecar, the machine load, and that the slots are free. Any failure:
# nothing starts. A task already recorded under this RUN tag is skipped, so a stopped batch can be started again.
DWO_ROOT="${DWO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}"; export DWO_ROOT   # the package root; every path below is relative to it
set -uo pipefail
GO=0; BATCHES=()
for a in "$@"; do case "$a" in --go) GO=1 ;; *[!0-9]*|'') echo "usage: run_full.sh BATCH... [--go]" >&2; exit 2 ;; *) BATCHES+=("$a") ;; esac; done
[ ${#BATCHES[@]} -gt 0 ] || { echo "usage: run_full.sh BATCH... [--go]" >&2; exit 2; }
LAB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"   # harness/duplex_user
MAIN="$(cd "$LAB/../.." && pwd)"                          # duplex-world-omni
W="$MAIN/worlds/computeruseworld"
PY="env PYTHONNOUSERSITE=1 TMPDIR=$DWO_ROOT/var/tmp $DWO_ROOT/var/envs/tau2av/bin/python -s"
export DOCKER_HOST=${DOCKER_HOST:-unix:///var/run/docker.sock}
PAR=${PAR:-1}; RUN=${RUN:-full1}; SLOT0=${SLOT0:-21}; AGENT=${AGENT:-gemini}
# AGENT picks the agent under test, SLOT0 the
# first VM slot (workers use SLOT0, SLOT0+1, ...). gptlive = GPT Live (gpt-live-1, reasoning gpt-6-astra medium) through
# the local live bridge on 127.0.0.1:8782 (start it with baselines/open_runs/start_gptlive_bridge.sh), with the
# harness settings and prices. Everything else (user, cues, video plus zoom, VM) is the same as Gemini's.
case "$AGENT" in
  gemini) TAG=gemini_s2; AGENTARGS="" ;;
  gptlive) TAG=gptlive_s2; LIVE=gpt-live-1-astra-medium
    AGENTARGS="--audio-native-model $LIVE --calc-set live.endpoint=ws://127.0.0.1:8782/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent --calc-set live.model=$LIVE --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 --calc-set prices.gemini_live.audio_in_per_mtok=0.8333 --calc-set prices.gemini_live.image_video_in_per_mtok=0.0 --calc-set prices.gemini_live.text_in_per_mtok=10.0 --calc-set prices.gemini_live.audio_out_per_mtok=50.0 --calc-set prices.gemini_live.text_out_per_mtok=50.0"
    curl -sf -m 3 http://127.0.0.1:8782/healthz >/dev/null || { echo "run_full: the GPT Live bridge on 127.0.0.1:8782 is down" >&2; exit 2; } ;;
  gptlive-sol) TAG=gptlive-sol_s2; LIVE=gpt-live-1-sol-low
    #("can we use sol backend... i mean gpt sol"): GPT Live with gpt-6.1-sol (effort low) as its
    # back end, bridge baselines/open_runs/start_gptlive_bridge.sh on 127.0.0.1:8783; Sol list prices 2 in, 10 out per 1M
    AGENTARGS="--audio-native-model $LIVE --calc-set live.endpoint=ws://127.0.0.1:8783/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent --calc-set live.model=$LIVE --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 --calc-set prices.gemini_live.audio_in_per_mtok=0.8333 --calc-set prices.gemini_live.image_video_in_per_mtok=0.0 --calc-set prices.gemini_live.text_in_per_mtok=2.0 --calc-set prices.gemini_live.audio_out_per_mtok=50.0 --calc-set prices.gemini_live.text_out_per_mtok=10.0"
    curl -sf -m 3 http://127.0.0.1:8783/healthz >/dev/null || { echo "run_full: the GPT Live (Sol) bridge on 127.0.0.1:8783 is down" >&2; exit 2; } ;;
  gptlive-az) TAG=gptlive-az_s2; LIVE=gpt-live-1-azastra-medium
    #("use Azure for GPT-6 Astra... run GPT live with GPT-6 Astra in the other slot"): GPT Live voice
    # (OpenAI, Live audio) with client delegation; the bridge runs gpt-6-astra (medium) on our Azure deployment itself
    # (baselines/open_runs/start_gptlive_azure_bridge.sh, 127.0.0.1:8784). Astra priced at the OpenAI list (10 in, 50 out per
    # 1M; Azure's own rate unconfirmed); the bridge log splits Azure tokens from Live audio per delegation.
    AGENTARGS="--audio-native-model $LIVE --calc-set live.endpoint=ws://127.0.0.1:8784/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent --calc-set live.model=$LIVE --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 --calc-set prices.gemini_live.audio_in_per_mtok=0.8333 --calc-set prices.gemini_live.image_video_in_per_mtok=0.0 --calc-set prices.gemini_live.text_in_per_mtok=10.0 --calc-set prices.gemini_live.audio_out_per_mtok=50.0 --calc-set prices.gemini_live.text_out_per_mtok=50.0"
    curl -sf -m 3 http://127.0.0.1:8784/healthz >/dev/null || { echo "run_full: the GPT Live (Azure Astra) bridge on 127.0.0.1:8784 is down" >&2; exit 2; } ;;
  gptrt) TAG=gptrt_s2; LIVE=gpt-realtime-2.1-medium
    #(other baselines on the same 30 tasks in slot 22, Azure preferred): GPT-Realtime-2.1 on our Azure
    # deployment through the bridge on 127.0.0.1:8781 (baselines/open_runs/start_gptrt_bridge.sh: reasoning medium,
    # frames on at high detail, semantic VAD, barge-in on), prices as dwb_run.sh (OpenAI list per 1M tokens: audio 32 in /
    # 64 out, image 5, text 4 in / 24 out; cached input not discounted)
    AGENTARGS="--audio-native-model $LIVE --calc-set live.endpoint=ws://127.0.0.1:8781/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent --calc-set live.model=$LIVE --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 --calc-set prices.gemini_live.audio_in_per_mtok=32.0 --calc-set prices.gemini_live.image_video_in_per_mtok=5.0 --calc-set prices.gemini_live.text_in_per_mtok=4.0 --calc-set prices.gemini_live.audio_out_per_mtok=64.0 --calc-set prices.gemini_live.text_out_per_mtok=24.0"
    curl -sf -m 3 http://127.0.0.1:8781/healthz >/dev/null || { echo "run_full: the GPT-Realtime bridge on 127.0.0.1:8781 is down" >&2; exit 2; } ;;
  a2) TAG=a2_s2; LIVE=cascade-a2-closed
    #("use the cascaded closed baseline"): the A2 closed cascade through the bridge on 127.0.0.1:8775
    # (ElevenLabs Scribe v2 with smart turn, Claude Sonnet 5.5 via OpenRouter with prompt caching, ElevenLabs v3; 3 frames a
    # turn); the bridge prices every part itself in micro-USD, booked as audio out at 1.0 per 1M (dwb_run.sh a2)
    AGENTARGS="--audio-native-model $LIVE --calc-set live.endpoint=ws://127.0.0.1:8775/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent --calc-set live.model=$LIVE --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 --calc-set prices.gemini_live.audio_in_per_mtok=0.0 --calc-set prices.gemini_live.image_video_in_per_mtok=0.0 --calc-set prices.gemini_live.text_in_per_mtok=0.0 --calc-set prices.gemini_live.audio_out_per_mtok=1.0 --calc-set prices.gemini_live.text_out_per_mtok=0.0"
    curl -sf -m 3 http://127.0.0.1:8775/healthz >/dev/null || { echo "run_full: the A2 cascade bridge on 127.0.0.1:8775 is down" >&2; exit 2; } ;;
  a1) TAG=a1_s2; LIVE=cascade-a1-open
    #
    # on 127.0.0.1:8774 (cascade/bridge.sh a1: Silero + Smart Turn, Qwen3-ASR-1.7B and Qwen3.8-27B-FP8 thinking off on local
    # vLLM, Fish Drama 3 local; 3 frames a turn); local parts are not billed, the bridge prices any billed part in micro-USD,
    # booked as audio out at 1.0 per 1M, the same as a2. One call at a time: the stack fills the GPU.
    AGENTARGS="--audio-native-model $LIVE --calc-set live.endpoint=ws://127.0.0.1:8774/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent --calc-set live.model=$LIVE --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 --calc-set prices.gemini_live.audio_in_per_mtok=0.0 --calc-set prices.gemini_live.image_video_in_per_mtok=0.0 --calc-set prices.gemini_live.text_in_per_mtok=0.0 --calc-set prices.gemini_live.audio_out_per_mtok=1.0 --calc-set prices.gemini_live.text_out_per_mtok=0.0"
    curl -sf -m 3 http://127.0.0.1:8774/healthz >/dev/null || { echo "run_full: the A1 cascade bridge on 127.0.0.1:8774 is down" >&2; exit 2; } ;;
  duplexomni) TAG=duplexomni_s2; LIVE=duplexomni
    #("test DuplexOmni first"): DuplexOmni (arXiv 2606.09186) through the bridge on 127.0.0.1:8768, in
    # front of its own stack (omni-baselines/live_bridge/duplexomni_stack.sh, about 88 GB of the GPU). The model calls no
    # tools: its [THINK] hands the request to the bridge's Luna back end (Azure gpt-5.6-luna, with the call's tools). Only
    # Luna is billed, priced as runs_base/driver_duplexomni.sh (0.22 in, 1.32 out per 1M, booked as audio out). One at a time.
    AGENTARGS="--audio-native-model $LIVE --calc-set live.endpoint=ws://127.0.0.1:8768/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent --calc-set live.model=$LIVE --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 --calc-set prices.gemini_live.audio_in_per_mtok=0.0 --calc-set prices.gemini_live.image_video_in_per_mtok=0.0 --calc-set prices.gemini_live.text_in_per_mtok=0.22 --calc-set prices.gemini_live.audio_out_per_mtok=1.32 --calc-set prices.gemini_live.text_out_per_mtok=1.32"
    curl -sf -m 3 http://127.0.0.1:8768/healthz >/dev/null || { echo "run_full: the DuplexOmni bridge on 127.0.0.1:8768 is down" >&2; exit 2; } ;;
  gander-luna|gander-astra|venus-luna|venus-astra|duplexomni-luna|duplexomni-astra)
    #("give each of the three open full-duplex models the back-end brain its design expects... with an
    # Azure GPT-6 Luna brain and an Azure GPT-6 Astra brain"): the open model on the H100 behind its live bridge
    # (Gander 127.0.0.1:8765, Realtime Venus 8766, DuplexOmni 8768; brain=on, see live_bridge/FAITHFULNESS.md), its own
    # upstream hand-off protocol, the brain on our Azure deployment chosen per call by the URL prefix /brain/<model>/.
    # The bridge prices each brain request (gpt-6-astra 10 in, 1 cached, 50 out; gpt-6-luna 0.10, 0.01, 0.50 per 1M) and
    # books it as audio out units of 1e-6 USD, so audio_out_per_mtok=1.0 and every other agent price is 0 (as a1/a2).
    # Open-model runs use their own ledger, budget_ledger_open.jsonl (not capped).
    MODEL=${AGENT%-*}; BRAIN=gpt-6-${AGENT#*-}; TAG=${AGENT}_s2
    # DuplexOmni's S2 runs without thinking upstream (enable_thinking False): effort none on Luna (its backend default);
    #gpt-6-astra refuses none (HTTP 400, probed), so its lowest effort, low, is set in the URL
    [ "$AGENT" = duplexomni-astra ] && BRAIN=gpt-6-astra:low
    case "$MODEL" in gander) PORT=8765; LIVE=gander ;; venus) PORT=8766; LIVE=realtime-venus-omni ;; duplexomni) PORT=8768; LIVE=duplexomni ;; esac
    AGENTARGS="--audio-native-model $LIVE --calc-set live.endpoint=ws://127.0.0.1:$PORT/brain/$BRAIN/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent --calc-set live.model=$LIVE --calc-set live.api_key_env=LIVE_BRIDGE_KEY --calc-set live.setup_timeout_s=60 --calc-set prices.gemini_live.audio_in_per_mtok=0.0 --calc-set prices.gemini_live.image_video_in_per_mtok=0.0 --calc-set prices.gemini_live.text_in_per_mtok=0.0 --calc-set prices.gemini_live.audio_out_per_mtok=1.0 --calc-set prices.gemini_live.text_out_per_mtok=0.0 --calc-set budget.ledger_path=$HOME/.cache/calcworld/budget_ledger_open.jsonl"
    curl -sf -m 3 http://127.0.0.1:$PORT/healthz | grep -q '"brain": true' || { echo "run_full: the $MODEL bridge on 127.0.0.1:$PORT is down or not in brain mode" >&2; exit 2; } ;;
  *) echo "run_full: AGENT must be gemini, gptlive, gptlive-sol, gptlive-az, gptrt, a2, a1, duplexomni, gander-luna, gander-astra, venus-luna, venus-astra, duplexomni-luna or duplexomni-astra" >&2; exit 2 ;;
esac
# a bridge agent needs a key name set; the bridge ignores its value (the first GPT Live launch failed at P6 without it)
[ "$AGENT" = gemini ] || export LIVE_BRIDGE_KEY=${LIVE_BRIDGE_KEY:-local-bridge-ignores-this}
LABEL=video_zoom_cues_all
REC=$DWO_ROOT/var/runs/computeruseworld/scenarios
D=$(date -u +%Y%m%d); STAMP=$(date -u +%H%M)
LOG=$DWO_ROOT/var/runs/logs/${RUN}_${AGENT}_b$(IFS=_; echo "${BATCHES[*]}")_${D}_${STAMP}.log; mkdir -p "$(dirname "$LOG")"
say() { echo "$(date -u +%FT%TZ) $*" | tee -a "$LOG"; }
run() { say "+ $*"; [ $GO = 1 ] && { eval "$@" < /dev/null; return $?; }; return 0; }   # stdin closed: no command may eat the task list

# the tasks, in order
TASKS=$(python3 -I - "$MAIN/tasks/computer_use.txt" "${BATCHES[@]}" <<'EOF'
import sys
tasks = [t.strip() for t in open(sys.argv[1]) if t.strip()]
size = 30
n = (len(tasks) + size - 1) // size
for b in map(int, sys.argv[2:]):
    if not 1 <= b <= n:
        sys.exit(f"no batch {b} (batches 1 to {n})")
    print("\n".join(tasks[(b - 1) * size:b * size]))
EOF
) || { say "bad batch"; exit 2; }
#(the head-to-head tasks first for every open-model brain row): ONLY="t1 t2..." keeps just those
# tasks of the batches, in the batches' order; unset, every task runs (a task already recorded under RUN is skipped)
if [ -n "${ONLY:-}" ]; then TASKS=$(echo "$TASKS" | while read -r t; do case " $ONLY " in *" $t "*) echo "$t" ;; esac; done); fi
N=$(echo "$TASKS" | wc -l)
say "agent $AGENT ($TAG), slots from $SLOT0; run $RUN, batches ${BATCHES[*]}: $N tasks, $PAR at a time; settings S2 (video, zoom tool), cues all, room off, v4 Turbo"

FAIL=0
L1=$(cut -d' ' -f1 /proc/loadavg); awk "BEGIN{exit !($L1<30)}" && say "load $L1 ok" || { say "load $L1 too high"; FAIL=1; }
python3 -I - "$N" <<'EOF' | tee -a "$LOG" || FAIL=1
import json, os, re, sys
n = int(sys.argv[1])
p = os.path.expanduser("~/.cache/calcworld/budget_ledger.jsonl")
rows = [json.loads(l) for l in open(p) if l.strip()]
usd = sum(r.get("spent_usd") or 0 for r in rows if r["type"] == "settle")
runs = sum(1 for r in rows if r["type"] == "settle")
y = open("worlds/computeruseworld/config/world.yaml").read()
cap_usd = float(re.search(r"ledger_cap_usd:\s*([0-9.]+)", y).group(1)); cap_runs = int(re.search(r"ledger_cap_runs:\s*(\d+)", y).group(1))
# room for the next call only (7 USD). The harness reserves against the same caps
# before every call and refuses one that would pass them, so the caps still hold; reserving 7 USD for all n calls at once
# refused round 3 although the money left covered it (round 1 averaged under 2 USD a call).
ok = usd + 7.0 <= cap_usd and runs + 1 <= cap_runs
print(f"shared ledger {usd:.2f} of {cap_usd} USD, {runs} of {cap_runs} runs; {n} calls queued, the next needs up to 7 USD reserved: {'ok' if ok else 'WOULD PASS A CAP'}")
sys.exit(0 if ok else 1)
EOF
curl -sf -m 3 http://127.0.0.1:8890/healthz >/dev/null && say "VAP sidecar up" || {
  say "VAP sidecar down"; if [ $GO = 1 ]; then bash "$LAB/listener/start_sidecar.sh" | tee -a "$LOG"; curl -sf -m 5 http://127.0.0.1:8890/healthz >/dev/null || FAIL=1; fi; }
for k in $(seq 0 $((PAR - 1))); do S=$((SLOT0 + k)); f=$DWO_ROOT/var/tmp/cuw_slot_$S.lock
  if [ -e "$f" ] && ! flock -n "$f" true; then say "slot $S BUSY"; FAIL=1; fi; done
[ $FAIL = 1 ] && { say "a check failed: nothing started"; exit 1; }
[ $GO = 0 ] && say "DRY RUN: the commands below would run (add --go)"

ENVS="LAB_DUPLEX_USER=1 LAB_USER_TTS_MODEL=eleven_v4_turbo LAB_CUTIN_DEADLINE_S=inf LAB_SOUND=0 LAB_BYSTANDERS=off LAB_LIVE_BYSTANDER=off LAB_EVENT_SCHEDULE=off"
LABARGS="--set zoom=true --set cues=all --calc-set user.tts.model=eleven_v4_turbo --calc-set prices.tts.per_kchar_usd=0.04"

one() {   # one task on one slot: fresh VM, the call, VM down, score, page
  local t=$1 S=$2 name="${RUN}_${TAG}_${t}_$(date -u +%Y%m%d_%H%M)"
  if ls -d "$REC/$t/$LABEL/${RUN}_${TAG}_${t}_"* >/dev/null 2>&1; then say "skip $t: already recorded in $RUN"; return 0; fi
  say "start $t on slot $S as $name"
  run "bash $W/scripts/vm_up.sh $S --owner run >> $LOG.$S 2>&1" || { say "FAIL $t: VM did not start"; return 1; }
  run "env $ENVS bash $LAB/tools/run_lab_episode.sh $t $name --slot $S $LABARGS $AGENTARGS >> $LOG.$S 2>&1"; local rc=$?
  run "bash $W/scripts/vm_down.sh $S --owner run >> $LOG.$S 2>&1"
  [ $rc = 0 ] || say "call $t ended with rc $rc (scored anyway when a record exists)"
  run "(cd $MAIN/harness && PYTHONPATH=$MAIN/harness/src $PY $W/scripts/evaluate.py score $REC/$t/$LABEL/$name) >> $LOG.$S 2>&1"
  run "(cd $MAIN/harness && PYTHONPATH=$MAIN/harness/src $PY scripts/make_call_page.py $W/experiments/scenarios/$t/$LABEL/$name) >> $LOG.$S 2>&1"
  run "(cd $MAIN/harness && env PATH=/usr/bin:\$PATH $PY scripts/web_optimize_hub.py --max-mbps 0.3 --crf 28 --maxrate 0.8 $W/experiments/scenarios/$t/$LABEL/$name/page) >> $LOG.$S 2>&1"
  say "done $t"
}

worker() {   # worker k takes tasks k, k+PAR, k+2*PAR, ...
  local k=$1 S=$((SLOT0 + $1)) i=0
  # the list comes on fd 3, so a command that reads stdin cannot consume task names
  while read -r t <&3; do [ $((i % PAR)) = "$k" ] && one "$t" "$S" < /dev/null; i=$((i + 1)); done 3<<< "$TASKS"
}
for k in $(seq 0 $((PAR - 1))); do worker "$k" & sleep $([ $GO = 1 ] && echo 20 || echo 0); done
wait

say "batches ${BATCHES[*]} finished"
say "log $LOG (per slot: $LOG.<slot>)"
