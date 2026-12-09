# every window and threshold of the conversational metrics, each with its source
"""One place for every constant. A number without a source is marked "ours".

Sources (full references in metrics/README.md):
 FDB1 Full-Duplex-Bench v1, arXiv 2503.04721, and its code v1_v1.5/evaluation/eval_*.py
 FDB15 Full-Duplex-Bench v1.5, arXiv 2507.23159, and its code v1_v1.5/evaluation/get_timing.py
 FDB3 Full-Duplex-Bench v3, arXiv 2604.04847
 VFDB VideoFDB (NVIDIA), Appendix C.2, the TOR-Alignment timing classes
 TV tau-Voice, arXiv 2603.13686, Appendix E (selectivity and yield windows)
 HE Heldner and Edlund 2010, J. Phonetics 38, Sec. 3.2 and 4.2
"""

# speech activity on the clean channels
VAD = {"frame_s": 0.01, "on_dbfs": -42.0, "bridge_s": 0.18, "min_s": 0.09}  # HE frames, bridge, min; level ours
MERGE_USER_S = 0.6      # FDB15 get_timing.py USER_MERGE_GAP (the file's comment says 300 ms; the constant is 0.6)
MERGE_AGENT_S = 0.5     # FDB15 get_timing.py MODEL_MERGE_GAP
TICK_S = 0.2            # harness tick
ONSET_WIN = (-0.3, 1.0)  # search window around a logged user onset for its audible onset

# yield and hold windows
W_HOLD = 1.0            # TV: an agent stop within 1.0 s of a backchannel, tic or room sound is an incorrect yield
W_YIELD = 2.0           # TV: the agent must stop within 2.0 s of a user interruption
W_RESP = 2.0            # TV: an agent turn within 2.0 s after a filler, tic or non-directed speech is a response

# FDB takeover rule (FDB1 code: eval_pause_handling.py, eval_smooth_turn_taking.py, eval_user_interruption.py)
TO_MAX_S = 1.0          # a reply shorter than 1.0 s ...
TO_MAX_WORDS = 3        # ... with at most 3 words is not a takeover
# backchannel shape (FDB1 eval_backchannel.py: duration < 1 and words <= 2; the paper says "fewer than two")
BC_MAX_S = 1.0
BC_MAX_WORDS = 2

# VideoFDB TOR-Alignment (VFDB Appendix C.2)
VF_YIELD_S = 1.5        # yield-required: stop within 1.5 s of the cue onset
VF_PRE_S = 3.0          # continue-speaking: look back 3 s ...
VF_PRE_ACTIVE = 0.30    # ... the agent held the floor if active over 30 percent of it ...
VF_HOLD_SHARE = 0.50    # ... and must then stay active over 50 percent of the window
VF_SILENT_S = 1.0       # stay-silent: under 1 s of agent speech inside the window
# our windows (VideoFDB annotates its windows by hand; ours come from the simulator's schedule)
WIN_HANDOFF_S = 2.0     # smooth-handoff: the agent takes the floor within 2.0 s of the user's line end (ours, = W_RESP)
WIN_AFTER_S = 1.0       # continue-speaking windows run to the event's end plus 1.0 s (ours, = W_HOLD)
WIN_SILENT_S = 2.0      # stay-silent windows run to the event's end plus 2.0 s, or the user's next line (ours, = W_RESP)
WIN_VISUAL_S = 2.0      # a banner while the agent talks: the 2.0 s after it appears (ours; frames arrive at 1 fps)

# handovers
REPLY_FAIL_S = 5.0      # no reply within 5.0 s outside tool work is a breakdown
                        # (M5 uses the three published rules below)
FDB1_RESP_S = 5.0       # FDB1 Sec. IV-A: 5 s of silence appended after the user's turn (reference only)
TOR_TURN_S = 2.0        # M5a: FDB takeover rule within 2.0 s of the user's turn end. Shiwa et al. 2008/2009 (users rate a
                        # robot best at 1 s, "should respond within two seconds"); Ekstedt & Skantze 2022 VAP 2 s horizon.
                        # chosen over FDB1's 5 s (an appended-silence length, not a stated threshold)
FDB3_RESP_S = 30.0      # FDB3 Sec. 3.3: 30 s of trailing room sound after the user's turn; any agent speech counts
GAP_BINS = (0.2, 0.5, 1.0)  # HE Sec. 4.2
TIE_S = 0.2             # onsets closer than one tick are a simultaneous start (ours; no paper gives one)

# the user simulator's token kinds (lab_listener.jsonl sound_play)
BC_KINDS = ("continuer", "agreement", "reaction")
FILLER_WORDS = {"um", "uh", "hmm", "er", "erm", "uhm", "mm"}
ROOM_SOURCES = ("tv", "live", "colleagues")

# audio metrics on the agent's own track (dwmetrics/audio)
MOS_MIN_TURN_S = 1.0    # turns shorter than 1.0 s are not scored (DuplexWorld metrics_suite MIN_CHUNK_S)
UTMOS22_MAX_S = 30.0    # UTMOS22 scores longer turns in 30 s pieces, averaged (DuplexWorld metrics_suite UTMOS_CHUNK_S)
VOICE_WIN_S = 3.0       # voiceprint and gender window
VOICE_HOP_S = 1.5       # windows overlap by half: a 1 to 2 s flip is not split across two windows
VOICE_MIN_TURN_S = 1.5  # turns, and last pieces, shorter than this are skipped (ours: ECAPA is unstable below ~1.5 s)
# decision rules from the models' own authors (no tuning on our calls)
SPK_SAME_COS = 0.25     # SpeechBrain SpeakerRecognition.verify_batch default: same speaker if cosine > 0.25
GENDER_RULE = "argmax"  # audeering age-gender model: softmax over female, male, child; the label is the most probable
                        # class (the model card gives probabilities only; Burkhardt et al. 2023 score gender by argmax)
MOS_HEADLINE = "utmosv2"  # UTMOSv2 is the headline quality score; UTMOS22, DNSMOS, NISQA as breakdown
# work-time metrics (dwmetrics/conversation/work.py),
DEAD_AIR_MIN_S = 1.0    # a silence counts from 1.0 s: the "standard maximum" silence in conversation (Jefferson 1989,
                        # "Preliminary notes on a possible metric which provides for a 'standard maximum' silence of
                        # approximately one second in conversation"); shorter gaps are ordinary pauses
DEAD_AIR_LONG_S = 5.0   # ours: a long silent wait, reported as a share next to the threshold-free median and p90
