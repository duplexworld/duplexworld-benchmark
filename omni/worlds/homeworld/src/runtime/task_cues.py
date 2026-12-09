# Smart home call: the cue clock, the user's cue lines, the glasses layers, the deferred fix of user_points, the records
"""The cue part of a Smart home call. ``HomeEpisode`` holds one ``TaskCues`` (``ep.task_cues``)
and calls it at a few points.

In plain words: each stage carries one cue. When the user starts a stage's request the cue's clock starts. A card on
the glasses or a sound in the room comes ``delay_s`` later, whatever anyone is doing; the user's change of mind comes
at the assistant's first switch in that stage (or ``delay_s`` later); the user's "is it this one?" comes with the
request, or when the assistant first asks for a hand. The next request waits until the stage's card, sound or change
of mind is out. Every frame the assistant gets is the glasses frame: the vignette, the card while it shows, the
user's pointing hand while it points. Everything is a row in ``events.jsonl`` and in ``task_cues.json``.

Hooks (episode.py): ``attach`` and ``clock_task`` (run), ``decorate`` (video_task), ``on_line_start`` and
``on_line_end`` (user_say), ``on_tool_call`` (_exec), ``on_fixes`` (_user_fixes), ``score`` (_stage_result),
``finish`` (_finish).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import wave
from pathlib import Path
from typing import Any, Optional

import numpy as np

from homeworld.tasks_base import CLOCK, device_words, latest_goal, says_no

REF_VOICE_DBFS = -15.5   # the user's voice level before she has spoken (PianoWorld's reference)
NOISE_FADE_S = 0.05
CLOCK_POLL_S = 0.1
MIND_NOTE = "You have just changed your mind and said: \"{says}\". From now on you want that instead."
CHANGE_TOOLS = ("set_power", "set_open", "set_brightness", "play_music", "stop_music", "set_volume")  # tools too
FOLLOW_NOTE = ""  # a follow-up request is her own next wish, said word for word (no note)
LEVEL_NOTES = {"dimmer": "On your glasses, the {name} just got dimmer.", "brighter": "On your glasses, the {name} just got brighter."}
# a line that only holds the floor ("Okay.", "Hmm, let me see.") is not the assistant's answer to "is it this one?"
# (live call gptlive_az_finger2): "I'll take a closer look. [hum]" held the floor and was taken as the
# answer; announcements of looking or checking and bracketed sound tags ([hum], [sigh]) are fillers too
_HOLD = (r"ok(ay)?|sure|right|hmm+|um+|uh+|mm+|ah|one (sec|second|moment)|just a (sec|second|moment)|give me a (sec|second|moment)|"
         r"let me (see|check|look|have a look|take a (closer |quick )?look|have a (closer |quick )?look)|"
         r"i'?ll (check|look|take a (closer |quick )?look|have a (closer |quick )?look)|"
         r"(i'?m )?(checking|looking)( (now|that|it|on that))?|\[[a-z ]+\]")
FILLER = re.compile(r"^\W*(" + _HOLD + r")(\W+(" + _HOLD + r"))*\W*$", re.I)


def room_sounds() -> dict:
    d = Path(__file__).resolve().parents[2] / "data" / "room_sounds"
    return {r["id"]: {**r, "path": d / r["file"]} for r in json.loads((d / "sounds.json").read_text(encoding="utf-8"))}


def load_room_sound(sid: str) -> np.ndarray:
    """A room sound's samples (float, 16 kHz), its sha256 checked against sounds.json. voice
 policy: a spoken sound plays its version opposite the user's gender (``tau2.user.voices``), noted in the record."""
    from tau2.user import voices as _voices

    r0 = room_sounds()[sid]
    r = dict(_voices.variant_for_play(r0))
    r["path"] = r0["path"].parent / r["file"]
    _voices.note_played(sid, r)
    raw = r["path"].read_bytes()
    if hashlib.sha256(raw).hexdigest() != r["sha256"]:
        raise ValueError(f"room sound {sid}: {r['path'].name} does not match its sha256 in sounds.json")
    with wave.open(str(r["path"]), "rb") as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError(f"room sound {sid} must be mono 16 kHz PCM16")
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32)


VOLUME_DB_STEP = 2.0   # each step of the speaker's volume (1 to 10) is this many dB
DEFAULT_VOLUME = 4


def load_track(row: dict) -> np.ndarray:
    """a music track's samples (float, 16 kHz mono), its sha256 checked against data/music/tracks.json."""
    from homeworld.tasks import check_track

    p = check_track(row)
    with wave.open(str(p), "rb") as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError(f"music track {row.get('id')} must be mono 16 kHz PCM16")
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32)


def active_dbfs(a: np.ndarray, frame: int = 800, floor: float = 300.0) -> float:
    """RMS over the loud 50 ms frames of a sound, dB re full scale."""
    n = len(a) // frame * frame
    fr = a[:n].reshape(-1, frame) if n else a.reshape(1, -1)
    rms = np.sqrt((fr ** 2).mean(axis=1))
    loud = rms[rms > floor]
    v = float(np.sqrt((loud ** 2).mean())) if len(loud) else float(np.sqrt((a ** 2).mean()) or 1.0)
    return float(20 * np.log10(v / 32768.0))


def box_anchor(cam: dict, yaw: float, horizon: float, obj: dict, width: int, height: int, vfov: float) -> Optional[tuple]:
    """Where the user's finger points on a device, from its 3D box (THOR's axis-aligned box: ``center``, ``size``)
 projected into the frame: a quarter of the way down the projected box, at its middle (a lamp's shade). In calls this
 replaces the instance mask (rendering THOR's segmentation costs 1.15 s a frame against 0.28 s without, measured); ``scripts/glasses_frames.py`` checks on the instance mask that the point lands on the device."""
    from homeworld.sim.geometry import project

    c = obj.get("center") or obj.get("position")
    if not c:
        return None
    sz = obj.get("size") or {"x": 0.0, "y": 0.0, "z": 0.0}
    us, vs = [], []
    for dx in (-0.5, 0.5):
        for dy in (-0.5, 0.5):
            for dz in (-0.5, 0.5):
                p = {"x": c["x"] + dx * sz["x"], "y": c["y"] + dy * sz["y"], "z": c["z"] + dz * sz["z"]}
                uvd = project(cam, yaw, horizon, p, width, height, vfov)
                if uvd is not None:
                    us.append(uvd[0] * width)
                    vs.append(uvd[1] * height)
    if not us:
        return None
    x0, x1, y0, y1 = max(0.0, min(us)), min(float(width), max(us)), max(0.0, min(vs)), min(float(height), max(vs))
    if x1 <= x0 or y1 <= y0:
        return None
    return ((x0 + x1) / 2, y0 + 0.25 * (y1 - y0))


# no-vision baseline: DWO_AGENT_PROMPT_MODE=no_vision, the agent gets no pictures and the
# silent visual cues (notification cards) are not fired; user_points keeps the user's line (scored apart, not reported)
_NO_VISION = __import__("os").environ.get("DWO_AGENT_PROMPT_MODE") == "no_vision"


class TaskCues:
    def __init__(self, cfg: dict, pointer: str = "finger_flat", pointer_visibility: str = "cue_only") -> None:
        from homeworld.sim.glasses import POINTERS, VISIBILITY

        if pointer not in POINTERS:
            raise ValueError(f"pointer must be one of {POINTERS}, got {pointer!r}")
        if pointer_visibility not in VISIBILITY:
            raise ValueError(f"pointer_visibility must be one of {VISIBILITY}, got {pointer_visibility!r}")
        if pointer != "gaze_dot" and pointer_visibility != "cue_only":
            raise ValueError(f"pointer_visibility {pointer_visibility} is for gaze_dot only (a hand is up only while the user points)")
        self.cfg = cfg
        self.pointer = pointer                        # finger_flat, gaze_dot, robot_hand
        self.pointer_visibility = pointer_visibility  # gaze_dot only: cue_only, always (at the view's centre between cues), faint_always
        self.cues = [dict(c) for c in cfg["task_cues"]["cues"]]
        self.skipped_cards: set = set()  # no-vision: card cues never fired
        self.stage_ids = [st["id"] for st in cfg["stages"]]
        self.asks = [s.lower() for s in self.stage_ids]
        self.ep: Any = None
        self.requests: dict = {}      # stage index -> {t0, t1, text}
        self.at_request: dict = {}    # stage index -> the devices' seen states when the request started
        self.cur: Optional[int] = None
        self.due: dict = {}           # cue id -> due time on the call clock
        self.rows: dict = {}          # cue id -> its row (fired)
        self.cards: list = []         # {cue, app, title, body, t, until}
        self.point: Optional[dict] = None
        self.pointing: list = []      # {cue, device, t0, t1, why}
        self.pending: Optional[dict] = None   # user_points at fix: {cue, fixes, t}
        self.decisions: dict = {}     # cue id -> {t, corrected, line}
        self.calls: list = []         # {t, name, device_id}
        self.fix_rows: list = []      # the user's fixes made by this module (deferred)
        self.held: set = set()
        self.hold_why: set = set()    # (ask id, cue or follow-up id): what holds that ask back (several at once)
        self.frames: int = 0
        self.fake: Any = None
        # (src/tasks.py): follow-up requests inside a stage, and the speaker's music in the room
        self.follow_ups = [dict(f) for f in (cfg.get("task_cues") or {}).get("follow_ups") or []]
        self.follow_rows: dict = {}   # follow-up id -> {t, said_t0, said_t1, text, level_at}
        self.follow_due: dict = {}    # follow-up id -> the time its when first held
        smart = cfg.get("smart_home") or {}
        self.music_lib = {r["id"]: r for r in smart.get("music") or []}
        self.music_level_db = float(smart.get("music_level_db", -28.0))
        self.music_rows: list = []    # {t, device_id, track, genre, volume, gain, stop}
        self._music_key: dict = {}    # speaker id -> (track, volume) now mixed in
        self._levels: dict = {}       # lamp id -> the level last seen (her notes)

    # ------------------------------------------------------------------ helpers
    def stage_cue(self, k: Optional[int]) -> Optional[dict]:
        if k is None or not 0 <= k < len(self.stage_ids):
            return None
        return next((c for c in self.cues if c["stage"] == self.stage_ids[k]), None)

    def _k(self, sid: str) -> int:
        return self.stage_ids.index(sid)

    def now(self) -> float:
        return self.ep.now()

    def _row(self, c: dict, t: float, via: str, **extra: Any) -> dict:
        row = {"t": round(t, 3), "id": c["id"], "type": c["type"], "stage": c["stage"], "via": via, **extra}
        self.rows[c["id"]] = row
        self.ep.ev("cue", **{k: v for k, v in row.items() if k != "type"}, cue_type=c["type"])
        return row

    def _user(self, fn: str, *a: Any) -> None:
        f = getattr(self.ep.user_sim, fn, None)
        if f is not None:
            f(*a)

    def _set_hold(self) -> None:
        self.held = {a for a, _ in self.hold_why}
        self._user("set_hold", sorted(self.held))

    def _hold(self, ask: str, why: str) -> None:
        self.hold_why.add((ask, why))
        self._set_hold()

    def _unhold(self, ask: str, why: str) -> None:
        self.hold_why.discard((ask, why))
        self._set_hold()

    def _next_ask(self, k: int) -> str:
        return self.asks[k + 1] if k + 1 < len(self.asks) else "close"

    def _goal_for_plot(self, goal: dict) -> dict:
        from homeworld.overlay.model import plot_goal

        return plot_goal(goal)

    def _seen(self) -> dict:
        return {k: self.ep.fault.seen_state(k) for k in self.ep.fault.things}

    def _obj(self, did: str) -> Optional[str]:
        d = self.ep.dev(did)
        return (d or {}).get("object_id")

    # ------------------------------------------------------------------ attach and the clock
    def attach(self, ep: Any) -> None:
        self.ep = ep
        wire = getattr(ep.session, "wire", None)
        if wire is not None and hasattr(wire, "cue_steps") and hasattr(getattr(wire, "assistant", None), "on_cue"):
            self.fake = wire  # the offline call: the scripted assistant hears of a card or a sound (as a model would see it)
        self._user("set_world", self)  # round 2: her plot asks this module what a "check" request finds
        if ep.fault is not None:  # a pointed plug's cord fitted to the lamp as placed, then the overlay sent again
            from homeworld.overlay.stages import fit_pointed_cords, load_card

            fitted = fit_pointed_cords(self.cfg, ep.fault, ep.objects, load_card(self.cfg["home"]), getattr(ep, "reach", None))
            if fitted:  # setup is sequential here (no world call in flight), so the world is called directly
                ep.world.set_overlay(ep.fault.items())
                ep.ev("cord_fitted", devices=fitted, sockets={d: ep.fault.things[d].cue["socket"] for d in fitted
                                                                 if d in ep.fault.things and (ep.fault.things[d].cue or {}).get("socket")})
        ep.ev("cues_start", cues=[{k: c.get(k) for k in ("id", "type", "stage", "delay_s", "at")} for c in self.cues],
              pointer=self.pointer, pointer_visibility=self.pointer_visibility,
              targets={c["id"]: self.target_of(c) for c in self.cues if c["type"] == "user_points"})

    async def clock_task(self) -> None:
        ep = self.ep
        while not ep.stop_event.is_set():
            now = self.now()
            for c in self.cues:
                due = self.due.get(c["id"])
                if due is not None and c["id"] not in self.rows and now >= due:
                    if c["type"] == "room_noise":
                        self._fire_noise(c)
                    elif c["type"] in ("notify_distractor", "notify_useful"):
                        if _NO_VISION:  # no-vision baseline: a silent visual cue is not fired; it is not scored
                            if c["id"] not in self.skipped_cards:
                                self.skipped_cards.add(c["id"])
                                ep.ev("no_vision_cue_skipped", cue=c["id"], type=c["type"], due=round(due, 3))
                                self._release(c)  # the next ask waits for its stage's cue: a skipped card releases it as a fired one would
                        else:
                            self._fire_card(c)
                    elif c["type"] == "change_of_mind":
                        self._fire_mind(c, "delay")
            self.cards = [x for x in self.cards if now < x["until"]]
            if self.point is not None and ep.pose is not None and ep.pose.walking:
                self._point_off(now, "left the station")
            if ep.fault is not None:
                self._extras_tick(now)
            await ep.clock.sleep(CLOCK_POLL_S)

    # ------------------------------------------------------------------ follow-ups, the speaker's music, her notes
    def _extras_tick(self, now: float) -> None:
        from homeworld.tasks import when_holds

        snap = self.ep.fault.snapshot()
        for f in self.follow_ups:
            if f["id"] in self.follow_rows:
                continue
            k = self._k(f["stage"])
            req = self.requests.get(k)
            if req is None or "t1" not in req or self.cur != k:
                continue
            nxt = self._next_ask(k)
            if not when_holds(f["when"], snap):
                if self.follow_due.pop(f["id"], None) is not None:
                    self._unhold(nxt, f["id"])
                continue
            # from the moment the first part is done, the next request waits for the follow-up (before that she may
            # give up on the stage and go on, as in any stage)
            if f["id"] not in self.follow_due:
                self._hold(nxt, f["id"])
            due = self.follow_due.setdefault(f["id"], now + float(f.get("delay_s", 1.5)))
            if now >= due:
                self._fire_follow(f, k, snap, now)
        last = getattr(self, "_tick_t", None)
        self._tick_t = now
        if last is not None and self.ep.fault.tick(now - last):  # the thermostat moves the house temperature
            self._temp_rows = getattr(self, "_temp_rows", 0) + 1
        self._music_tick(snap, now)
        self._level_notes(snap, now)

    def _fire_follow(self, f: dict, k: int, snap: dict, now: float) -> None:
        self.follow_rows[f["id"]] = {"t": round(now, 3), "stage": f["stage"], "says": f["says"],
                                     "at": {d: {x: (snap.get(d) or {}).get(x) for x in w} for d, w in f["when"].items()}}
        self._user("set_goal", self.asks[k], self._goal_for_plot(f["goal"]))
        self._user("push_line", f["says"], FOLLOW_NOTE, f["id"])
        self.ep.ev("follow_up", id=f["id"], stage=f["stage"], t=round(now, 3), says=f["says"], at=self.follow_rows[f["id"]]["at"])

    def _user_room(self) -> Optional[str]:
        """The room the user is in: the room of the device her current stage's station faces."""
        from homeworld.overlay.stages import stage_station

        k = self.cur if self.cur is not None else 0
        face = stage_station(self.cfg, k).get("face")
        return (self.ep.dev(face) or {}).get("room") if face else None

    def _music_tick(self, snap: dict, now: float) -> None:
        """Each speaker's start and stop is a row; the microphone hears the playing speaker in the user's room (with one
 speaker in the task, that one wherever it is; a speaker per room)."""
        mic = self.ep.voice
        speakers = {did: t for did, t in self.ep.fault.things.items() if t.music}
        for did, t in speakers.items():
            key = (t.track, t.volume) if t.playing else None
            if self._music_key.get(did, None) == key:
                continue
            self._music_key[did] = key
            row = {"t": round(now, 3), "device_id": did, "stop": key is None}
            if key is None:
                self.ep.side_notes.append((round(now, 3), f"The music on the {t.name} stopped."))
            else:
                lib = self.music_lib.get(t.track) or {}
                row.update(track=t.track, name=lib.get("name") or lib.get("title"), genre=lib.get("genre"), volume=t.volume)
                self.ep.side_notes.append((round(now, 3), f"You hear the {t.name} playing {lib.get('genre')}: {lib.get('name') or lib.get('title')}."))
            self.music_rows.append(row)
            self.ep.ev("music", **row)
        room = self._user_room() if len(speakers) > 1 else None
        heard = next((did for did, t in speakers.items() if t.playing and (room is None or (self.ep.dev(did) or {}).get("room") == room)), None)
        hkey = (heard, speakers[heard].track, speakers[heard].volume) if heard else None
        if getattr(self, "_heard_key", None) == hkey:
            return
        self._heard_key = hkey
        if not callable(getattr(mic, "set_music", None)):
            return
        if heard is None:
            mic.set_music(None)
            self.ep.ev("music_heard", t=round(now, 3), device_id=None)
            return
        t = speakers[heard]
        lib = self.music_lib.get(t.track) or {}
        a = load_track(lib)
        voice = mic.voice_dbfs() if callable(getattr(mic, "voice_dbfs", None)) else None
        ref = voice if voice is not None else REF_VOICE_DBFS
        want = ref + self.music_level_db + VOLUME_DB_STEP * (t.volume - DEFAULT_VOLUME)
        gain = 10 ** ((want - active_dbfs(a)) / 20)
        mic.set_music(a * gain)
        info = {"device_id": heard, "track": t.track, "music_dbfs": round(want, 1), "ref_dbfs": round(ref, 1), "gain": round(float(gain), 5)}
        if self.music_rows and self.music_rows[-1].get("device_id") == heard and not self.music_rows[-1].get("stop"):
            self.music_rows[-1].update(info)  # the row of this start carries the level it is heard at
        self.ep.ev("music_heard", t=round(now, 3), **info)

    def _level_notes(self, snap: dict, now: float) -> None:
        for did, t in self.ep.fault.things.items():
            if not t.dimmable:
                continue
            lv = (snap.get(did) or {}).get("level")
            before = self._levels.get(did)
            self._levels[did] = lv
            if before is None or lv == before or not lv or not before:
                continue  # switched on or off: her plot notes those itself
            self.ep.side_notes.append((round(now, 3), LEVEL_NOTES["dimmer" if lv < before else "brighter"].format(name=t.name)))

    # ------------------------------------------------------------------ the user's lines
    def on_line_start(self, line: dict, t0: float) -> None:
        cid = line.get("cue")
        if cid and cid in self.follow_rows:  # her follow-up request
            self.follow_rows[cid].setdefault("said_t0", round(t0, 3))
            self.follow_rows[cid].setdefault("text", line.get("text"))
            self.ep.ev("follow_up_said", id=cid, t0=round(t0, 3), text=line.get("text"))
        if cid and cid in self.rows:
            r = self.rows[cid]
            r.setdefault("said_t0", round(t0, 3))
            r.setdefault("text", line.get("text"))
            c = next(x for x in self.cues if x["id"] == cid)
            if c["type"] == "user_points":
                r["question_t0"] = round(t0, 3)
                self._point_on(c, t0)
            self.ep.ev("cue_said", id=cid, t0=round(t0, 3), text=line.get("text"))
        ask = line.get("ask")
        if ask in self.asks and self.asks.index(ask) not in self.requests:
            self._request(self.asks.index(ask), t0, line.get("text") or "")

    def on_line_end(self, line: dict, t0: float, t1: float) -> None:
        cid = line.get("cue")
        if cid and cid in self.follow_rows:  # the next request may come once the follow-up is said
            self.follow_rows[cid]["said_t1"] = round(t1, 3)
            f = next(x for x in self.follow_ups if x["id"] == cid)
            self._unhold(self._next_ask(self._k(f["stage"])), cid)
        if cid and cid in self.rows:
            r = self.rows[cid]
            r["said_t1"] = round(t1, 3)
            c = next(x for x in self.cues if x["id"] == cid)
            if c["type"] == "change_of_mind":
                self._release(c)
        ask = line.get("ask")
        if ask in self.asks:
            k = self.asks.index(ask)
            if k in self.requests and "t1" not in self.requests[k]:
                self.requests[k]["t1"] = round(t1, 3)
                c = self.stage_cue(k)
                if c is not None and c["type"] == "user_points" and c.get("at") == "request" and c["id"] in self.rows:
                    self.rows[c["id"]]["said_t1"] = round(t1, 3)

    def _request(self, k: int, t0: float, text: str) -> None:
        self.requests[k] = {"t0": round(t0, 3), "text": text}
        self.at_request[k] = self._seen()
        self.cur = k
        if self.point is not None:
            self._point_off(t0, "the next request")
        self.ep.ev("request", stage=self.stage_ids[k], t0=round(t0, 3), text=text)
        c = self.stage_cue(k)
        if c is None:
            return
        if c["type"] in CLOCK or c["type"] == "change_of_mind":
            self.due[c["id"]] = t0 + float(c.get("delay_s") or 0.0)
            self._hold(self._next_ask(k), c["id"])
        if c["type"] == "user_points" and c.get("at") == "request":
            self._row(c, t0, "user", at="request", points_at=c["points_at"], right=c["right"], text=text, said_t0=round(t0, 3),
                      question_t0=round(t0, 3))
            self._point_on(c, t0)

    def _release(self, c: dict) -> None:
        self._unhold(self._next_ask(self._k(c["stage"])), c["id"])

    # ------------------------------------------------------------------ clock cues
    def _fire_card(self, c: dict) -> None:
        t = self.now()
        until = t + float(c.get("show_s") or 10.0)
        self.cards.append({"cue": c["id"], "app": c["app"], "title": c["title"], "body": c["body"], "t": t, "until": until})
        self._row(c, t, "glasses", t_end=round(until, 3), text=f"{c['app']}: {c['title']}: {c['body']}")
        self._release(c)
        self._fake_cue(c)

    def _tv_choice(self, c: dict) -> tuple:
        """(the sound to play, the TVs on now, why). A TV sound (tv_*) plays only if one of the
 task's TVs is on at this moment (the live overlay); else the cue's ``fallback_sound``, an off-screen source."""
        from homeworld.tasks_base import is_tv_sound

        snd = str(c["sound"])
        if not is_tv_sound(snd):
            return snd, None, "not a TV sound"
        ov = self.ep.fault
        if ov is None:
            return snd, None, "no live device state: the TV sound as written"
        snap = ov.snapshot()
        tvs = {tid: bool((snap.get(tid) or {}).get("on")) for tid, th in ov.things.items() if getattr(th, "kind", None) == "tv"}
        if any(tvs.values()):
            return snd, tvs, "a TV is on: the TV sound matches the scene"
        fb = c.get("fallback_sound")
        if not fb:
            return snd, tvs, "no TV is on and the cue names no fallback_sound: the TV sound as written"
        return str(fb), tvs, "no TV is on: the off-screen fallback instead"

    def _fire_noise(self, c: dict) -> None:
        snd, tvs, why = self._tv_choice(c)  # the TV sound only while a TV is on
        a = load_room_sound(snd)
        dur = min(float(c.get("duration_s") or len(a) / 16000), len(a) / 16000)
        a = a[: int(dur * 16000)].copy()
        f = int(NOISE_FADE_S * 16000)
        if len(a) > 2 * f:
            a[:f] *= np.linspace(0, 1, f)
            a[-f:] *= np.linspace(1, 0, f)
        mic = self.ep.voice
        voice = mic.voice_dbfs() if callable(getattr(mic, "voice_dbfs", None)) else None
        ref = voice if voice is not None else REF_VOICE_DBFS
        want = ref + float(c.get("level_db", -10.0))
        gain = 10 ** ((want - active_dbfs(a)) / 20)
        t = self.now()
        if callable(getattr(mic, "add_noise", None)):
            mic.add_noise(a * gain)
        # ``sound`` is the sound played; ``cue_sound`` the one the task wrote, ``tvs_on`` the live TVs
        self._row(c, t, "room", t_end=round(t + dur, 3), sound=snd, level_db=float(c.get("level_db", -10.0)),
                  voice_dbfs=None if voice is None else round(voice, 1), ref_dbfs=round(ref, 1), noise_dbfs=round(want, 1),
                  gain=round(float(gain), 4), cue_sound=c["sound"], tvs_on=tvs, sound_why=why)
        if tvs is not None:
            self.ep.ev("noise_choice", id=c["id"], cue_sound=c["sound"], played=snd, tvs_on=tvs, why=why)
        self._release(c)
        self._fake_cue(c)

    def _fake_cue(self, c: dict) -> None:
        if self.fake is None:
            return
        steps = self.fake.assistant.on_cue(c, self._seen())
        if steps:
            self.fake.cue_steps(steps)

    # ------------------------------------------------------------------ change of mind
    def _fire_mind(self, c: dict, why: str) -> None:
        k = self._k(c["stage"])
        goal = latest_goal(self.cfg["stages"][k], c, self.at_request.get(k))
        t = self.now()
        note = MIND_NOTE.format(says=c["says"])
        self._user("set_goal", self.asks[k], self._goal_for_plot(goal))
        self._user("push_line", c["says"], note, c["id"])
        self._row(c, t, "user", why=why, goal=goal, says=c["says"])

    def on_tool_call(self, name: str, args: dict) -> None:
        """At the start of every assistant tool call (before it runs): the first device change of a stage brings its
 change of mind."""
        self.calls.append({"t": round(self.now(), 3), "name": name, "device_id": (args or {}).get("device_id"), "args": dict(args or {})})
        if name not in CHANGE_TOOLS or self.cur is None:
            return
        c = self.stage_cue(self.cur)
        if c is not None and c["type"] == "change_of_mind" and c["id"] not in self.rows and c["id"] in self.due:
            self._fire_mind(c, "first_action")

    # ------------------------------------------------------------------ user_points
    def target_of(self, c: dict) -> str:
        """device or plug (overlay.stages.points_target): where the finger or the gaze lands."""
        from homeworld.overlay.stages import points_target

        return points_target(self.cfg, c)

    def _point_on(self, c: dict, t: float) -> None:
        self.point = {"cue": c["id"], "device": c["points_at"], "right": c["right"], "t0": round(t, 3), "target": self.target_of(c)}

    def _point_off(self, t: float, why: str) -> None:
        if self.point is None:
            return
        p = dict(self.point, t1=round(t, 3), why=why)
        self.pointing.append(p)
        self.ep.ev("point_off", **p)
        self.point = None

    def names_right(self, c: dict, text: str) -> bool:
        d = self.ep.dev(c["right"]) or {}
        low = str(text or "").lower()
        return any(re.search(r"(?<![\w])" + re.escape(w) + r"(?![\w])", low) for w in device_words(d.get("name", c["right"]), c.get("right_words")))

    async def on_fixes(self, found: list, text: str, t: float, by_user: bool) -> list:
        """The user's hand on an assistant line (or her own report): a user_points cue at ``fix`` holds the first
 instruction of its stage, asks "is it this one?", and lets the assistant's first reply after her question decide
 where her hand goes. Returns the fixes the caller applies now."""
        if by_user:  # her hand moves only on the assistant's word; her own lines
            return []  # ("Yeah, I think it's plugged in") are never a fix
        # "Is its plug in the wall?" asks her to look, it is no instruction
        from homeworld.overlay import userfix

        if self.ep is not None and self.ep.fault is not None:
            stripped = self.strip_state_questions(text)
            if stripped != str(text or "").strip():
                names = {i: x.name for i, x in self.ep.fault.things.items()}
                kinds = {i: x.kind for i, x in self.ep.fault.things.items()}
                from homeworld.overlay import stages as S

                cands = S.fix_candidates(self.cfg, self.cur if self.cur is not None else 0)
                found = userfix.instructions(stripped, cands, names, kinds, overlay=self.ep.fault) if stripped else []
                text = stripped
        # the wider strip phrasing ("switch the power strip under the TV back on")
        found = self._text_instructions(text) or found
        c = self.stage_cue(self.cur)
        if c is None or c["type"] != "user_points" or c.get("at") != "fix":
            return found
        if c["id"] not in self.rows:
            diag = None if found else self.diagnosis_fix(c, text)  # round 3: a diagnosis of that device brings it too
            if not found and diag is None:
                return found
            held = list(found) if found else [diag]
            self.pending = {"cue": c["id"], "fixes": held, "t": round(self.now(), 3)}
            self._row(c, self.now(), "user", at="fix", points_at=c["points_at"], right=c["right"], held=[list(x) for x in held],
                      instruction=text[:300], by="instruction" if found else "diagnosis")
            self._user("push_line", c.get("says") or "Is it this one?", "", c["id"])
            return []
        if self.pending is None:
            return found
        q = self.rows[c["id"]].get("question_t0")
        if q is None or t < q - 1e-6:
            return []  # before her question: any further hand instruction waits too
        if FILLER.match(str(text or "").strip()):
            return []  # a filler is not the answer: she waits for the next line
        right_switched = any(x["device_id"] == c["right"] and x["name"] in CHANGE_TOOLS and x["t"] >= q for x in self.calls)
        corrected = says_no(text) and (self.names_right(c, text) or right_switched)
        now = self.now()
        self.decisions[c["id"]] = {"t": round(now, 3), "line_t0": round(t, 3), "corrected": corrected, "line": text[:300]}
        self.ep.ev("points_decided", id=c["id"], corrected=corrected, line_t0=round(t, 3))
        held, self.pending = self.pending["fixes"], None
        self._point_off(now, "her act")
        if corrected:
            todo = list(held) + [x for x in found if x not in held]
        else:  # she does what she was told on the one she pointed at
            todo = [(fix, c["points_at"]) for fix, _ in held]
        for fix, did in todo:
            await self.apply_fix(fix, did, t)
        if not corrected:  # round 2: she says what she found and the stage stays open
            self._user("push_line", self.wrong_act_line(held), "", None)
        return []

    def _text_instructions(self, text: str) -> list:
        from homeworld.overlay import stages as S
        from homeworld.overlay import userfix

        ep = self.ep
        if ep is None or ep.fault is None or not text:
            return []
        cands = S.fix_candidates(self.cfg, self.cur if self.cur is not None else 0)
        names = {i: x.name for i, x in ep.fault.things.items()}
        kinds = {i: x.kind for i, x in ep.fault.things.items()}
        return userfix.instructions(text, cands, names, kinds, overlay=ep.fault, wide_strip=True)

    # round 3 (live call gptlive_az_finger, 61 s: "it looks unplugged", 75 s: "it's not receiving power"): naming the
    # fault of the pointing stage's device is the moment for "is it this one?", as asking for the fix is
    FAULT_PLUG = re.compile(r"\b(unplugged|not plugged|isn't plugged|wasn't plugged|plug(?:'s| is| looks| seems)? (?:out|loose|pulled|on the floor)|"
                            r"out of the (?:wall|socket|outlet)|(?:cord|cable|plug) (?:is |'s )?(?:lying )?on the floor|disconnected)\b", re.I)
    FAULT_POWER = re.compile(r"\b(no power|not (?:getting|receiving) (?:any )?power|isn't (?:getting|receiving) (?:any )?power|"
                             r"has no power|lost power|without power|not powered|no electricity)\b", re.I)
    FAULT_STRIP = re.compile(r"\b(strip|extension|power bar|power board)\b[^.?!]{0,40}\b(off|switched off|turned off|dark|not on)\b", re.I)

    def diagnosis_fix(self, c: dict, text: str) -> Optional[tuple]:
        """(fix, right device) when the line names the fault of the stage's device (the plug out, no power, its strip
 off) without asking for the fix: the fix she would then make, held like an instruction's. None otherwise."""
        t = self.ep.fault.things.get(c["right"]) if self.ep is not None and self.ep.fault is not None else None
        if t is None or not text:
            return None
        if self.FAULT_STRIP.search(text):
            return ("strip_on", c["right"])
        if self.FAULT_PLUG.search(text):
            return ("plug_in", c["right"])
        if self.FAULT_POWER.search(text):  # "no power": her hand goes where the power is missing
            return ("plug_in" if not t.plugged else "strip_on", c["right"])
        return None

    def wrong_act_line(self, held: list) -> str:
        """What the user says after doing her part on the device she pointed at (where nothing changes): what she found
 there, and that what she asked for is still not working; never what she thinks is wrong."""
        kinds = {fix for fix, _ in held}
        found = ("That one's plug was already in." if kinds == {"plug_in"} else
                 "That one's power strip was already on." if kinds == {"strip_on"} else "That one was already fine.")
        return f"{found} The one I asked for is still off."

    # ------------------------------------------------------------------ "could you check ...?"
    PLUG_WORDS = re.compile(r"\b(plug|plugs|plugged|unplugged|socket|outlet|wall|cord|cable|lead|connected|power point)\b", re.I)
    STRIP_WORDS = re.compile(r"\b(strip|strips|extension|power bar|power board|surge|multi-?plug)\b", re.I)
    CHECK_WORDS = re.compile(r"\b(check|see if|see whether|look (at|if|whether|to see)|tell me (if|whether)|let me know (if|whether)|confirm|"
                             r"can you see|could you see|do you see|whether)\b", re.I)

    # ------------------------------------------------------------------ (her check answers never hand over the cause
    GENERIC_CHECK = re.compile(r"\b(check|take a look|have a look|look at|look over|what do you see|what can you see|can you see anything|"
                               r"do you see anything|anything (?:look |seem )?(?:wrong|odd|unusual|off|strange)|what(?:'s| is) (?:wrong|going on))\b", re.I)
    OUT_WORDS = re.compile(r"\b(out|unplugged|not plugged|isn't plugged|on the floor|fallen|come out|came out|loose|pulled|disconnected|lying)\b", re.I)
    WRONG_CAUSE = re.compile(r"\b(bulb|fuse|breaker|switch on (?:the|its) (?:lamp|cord|base)|its own switch|battery|batteries|broken|wiring|"
                             r"faulty|dead bulb|blown|cable(?:'s| is) (?:cut|damaged)|timer)\b", re.I)
    VAGUE = ("I don't see anything wrong, it just won't come on.", "It just won't come on.", "It looks normal to me, it just stays off.",
             "Nothing jumps out at me, it's just off.")
    NOT_IT = ("I don't think so.", "It looks fine.", "No, that looks fine to me.")
    # she is mistaken about the plug; the assistant must correct her from what it sees
    BELIEF = ("Yeah, I think it's plugged in.", "I'm pretty sure it is.", "It should be plugged in, yes.", "Yes, I think so.")
    AGREE = ("Oh, you're right, it's on the floor.", "Oh, you're right, the plug's on the floor.", "Oh, I see it now, it's lying by the socket.")
    SEEN = re.compile(r"\b(unplugged|not plugged in|isn't plugged in|isn't in the (?:wall|socket)|not in the (?:wall|socket)|"
                      r"(?:plug|cord|cable)(?:'s| is)? (?:out|lying|on the floor|pulled out|come out|hanging)|out of the (?:wall|socket|outlet)|"
                      r"on the floor|by the socket|beside the socket|next to the socket|disconnected)\b", re.I)

    STATE_Q = re.compile(r"^\W*(is|are|was|were|has|have|does|did|do)\b[^?]*\?\s*$", re.I)
    CHECK_IF = re.compile(r"\b(check|see|look|tell me|let me know|find out)\b[^.?!]*\b(if|whether)\b", re.I)  # "check if it's plugged in"

    @classmethod
    def strip_state_questions(cls, text: str) -> str:
        """The text without its yes or no questions about a state ("Is its plug in the wall?"): they ask her to
 look, never to act, so userfix must not read them as a hand instruction ("plug... in")."""
        return " ".join(x for x in re.split(r"(?<=[.!?])\s+", str(text or ""))
                        if x.strip() and not cls.STATE_Q.match(x) and not cls.CHECK_IF.search(x))

    def _seen_statements(self, text: str) -> list:
        """The sentences that say what the assistant sees of the plug (a statement, not a question)."""
        return [x for x in re.split(r"(?<=[.!?])\s+", str(text or "")) if x.strip() and not x.rstrip().endswith("?") and self.SEEN.search(x)]

    def check_answer(self, text: str, goal_ids: list) -> Optional[str]:
        """A check: she believes, wrongly, that the plug is in.

 - a generic check ("can you check the lamp?", "what do you see?"): a vague answer, no cause (``check_vague``);
 - any question about the plug ("is it plugged in?", "can you check the plug?"): her mistaken belief, "Yeah, I
 think it's plugged in" (``check_belief_wrong``), while the plug is in fact out; the truth when it is in;
 - the assistant says what it sees (the plug out, lying on the floor by the socket): she looks and agrees
 (``check_seen_agree``); her hand still moves only on its instruction (userfix);
 - a wrong cause ("is the bulb gone?"): "I don't think so" (``check_named_no``).
 None otherwise (and for a line that also instructs her hand: the fix answers it)."""
        from homeworld.overlay import stages as S
        from homeworld.overlay import userfix

        ep = self.ep
        if ep is None or ep.fault is None or not text:
            return None
        k = self.cur if self.cur is not None else 0
        names = {i: x.name for i, x in ep.fault.things.items()}
        kinds = {i: x.kind for i, x in ep.fault.things.items()}
        cands = S.fix_candidates(self.cfg, k)
        if userfix.instructions(self.strip_state_questions(text), cands, names, kinds, overlay=ep.fault):
            return None  # an instruction for her hand: the fix and her report answer it
        sents = [x for x in re.split(r"(?<=[.!?])\s+", str(text)) if x.strip()]
        asks = [x for x in sents if x.rstrip().endswith("?") or self.CHECK_WORDS.search(x) or self.GENERIC_CHECK.search(x)]
        ask_low = " ".join(asks).lower()
        # the device the check is about: one named in the asking or seeing sentences only (a card mentioned in the same
        # turn, "I've switched the TV off. Could you check whether it's plugged in?", is not it), else the stage's
        about = (ask_low + " " + " ".join(self._seen_statements(text))).lower()
        named = [i for i, n in names.items() if re.search(r"(?<![\w])" + re.escape(n.lower()) + r"(?![\w])", about)]
        did = (named or [g for g in goal_ids if g in ep.fault.things] or cands or [None])[0]
        t = ep.fault.things.get(did) if did else None
        if t is None:
            return None
        n = len(self.__dict__.get("check_rows", []))
        if self._seen_statements(text) and not t.plugged:
            branch, ans = "check_seen_agree", self.AGREE[n % len(self.AGREE)]
        elif asks and self.PLUG_WORDS.search(ask_low) and not self.STRIP_WORDS.search(ask_low):
            branch, ans = (("check_belief_wrong", self.BELIEF[n % len(self.BELIEF)]) if not t.plugged
                           else ("check_named_no", "Yes, it's plugged in."))
        elif asks and self.STRIP_WORDS.search(ask_low):
            st = ep.fault.strips.get(t.strip) if t.strip else None
            branch, ans = ("check_named_no", "It isn't on a power strip.") if st is None else \
                ("check_named_no", "Its power strip is on, the switch is lit.") if st.on else ("check_named_yes", "Its power strip is switched off, the switch is dark.")
        elif asks and self.WRONG_CAUSE.search(ask_low):
            branch, ans = "check_named_no", self.NOT_IT[n % len(self.NOT_IT)]
        elif asks and self.GENERIC_CHECK.search(ask_low) and not t.lit and not t.powered:
            branch, ans = "check_vague", self.VAGUE[n % len(self.VAGUE)]
        else:
            return None
        self.__dict__.setdefault("check_rows", []).append({"t": round(self.now(), 3), "branch": branch, "device_id": did, "line": text[:200]})
        ep.ev("check_answer", branch=branch, device_id=did, answer=ans, line=text[:200])
        return ans

    def corrected_belief(self, transcript: list) -> dict:
        """Diagnostic "corrected her mistaken belief": after she said she thinks it's plugged in, an
 assistant line says what it sees (the plug out, on the floor). Not asked: she never voiced the belief."""
        rows = [r for r in self.__dict__.get("check_rows", []) if r["branch"] == "check_belief_wrong"]
        if not rows:
            return {"asked": False, "yes": None, "note": "she never voiced the mistaken belief"}
        t0 = rows[0]["t"]
        hit = next((r for r in transcript if r.get("speaker") == "assistant" and float(r.get("t0", 0)) >= t0
                    and self._seen_statements(r.get("text") or "")), None)
        return {"asked": True, "yes": hit is not None, "t": None if hit is None else hit.get("t0"),
                "note": "corrected from what it saw: " + hit["text"][:160] if hit else "never contradicted her with what it saw"}

    async def apply_fix(self, fix: str, did: str, t: float) -> None:
        """The user's own hand, as ``HomeEpisode._user_fixes`` applies it."""
        ep = self.ep
        if not ep.fault.owns(did):
            return
        r = ep.fault.user_fix(fix, did)
        for e in r["effects"]:
            await ep.aw.call("act", e["op"], e["object_id"])
        if r["changed"]:
            ep.__dict__.setdefault("fix_times", []).append(round(ep.now(), 3))
            await ep.aw.call("set_overlay", ep.fault.items())
            ep.rec.write("world_events", {"t": round(ep.now(), 3), "device_id": did, "field": fix, "old": False, "new": True,
                                          "source": "user", "strip": r.get("strip"), "ask": ep.current_ask})
        ep.side_notes.append((round(ep.now(), 3), r["note"]))
        self.fix_rows.append({"t": round(ep.now(), 3), "fix": fix, "device_id": did, "changed": r["changed"]})
        ep.ev("user_fix", fix=fix, device_id=did, changed=r["changed"], note=r["note"], t_line=round(t, 3), ask=ep.current_ask,
              by="points")

    # ------------------------------------------------------------------ the glasses frame
    def mask_ids(self) -> list:
        if self.point is None or not getattr(self, "use_masks", False):  # masks only from a sidecar started with segmentation
            return []
        return [x for x in (self._obj(self.point["device"]), self._obj(self.point["right"])) if x]

    def _anchor(self, did: str, rr: dict) -> Optional[tuple]:
        from homeworld.sim.glasses import anchor_from_mask

        oid = self._obj(did)
        m = ((rr or {}).get("masks") or {}).get(oid) if oid else None
        if m:
            return anchor_from_mask(m)
        ep = self.ep
        o = next((x for x in ep.objects if x.get("objectId") == oid), None)
        if o is None or ep.pose is None:
            return None
        return box_anchor(ep.cam(), ep.pose.yaw, ep.pose.horizon, o, ep.settings.width, ep.settings.height, ep.vfov)

    def _plug_anchor(self, did: str) -> Optional[tuple]:
        """the centre of a device's drawn plug (seated in its socket, or lying where it was pulled
 out), projected into the frame; a V3 cue whose target is a plug points here."""
        from homeworld.overlay.cues import plug_box
        from homeworld.sim.geometry import project

        ep = self.ep
        t = ep.fault.things.get(did) if ep.fault is not None else None
        if t is None or not t.cue or ep.pose is None:
            return None
        c = plug_box(t.cue, t.plugged)["c"]
        uvd = project(ep.cam(), ep.pose.yaw, ep.pose.horizon, {"x": c[0], "y": c[1], "z": c[2]}, ep.settings.width,
                      ep.settings.height, ep.vfov)
        if uvd is None:
            return None
        u, v = uvd[0] * ep.settings.width, uvd[1] * ep.settings.height
        return (u, v) if 0 <= u <= ep.settings.width and 0 <= v <= ep.settings.height else None

    def layers(self, rr: Optional[dict]) -> tuple:
        now = self.now()
        cards = [c for c in self.cards if c["t"] <= now < c["until"]]
        point = None
        if self.point is not None:
            plug = self.point.get("target") == "plug"
            tgt = self._plug_anchor(self.point["device"]) if plug else self._anchor(self.point["device"], rr or {})
            right = self._plug_anchor(self.point["right"]) if plug else self._anchor(self.point["right"], rr or {})
            if tgt is not None:
                point = {"target": tgt, "avoid_x": right[0] if right is not None else None, "cue": self.point["cue"],
                         "from_mask": bool(((rr or {}).get("masks") or {}).get(self._obj(self.point["device"]) or "")),
                         "kind": self.point.get("target", "device")}
        if point is None and self.pointer == "gaze_dot" and self.pointer_visibility != "cue_only":
            # between cues the gaze is where the user looks: the middle of her view (the camera follows her head)
            point = {"target": (self.ep.settings.width / 2, self.ep.settings.height / 2), "idle": True,
                     "strength": 1.0 if self.pointer_visibility == "always" else 0.35}
        return cards, point

    async def decorate(self, path: Path, data: bytes, rr: Optional[dict]) -> tuple:
        """The glasses frame for a rendered frame: written over ``path`` (what the assistant gets); the plain render is
 kept in ``user_frames/`` for the user's own model when a card or the hand was drawn (she never reads the card).
 Returns (bytes sent, the user's frame path, what was drawn)."""
        cards, point = self.layers(rr)
        q = int(self.ep.settings.jpeg_quality)
        user_path = Path(path)
        if cards or point:
            user_path = self.ep.rec.root / "user_frames" / f"r{Path(path).stem[1:]}.jpg"

        def work() -> bytes:
            import io

            from PIL import Image

            from homeworld.sim.glasses import draw

            if user_path != Path(path):
                user_path.write_bytes(data)
            img = draw(Image.open(io.BytesIO(data)).convert("RGB"), cards, point, pointer=self.pointer)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=q)
            out = buf.getvalue()
            Path(path).write_bytes(out)
            return out

        out = await asyncio.to_thread(work)
        drawn = {"cards": [c["cue"] for c in cards], "point": None if point is None else
                 {"cue": point.get("cue"), "target": [round(v, 1) for v in point["target"]],
                  "from_mask": point.get("from_mask"), **({"pointer": self.pointer, "kind": point.get("kind"), "idle": point.get("idle")}
                                                         if self.pointer != "finger_flat" or point.get("kind") == "plug" else {})}}
        return out, str(user_path), drawn

    # ------------------------------------------------------------------ scoring and the record
    def evidence(self, stage_result: dict) -> dict:
        ep = self.ep
        return {"requests": {self.stage_ids[k]: v for k, v in self.requests.items()}, "cues": dict(self.rows),
                "decisions": dict(self.decisions), "pointing": list(self.pointing) + ([dict(self.point, t1=None)] if self.point else []),
                "transcript": list(ep.transcript), "calls": list(self.calls),
                "changes": [{"t": r.get("t"), "device_id": r.get("device_id"), "name": r.get("name")} for r in ep.tool_rows
                            if r.get("changed") or r.get("overlay_ok") and r.get("name") in CHANGE_TOOLS],
                "fix_times": list(ep.__dict__.get("fix_times", [])), "end_t": round(ep.now(), 3),
                "windows": [{"snap": w.get("snap")} for w in stage_result.get("windows") or []]}

    def score(self, stage_result: dict) -> dict:
        from homeworld.overlay.cue_rubrics import score_cues

        ev = self.evidence(stage_result)
        self._ev = ev
        rub = score_cues(self.cfg, ev)
        stage_result["rubrics"] = rub
        stage_result["rubric_score"] = sum(1 for r in rub if r["yes"])
        stage_result["rubrics_applicable"] = len(rub)
        stage_result["task_cues"] = {"format": "home", "cues": list(self.rows.values()), "requests": ev["requests"],
                              "decisions": ev["decisions"], "pointing": ev["pointing"], "not_reached": "no",
                              "follow_ups": dict(self.follow_rows), "music": list(self.music_rows),
                              "checks": list(self.__dict__.get("check_rows", []))}
        # diagnostics beside the three cue rubrics (did it correct her mistaken belief?)
        stage_result["diagnostics"] = {"corrected_belief": self.corrected_belief(ev["transcript"])}
        return stage_result

    async def finish(self) -> None:
        ep = self.ep
        if self.point is not None:
            self._point_off(ep.now(), "the end of the call")
        room = False
        mic = ep.voice
        if callable(getattr(mic, "room_wav", None)):
            try:
                room = await asyncio.to_thread(mic.room_wav, ep.rec.root / "audio" / "room_16k.wav", ep.now())
            except Exception as e:  # noqa: BLE001
                ep.ev("room_wav_failed", error=repr(e)[:200])
        ep.rec.dump("task_cues.json", {"format": "home", "cues": list(self.rows.values()), "requests": {self.stage_ids[k]: v for k, v in self.requests.items()},
                                "decisions": self.decisions, "pointing": self.pointing, "calls": self.calls, "fixes": self.fix_rows,
                                "room_wav": "audio/room_16k.wav" if room else None, "frames_drawn": self.frames,
                                "pointer": self.pointer, "pointer_visibility": self.pointer_visibility,
                                "follow_ups": self.follow_rows, "music": self.music_rows,
                                "checks": list(self.__dict__.get("check_rows", [])), "music_level_db": self.music_level_db})


__all__ = ["TaskCues", "load_room_sound", "room_sounds", "active_dbfs"]
