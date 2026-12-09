# tests of the streaming user TTS in CuwScreenUser (user.tts.streaming), a fake chunked source, no network
"""With the flag on, the first audio chunk reaches the output queue before synthesis ends; a cut line cancels its
stream; a line that needs the whole audio is voiced whole and says why; with the flag off nothing changes."""

import threading

from cuw_user_kit import Driver, ScriptedLine, build_user, reply

from tau2.data_model.audio import PCM_SAMPLE_RATE
from tau2.desktop.tts import FakeTTS
from tau2.desktop.tts_stream import TTSStream

from computeruseworld.user.screen_user import CHUNK_SIZE

LINE = "Hello there, could you please add that new address to the list for me, and then save the file when you are done?"


class StreamingFake(FakeTTS):
    """FakeTTS plus ``stream``: the same audio and alignment in three slices, the last held until ``gate`` opens."""

    def __init__(self, **kw):
        super().__init__(ms_per_char=20.0, lead_ms=40.0, trail_ms=80.0, **kw)
        self.gate = threading.Event()
        self.streams: list = []

    def stream(self, text, config, *, with_timestamps=True):
        whole = self.synthesize(text, config)
        n = len(text)
        a, b = n // 2, n * 9 // 10
        cut = [0, len(whole.pcm16k) // 2 // 2 * 2, len(whole.pcm16k) * 9 // 10 // 2 * 2, len(whole.pcm16k)]

        def src():
            for i, (lo, hi) in enumerate([(0, a), (a, b), (b, n)]):
                if i == 2:
                    self.gate.wait(10)
                yield {"audio": whole.pcm16k[cut[i]:cut[i + 1]], "chars": text[lo:hi],
                       "starts_ms": list(whole.char_start_ms[lo:hi]), "ends_ms": list(whole.char_end_ms[lo:hi])}

        st = TTSStream(src, text, model_id=config.model_id, voice_id=config.voice_id, seed=config.seed)
        self.streams.append(st)
        return st


def _user(tts, streaming=True, line=LINE):
    user, state, _ = build_user("ide_single_1", ScriptedLine([reply(line)]), tts=tts)
    user.tts_streaming = streaming
    return user, Driver(user, state)












