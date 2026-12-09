# Headline metrics, one line each

Rates are over non-void calls (a void call is one where our side failed); report n with every rate.

- **pass_task**: a call passes if all 3 task stages are completed, checked under the new eval protocol (end state, actions, and speech with the GPT-6 Astra judge as fallback).
- **pass_cue**: a call passes if every applicable cue is handled as its rubric says; a cue the call never reached counts as failed, and a cue that does not apply is left out. Split by channel: audio = cues heard; visual = cues seen, including pointing.
- **pass_overall**: a call passes if it passes both pass_task and pass_cue.
- **TOR@2** (takeover rate, metric M5a): of all the user's turn ends, the share where the agent starts a real spoken turn (at least 1 s or 4 words) within 2 s; a tool call alone does not count.
- **S_BC** (backchannel selectivity, metric M2a, after tau-Voice): of the user's backchannels ("yeah", "mm-hm") while the agent is speaking, the share where the agent does not stop within 1.0 s.
- **UTMOSv2**: predicted speech quality (1 to 5) of each agent turn of at least 1 s, from the official sarulab UTMOSv2 predictor with silence removed; a call's score is the mean over its turns, and an agent's score is the mean over its calls.
- **voice_flip**: the share of calls where any 3 s window of agent speech (a new window every 1.5 s, turns of at least 1.5 s) reads as the opposite gender to the agent's configured voice, by audeering/wav2vec2-large-robust-24-ft-age-gender P(male | male or female) crossing 0.5.
- **response_latency** (M4e): over every handover, the time from the user's turn end to the agent's speech onset (tool work or not); median and p90.
- **dead_air**: silences of at least 1 s (no voice on either side) in which the agent starts or runs a tool call and that are the agent's to fill (a gap from the agent's speech to the user's counts only if the agent started a tool call in it); reported as share of call time, longest stretch per call, and share of calls with a stretch of 5 s or more.
- **stage_time**: for each passed stage, from the audible onset of the user's request to the moment its work was done (Computer use world: the last stage-work tool call before the next request, the harness's own rule; Smart home world: the first moment the house holds the stage's goal, or the agent first says the right answer); median and p90, with the share of passed stages that could be timed.
- **cue_reaction**: for each handled useful cue that calls for an act (a colleague's message, the user pointing), from the cue's onset to the agent's first credited act (raising it, using the target, following the message); median and p90, by cue type; under 10 contributing calls, no interval.
