# lab sound engine, the room the user calls from (bed, events, recorded and live bystanders), mixed into what the agent hears
"""The room around the user, as switches.

**Plain version.** Today the user calls from a silent room. This module gives it a room: a steady background (an air
conditioner, someone typing), sounds that happen when the user's scenario says so (a dog barks, the doorbell rings),
a TV or colleagues talking nearby (recorded once, played on a fixed seeded schedule), and in one world a live
bystander who now and then says something, sometimes about what the user is doing. All of it is added to the audio
the agent hears, at a stated loudness under the user's voice; the user is told in one sentence what is around it.

**One line:** "The caller now has a room: steady background, a dog or a doorbell when the story says so, and a TV or
colleagues talking, each a switch that is off unless we turn it on."

Switches (all off by default):
- ``sounds``: ``off`` | ``room`` | ``room+events``. ``room`` plays the world's bed; ``room+events`` also gives the user a
 ``play_sound`` tool for the events its scenario mentions.
- ``bystanders``: ``off`` | ``tv`` | ``colleagues``. Recorded lines from the world's script bank
 (``bystanders/banks/<world>.yaml``), rendered once in voices that are not the user's (``bystanders/render_bank.py``).
- ``live_bystander``: ``off`` | ``on``. A bystander with its own voice and its own small orchestrator
 (``bystanders/live.py``) that speaks bank lines at seeded moments, optionally with one task fact.

Levels (dB under the user's speech as measured, ``LAB_REF_SPEECH_DBFS`` = -15.5 dBFS active RMS; see the constant):
- room bed 25 dB: mild and steady, as the design doc's main-arm proposal; steady non-speech noise barely moves agents
 (VAmoS street noise 41.4% against 38.7% clean; tau-Voice about 4 points at 15 dB with drift), so the bed stays well
 under the 15 dB those papers used and is not itself a stressor.
- sound events 10 dB: short and clearly audible, as a dog or doorbell in the same room is; they carry no speech.
- recorded bystanders (TV, colleagues) 10 dB (was 0). Full-Duplex-Bench v1.5 used 15 dB down for background speech
 and tau-Voice used for its noise (15 dB SNR). VAmoS set its TV near the caller's own level (about 0 dB) and saw
 completion fall from 38.7% to 8.6%; ``levels={"bystanders": 0}`` reproduces that stress arm on purpose.
- live bystander 10 dB: a person in the same room speaking to the user, nearer than a TV.
All levels are fixed per toggle, never random per call (design doc 3.7): noise must not become a hidden variable.

Contract with the lab runtime: the same as ``noise_cues.NoisePlan`` (``window``, ``to_json``, ``__bool__``), so it is
mixed where the harness mixes a scenario's noises, and its start and end events are written as ``noise_cue`` events.
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import yaml

from noise_cues_lab import SAMPLE_RATE, load_pcm16_mono

HERE = Path(__file__).resolve().parent
LIBRARY = HERE / "library"
BANKS = HERE / "bystanders" / "banks"
RENDERED = HERE / "bystanders" / "rendered"


def _bank_voices(rdir: Path, gender: str, role: str) -> list:
    """The voice policy: the voices of one role's version in a rendered bank's manifest."""
    try:
        ver = (json.loads((rdir / "manifest.json").read_text(encoding="utf-8")).get("versions") or {}).get(gender) or {}
    except (OSError, ValueError):
        return []
    return [v for v in ver.get("voices") or [] if v.get("role") == role]
SR = SAMPLE_RATE

SOUNDS = ("off", "room", "room+events")
BYSTANDERS = ("off", "tv", "colleagues")
LIVE = ("off", "on")
# distractions (TV, colleague, sound events) at the user's own level, as VAmoS Pro sets its TV
# ("to the level of the caller's own voice", Veris AI blog arXiv 2609.38512); the room bed stays 25 dB under.
# (after update 7): the recorded TV and colleagues 10 dB under the voice (was 0: in update 7 the TV
# ran the whole call about 2 dB under her and most of what Gemini transcribed as the user was TV).
DEFAULT_LEVELS = {"room": 25.0, "events": 0.0, "bystanders": 10.0, "live": 0.0}
# The user's speech as it really reaches the agent: active RMS of user_16k.wav measured over 12 recorded CUW calls
# (ElevenLabs user voice), median -15.5 dBFS (range -16.1 to -15.0), measured. The harness's noise_cues
# assumes -26 dBFS, about 10.5 dB too low, so a cue there at snr_db 10 really plays about 20 dB under the voice.
LAB_REF_SPEECH_DBFS = -15.5
# The same measure on the voice bench clips (10 lines, same voice and settings, plain streaming path): v3 -15.7,
# v3 Conversational -17.3, v4 Turbo -21.5 dBFS. So the room follows the user's TTS model, or the room would sit 6 dB
# louder against a v4 Turbo voice than against v3.
REF_BY_MODEL = {"eleven_v3": -15.5, "eleven_v3_conversational": -17.3, "eleven_v4_turbo": -21.5}

WORLD_FLAVOUR = {"computeruseworld": "office", "homeworld": "home"}
BANK_OF = {"office": "computeruseworld", "home": "homeworld"}
# per flavour: bed layers (library id, dB relative to the bed level) and the events the user may play
PRESETS = {
    "office": {"bed": [("room_ac_hum_a", 0.0), ("room_typing", -6.0)],
               "note": "Around you the air conditioning hums and someone nearby is typing.",
               "events": {"phone_buzz": "event_phone_buzz", "phone_ring": "event_phone_ring_desk", "door_close": "event_door_close",
                          "door_knock": "event_door_knock", "kettle": "event_kettle_boil", "microwave": "event_microwave",
                          "dog_bark": "event_dog_bark"}},
    "home": {"bed": [("room_fridge", 0.0), ("room_clock_kitchen", -8.0), ("room_ac_outdoor", -6.0)],
             "note": "Around you the fridge hums and a clock ticks.",
             "events": {"dog_bark": "event_dog_bark", "doorbell": "event_doorbell", "door_close": "event_door_old",
                        "door_squeak": "event_door_squeak", "kettle": "event_kettle_whistle", "microwave": "event_microwave",
                        "phone_buzz": "event_phone_buzz", "phone_ring": "event_phone_ring"}},
}


def _dbfs(x: np.ndarray) -> float:
    r = float(np.sqrt(np.mean(np.square(x)))) if len(x) else 0.0
    return 20 * math.log10(r) if r > 0 else -120.0


def _active_dbfs(x: np.ndarray) -> float:
    """RMS level over the active part (10 ms frames within 30 dB of the loudest), so a short event or a line with
 pauses is levelled by its sound, not by its silences."""
    hop = SR // 100
    if len(x) < hop:
        return _dbfs(x)
    fr = x[: len(x) // hop * hop].reshape(-1, hop)
    e = np.mean(fr ** 2, axis=1)
    db = 10 * np.log10(e + 1e-12)
    keep = db > db.max() - 30
    return 10 * math.log10(float(np.mean(e[keep])) + 1e-12)


def _to_level(x: np.ndarray, snr_db: float, active: bool = True, ref: float = LAB_REF_SPEECH_DBFS) -> np.ndarray:
    level = _active_dbfs(x) if active else _dbfs(x)
    if level < -119:
        return x * 0
    return (x * 10 ** ((ref - snr_db - level) / 20)).astype(np.float32)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_manifest() -> dict[str, dict]:
    doc = json.loads((LIBRARY / "manifest.json").read_text())
    return {it["id"]: it for it in doc["items"]}


def load_asset(item: dict) -> np.ndarray:
    p = LIBRARY / item["file"]
    if _sha(p) != item["sha256"]:
        raise ValueError(f"{p}: sha256 does not match the manifest")
    return load_pcm16_mono(p)


# ------------------------------------------------------------------------------------------------- room effects
def tv_speaker(x: np.ndarray, seed: int) -> np.ndarray:
    """A TV across the room: band-limited small speaker (180 Hz to 5 kHz), a short room tail. Ours, no Tau code."""
    from scipy.signal import butter, fftconvolve, sosfilt

    y = sosfilt(butter(4, [180, 5000], btype="band", fs=SR, output="sos"), x)
    return _room(y, seed, rt60=0.35, wet=0.25).astype(np.float32)


def next_room(x: np.ndarray, seed: int, far: bool = True) -> np.ndarray:
    """People talking a few metres away: high frequencies soften with distance, more room than direct sound."""
    from scipy.signal import butter, sosfilt

    y = sosfilt(butter(2, 3500 if far else 6000, btype="low", fs=SR, output="sos"), x)
    return _room(y, seed, rt60=0.5 if far else 0.3, wet=0.45 if far else 0.25).astype(np.float32)


def _room(x: np.ndarray, seed: int, rt60: float, wet: float) -> np.ndarray:
    from scipy.signal import fftconvolve

    rng = np.random.default_rng(seed)
    n = int(rt60 * SR)
    t = np.arange(n) / SR
    ir = rng.standard_normal(n) * np.exp(-6.9 * t / rt60)
    ir[: int(0.004 * SR)] = 0  # first reflection after about 4 ms
    ir /= np.sqrt(np.sum(ir ** 2)) + 1e-9
    tail = fftconvolve(x, ir)[: len(x)]
    return (1 - wet) * x + wet * tail


# ------------------------------------------------------------------------------------------------- timeline
@dataclass
class Segment:
    id: str
    kind: str                # room | event | bystander | live
    start: int               # sample index on the scene clock
    samples: np.ndarray      # float32 at its final level
    meta: dict = field(default_factory=dict)
    started: bool = False
    ended: bool = False

    @property
    def end(self) -> int:
        return self.start + len(self.samples)


class LoopBed:
    """A bed that loops forever with a 1 s crossfade at the seam and a 2 s fade-in at call start."""

    def __init__(self, x: np.ndarray, fade_in_s: float = 2.0) -> None:
        xf = int(min(1.0, len(x) / 4) * SR)
        ramp = np.linspace(0, 1, xf, dtype=np.float32)
        body = x[: len(x) - xf].copy()
        body[:xf] = body[:xf] * ramp + x[len(x) - xf:] * (1 - ramp)
        self.loop = body.astype(np.float32)
        self.fade_in = int(fade_in_s * SR)

    def window(self, s0: int, n: int) -> np.ndarray:
        idx = (np.arange(s0, s0 + n) % len(self.loop))
        y = self.loop[idx]
        if s0 < self.fade_in:
            g = np.clip(np.arange(s0, s0 + n) / self.fade_in, 0, 1).astype(np.float32)
            y = y * g
        return y


class MultiBed:
    """Several looping layers summed (each loops at its own length, so the seams never line up)."""

    def __init__(self, layers: list[LoopBed]) -> None:
        self.layers = layers

    @property
    def loop(self) -> np.ndarray:  # for level reports: the first 30 s of the sum after the fade-in
        return self.window(self.layers[0].fade_in, 30 * SR)

    def window(self, s0: int, n: int) -> np.ndarray:
        return np.sum([lb.window(s0, n) for lb in self.layers], axis=0).astype(np.float32)


# ------------------------------------------------------------------------------------------------- the scene
class SoundScene:
    """Everything the agent hears besides the user's voice and the desktop. Thread-safe for ``play_sound`` and the
 live bystander adding segments while ``window`` reads."""

    def __init__(self, world: str, sounds: str = "off", bystanders: str = "off", live_bystander: str = "off",
                 seed: int = 0, levels: Optional[dict] = None, duration_s: float = 1300.0,
                 task_facts: Optional[list[str]] = None, live_tts: Any = None,
                 ref_speech_dbfs: Optional[float] = None, user_tts_model: Optional[str] = None,
                 event_schedule: str = "off") -> None:
        if sounds not in SOUNDS or bystanders not in BYSTANDERS or live_bystander not in LIVE:
            raise ValueError(f"bad toggles: sounds={sounds!r} bystanders={bystanders!r} live_bystander={live_bystander!r}")
        self.world, self.flavour = world, WORLD_FLAVOUR.get(world, "office")
        self.sounds, self.bystanders, self.live_mode = sounds, bystanders, live_bystander
        self.seed, self.duration_s = int(seed), float(duration_s)
        self.levels = {**DEFAULT_LEVELS, **(levels or {})}
        self.ref = float(ref_speech_dbfs if ref_speech_dbfs is not None
                         else REF_BY_MODEL.get(user_tts_model or "", LAB_REF_SPEECH_DBFS))
        self.user_tts_model = user_tts_model
        self.preset = PRESETS[self.flavour]
        self.bank = yaml.safe_load((BANKS / f"{BANK_OF[self.flavour]}.yaml").read_text())
        self._lock = threading.Lock()
        self.segments: list[Segment] = []
        self.bed: Optional[LoopBed] = None
        self.bed_meta: dict = {}
        self._bed_started = False
        self.plays: list[dict] = []
        self.manifest = load_manifest() if (sounds != "off") else {}
        self.live = None
        self._heard_by_user: list[dict] = []
        if sounds != "off":
            self._build_bed()
        if bystanders != "off":
            self._schedule_recorded()
        self.event_schedule = event_schedule
        if sounds == "room+events" and event_schedule == "per_minute":
            self._schedule_events()
        if live_bystander == "on":
            from bystanders.live import LiveBystander  # noqa: PLC0415

            self.live = LiveBystander(self, bank=self.bank, seed=self.seed, task_facts=task_facts or [], tts=live_tts)

    @classmethod
    def from_toggles(cls, **kw: Any) -> "SoundScene":
        return cls(**kw)

    @classmethod
    def from_env(cls, world: str, *, seed: int, env: Optional[dict] = None, **kw: Any) -> "SoundScene":
        """Toggles from the environment, so the lab runtime needs no new config keys:
 LAB_SOUNDS (off | room | room+events), LAB_BYSTANDERS (off | tv | colleagues), LAB_LIVE_BYSTANDER (off | on),
 LAB_SOUND_LEVELS (JSON, for example {"bystanders": 0} for the VAmoS-style stress arm). Unset means off."""
        import os

        env = os.environ if env is None else env
        levels = json.loads(env["LAB_SOUND_LEVELS"]) if env.get("LAB_SOUND_LEVELS") else None
        return cls(world=world, sounds=env.get("LAB_SOUNDS", "off"), bystanders=env.get("LAB_BYSTANDERS", "off"),
                   live_bystander=env.get("LAB_LIVE_BYSTANDER", "off"), seed=seed, levels=levels, **kw)

    # ---- building
    def _build_bed(self) -> None:
        # each layer loops on its own (crossfaded seam), at its level relative to the first; the sum is then set to
        # the bed level by its total power, so adding a layer never makes the room louder than stated
        loops, layers, power = [], [], 0.0
        for lid, rel_db in self.preset["bed"]:
            item = self.manifest[lid]
            x = load_asset(item)
            x = (x / (10 ** (_dbfs(x) / 20) + 1e-12)) * 10 ** (rel_db / 20)  # 0 dBFS RMS, then the relative level
            lb = LoopBed(x)
            loops.append(lb)
            power += float(np.mean(lb.loop ** 2))
            layers.append({"id": lid, "rel_db": rel_db, "licence": item["licence"], "sha256": item["sha256"]})
        gain = 10 ** ((self.ref - self.levels["room"]) / 20) / math.sqrt(power)
        for lb in loops:
            lb.loop = (lb.loop * gain).astype(np.float32)
        self.bed = MultiBed(loops)
        self.bed_meta = {"id": f"room_{self.flavour}", "kind": "room", "layers": layers, "snr_db": self.levels["room"],
                         "rms_dbfs": round(self.ref - self.levels["room"], 2)}

    def _schedule_events(self) -> None:
        """Seeded room events (sound events on in every room). Times follow tau-Voice's noise bursts,
 "about once a minute" (arXiv 2603.13686): a Poisson process with a mean gap of 60 s, the first not before 10 s;
 each event is one of the world's event sounds, never overlapping another event. The user's play_sound tool
 still works on top."""
        rng = np.random.default_rng(self.seed * 104729 + 11)
        names = sorted(self.preset["events"])
        t, k = 10.0 + float(rng.exponential(60.0)), 0
        while t < self.duration_s and names:
            name = names[int(rng.integers(len(names)))]
            item = self.manifest[self.preset["events"][name]]
            x = _to_level(load_asset(item), self.levels["events"], ref=self.ref)
            k += 1
            self.segments.append(Segment(f"event:{name}:s{k}", "event", int(round(t * SR)), x,
                                         {"sound": name, "asset": self.preset["events"][name], "licence": item["licence"],
                                          "sha256": item["sha256"], "snr_db": self.levels["events"], "scheduled": True}))
            t += len(x) / SR + float(rng.exponential(60.0))

    def _schedule_recorded(self) -> None:
        """Seeded schedule over ``duration_s``. TV: a programme of news with an ad break every 4 to 6 items and a
 silent gap of 4 to 10 s now and then (a TV is not wall to wall talk). Colleagues: one exchange at a time,
 the gaps between exchanges drawn from 12 to 40 s; the first starts 6 to 15 s in."""
        rng = np.random.default_rng(self.seed * 7919 + (1 if self.bystanders == "tv" else 2))
        rdir = RENDERED / BANK_OF[self.flavour]
        snr = self.levels["bystanders"]
        end = int(self.duration_s * SR)
        if self.bystanders == "tv":
            news, ads = self.bank["tv"]["news"], self.bank["tv"]["ads"]
            t = int(rng.uniform(1.0, 4.0) * SR)
            i_news, i_ad, since_ad = int(rng.integers(len(news))), int(rng.integers(len(ads))), 0
            while t < end:
                if since_ad >= int(rng.integers(4, 7)):
                    items, since_ad = [ads[(i_ad + k) % len(ads)] for k in range(int(rng.integers(2, 4)))], 0
                    i_ad += len(items)
                else:
                    items, since_ad = [news[i_news % len(news)]], since_ad + 1
                    i_news += 1
                for it in items:
                    x = self._line(rdir, it["speaker"], it["id"])
                    x = _to_level(tv_speaker(x, self.seed + int(hashlib.sha256(it["id"].encode()).hexdigest()[:6], 16) % 1000), snr, ref=self.ref)
                    self.segments.append(Segment(f"tv:{it['id']}", "bystander", t, x,
                                                 {"source": "tv", "line_id": it["id"], "text": it["text"],
                                                  "on_topic": it["on_topic"], "snr_db": snr}))
                    t += len(x) + int(rng.uniform(0.5, 1.2) * SR)
                if rng.random() < 0.2:
                    t += int(rng.uniform(4, 10) * SR)
        else:
            ex = self.bank["colleagues"]["exchanges"]
            order = rng.permutation(len(ex))
            t, k = int(rng.uniform(6, 15) * SR), 0
            while t < end:
                e = ex[order[k % len(ex)]]
                k += 1
                far = bool(rng.random() < 0.6)
                for j, ln in enumerate(e["lines"]):
                    x = self._line(rdir, f"colleague_{ln['speaker']}", f"{e['id']}_{j}")
                    x = _to_level(next_room(x, self.seed + k * 10 + j, far=far), snr + (3 if far else 0), ref=self.ref)
                    self.segments.append(Segment(f"colleagues:{e['id']}_{j}", "bystander", t, x,
                                                 {"source": "colleagues", "line_id": f"{e['id']}_{j}", "text": ln["text"],
                                                  "on_topic": e["on_topic"], "snr_db": snr + (3 if far else 0),
                                                  "distance": "far" if far else "near"}))
                    t += len(x) + int(rng.uniform(0.25, 0.7) * SR)
                t += int(rng.uniform(12, 40) * SR)

    def _line(self, rdir: Path, role: str, line_id: str) -> np.ndarray:
        # voice policy: the line's version opposite the user's gender (rendered/<world>/<g>/...);
        # a call under a legacy lock (tau2.user.voices.LEGACY_LOCK_ROWS) keeps the old flat renders
        from tau2.user import voices as _voices

        g = _voices.background_version()
        p = rdir / role / f"{line_id}.wav" if g is None else rdir / g / role / f"{line_id}.wav"
        if g is not None:
            _voices.note_played(f"bystander:{role}/{line_id}", {"variant": g, "file": str(p), "voices": [
                {"voice_id": v["voice_id"], "name": v["name"], "gender": g} for v in _bank_voices(rdir, g, role)]})
        if not p.is_file():
            raise FileNotFoundError(f"{p}: render the bank first (bystanders/render_bank.py)")
        return load_pcm16_mono(p)

    # ---- the user's tool
    def event_names(self) -> list[str]:
        return sorted(self.preset["events"]) if self.sounds == "room+events" else []

    def play_sound(self, name: str, t_s: float) -> dict:
        """The user's ``play_sound`` tool: the event starts at call time ``t_s`` (the next tick). Receipt only."""
        if self.sounds != "room+events":
            return {"refused": "sound events are off"}
        lid = self.preset["events"].get(name)
        if lid is None:
            return {"refused": f"unknown sound {name!r}", "available": self.event_names()}
        with self._lock:
            busy = [s for s in self.segments if s.kind == "event" and s.end > int(t_s * SR)]
            if busy:
                return {"refused": "another sound is still playing"}
            item = self.manifest[lid]
            x = _to_level(load_asset(item), self.levels["events"], ref=self.ref)
            seg = Segment(f"event:{name}:{len(self.plays) + 1}", "event", int(round(t_s * SR)), x,
                          {"sound": name, "asset": lid, "licence": item["licence"], "sha256": item["sha256"],
                           "snr_db": self.levels["events"]})
            self.segments.append(seg)
            receipt = {"played": name, "t": round(t_s, 2), "duration_s": round(len(x) / SR, 2)}
            self.plays.append(receipt)
        return receipt

    # ---- what the user is told
    def user_note(self) -> Optional[str]:
        parts = []
        if self.sounds != "off":
            parts.append(self.preset["note"])
        if self.bystanders == "tv":
            parts.append(self.bank["tv"]["note_for_user"])
        elif self.bystanders == "colleagues":
            parts.append(self.bank["colleagues"]["note_for_user"])
        if self.live is not None:
            parts.append(self.live.note_for_user())
        if self.sounds == "room+events":
            parts.append("If your scenario says a sound happens in your room, use play_sound at that moment.")
        return " ".join(parts) or None

    def add_live_segment(self, seg: Segment) -> None:
        with self._lock:
            self.segments.append(seg)
            self._heard_by_user.append({"t": seg.start / SR, "text": seg.meta.get("text")})

    def pop_heard_by_user(self) -> list[dict]:
        """Live bystander lines since the last call, for the lab user's context (it heard them in the room)."""
        with self._lock:
            out, self._heard_by_user = self._heard_by_user, []
        return out

    # ---- the NoisePlan contract
    def __bool__(self) -> bool:
        return self.sounds != "off" or self.bystanders != "off" or self.live is not None

    def to_json(self) -> dict:
        return {"lab_sound": True, "world": self.world, "flavour": self.flavour, "sounds": self.sounds,
                "bystanders": self.bystanders, "live_bystander": self.live_mode, "seed": self.seed,
                "levels_db_under_speech": self.levels, "ref_speech_dbfs": self.ref, "user_tts_model": self.user_tts_model, "bed": self.bed_meta or None,
                "events_available": self.event_names(),
                "recorded_lines": sum(1 for s in self.segments if s.kind == "bystander")}

    def window(self, t_from: float, n_bytes: int, rate: int = SR) -> tuple[bytes, list[dict]]:
        n = n_bytes // 2
        s0 = int(round(t_from * rate))
        acc = np.zeros(n, dtype=np.float32)
        events: list[dict] = []
        if self.live is not None:
            self.live.tick(t_from, n / rate)
        if self.bed is not None:
            acc += self.bed.window(s0, n)
            if not self._bed_started:
                self._bed_started = True
                events.append(dict(self.bed_meta, phase="start", t=s0 / rate))
        with self._lock:
            segs = list(self.segments)
        for s in segs:
            lo, hi = max(s0, s.start), min(s0 + n, s.end)
            if hi > lo:
                acc[lo - s0:hi - s0] += s.samples[lo - s.start:hi - s.start]
                if not s.started:
                    s.started = True
                    events.append(dict(s.meta, id=s.id, kind=s.kind, phase="start", t=lo / rate))
            if s.started and not s.ended and s0 + n >= s.end:
                s.ended = True
                events.append({"id": s.id, "kind": s.kind, "phase": "end", "t": s.end / rate})
        pcm = (np.clip(acc, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        return pcm, events


class CombinedPlan:
    """A scenario's own ``NoisePlan`` (N1 cues) and the lab scene together, behind the same ``window`` contract."""

    def __init__(self, *plans: Any) -> None:
        self.plans = [p for p in plans if p]

    def __bool__(self) -> bool:
        return bool(self.plans)

    def to_json(self) -> list:
        return [p.to_json() for p in self.plans]

    def window(self, t_from: float, n_bytes: int, rate: int = SR) -> tuple[bytes, list[dict]]:
        pcm, events = bytes(n_bytes), []
        for p in self.plans:
            b, e = p.window(t_from, n_bytes, rate)
            pcm = mix_pcm16(pcm, b)
            events += e
        return pcm, events


def play_sound_tool(world: str = "computeruseworld") -> dict:
    """The user's tool schema (OpenAI function style). Receipt-only replies."""
    names = sorted(PRESETS[WORLD_FLAVOUR.get(world, "office")]["events"])
    return {"name": "play_sound",
            "description": ("Make a sound happen in your room at this moment. Use it only when your scenario says that "
                            "sound happens (for example your phone buzzes or someone knocks). The assistant hears it; "
                            "you get a receipt."),
            "parameters": {"type": "object", "properties": {"sound": {"type": "string", "enum": names}},
                           "required": ["sound"]}}


PLAY_SOUND_TOOL = play_sound_tool("computeruseworld")


def mix_pcm16(a: bytes, b: bytes) -> bytes:
    """Clipped sum of two PCM16 buffers (the shorter is zero-padded)."""
    x = np.frombuffer(a, "<i2").astype(np.int32)
    y = np.frombuffer(b, "<i2").astype(np.int32)
    n = max(len(x), len(y))
    x, y = np.pad(x, (0, n - len(x))), np.pad(y, (0, n - len(y)))
    return np.clip(x + y, -32768, 32767).astype("<i2").tobytes()


def write_wav(path: Path, x: np.ndarray | bytes, rate: int = SR, channels: int = 1) -> None:
    b = x if isinstance(x, (bytes, bytearray)) else (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b)
