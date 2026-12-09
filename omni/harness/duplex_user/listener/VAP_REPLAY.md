# VAP replay on recorded CUW calls

Engine: `vap_engine.py` (MaAI 0.2.25 MaaiMultiple, CPU). Replay: `vap_replay.py`. Analysis: `vap_analyze.py`.
Outputs: `var/runs/vap_replay/<call>/{cues.jsonl,events_truth.json}` and `summary.json` there.
Everything below is measured on 10 calls (129 agent turn ends, 11.0 min of agent speech, 393 s of user speech). Small sample: treat rates as rough.

## Setup facts
- Env: `var/envs/maai` (python 3.11, torch 2.15 CPU, maai 0.2.25 from clone at `var/cache/MaAI`).
- Channels: MaAI ch1 = agent, ch2 = user. `p_now`/`p_future` in the cues are for the USER (p_now[1]). `p_bc_user` is the MaAI bc head with the user in the "system" slot (ch2), so it is the user's backchannel chance.
- Frame rate 12.5 Hz (80 ms). Cue time `t` = end of the frame. Cross-check: VAP's own VAD vs my energy VAD agree on 98.0% (agent) and 98.3% (user) of frames, best shift 1 frame (80 ms, the frame-end stamp). So alignment and TTS audio are handled fine.
- Calls: a2_s2_calc_e2, gemini_s2_calc_m3_r2, gemini_s2_code_e2_r2, gemini_s2_code_vscode_m1, gemini_s2_gimp_h1, gemini_s2_os_code_m5, gptlive_s2_gimp_e1, gptlive_s2_os_code_m5, gptrt_s2_calc_e1, gptrt_s2_os_e1.
- Energy VAD (ground truth speech): 20 ms frames, RMS, floor = mean of quietest 20% frames, threshold = max(4 x floor, 5% of p99 RMS, 1e-3), drop segments under 120 ms, merge gaps under 200 ms. Agent track = `agent_played_24k.wav` resampled to 16 kHz; user = `user_16k.wav`.
- Agent turn end = agent segment end followed by at least 1.0 s agent silence, or by user speech within 1.0 s. Mid-turn speech = agent speaking and not within 0.5 s before a turn end.
- Fire = upward crossing of the threshold, 1.0 s refractory (turn end cues), 2.0 s refractory (backchannel).

## Agent turn end: p_now and p_future (user)

hit = a crossing within 0.5 s before the real offset (recall = hits / turn ends). recall+-0.5 = a crossing within 0.5 s before to 0.5 s after. level = cue already at or above the threshold anywhere in the 0.5 s before offset. first-cross = median time of the first crossing between 1.0 s before and 1.5 s after the offset (positive = after the agent stopped). false/min = mid-turn crossings per minute of mid-turn agent speech (9.9 min). precision = hits / (hits + mid-turn false fires).

### p_now

| thr | recall | recall +-0.5 s | level | precision | false/min | median lead (hits) s | first-cross s |
|---|---|---|---|---|---|---|---|
| 0.4 | 0.07 | 0.63 | 0.19 | 0.43 | 1.21 | 0.20 | 0.36 |
| 0.45 | 0.07 | 0.54 | 0.17 | 0.45 | 1.11 | 0.18 | 0.38 |
| 0.5 | 0.09 | 0.51 | 0.16 | 0.50 | 1.11 | 0.20 | 0.42 |
| 0.55 | 0.09 | 0.49 | 0.14 | 0.55 | 0.91 | 0.12 | 0.45 |
| 0.6 | 0.10 | 0.45 | 0.13 | 0.81 | 0.30 | 0.10 | 0.50 |
| 0.65 | 0.07 | 0.38 | 0.10 | 0.82 | 0.20 | 0.04 | 0.54 |
| 0.7 | 0.07 | 0.34 | 0.09 | 0.82 | 0.20 | 0.08 | 0.62 |
| 0.75 | 0.05 | 0.29 | 0.07 | 0.78 | 0.20 | 0.08 | 0.66 |
| 0.8 | 0.05 | 0.22 | 0.07 | 0.78 | 0.20 | 0.08 | 0.70 |

### p_future

| thr | recall | recall +-0.5 s | level | precision | false/min | median lead (hits) s | first-cross s |
|---|---|---|---|---|---|---|---|
| 0.4 | 0.30 | 0.73 | 0.45 | 0.48 | 4.34 | 0.10 | 0.05 |
| 0.45 | 0.23 | 0.74 | 0.35 | 0.48 | 3.33 | 0.13 | 0.08 |
| 0.5 | 0.18 | 0.76 | 0.29 | 0.48 | 2.52 | 0.12 | 0.12 |
| 0.55 | 0.12 | 0.71 | 0.21 | 0.48 | 1.72 | 0.13 | 0.20 |
| 0.6 | 0.13 | 0.67 | 0.19 | 0.68 | 0.81 | 0.16 | 0.22 |
| 0.65 | 0.10 | 0.56 | 0.16 | 0.62 | 0.81 | 0.12 | 0.30 |
| 0.7 | 0.08 | 0.48 | 0.12 | 0.67 | 0.50 | 0.11 | 0.38 |
| 0.75 | 0.06 | 0.37 | 0.10 | 0.80 | 0.20 | 0.16 | 0.48 |
| 0.8 | 0.05 | 0.30 | 0.08 | 1.00 | 0.00 | 0.22 | 0.53 |

Reading: almost no crossing happens before the real offset (recall 5 to 13 percent for p_now, up to 30 percent for p_future at 0.4). The cues rise about 0.4 to 0.7 s (p_now) or 0.05 to 0.5 s (p_future) AFTER the agent has stopped. So here VAP mostly confirms an end of turn quickly rather than predicting it ahead.

## Backchannel slots (p_bc_user)

Real user backchannels in these 10 calls: 14 short (<1 s) user segments starting during agent speech (energy VAD), and 4 user_line events with source=backchannel (LLM listener decisions: 6 YES out of 388 backchannel decisions). Covered = a VAP fire within 1 s of the real onset. Fires only counted while the agent is speaking (energy VAD), 2 s refractory.

| thr | fires per min of agent speech | fires | covered short segments | covered voiced backchannels |
|---|---|---|---|---|
| 0.2 | 9.66 | 106 | 5/14 | 2/4 |
| 0.3 | 6.29 | 69 | 5/14 | 1/4 |
| 0.4 | 5.29 | 58 | 6/14 | 2/4 |
| 0.5 | 4.19 | 46 | 7/14 | 2/4 |
| 0.6 | 3.01 | 33 | 5/14 | 1/4 |
| 0.7 | 1.28 | 14 | 4/14 | 0/4 |
| 0.8 | 0.18 | 2 | 1/14 | 0/4 |
| 0.9 | 0.00 | 0 | 0/14 | 0/4 |

Cue level during mid-turn agent speech (quantiles 50/90/95/99): p_now 0.01/0.06/0.12/0.50; p_future 0.05/0.21/0.30/0.52; p_bc_user 0.05/0.35/0.50/0.67.

## Reference: what actually happened

- Gap from agent stop to next user speech onset (n=106): median 3.20 s, p10 -0.35 s, p90 7.54 s; share under 0.5 s 22%; share negative (user started before the agent stopped) 16%. These calls include long task pauses (the agent works on the computer), so the median gap is long.
- Overlap: 20.7 s of both speaking = 5.3% of user speech, 3.1% of agent speech. 26 of 202 user speech onsets start during agent speech.
- Real user cut-ins (user speech of at least 1 s starting inside agent speech, n=12): median of the maximum cue in the 0.5 s before onset: p_now 0.35, p_future 0.14. Low, so VAP did not foresee them (the user simulator is an LLM decision, not a human cue).

## Is VAP usable here (plain language)

VAP runs fine on this audio: it is real time on CPU (about 30 ms per 80 ms frame), and its own voice-activity output matches an energy detector on both TTS voices (97 to 99 percent of frames), so the telephony-ish TTS audio is not a problem for the model. As a turn-end predictor it is weaker: before the agent actually stops it rarely fires, and it tends to cross its threshold a fraction of a second after the stop. That still makes it a decent fast end-of-turn confirmer: p_now at 0.6 gave 0.3 false fires per minute of agent speech with precision about 0.8 on the crossings it did produce, and p_future at 0.4 to 0.5 crosses roughly at the moment of the stop (median 0.05 to 0.12 s after) but with 2.5 to 4.3 false fires per minute. Sensible starting points from this sample: turn end p_now >= 0.6 (precise, late) or p_future >= 0.5 (earlier, noisy; combine with a short silence check); backchannel p_bc_user >= 0.5 to 0.6 gives 3 to 4 slots per minute of agent speech but matched only about half of the few real backchannels (small count, 14 short segments and 4 voiced lines), so treat it as a slot proposal, not a trigger; cut-in: nothing measured supports a threshold, cue values before real cut-ins were low (median p_now 0.35), so a cut-in rule should use p_now above about 0.5 only as a hint (99th percentile of mid-turn p_now is 0.50, so 0.5 would fire about 1 percent of mid-turn frames). Not measured: human-recorded audio, 8 kHz telephony codec, other languages, other bc head variants, accuracy against human-labelled turn ends.

## Models, licences, latency (appendix)
Read from: HF model card front matter of each repo (huggingface.co/maai-kyoto/<repo>, README.md), `README.md` License section and `LICENSE` in the MaAI clone (MIT), and the continuous-mimi-onnx card (CC BY 4.0, derivative of kyutai/mimi, attribution to Kyutai required).
| file | repo | licence | sha256 | bytes |
|---|---|---|---|---|
| vap_mc_mimi_state_dict_en_kyoto_12.5hz_20000msec.pt | maai-kyoto/vap_en_kyoto (rev 8450d1d8) | MIT | d61bdd4068d91c3a062e5e0552488f67ba600ba9ab407d52d27e343c6957f6a1 | 15052584 |
| vap-bc_mimi_state_dict_en_12.5hz_20000msec.pt | maai-kyoto/vap_bc_en (rev 3ff203ce) | MIT | 85b2859c204828316b40354c9a1efa84fced72d81d38e30d3db31f83c968dae8 | 402942799 |
| continuous_mimi_fp32.onnx | maai-kyoto/continuous-mimi-onnx (rev 303ef4ec) | CC BY 4.0 | c86171a48e1bd46aa31a52e7fe00f74acc310e0d15d11881516cdd1df1639b54 | 155877436 |

Note: the premise "VAP weights are CC BY 4.0" does not hold. Only the Mimi encoder is CC BY 4.0. The non-kyoto English VAP (maai-kyoto/vap_en) is CC BY-NC-ND 4.0 and vap_tri is CC BY-NC-SA 4.0; neither is used. The kyoto variants (vap_en_kyoto, vap_bc_en) are tagged MIT on their cards; the cards carry no licence text body and no training data statement (not verified beyond the tag). English backchannel: yes, timing model (`p_bc`, `p_bc_detect`) for lang en; the two-type (continuer/assessment) backchannel model exists for Japanese only.

Latency (CPU, 4 threads torch and ONNX intra-op, 90 s of calc_m3 audio, 1124 frames at 12.5 Hz, frame period 80 ms, vap + bc heads together): step median 29.7 ms, p90 33.2 ms, p99 64.0 ms, max 191 ms; model load 0.9 s (weights cached; the first-ever download time was not separately measured); peak RSS 1008 MB. Real time with margin (RTF about 0.37). In the replays two processes ran at 2 threads each: step median 34 to 36 ms.
