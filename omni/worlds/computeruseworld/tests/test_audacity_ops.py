# offline tests of the audacity backend: times, the command catalog, macros and undo counts, every tool op on a fake Audacity
"""src/vm/app_ops/audacity.py without a VM: Audacity's scripting pipe is a fake that keeps a small project (tracks,
clips, labels) and answers GetInfo as Audacity 3.7.8 does; the X display and AT-SPI are faked where an op needs them."""
import json
import os
import re

import pytest

from computeruseworld.vm.app_ops import audacity as aud
from computeruseworld.vm.app_ops import core

# == the fake Audacity
COMMANDS = {  # a slice of Audacity 3.7.8's GetInfo Commands (ids, parameters, enums), as measured on the VM
    "Select": {"Start": "double", "End": "double", "RelativeTo": ["ProjectStart", "Project", "ProjectEnd",
                                                                  "SelectionStart", "Selection", "SelectionEnd"],
               "High": "double", "Low": "double", "Track": "double", "TrackCount": "double",
               "Mode": ["Set", "Add", "Remove"]},
    "SetPreference": {"Name": "string", "Value": "string", "Reload": "bool"},
    "GetPreference": {"Name": "string"},
    "GetInfo": {"Type": ["Commands", "Menus", "Preferences", "Tracks", "Clips", "Envelopes", "Labels", "Boxes",
                         "Selection"], "Format": ["JSON", "LISP", "Brief"]},
    "Import2": {"Filename": "string"},
    "Export2": {"Filename": "string", "NumChannels": "int"},
    "SaveProject2": {"Filename": "string", "AddToHistory": "bool"},
    "SetProject": {"Name": "string", "Rate": "double"},
    "SetLabel": {"Label": "int", "Text": "string", "Start": "double", "End": "double", "Selected": "bool"},
    "SetClip": {"At": "double", "Start": "double", "Name": "string"},
    "NoiseReduction": {},
    "Silence": {},
    "FadeIn": {},
    "FadeOut": {},
    "Amplify": {"Ratio": "double", "AllowClipping": "bool"},
    "Normalize": {"PeakLevel": "double", "ApplyVolume": "bool", "RemoveDcOffset": "bool", "StereoIndependent": "bool"},
    "LoudnessNormalization": {"StereoIndependent": "bool", "LUFSLevel": "double", "RMSLevel": "double",
                              "DualMono": "bool", "NormalizeTo": "int"},
    "TruncateSilence": {"Threshold": "double", "Action": ["Truncate Detected Silence", "Compress Excess Silence"],
                        "Minimum": "double", "Truncate": "double", "Compress": "double", "Independent": "bool"},
}
MENUS = ["Delete", "Trim", "Split", "Undo", "Redo", "SelectAll", "SelectNone", "FitInWindow", "AddLabel",
         "NewLabelTrack", "Macro_AssistantStep", "DefaultPlayStop"]


class FakeAudacity(object):
    """The broker plus Audacity: answers commands like Audacity 3.7.8 and keeps the project."""

    def __init__(self, tracks=None):
        self.sent = []
        self.st = {}
        self.tracks = tracks if tracks is not None else [
            {"name": "vo_raw", "kind": "wave", "start": 0.0, "end": 10.0, "channels": 1}]
        self.labels = []   # (t0, t1, text) on the label track
        self.macros = []
        self.fail = set()
        self.prefs = {}

    # Transport's interface
    def command(self, cmd, timeout=20.0):
        self.sent.append(cmd)
        name, params = aud.parse_command(cmd)
        body, ok = self._run(name, params)
        return {"ok": True, "body": body, "finished_ok": ok and name not in self.fail}

    def get(self, key):
        return self.st.get(key)

    def set_state(self, key, value):
        self.st[key] = value
        return {"ok": True}

    def state(self):
        return {k: v for k, v in self.st.items() if k != "catalog"}

    def push_undo(self, n):
        self.st.setdefault("undo_stack", []).append(n)
        return {"ok": True}

    def pop_undo(self):
        st = self.st.setdefault("undo_stack", [])
        return st.pop() if st else None

    # Audacity
    def _run(self, name, p):
        if name == "GetInfo":
            t = p.get("Type")
            if t == "Commands":
                return json.dumps([{"id": k, "params": [
                    {"key": a, "type": v if isinstance(v, str) else "enum", **({"enum": v} if isinstance(v, list)
                                                                               else {})} for a, v in ps.items()]}
                    for k, ps in COMMANDS.items()]), True
            if t == "Menus":
                return json.dumps([{"id": m} for m in MENUS]), True
            if t == "Tracks":
                return json.dumps(self._tracks()), True
            if t == "Clips":
                return json.dumps([{"track": i, "start": t["start"], "end": t["end"]}
                                   for i, t in enumerate(self._tracks()) if t["kind"] == "wave"]), True
            if t == "Labels":
                lt = [i for i, t in enumerate(self._tracks()) if t["kind"] == "label"]
                return json.dumps([[lt[0], [[a, b, c] for a, b, c in sorted(self.labels)]]] if lt else []), True
            return "[]", True
        if name == "Import2":
            base = os.path.splitext(os.path.basename(p["Filename"]))[0]
            self.tracks.append({"name": base, "kind": "wave", "start": 0.0, "end": 8.0, "channels": 2})
            return "", True
        if name in ("Export2", "SaveProject2"):
            with open(p["Filename"], "w") as f:
                f.write("audio")
            return "", True
        if name == "GetPreference":
            return self.prefs.get(p["Name"], ""), p["Name"] in self.prefs
        if name == "SetPreference":
            self.prefs[p["Name"]] = p.get("Value")
            return "", True
        if name == "Macro_AssistantStep":
            path = os.path.join(aud.macro_dir(), aud.MACRO_NAME + ".txt")
            lines = [l for l in open(path).read().splitlines() if l.strip()]
            self.macros.append(lines)
            for line in lines:
                n, ps = aud.parse_command(line)
                aud.check_parts(n, ps, aud._CAT.get("cat"))
                if n == "NewLabelTrack":
                    self.tracks.append({"name": "Labels 1", "kind": "label"})
                if n == "SetLabel":
                    sel = getattr(self, "_sel", (0.0, 0.0))
                    self.labels.append((sel[0], sel[1], ps["Text"]))
                if n == "Select":
                    self._sel = (float(ps["Start"]), float(ps["End"]))
            return "", True
        return "", True

    def _tracks(self):
        return [dict(t) for t in self.tracks]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = FakeAudacity()
    monkeypatch.setattr(aud, "TRANSPORT", f)
    (tmp_path / "Macros").mkdir()
    monkeypatch.setenv("CUW_AUDACITY_MACROS", str(tmp_path / "Macros"))
    monkeypatch.setattr(aud, "audacity_version", lambda: (3, 7, 8))
    monkeypatch.setattr(aud, "SESSION_STATE", str(tmp_path / "session.json"))
    monkeypatch.setattr(aud, "_audacity_pid", lambda: 4242)
    monkeypatch.setattr(aud, "_main_window", lambda wins=None: {"id": 1, "title": "vo_raw", "rect": [0, 0, 1920, 1080]})
    aud._CAT.clear()
    return f


def run(op, args):
    """The op through the real dispatcher (lock, argument check, receipt shaping)."""
    d = core.DEFAULT
    return d.handle({"op": op, "args": args})


# == pure helpers
@pytest.mark.parametrize("v,want", [(12.5, 12.5), ("12.5", 12.5), ("0:12.5", 12.5), ("00:00:12.500", 12.5),
                                    ("1:02:03.5", 3723.5), ("2 s", 2.0), ("1m 30s", 90.0), ("start", 0.0)])
def test_parse_time(v, want):
    assert aud.parse_time(v) == pytest.approx(want)


@pytest.mark.parametrize("v", [True, "soon", "1:2:3:4", -1, "1.5:30"])
def test_parse_time_refuses(v):
    with pytest.raises(aud.OpError) as e:
        aud.parse_time(v)
    assert e.value.code == "bad_argument"


def test_parse_time_end():
    assert aud.parse_time("end", end_value=9.5) == 9.5
    with pytest.raises(aud.OpError):
        aud.parse_time("end")


def test_render_and_parse_round_trip():
    pipe = aud.render("Select", {"Start": 1, "End": 2.5, "Mode": "Set", "RelativeTo": "ProjectStart"})
    assert pipe == "Select: Start=1 End=2.5 Mode=Set RelativeTo=ProjectStart"
    macro = aud.render("Amplify", {"Ratio": 2, "AllowClipping": False}, macro=True)
    assert macro == 'Amplify:Ratio="2" AllowClipping="0"'
    assert aud.parse_command(macro) == ("Amplify", {"Ratio": "2", "AllowClipping": "0"})
    assert aud.render("FadeIn") == "FadeIn:"


def test_quote_value_refuses_a_double_quote():
    with pytest.raises(aud.OpError):
        aud.quote_value('say "hi"')


def test_catalog_checks_refuse_what_audacity_would_answer_with_a_message_box():
    cat = aud.compact_catalog([{"id": k, "params": [{"key": a, "type": v if isinstance(v, str) else "enum",
                                                      **({"enum": v} if isinstance(v, list) else {})}
                                                     for a, v in ps.items()]} for k, ps in COMMANDS.items()],
                              [{"id": m} for m in MENUS], (3, 7, 8))
    aud.check_parts("Select", {"Start": "1", "Mode": "Set"}, cat)
    aud.check_parts("Delete", {}, cat)
    for name, params in (("Nope", {}), ("Select", {"Bogus": "1"}), ("Select", {"Mode": "Toggle"}),
                         ("Select", {"Start": "soon"}), ("Amplify", {"AllowClipping": "maybe"}),
                         ("Delete", {"At": "1"})):
        with pytest.raises(aud.OpError) as e:
            aud.check_parts(name, params, cat)
        assert e.value.code == "internal"


def test_undo_steps_pushed_inside_a_macro_follow_the_version():
    cat3 = {"commands": {"SetLabel": {}, "SetClip": {}}, "menus": ["AddLabel", "Split"], "version": [3, 7, 8]}
    cat2 = dict(cat3, version=[2, 4, 2])
    assert aud.pushes_own_step("AddLabel", cat3) and aud.pushes_own_step("Split", cat2)
    assert aud.pushes_own_step("SetLabel", cat3) and not aud.pushes_own_step("SetLabel", cat2)
    assert not aud.pushes_own_step("SetClip", cat3)


def test_insert_silence_steps_split_move_and_fill():
    clips = [{"track": 0, "start": 0.0, "end": 10.0}]
    steps = aud.insert_silence_steps(clips, [0], 4.0, 2.0)
    names = [n for n, _ in steps]
    assert names[:2] == ["Select", "Split"]
    moved = [p for n, p in steps if n == "SetClip"]
    assert moved == [{"At": 7.0, "Start": 6.0}]
    assert names[-1] == "Silence"
    sel = [p for n, p in steps if n == "Select"][-1]
    assert (sel["Start"], sel["End"]) == (4.0, 6.0)


def test_insert_silence_at_the_end_generates_it_there():
    steps = aud.insert_silence_steps([{"track": 0, "start": 0.0, "end": 5.0}], [0], 5.0, 3.0)
    assert [n for n, _ in steps] == ["Select", "Silence"]


def test_label_steps_new_track_and_numbering():
    ts = [{"name": "vo_raw", "kind": "wave"}]
    steps, n = aud.label_steps(ts, [], 2.0, 2.0, "Intro")
    assert [s[0] for s in steps] == ["NewLabelTrack", "Select", "AddLabel", "SetLabel"]
    assert n == 0 and steps[-1][1] == {"Label": 0, "Text": "Intro"}
    ts.append({"name": "Labels 1", "kind": "label"})
    steps, n = aud.label_steps(ts, [(1, [(0.0, 0.0, "A"), (5.0, 5.0, "B")])], 3.0, 3.0, "C")
    assert n == 1 and steps[-1][1]["Label"] == 1


def test_range_args():
    assert aud.range_args({"start": "1", "end": "end"}, 10.0) == (1.0, 10.0)
    assert aud.range_args({}, 10.0, need=False) == (0.0, 10.0)
    for a in ({"start": 3, "end": 2}, {"start": 11, "end": 12}, {"start": 1}):
        with pytest.raises(aud.OpError):
            aud.range_args(a, 10.0)


def test_time_to_x_and_rulers():
    panel = [0, 100, 1800, 900]
    x0 = aud.time_to_x(0.0, 10.0, panel, 150, 0)
    x10 = aud.time_to_x(10.0, 10.0, panel, 150, 0)
    assert x0 < aud.time_to_x(5.0, 10.0, panel, 150, 0) < x10
    assert aud.time_to_x(5.0, 10.0, panel, 150, 0) == pytest.approx((x0 + x10) / 2.0)
    ts = [{"kind": "wave", "channels": 2}, {"kind": "wave", "channels": 1}, {"kind": "label"}]
    rulers = [[0, 10, 30, 50], [0, 52, 30, 90], [0, 100, 30, 150]]  # 3.x: no ruler for the label track
    assert aud.rulers_for(ts, rulers, 0) == [0, 10, 30, 90]
    assert aud.rulers_for(ts, rulers, 1) == [0, 100, 30, 150]


def test_ready_state_and_wait_ready(monkeypatch):
    main = {"id": 1, "title": "vo_raw", "rect": [0, 0, 100, 100]}
    monkeypatch.setattr(aud, "_main_window", lambda wins=None: main if wins else None)
    assert aud.ready_state([{"title": "Audacity is starting up...", "rect": [0, 0, 5, 5]}]) == "starting"
    assert aud.ready_state([]) == "none"
    assert aud.ready_state([main]) == "ready"
    seen = iter([[{"title": "Audacity is starting up..."}], [main]])
    monkeypatch.setattr(aud, "_audacity_windows", lambda: next(seen))
    monkeypatch.setattr(aud, "_audacity_pid", lambda: 7)
    monkeypatch.setattr(aud, "process_age_s", lambda pid: 3.0)
    slept = []
    assert aud.wait_ready(sleep=slept.append) is True
    assert slept[-1] == aud.READY_GRACE_S
    monkeypatch.setattr(aud, "_audacity_windows", lambda: [{"title": "Audacity is starting up..."}])
    t = iter(range(100))
    with pytest.raises(aud.OpError) as e:
        aud.wait_ready(timeout=3, clock=lambda: next(t), sleep=lambda s: None)
    assert "starting up" in e.value.message


def test_reduction_arg_and_the_field_after_its_label():
    assert aud.reduction_arg(None) is None and aud.reduction_arg("12 dB") == 12.0
    for v in (-1, 49, True, "loud"):
        with pytest.raises(aud.OpError):
            aud.reduction_arg(v)
    kids = [("label", "Noise reduction (dB):"), ("text", ""), ("slider", ""), ("label", "Sensitivity:"),
            ("text", "")]
    assert aud.nr_field_after(kids) == 1
    assert aud.nr_field_after([("label", "Sensitivity:"), ("text", "")]) is None


# == tool ops on the fake
def test_ops_are_registered_with_locate_and_snapshot():
    names = {r["name"] for r in core.op_table() if r["app"] == "audacity"}
    for v in ("import_audio", "edit_range", "adjust_volume", "fade", "reduce_noise", "truncate_silence",
              "add_label", "export_audio", "locate", "snapshot", "undo"):
        assert "audacity." + v in names


def test_first_op_reads_the_catalog_and_turns_off_the_music_import_question(fake):
    rep = run("audacity.fade", {"direction": "in", "start": "0", "end": "2", "track": "vo_raw"})
    assert rep["ok"], rep
    sets = [c for c in fake.sent if c.startswith("SetPreference")]
    assert any("MusicFileImportSettingChoice" in c and 'Value="No"' in c for c in sets)
    assert any("MusicFileImportOnExistingProjectSettingChoice" in c and "DoNothing" in c for c in sets)
    n = len(sets)
    run("audacity.fade", {"direction": "out", "start": "8", "end": "end", "track": "vo_raw"})
    assert len([c for c in fake.sent if c.startswith("SetPreference")]) == n  # once per session


def test_fade_runs_one_macro_and_records_one_undo_step(fake):
    rep = run("audacity.fade", {"direction": "out", "start": "8", "end": "end", "track": "vo_raw"})
    assert rep["receipt"]["summary"] == "Faded out track vo_raw from 8 to 10 s."
    assert fake.macros[-1] == ["FadeOut:"]
    sel = [c for c in fake.sent if c.startswith("Select:")][-1]
    assert sel == "Select: Start=8 End=10 RelativeTo=ProjectStart Track=0 TrackCount=1 Mode=Set"
    assert fake.sent.index(sel) < fake.sent.index("Macro_AssistantStep:")
    assert rep["detail"]["undo_steps"] == 1 and fake.st["undo_stack"][-1] == 1
    assert set(rep["receipt"]) == {"summary", "id"}


def test_edit_range_delete_is_a_menu_command(fake):
    rep = run("audacity.edit_range", {"action": "delete", "start": "3", "end": "5", "track": "vo_raw"})
    assert rep["ok"] and "Delete:" in fake.sent
    assert rep["receipt"]["summary"] == "Deleted 3 to 5 s on track vo_raw."


def test_edit_range_errors_name_the_problem(fake):
    rep = run("audacity.edit_range", {"action": "delete", "start": "3", "end": "5", "track": "nope"})
    assert rep["error"]["code"] == "not_found"
    rep = run("audacity.edit_range", {"action": "cut", "start": "3", "end": "5"})
    assert rep["error"]["code"] == "bad_argument"


def test_adjust_volume_methods(fake):
    rep = run("audacity.adjust_volume", {"method": "amplify", "value_db": 6, "track": "vo_raw"})
    assert rep["ok"] and fake.macros[-1][-1].startswith("Amplify:Ratio=\"1.995")
    run("audacity.adjust_volume", {"method": "normalize_peak", "value_db": -1})
    assert 'ApplyVolume="1"' in fake.macros[-1][-1]   # 3.x's name for 2.x's ApplyGain
    run("audacity.adjust_volume", {"method": "normalize_loudness", "value_db": -16})
    assert 'LUFSLevel="-16"' in fake.macros[-1][-1]
    rep = run("audacity.adjust_volume", {"method": "normalize_peak", "value_db": 3})
    assert rep["error"]["code"] == "bad_argument"


def test_reduce_noise_first_run_profiles_by_script(fake, monkeypatch):
    monkeypatch.setattr(aud, "_gui_noise_profile", lambda timeout=12.0: pytest.fail("no window on the first run"))
    rep = run("audacity.reduce_noise", {"track": "vo_raw", "noise_start": "0.1", "noise_end": "1.4"})
    assert rep["ok"], rep
    assert "NoiseReduction:" in fake.sent and fake.macros[-1][-1] == "NoiseReduction:"
    assert rep["detail"]["profile_by"] == "script" and rep["detail"]["reduce_by"] == "script"
    assert "by 6 dB" in rep["receipt"]["summary"]


def test_reduce_noise_later_profiles_through_the_window_and_another_amount_through_atspi(fake, monkeypatch):
    run("audacity.reduce_noise", {"track": "vo_raw", "noise_start": "0.1", "noise_end": "1.4"})
    calls = []
    monkeypatch.setattr(aud, "_gui_noise_profile", lambda timeout=12.0: calls.append("profile") or "xlib")

    def gui_reduce(db, timeout=None):
        calls.append(("reduce", db))
        aud._UNDO[0] += 1
        aud._save_session_state(nr_db=float(db))
        return "atspi"
    monkeypatch.setattr(aud, "_gui_reduce", gui_reduce)
    rep = run("audacity.reduce_noise", {"track": "vo_raw", "noise_start": "0.1", "noise_end": "1.4",
                                        "reduction_db": 12, "start": "2", "end": "end"})
    assert rep["ok"], rep
    assert calls == ["profile", ("reduce", 12.0)]
    assert rep["receipt"]["summary"] == ("Reduced noise on track vo_raw from 2 to 10 s by 12 dB, with the noise "
                                         "profile from 0.1 to 1.4 s.")
    # the window now holds 12 dB, so the same amount runs by script
    rep = run("audacity.reduce_noise", {"track": "vo_raw", "noise_start": "0.1", "noise_end": "1.4",
                                        "reduction_db": 12})
    assert rep["detail"]["reduce_by"] == "script" and calls[-1] == "profile"
    rep = run("audacity.reduce_noise", {"track": "vo_raw", "noise_start": "0.1", "noise_end": "1.4",
                                        "reduction_db": 60})
    assert rep["error"]["code"] == "bad_argument"


class Desk(object):
    """A fake X desktop: windows, the one in front, and every key pressed with the window that was in front."""

    def __init__(self, wins, front, stubborn=()):
        self.wins, self.front, self.stubborn, self.keys, self.closed = list(wins), front, set(stubborn), [], []

    def install(self, monkeypatch):
        monkeypatch.setattr(aud, "_wm_windows", lambda: [dict(w) for w in self.wins])
        monkeypatch.setattr(aud, "active_window", lambda: self.front)
        monkeypatch.setattr(aud, "_activate", self.activate)
        monkeypatch.setattr(aud, "_xkeys", self.key)
        monkeypatch.setattr(aud, "close_window", self.close)
        monkeypatch.setattr(aud.time, "sleep", lambda s: None)

    def activate(self, wid):
        if wid not in self.stubborn:
            self.front = wid

    def key(self, combo):
        self.keys.append((self.front, combo))
        if combo == aud.NR_SHORTCUT and self.front == 1:
            self.wins.append({"id": 5, "title": aud.NR_DIALOG_TITLE, "wm_class": "audacity.Audacity",
                              "rect": [600, 300, 1200, 800]})
            self.front = 5
        if combo == aud.NR_PROFILE_KEY and self.front == 5:
            self.close(5)
        return "xlib"

    def close(self, wid):
        self.closed.append(wid)
        self.wins = [w for w in self.wins if w["id"] != wid]
        if self.front == wid:
            self.front = 1


REAL_MAIN_WINDOW = aud._main_window
MAIN = {"id": 1, "title": "vo_raw", "wm_class": "audacity.Audacity", "rect": [0, 0, 1920, 1080]}
USERS = {"id": 9, "title": "marrowind_ad.mlt - Shotcut", "wm_class": "shotcut.Shotcut", "rect": [0, 0, 1920, 1080]}


def test_bring_to_front_refuses_when_the_window_stays_behind(monkeypatch):
    d = Desk([MAIN, USERS], front=9, stubborn={1})
    d.install(monkeypatch)
    t = iter(range(100))
    with pytest.raises(aud.OpError) as e:
        aud.bring_to_front(1, "Audacity's window", clock=lambda: next(t) * 0.5, sleep=lambda s: None)
    assert e.value.effect == "none" and "nothing was pressed" in e.value.message
    d2 = Desk([MAIN, USERS], front=9)
    d2.install(monkeypatch)
    assert aud.bring_to_front(1, "Audacity's window") == 9 and d2.front == 1
    assert aud.give_front_back(9, 1) is True and d2.front == 9
    assert aud.give_front_back(42, 1) is False  # the earlier window is gone


def test_a_second_profile_presses_keys_only_into_audacity_and_gives_the_front_back(fake, monkeypatch):
    monkeypatch.setattr(aud, "_main_window", REAL_MAIN_WINDOW)  # the real one, on a fake desktop
    d = Desk([MAIN, USERS], front=9)
    d.install(monkeypatch)
    monkeypatch.setattr(aud, "_atspi_nr_window", lambda timeout=5.0: (_ for _ in ()).throw(
        aud.OpError("unavailable", "no AT-SPI here")))
    aud._save_session_state(nr_profiled=True)
    rep = run("audacity.reduce_noise", {"track": "vo_raw", "noise_start": "0.1", "noise_end": "1.4"})
    assert rep["ok"], rep
    assert d.keys == [(1, aud.NR_SHORTCUT), (5, aud.NR_PROFILE_KEY)]   # each key into its own window
    assert d.front == 9 and rep["detail"]["front"]["given_back"] is True   # the user's window is in front again
    assert rep["detail"]["profile_by"] == "xlib+key"
    # Audacity does not come to the front: refused before any key, nothing changed
    d2 = Desk([MAIN, USERS], front=9, stubborn={1})
    d2.install(monkeypatch)
    monkeypatch.setattr(aud, "FRONT_WAIT_S", 0.0)
    rep = run("audacity.reduce_noise", {"track": "vo_raw", "noise_start": "0.1", "noise_end": "1.4"})
    assert rep["error"]["code"] == "app_error" and rep["effect"] == "none" and d2.keys == []


def test_any_op_gives_the_front_back_when_audacity_took_it(fake, monkeypatch):
    """Audacity 3.7.8 raises itself on the first command after a macro effect (seen live): the op that sees it
 gives the front back to the window that had it when the op began; a front Audacity already had is left alone."""
    d = Desk([MAIN, USERS], front=9)
    d.install(monkeypatch)
    monkeypatch.setattr(aud, "_main_window", REAL_MAIN_WINDOW)
    real = fake.command

    def stealing(command, timeout=None):
        d.front = 1
        return real(command, timeout) if timeout is not None else real(command)
    monkeypatch.setattr(fake, "command", stealing)
    rep = run("audacity.fade", {"direction": "in", "start": "0", "end": "2", "track": "vo_raw"})
    assert rep["ok"], rep
    assert d.front == 9 and rep["detail"]["front"]["given_back"] is True
    d.front = 1  # Audacity in front at the start: nothing to give back
    rep = run("audacity.fade", {"direction": "out", "start": "8", "end": "end", "track": "vo_raw"})
    assert rep["ok"] and "front" not in rep["detail"] and d.front == 1


def test_the_profile_button_is_pressed_through_atspi_when_it_can(monkeypatch):
    d = Desk([MAIN, USERS], front=9)
    d.install(monkeypatch)
    pressed = []

    class Btn(object):
        name = "Get Noise Profile"

        def getRoleName(self):
            return "push button"

        def queryAction(self):
            outer = self

            class A(object):
                def doAction(self, i):
                    pressed.append(outer.name)
                    d.close(5)
            return A()

    monkeypatch.setattr(aud, "_atspi_nr_window", lambda timeout=5.0: "win")
    monkeypatch.setattr(aud, "_atspi_find", lambda node, pred, depth=12: (Btn(), None) if pred(Btn()) else (None, None))
    assert aud._gui_noise_profile() == "xlib+atspi"
    assert pressed == ["Get Noise Profile"] and d.keys == [(1, aud.NR_SHORTCUT)]
    aud._FRONT["start"] = 9   # what _begin records
    assert aud._give_front_back()["given_back"] is True and d.front == 9
    assert aud._give_front_back() is None   # once per op


def test_add_label_on_a_new_label_track(fake):
    rep = run("audacity.add_label", {"text": "Intro", "start": "0"})
    assert rep["ok"], rep
    assert fake.macros[-1][0] == "NewLabelTrack:" and fake.macros[-1][-1] == 'SetLabel:Label="0" Text="Intro"'
    assert rep["detail"]["undo_steps"] == 4   # the macro, NewLabelTrack, AddLabel, SetLabel (3.7.8)
    rep = run("audacity.add_label", {"text": "Second", "start": "3", "end": "4"})
    assert rep["ok"] and rep["detail"]["undo_steps"] == 3


def test_truncate_silence_parameters(fake):
    rep = run("audacity.truncate_silence", {"threshold_db": -40, "min_silence_s": 0.5, "keep_s": 0.2})
    assert rep["ok"]
    line = fake.macros[-1][-1]
    assert line.startswith("TruncateSilence:") and 'Threshold="-40"' in line and 'Truncate="0.2"' in line
    rep = run("audacity.truncate_silence", {"min_silence_s": 0.2, "keep_s": 0.5})
    assert rep["error"]["code"] == "bad_argument"


def test_import_and_export(fake, tmp_path):
    src = tmp_path / "music.wav"
    src.write_bytes(b"RIFF")
    rep = run("audacity.import_audio", {"path": str(src)})
    assert rep["receipt"]["summary"] == "Imported music.wav into Audacity as track music."
    out = tmp_path / "mix.wav"
    rep = run("audacity.export_audio", {"path": str(out), "sample_rate": 22050})
    assert rep["ok"] and out.exists()
    assert "SetProject: Rate=22050" in fake.sent and "SelectAll:" in fake.sent
    assert rep["receipt"]["summary"].endswith("(stereo at 22050 Hz).")   # music is stereo in the fake
    assert run("audacity.export_audio", {"path": str(tmp_path / "x.aiff2")})["error"]["code"] == "bad_argument"
    assert run("audacity.export_audio", {"path": "/no/such/dir/x.wav"})["error"]["code"] == "not_found"
    assert run("audacity.import_audio", {"path": "relative.wav"})["error"]["code"] == "bad_argument"


def test_save_project_replaces_another_projects_file_but_not_its_own(fake, tmp_path, monkeypatch):
    stale = tmp_path / "proj.aup3"
    for f in ("proj.aup3", "proj.aup3-wal", "proj.aup3-shm"):
        (tmp_path / f).write_text("old")
    monkeypatch.setattr(aud, "open_by_audacity", lambda p: False)
    rep = run("audacity.export_audio", {"path": str(stale)})
    assert rep["ok"] and sorted(rep["detail"]["replaced"]) == ["proj.aup3", "proj.aup3-shm", "proj.aup3-wal"]
    monkeypatch.setattr(aud, "open_by_audacity", lambda p: True)
    rep = run("audacity.export_audio", {"path": str(stale)})
    assert rep["ok"] and rep["detail"]["replaced"] == []
    rep = run("audacity.export_audio", {"path": str(tmp_path / "old.aup")})
    assert rep["error"]["code"] == "bad_argument" and ".aup3" in rep["error"]["message"]


def test_undo_takes_back_the_steps_of_the_last_call(fake):
    run("audacity.add_label", {"text": "Intro", "start": "0"})
    run("audacity.fade", {"direction": "in", "start": "0", "end": "1"})
    fake.sent.clear()
    run("audacity.undo", {})
    assert fake.sent.count("Undo:") == 1
    run("audacity.undo", {})
    assert fake.sent.count("Undo:") == 5   # 1, then the label's 4


def test_snapshot_is_for_the_checker_not_the_agent(fake):
    rep = run("audacity.snapshot", {})
    assert rep["ok"] and rep["receipt"]["tracks"][0]["name"] == "vo_raw" and "clips" in rep["receipt"]
    spec = core.DEFAULT.ops["audacity.snapshot"]
    assert spec.internal and spec.cls == "read"


def test_receipts_never_carry_audio_content(fake):
    rep = run("audacity.fade", {"direction": "in", "start": "0", "end": "1"})
    assert set(rep["receipt"]) == {"summary", "id"}
    assert re.match(r"^aud-[0-9a-f]{6}$", rep["receipt"]["id"])


def test_ambiguity_carries_no_count_and_undo_is_internal():
    # "more than one track is named", no count the agent should read off the screen; no undo tool
    import re as _re
    from computeruseworld.vm.app_ops import audacity as _a, core as _core
    ts = [{"name": "vo", "kind": "wave"}, {"name": "VO", "kind": "wave"}]
    with pytest.raises(_a.OpError) as e:
        _a.find_track(ts, "vo")
    assert e.value.code == "ambiguous" and not _re.search(r"\d", e.value.message)
    rows = {r["name"]: r for r in _core.op_table()}
    assert rows["audacity.undo"]["internal"] is True and rows["audacity.select"]["internal"] is True


def test_play_is_an_agent_tool_and_changes_nothing(fake, monkeypatch):
    """2026-10-21: an editing task must involve listening, so audacity.play is an agent tool. It selects the
 stretch and presses Play/Stop (DefaultPlayStop), stops a running playback first, and makes no undo step."""
    rows = {r["name"]: r for r in core.op_table()}
    assert rows["audacity.play"]["internal"] is False and rows["audacity.play"]["class"] == "view"
    state = {"playing": False}
    monkeypatch.setattr(aud, "_playing", lambda: state["playing"])
    monkeypatch.setattr(aud, "PLAY_START_S", 0)
    fake.sent.clear()
    rep = run("audacity.play", {"start": 1, "end": 3})
    assert rep["ok"]
    assert fake.sent[-1] == "DefaultPlayStop:" and fake.sent.count("DefaultPlayStop:") == 1
    assert any(c.startswith("Select:") and "Start=1" in c and "End=3" in c for c in fake.sent)
    assert "1 to 3 s" in rep["receipt"]["summary"] and "shared screen's audio" in rep["receipt"]["summary"]
    assert rep["detail"]["undo_steps"] == 0 and not any(c.startswith(("Undo", "Delete", "Silence")) for c in fake.sent)
    state["playing"] = True
    fake.sent.clear()
    run("audacity.play", {})
    assert fake.sent.count("DefaultPlayStop:") == 2   # stopped first, then started
    fake.sent.clear()
    assert run("audacity.play", {"stop": True})["receipt"]["summary"] == "Stopped the playback."
    assert fake.sent.count("DefaultPlayStop:") == 1
    state["playing"] = False
    fake.sent.clear()
    assert run("audacity.play", {"stop": True})["receipt"]["summary"] == "Nothing was playing."
    assert "DefaultPlayStop:" not in fake.sent
    assert run("audacity.play", {"start": 5, "end": 2})["error"]["code"] == "bad_argument"
