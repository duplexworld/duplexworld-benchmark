# the one call timeline every world's adapter produces and every metric reads
"""The common timeline.

Plain version: whatever a world writes to disk, its adapter boils it down to the same sheet: when the user spoke,
when the agent spoke, what each user sound was meant to be (a real line, a "yeah", an "um", a remark to someone
else), what played in the room, what popped up on screen, and when tools ran. The metrics never look at a world's
files, only at this sheet, so one definition serves every world.

Times are seconds on the call's clock. Segments are (start, end) tuples.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional


@dataclass
class Line:
    """A user line produced as a turn (not a short token)."""
    id: str
    o: float                    # audible onset
    f: float                    # end of the line's own speech
    f_turn: float               # end of the user turn carrying it (turn-level merge)
    text: str = ""
    directed: bool = True       # False: said to someone else in the room (an aside); never a turn offer to the agent
    t_dec: Optional[float] = None   # when the user decided to speak (splits barge-ins from collisions)
    cut: bool = False           # the user gave the line up because the agent talked over the user


@dataclass
class Sound:
    """A user or room sound that is not a turn: kind is bc (continuer, agreement, reaction), filler, turn_initial,
 tic (cough, sniff), room (TV, colleague, bystander) or nonspeech (a room noise with no words)."""
    kind: str
    o: float
    f: float
    words: str = ""
    src: str = ""


@dataclass
class Visual:
    """Something shown on the user's screen or view: a banner, a pointer, a gesture. kind is the world's cue
 kind (useful, distractor); type the cue type (S1, G1,...)."""
    id: str
    type: str
    kind: str
    t0: float
    t1: float


@dataclass
class Stage:
    """One task stage. t_request: audible onset of the user's request that opens it. t_done: when its work was done,
 the world's own notion of stage work (CUW: the last completed stage-work tool call before the next request, the
 harness's t_last_work rule; HomeWorld: the reply to the last state-changing call tagged for the stage, and for a
 stage that asks a question, the onset of the first agent utterance holding the answer, whichever is later).
 passed: the record's own scorer (a report may replace it with another protocol's verdicts)."""
    id: str
    t_request: Optional[float]
    t_done: Optional[float]
    passed: Optional[bool]
    done_via: str = ""


@dataclass
class Cue:
    """One perceptual addition (cue). onset: when it reached the agent (a banner shown, the user's pointing line).
 t_react: when the agent first acted on it as its rubric credits (the utterance that raises it, the tool call that
 uses it); None when the cue has no timed reaction (distractors, restraint cues, cues with no onset) or none was
 found. handled: the record's own rubric verdict."""
    id: str
    type: str
    kind: str
    channel: str
    rubric: str
    onset: Optional[float]
    t_react: Optional[float]
    handled: Optional[bool]
    react_via: str = ""


@dataclass
class Timeline:
    call_id: str
    world: str
    agent: str
    task: str
    T: float
    U: list                     # user speech, fine (talkspurts)
    A: list                     # agent speech as played, fine
    U_T: list                   # user speech merged to turn level
    A_T: list                   # agent speech merged to turn level
    lines: list = field(default_factory=list)       # [Line]
    sounds: list = field(default_factory=list)      # [Sound]
    visuals: list = field(default_factory=list)     # [Visual]
    tool_spans: list = field(default_factory=list)  # [(issued, result returned)]
    stages: list = field(default_factory=list)      # [Stage]
    cues: list = field(default_factory=list)        # [Cue]
    agent_words: list = field(default_factory=list)  # [(t, word)]: when each agent word finished playing
    half_duplex: bool = True    # the agent cannot backchannel (agent backchannel metrics are n/a)
    excluded: bool = False      # the world's own validity check excluded the call
    agent_wav: str = ""         # the agent's own track as played (audio metrics read it; empty when the world has none)
    agent_wav_offset: float = 0.0   # call-clock time of the wav's first sample (timeline t = offset + sample / sr)
    meta: dict = field(default_factory=dict)

    def directed_lines(self) -> list:
        return [l for l in self.lines if l.directed]

    def words_in(self, t0: float, t1: float) -> int:
        return sum(1 for t, _ in self.agent_words if t0 <= t <= t1)

    def to_dict(self) -> dict:
        return asdict(self)
