# silence policy: the ComputerUseWorld user under the shared silence rule (offline, fakes only)
"""The four behaviours of tau2.user.silence, driven through the real ``CuwScreenUser`` with the offline kit (no model,
TTS or VM is called): the note at 4 s reaching her decision, no forced speech while a tool runs or her screen changes,
the nudge at 12 s of total inactivity (she checks in even when her model stays silent), and the repeated notes; plus
the record (silence.json, run_meta's ``silence``), the page tile and the prompt bullet."""
from __future__ import annotations

import json

from cuw_user_kit import Driver, ScriptedLine, action, build_user, reply

from tau2.user import silence as S

SID = "ide_multi_2"
REQUEST = "Hi, can you build the winter timetables, please?"


def _start(script=(), *, frame_every: int = 10 ** 9):
    """Her opening request has played and the agent has answered "Sure, on it." (1 s); returns the driver and the
 time the agent's line ended (its first quiet tick). With the default ``frame_every`` she gets no screen frames after the first."""
    line = ScriptedLine([reply(REQUEST), *script])
    user, state, _ = build_user(SID, line)
    d = Driver(user, state, frame_every=frame_every)
    d.until(lambda t: t.chunk.contains_speech, limit=200)
    d.until(lambda t: not t.chunk.contains_speech, limit=400)
    d.run(3)
    for _ in range(5):
        d.step("Sure, on it. ")
    return line, user, d, d.k * 0.2  # the first quiet tick: the agent's speech ended here


def _notes(d):
    return d.events("silence_note")


def _nudges(d):
    return d.events("silence_nudge")


def _speech_ticks(d, k0):
    return [t.k for t in d.ticks if t.k >= k0 and t.chunk.contains_speech]














