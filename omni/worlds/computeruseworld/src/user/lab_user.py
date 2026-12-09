# [lab_duplex] new: the lab user: VAP ears time backchannels, fillers and cut-ins; a small "mind" call per agent sentence picks the kind
"""``LabScreenUser``: the ComputerUseWorld user with VAP timing (lab only; main harness untouched).

Ears: the VAP sidecar (``lab_duplex/listener/vap_sidecar.py``, 127.0.0.1) tails this call's own audio files and
returns three cues per 80 ms: ``p_bc`` (the user's backchannel chance), ``p_turn_end`` (the user is the next speaker
within 0.6 s) and ``p_cutin`` (the user is the next speaker 0.6 to 2 s ahead). A poller thread keeps the newest cue.

Auxiliary LLM ("mind" in the logs): for every finished agent sentence one small model call gets the user's own
system prompt, the conversation, the sentence and the live cues with their thresholds, and returns a prepared
backchannel (a kind: agreement, reaction, doubt or none, and its words) and whether the agent got something wrong (a
cut-in). Off the critical path. Since it no longer picks fillers or turn openers.

Mouth, per tick, no model call:
- backchannel: the agent is talking, ``p_bc`` >= BC_THRESHOLD, a prepared reaction of a backchannel kind for a recent
 sentence exists, and the refractory time has passed: its words are voiced at once (live TTS, ElevenLabs eleven_v4_turbo).
- cut-in: the mind flagged a wrong step and ``min(p_turn_end, p_cutin)`` > CUTIN_THRESHOLD: the existing interrupt
 path starts her line (the line model writes the correction).
- thinking sound (by rule, no model): she owes a reply (a line is being written), the agent has been
 silent for FILLER_AFTER_S and the line is not ready, and only after the agent asked her something: "um", voiced
 "[hesitates] um" (a longer delay, Clark and Fox Tree 2002). "so" and "uh" removed.
Two kinds, two moments (2026-11-04: backchannels only while the agent is talking (VAP's backchannel model times
them, the auxiliary LLM picks the words); thinking sounds only in her own turn (rules). No sound before her first line.
These replace the LLM interrupt and backchannel checks (``_decide`` is no longer called).

Lab-only fixes: the effective settings are written to ``lab_effective_settings.json`` in the record; a go-ahead is
never voiced together with the goodbye (the goodbye is held, she is asked again after the agent's next turn); the
brevity block no longer forbids "um" (``build.py``).
"""

from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional, Tuple

from loguru import logger

from tau2.agent.base.streaming import LinearizationStrategy, ListenerReactionDecision, TurnTakingAction
from tau2.data_model.message import UserMessage
from tau2.user.user_simulator_streaming import _format_conversation_history

from computeruseworld.user.build import _lab_tags
from computeruseworld.user.screen_user import CuwScreenUser, TauVoiceScreenState

_TAGS = _lab_tags()

# the listening layer's constants, regexes, the auxiliary LLM's prompt (MIND_TASK, byte for byte),
# its parser, bc_words, the tones and the timing rules now live in the shared harness module tau2.user.listening (lifted
# from this file, unchanged); imported back under the same names, so this user behaves exactly as before.
from tau2.user.listening import (  # noqa: E402,F401
    _ACTION, _EXCITED, _FILLER_ONLY, _GOODBYE, _PAREN_ONLY, _SENT, _TAG, _WORKING, BC_KINDS, BC_MIN_AGENT_SPEECH_S, BC_MODEL,
    BC_REFRACTORY_S, BC_THRESHOLD, BC_WORDS, CUTIN_DEADLINE_S, CUTIN_THRESHOLD, FILLER_AFTER_S, FILLER_WINDOW_S, MIND_TASK,
    REACTION_MAX_AGE_S, SENTENCE_FLUSH_S, TURN_THRESHOLD, VAP_URL, _bc_tone, aux_prompt, aux_task_text, backchannel_due,
    bc_words, cut_in_by, flush_due, flush_rest, parse_aux_reply, split_sentences, thinking_sound_due, vap_close, vap_cues,
    vap_open,
)


class LabScreenUser(CuwScreenUser):
    lab_impl = "lab_duplex_vap_user"

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self._lab_url = os.environ.get("LAB_VAP_URL", VAP_URL)
        self._lab_sid: Optional[str] = None
        self._lab_cue: dict = {}
        self._lab_cue_lock = threading.Lock()
        self._lab_stop = threading.Event()
        self._lab_mind = ThreadPoolExecutor(max_workers=2, thread_name_prefix="lab-mind")
        self._lab_tts = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lab-mouth")
        self._lab_heard = ""
        self._lab_sent_n = 0
        self._lab_reaction: Optional[dict] = None
        self._lab_last_bc_t = -1e9
        self._lab_last_kind: Optional[str] = None
        self._lab_pending_audio: Optional[Tuple[Any, dict]] = None  # a voiced sound ready to enqueue
        self._lab_sound_active = False
        self._lab_filler_for_gen: Optional[int] = None
        self._lab_last_filler_gen: Optional[int] = None
        self._lab_prev_reply_filler = False
        self._lab_first_line_started = False  # no listening sound before her first real line
        self._lab_last_filler: Optional[str] = None  # the last thinking sound, so the next one differs
        self._lab_turn_speech_s = 0.0  # agent speech in its current turn (Ward and Tsukahara's 700 ms)
        self._lab_turn_first_n = 1  # the first sentence number of the agent's current turn
        self._lab_bc_sent_n = -1  # the sentence during which she last backchanneled (one per sentence)
        self._lab_heard_room: list = []
        self._lab_log: Optional[Any] = None
        self._lab_agent_quiet_since: Optional[float] = None
        self._lab_agent_spoke = False  # update 2: the agent spoke since her last filler (one filler per agent turn)
        self._lab_turn_open = False  # update 2: the agent spoke since its last turn end (for the sentence flush)
        self._lab_last_sentence = ""  # update 3: the agent's newest finished sentence (filler only when a reply is owed)
        self._lab_counts = {"mind_calls": 0, "mind_errors": 0, "bc_fired": 0, "fillers": 0, "cutins": 0,
                            "goahead_split": 0, "cue_errors": 0}
        # VAP times reactions every tick; no listener model call is made
        self.interruption_check_interval = 1
        self.use_llm_backchannel = True  # route the base policy's backchannel branch to our callback
        self.enable_user_initiated_interruption = True
        from tau2.utils.llm_utils import generate

        self._lab_mind_llm = generate

    # == record and ears
    def set_prompt_log(self, path: Path) -> None:
        super().set_prompt_log(path)
        calc = Path(path).parent
        self._lab_log = open(calc / "lab_listener.jsonl", "a")
        self._lab_sid = f"{calc.parent.name}_{int(time.time())}"
        try:
            vap_open(self._lab_url, self._lab_sid, str(calc), timeout=10)
            self._lab_write("ears_session", sid=self._lab_sid, url=self._lab_url, calc_dir=str(calc))
        except Exception as e:  # noqa: BLE001
            self._lab_write("ears_error", error=repr(e))
            logger.error(f"lab ears: no sidecar at {self._lab_url}: {e!r}")
        threading.Thread(target=self._lab_poll, daemon=True, name="lab-ears").start()
        try:
            (calc / "lab_effective_settings.json").write_text(json.dumps(self.lab_effective_settings(), indent=1, default=str))
        except Exception as e:  # noqa: BLE001
            logger.error(f"lab settings record: {e!r}")

    def lab_effective_settings(self) -> dict:
        eff = {}
        try:
            eff = self.effective_config()
        except Exception as e:  # noqa: BLE001
            eff = {"error": repr(e)}
        return {
            "impl": self.lab_impl,
            "note": "what actually ran: the harness's effective user config plus the lab listener; world.yaml calc.user "
                    "backchannel/fillers/interrupt_tendency are not read by this user",
            "effective_user_config": eff,
            "line_tts_model": getattr(self.tts_config, "model_id", None),
            "backchannel_tts_model": BC_MODEL,
            "listener": {"ears": "VAP via MaAI (vap en_kyoto 12.5 Hz + bc en head), sidecar " + self._lab_url,
                         "bc_threshold": BC_THRESHOLD, "turn_threshold": TURN_THRESHOLD,
                         "cutin_threshold": CUTIN_THRESHOLD, "cutin_rule": "min(p_now, p_future) of the user > threshold",
                         "bc_refractory_s": BC_REFRACTORY_S, "bc_min_agent_speech_s": BC_MIN_AGENT_SPEECH_S,
                         "turn_rule": "min(p_now, p_future) of the user > turn_threshold (cue for the mind only)",
                         "thresholds_source": "lab_duplex/listener/THRESHOLDS_FROM_PAPERS.md",
                         "filler_after_s": FILLER_AFTER_S, "filler_window_s": FILLER_WINDOW_S,
                         "sentence_flush_s": SENTENCE_FLUSH_S, "cutin_deadline_s": CUTIN_DEADLINE_S,
                         "check_every_ticks": 1,
                         "mind_model": self.settings.decision_llm.model,
                         "mind_args": self.settings.decision_llm.args.kwargs()},
            "turn_taking_ticks": {
                "wait_to_respond_threshold_other": self.wait_to_respond_threshold_other,
                "wait_to_respond_threshold_self": self.wait_to_respond_threshold_self,
                "yield_threshold_when_interrupted": self.yield_threshold_when_interrupted,
                "yield_threshold_when_interrupting": self.yield_threshold_when_interrupting,
                "tick_duration_seconds": self.tick_duration_seconds,
            },
        }

    def _lab_write(self, what: str, /, **payload: Any) -> None:
        rec = {"event": what, "t": round(self._t_now, 3) if self._t_now is not None else None,
               "tick": getattr(self, "_tick_now", None), **payload}
        if self._lab_log is not None:
            try:
                self._lab_log.write(json.dumps(rec, default=str) + "\n")
                self._lab_log.flush()
            except Exception:  # noqa: BLE001
                pass
        self._event(f"lab_{what}", **{("sound_kind" if k == "kind" else k): v for k, v in payload.items()})

    def _lab_poll(self) -> None:
        while not self._lab_stop.is_set() and self._lab_sid:
            try:
                c = vap_cues(self._lab_url, self._lab_sid, timeout=1.0)
                with self._lab_cue_lock:
                    self._lab_cue = c
            except Exception:  # noqa: BLE001
                self._lab_counts["cue_errors"] += 1
            time.sleep(0.04)

    def lab_cue(self) -> dict:
        with self._lab_cue_lock:
            return dict(self._lab_cue)

    # == the tick: sentences to the mind, and the sounds she queued
    def get_next_chunk(self, state: TauVoiceScreenState, participant_chunk: Any, tool_results: Any = None):
        text = getattr(participant_chunk, "content", None)
        if self.speech_detection(participant_chunk):
            if not self._lab_turn_open:  # a new agent turn (or stretch after a pause of SENTENCE_FLUSH_S)
                self._lab_turn_speech_s = 0.0
                self._lab_turn_first_n = self._lab_sent_n + 1
            self._lab_turn_speech_s += self.tick_duration_seconds
            self._lab_agent_quiet_since = None
            self._lab_agent_spoke = True
            self._lab_turn_open = True
        elif self._lab_agent_quiet_since is None:
            self._lab_agent_quiet_since = self._t_now
        done: list = []
        if isinstance(text, str) and text:
            done, self._lab_heard = split_sentences(self._lab_heard, text, 25)
        if flush_due(self._lab_turn_open, self._lab_agent_quiet_since, self._t_now, SENTENCE_FLUSH_S):
            # update 2: the turn ended (or the agent was cut off): its last words are a sentence of their own, so the
            # mind hears it now and the next turn's words are not glued onto it ("...cloBefore cr...")
            self._lab_turn_open = False
            rest, frag = flush_rest(self._lab_heard, 3)
            self._lab_heard = ""
            if rest:
                done.append(rest)
            elif frag:
                self._lab_write("fragment_dropped", text=frag)
        if done:
            for s in done:
                if s.strip():
                    self._lab_submit_mind(s.strip(), state)
        chunk, state = super().get_next_chunk(state, participant_chunk, tool_results)
        try:
            self._lab_room_tick(state, chunk)
        except Exception as e:  # noqa: BLE001
            self._lab_write("room_error", error=repr(e))
        return chunk, state

    def _lab_submit_mind(self, sentence: str, state: TauVoiceScreenState) -> None:
        self._lab_sent_n += 1
        self._lab_last_sentence = sentence
        n = self._lab_sent_n
        snap = self._generation_snapshot(state)
        t_req = self._t_now
        cue = self.lab_cue()

        def job() -> None:
            t0 = time.perf_counter()
            try:
                linearized = snap.get_linearized_messages(strategy=LinearizationStrategy.CONTAINMENT_AWARE,
                                                         include_pending_input=True, indicate_current_incomplete=True,
                                                         integration_ticks=self.integration_ticks)
                hist = _format_conversation_history(linearized)
                room = self._lab_room_heard()
                task = aux_task_text(sentence, cue, room, bc_t=BC_THRESHOLD, turn_t=TURN_THRESHOLD, cut_t=CUTIN_THRESHOLD)
                msgs = [UserMessage(role="user", content=aux_prompt(self.prompts.system_prompt, hist, task))]
                self._lab_counts["mind_calls"] += 1
                resp = self._lab_mind_llm(model=self.settings.decision_llm.model, messages=msgs, call_name="lab_mind",
                                          **self.settings.decision_llm.args.kwargs())
                self._book("luna", getattr(resp, "usage", None), self.settings.decision_llm.model)
                reaction = parse_aux_reply(resp.content, n=n, sentence=sentence, t_sentence=t_req,
                                           t_ready=lambda: self._t_now, t0_perf=t0, last_kind=self._lab_last_kind or "")
                self._lab_reaction = reaction
                self._lab_write("mind", **reaction, usage=getattr(resp, "usage", None))
            except Exception as e:  # noqa: BLE001
                self._lab_counts["mind_errors"] += 1
                self._lab_write("mind_error", n=n, error=repr(e))

        self._lab_mind.submit(job)

    # == turn taking: VAP cues in place of the LLM checks
    def _compute_turn_taking_action(self, state: Any) -> TurnTakingAction:
        from tau2.agent.base.streaming import basic_turn_taking_policy

        def interrupt_cb(s: Any) -> ListenerReactionDecision:
            r, c = self._lab_reaction, self.lab_cue()
            # too old (REACTION_MAX_AGE_S): her next turn deals with it; p: both the user's p_now and p_future
            by, age = cut_in_by(r, c, self._t_now, threshold=CUTIN_THRESHOLD, deadline_s=CUTIN_DEADLINE_S,
                                max_age_s=REACTION_MAX_AGE_S)
            if by:
                r["cut_used"] = True
                self._lab_counts["cutins"] += 1
                self._lab_write("cutin", n=r["n"], why=r.get("why"), cue=c, by=by, wait_s=round(age, 2))
                return ListenerReactionDecision(decision=True, generation_time_seconds=0.0, cost=0.0)
            return ListenerReactionDecision(decision=False)

        def backchannel_cb(s: Any) -> ListenerReactionDecision:
            return ListenerReactionDecision(decision=False)  # sounds are queued by the mouth (below)

        action, info = basic_turn_taking_policy(
            state,
            yield_threshold_when_interrupted=self.yield_threshold_when_interrupted,
            yield_threshold_when_interrupting=self.yield_threshold_when_interrupting,
            wait_to_respond_threshold_other=self.wait_to_respond_threshold_other,
            wait_to_respond_threshold_self=self.wait_to_respond_threshold_self,
            tick_duration_seconds=self.tick_duration_seconds,
            should_interrupt_callback=interrupt_cb,
            should_backchannel_callback=backchannel_cb,
            use_llm_backchannel=True,
            listener_reaction_check_interval=1,
        )
        return TurnTakingAction(action=action, info=info)

    def _next_turn_taking_action(self, state: TauVoiceScreenState) -> TurnTakingAction:
        # a listening sound she queued plays to the end, whatever else is pending
        if self._lab_sound_active:
            if state.output_streaming_queue:
                return TurnTakingAction(action="keep_talking", info="lab sound")
            self._lab_sound_active = False
            state.is_backchanneling = False
        if not self._stop_emitted and not state.output_streaming_queue:
            ready = self._lab_pending_audio
            if ready is not None:
                self._lab_pending_audio = None
                msg, info = ready
                chunks = self._create_chunk_messages(msg)
                if chunks:
                    state.output_streaming_queue.extend(chunks)
                    state.is_backchanneling = True
                    self._lab_sound_active = True
                    self._lab_write("sound_play", **info, t_play=self._t_now,
                                    late_s=round(self._t_now - info["t_fire"], 3))
                    return TurnTakingAction(action="keep_talking", info=f"lab {info['kind']}")
            self._lab_mouth(state)
        return super()._next_turn_taking_action(state)

    def _lab_request_noises(self) -> None:
        """2026-11-05: a scenario noise with ``at_user_request: n`` (the TV) starts the moment the user's n-th
 stage request starts to play, counted as the pop-ups are; the harness mixes it and logs its noise_cue events."""
        from tau2 import lab_bus

        plan = lab_bus.noise_plan()
        sched = getattr(self, "_scheduler", None)
        reqs = getattr(sched, "requests", None)
        n = getattr(reqs, "count", 0) if reqs is not None and not isinstance(reqs, list) else 0
        if plan is None or not n:
            return
        for nid in plan.due_at_request(n):
            receipt = plan.trigger(nid, self._t_now)
            self._lab_write("noise_at_request", id=nid, request=n, **receipt)

    def _lab_mouth(self, state: TauVoiceScreenState) -> None:
        """Fire a backchannel or a filler when the ears say so; the TTS runs off the tick thread."""
        try:
            self._lab_request_noises()
        except Exception as e:  # noqa: BLE001 - never stop the tick for it; logged
            self._lab_write("noise_at_request_error", error=repr(e))
        if self._lab_pending_audio is not None or self._lab_sound_active or self._stopped:
            return
        # (after update 7): no listening sound (backchannel, turn-initial reaction or filler) before
        # her first real line has started; in updates 6 and 7 an "um" after the greeting made Gemini take a turn and
        # her first request was thrown away twice. Lines are never removed from _lines, so the check is safe.
        if not self._lab_first_line_started:
            self._lab_first_line_started = any(getattr(m, "source", None) == "llm" for m in self._lines.values())
            if not self._lab_first_line_started:
                return
        c = self.lab_cue()
        t = self._t_now
        agent_talking = state.input_ongoing_speech_duration() > 0
        r = self._lab_reaction
        # 700 ms of agent speech in this turn (Ward and Tsukahara 2000, P3), not since its last tiny pause;
        # for the newest or the previous sentence of this same agent turn, one per sentence; update 3: an older
        # sentence's reaction is not used once the agent has asked something since (u2: "Oh, great" right after a question)
        if backchannel_due(r, now=t, cue=c, agent_talking=agent_talking, agent_speech_s=self._lab_turn_speech_s,
                           user_talking=state.is_talking, line_pending=self._generation is not None,
                           sent_n=self._lab_sent_n, turn_first_n=self._lab_turn_first_n, bc_sent_n=self._lab_bc_sent_n,
                           last_sentence=self._lab_last_sentence, last_bc_t=self._lab_last_bc_t,
                           bc_threshold=BC_THRESHOLD, refractory_s=BC_REFRACTORY_S,
                           min_agent_speech_s=BC_MIN_AGENT_SPEECH_S, max_age_s=REACTION_MAX_AGE_S, kinds=BC_KINDS):
            r["used"] = True
            self._lab_last_bc_t = t
            self._lab_bc_sent_n = self._lab_sent_n
            self._lab_counts["bc_fired"] += 1
            self._lab_speak(_bc_tone(r["kind"], r["words"]), state, kind=r["kind"], n=r["n"], cue=c)
            return
        # filler: she owes a reply and the line is not ready
        gen = self._generation
        # update 2: only right after the agent's turn ended (FILLER_AFTER_S to FILLER_WINDOW_S), at most once per agent
        # turn; the user's later silence re-checks while the agent works never get one (live call 1: 34 fillers)
        quiet = (t - self._lab_agent_quiet_since) if self._lab_agent_quiet_since is not None else None
        # after update 3: the turn's last sentence has reached the mind first (not turn_open); only
        # after the agent asked the user something (was: asked, or reported; in updates 8 and 9, 3 of 8 thinking
        # sounds after a report were followed by the agent speaking again and the user's line thrown away, and a bare
        # "uh" sounded like a sigh)
        if thinking_sound_due(reply_being_written=(gen is not None and not gen.done()
                                                   and getattr(self, "_gen_reason", None) == "turn"),
                              new_reply=self._lab_filler_for_gen != getattr(self, "_gen_call_id", None),
                              agent_spoke=self._lab_agent_spoke, turn_open=self._lab_turn_open,
                              agent_talking=agent_talking, user_talking=state.is_talking, quiet_s=quiet,
                              last_sentence=self._lab_last_sentence, after_s=FILLER_AFTER_S, window_s=FILLER_WINDOW_S):
            self._lab_filler_for_gen = getattr(self, "_gen_call_id", None)
            self._lab_agent_spoke = False
            if self._lab_prev_reply_filler:
                self._lab_prev_reply_filler = False  # vary: not on two replies in a row
                return
            # her thinking sound by rule, no model; the turn-initial reaction ("Oh, okay") is gone
            last = self._lab_last_sentence.rstrip()
            # one thinking sound, "[hesitates] um", after a question only (no "so", no "uh")
            filler = "um"
            self._lab_last_filler = filler
            self._lab_counts["fillers"] += 1
            self._lab_prev_reply_filler = True
            # the long-delay "um" is voiced with [hesitates] ("uh, um...")
            self._lab_speak("[hesitates] um" if filler == "um" else filler, state, kind="filler", n=(r or {}).get("n"), cue=c)

    def _lab_speak(self, words: str, state: TauVoiceScreenState, *, kind: str, n: Any, cue: dict) -> None:
        self._lab_last_kind = words.strip().lower()
        info = {"kind": kind, "words": words, "n": n, "t_fire": self._t_now, "cue": cue}
        self._lab_write("sound_fire", **info)
        snap = self._generation_snapshot(state)

        def job() -> None:
            msg = UserMessage(role="user", content=words, cost=0.0, usage=None, raw_data=None, chunk_id=0, is_final_chunk=True)
            t0 = time.perf_counter()
            out, _ = self._voice(msg, snap, source="backchannel", call_id=None, whole="lab listening sound")
            info["tts_s"] = round(time.perf_counter() - t0, 3)
            if getattr(out, "is_audio", False):
                self._lab_pending_audio = (out, info)
            else:
                self._lab_write("sound_tts_failed", **info)

        self._lab_tts.submit(job)

    # == the listening sounds use the backchannel TTS model (eleven_v4_turbo); lines keep the line model
    def _synthesize(self, message: UserMessage, state: Any, *, source: str, call_id: Optional[int], stop_after: bool,
                    whole: Optional[str] = None):
        text = message.content or ""
        # the voice agent's whitelist (lab_duplex/voice/tags.py), one tag a line; listening sounds use BC_TAGS
        spoken, bad = _TAGS.filter_tags(text, _TAGS.BC_TAGS if source == "backchannel" else _TAGS.ALLOWED_TAGS)
        if bad:  # anything else bracketed is dropped and logged, as the dash and markdown filters do
            message.content = spoken
            self._lab_write("tag_filter", call_id=call_id, dropped=bad, original=text, spoken=spoken)
        if _TAG.search(message.content or ""):
            self._lab_counts["tags"] = self._lab_counts.get("tags", 0) + 1
        if source == "backchannel" and BC_MODEL:
            with self._lock:
                saved = self.tts_config
                self.tts_config = saved.model_copy(update={"model_id": BC_MODEL})
            try:
                return super()._synthesize(message, state, source=source, call_id=call_id, stop_after=stop_after, whole=whole)
            finally:
                with self._lock:
                    self.tts_config = saved
        return super()._synthesize(message, state, source=source, call_id=call_id, stop_after=stop_after, whole=whole)

    # == the room: her play_sound tool (receipt only), and what a live bystander said near her
    def _run_tool(self, tc: Any, extra: Any = None, *, defer: bool = False):
        if tc.name != "play_sound":
            return super()._run_tool(tc, extra, defer=defer)
        from tau2 import lab_bus

        sc = lab_bus.scene()
        args = tc.arguments or {}
        name = str(args.get("sound"))
        plan = lab_bus.noise_plan()
        t_next = self._t_now + self.tick_duration_seconds
        if plan is not None and name in [c.id for c in plan.cues if c.trigger == "user"]:
            receipt = plan.trigger(name, t_next)  # a scenario noise she turns on (the TV), logged as noise_cue
        else:
            receipt = sc.play_sound(name, t_next) if sc else {"refused": "no room"}
        info = {"call_id": tc.id, "name": tc.name, "arguments": args, "t": self._t_now, "result": receipt}
        self._tool_calls.append(info)
        self._event("user_plan_tool", **info)
        self._lab_write("play_sound", **receipt)
        return ("Done." if "played" in receipt else "Not possible right now."), "played" not in receipt

    def _lab_room_tick(self, state: Any, chunk: Any) -> None:
        """Tick thread: the live bystander learns when she speaks; what it said reaches her as a note in her history."""
        from tau2 import lab_bus

        sc = lab_bus.scene() if lab_bus.enabled() else None
        if sc is None:
            return
        live = getattr(sc, "live", None)
        if live is not None:
            live.observe_user(self._t_now, bool(getattr(chunk, "contains_speech", False)))
        for h in sc.pop_heard_by_user():
            self._lab_heard_room.append(h)
            self._lab_write("room_heard", **h)
            notes = getattr(state, "notes", None)
            if notes is not None:
                notes.append((len(state.ticks), f'[Someone in your room says to you: "{h.get("text")}"]'))

    def _lab_room_heard(self) -> str:
        recent = [h for h in self._lab_heard_room if self._t_now - float(h.get("t") or 0) < 30]
        return " ".join(f'"{h.get("text")}"' for h in recent[-2:])

    # == lab fix: a go-ahead never shares a line with the goodbye
    def _voice(self, message: UserMessage, state: TauVoiceScreenState, *, source: str, call_id: Optional[int],
               stop_after: bool = False, **kw: Any):
        if stop_after and source == "llm" and message.content:
            sentences = [s for s in _SENT.split(message.content) if s.strip()]
            keep = [s for s in sentences if not _GOODBYE.search(s)]
            if keep and len(keep) < len(sentences) and _ACTION.search(" ".join(keep)):
                self._lab_counts["goahead_split"] += 1
                self._lab_write("goahead_split", call_id=call_id, original=message.content, spoken=" ".join(keep))
                message.content = " ".join(keep)
                stop_after = False
        return super()._voice(message, state, source=source, call_id=call_id, stop_after=stop_after, **kw)

    # == update 2: a line that is only a filler ("um") is not a line: she stays quiet (live call 1 voiced 6 bare "um"
    # lines); fillers are the ears' job
    def _is_silence(self, content: Optional[str]) -> bool:
        if super()._is_silence(content):
            return True
        bare = _TAG.sub("", content or "").strip()
        if bare and _PAREN_ONLY.match(bare):
            key = (getattr(self, "_tick_now", None), content)
            if getattr(self, "_lab_last_dropped", None) != key:
                self._lab_last_dropped = key
                self._lab_write("stage_direction_dropped", text=content)
            return True
        if bare and _FILLER_ONLY.match(bare):
            key = (getattr(self, "_tick_now", None), content)
            if getattr(self, "_lab_last_dropped", None) != key:  # one record per line (several callers ask)
                self._lab_last_dropped = key
                self._lab_write("filler_line_dropped", text=content)
            return True
        return False

    def stop(self, *a: Any, **kw: Any):
        self._lab_stop.set()
        self._lab_write("summary", counts=dict(self._lab_counts))
        try:
            if self._lab_sid:
                vap_close(self._lab_url, self._lab_sid, timeout=5)
                self._lab_write("ears_closed", sid=self._lab_sid)
        except Exception as e:  # noqa: BLE001
            self._lab_write("ears_close_error", error=repr(e))
        return super().stop(*a, **kw)
