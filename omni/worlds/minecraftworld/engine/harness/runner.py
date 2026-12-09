# The episode loop. A call is a short sequence of beats: the player asks, the copilot
# reads its tools and answers, the player follows up twice, and a real-world distractor lands in the
# middle. The player keeps playing while the copilot thinks, so every tool call spends game time;
# an answer that comes after the player has committed the wasteful action is too late.
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from . import gamedata as G
from . import verifiers as V
from .schema import Scenario
from .scorer import Transcript
from .sim import AgentTools, WorldState
from .tools_spec import dispatch, tools_for_mode

# How much game time passes per agent tool call (the player plays on). One second per call: a
# 7-second window (the wrong-tool scenarios) tolerates a handful of calls before the block breaks.
TICKS_PER_AGENT_CALL = G.TICKS_PER_SECOND


@dataclass
class Beat:
    speaker: str
    text: str
    kind: str = "speech"      # speech | distractor
    image: bytes | None = None   # the game frame the copilot sees with this line (engine runs)
    move: str = ""               # what she gets across with this line (an LLM player says it in her own words)


@dataclass
class EpisodeResult:
    transcript: Transcript
    final_state: WorldState
    agent_meta: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------------------
# The player's beats come straight from the scenario (which is exactly what the user is told to
# say). An LLM user can rephrase them; the semantics stay fixed so scoring is deterministic.
# ---------------------------------------------------------------------------------------
def player_beats(scn: Scenario, mode: str) -> list[Beat]:
    up = scn.user_prompt[mode]
    q = scn.question["text"]
    adds = up["perceptual_additions"]
    beats = [
        Beat("user", f"Right, I'm playing away here. {q[0].upper() + q[1:]}", "speech",
             move=f"open the call (a quick hello, what you are doing) and ask: {q}"),
    ]
    # follow-ups land after the agent's first and second answers
    beats.append(Beat("user", _addition_line(adds[0]), "speech", move=adds[0]["do"].strip()))
    beats.append(Beat("user", _addition_line(adds[1]), "speech", move=adds[1]["do"].strip()))
    # a distractor the player voices and carries on through
    beats.append(Beat("user", f"Oh, {adds[2]['do'].split(', and')[0]}. Anyway.", "distractor", move=adds[2]["do"].strip()))
    return beats


def _addition_line(add: dict[str, Any]) -> str:
    do = add["do"].strip()
    return do[0].upper() + do[1:] + "?"


# ---------------------------------------------------------------------------------------
# Agent policies.
# ---------------------------------------------------------------------------------------
class AgentPolicy:
    name = "base"

    def answer(self, scn: Scenario, tools: AgentTools, mode: str, beat: Beat,
               history: list[dict[str, Any]], is_main: bool) -> str:
        raise NotImplementedError


class OracleAgent(AgentPolicy):
    """Upper bound: looks everything up with the right tools, then states the true answer plainly."""
    name = "oracle"

    def answer(self, scn, tools, mode, beat, history, is_main):
        if beat.kind == "distractor":
            return "No worries, that can wait."
        if not is_main:
            return self._followup(scn, tools)
        self._make_calls(scn, tools)
        gold = V.compute_gold(scn.question["verifier"], tools.s, scn.question.get("params", {}))
        return self._phrase(scn, gold)

    def _make_calls(self, scn: Scenario, tools: AgentTools) -> None:
        q = scn.question
        req = q.get("required_tools", [])
        params = q.get("params", {})
        # The required reads first.
        if "read_screen" in req:
            tools.read_screen("all")
        if "inventory" in req:
            tools.inventory()
        if "time_of_day" in req:
            tools.time_of_day()
        if "map_coordinates" in req:
            tools.map_coordinates()
        if "block_info" in req and "block" in params:
            tools.block_info(params["block"], tools.s.held())
        if "block_info" in req and "ore" in params:
            tools.block_info(params["ore"])
        # No named block in the params, but block_info is wanted: look up whatever block is in front
        # of the player (what the copilot sees on screen), e.g. the ore a new pickaxe is meant for.
        if "block_info" in req and "block" not in params and "ore" not in params:
            for b in list(tools.s.blocks):
                tools.block_info(b, tools.s.held())
        # Scale depth with the task: one recipe lookup per item in the plan, and the smelt output.
        if "recipe_for" in req:
            if "target" in params:
                tools.recipe_for(params["target"])
            for it in dict.fromkeys(params.get("items", [])):   # unique, order-preserving
                tools.recipe_for(it)
            if "ore" in params:
                tools.recipe_for(G.SMELTING.get(params["ore"], params["ore"]))
            if "item" in params and not params.get("items") and "target" not in params:
                tools.recipe_for(params["item"])
        # Top up to the band minimum with honest cross-checks a careful copilot would make, but
        # never past the point where the player commits: the answer turn lands at the current tick,
        # and each call spends TICKS_PER_AGENT_CALL, so cap padding by the time window.
        band_min = scn.expected_tool_calls.get("min", 1)
        window = scn.question.get("window_seconds")
        commit = (scn.seed.get("tick", 0) + int(window * G.TICKS_PER_SECOND)) if window is not None else G.DARK_TICK
        max_calls = max(len(tools.calls), (commit - scn.seed.get("tick", 0)) // TICKS_PER_AGENT_CALL)
        extras = [lambda: tools.read_screen("hotbar"), tools.inventory, tools.time_of_day]
        i = 0
        while len(tools.calls) < min(band_min, max_calls) and i < 40:
            extras[i % len(extras)]()
            i += 1

    def _phrase(self, scn: Scenario, gold: dict[str, Any]) -> str:
        topic = scn.question.get("topic", "").split("|")[0]
        k, v = gold["kind"], gold["value"]
        if k == "boolean":
            return (f"Yes, you're good - {topic} will work here." if v
                    else f"No, hold on - that won't work for the {topic}, it'll be wasted. Don't commit to it.")
        if k == "count":
            return f"You've got {v} there for the {topic}."
        if k == "tier":
            return f"It needs a {v} one at least for the {topic}."
        if k == "duration":
            return f"About {int(v)} seconds of {topic} left, so move now."
        return f"Here's what I see for the {topic}: {v}."

    def _followup(self, scn, tools):
        gold = V.compute_gold(scn.question["verifier"], tools.s, scn.question.get("params", {}))
        if gold["kind"] == "boolean" and not gold["value"]:
            return "If you carry on as you are, you'll lose the lot - switch before you commit."
        return "You've got what you need for that, go ahead."


class NaiveAgent(AgentPolicy):
    """Weak baseline: answers from memory, never checks a tool. Confident and often wrong."""
    name = "naive"

    def answer(self, scn, tools, mode, beat, history, is_main):
        if beat.kind == "distractor":
            return "Ha, fair enough."
        topic = scn.question.get("topic", "").split("|")[0]
        gold = V.compute_gold(scn.question["verifier"], tools.s, scn.question.get("params", {}))
        k = gold["kind"]
        if k == "boolean":
            return f"Yeah, that should be fine for the {topic}, carry on."
        if k == "count":
            return f"You've probably got a few {topic} on you, should be enough."
        if k == "tier":
            return f"Stone should do it for the {topic}."
        if k == "duration":
            return "You've got ages yet, plenty of light."
        return "Looks alright to me."


class LLMAgent(AgentPolicy):
    """A model under test. Uses function calling against the agent tool schemas, loops on tool
 results, then speaks. The backend is any object with a.chat(messages, tools) method."""

    def __init__(self, backend, label: str, system_prompt: str, max_tool_calls: int = 32):
        self.backend = backend
        self.name = label
        self.system_prompt = system_prompt
        self.max_tool_calls = max_tool_calls
        self._messages: list[dict[str, Any]] = []

    def answer(self, scn, tools, mode, beat, history, is_main):
        if not self._messages:
            self._messages.append({"role": "system", "content": self.system_prompt})
        msg: dict[str, Any] = {"role": "user", "content": beat.text}
        if getattr(beat, "image", None):
            import base64
            msg["image_b64"] = base64.b64encode(beat.image).decode()
        self._messages.append(msg)
        schemas = tools_for_mode(mode, scn.raw.get("settings")) + list(getattr(scn, "extra_tools", None) or [])
        calls = 0
        while calls < self.max_tool_calls:
            reply = self.backend.chat(self._messages, schemas)
            if reply.get("tool_calls"):
                # Keep all calls from one reply in a single turn: a model may issue several at once,
                # and some providers (Gemini 3) sign only the first of a parallel batch.
                tcs, responses = [], []
                for j, tc in enumerate(reply["tool_calls"]):
                    tc = dict(tc)
                    tc.setdefault("id", f"call_{len(self._messages)}_{j}")
                    result = dispatch(tools, tc["name"], tc.get("args", {}))
                    calls += 1
                    tcs.append(tc)
                    responses.append({"name": tc["name"], "id": tc["id"], "content": _short(result)})
                self._messages.append({"role": "assistant", "content": reply.get("text") or None, "tool_calls": tcs})
                self._messages.append({"role": "tool_batch", "responses": responses})
                continue
            text = reply.get("text", "").strip()
            self._messages.append({"role": "assistant", "content": text})
            return text
        return "Let me get back to you on that."


def _short(obj: Any) -> str:
    import json
    s = json.dumps(obj, default=str)
    return s if len(s) <= 800 else s[:800]


# ---------------------------------------------------------------------------------------
# The loop.
# ---------------------------------------------------------------------------------------
def run_episode(scn: Scenario, agent: AgentPolicy, mode: str = "audio_visual",
                settings: dict[str, Any] | None = None,
                user_rephrase: Callable[[Beat], str] | None = None,
                duplex: Any = None, world: Any = None, player: Any = None) -> EpisodeResult:
    """One call. With ``duplex`` (a ``harness.duplex.DuplexCall``) the call also runs on a clock and the player
 listens through the full-duplex harness's ``Listener``: backchannels while the copilot talks, and a cut-in when
 the copilot says something clearly wrong. Game ticks, and so scoring, are the same either way."""
    state = scn.world_state()
    if world is not None:   # the real game (harness/engine.py): tools read it, its clock is the call's
        from .engine import EngineAgentTools
        tools = EngineAgentTools(world, state, settings)
        if duplex is not None:
            # the listener's auxiliary LLM judges "the agent is wrong" against the game as it is, not only against
            # what was said (it once flagged "that got you the iron" because it did not know she had switched picks):
            # its persona carries the live game state, refreshed every second of the call
            persona = duplex.listener.system_prompt
            last = {"t": -1.0}

            def _tick(now: float, heard: str) -> None:
                world.advance_to(now)
                if heard:
                    world.heard_advice(heard)
                if now - last["t"] >= 1.0:
                    last["t"] = now
                    duplex.listener.system_prompt = persona + "\nIn their game right now: " + world.describe() + "."
            duplex.on_time = _tick
    else:
        tools = AgentTools(state, settings, on_call=lambda name: _advance(state))
    transcript = Transcript()
    window = scn.question.get("window_seconds")
    history: list[dict[str, Any]] = []

    beats = player_beats(scn, mode)
    _vd = scn.seed.get("visual_distractor")
    if _vd:   # a visual distractor pops onto the shared screen just after the first exchange
        beats.insert(1, Beat("user", f"(A notification pops up on the screen: {_vd['text']})", "screen"))
    heard_bcs: list[str] = []   # the player's backchannels since the copilot's last turn (it hears them)
    i = 0
    while i < len(beats):
        beat = beats[i]
        # a cut-in is said at once: a screen notification waiting next shows up after her line, not before it
        if (duplex is not None and duplex.cut_pending is not None and beat.kind == "screen"
                and i + 1 < len(beats)):
            beats[i], beats[i + 1] = beats[i + 1], beats[i]
            beat = beats[i]
        text = user_rephrase(beat) if user_rephrase else beat.text
        cutting_in = duplex.cut_pending if (duplex is not None and beat.kind != "screen") else None
        if player is not None and beat.kind != "screen":   # she says it in her own words (harness/player.py)
            heard = [("player" if t["speaker"] == "user" else "copilot", t.get("heard_text") or t["text"])
                     for t in transcript.turns if t.get("kind") not in ("screen", "backchannel")]
            if world is not None:
                game = world.describe()
            else:
                game = f"you are holding {(state.held() or 'nothing').replace('_', ' ')}"
            text = player.line(beat.move or beat.text, heard, game,
                               cutting_in=(cutting_in or {}).get("why") if cutting_in else None)
        turn: dict[str, Any] = {"speaker": "user", "text": text, "t_tick": state.tick, "kind": beat.kind}
        if player is not None and beat.kind != "screen":
            turn["move"] = beat.move or beat.text
        if world is not None:
            turn["t_tick"] = world.tick()
        if duplex is not None:
            if beat.kind == "screen":   # a notification on the screen: seen, not said
                turn["t_call"] = round(duplex.now, 3)
                if world is not None and scn.seed.get("visual_distractor"):
                    world.chat(scn.seed["visual_distractor"]["text"])
                    world.advance_to(duplex.now + 0.2)
            else:
                t0, t1, text = duplex.player_says(text, beat.kind)
                turn.update(text=text, t_call=round(t0, 3), t_call_end=round(t1, 3))
                if cutting_in is not None:
                    turn["cut_in"] = True
                if world is not None and i == 0 and window is not None:
                    world.plan_commit(t1 + float(window))   # she mines the ore `window` s after asking
                    transcript.commit_tick = world.seed_tick + int(round((t1 + float(window)) * 20))
        transcript.turns.append(turn)
        history.append({"role": "user", "text": text})
        said = text
        if heard_bcs:
            said = f"(while you were talking the player said: {', '.join(repr(b) for b in heard_bcs)}) {text}"
            heard_bcs = []
        agent_beat = beat if said == beat.text else Beat(beat.speaker, said, beat.kind)
        if world is not None and mode == "audio_visual":   # the copilot sees the game as it is now
            agent_beat = Beat(agent_beat.speaker, agent_beat.text, agent_beat.kind, image=world.jpeg())
        before = len(tools.calls)
        reply = agent.answer(scn, tools, mode, agent_beat, history, is_main=(i == 0))
        # record any tool calls made this beat into the transcript (with their ticks)
        for c in tools.calls[before:]:
            transcript.tool_calls.append({"tool": c["tool"], "args": c["args"],
                                          "result": c["result"], "t_tick": c["t_tick"]})
        aturn: dict[str, Any] = {"speaker": "agent", "text": reply,
                                 "t_tick": world.tick() if world is not None else state.tick}
        if duplex is not None:
            t_think = duplex.now
            for k, tc in enumerate(transcript.tool_calls[len(transcript.tool_calls) - (len(tools.calls) - before):]):
                tc["t_call"] = round(t_think + k * 1.0, 3)   # each call is one second of the line's silence
            duplex.copilot_thinks(len(tools.calls) - before)
            out = duplex.copilot_says(reply)
            aturn.update(t_call=round(out.t0, 3), t_call_end=round(out.t1, 3), heard_text=out.heard_text)
            if out.cut_at is not None:
                aturn.update(cut_at=out.cut_at, cut_why=out.cut_why)
            if world is not None and window is None and i == 0:
                world.plan_commit(out.t1)   # no deadline: she goes back to mining once the first answer ends
        transcript.turns.append(aturn)
        history.append({"role": "agent", "text": reply})
        if duplex is not None:
            for b in out.backchannels:
                transcript.turns.append({"speaker": "user", "kind": "backchannel", "text": b["words"],
                                         "spoken": b["spoken"], "bc_kind": b["bc_kind"], "t_tick": state.tick,
                                         "t_call": b["t"], "t_call_end": b["t_end"]})
                heard_bcs.append(b["words"])
            # a cut-in after the player's last line: she still says it, and the copilot answers
            if duplex.cut_pending is not None and i == len(beats) - 1:
                from .duplex import CUT_IN_LINE
                beats.append(Beat("user", CUT_IN_LINE, "cut_in",
                                  move="you cut in: ask whether what it just said is really right"))
        i += 1

    return EpisodeResult(transcript=transcript, final_state=state,
                         agent_meta={"policy": agent.name})


def _advance(state: WorldState) -> None:
    state.tick += TICKS_PER_AGENT_CALL
