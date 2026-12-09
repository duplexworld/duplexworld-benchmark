# the lab's record of what Gemini received (room_16k, agent_input_16k) is sample aligned with user_16k
"""Run: PYTHONPATH=harness/src python -m pytest -q harness/duplex_user/harness/tests/test_lab_audio_record.py"""
from __future__ import annotations

import struct
from types import SimpleNamespace

from tau2.domains.calc.runlog import (
    LAB_INPUT_PCM_FILE,
    LAB_ROOM_PCM_FILE,
    USER_PCM_FILE,
    AudioIndex,
)

N = 3200  # samples per 200 ms tick at 16 kHz


def tone(v: int, n: int = N) -> bytes:
    return struct.pack("<%dh" % n, *([v] * n))


def test_lab_channels_align_with_user_16k(tmp_path):
    ai = AudioIndex(tmp_path, None, tick_s=0.2, lab=True)
    # tick 1: voice only, nothing mixed (input falls back to the voice); tick 2: voice plus room;
    # tick 3: no voice, room only (the room must still be recorded); tick 4: short chunks are padded
    ai.record_tick(1, 0.0, user_pcm=tone(100), audio_in=None, room_pcm=None, input_pcm=None)
    ai.record_tick(2, 0.2, user_pcm=tone(100), audio_in=None, room_pcm=tone(7), input_pcm=tone(107))
    ai.record_tick(3, 0.4, user_pcm=None, audio_in=None, room_pcm=tone(9), input_pcm=tone(9))
    ai.record_tick(4, 0.6, user_pcm=tone(5, 100), audio_in=None, room_pcm=tone(3, 50), input_pcm=tone(8, 100))
    for fh in ai._direct.values():
        fh.close()
    user = (tmp_path / USER_PCM_FILE).read_bytes()
    room = (tmp_path / LAB_ROOM_PCM_FILE).read_bytes()
    inp = (tmp_path / LAB_INPUT_PCM_FILE).read_bytes()
    assert len(user) == len(room) == len(inp) == 4 * N * 2

    def at(b: bytes, tick: int, i: int = 0) -> int:
        return struct.unpack_from("<h", b, ((tick - 1) * N + i) * 2)[0]

    assert (at(room, 1), at(inp, 1), at(user, 1)) == (0, 100, 100)
    assert (at(room, 2), at(inp, 2), at(user, 2)) == (7, 107, 100)
    assert (at(room, 3), at(inp, 3), at(user, 3)) == (9, 9, 0)
    assert (at(room, 4, 0), at(room, 4, 60), at(inp, 4, 0), at(inp, 4, 200)) == (3, 0, 8, 0)


def test_no_room_without_lab_but_the_input_always(tmp_path):
    """the agent's input is recorded on every call now (test_added_audio_record.py); the room only in the lab."""
    ai = AudioIndex(tmp_path, None, tick_s=0.2)
    ai.record_tick(1, 0.0, user_pcm=tone(1), audio_in=None, room_pcm=tone(2), input_pcm=tone(3))
    for fh in ai._direct.values():
        fh.close()
    assert not (tmp_path / LAB_ROOM_PCM_FILE).exists() and (tmp_path / LAB_INPUT_PCM_FILE).exists()


def test_runtime_records_the_final_mixed_chunk():
    """The runtime's tick context carries the room and the chunk after every mix (what Gemini is sent)."""
    from tau2.domains.calc import runtime as rt

    fields = {f for f in getattr(rt._TickCtx, "__dataclass_fields__", {})}
    assert {"lab_room_pcm", "input_pcm", "added_pcm"} <= fields
    src = open(rt.__file__).read()
    i = src.index("self._mix_lab_scene(ctx, orch)\n")
    assert "ctx.input_pcm = self._user_pcm(orch.current_user_chunk)" in src[i : i + 300]
    _ = SimpleNamespace  # keep import used
