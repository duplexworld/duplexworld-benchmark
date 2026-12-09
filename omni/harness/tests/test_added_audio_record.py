# (copy of the main tree's test, finalize parts there): every sound added to the agent's input is saved on every call (added_16k, agent_input_16k)
"""Run: PYTHONPATH=harness/src python -m pytest -q harness/duplex_user/harness/tests/test_added_audio_record.py

"all added audios saved together... I dont want us to face this problem again that we didnt save
the audio well." In the calc_m3 u5 calls the TV reached the agent but no file held it, because the agent's input was
recorded only with the lab room on. These tests pin the fix:

- ``AudioIndex`` records ``added_16k`` (everything mixed in that is not the voice) and ``agent_input_16k`` (the input
 as sent) on every call, sample aligned with ``user_16k``;
- ``integrity`` reports a planned sound that started but never reached ``added_16k``, and ``RunLogger.finalize``
 puts it in run_meta ``record.audio_integrity`` with a write error;
- every mixer in the runtime goes through ``_add_to_agent_input``, so a new cue type cannot bypass the record.
"""
from __future__ import annotations

import re
import struct

from tau2.domains.calc.runlog import (
    ADDED_PCM_FILE,
    INPUT_PCM_FILE,
    USER_PCM_FILE,
    AudioIndex,
)

N = 3200  # samples per 200 ms tick at 16 kHz


def tone(v: int, n: int = N) -> bytes:
    return struct.pack("<%dh" % n, *([v] * n))


def at(b: bytes, tick: int, i: int = 0) -> int:
    return struct.unpack_from("<h", b, ((tick - 1) * N + i) * 2)[0]


def _close(ai: AudioIndex) -> None:
    for fh in ai._direct.values():
        fh.close()


def test_added_and_input_recorded_on_every_call(tmp_path):
    ai = AudioIndex(tmp_path, None, tick_s=0.2)  # no lab, no desktop: an ordinary call
    # tick 1 voice only; tick 2 voice plus TV; tick 3 TV only (the user silent); tick 4 nothing at all
    ai.record_tick(1, 0.0, user_pcm=tone(100), audio_in=None)
    ai.record_tick(2, 0.2, user_pcm=tone(100), audio_in=None, added_pcm=tone(7), added_sources=["noise"],
                   input_pcm=tone(107))
    ai.record_tick(3, 0.4, user_pcm=None, audio_in=None, added_pcm=tone(9), added_sources=["noise"], input_pcm=tone(9))
    ai.record_tick(4, 0.6, user_pcm=None, audio_in=None)
    _close(ai)
    user = (tmp_path / USER_PCM_FILE).read_bytes()
    added = (tmp_path / ADDED_PCM_FILE).read_bytes()
    inp = (tmp_path / INPUT_PCM_FILE).read_bytes()
    assert len(user) == len(added) == len(inp) == 4 * N * 2
    assert (at(added, 1), at(inp, 1)) == (0, 100)  # nothing added: the input is the voice
    assert (at(added, 2), at(inp, 2), at(user, 2)) == (7, 107, 100)
    assert (at(added, 3), at(inp, 3), at(user, 3)) == (9, 9, 0)  # the TV is kept while the user says nothing
    assert (at(added, 4), at(inp, 4)) == (0, 0)
    st = ai.stats()
    assert st["added_nonzero_ticks"] == 2 and st["input_missing"] == 0


def test_integrity_flags_a_sound_that_started_but_was_never_saved(tmp_path):
    ai = AudioIndex(tmp_path, None, tick_s=0.2)
    ai.expect_added("noise")  # the TV cue started ...
    ai.record_tick(1, 0.0, user_pcm=tone(100), audio_in=None)  # ... but no tick carried it
    _close(ai)
    integ = ai.integrity()
    assert integ["problems"] and "noise" in integ["problems"][0]

    ok = AudioIndex(tmp_path / "ok", None, tick_s=0.2)
    ok.expect_added("noise")
    ok.record_tick(1, 0.0, user_pcm=tone(100), audio_in=None, added_pcm=tone(5), added_sources=["noise"],
                   input_pcm=tone(105))
    _close(ok)
    assert ok.integrity()["problems"] == []


def test_integrity_flags_added_sound_without_the_input(tmp_path):
    ai = AudioIndex(tmp_path, None, tick_s=0.2)
    ai.record_tick(1, 0.0, user_pcm=tone(1), audio_in=None, added_pcm=tone(5), added_sources=["desktop"])
    _close(ai)
    assert any("no agent input" in p for p in ai.integrity()["problems"])


def _runtime_src() -> str:
    from tau2.domains.calc import runtime as rt

    return open(rt.__file__, encoding="utf-8").read()


def _defs(src: str) -> list[tuple[int, str]]:
    return [(m.start(), m.group(1)) for m in re.finditer(r"\n    def (\w+)\(", src)]


def _owner(src: str, pos: int) -> str:
    owner = "?"
    for start, name in _defs(src):
        if start > pos:
            break
        owner = name
    return owner


def test_every_mixer_goes_through_the_one_helper():
    """No method but ``_add_to_agent_input`` may put sound into the agent's chunk, and every ``_mix_*`` calls it."""
    src = _runtime_src()
    owners = {_owner(src, m.start()) for m in re.finditer(r"orch\.current_user_chunk = ", src)}
    assert owners == {"_add_to_agent_input"}, owners
    mixers = [n for _, n in _defs(src) if n.startswith("_mix_")]
    assert mixers, "no _mix_ methods found"
    for name in mixers:
        i = src.index("\n    def %s(" % name)
        j = src.find("\n    def ", i + 10)
        assert "self._add_to_agent_input(" in src[i:j], name
    # the input is taken after the last mix of the tick, and recorded with the added sound
    last_mix = max(src.rfind("self.%s(ctx, orch)" % n) for n in mixers)
    taken = src.index("ctx.input_pcm = self._user_pcm(orch.current_user_chunk)")
    assert taken > last_mix
    rec = src.index("self.audio_index.record_tick(")
    call = src[rec: src.index("\n        )\n", rec)]
    for kw in ("input_pcm=ctx.input_pcm", "added_pcm=ctx.added_pcm", "added_sources=ctx.added_sources"):
        assert kw in call, kw
