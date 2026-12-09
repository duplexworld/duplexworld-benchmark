# one reader per world; each returns the common Timeline
"""World adapters. computeruseworld and homeworld are implemented; the others are listed with what their records hold, so
the gap is visible rather than silent (README, "Open")."""
from . import cuw, homeworld

ADAPTERS = {"computeruseworld": cuw, "homeworld": homeworld}

PENDING = {
    "pianoworld": "record/audio (user, agent, instrument_16k, room_16k), student_lines.jsonl, transcript.jsonl; "
                  "plays.jsonl t_start..t_end per passage = a stay-silent window (the teacher keeps quiet while the "
                  "student plays), refused plays have no t_start",
    "tutorworld": "the lab audio layout on the newest calls (agent_played_24k.wav), older calls user.wav/agent.wav",
    "dyadworld": "user, assistant and candidate tracks; the candidate is non-directed speech",
    "nycworld": "per-turn walker and assistant wavs, conversation.wav",
}
