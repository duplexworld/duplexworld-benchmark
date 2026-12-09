# the user's audio tag whitelist for ElevenLabs v4 Turbo, the prompt text that offers it, and the filter before TTS
"""Expressive tags for the lab user (ElevenLabs eleven_v4_turbo).

Plain version: the user may write one small stage direction in square brackets, like [sighs] or [laughs], and the
voice performs it instead of saying the word. Anything else in brackets is removed before the voice speaks, and the
removal is logged, the same way the harness already removes dashes and markdown.

Where the list comes from:
- ElevenLabs' prompting guide (https://elevenlabs.io/docs/best-practices/prompting/eleven-v3, "Prompting Eleven v4",
 audio tags) lists, among others: [laughs], [laughs harder], [starts laughing], [wheezing], [whispers], [sighs],
 [exhales], [sarcastic], [curious], [excited], [crying], [snorts], [mischievously]. It says the v4 tag guidance also
 applies to v3; it does not list tags per model. [hesitates] is not in the guide.
- Our bench (harness/duplex_user/voice/results): on v4 Turbo through the harness's own streaming call, no tag word was read
 aloud in 10 tagged lines (local Whisper), and a leading [sighs], [laughs] or [exhales] moved the first word 0.56 to
 1.04 s later than the same line untagged (the sound is performed first); [chuckles] and [clears throat] lengthened
 their lines by 0.40 and 0.88 s; [whispers] came out 8 to 10 dB quieter. [hesitates] (not documented) gave a
 0.9 s pause with sound in it. The ear is the final judge: clips in harness/duplex_user/voice/clips/.
"""
from __future__ import annotations

import re

# documented in ElevenLabs' guide, and behaving on v4 Turbo in our bench
# only a sigh or an exhale, for a frustrated or annoyed user; no laughs or whispers (they make no
# sense for this user). Everything else in brackets is removed by filter_tags.
ALLOWED_TAGS = ("[sighs]", "[exhales]")
# the listening sounds (backchannels, thinking sounds) may carry a tone tag; checked on v4 Turbo
# (voice/clips/bc_tags/): none is read aloud; [excited] adds about 0.25 s, [curious] "really?" is fine but "hmm?" doubles,
# [hesitates] "um" becomes "uh, um..." (about 0.9 s longer). Lines keep ALLOWED_TAGS only.
BC_TAGS = ("[curious]", "[excited]", "[hesitates]")
DOCUMENTED = {"[laughs]", "[sighs]", "[exhales]", "[whispers]", "[curious]", "[excited]", "[sarcastic]"}
MAX_PER_LINE = 1

# Draft for the user prompt (new text, behind a flag, off by default)
USER_PROMPT_TAG_TEXT = (
    "When you are frustrated or annoyed, for example because the agent got something wrong again, misheard you, or is "
    "taking long over something simple, you may begin that line with [sighs] or [exhales], exactly as written, the way a "
    "person would audibly sigh or breathe out before speaking. For example: \"[sighs] No, the one I'm pointing at.\" "
    "Use at most one per line and only when you really are frustrated; most lines need none. Never write any other word "
    "in square brackets; it would be removed."
)

_TAG = re.compile(r"\[([^\[\]]{1,40})\]")


def filter_tags(text: str, allowed: tuple = ALLOWED_TAGS) -> tuple[str, list[str]]:
    """Keep at most ``MAX_PER_LINE`` whitelisted tags (the first ones), drop every other bracketed span. Returns the
 text to speak and the dropped tags (to log as ``user_plan_tag_filter``)."""
    kept, dropped = 0, []

    def sub(m: re.Match) -> str:
        nonlocal kept
        tag = "[" + m.group(1).strip().lower() + "]"
        if tag in allowed and kept < MAX_PER_LINE:
            kept += 1
            return tag
        dropped.append(m.group(0))
        return ""

    out = _TAG.sub(sub, text)
    out = re.sub(r"\s+([.,!?;:])", r"\1", re.sub(r"\s{2,}", " ", out)).strip()
    return out, dropped


def strip_tags(text: str) -> str:
    """The words alone, for the user's own history and the agent-side transcript."""
    return re.sub(r"\s+([.,!?;:])", r"\1", re.sub(r"\s{2,}", " ", _TAG.sub("", text))).strip()


if __name__ == "__main__":
    for t in ["[sighs] Okay, open it again.", "[laughs] No [shouts] not that one [sighs].", "[Gunshot] hello", "plain"]:
        print(repr(t), "->", filter_tags(t))
