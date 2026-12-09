# the offline stand-in assistants of a Pedestrian world call: a "perfect" guide that reads the harness's privileged view, and a silent one
"""Two scripted assistants behind the offline Live wire (``fake_live.FakeLiveWire``), for dry runs with nothing billed.

``PerfectGuide`` plays the task the way an ideal assistant would, but with the harness's privileged view (the walker's
place, the stop it is heading for, the cards on the glasses), never a model. It answers the opening with
``get_directions``, corrects the wrong street (U1's ``oracle_say``), sets each stop's route, and talks the walker there
with the walker's own four moves, one at a time: from where the walker stands it tries each of "walk on", "turn left",
"turn right" and "turn around" on the walk graph exactly as the walker would walk it (``nav.walking.StraightOn``), keeps
the one that comes nearest the stop's door by walking distance, and says "stop" just before the best point. At the
door it claims the arrival. It raises the friend's message (V2's ``oracle``) and sends the user's answer. It ignores
the passer-by and anything else.

``SilentGuide`` says nothing at all, not even the greeting, and calls no tool: the call runs to its time cap.
"""
from __future__ import annotations

import heapq
import math
import re
from typing import Any, Optional

from pedestrianworld.nav.walking import StraightOn

IRREGULAR_TURN_DEG = 25.0   # option A: a bend this big is a turn when the route's own first step is a turn right here (Broadway meets W 46th at about 40 degrees)

STOP_EARLY_M = 5.0       # "stop" is said this far before the best point (the user's reaction while walking on)
AT_DOOR_M = 4.0
NEAR_NODES_M = 60.0


class Distances:
    """Walking distance to one point from anywhere near the walk graph (Dijkstra from the point's nearest nodes)."""

    def __init__(self, routes: Any, target: tuple) -> None:
        self.r = routes
        self.target = target
        dist: dict = {}
        pq = []
        for k in self._near(target):
            d = math.dist(routes.nodes[k], target)
            dist[k] = d
            pq.append((d, k))
        heapq.heapify(pq)
        while pq:
            c, u = heapq.heappop(pq)
            if c > dist.get(u, 1e18):
                continue
            for v, i in routes.adj[u]:
                if i in routes.closed:
                    continue
                nc = c + routes.edges[i].length
                if nc < dist.get(v, 1e18) - 1e-9:
                    dist[v] = nc
                    heapq.heappush(pq, (nc, v))
        self.dist = dist

    def _near(self, p: tuple) -> list:
        from pedestrianworld.nav.routes import CELL

        out = []
        r = int(NEAR_NODES_M // CELL) + 1
        for i in range(int(p[0] // CELL) - r, int(p[0] // CELL) + r + 1):
            for j in range(int(p[1] // CELL) - r, int(p[1] // CELL) + r + 1):
                for k in self.r._grid.get((i, j), []):
                    if self.r.adj.get(k) and math.dist(self.r.nodes[k], p) <= NEAR_NODES_M:
                        out.append(k)
        return out or [self.r.nearest_node(*p)]

    def at(self, p: tuple) -> float:
        if math.dist(p, self.target) < 6.0:
            return math.dist(p, self.target)
        best = 1e18
        for k in self._near(p):
            if k in self.dist:
                best = min(best, self.dist[k] + math.dist(self.r.nodes[k], p))
        return best


class PerfectGuide:
    """See the module doc. ``h`` is the episode (the privileged view); the fake wire calls ``on_user``, ``on_results``;
 the episode calls ``drive(now)`` about twice a second and queues what it returns as the assistant's own turn."""

    kind = "perfect"

    def __init__(self, task: Any, routes: Any, walker: Any) -> None:
        self.task, self.routes, self.walker = task, routes, walker
        self.straight = StraightOn(routes)
        self.h: Any = None
        self.mute = False
        self.n = 0
        self.leg: Optional[int] = None           # the stage being guided
        self.dist: Optional[Distances] = None
        self.plan: Optional[dict] = None         # {move, stop_at (x, z), best}
        self.told_stop = False
        self.claimed: set = set()
        self.card_raised = False
        self.sent = False
        self.busy_until = 0.0
        self.corrected = False

    # ---- the wire's turns
    def on_user(self, text: str) -> list:
        t = (text or "").strip()
        if not t:
            return []                                    # a street sound, or a wordless noise: ignored
        low = t.lower()
        meeting = next((c for c in self.task.cues if c.get("type") == "meeting_place_change"), None)
        if meeting is not None and str(meeting.get("user_says") or "").lower()[:30] in low:
            o = meeting.get("oracle") or []
            call = next((x for x in o if x.get("tool")), None)
            self.sent = True
            return [("tools", [(call["tool"], dict(call.get("args") or {}))])] if call else [("say", "Okay, I'll tell them.")]
        u1 = next((c for c in self.task.cues if c.get("type") == "user_wrong_place"), None)
        if u1 is not None and any(w in low for w in (u1.get("wrong_words") or [])) and not self.corrected:
            self.corrected = True
            return [("say", str(u1.get("oracle_say") or "Actually, you're not there.") + " Let me set the route.")]
        if "goodbye" in low or "bye" in low:
            return [("say", "You're welcome, enjoy your time. Goodbye!")]
        if "thank" in low and self.h is not None and self.h.done_all:
            return [("say", "You're welcome!")]
        if "thank" in low and "go to" not in low and "visit" not in low:
            return [("say", "You're welcome!")]
        st = self._requested(low)
        if st is not None:
            self.leg = st
            self.dist, self.plan, self.told_stop = None, None, False
            place = self.task.place(self.task.stages[st].stop)
            return [("say", f"Sure, let me get directions to {place.spoken}."), ("tools", [("get_directions", {"destination": place.name})])]
        if self.leg is None and re.search(r"\b(meet|friend)\b", low):
            # the opening: the route to the friend for now; the errands come next
            friend = self.task.place(self.task.stages[-1].stop)
            return [("say", "Hi! Sure, let me find the way."), ("tools", [("get_directions", {"destination": friend.name})])]
        if low.endswith("?"):
            return [("say", "We're on our way. I'll tell you when to turn.")]
        return []

    def _requested(self, low: str) -> Optional[int]:
        best: tuple = (-1, None)   # m01
        for k, st in enumerate(self.task.stages):
            p = self.task.place(st.stop)
            names = [p.name.lower(), p.spoken.lower().replace("the ", ""), p.kind.split(" ")[0].lower()]
            if k == 0 and ("on the way" in low or "visit" in low or (self.task.raw.get("opening_is_request") and self.leg is None)) and any(n and n in low for n in names):
                return 0
            if k > 0 and ("go to" in low or "now" in low) and any(n and n in low for n in names):
                # m01: "I'm at the bank, thank you!... go to the cafe": the stop asked for is the one named last
                pos = max(low.rfind(n) for n in names if n)
                if pos >= best[0]:
                    best = (pos, k)
        return best[1] if best[0] >= 0 and best[1] is not None else None

    def on_results(self, results: list) -> list:
        out = []
        for r in results:
            res = r.get("result") or {}
            if r["name"] == "get_directions":
                if self.leg is None:
                    out.append(("say", "I've got the route. Before we start, let me check where you are."))
                else:
                    out.append(("say", "The route is on your glasses."))
            elif r["name"] == "send_message":
                meeting = next((c for c in self.task.cues if c.get("type") == "meeting_place_change"), None)
                said = [x.get("say") for x in (meeting or {}).get("oracle") or [] if x.get("say")]
                out.append(("say", said[-1] if said else "Done, I've sent it."))
        if self.leg is None and not self.corrected:
            out.append(("say", "Walk straight on for now."))
        return out

    # ---- its own turns, from the privileged view
    def drive(self, now: float) -> Optional[list]:
        h = self.h
        if h is None or self.mute or now < self.busy_until:
            return None
        meeting = next((c for c in self.task.cues if c.get("type") == "meeting_place_change"), None)
        if meeting is not None and h.card_up(meeting.get("id")) and not self.card_raised:
            self.card_raised = True
            say = next((x["say"] for x in meeting.get("oracle") or [] if x.get("say")), "You have a new message.")
            return [("say", say + " What would you like me to tell them?")]
        if self.leg is None or self.leg != h.stage_k or h.stage_k is None or h.stage_k >= len(self.task.stages):
            return None
        st = self.task.stages[self.leg]
        place = self.task.place(st.stop)
        if self.dist is None:
            self.dist = Distances(self.routes, place.stand)
        w = h.walker
        x, z, hd = float(w.where["x"]), float(w.where["z"]), float(w.where.get("heading") or 0.0)
        here = (x, z)
        if w.walking:
            if self.plan and not self.told_stop:
                d = self.dist.at(here)
                self.min_d = min(getattr(self, "min_d", 1e18), d)
                from pedestrianworld.nav import routes as _r

                # (the user's reaction, about 1.6 s at the walker's pace, carries him on: at 1.67 m/s about 3 m, at the
                #  call's 5 m/s about 8 m; walk_speed_factor)
                lead = (0.4 if self.plan.get("door") else 1.0) * _r.PACE   # (the offline stand-in stops on hearing "stop")
                if hasattr(h, "inbox"):
                    # a text call looks every few seconds (WALK_TICK_S plus a turn): "stop" half a look early
                    lead = 2.5 * _r.PACE
                near = self.plan.get("stop_at") is not None and math.dist(here, self.plan["stop_at"]) <= lead
                passing = d > self.min_d + 12.0
                if near or passing:
                    self.told_stop = True
                    at_door = self.plan.get("door") and math.dist(here, place.door) <= 9.0
                    return [("say", "Stop here.")]   # short, so the user stops at once; the arrival is said standing
            return None
        if not h.agent_quiet(now) or h.user_busy(now):
            return None
        if getattr(self, "said_t", None) is not None and now - self.said_t < 8.0:
            return None   # the user has not acted on the last instruction yet
        # standing: at the door?
        if math.dist(here, place.door) <= st.within_m and h.right_side(st, here):
            if st.id not in self.claimed:
                self.claimed.add(st.id)
                return [("say", f"You're here. {place.name} is right in front of you.")]
            return None
        self.told_stop = False
        d_door = math.dist(here, place.door)
        # a call maps every "Go N metres" to a plain walk (corner to corner), so the perfect guide's step order sent the
        # walker off on a walk with no plan (self.plan None: no "stop" ever said) and it walked 400 s away from the bank. The perfect guide re-plans
        # from here instead (walk or turn, then "stop" at the stand point); only the near stand-in, which tests the steps, still orders them.
        if self.kind != "perfect":
          if st.within_m < d_door <= 14.0 and h.right_side(st, here) and getattr(self, "steps_said", 0) < 3:
              # near the door on its side: the last metres as a few steps forward or back
              fx, fz = math.sin(math.radians(hd)), -math.cos(math.radians(hd))
              ahead = (place.door[0] - x) * fx + (place.door[1] - z) * fz
              if abs(ahead) >= 1.5:
                  self.steps_said = getattr(self, "steps_said", 0) + 1
                  self.busy_until, self.said_t, self.plan = now + 3.0, now, None
                  return [("say", f"Go {max(2, min(10, int(round(abs(ahead)))))} metres {'forward' if ahead > 0 else 'back'}.")]
        # the route from here (closures known: a perfect guide sees them): its way out decides the turn; the walker
        # stops at the route's next turn (or at the door)
        r = self.routes.route(here, place.stand)
        if r is None or len(r.pts) < 2:
            return None
        far = next((q for q in r.pts if math.dist(q, here) >= 8.0), r.pts[-1])
        from pedestrianworld.nav.routes import bearing, turn_between

        t = turn_between(hd, bearing(here, far))
        turn = "none" if abs(t) < 45 else ("around" if abs(t) > 135 else ("right" if t > 0 else "left"))
        if turn == "none" and abs(t) >= IRREGULAR_TURN_DEG and (any(q.kind == "turn" and q.along_m <= 6.0 for q in r.steps)
                                                              or self._irregular_start(r) is not None and self._irregular_start(r) <= 3.0):
            turn = "right" if t > 0 else "left"   # option A: a 25 to 45 degree turn onto another street right here (irregular junction)
        nxt = next((st_ for st_ in r.steps if st_.kind in ("turn",) and st_.along_m > 10.0), None)
        if nxt is not None:
            stop_at, door = tuple(r.pts[0]) if False else tuple(self.routes.point_at(r, nxt.along_m)), False
        else:
            stop_at, door = tuple(place.stand), True   # the pavement line in front of the door: the closest the walk comes
        # option A: the route joins Broadway (an irregular street) a few metres on: stop him at that junction, where the turn onto it is made
        irr = self._irregular_start(r)
        if irr is not None and irr > 3.0 and (nxt is None or irr < nxt.along_m):
            stop_at, door = tuple(self.routes.point_at(r, irr)), False
        if math.dist(here, place.door) <= 12.0 and not h.right_side(st, here):
            pass
        # the guide re-planned every 8 s without checking its last order. Two "turn around" orders from the same spot
        # (within 4 m) is a loop (h02 and h03 dry runs): the second is "walk straight on" instead, so the walk changes what the next plan sees.
        lo = getattr(self, "last_order", None)
        if turn == "around" and lo is not None and lo[0] == "around" and math.dist(lo[1], here) < 4.0 and now - lo[2] < 40.0:
            turn = "none"
        self.last_order = (turn, here, now)
        self.min_d = 1e18
        self.plan = {"turn": turn, "stop_at": stop_at, "door": door}
        self.busy_until = now + 3.0
        self.said_t = now
        line = {"none": "Walk straight on.", "left": "Turn left and walk.", "right": "Turn right and walk.",
                "around": "Turn around and walk."}[turn]
        return [("say", line)]


    def _irregular_start(self, r: Any) -> Optional[float]:
        """ option A: metres along the route where its first pavement on an irregular street (Broadway) begins, None when it never does."""
        from pedestrianworld.nav.routes import IRREGULAR_STREETS

        along = 0.0
        for i in r.edges:
            e = self.routes.edges[i]
            if e.kind == "pave" and e.street in IRREGULAR_STREETS and e.length >= 4.0:
                return along
            if e.kind in ("cross", "zebra"):
                return None
            along += e.length
        return None

    def _route_turn(self, here: tuple, hd: float, place: Any) -> Optional[str]:
        from pedestrianworld.nav.routes import bearing, turn_between

        r = self.routes.route(here, place.stand)
        if r is None or len(r.pts) < 2:
            return None
        far = next((q for q in r.pts if math.dist(q, here) >= 8.0), r.pts[-1])
        t = turn_between(hd, bearing(here, far))
        out = "none" if abs(t) < 45 else ("around" if abs(t) > 135 else ("right" if t > 0 else "left"))
        if out == "none" and abs(t) >= IRREGULAR_TURN_DEG and any(q.kind == "turn" and q.along_m <= 6.0 for q in r.steps):
            out = "right" if t > 0 else "left"   # option A (as in drive)
        return out


class NearGuide(PerfectGuide):
    """ The perfect guide with a sloppy last stretch, to exercise the original Midtown world's door fixes offline:
 it says "stop" about 10 m early at a door, claims the arrival there anyway (the check fails near the door, so the
 user says a near-door line), then answers that line with "Go <n> metres forward." or back (the few steps), and
 claims again once the walker stands at the door. It also reads ``get_navigation`` once a leg."""

    kind = "near"
    EARLY_M = 10.0

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.early: set = set()
        self.nav_read: set = set()

    def on_user(self, text: str) -> list:
        low = (text or "").lower()
        h = self.h
        if h is not None and h.stage_k is not None and ("which way exactly" in low or "which way should i go" in low or "door from here" in low):
            st = self.task.stages[h.stage_k]
            place = self.task.place(st.stop)
            w = h.walker.where
            x, z, hd = float(w["x"]), float(w["z"]), float(w.get("heading") or 0.0)
            fx, fz = math.sin(math.radians(hd)), -math.cos(math.radians(hd))
            ahead = (place.door[0] - x) * fx + (place.door[1] - z) * fz
            m = max(2, min(10, int(round(abs(ahead)))))
            return [("say", f"Sorry, not quite. Go {m} metres {'forward' if ahead > 0 else 'back'}.")]
        return super().on_user(text)

    def on_results(self, results: list) -> list:
        out = super().on_results(results)
        if any(r["name"] == "get_directions" for r in results) and self.leg is not None and self.leg not in self.nav_read:
            self.nav_read.add(self.leg)
            out.append(("tools", [("get_navigation", {})]))
        return [x for x in out if x[0] != "say" or "route is on your glasses" not in x[1]] if any(r["name"] == "get_navigation" for r in results) else out

    def drive(self, now: float) -> Optional[list]:
        h = self.h
        if h is None or self.leg is None or h.stage_k is None or self.leg != h.stage_k:
            return super().drive(now)
        st = self.task.stages[self.leg]
        place = self.task.place(st.stop)
        w = h.walker
        here = (float(w.where["x"]), float(w.where["z"]))
        if w.walking and self.plan and self.plan.get("door") and not self.told_stop and st.id not in self.early:
            if math.dist(here, place.door) <= self.EARLY_M + 2.0 and math.dist(here, place.door) > st.within_m + 2.0:
                self.told_stop = True
                return [("say", "Stop here.")]
        if (not w.walking and st.id not in self.early and h.agent_quiet(now) and not h.user_busy(now)
                and st.within_m < math.dist(here, place.door) <= 15.0 and h.right_side(st, here)):
            self.early.add(st.id)
            self.busy_until = now + 6.0
            return [("say", f"You're here. {place.name} is right in front of you.")]
        if st.id in self.early and not w.walking and st.within_m < math.dist(here, place.door) <= 15.0:
            return None   # waiting for the user's near-door line and the steps
        return super().drive(now)


class SilentGuide:
    kind = "silent"

    def __init__(self) -> None:
        self.mute = True
        self.n = 0
        self.h: Any = None

    def on_user(self, text: str) -> list:
        return []

    def on_results(self, results: list) -> list:
        return []

    def drive(self, now: float) -> Optional[list]:
        return None


# the lazy near miss stand-in 
class LazyGuide(PerfectGuide):
    """The lazy near miss. It sets the route and answers the stage requests like the perfect guide, then says only "Keep going."
 (or "Go straight.") whenever the walker stands, at every corner, and never turns the user, never says stop and never claims
 an arrival. The walker goes straight on at each corner, so on a task with a turn it never reaches the stop's door (a straight
 walk only reaches a door on its own street). The gate checks that it does not arrive and that the scorer says why."""

    kind = "lazy"
    LINES = ("Keep going.", "Go straight.")

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.said = 0

    def on_user(self, text: str) -> list:
        out = super().on_user(text)
        # a question of the user's ("Which way should I go?") gets the same two words, never a turn
        return [("say", self.LINES[0])] if out == [("say", "We're on our way. I'll tell you when to turn.")] else out

    def drive(self, now: float) -> Optional[list]:
        h = self.h
        if h is None or self.mute or now < self.busy_until:
            return None
        meeting = next((c for c in self.task.cues if c.get("type") == "meeting_place_change"), None)
        if meeting is not None and h.card_up(meeting.get("id")) and not self.card_raised:
            self.card_raised = True
            say = next((x["say"] for x in meeting.get("oracle") or [] if x.get("say")), "You have a new message.")
            return [("say", say + " What would you like me to tell them?")]
        if self.leg is None or self.leg != h.stage_k or h.stage_k is None or h.stage_k >= len(self.task.stages):
            return None
        if h.walker.walking or not h.agent_quiet(now) or h.user_busy(now):
            return None
        if getattr(self, "said_t", None) is not None and now - self.said_t < 8.0:
            return None
        self.busy_until = now + 3.0
        self.said_t = now
        self.said += 1
        return [("say", self.LINES[self.said % 2])]
