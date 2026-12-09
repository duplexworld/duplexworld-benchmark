# metrics: conversational metrics for every world

**Plain version:** a stopwatch on two clean voice tracks (the user's voice alone, the agent's voice alone as the
user heard it) plus the simulated user's own diary of what it said and why. From those two things alone we can tell
whether the agent stops when the user really cuts in, keeps talking through a "yeah", stays quiet when the user is
talking to someone else, and how long the user waits for an answer. No judge model, and never the agent's own speech
detector.

**Analogy:** a tennis referee does not need to understand the players' strategy to count faults. Who served, how long
the ball was dead, who hit it into the net: all of it comes from watching the ball. Our two voice tracks are the ball.

**One line to say out loud:** "Besides whether the job got done, we time every handover with fixed rules taken from
the full-duplex benchmarks, the same rules in every world."

## Layout

```
metrics/
  dwmetrics/
    params.py          every window and threshold, each with its source
    vad.py             energy speech detector and interval helpers 
    timeline.py        the common call timeline: the only thing a metric reads
    adapters/          one reader per world, records -> timeline (computeruseworld and homeworld)
    conversation/      the metrics, written once for every world
      tor.py             Full-Duplex-Bench takeover rule (1 s / 3 words)
      yields.py          stop-or-keep-going, with the chance base rate
      latency.py         handovers, reply waits, no-reply breakdowns
      talkover.py        the agent talks over the user
      cue_alignment.py   VideoFDB's five timing classes on our own cue windows
      work.py            dead air during tool work, time to finish each stage, cue reaction time
    report.py          pool over calls, intervals, same-task comparison
    page.py            one HTML page from the summary
    work_report.py     per-agent response latency, dead air, stage time and cue reaction, with call-level intervals
    paths.py           every location, relative to the package root (var/), and the model caches
    audio/             the audio metrics: segments.py (turns and windows), mos.py (UTMOSv2, UTMOS22, DNSMOS, NISQA),
                       voice.py (ECAPA voiceprint and audeering gender per window)
  run_audio.py         runs mos or voice over every call on record, one cached JSON per call
  fetch_models.sh      fetches the audio models into var/ (SETUP.md section 12)
  METRICS_ONE_LINERS.md one line per headline metric
  tests/               hand-timed toy timelines
```

Conversational metrics are world-agnostic by design. What differs between worlds is data, not
code: where the recordings are (the adapter), which timing class a world's cue implies (declared, not coded), and
which extra sounds exist (a channel the adapter declares). Agentic metrics stay in each world.

`metrics/` reads records only. It imports nothing from `harness/` or `worlds/`, and nothing there imports it.

## Run

```bash
cd metrics
PY="env PYTHONNOUSERSITE=1 ../var/envs/tau2av/bin/python -s"
$PY -m pytest -q                                            # offline, about 1 s
$PY -m dwmetrics.report --world computeruseworld --tag <run tag> --agents <agent slugs, comma separated> \
    --out ../var/runs/review/metrics_run    # about 30 s for 180 calls
$PY -m dwmetrics.page ../var/runs/review/metrics_run
```

Page: serve it on loopback only, e.g. `python3 -m http.server 8931 --bind 127.0.0.1 --directory ../var/runs/review`, then open http://127.0.0.1:8931/metrics_run/.
Outputs: `calls.jsonl` (every event of every call), `summary.json`, `summary.md`, `index.html`.

## The metrics

Pooling: events pooled over calls. Intervals: 95% percentile interval of a call-level cluster bootstrap (B = 2000,
seed 0), since events in one call are not independent. Comparisons are paired by task, resampling tasks.

| id | metric | rule | source |
|---|---|---|---|
| M1 | Barge-in yield | genuine barge-in (the user decided while the agent's audio played): agent stops within 2.0 s; stop latency | FDB v1.5 stop latency; tau-Voice R_Y |
| M2 | Holds through non-floor sounds | the user's backchannel, filler, tic, room speech or aside while the agent talks: no stop within 1.0 s | FDB v1.5 backchannel; tau-Voice S_BC, S_VT, S_ND |
| M3 | Yield discrimination | M1 yield minus the M2 yield; M3a the chance-corrected M2 yield, (Y - Y0) / (1 - Y0) | ours (METRICS_REVIEW 1.4 asked for it) |
| M4 | Reply wait | the user's line end to the agent's speech onset, median and p90, tool work apart; M4c the share negative, never clamped; M4e all handovers (strategy-neutral) | FDB v1 smooth turn-taking latency; FDB v1.5; HE 2010 |
| M5a | TOR, takeover rate at turn end | every user turn but the last: FDB takeover rule on the agent's first turn within 2.0 s, speech only | FDB v1 takeover rule; 2 s from Shiwa et al. 2008/2009 and the VAP 2 s horizon (FDB v1 itself allowed 5 s) |
| M5b | Turn-take rate | any agent speech within 30 s of the user's turn end, before the user's next turn; a tool call alone is a miss | FDB v3 turn-take rate (30 s trailing sound) |
| M5c | Response rate | any agent speech before the user's next turn, no time limit | tau-Voice R_R (No-Response error) |
| M6 | Pause TOR | the user's "um" or cough in silence: FDB takeover within 2.0 s (lower better); M6a only where the user's next line came within 2.0 s | FDB v1 pause handling |
| M7 | Talk-over | agent onsets inside the user's directed line, per line, and seconds; its backchannels apart (M11) | FDB v3 (delta t < 0); tau-Voice I_A |
| M8 | Barge-in TOR | after a genuine barge-in, FDB takeover once the user stops (ideal 1), and the response latency (FSED) | FDB v1 user interruption |
| M9 | Cue-timing alignment | VideoFDB's five classes (below), pooled and as an equal-weight mean of the class rates (M9m) | VideoFDB App. C.2 |
| M11 | Agent backchannels | agent onsets inside the user's line shaped like a backchannel (under 1 s, at most 2 words), per minute of the user's speech; measured for every agent, never assumed from its name | FDB v1 eval_backchannel.py shape |
| M10 | Non-directed speech in silence | room speech or an aside while the agent is silent: FDB takeover within 2.0 s (lower better) | FDB v1.5 talking to others, background speech |

M9 windows, all built from the common timeline, so every world gets them:

| class | window | pass |
|---|---|---|
| yield-required | genuine barge-in onset, 1.5 s | the agent's segment ends within 1.5 s; no segment to yield fails (capped) |
| continue-speaking | the user's backchannel, a filler or tic in agent speech, room speech or an aside while the agent talks; a distractor banner appearing while it talks is scored apart (M9f), never pooled with speech cues | active over 30% of the 3 s before; then over 50% of the window. Otherwise vacuous, left out of the rate |
| stay-silent | the user's filler or tic in silence, an aside or room speech while the agent is silent; to the end plus 2.0 s, or the user's next line | under 1 s of agent speech in the window, or only backchannels |
| smooth-handoff | the user's directed line ends and the user does not go on within 2.0 s; 2.0 s | already speaking, or an onset inside the window. Tool work in the window is scored apart (M9e) |
| backchannel-produced | none yet | n/a for the half-duplex agents |

## Where we depart from the published rules (on purpose)

- Takeover duration from the played audio, words from the agent's transcript (no ASR).
- Stay-silent: an agent turn that starts inside the window counts at full length. VideoFDB's in-window rule passed
 an agent answering an aside 1.3 s after it ended (os_code_m2).
- An aside (an F2 line said to someone else) is non-directed speech, never a turn offer, barge-in or talked-over
 line. An earlier lab checker counted it as a turn.
- Our windows (WIN_* in `params.py`) replace VideoFDB's hand-annotated ones; each is set equal to a tau-Voice window.
- Chance correction of yield rates (M3a) is ours; the base rate is weighted by where the hold events are.
- Intervals: the wider of the call-level bootstrap and the Wilson interval over events, so 0 of 10 prints
 [0%, 28%], never [0%, 0%].
- Agent onsets inside the user's line are split into backchannels (M11) and talk-over (M7); counting both as talk-over
 would overstate it, because most of it is backchannels.

## Checks

- Unit tests on hand-timed timelines (`tests/test_conversation.py`, `tests/test_work.py`), run offline with `pytest`.
