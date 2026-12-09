# fakes and a tick driver for the ComputerUseWorld user tests (no model, TTS or VM is ever called)
"""Shared pieces of the ``CuwScreenUser`` tests, after SheetsWorld's ``tests/sheets_user_kit.py``.

``ScriptedLine`` stands in for ``generate_multimodal`` and ``ScriptedDecision`` for ``generate``; ``SyncExecutor``
makes a generation finish when it is submitted. ``build_user`` builds the user through the world's builder with a
fake runtime config (the harness bridge, has not given the world a ``calc`` section yet). ``Driver`` runs ticks
the way the calc runtime does: ``observe_harness`` then ``get_next_chunk``, then it drains requests and events.
"""

from __future__ import annotations

import io
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional, Sequence

from tau2.data_model.message import AssistantMessage, ToolCall
from tau2.desktop.types import UserFrame
from tau2.orchestrator.calc_types import AgentActionView, HarnessAck, TriggerView, WorldFlags

WORLD = Path(__file__).resolve().parents[1]
TICK_S = 0.2


def fake_cfg(tick_s: float = TICK_S) -> Any:
    """The parts of the runtime config the user builder reads (``cfg.calc.user``, ``cfg.calc.run.tick_s``)."""
    tts = SimpleNamespace(output="pcm_16000", provider="elevenlabs", model="eleven_flash_v2_5",
                          fish_local=SimpleNamespace(voice="none"))
    return SimpleNamespace(calc=SimpleNamespace(user=SimpleNamespace(persona_voice=None, user_persona=None, tts=tts),  # voice policy: no voice named
                                                run=SimpleNamespace(tick_s=tick_s)))


def open_scenario(sid: str, settings: Sequence[str] = ("cues=all",)) -> Any:
    """The call for ``sid``. Every cue is on by default: these tests are about the user's behaviour, and the scenario
 files now switch some cues off, which would silently remove the lines they test."""
    from tau2.desktop.call import activate_call, open_call

    call = open_call(WORLD, sid, list(settings))
    activate_call(call)
    return call


def jpeg_bytes(seed: int = 0, size: tuple[int, int] = (192, 108)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, (seed * 7 % 255, 80, 120)).save(buf, format="JPEG")
    return buf.getvalue()


def frame(seq: int, t: float) -> UserFrame:
    return UserFrame(seq=seq, t_capture=t, jpeg=jpeg_bytes(seq), changed_vs_prev=True)


def action(action_id: str, name: str, state: str, t_issued: float, t_state: float,
           t_completed: Optional[float] = None) -> AgentActionView:
    return AgentActionView(action_id=action_id, name=name, state=state, t_issued=t_issued, t_state=t_state,
                           t_completed=t_completed, held_until=None, held_by_request=None)


def ack(request_id: str, status: str, t: float, detail: Optional[str] = None) -> HarnessAck:
    return HarnessAck(request_id=request_id, status=status, t=t, action_id=None, held_until=None, detail=detail)


def view(tick: int, *, actions: Sequence[AgentActionView] = (), acks: Sequence[HarnessAck] = (), interaction_open: bool = False) -> TriggerView:
    return TriggerView(
        t_s=round(tick * TICK_S, 6), tick=tick, agent_actions=tuple(actions), user_actions=(),
        harness_acks=tuple(acks), agent_perception_inflight=False, t_last_perception_response=None,
        agent_turn_complete_t=None, world=WorldFlags(active_sheet=None, dialog_open=False, cursor_xy_norm=None),
        agent_interaction_open=interaction_open,
    )


def agent_chunk(text: Optional[str] = None) -> AssistantMessage:
    """One sanitized agent chunk (what the user hears): text means voiced."""
    return AssistantMessage(role="assistant", content=text, contains_speech=text is not None, is_audio=False,
                            chunk_id=0, is_final_chunk=True)


def reply(content: Optional[str] = None, tool: Optional[tuple[str, dict]] = None, call_id: str = "call_1") -> AssistantMessage:
    tcs = [ToolCall(id=call_id, name=tool[0], arguments=tool[1])] if tool else None
    return AssistantMessage(role="assistant", content=content, tool_calls=tcs, cost=0.0,
                            usage={"prompt_tokens": 10, "completion_tokens": 3}, generation_time_seconds=0.05)


class ScriptedLine:
    """``generate_multimodal`` stand-in: ``script`` is a list of replies (or callables of the request)."""

    def __init__(self, script: Sequence[Any] = ()) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, model: str, messages: list[dict], tools: Any = None, call_name: Any = None, **kw: Any) -> Any:
        self.calls.append({"model": model, "messages": messages, "tools": tools, "call_name": call_name, "kw": kw})
        if not self.script:
            return reply(None)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item(messages) if callable(item) else item


class ScriptedDecision:
    def __init__(self, answer: Optional[Callable[[str, str], str]] = None) -> None:
        self.answer = answer or (lambda kind, prompt: "NO")
        self.calls: list[dict[str, Any]] = []

    def __call__(self, model: str, messages: list, call_name: Optional[str] = None, **kw: Any) -> Any:
        prompt = messages[0].content
        kind = (call_name or "").replace("_decision", "")
        self.calls.append({"model": model, "prompt": prompt, "call_name": call_name, "kw": kw})
        return AssistantMessage(role="assistant", content=self.answer(kind, prompt), generation_time_seconds=0.01,
                                usage={"prompt_tokens": 5, "completion_tokens": 1}, cost=0.0)


class SyncExecutor:
    def submit(self, fn: Callable[..., Any], *args: Any, **kw: Any) -> Future:
        f: Future = Future()
        try:
            f.set_result(fn(*args, **kw))
        except BaseException as e:  # noqa: BLE001
            f.set_exception(e)
        return f

    def shutdown(self, wait: bool = True, cancel_futures: bool = False) -> None:
        pass


def build_user(sid: str, line: ScriptedLine, decision: Optional[ScriptedDecision] = None, *,
               overrides: Optional[dict] = None, regions: Optional[dict] = None, tts: Any = None):
    """A ``CuwScreenUser`` for scenario ``sid`` built through the world's builder with every service faked, set up
 and initialised."""
    from tau2.desktop.tts import FakeTTS
    from tau2.desktop.user import UserBuildContext
    from tau2.orchestrator.calc_types import CalcSeeds, UserArmFlags, UserSeedSlots

    from computeruseworld.user.build import build_user as builder

    call = open_scenario(sid)
    tts = tts or FakeTTS(ms_per_char=20.0, lead_ms=40.0, trail_ms=80.0)
    ctx = UserBuildContext(
        call=call, cfg=fake_cfg(), seed_slots=_slots(UserSeedSlots), sham_flags=_flags(UserArmFlags),
        seeds=CalcSeeds.derive(300, f"cuw__{sid}", sid),
    )
    user = builder(ctx, line_llm=line, decision_llm=decision or ScriptedDecision(), tts_backend=tts,
                   inserts_backend=tts, settings_overrides={"speech_inserts_enabled": False, **(overrides or {})},
                   env={"DWO_KEY_FILE": ""})
    user._user_executor = SyncExecutor()
    plan = user.setup(regions or {})
    state = user.get_init_state()
    return user, state, plan


def _slots(cls: Any) -> Any:
    """Seed slots the harness's context needs (the ComputerUseWorld user does not read them)."""
    return cls(seed="cuw", notification=True)


def _flags(cls: Any) -> Any:
    return cls()


@dataclass
class Tick:
    k: int
    chunk: Any
    requests: list
    events: list


@dataclass
class Driver:
    """Runs the calc runtime's per-tick order against the user."""

    user: Any
    state: Any
    k: int = 0
    ticks: list[Tick] = field(default_factory=list)
    frame_every: int = 10

    def step(self, heard: Optional[str] = None, *, actions: Sequence[AgentActionView] = (),
             acks: Sequence[HarnessAck] = (), interaction_open: bool = False) -> Tick:
        frames = (frame(self.k // self.frame_every, self.k * TICK_S),) if self.k % self.frame_every == 0 else ()
        self.user.observe_harness(view(self.k, actions=actions, acks=acks, interaction_open=interaction_open), frames)
        chunk, self.state = self.user.get_next_chunk(self.state, agent_chunk(heard))
        t = Tick(self.k, chunk, self.user.take_harness_requests(), self.user.take_events())
        self.ticks.append(t)
        self.k += 1
        return t

    def run(self, n: int, heard: Optional[str] = None, **kw: Any) -> list[Tick]:
        return [self.step(heard, **kw) for _ in range(n)]

    def until(self, pred: Callable[[Tick], bool], limit: int = 400, heard: Optional[str] = None, **kw: Any) -> Tick:
        for _ in range(limit):
            t = self.step(heard, **kw)
            if pred(t):
                return t
        raise AssertionError(f"condition not met within {limit} ticks")

    def events(self, kind: Optional[str] = None) -> list[dict]:
        return [e for t in self.ticks for e in t.events if kind is None or e["kind"] == kind]

    def requests(self, kind: Optional[str] = None) -> list:
        return [r for t in self.ticks for r in t.requests if kind is None or r.kind == kind]
