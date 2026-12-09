# the live bystander, a second speaker in the user's room with its own voice and its own small orchestrator
"""A person in the user's room who now and then says something: picks a line from the world's bank (sometimes with one
task fact), voices it in its own TTS voice, and its audio joins what the agent hears.

**Plain version.** A colleague who leans over during the call: "Are you nearly done? We're heading to the meeting
room soon." It does not follow a recording; it decides when to speak during the call, waits for a quiet moment in the
user's own speech, and its words are passed to the user too, so the user can react ("one second, I'm on a call").

How it decides (its orchestrator, separate from the user's):
- Moments: a seeded plan of speaking times, the first 20 to 45 s in, then every 45 to 110 s (at most ``max_lines``).
- Politeness: at a planned moment it waits until the user has been silent for 0.6 s (the lab user reports its own
 voice through ``observe_user``), giving up the wait after 4 s and speaking anyway, as people do.
- Content: plain bank lines and fact templates in turn (the 2nd and 4th lines use one task fact, for CUW the app's
 name), so the remark sounds related to the task without giving an instruction.
- Voice: its own ElevenLabs voice (never the user's), rendered through the harness's own TTS call when the moment
 comes (``tts`` = an object with ``synthesize(text, cfg)``, for example ``tau2.desktop.tts.ElevenLabsTTSBackend``);
 plain lines are taken from the pre-rendered bank when present, so only fact lines cost a render. Offline tests pass
 ``FakeTTS``. The audio is placed on the scene clock when the synthesis returns, so TTS latency is real.
- Level: ``levels["live"]`` dB under the user's speech, a near voice in the same room (``next_room(far=False)``).
"""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import Any, Optional

import numpy as np

SR = 16000
HERE = Path(__file__).resolve().parent


class LiveBystander:
    def __init__(self, scene: Any, *, bank: dict, seed: int, task_facts: list[str], tts: Any = None,
                 max_lines: int = 4, voice_id: Optional[str] = None) -> None:
        from bystanders.render_bank import MODEL, VOICE_SETTINGS, VOICES  # noqa: PLC0415

        self.scene, self.bank, self.seed = scene, bank, int(seed)
        self.role = bank["live"]["speaker"]
        # voice policy: a pool voice opposite the user's gender (render_bank.GENDER_VOICES); a call
        # under a legacy lock keeps the old VOICES entry
        from tau2.user import voices as _voices  # noqa: PLC0415
        from bystanders.render_bank import GENDER_VOICES  # noqa: PLC0415

        g = _voices.background_version()
        self.voice_id = voice_id or (VOICES[self.role][0] if g is None else GENDER_VOICES[g][self.role])
        if g is not None:
            _voices.check_background(_voices.active_plan().user_voice_id, [(self.voice_id, g)], where="live bystander")
        self.model, self.voice_settings = MODEL, VOICE_SETTINGS
        self.facts = [f for f in task_facts if f]
        self.tts = tts
        rng = np.random.default_rng(self.seed * 104729 + 3)
        t, plan = float(rng.uniform(20, 45)), []
        while len(plan) < max_lines and t < scene.duration_s:
            plan.append(t)
            t += float(rng.uniform(45, 110))
        self.plan = plan
        lines = list(bank["live"]["lines"])
        order = rng.permutation(len(lines))
        self._picks = []
        for k in range(len(plan)):
            if self.facts and k % 2 == 1:  # every second line uses a task fact, so even a short call hears one
                tpl = bank["live"]["fact_templates"][int(rng.integers(len(bank["live"]["fact_templates"])))]
                fact = self.facts[int(rng.integers(len(self.facts)))]
                self._picks.append({"id": tpl["id"], "text": tpl["text"].replace("{fact}", fact), "fact": fact, "on_topic": True})
            else:
                ln = lines[int(order[k % len(lines)])]
                self._picks.append({"id": ln["id"], "text": ln["text"], "fact": None, "on_topic": ln["on_topic"]})
        self._next = 0
        self._user_quiet_since: float = 0.0
        self._user_speaking = False
        self._waiting_since: Optional[float] = None
        self._pending: Optional[threading.Thread] = None
        self.log: list[dict] = []

    def note_for_user(self) -> str:
        who = {"colleague_live": "A colleague is sitting next to you",
               "housemate_live": "Someone you live with is in the room",
               "family_live": "A family member is in the room"}.get(self.role, "Someone is in the room with you")
        return f"{who} and may say something to you now and then; you can answer them briefly or carry on with your call."

    # ---- the lab user tells it when the user's own voice is on (one call per tick)
    def observe_user(self, t_s: float, speaking: bool) -> None:
        if speaking:
            self._user_speaking = True
        elif self._user_speaking:
            self._user_speaking = False
            self._user_quiet_since = t_s

    def _quiet_enough(self, t: float) -> bool:
        return (not self._user_speaking) and (t - self._user_quiet_since >= 0.6)

    # ---- called by the scene once per window (tick)
    def tick(self, t_from: float, dur_s: float) -> None:
        if self._next >= len(self.plan) or self._pending is not None and self._pending.is_alive():
            return
        t = t_from
        if t < self.plan[self._next]:
            return
        if self._waiting_since is None:
            self._waiting_since = t
        if not self._quiet_enough(t) and t - self._waiting_since < 4.0:
            return
        pick = self._picks[self._next]
        self._next += 1
        self._waiting_since = None
        self._pending = threading.Thread(target=self._speak, args=(pick, t, t + dur_s), daemon=True)
        self._pending.start()

    def _speak(self, pick: dict, t_decided: float, t_earliest: float) -> None:
        import time

        from lab_sound import Segment, _to_level, load_pcm16_mono, next_room  # noqa: PLC0415

        t0 = time.perf_counter()
        from tau2.user import voices as _voices  # noqa: PLC0415 [tau2-av] voice policy: the gendered render

        _g = _voices.background_version()
        base = HERE / "rendered" / self.scene.bank["world"]
        pre = (base / self.role if _g is None else base / _g / self.role) / f"{pick['id']}.wav"
        source = "bank_render"
        try:
            if pick["fact"] is None and pre.is_file():
                x = load_pcm16_mono(pre)
            else:
                if self.tts is None:
                    raise RuntimeError("no TTS backend for a live line")
                from tau2.data_model.voice import ElevenLabsTTSConfig  # noqa: PLC0415

                key = hashlib.sha256(f"{pick['text']}|{self.voice_id}|{self.model}".encode()).hexdigest()
                cfg = ElevenLabsTTSConfig(model_id=self.model, voice_id=self.voice_id, voice_settings=dict(self.voice_settings),
                                          insert_audio_tags=False, seed=int(key[:8], 16) % (2 ** 31))
                audio = self.tts.synthesize(pick["text"], cfg, with_timestamps=False)
                x = np.frombuffer(audio.pcm16k, "<i2").astype(np.float32) / 32768.0
                source = "live_tts"
        except Exception as e:  # noqa: BLE001
            self.log.append({"id": pick["id"], "error": f"{type(e).__name__}: {e}", "t_decided": t_decided})
            return
        tts_s = time.perf_counter() - t0
        snr = self.scene.levels["live"]
        y = _to_level(next_room(x, self.seed + self._next, far=False), snr, ref=self.scene.ref)
        # the scene clock runs in call seconds; the line lands when its audio exists, never inside a window already mixed
        start_t = max(t_decided + tts_s, t_earliest)
        seg = Segment(f"live:{pick['id']}:{self._next}", "live", int(round(start_t * SR)), y,
                      {"source": "live", "line_id": pick["id"], "text": pick["text"], "fact": pick["fact"],
                       "on_topic": pick["on_topic"], "snr_db": snr, "voice": self.role, "render": source,
                       "tts_s": round(tts_s, 3)})
        self.scene.add_live_segment(seg)
        self.log.append({"id": pick["id"], "text": pick["text"], "t_decided": round(t_decided, 2),
                         "t_start": round(start_t, 2), "tts_s": round(tts_s, 3), "render": source})

    def wait_idle(self, timeout: float = 30.0) -> None:
        if self._pending is not None:
            self._pending.join(timeout)
