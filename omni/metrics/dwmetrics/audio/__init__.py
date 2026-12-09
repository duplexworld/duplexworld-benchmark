# audio metrics on the agent's own track (speech quality MOS, voice identity and gender)
"""Audio metrics. Like the conversational metrics they read only the Timeline: the agent's turns (A_T) and the agent
track it names (agent_wav, agent_wav_offset). No world's files are opened here.

 mos.py UTMOSv2, UTMOS22, DNSMOS (SIG, BAK, OVRL, P808) and NISQA v2 per agent turn
 voice.py ECAPA-TDNN voiceprint and a gender model per 3 s window, compared with the first turn

Heavy models load lazily, in the dwmetrics-audio env (metrics/audio_env/setup.sh). The rest of dwmetrics does not
import this package.
"""
