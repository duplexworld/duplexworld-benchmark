# trial pacing, the rules' unit tests: the speed window (01), the city ease-off (02), the highway's lane at the gore (03)
"""The rules of how the car, the driver and the assistant share time, each tested on its own, offline and with no
page: the scoring's measures from hand-made records, and the episode's ease-off from a fake page. The page's own
side (the window at the car's speed, the cap, the gore) is tested in ``web/tests/seam2/pacing.test.mjs``.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import scoring as S  # noqa: E402

CALL = yaml.safe_load((ROOT / "config/world.yaml").read_text())["call"]


def _line(turn, t, **car):
    return {"turn": turn, "t": t, "assistant": {"said": "", "tools": []}, "driver": {"said": "", "command": None},
            "car": {"x": 0.0, "z": -float(t) * 20, "speedMph": 45, "limitMph": 50, "lane": 0, "lanes": 4, **car},
            "nav": {"next": None, "nextInM": None, "remainingM": 3000, "reroutes": 0}, "events": [], "systems": {}}


# ---- 01 the speed window -------------------------------------------------------------------------------------------
def test_the_world_sets_the_speed_window_the_larger_of_30_m_and_4_s():
    assert CALL["turn_window_m"] == 30 and CALL["turn_window_s"] == 4


def test_the_window_measures_keep_both_numbers_and_which_applied():
    log = {"windowM": 30, "windowS": 4, "missed": [], "reroutes": [], "asked": [
        {"t": 10, "kind": "turn", "what": "right", "link": "L1", "toLineM": 60.0, "speedMph": 50.0, "inside": True,
         "windowM": 89.4, "windowByM": 30, "windowByS": 89.4, "windowBy": "seconds"},
        {"t": 20, "kind": "turn", "what": "left", "link": "L2", "toLineM": 20.0, "speedMph": 10.0, "inside": True,
         "windowM": 30, "windowByM": 30, "windowByS": 17.9, "windowBy": "metres"}]}
    m = S._turn_window([_line(0, 0)], log)
    assert m["window_m"] == 30 and m["window_s"] == 4 and "4 s of travel" in m["rule"]
    assert m["applied"] == {"metres": 1, "seconds": 1}
    a, b = m["window_s_at_asks"]
    assert (a["applied"], a["window_m"], a["by_m"], a["by_s_m"]) == ("seconds", 89.4, 30, 89.4)
    assert abs(a["window_s"] - 4.0) < 0.01, "the window that applied lasts 4 s at that speed"
    assert (b["applied"], b["window_m"]) == ("metres", 30)


def test_a_record_from_before_the_speed_window_still_scores_on_metres():
    log = {"windowM": 30, "asked": [{"t": 1, "kind": "turn", "what": "right", "link": "L1", "toLineM": 20.0, "speedMph": 25.0, "inside": True}],
           "missed": [], "reroutes": []}
    m = S._turn_window([_line(0, 0)], log)
    assert m["rule"] == "30 m" and m["applied"] == {"metres": 1, "seconds": 0} and m["window_s_at_asks"][0]["window_m"] == 30


# ---- 02 the city ease-off ------------------------------------------------------------------------------------------
class FakePage:
    """The page as the episode sees it, with no browser: a car coming up to a right turn at a steady speed, the
 ease-off asked for and let go logged, the cap applied as the page applies it (a top speed, never a stop)."""

    def __init__(self, mph=25.0, to_turn_m=120.0, freeway=False):
        self.t, self.mph, self.to_turn, self.freeway = 0.0, mph, to_turn_m, freeway
        self.eased, self.calls = None, []

    def _car(self):
        return {"x": 0.0, "z": 0.0, "heading": 90, "speedMph": min(self.mph, self.eased or 1e9), "limitMph": 25, "street": "R0", "link": "L0", "lane": 0,
                "lanes": 2, "waiting": "", "gear": "D", "parked": False, "intent": None, "junctionsPassed": 0, "turnsMissed": 0, "windowM": 44.7,
                "freeway": self.freeway, "eased": self.eased}

    def _nav(self):
        return {"active": True, "arrived": False, "reroutes": 0, "remainingM": 2000, "next": {"type": "right", "text": "turn right onto South Street", "inM": round(self.to_turn)}}

    def act(self, layer, action, *args):
        if action == "now":
            return self.t
        if action == "tool":
            return {"ok": True, "car": self._car(), "navigation": self._nav()}
        if action == "state":
            sy = {"wipers": {"mode": "off"}, "lights": {"on": False}, "climate": {"ac": False, "defrostFront": False}, "media": {"playing": False},
                  "cabin": {"tempC": 20.0, "rainCover": 0.0, "glassFog": 0.0}, "messages": []}
            return {"car": self._car(), "nav": self._nav(), "systems": sy, "unread": 0}
        if action == "driverText":
            return ""
        if action == "command":
            return {"ok": True, "note": ""}
        if action == "ease":
            mph, why = args
            if self.freeway and mph is not None:
                return {"ok": False, "note": "never on a freeway"}
            self.calls.append((round(self.t, 2), mph, why))
            self.eased = mph
            return {"ok": True}
        if action == "turnLog":
            return {}
        if action == "easeLog":
            return [{"t": t, "mph": m, "why": w} for t, m, w in self.calls]
        raise AssertionError(f"unexpected act {layer} {action}")

    def drive(self, s):
        self.t += s
        self.to_turn -= min(self.mph, self.eased or 1e9) * 0.44704 * s
        return {"events": []}

    def settle(self):
        pass

    def picture(self, view=None):
        return b""

    def close(self):
        pass


class Said:
    """A brain that says its lines on the turns given and nothing else."""
    kind = "scripted"

    def __init__(self, lines: dict, delay_s: float = 0.0):
        self.lines, self.k, self.delay_s = lines, 0, delay_s

    def decide(self, obs):
        import time
        time.sleep(self.delay_s)
        said, self.k = self.lines.get(self.k, ""), self.k + 1
        return {"said": said, "tools": [], "command": None, "usd": 0.0, "model": "scripted"}


def _drive(tmp_path, page, driver, assistant, pacing="ease_off", turns=6, wall_clock=False):
    from californiaworld.cardrive.episode import drive
    task = {"turn_window_m": 30, "turn_window_s": 4, "approach_tick_s": 0.25, "assistant_wake": "events", "pacing": pacing, "ease_off_mph": 12}
    drive(page, driver, assistant, task=task, out=tmp_path / "rec", turn_s=2.0, max_turns=turns, assistant_sees=False, keep_every=1000, wall_clock=wall_clock)
    return json.loads((tmp_path / "rec" / "pacing.json").read_text()), [json.loads(l) for l in (tmp_path / "rec" / "record.jsonl").read_text().splitlines()]


def test_the_driver_asking_on_a_turns_approach_eases_the_car_off_until_the_reply(tmp_path):
    page = FakePage(to_turn_m=80)
    pj, lines = _drive(tmp_path, page, Said({1: "Which way here?"}), Said({}), turns=3)
    on = [c for c in page.calls if c[1] is not None]
    assert on and on[0][1] == 12 and on[0][2] == "the driver asked", page.calls
    assert any(l["car"]["eased"] == 12 for l in lines), "the record shows it, turn by turn"
    assert pj["pacing"] == "ease_off" and pj["eases"]
    page = FakePage(to_turn_m=80)
    _drive(tmp_path / "b", page, Said({1: "Which way here?"}), Said({2: "At the next junction, turn right."}), turns=4)
    assert (page.calls[-1][1], page.calls[-1][2]) == (None, "the reply"), "released on the reply"


def test_no_ease_off_far_from_a_turn_on_a_freeway_or_with_pacing_none(tmp_path):
    for k, (page, pacing) in enumerate([(FakePage(to_turn_m=900), "ease_off"), (FakePage(to_turn_m=80, freeway=True), "ease_off"), (FakePage(to_turn_m=80), "none")]):
        _drive(tmp_path / str(k), page, Said({1: "Which way here?"}), Said({}), pacing=pacing, turns=3)
        assert not [c for c in page.calls if c[1] is not None], (k, page.calls)


def test_on_the_wall_clock_a_request_in_flight_on_the_approach_eases_off_until_it_comes_back(tmp_path):
    page = FakePage(to_turn_m=70)
    _drive(tmp_path, page, Said({}), Said({}, delay_s=0.05), turns=2, wall_clock=True)
    whys = [c[2] for c in page.calls]
    assert "a request in flight on the approach" in whys and "the request answered" in whys, page.calls


# ---- 03 the highway's lane at the gore -----------------------------------------------------------------------------
def _gore_lines():
    # (45 mph on a freeway; the lane call at turn 1, 640 m before the gore as the turn before shows it; the car crosses no lane after; the gore at
    # t 40; the route then 1.6 km longer by the next exit and back)
    out = []
    for k in range(30):
        t = 2.0 * k
        l = _line(k, t, lane=2, lanes=4)
        l["nav"].update(next="take the exit to Bayshore Boulevard", nextInM=max(0, round(600 - 20 * (t - 2))), remainingM=2400 - 20 * k if t < 40 else 4000 - 20 * (k - 20))
        out.append(l)
    out[1]["assistant"]["said"] = "Move over to the right lane now, 2 lanes to cross, for the exit in 0.4 miles."
    return out


def test_a_missed_exit_at_the_gore_is_recorded_with_the_lane_and_its_cost_asked_or_not():
    lines = _gore_lines()
    gore = {"t": 40.0, "at": "L9", "lane": 2, "lanes": 4, "exitLanes": [0], "onlyLanes": [], "side": "right", "asked": None, "went": "through",
            "route": "ramp", "step": {"type": "exit", "text": "take the exit", "inM": 0}, "speedMph": 45}
    log = {"windowM": 30, "windowS": 4, "asked": [], "missed": [], "reroutes": [{"t": 40.5, "why": "off the route", "before": [[0, 0], [0, -2000]]}], "gores": [gore]}
    m = S._turn_window(lines, log)
    (x,) = m["exits"]
    assert (x["what"], x["taken"], x["lane"], x["exit_lanes"], x["lane_not_reached"]) == ("exit", False, 2, [0], True)
    assert x["added_m"] is not None and x["added_km"] == round(x["added_m"] / 1000, 2) and x["added_min"] > 0, x
    (c,) = S._lane_calls(lines, m["exits"])
    assert c["metres_before"] == 640 and c["lanes_said"] == 2 and c["lanes_to_cross"] == 2, c
    assert c["seconds_to_gore"] == 38.0 and c["metres_to_gore"] > 0 and c["missed"] is True
    taken = {**gore, "lane": 0, "went": "ramp"}
    (y,) = S._turn_window(lines, {**log, "gores": [taken]})["exits"]
    assert y["taken"] is True and "added_m" not in y


def test_lanes_to_cross_count_to_the_ramps_lanes_or_out_of_the_lanes_only_for_it():
    ramp = {"route": "ramp", "exit_lanes": [0, 1], "only_lanes": [0], "side": "right"}
    assert [S._lanes_to_cross(n, ramp) for n in (0, 1, 3)] == [0, 0, 2]
    fork = {**ramp, "route": "through"}
    assert [S._lanes_to_cross(n, fork) for n in (0, 1, 3)] == [1, 0, 0]
    left = {"route": "ramp", "exit_lanes": [3], "only_lanes": [], "side": "left"}
    assert [S._lanes_to_cross(n, left) for n in (0, 3)] == [3, 0]


def test_the_pacing_measures_count_every_ease_off_and_why():
    pj = {"pacing": "ease_off", "ease_off_mph": 12, "eases": [
        {"t0": 10.0, "t1": 13.5, "why": "the driver asked", "end": "the reply", "mph": 12, "minMph": 12.0, "stoodFor": []},
        {"t0": 40.0, "t1": 44.0, "why": "a request in flight on the approach; the driver asked", "end": "at the junction", "mph": 12, "minMph": 0.0, "stoodFor": ["a red light"]}]}
    m = S._pacing(pj)
    assert m["ease_offs"] == 2 and m["seconds"] == 7.5
    assert m["by_why"] == {"a request in flight on the approach": 1, "the driver asked": 2}
    assert m["by_end"] == {"at the junction": 1, "the reply": 1} and m["stood_for"] == ["a red light"]
