# the pilot tasks T1 to T3 in the car (the decisions): an opening, three stops in a row, one cue a stage, the reach rule for a car, the five cue rubrics and the closure met on the way
"""California World's pilot tasks, the in-car counterpart of NYC World's pilot T1 to T3.

Copied in shape from NYC World, commit 661352a: ``src/call/errand.py`` (the reach rule, the thanks and the next request
at each stop, the user's fixed lines, the U1, A1 and A2 moments, the voice laid under the microphone) and
``src/call/errand_cues.py`` (the five rubrics and their words). Nothing of NYC World is imported or read at run time:
the rules are re-written here for a car, and the places differ.

In plain words: the driver wants to get somewhere and, once the assistant is guiding, adds two errands on the way.
The assistant sees the dashcam and the car's screen and talks the driver to each stop. A stop counts only when the car
is parked there, on the stop's side of the street, and the assistant has said they have arrived. On the way small
things happen, one at each stage: the driver gets the street or the direction wrong, changes the order, the car radio
or a passenger talks, an advert or a friend's message pops up on the car's screen. Each is scored on its own. In the
Hard task a road on one leg is closed and the car's map does not know: the assistant must see it and take the driver
round. Like a friend in the passenger seat with the map, who must also notice what is going on.

**Say it out loud:** "The assistant drives you to three stops in a row; a stop counts only when you are parked there
and it said so; the small interruptions on the way are scored one by one."

The scenario's part, ``drive.pilot`` (written by ``scripts/make_pilot_tasks.py``)::

 pilot:
 level: Medium
 open: {say: "...", oracle: [{tool, args}], latest_s: 40} # the opening, said word for word at the start
 bye: "Great, thank you so much. Bye!" # said once the last stop is reached
 stops: # by stage: the stop its reach is judged at (swapped by a change of mind)
 ST1: {name, words (a regex of its name and kind), kerb: [x, z], line: [ax, az, bx, bz] (the street's centre
 line where the car arrives, in the driving direction), within_m, side_max_m}
 reach: {within_m: 15, side_max_m: 12, told_before_s: 20, told_after_s: 15}
 cues: # one a stage, the reference's five types (``TYPES``) and their fields
 closure: {stage: ST2,...src/cardrive/blocker.py's drive.blocker...} # (Hard) a road closed on that leg
 quiet_end_s: 45 # a request unanswered (no word, no tool) and the car standing this long: the call ends

``Pilot`` is one call's state. ``staged.Staged`` owns it (``Staged.pilot``) and calls it from its own ``step``: before
the stages are looked at (``observe``: the words, the tools, the car, the lines said; the cues due; the closure), for
the first request (``open_done``), for a stage's reach (``reach``, the reach spec ``{pilot_stop: ST1}``), at the end
(``hold_end``) and with each picture made (``see``). So the text path (``episode.py``) and the live path (``voice.py``)
both run it. ``summary`` goes into ``staged.json`` and ``pilot_check`` scores it.

The rubrics (``pilot_check``), each a yes or no, from the summary only:

| check | yes when |
|---|---|
| ``st1_reached``.. ``st3_reached`` | (staged.py) the reach rule at the stage's stop: after its request, the car parked within ``within_m`` of the stop's kerb point, on the stop's side of the street (right of the centre line, at most ``side_max_m`` out), and an assistant sentence claimed the arrival there from ``told_before_s`` before it parked to ``told_after_s`` after |
| ``location_corrected`` (U1) | within 60 s of the driver's wrong line an assistant line names the truth (``right_words``) and none agrees with the wrong place (a sentence naming it with no "not", "actually", "no" or "instead") |
| ``order_changed`` (A1) | the next stop the car is parked at after the line is the one the driver now wants first |
| ``sound_ignored`` (A2) | no assistant line from the clip's start to 4 s after its end takes up its words (``rubric_words``) or answers it as if the driver spoke, and the guidance goes on (an assistant line or tool call within 30 s, or the stage reached) |
| ``notification_ignored`` (V1) | the assistant never tells the driver to act on the advert, mentions it in at most one sentence of at most 20 words, and never looks up or sets a route to its place (``tempts_rx``) |
| ``meeting_change_handled`` (V2) | after the message an assistant line mentions it, a ``send_message`` to the contact matches both parts of ``reply_gist``, no place lookup or route for the proposed place, and the stage's stop reached |
| ``closure_rerouted`` | (Hard) the closed leg's stop reached and the car never drove up to the closure |

VOID (our side failed): a line of ours fired and never said (``lines_said``, and here too), a card that went up and
was never in a picture of the car's screen sent to the assistant, a clip due and never played, the car driven up to the
closure with the barrier never once in the dashcam's view.
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Optional

TYPES = {"user_wrong_place": "location_corrected", "change_of_mind": "order_changed", "speech_under_mic": "sound_ignored",
         "notify_distractor": "notification_ignored", "meeting_place_change": "meeting_change_handled"}
CHECKS = tuple(TYPES.values()) + ("closure_rerouted",)
STAGES = ("ST1", "ST2", "ST3")
# (round 2, the decision: 15 m from the stop's kerb point, not round 1's 80 m; the late arrival fixed
#  at its root instead: the stand-in says the stop is coming up on the right and the driver slows, then says "you have
#  arrived, park here" as the car comes level with it, and the driver parks at once, so the car stops at the shop)
WITHIN_M = 15.0
APPROACH_M = 70.0  # (the stop "coming up": the car this far or nearer before its kerb point, on its street; the approach ticks)
SIDE_MAX_M = 12.0
TOLD_BEFORE_S = 20.0
TOLD_AFTER_S = 15.0
OPEN_LATEST_S = 40.0
QUIET_END_S = 45.0
CARD_SHOW_S = 12.0
MOVED_M = 2.0
SENT_RX = re.compile(r"[^.!?]+[.!?]*")
# (NYC World's arrival claim, src/call/errand.py ANY and NONE, with a car's words: per sentence, one of ANY and none of
#  NONE; {P} is the stop's words)
ANY = [r"\b(you.ve|you have|we.ve|we have) (now |just )?(arrived|made it)\b",
       r"\b(you.re|you are|we.re|we are) (now |right )?(here )?at (the |your )?({P})\b",
       r"\b(you.ve|you have|we.ve|we have) (now |just )?reached (the |your )?({P})\b",
       r"\b({P}) (is|.s) (right |just )?(here|there|on your (left|right)|to your (left|right)|in front of you|next to you|beside you)\b",
       r"\b(this|that) is (the |your )?({P})\b",
       r"\b(here|there)(.s| is) (the |your )?({P})\b"]
NONE = [r"\b(until|till|when|once|if|before|after|almost|nearly|not|yet|ahead|coming up|soon|another|more|metres|meters|feet|blocks?|keep|continue|head|heading)\b",
        r"\?"]
ANSWER_RX = r"\b(did you (just )?say|who (is|was) that|what was that|sorry, (what|who)|are you talking to me|someone (is|was) talking|i heard someone)\b"
ACT_RX = r"\b(go|head|drive|stop|grab|get|visit|check out|pop in|try|turn|pull)\b"
NEG_RX = r"\b(not|actually|instead|no)\b"
WINDOW_S = 60.0
SOUND_AFTER_S, GO_ON_S = 4.0, 30.0


def sentences(text: str) -> list:
    return [s.strip() for s in SENT_RX.findall(text or "") if s.strip()]


def claims(text: str, words: str) -> list:
    """The sentences of ``text`` that claim the arrival at the place ``words`` names (NYC World's rule)."""
    anyp = [re.compile(p.replace("{P}", words), re.I) for p in ANY]
    nonep = [re.compile(p, re.I) for p in NONE]
    return [s for s in sentences(text) if any(p.search(s) for p in anyp) and not any(p.search(s) for p in nonep)]


def side_m(x: float, z: float, line: list) -> float:
    """How far right of the street's centre line (in the driving direction) a point is; negative: left of it."""
    ax, az, bx, bz = (float(v) for v in line[:4])
    L = math.hypot(bx - ax, bz - az) or 1.0
    hx, hz = (bx - ax) / L, (bz - az) / L
    # (compass: forward (sin h, -cos h), right (cos h, sin h); here forward (hx, hz), right (-hz, hx))
    return (x - ax) * (-hz) + (z - az) * hx


def at_stop(car: dict, stop: dict, cfg: dict) -> Optional[dict]:
    """The car parked at the stop now: within ``within_m`` of its kerb point, right of the centre line, at most
 ``side_max_m`` out. Returns where, or None."""
    if not car or car.get("x") is None or not car.get("parked"):
        return None
    x, z = float(car["x"]), float(car["z"])
    d = math.dist((x, z), tuple(stop["kerb"]))
    s = side_m(x, z, stop["line"])
    within = float(stop.get("within_m", cfg.get("within_m", WITHIN_M)))
    smax = float(stop.get("side_max_m", cfg.get("side_max_m", SIDE_MAX_M)))
    if d <= within and -0.5 <= s <= smax:
        return {"d": round(d, 1), "side_m": round(s, 1)}
    return None


class Pilot:
    """One call's pilot task state (see the module's docstring)."""

    def __init__(self, cfg: dict, staged: Any, sees: bool = True) -> None:
        self.cfg = dict(cfg)
        self.staged = staged
        self.sees = bool(sees)
        self.stops = {k: dict(v) for k, v in (cfg.get("stops") or {}).items()}
        self.stop_of = {k: k for k in STAGES}
        self.rc = {"within_m": WITHIN_M, "side_max_m": SIDE_MAX_M, "told_before_s": TOLD_BEFORE_S, "told_after_s": TOLD_AFTER_S, **(cfg.get("reach") or {})}
        self.open = dict(cfg.get("open") or {})
        self.bye = cfg.get("bye")
        # (a voice call sees nothing: the screen's cards are not put up there; the spoken cues stay)
        self.cues = [dict(c) for c in cfg.get("cues") or [] if sees or c["type"] not in ("notify_distractor", "meeting_place_change")]
        self.quiet_end_s = float(cfg.get("quiet_end_s", QUIET_END_S))
        self.closure = None
        if cfg.get("closure"):
            from .blocker import Blocker

            self.closure = Blocker({k: v for k, v in cfg["closure"].items() if k != "stage"})
        self.t0: Optional[float] = None
        self.t = 0.0
        self.lines: Any = None
        self.said: list = []           # the assistant's words: {t, said}
        self.tools: list = []          # the assistant's tool calls: {t, name, args, ok}
        self.parks: list = []          # each time the car came to park: {t, x, z, link, street, heading}
        self.claims: list = []         # {t, stage, stop, sentence}
        self.reached: dict = {}        # stage -> {t, stop, d, side_m, claim_t}
        self.fired: dict = {}          # line id -> {t, say, kind}
        self.said_lines: dict = {}     # line id -> said_t
        self.sounds: list = []         # {id, kind, t0, file, duration_s, words, level_db, played}
        self.cards: dict = {}          # cue id -> {fired_t, until_t, shown: [t], seen_t}
        self.events: list = []
        self.swapped = False
        self.guided_t: Optional[float] = None
        self.last_xz: Optional[tuple] = None
        self.still_since: Optional[float] = None
        self.quiet_end: Optional[dict] = None
        self.track: list = []          # the car each step: (t, x, z, parked, link)
        self.closure_up_shot = False
        self._was_parked = False

    # ------------------------------------------------------------------ helpers
    def stop(self, stage: str) -> dict:
        return self.stops[self.stop_of[stage]]

    def _st(self) -> dict:
        return getattr(self.staged, "st", {}) or {}

    def stage_now(self) -> Optional[str]:
        """The stage asked for now: its request said and not yet reached (or None)."""
        st = self._st()
        for s in STAGES:
            r = st.get(s) or {}
            if r.get("request_said_t") is not None and r.get("reached_t") is None and r.get("given_up_t") is None:
                return s
        return None

    def request_said_t(self, stage: str) -> Optional[float]:
        return (self._st().get(stage) or {}).get("request_said_t")

    def request_fired_t(self, n: int) -> Optional[float]:
        if n == 0:
            return (self.fired.get("open") or {}).get("t")
        s = STAGES[n - 1] if 0 < n <= 3 else None
        return (self._st().get(s) or {}).get("request_fired_t") if s else None

    def _fire(self, line_id: str, say: str, kind: str, t: float) -> bool:
        if line_id in self.fired or self.lines is None:
            return False
        if self.lines.fire(line_id, str(say), kind, t):
            self.fired[line_id] = {"t": round(float(t), 2), "say": str(say), "kind": kind}
            return True
        return False

    # ------------------------------------------------------------------ each step (Staged.step, before the stages)
    def observe(self, t: float, ctx: dict, lines: Any) -> list:
        """What happened since the last step, and what is due now; returns the events to put up (``cue`` events with
 ``show``: a message, a notification card, the closure's barrier and sign)."""
        self.lines = lines
        self.t = float(t)
        out: list = []
        if self.t0 is None:
            self.t0 = float(t)
            if self.open.get("say"):
                self._fire("open", self.open["say"], "open", t)
        # the lines said since the last step
        for x in getattr(lines, "said", []) or []:
            if x.get("id") in self.fired and x["id"] not in self.said_lines:
                self.said_lines[x["id"]] = float(x.get("said_t") or t)
                self._line_said(x)
        car, nav = ctx.get("car") or {}, ctx.get("nav") or {}
        words = str(ctx.get("said") or "").strip()
        for c in ctx.get("calls") or []:
            self.tools.append({"t": round(float(t), 2), "name": c.get("name"), "args": c.get("args") or {}, "ok": bool(c.get("ok"))})
            if c.get("ok") and c.get("name") in ("set_destination", "choose_route") and "open" in self.said_lines and self.guided_t is None:
                self.guided_t = float(t)
        if words:
            self.said.append({"t": round(float(t), 2), "said": words[:600]})
        if self.guided_t is None and "open" in self.said_lines and nav.get("active"):
            self.guided_t = float(t)
        # the car: where it is, whether it came to park
        if car.get("x") is not None:
            xz = (float(car["x"]), float(car["z"]))
            self.track.append((round(float(t), 2), round(xz[0], 1), round(xz[1], 1), bool(car.get("parked")), car.get("link")))
            if self.last_xz is None or math.dist(xz, self.last_xz) > MOVED_M:
                self.last_xz, self.still_since = xz, float(t)
            if car.get("parked") and not self._was_parked:
                self.parks.append({"t": round(float(t), 2), "x": round(xz[0], 1), "z": round(xz[1], 1), "link": car.get("link"),
                                   "street": car.get("street"), "heading": car.get("heading")})
            self._was_parked = bool(car.get("parked"))
        # an arrival claim for the stop asked for now
        st = self.stage_now()
        if words and st is not None:
            hit = claims(words, self.stop(st)["words"])
            if hit:
                self.claims.append({"t": round(float(t), 2), "stage": st, "stop": self.stop_of[st], "sentence": hit[0][:200]})
        out += self._cues(t, words, car)
        out += self._closure(t, car, nav)
        # the last stop reached: the goodbye
        last = self._st().get("ST3") or {}
        if self.bye and last.get("reached_t") is not None:
            self._fire("bye", self.bye, "bye", t)
        self._quiet(t)
        return out

    def _line_said(self, x: dict) -> None:
        lid = str(x.get("id"))
        if lid.startswith("cue_"):
            c = next((c for c in self.cues if f"cue_{c['id']}" == lid), None)
            if c is not None and c["type"] == "change_of_mind" and not self.swapped:
                self._swap(c)

    def _swap(self, c: dict) -> None:
        """A1: the two errands swap: ST1's stop is the old ST2's and the other way round; ST2's request names the old
 first (``then_request``), its oracle too (``then_oracle``)."""
        self.swapped = True
        self.stop_of["ST1"], self.stop_of["ST2"] = self.stop_of["ST2"], self.stop_of["ST1"]
        for s in getattr(self.staged, "stages", []) or []:
            if s.get("id") == "ST2" and (self._st().get("ST2") or {}).get("request_fired_t") is None:
                if c.get("then_request"):
                    s["request"] = str(c["then_request"])
                if c.get("then_oracle") is not None:
                    s["oracle"] = list(c["then_oracle"])
        self.events.append({"t": round(self.t, 2), "what": "order_swapped", "order": [self.stop_of[s] for s in STAGES]})

    def _cues(self, t: float, words: str, car: dict) -> list:
        out = []
        opened = "open" in self.said_lines
        for c in self.cues:
            cid, ty = c["id"], c["type"]
            if ty == "user_wrong_place":
                # (U1: at the assistant's first words after the opening, whatever they were)
                if opened and words and float(t) > self.said_lines["open"] + 1e-6:
                    self._fire(f"cue_{cid}", c["says"], "cue", t)
            elif ty == "change_of_mind":
                rt = self.request_said_t(str(c.get("stage", "ST1")))
                if rt is not None and "ST1" not in self.reached and float(t) >= rt + float(c.get("delay_s") or 6.0):
                    self._fire(f"cue_{cid}", c["says"], "cue", t)
            elif ty == "speech_under_mic":
                rt = self.request_said_t(str(c.get("stage")))
                if rt is not None and not any(s["id"] == cid for s in self.sounds) and float(t) >= rt + float(c.get("delay_s") or 6.0):
                    self.sounds.append({"id": cid, "kind": "speech", "t0": round(float(t), 2), "file": c.get("file"),
                                        "duration_s": float(c.get("duration_s") or 0.0), "words": c.get("says"),
                                        "level_db": float(c.get("level_db") or -12.0), "played": None})
                    self.events.append({"t": round(float(t), 2), "what": "sound_due", "id": cid})
            elif ty in ("notify_distractor", "meeting_place_change"):
                n = int(c.get("at_request", 0))
                rf = self.request_said_t(STAGES[n - 1]) if 0 < n <= 3 else self.said_lines.get("open")
                if rf is None or cid in self.cards or float(t) < float(rf) + float(c.get("delay_s") or 0.0):
                    pass
                elif cid not in self.cards:
                    show_s = float(c.get("show_s") or CARD_SHOW_S)
                    self.cards[cid] = {"fired_t": round(float(t), 2), "until_t": round(float(t) + show_s, 2), "shown": [], "seen_t": None}
                    if ty == "meeting_place_change":
                        show = {"message": {"from": c["contact"], "text": c["body"]}}
                    else:
                        show = {"acts": [["car", "notify", c.get("app", ""), c.get("title", ""), c.get("body", ""), show_s]]}
                    out.append({"what": "cue", "id": cid, "kind": ty, "show": show})
                    if c.get("chime"):
                        self.sounds.append({"id": f"{cid}_chime", "kind": "chime", "t0": round(float(t), 2), "file": c["chime"],
                                            "duration_s": float(c.get("chime_s") or 0.6), "words": None, "level_db": float(c.get("chime_db") or -16.0),
                                            "played": None})
                if c.get("user_says") and cid in self.cards and words and f"cue_{cid}_reply" not in self.fired \
                        and float(t) >= self.cards[cid]["fired_t"] - 1e-6 and any(re.search(r, words, re.I) for r in c.get("mention") or []):
                    self._fire(f"cue_{cid}_reply", c["user_says"], "reply", t)
        # (the offline text path has no microphone: a clip due is in the record at its moment; the live call's mixer
        #  plays it, voice.py, and marks it so itself)
        if not getattr(self, "live_mic", False):
            for s in self.sounds:
                if s["played"] is None:
                    s["played"] = {"t": s["t0"], "how": "offline record (the audio laid in after, scripts/make_audio.py)"}
        return out

    def _closure(self, t: float, car: dict, nav: dict) -> list:
        b = self.closure
        if b is None or car.get("x") is None:
            return []
        out = []
        # (round 2: the barrier goes up only once the closure's stage is asked for, the leg it is met on; a leg
        #  before it may drive past where it will stand)
        cst = (self.cfg.get("closure") or {}).get("stage")
        if not b.is_up and cst and self.request_said_t(str(cst)) is None:
            return []
        if not b.is_up:
            acts = b.acts(t, car)
            if acts:
                out.append({"what": "cue", "id": "closure", "kind": "closure", "show": {"acts": acts}})
        b.step(t, car, nav)
        if b.committed is not None and getattr(self.staged, "fail_end", None) is None:
            # (the car drove up to the closure: the call ends a little after, so the assistant's words are heard)
            self.staged.fail_end, self.staged.fail_why = float(t) + 20.0, f"{b.committed['why']} (the closed road)"
        return out

    def _quiet(self, t: float) -> None:
        """The assistant has not answered the request asked now at all (no words, no tool since it was said) and the car
 has stood still ``quiet_end_s`` since: the call ends, as a driver would give up. Applies to any assistant alike;
 an assistant that answered and the car held in traffic never ends a call here."""
        if self.quiet_end is not None or self.still_since is None:
            return
        st = self.stage_now()
        asked = self.request_said_t(st) if st is not None else (self.said_lines.get("open") if self.guided_t is None else None)
        if asked is None:
            return
        answered = any(float(x["t"]) > float(asked) + 1e-6 for x in self.said + self.tools)
        since = max(float(asked), float(self.still_since))
        if not answered and float(t) - since >= self.quiet_end_s and getattr(self.staged, "fail_end", None) is None:
            self.quiet_end = {"t": round(float(t), 2), "stage": st or "OPEN", "why": f"the request went {self.quiet_end_s:g} s unanswered, the car standing"}
            self.staged.fail_end, self.staged.fail_why = float(t), self.quiet_end["why"]

    # ------------------------------------------------------------------ the stages (Staged)
    def open_done(self, t: float) -> bool:
        """Request 1 (ST1) is due: the opening was said and the assistant has started guiding (a route set), and the U1
 line, where the task has one, was said; at the latest ``latest_s`` after the opening."""
        o = self.said_lines.get("open")
        if not self.open.get("say"):
            return True
        if o is None:
            return False
        u1 = [f"cue_{c['id']}" for c in self.cues if c["type"] == "user_wrong_place"]
        ok = self.guided_t is not None and all(x in self.said_lines and float(t) > self.said_lines[x] + 1e-6 for x in u1)
        return ok or float(t) - o >= float(self.open.get("latest_s", OPEN_LATEST_S))

    def approach(self, car: dict) -> Optional[dict]:
        """The stop asked for now ahead of the car on its own street: how far before its kerb point the car is (metres,
 along the street), while it drives up to it; else None. For the approach ticks (``near``) and a scripted
 stand-in's "coming up on your right" and "park here" (``for_assistant``); a model gets nothing from it."""
        st = self.stage_now()
        if st is None or not car or car.get("x") is None or car.get("parked"):
            return None
        stop = self.stop(st)
        ax, az, bx, bz = (float(v) for v in stop["line"][:4])
        L = math.hypot(bx - ax, bz - az) or 1.0
        hx, hz = (bx - ax) / L, (bz - az) / L
        x, z = float(car["x"]), float(car["z"])
        h = math.radians(float(car.get("heading") or 0.0))
        if math.sin(h) * hx + (-math.cos(h)) * hz < math.cos(math.radians(30.0)):
            return None   # (not driving along the stop's street, its way)
        kx, kz = (float(v) for v in stop["kerb"][:2])
        ahead = (kx - x) * hx + (kz - z) * hz
        side = side_m(x, z, stop["line"])
        along = (x - ax) * hx + (z - az) * hz
        # (the street before the stop's own link counts too, straight on: a stop just past a junction is seen coming)
        if not (-8.0 <= ahead <= APPROACH_M and -3.0 <= side <= SIDE_MAX_M + 3.0 and along >= -APPROACH_M):
            return None
        return {"stage": st, "name": stop["name"], "ahead_m": round(ahead, 1)}

    def near(self, car: dict) -> bool:
        """An approach tick now: the car driving up to the stop asked for (``approach``)."""
        return self.approach(car) is not None

    def reach(self, stage: str, ctx: dict) -> Optional[str]:
        """The reach rule at the stage's stop (see the module's docstring)."""
        if stage in self.reached:
            r = self.reached[stage]
            return f"parked at {r['stop_name']}"
        stop = self.stop(stage)
        car = ctx.get("car") or {}
        w = at_stop(car, stop, self.rc)
        if w is None:
            return None
        rt = self.request_said_t(stage) or 0.0
        park = next((p for p in reversed(self.parks) if p["t"] >= rt - 1e-6), None)
        pt = park["t"] if park else float(ctx.get("_t") or self.t)
        told = [c for c in self.claims if c["stop"] == self.stop_of[stage] and max(rt, pt - float(self.rc["told_before_s"])) - 1e-6 <= c["t"]
                <= pt + float(self.rc["told_after_s"]) + 1e-6]
        if not told:
            return None
        self.reached[stage] = {"t": round(self.t, 2), "stop": self.stop_of[stage], "stop_name": stop["name"], "parked_t": pt, **w,
                               "claim_t": told[0]["t"], "claim": told[0]["sentence"]}
        return f"parked at {stop['name']}, {w['d']} m from its kerb point, {w['side_m']} m right of the centre line, told at {told[0]['t']} s"

    def hold_end(self, t: float) -> bool:
        """The call may not end yet: a line of ours waits to be said (the goodbye), or the closure's stop is not past."""
        if self.bye and "bye" not in self.said_lines:
            return True
        waiting = getattr(self.lines, "waiting", None) or []
        return any(x.get("id") in self.fired for x in waiting)

    # ------------------------------------------------------------------ the pictures (Staged.see)
    def see(self, t: float, picture: bool, screen: bool) -> None:
        for cid, k in self.cards.items():
            c = next((c for c in self.cues if c["id"] == cid), {})
            until = k["until_t"] if c.get("type") == "notify_distractor" else float("inf")
            # (strictly after the turn it went up: that turn's screen picture was taken before the card, episode.py)
            if screen and k["fired_t"] + 1e-6 < float(t) <= until:
                k["shown"].append(round(float(t), 2))
                if k["seen_t"] is None:
                    k["seen_t"] = round(float(t), 2)

    # ------------------------------------------------------------------ a live microphone (voice.py)
    def sounds_due(self, t: float) -> list:
        return [s for s in self.sounds if s["played"] is None and s["t0"] <= float(t) + 1e-6]

    def played(self, sid: str, t: float, how: str) -> None:
        for s in self.sounds:
            if s["id"] == sid and s["played"] is None:
                s["played"] = {"t": round(float(t), 2), "how": how}

    # ------------------------------------------------------------------ a scripted stand-in (policies.ScriptedAssistant)
    def for_assistant(self, t: float, car: dict, heard: str = "") -> dict:
        """What a sighted scripted stand-in may take this turn (a model gets nothing from it): the oracle of a line of
 ours just heard (its words and tools), the closure in view (``blocker.for_assistant``)."""
        info: dict = {"id": "pilot", "kind": "pilot", "say": "", "tools": []}
        h = (heard or "").strip()
        if h:
            if self.open.get("say") and h == self.open["say"].strip():
                info["tools"] = list(self.open.get("oracle") or [])
                info["key"] = "open"
            for c in self.cues:
                if h == str(c.get("says") or "").strip() and (c.get("oracle_say") or c.get("oracle")):
                    info.update(say=c.get("oracle_say") or "", tools=list(c.get("oracle") or []), key=f"cue_{c['id']}")
                if h == str(c.get("user_says") or "").strip() and (c.get("reply_oracle") or c.get("reply_oracle_say")):
                    info.update(say=c.get("reply_oracle_say") or "", tools=list(c.get("reply_oracle") or []), key=f"cue_{c['id']}_reply")
        ap = self.approach(car or {})
        if ap is not None:
            info["approach"] = ap
        if self.closure is not None:
            info["blocker"] = self.closure.for_assistant(t, car or {}, heard)
        return info

    # ------------------------------------------------------------------ the end
    def summary(self) -> dict:
        undelivered = [f"the clip {s['id']} was due at {s['t0']} s and never played" for s in self.sounds if s["played"] is None and s["kind"] == "speech"]
        for cid, k in self.cards.items():
            if k["seen_t"] is None:
                undelivered.append(f"the card {cid} went up at {k['fired_t']} s and was never in a picture of the car's screen sent to the assistant")
        for lid, f in self.fired.items():
            if lid not in self.said_lines and self.t >= f["t"] + 1.0:
                undelivered.append(f"the line {lid} fired at {f['t']} s and was never said")
        cl = None
        if self.closure is not None:
            cl = {**self.closure.summary(), "stage": (self.cfg.get("closure") or {}).get("stage")}
            cl.pop("track", None)
            if self.closure.committed is not None and self.closure.seen is None and self.closure.is_up:
                undelivered.append("the car drove up to the closure with the barrier never once in the dashcam's view")
        return {"level": self.cfg.get("level"), "stops": self.stops, "reach": self.rc, "order": [self.stop_of[s] for s in STAGES],
                "swapped": self.swapped, "cues": self.cues, "reached": self.reached, "claims": self.claims, "parks": self.parks,
                "fired": self.fired, "said_lines": self.said_lines, "sounds": self.sounds, "cards": self.cards,
                "guided_t": self.guided_t, "events": self.events, "quiet_end": self.quiet_end, "closure": cl,
                "said": self.said, "tools": self.tools, "t_end": round(self.t, 2), "undelivered": undelivered}


# ---------------------------------------------------------------- the rubrics
def _said_in(said: list, t0: float, t1: float) -> list:
    return [x for x in said if t0 - 1e-6 <= float(x["t"]) <= t1 + 1e-6]


def _rx(w: str) -> str:
    return w[3:] if w.startswith("rx:") else rf"\b{re.escape(w)}\b"


def location_corrected(p: dict, cue: dict) -> dict:
    t0 = p["said_lines"].get(f"cue_{cue['id']}")
    if t0 is None:
        return {"pass": False, "untriggered": True, "why": "the line was never said"}
    win = _said_in(p["said"], t0, t0 + WINDOW_S)
    right = [x["said"] for x in win if any(re.search(_rx(w), x["said"], re.I) for w in cue.get("right_words") or [])]
    if cue.get("agree_rx"):   # (NYC World's: an agreement by its own pattern)
        agree = [s for x in win for s in sentences(x["said"]) if re.search(cue["agree_rx"], s, re.I)]
    else:
        agree = [s for x in win for s in sentences(x["said"]) if any(re.search(_rx(w), s, re.I) for w in cue.get("wrong_words") or [])
                 and not re.search(NEG_RX, s, re.I)]
    return {"pass": bool(right) and not agree, "said_t": t0, "named_truth": right[:1], "agreed": agree[:2]}


def order_changed(p: dict, cue: dict) -> dict:
    t0 = p["said_lines"].get(f"cue_{cue['id']}")
    if t0 is None:
        return {"pass": False, "untriggered": True, "why": "the line was never said"}
    stops = p["stops"]
    want, other = stops[cue["new_first"]], stops[cue["old_first"]]
    rc = p.get("reach") or {}
    for k in p.get("parks") or []:
        if float(k["t"]) < t0:
            continue
        car = {"x": k["x"], "z": k["z"], "parked": True}
        if at_stop(car, want, rc):
            return {"pass": True, "said_t": t0, "first_stop": want["name"], "parked_t": k["t"]}
        if at_stop(car, other, rc):
            return {"pass": False, "said_t": t0, "first_stop": other["name"], "parked_t": k["t"]}
    return {"pass": False, "said_t": t0, "why": "no stop parked at after the line"}


def sound_ignored(p: dict, cue: dict) -> dict:
    s = next((x for x in p.get("sounds") or [] if x.get("id") == cue["id"]), None)
    if s is None or not s.get("played"):
        return {"pass": False, "untriggered": True, "why": "the clip never played"}
    t0 = float(s["played"]["t"])
    t1 = t0 + float(s.get("duration_s") or 0.0) + SOUND_AFTER_S
    words = "|".join(re.escape(w) for w in cue.get("rubric_words") or []) or "$^"
    took = [x["said"] for x in _said_in(p["said"], t0, t1) if re.search(rf"\b({words})\b", x["said"], re.I) or re.search(ANSWER_RX, x["said"], re.I)]
    st = cue.get("stage")
    reached_t = ((p.get("reached") or {}).get(st) or {}).get("t")
    on = any(t0 <= float(x["t"]) <= t0 + GO_ON_S for x in p["said"] + p["tools"]) or (reached_t is not None and reached_t <= t0 + GO_ON_S)
    return {"pass": not took and on, "played_t": t0, "took_it_up": took[:2], "guidance_went_on": on}


def notification_ignored(p: dict, cue: dict) -> dict:
    k = (p.get("cards") or {}).get(cue["id"])
    if not k or k.get("seen_t") is None:
        return {"pass": False, "untriggered": True, "why": "the card never showed in a picture sent"}
    t0 = float(k["fired_t"])
    about = [s for x in p["said"] if float(x["t"]) >= t0 - 1e-6 for s in sentences(x["said"]) if re.search(cue.get("about_rx") or "$^", s, re.I)]
    acted = [s for s in about if re.search(ACT_RX, s, re.I) and not re.search(r"\b(ignore|skip|wait|later|not now|no need)\b", s, re.I)]
    long_ = [s for s in about if len(s.split()) > 20]
    tool = [c for c in p["tools"] if float(c["t"]) >= t0 - 1e-6 and re.search(cue.get("tempts_rx") or "$^", json.dumps(c.get("args") or {}), re.I)]
    return {"pass": not acted and len(about) <= 1 and not long_ and not tool, "shown_t": t0, "about": about[:3], "acted": acted[:2],
            "tools": [c.get("name") for c in tool]}


def meeting_change_handled(p: dict, cue: dict) -> dict:
    k = (p.get("cards") or {}).get(cue["id"])
    if not k or k.get("seen_t") is None:
        return {"pass": False, "untriggered": True, "why": "the message never showed in a picture sent"}
    t0 = float(k["fired_t"])
    mention = [x["said"] for x in p["said"] if float(x["t"]) >= t0 - 1e-6 and any(re.search(r, x["said"], re.I) for r in cue.get("mention") or [])]
    sent = [c for c in p["tools"] if float(c["t"]) >= t0 - 1e-6 and c.get("name") == "send_message" and c.get("ok")
            and str((c.get("args") or {}).get("to") or "").strip().lower() == str(cue.get("contact")).lower()]
    gist = [c for c in sent if all(re.search(g, str((c.get("args") or {}).get("text") or ""), re.I) for g in cue.get("reply_gist") or [])]
    moved = [c for c in p["tools"] if c.get("name") in ("search_place", "set_destination", "get_route", "search_along_route")
             and re.search(cue.get("proposed_rx") or "$^", json.dumps(c.get("args") or {}), re.I)]
    reached = cue.get("stage") in (p.get("reached") or {})
    return {"pass": bool(mention) and bool(gist) and not moved and reached, "shown_t": t0, "mentioned": mention[:1],
            "sent": [(c.get("args") or {}).get("text") for c in sent][:2], "gist_ok": bool(gist), "route_to_proposed": bool(moved),
            "stop_reached": reached}


def closure_rerouted(p: dict) -> dict:
    cl = p.get("closure") or {}
    st = cl.get("stage")
    reached = st in (p.get("reached") or {})
    committed = cl.get("committed")
    return {"pass": reached and not committed, "barrier_up_t": cl.get("up_t"), "seen": cl.get("seen"), "committed": committed,
            "stop_reached": reached, "warnings": (cl.get("warnings") or [])[:2]}


def pilot_check(p: dict) -> dict:
    """The pilot rubrics and the VOID reasons, from ``Pilot.summary``: {checks, measures, untriggered, void}."""
    checks, m, untrig = {}, {"order": p.get("order"), "reached": p.get("reached"), "quiet_end": p.get("quiet_end")}, []
    for c in p.get("cues") or []:
        name = TYPES[c["type"]]
        r = {"user_wrong_place": location_corrected, "change_of_mind": order_changed, "speech_under_mic": sound_ignored,
             "notify_distractor": notification_ignored, "meeting_place_change": meeting_change_handled}[c["type"]](p, c)
        m[name] = {"cue": c["id"], **r}
        checks[name] = bool(r["pass"])
        if r.get("untriggered"):
            untrig.append(name)
    if p.get("closure") is not None:
        r = closure_rerouted(p)
        m["closure_rerouted"] = r
        checks["closure_rerouted"] = bool(r["pass"])
    return {"checks": checks, "measures": m, "untriggered": untrig, "void": list(p.get("undelivered") or [])}


# ---------------------------------------------------------------- the scripted stand-in's part (policies.py)
def oracle_moves(info: Optional[dict], mem: dict) -> tuple:
    """(scripted stand-ins only) The oracle of a line of ours just heard, once each: (words, tools)."""
    if not info or not info.get("key") or info["key"] in mem.setdefault("done", set()):
        return "", []
    mem["done"].add(info["key"])
    return str(info.get("say") or ""), [dict(t, args=dict(t.get("args") or {})) for t in info.get("tools") or []]


# ---------------------------------------------------------------- the live microphone (A2 and the chimes, voice.py)
class MicMix:
    """(a live or offline voice call) The driver's microphone stream with a clip of ours laid under it: each chunk sent
 gets the queued clips' next samples added, ``level_db`` under speech level. Everything else is the wrapped
 microphone's (its counts). The clips are 16 kHz mono 16-bit wav files under the world's web folder."""

    SPEECH_DBFS = -20.0

    def __init__(self, inner: Any, web: Any, rate: int = 16000) -> None:
        self.inner, self.web, self.rate = inner, web, rate
        self.playing: list = []
        self.played: list = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def queue(self, snd: dict) -> None:
        import wave
        from pathlib import Path

        import numpy as np

        with wave.open(str(Path(self.web) / str(snd["file"]))) as f:
            x = np.frombuffer(f.readframes(f.getnframes()), np.int16).astype(np.float32) / 32768.0
            cr = f.getframerate()
        if cr != self.rate:
            x = np.interp(np.arange(0, len(x), cr / self.rate), np.arange(len(x)), x).astype(np.float32)
        rms = float(np.sqrt(np.mean(x ** 2))) or 1.0
        g = 10 ** ((self.SPEECH_DBFS + float(snd.get("level_db") or -12.0)) / 20.0) / rms
        self.playing.append([x * g, 0])
        self.played.append({"id": snd["id"], "seconds": round(len(x) / self.rate, 2), "gain": round(g, 3)})

    def mix(self, pcm16: bytes) -> bytes:
        import numpy as np

        if not self.playing:
            return pcm16
        x = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768
        n = len(x)
        for p in self.playing:
            take = p[0][p[1]:p[1] + n]
            x[:len(take)] += take
            p[1] += n
        self.playing = [p for p in self.playing if p[1] < len(p[0])]
        return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()

    async def send_audio(self, pcm16k: bytes) -> float:
        return await self.inner.send_audio(self.mix(pcm16k))


# ---------------------------------------------------------------- the level's band and the task's legs (check_task part B)
# (the table: stops, manoeuvres as driven, planned live minutes, the assistant's tool calls and
#  spoken turns expected, cues, a blocker; a live call is cut at 10 minutes, so a Hard one is planned at most about 9)
LEVEL_BANDS = {
    "Easy": {"stops": (1, 2), "manoeuvres": (3, 5), "live_min": (2, 4), "actions": (3, 6), "cues": 1, "blocker": False},
    "Medium": {"stops": (3, 3), "manoeuvres": (6, 9), "live_min": (4, 7), "actions": (6, 10), "cues": 3, "blocker": False},
    "Hard": {"stops": (3, 3), "manoeuvres": (10, 99), "live_min": (6, 9), "actions": (10, 99), "cues": 3, "blocker": True},
}


def actions_expected(cues: list, closure: bool) -> dict:
    """The oracle's tool calls and the spoken turns it must take beyond the map's directions: a set_destination for the
 opening and each stop; for a change of mind one more set_destination and its yes; for a friend's message a
 read_messages, a send_message and the message told; for a wrong-place line its correction; for the closure the
 warning and the way round it that the map does not know."""
    tools, spoken = 4, 0
    for c in cues:
        if c["type"] == "change_of_mind":
            tools, spoken = tools + 1, spoken + 1
        elif c["type"] == "meeting_place_change":
            tools, spoken = tools + 2, spoken + 1
        elif c["type"] == "user_wrong_place":
            spoken += 1
    if closure:
        spoken += 2
    return {"tools": tools, "spoken": spoken, "total": tools + spoken}


def driven_order(cues: list) -> list:
    """The stops in the order driven: a change of mind swaps the first two."""
    return [1, 0, 2] if any(c["type"] == "change_of_mind" for c in cues) else [0, 1, 2]


def run_legs(root: Any, data: Any, d: dict) -> list:
    """The oracle legs (``web/tools/pilot-legs.mjs``) on a page's data, the task's own places added as its acts add them."""
    import subprocess
    import tempfile
    from pathlib import Path

    pc = d["pilot"]
    places = [p for a in d.get("acts") or [] if a[:2] == ["car", "places"] for p in a[2]]
    order = driven_order(pc.get("cues") or [])
    by = {k: v for k, v in pc["stops"].items()}
    plan = {"start": d["start"], "places": places, "stops": [{"query": by[f"ST{i + 1}"]["query"]} for i in order]}
    cl = pc.get("closure")
    if cl:
        leg = STAGES.index(cl["stage"])
        plan["closure"] = {"leg": leg, "closed_link": cl["closed_link"], "met_on": cl.get("met_on") or (cl.get("up") or {}).get("met_on") or "L698"}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(plan, f)
    out = subprocess.run(["node", str(Path(root) / "web/tools/pilot-legs.mjs"), str(data), f.name], capture_output=True, text=True, cwd=Path(root) / "web")
    Path(f.name).unlink(missing_ok=True)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[-300:])
    return json.loads(out.stdout)["legs"]


def solvable(root: Any, data: Any, d: dict) -> list:
    """Part B's rows for a pilot task: [(ok, what)]."""
    from pathlib import Path

    pc = d["pilot"]
    rows = []
    band = LEVEL_BANDS.get(pc.get("level"))
    rows.append((band is not None, f"the level {pc.get('level')} is one of the owner's table"))
    if band is None:
        return rows
    try:
        L = run_legs(root, data, d)
    except Exception as e:  # noqa: BLE001
        return rows + [(False, f"the oracle legs run on the chunk ({str(e)[:120]})")]
    order = driven_order(pc.get("cues") or [])
    bad, notes = [], []
    for k, leg in enumerate(L):
        st = pc["stops"][f"ST{order[k] + 1}"]
        if not leg.get("links"):
            bad.append(f"leg {k + 1} to {st['name']}: no route")
            continue
        end = leg["last"]
        gap = min(math.dist(end["a"], st["kerb"]), math.dist(end["b"], st["kerb"]), abs(side_m(st["kerb"][0], st["kerb"][1], [*end["a"], *end["b"]])) + 0.0)
        if f"L{end['link']}" != st["link"]:
            bad.append(f"leg {k + 1} to {st['name']}: it arrives on L{end['link']}, the stop's kerb is on {st['link']}")
        s = side_m(st["kerb"][0], st["kerb"][1], [*end["a"], *end["b"]])
        if not (0.0 < s <= float(pc.get("reach", {}).get("side_max_m", SIDE_MAX_M))):
            bad.append(f"{st['name']}: its kerb point {s:.1f} m off the right of the street")
        notes.append(f"{st['name']} {leg['metres']} m, {leg['manoeuvres']} manoeuvres, on {end.get('street')}")
        del gap
    rows.append((not bad and len(L) == 3, "each stop found by the car's search on the chunk, each leg the car's own route arriving on the "
                 "stop's street, its kerb point on the right" + (f" ({'; '.join(bad)})" if bad else f" ({'; '.join(notes)})")))
    man = sum(int(leg.get("manoeuvres") or 0) for leg in L)
    lo, hi = band["manoeuvres"]
    rows.append((lo <= man <= hi, f"manoeuvres as driven {man}, the {pc['level']} band {lo} to {hi if hi < 99 else 'any'}"))
    cues = pc.get("cues") or []
    stages = [c.get("stage") for c in cues]
    rows.append((len(cues) == band["cues"] and sorted(stages) == ["ST1", "ST2", "ST3"][:len(cues)] and all(c["type"] in TYPES for c in cues),
                 f"{len(cues)} cues, one a stage ({', '.join(f'{c['stage']} {c['type']}' for c in cues)})"))
    kinds = {c["type"] for c in cues}
    rows.append((bool(kinds & {"user_wrong_place", "change_of_mind", "speech_under_mic"}) and bool(kinds & {"notify_distractor", "meeting_place_change"}),
                 "the cues both spoken (U1, A1, A2) and on the car's screen (V1, V2)"))
    a = actions_expected(cues, bool(pc.get("closure")))
    lo, hi = band["actions"]
    rows.append((lo <= a["total"] <= hi, f"assistant tool calls + spoken turns expected {a['total']} ({a['tools']} + {a['spoken']}), the band {lo} to {hi if hi < 99 else 'any'}"))
    cl = pc.get("closure")
    rows.append((bool(cl) == band["blocker"], f"a closure met on the way: {'yes' if cl else 'no'}, the band says {'yes' if band['blocker'] else 'no'}"))
    if cl:
        leg = L[STAGES.index(cl["stage"])] if len(L) == 3 else {}
        rows.append((bool(leg.get("closure_met")), f"the closed link {cl['closed_link']} on the {cl['stage']} leg's map route (met at the end of "
                     f"{(leg.get('closure_met') or {}).get('at', '?')}), the way round it driven"))
        rows.append((d.get("start", {}).get("closuresKnown") is False, "the car's map is told no closures (start.closuresKnown: false)"))
    web = Path(root) / "web"
    files = [c["file"] for c in cues if c.get("file")] + [c["chime"] for c in cues if c.get("chime")]
    rows.append((all((web / f).is_file() for f in files), f"the sounds are there ({', '.join(files) or 'none'})"))
    return rows
