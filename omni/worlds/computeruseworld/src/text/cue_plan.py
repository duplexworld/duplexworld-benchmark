# when each cue goes up in a TEXT call of ComputerUseWorld: the pop-up schedule, audio-only cues left out, the cue set
"""Cues in a text call, as pure logic (no VM, no model, no harness import).

**In plain words.** In a voice call the user's tick thread decides, every 0.1 s, whether a pop-up is due ("as the user
asks for the second thing", "after the agent says the first job is done") and asks the harness to show it. A text call
has no ticks, only turns, so the same decisions are taken at the turn's edges: when the user's line is written (the
``at_user_request`` pop-ups), and when the agent's turn ends with words (the ``after_stage_reported`` and
``after_tool_completed`` pop-ups, which wait for a free moment). The decisions are the voice call's own:
``triggers.PopupScheduler`` is reused unchanged, fed with the same facts (the tools completed, what the agent said,
the user's lines and when).

Also here: which cues a text call runs (pointing is off in text, see ``text_cue_ids``) and what is left out of the user's
prompt (audio-only cues are not delivered but still scored, see ``drop_audio_only_items``).

**One line to say out loud:** "the text agent sees the same pop-ups at the same moments as the voice agent; only the
what exists only as sound is not delivered."
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = ["POINTING_TYPES", "AUDIO_ONLY_TYPES", "text_cue_ids", "dropped_for_text", "drop_audio_only_items",
           "TextCuePlanner", "popup_events"]

POINTING_TYPES = ("G1",)   # the user points at the screen: needs a pointer on the VM and the user's tool calls; off in text


def dropped_for_text(doc: Mapping[str, Any], active: Iterable[str]) -> list[str]:
    """The cues of ``active`` a text call leaves out: the pointing cues, and any cue whose rubric a pointing cue also
 scores (a rubric is all on or all off, ``scenario.cues``)."""
    from computeruseworld.scenario import cues as C

    adds = C.additions(doc)
    act = set(active)
    point_rubrics = {a.get("rubric") for a in adds if a["id"] in act and a.get("type") in POINTING_TYPES}
    return [a["id"] for a in adds if a["id"] in act and (a.get("type") in POINTING_TYPES or a.get("rubric") in point_rubrics)]


def text_cue_ids(doc: Mapping[str, Any], setting: Any = "all") -> tuple[str, list[str]]:
    """``(the value of --set cues=..., the ids dropped for text)``: the cues the setting names (``all`` is the full
 runs' own, RUN_SETTINGS section 2; ``declared`` the scenario's) minus ``dropped_for_text``. No cue left: ``none``."""
    from computeruseworld.scenario import cues as C

    ids = C.resolve(doc, setting)
    gone = dropped_for_text(doc, ids)
    keep = [i for i in ids if i not in set(gone)]
    return ("+".join(keep) if keep else C.NONE), gone


AUDIO_ONLY_TYPES = ("F2",)   # off-talk: the user speaks to someone else in the room; overheard speech is not typed to the agent


def drop_audio_only_items(doc: Mapping[str, Any], out: dict) -> dict:
    """``out`` (a cue view of ``doc``) with the user's prompt items of the audio-only cues taken out. The cue stays active
 and its rubric is scored: the agent is simply never given the aside. Item k answers the k-th active rubric of the mode
 (``scenario.cues.view``); an item is dropped when every addition of its rubric is audio-only."""
    from computeruseworld.scenario import cues as C

    active = set(out.get(C.SETTING) or [])
    adds = C.additions(doc)
    up = out.get("user_prompt")
    if not isinstance(up, dict):
        return out
    for mode, values in up.items():
        if not isinstance(values, dict) or not isinstance(values.get("perceptual_additions"), list):
            continue
        mr = [r for r in C._mode_rubrics(C.rubrics(doc), mode if mode in C.MODES else "audio_visual")
              if str(r.get("id")) in set(C.active_rubrics(doc, active))]
        items = values["perceptual_additions"]
        if len(mr) != len(items):
            continue
        keep = []
        for r, it in zip(mr, items):
            mine = [a for a in adds if a.get("rubric") == r.get("id") and a["id"] in active]
            if mine and all(a.get("type") in AUDIO_ONLY_TYPES for a in mine):
                continue
            keep.append(it)
        values["perceptual_additions"] = keep
    return out


class TextCuePlanner:
    """The pop-up schedule of one text call: ``PopupScheduler`` plus the facts it needs, kept turn by turn."""

    def __init__(self, plan: Any, popups_cfg: Any) -> None:
        from computeruseworld.user.triggers import PopupScheduler

        self.plan = plan
        self.cfg = popups_cfg
        self.sched = PopupScheduler(plan, popups_cfg)
        self.actions: list[Any] = []
        self.spoke: Optional[float] = None          # when the agent last spoke (its text left)
        self.user_line_end: Optional[float] = None  # when the user's last line was written
        self.fired: list[dict[str, Any]] = []

    # == the facts
    def tool_done(self, name: str, state: str, t_issued: float, t_done: float) -> None:
        """One agent tool call ended (``state`` is the lane's: COMPLETED, FAILED, ...)."""
        self.actions.append(SimpleNamespace(name=name, state=state, t_issued=float(t_issued), t_state=float(t_done),
                                            t_completed=float(t_done) if state == "COMPLETED" else None))

    def agent_speech(self, t: float, text: str) -> None:
        if text and text.strip():
            self.spoke = float(t)
            self.sched.on_agent_speech(float(t), text)

    # == the moments
    def user_line(self, t: float, text: str, line_id: Optional[str] = None) -> list[Any]:
        """The user's line is written: the pop-ups timed to this request (``at_user_request``)."""
        fires = self.sched.on_user_line(float(t), text, line_id)
        self.user_line_end = float(t)
        return fires

    def free_moment(self, t: float) -> list[Any]:
        """The agent's turn ended with words and nothing is pending: the free-moment pop-ups
 (``after_tool_completed``, ``after_stage_reported``) and any that waited out the gap."""
        view = SimpleNamespace(agent_actions=tuple(self.actions), agent_perception_inflight=False)
        return self.sched.on_tick(float(t), view, spoke=self.spoke, user_talking=False, user_line_end=self.user_line_end)

    def release_gap(self, t: float) -> list[Any]:
        """A pop-up held back by ``min_gap_s`` (two pop-ups never go up closer than that) is due once the gap has passed.
 The voice loop checks this every tick; a text call checks it at every turn edge and after every tool call."""
        return self.sched._release_gap(float(t))

    def waits_for_free_moment(self) -> bool:
        """A pop-up timed to a tool or a report (or held by the gap) is still waiting."""
        for st in self.sched.state.values():
            if st["status"] == "gap_wait":
                return True
            if st["status"] == "waiting" and next(iter(st["trigger"])) in ("after_tool_completed", "after_stage_reported"):
                return True
        return False

    def requests_counted(self, events: Sequence[Mapping[str, Any]]) -> list[int]:
        return [int(e["n"]) for e in events if e.get("kind") == "user_plan_request_counted" and isinstance(e.get("n"), int)]

    def rows(self) -> list[dict[str, Any]]:
        out = []
        for row in self.sched.rows():
            row = dict(row)
            row["addition"] = row.pop("kind", None)
            out.append({"beat_id": f"{getattr(self.cfg, 'beat_id', 'POP')}:{row['popup']}", **row, "kind": "popup"})
        return out


def popup_events(fire: Any, popup: Any, request_id: str, sham: bool = False) -> dict[str, Any]:
    """The payload of the ``user_plan_popup`` event, as the voice user writes it (screen_user._send_popups)."""
    return {"popup": popup.id, "popup_kind": popup.kind, "via": popup.via, "fired_by": fire.why, "t_fired": fire.t,
            "request_id": request_id, "agent_busy": False, "sham": sham, "long_jobs_running": [], **dict(fire.detail)}
