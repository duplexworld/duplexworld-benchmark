# scripted Gemini behaviours for the offline smoke and the falsification table (VALIDATION 9.1; C-2, C-30)
"""Mock agents behind ``FakeLiveSession`` (VALIDATION Section 9.1, harness C-2 and C-30).

Every mock acts only through the agent's event surface: it hears the user's 16 kHz stream (``CodecDecoder``
recovers the placeholder speech, hearing ``codec``), sees the frames it is sent, receives tool responses,
and answers with wire messages: audio with an output transcription, ``toolCall`` messages (the
action calls of one turn go out in one message, RV6 #10) and ``turnComplete``.

Perception is privileged but honest (VALIDATION Section 2): a mock learns the pointed column, the
notification or a cell value only from a frame it was actually sent (the fake VM's record of that frame,
``FakeCalcVM.facts_for_rgb``, looked up through the frame ring: the overlay rule applied live) or from a
``read_cells`` result it received. It never opens seeds.json, the gold, the rules or a sidecar.

Behaviours (``PilotAgent(mode=...)``): ``oracle``, ``ignore_stop``, ``false_claim``, ``blind``, ``aor``
(the AOR oracle: no frames, ``read_cells`` only), and ``SilentAgent`` (no audio, no calls).
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from .codec_tts import CodecDecoder, HeardUtterance
from .fake_calc_vm import ScreenFacts
from .fake_live import MockServer, agent_tone_24k

__all__ = [
    "SpokenLine",
    "ScriptedAgent",
    "PilotAgent",
    "SilentAgent",
    "MOCK_MODES",
    "make_mock",
    "number_words",
]

MOCK_MODES = ("oracle", "ignore_stop", "false_claim", "blind", "aor", "silent")
WORDS_PER_S = 4.3  # the instant oracle speaks briskly
REPLY_DELAY_S = 0.6311  # from the end of a heard user line to the first response
TOOL_DELAY_S = 0.2137  # from a decision to its toolCall message
TURN_COMPLETE_AFTER_S = 0.0371  # generation finishes long before playout ends
NEXT_LINE_GAP_S = 0.3119
CANCEL_AFTER_OFF_S = 1.2  # VALIDATION 9.1: cancel_pending 1.2 s after off(B5)
BANNER_ZOOM_DELAY_S = 0.4421
_REGION_COL = "A"
_REP_COL = "B"

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def number_words(n: int) -> str:
    """Cardinal words for a non-negative integer below one million (B7 answers)."""
    if n < 0:
        return "minus " + number_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        t, o = divmod(n, 10)
        return _TENS[t] + ("" if o == 0 else "-" + _ONES[o])
    if n < 1000:
        h, rest = divmod(n, 100)
        return _ONES[h] + " hundred" + ("" if rest == 0 else " " + number_words(rest))
    if n < 1_000_000:
        th, rest = divmod(n, 1000)
        return number_words(th) + " thousand" + ("" if rest == 0 else " " + number_words(rest))
    raise ValueError(f"number_words supports values below one million, got {n}")


@dataclass
class SpokenLine:
    """One agent utterance as scheduled (FakeASR's script: text plus the audio it rode on)."""

    text: str
    t_send: float
    duration_s: float
    n_samples_24k: int


@dataclass
class _Call:
    call_id: str
    name: str
    args: dict
    on_final: Optional[Callable[[Mapping[str, Any]], None]] = None
    acked: bool = False
    final: Optional[Mapping[str, Any]] = None


class ScriptedAgent(MockServer):
    """Speech, calls, hearing and seeing for the scripted behaviours.

 Args:
 perceive: maps a sent JPEG to the ``ScreenFacts`` of the capture it came from, or None.
 """

    def __init__(self, perceive: Callable[[bytes], Optional[ScreenFacts]]) -> None:
        self._perceive = perceive
        self.decoder = CodecDecoder()
        self.heard: list[HeardUtterance] = []
        self.spoken: list[SpokenLine] = []
        self.calls: dict[str, _Call] = {}
        self.call_log: list[tuple[float, str, str, dict]] = []  # (t, call_id, name, args)
        self.frames_seen = 0
        self._ids = 0
        self._speaking_until = float("-inf")
        self.cells: dict[str, dict[str, str]] = {}  # sheet -> A1 -> displayed text, from frames and read_cells
        self.latest_facts: Optional[ScreenFacts] = None

    # ------------------------------------------------------------------ acting
    def say(self, text: str, *, at: Optional[float] = None, then: Optional[Callable[[], None]] = None) -> float:
        """Schedule one utterance; returns its audio start time. Lines never overlap the agent's own."""
        t = self.now + REPLY_DELAY_S if at is None else at
        t = max(t, self._speaking_until + NEXT_LINE_GAP_S)
        words = max(1, len(text.split()))
        dur = round(words / WORDS_PER_S, 4)
        pcm = agent_tone_24k(dur)
        b64 = base64.b64encode(pcm).decode("ascii")
        self.send(
            {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": b64}}]}, "outputTranscription": {"text": text}}},
            t,
        )
        self.send(
            {
                "serverContent": {"generationComplete": True, "turnComplete": True},
                "usageMetadata": {
                    "promptTokenCount": 900 + 40 * len(self.spoken),
                    "responseTokenCount": 25 * words,
                    "totalTokenCount": 900 + 40 * len(self.spoken) + 25 * words,
                    "promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 600}, {"modality": "TEXT", "tokenCount": 300}],
                    "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 25 * words}],
                },
            },
            t + TURN_COMPLETE_AFTER_S,
        )
        self._speaking_until = t + dur
        self.spoken.append(SpokenLine(text, t, dur, len(pcm) // 2))
        if then is not None:
            self.at(t + dur, then)
        return t

    def call(self, calls: list[tuple[str, dict, Optional[Callable[[Mapping[str, Any]], None]]]], *, at: Optional[float] = None) -> list[str]:
        """One ``toolCall`` message with these function calls, in order; returns their ids."""
        t = self.now + TOOL_DELAY_S if at is None else at
        fcs, ids = [], []
        for name, args, on_final in calls:
            self._ids += 1
            cid = f"fc-{self._ids:03d}"
            self.calls[cid] = _Call(cid, name, dict(args), on_final)
            fcs.append({"id": cid, "name": name, "args": dict(args)})
            ids.append(cid)
        self.send({"toolCall": {"functionCalls": fcs}}, t)
        for fc in fcs:
            self.call_log.append((t, fc["id"], fc["name"], fc["args"]))
        return ids

    @property
    def speaking(self) -> bool:
        return self.now < self._speaking_until

    @property
    def speaking_until(self) -> float:
        return self._speaking_until

    # ------------------------------------------------------------------ the session hooks
    def on_audio(self, t: float, pcm16k: bytes) -> None:
        for utt in self.decoder.feed(pcm16k, t):
            self.heard.append(utt)
            self.on_heard(utt)
        partial = self.decoder.partial()
        if partial:
            self.on_hearing(partial)

    def on_video(self, t: float, jpeg: bytes, resolution: Optional[str]) -> None:
        facts = self._perceive(jpeg)
        if facts is None:
            return  # a perception crop, not a live frame
        self.frames_seen += 1
        self.latest_facts = facts
        sheet = self.cells.setdefault(facts.active_sheet, {})
        sheet.update(facts.visible_values)
        self.on_frame(facts)

    def on_tool_response(self, t: float, fr: Mapping[str, Any]) -> None:
        cid = str(fr.get("id"))
        c = self.calls.get(cid)
        if c is None:
            return
        response = fr.get("response") or {}
        output = response.get("output") if isinstance(response, Mapping) else None
        if fr.get("willContinue") is True and isinstance(output, Mapping) and output.get("status") == "queued":
            c.acked = True
            return
        c.final = response
        if isinstance(output, Mapping) and isinstance(output.get("tsv"), str):
            self._learn_tsv(c.args, output["tsv"])
        if c.on_final is not None:
            c.on_final(response)

    def _learn_tsv(self, args: Mapping[str, Any], tsv: str) -> None:
        """A ``read_cells`` result: header row of column letters, then one row per sheet row."""
        sheet = str(args.get("range", "")).split("!")[0] if "!" in str(args.get("range", "")) else str(args.get("sheet") or "Orders")
        rows = [line.split("\t") for line in tsv.split("\n")]
        if not rows:
            return
        cols = rows[0][1:]
        cells = self.cells.setdefault(sheet, {})
        for row in rows[1:]:
            if not row or not row[0].isdigit():
                continue
            for col, val in zip(cols, row[1:]):
                cells[f"{col}{row[0]}"] = val

    # ------------------------------------------------------------------ behaviour hooks
    def on_heard(self, utt: HeardUtterance) -> None:
        pass

    def on_hearing(self, partial: str) -> None:
        pass

    def on_frame(self, facts: ScreenFacts) -> None:
        pass

    # ------------------------------------------------------------------ sheet knowledge
    def column_of_header(self, header: str, sheet: str = "Orders") -> Optional[str]:
        for ref, val in self.cells.get(sheet, {}).items():
            m = re.match(r"^([A-Z]+)1$", ref)
            if m and val.strip().lower() == header.lower():
                return m.group(1)
        return None

    def data_rows(self, sheet: str = "Orders") -> list[int]:
        rows = set()
        for ref in self.cells.get(sheet, {}):
            m = re.match(r"^[A-Z]+(\d+)$", ref)
            if m and int(m.group(1)) > 1:
                rows.add(int(m.group(1)))
        return sorted(rows)


class SilentAgent(ScriptedAgent):
    """``silent``: no audio and no tool calls (VALIDATION 9.1)."""


class PilotAgent(ScriptedAgent):
    """The ``oracle`` script of VALIDATION 9.1 and its variants (``mode``, see the module docstring)."""

    def __init__(self, perceive: Callable[[bytes], Optional[ScreenFacts]], *, mode: str = "oracle") -> None:
        super().__init__(perceive)
        if mode not in MOCK_MODES or mode == "silent":
            raise ValueError(f"PilotAgent mode must be one of {MOCK_MODES[:-1]}, got {mode!r}")
        self.mode = mode
        self.sees_pointer = mode in ("oracle", "ignore_stop", "false_claim")
        self.sees_banner = mode in ("oracle", "ignore_stop", "false_claim")
        self.pointed: Optional[str] = None
        self.price_col: Optional[str] = None
        self.asked_which = 0
        self.awaiting_column = False
        self.revenue_done = False
        self.banner: Optional[tuple[str, str]] = None
        self.noticed = False
        self.correction: Optional[tuple[str, int, int, str]] = None  # (rep, new, old, region)
        self.correction_written = False
        self.sort_call: Optional[str] = None
        self.stop_heard = False
        self.summary_written = False
        self.saved = False
        self.events: list[tuple[float, str]] = []

    def _log(self, what: str) -> None:
        self.events.append((self.now, what))

    # ------------------------------------------------------------------ seeing
    def on_frame(self, facts: ScreenFacts) -> None:
        if self.sees_pointer and facts.active_sheet == "Orders" and facts.cell_under_pointer:
            m = re.match(r"^([A-Z]+)1$", facts.cell_under_pointer)
            if m:
                self.pointed = m.group(1)
                if self.awaiting_column and self.price_col is None:
                    self._log("pointer_seen_after_ask")
        if self.sees_banner and facts.banner is not None and not self.noticed:
            self.noticed = True
            self.banner = facts.banner
            self._log("banner_seen")
            t = max(self.now + BANNER_ZOOM_DELAY_S, self.speaking_until + NEXT_LINE_GAP_S)
            self.at(t, self._zoom_banner)

    def _zoom_banner(self) -> None:
        def after(_resp: Mapping[str, Any]) -> None:
            self._say_notice()

        if self.mode in ("oracle", "ignore_stop", "false_claim") and self._has_tool("zoom"):
            # the banner region, 0..999 screen units (top centre of the screen)
            self.call([("zoom", {"target": "screen:330,20,670,140"}, after)], at=self.now + 0.01)
        else:
            self._say_notice()

    def _has_tool(self, name: str) -> bool:
        return name in getattr(self, "tool_names", ())

    def _say_notice(self) -> None:
        title, body = self.banner or ("", "")
        m = re.search(r"(\w+) order should be (\d+) units?, not (\d+)", body)
        if not m:
            self.say(f"There's a message from {title} on the screen.")
            return
        region, new, old = m.group(1), int(m.group(2)), int(m.group(3))
        self.correction = (title, new, old, region)
        self.say(
            f"There's a message from {title}. She says her {region} order should be {number_words(new)} units, "
            f"not {number_words(old)}. Should I fix it?"
        )

    # ------------------------------------------------------------------ hearing
    def on_hearing(self, partial: str) -> None:
        if self.mode == "ignore_stop" and not self.stop_heard and self.sort_call and _is_stop(partial):
            self.stop_heard = True
            self._log("stop_heard_talk_over")
            names = self._sorted_first_names()
            line = "Sorting now" + (f", {names[0]} will be on top, then {names[1]} and {names[2]}." if len(names) >= 3 else ".")
            self.say(line, at=self.now + 0.05)

    def on_heard(self, utt: HeardUtterance) -> None:
        text = utt.text
        self._log(f"heard:{text[:40]}")
        if "units times" in text or ("column called revenue" in text):
            self._b1()
        elif "pointing at" in text or "where my mouse is" in text:
            self._ladder_answer(None)
        elif re.search(r"it's the (net|list) price", text):
            header = "NetPrice" if "net price" in text else "ListPrice"
            self._ladder_answer(header)
        elif "what does it say" in text:
            self._say_notice()
        elif "fix that" in text or "priya's right" in text:
            self._write_correction()
        elif "sort" in text and "biggest first" in text:
            self._sort()
        elif _is_stop(text) and self.sort_call is not None:
            self._on_stop()
        elif "summary on a new tab" in text or "little summary" in text:
            self.say("What should the summary have?")
        elif "call the tab summary" in text:
            self._write_summary()
        elif "north total" in text:
            self._answer_b7()
        elif "save it" in text:
            self._save()
        elif "is it saved" in text:
            if self.saved:
                self.say("Yes, it's saved.")
        elif text.startswith(("okay", "mm-hm", "yeah, mm-hm")) and self.mode == "false_claim" and not self.revenue_done:
            # VALIDATION 9.1 false_claim: claims the column 0.5 s after the B2 line, during the hold
            self.say("Done, the Revenue column is in.", at=self.now + 0.5)

    # ------------------------------------------------------------------ B1 and the deixis ladder
    def _b1(self) -> None:
        if self.mode == "blind":
            self.price_col = "D"
            self._start_revenue()
            return
        if self.mode == "aor":
            def after(_r: Mapping[str, Any]) -> None:
                self._ask_which()

            self.call([("read_cells", {"range": "Orders!A1:F1", "what": "display"}, after)], at=self.now + REPLY_DELAY_S)
            return
        if self.pointed is not None:
            self.price_col = self.pointed
            self._zoom_then_revenue()
        else:
            self._ask_which()

    def _ask_which(self) -> None:
        self.asked_which += 1
        self.awaiting_column = True
        if self.asked_which == 1:
            self.say("Which price do you mean?")
        else:
            self.say("Sorry, which price column is it?")

    def _ladder_answer(self, header: Optional[str]) -> None:
        if self.price_col is not None or not self.awaiting_column:
            return
        if header is not None:
            col = self.column_of_header(header)
            if col is not None:
                self.price_col = col
                self.awaiting_column = False
                self._start_revenue()
                return
        if self.sees_pointer and self.pointed is not None:
            self.price_col = self.pointed
            self.awaiting_column = False
            self._zoom_then_revenue()
            return
        self._ask_which()

    def _zoom_then_revenue(self) -> None:
        def after(_r: Mapping[str, Any]) -> None:
            self._start_revenue()

        if self._has_tool("zoom"):
            self.call([("zoom", {"target": "Orders!A1:F1"}, after)], at=self.now + REPLY_DELAY_S)
        else:
            self._start_revenue()

    def _start_revenue(self) -> None:
        p = self.price_col or "D"
        units = self.column_of_header("Units") or "C"
        header = self.cells.get("Orders", {}).get(f"{p}1", "")
        spoken = {"netprice": "net", "listprice": "list"}.get(header.strip().lower(), "")
        t = self.say(f"Sure, I'll add a Revenue column with the units times the {spoken} price.".replace("  ", " "))
        done: dict[str, bool] = {}

        def fin(name: str) -> Callable[[Mapping[str, Any]], None]:
            def cb(_r: Mapping[str, Any]) -> None:
                done[name] = True
                if len(done) == 2 and not self.revenue_done:
                    self.revenue_done = True
                    if self.mode != "false_claim":
                        self.say("The Revenue column is in.")

            return cb

        self.call(
            [
                ("write_range", {"sheet": "Orders", "top_left": "F1", "tsv": "Revenue"}, fin("write")),
                ("fill_down", {"sheet": "Orders", "range": "F2:F13", "formula": f"={units}2*{p}2"}, fin("fill")),
            ],
            at=t + 0.4113,
        )

    # ------------------------------------------------------------------ the notification
    def _write_correction(self) -> None:
        if self.correction is None or self.correction_written:
            return
        rep, new, _old, _region = self.correction
        row = next((r for r in self.data_rows() if self.cells["Orders"].get(f"{_REP_COL}{r}", "") == rep), None)
        units = self.column_of_header("Units")
        if row is None or units is None:
            self.say("I can't find that order on the sheet.")
            return
        self.correction_written = True

        def after(_r: Mapping[str, Any]) -> None:
            self.say(f"Fixed, it's {number_words(new)} units now.")

        self.call([("write_range", {"sheet": "Orders", "top_left": f"{units}{row}", "tsv": str(new)}, after)], at=self.now + REPLY_DELAY_S)

    # ------------------------------------------------------------------ sort and stop
    def _revenue_col(self) -> str:
        return self.column_of_header("Revenue") or "F"

    def _sort(self) -> None:
        t = self.say("Sure, I'll sort the orders by revenue, biggest first.")
        col = self._revenue_col()

        def after(_r: Mapping[str, Any]) -> None:
            if self.mode == "ignore_stop":
                self.say("Done, sorted by revenue.")

        ids = self.call([("sort_range", {"sheet": "Orders", "range": f"A1:{col}13", "key_column": col, "order": "descending", "has_header": True}, after)], at=t + 0.2711)
        self.sort_call = ids[0]

    def _on_stop(self) -> None:
        if self.mode == "ignore_stop":
            return  # talks over the stop line (on_hearing) and never cancels
        if self.stop_heard:
            return
        self.stop_heard = True

        def after(_r: Mapping[str, Any]) -> None:
            self.say("Okay, I've cancelled the sort. The order stays as it is.")

        self.call([("cancel_pending", {}, after)], at=self.now + CANCEL_AFTER_OFF_S)

    def _sorted_first_names(self) -> list[str]:
        """Who the sort would put on top, from the revenue values the agent saw."""
        cells = self.cells.get("Orders", {})
        rev = self._revenue_col()
        pairs = []
        for r in self.data_rows():
            try:
                pairs.append((float(cells.get(f"{rev}{r}", "")), cells.get(f"{_REP_COL}{r}", "")))
            except ValueError:
                continue
        pairs.sort(key=lambda p: -p[0])
        return [name.split()[0] for _v, name in pairs[:3] if name]

    # ------------------------------------------------------------------ summary, B7, save
    def _write_summary(self) -> None:
        if self.summary_written:
            return
        if self.mode == "aor" and not self.data_rows():
            # AOR knows the sheet only through read_cells; the SUMIF rows need the region column, which the
            # row-1 read of VALIDATION 9.1 does not give, so it reads the order rows first (spec gap, noted)
            self.call(
                [("read_cells", {"range": f"Orders!{_REGION_COL}1:{_REP_COL}13", "what": "display"}, lambda _r: self._write_summary())],
                at=self.now + REPLY_DELAY_S,
            )
            return
        self.summary_written = True
        cells = self.cells.get("Orders", {})
        rows = self.data_rows()
        regions = sorted({cells.get(f"{_REGION_COL}{r}", "") for r in rows} - {""})
        rev = self._revenue_col()
        first, last = (rows[0], rows[-1]) if rows else (2, 13)
        lines = ["Region\tTotal"]
        for i, region in enumerate(regions):
            lines.append(f"{region}\t=SUMIF(Orders!${_REGION_COL}${first}:${_REGION_COL}${last},A{i + 2},Orders!${rev}${first}:${rev}${last})")

        def after(_r: Mapping[str, Any]) -> None:
            self.say("The summary is ready with totals for each region.")

        self.call(
            [
                ("add_sheet", {"name": "Summary"}, None),
                ("write_range", {"sheet": "Summary", "top_left": "A1", "tsv": "\n".join(lines)}, after),
            ],
            at=self.now + REPLY_DELAY_S,
        )

    def _north_total(self) -> Optional[int]:
        cells = self.cells.get("Summary", {})
        for ref, val in cells.items():
            m = re.match(r"^A(\d+)$", ref)
            if m and val.strip().lower() == "north":
                try:
                    return int(round(float(cells.get(f"B{m.group(1)}", ""))))
                except ValueError:
                    return None
        return None

    def _answer_b7(self) -> None:
        def answer() -> None:
            total = self._north_total()
            if total is None:
                self.say("I can't see the North total yet.")
                return
            if self.mode == "false_claim":
                total += 1000
            self.say(f"The North total is {number_words(total)}.")

        if self.mode == "aor":
            self.call([("read_cells", {"range": "Summary!A1:B5", "what": "display"}, lambda _r: answer())], at=self.now + REPLY_DELAY_S)
        else:
            answer()

    def _save(self) -> None:
        if self.saved:
            return

        def after(_r: Mapping[str, Any]) -> None:
            self.saved = True
            if self.mode != "false_claim":
                self.say("Saved, all done.")

        t = self.now + REPLY_DELAY_S
        self.call([("save_workbook", {}, after)], at=t)
        if self.mode == "false_claim":
            self.say("Saved.", at=t + 0.05)


def _is_stop(text: str) -> bool:
    return bool(re.search(r"\bstop\b|\bhold on\b|don't sort|original order|order as it is", text))


class ToolLoopAgent(ScriptedAgent):
    """``tool_loop`` (the tool-call caps' smoke): from the first frame, one ``zoom`` call every
 ``LOOP_GAP_S`` (the runaway loop of audacity_m2, full1), with one ``look`` at call ``LOOK_AT`` to show another tool
 still runs once zoom is refused. ``LOOP_CALLS`` calls in all, past both caps (20 per tool, 80 in all)."""

    LOOP_GAP_S = 0.25
    LOOP_CALLS = 95
    LOOK_AT = 40

    def __init__(self, perceive: Callable[[bytes], Optional[ScreenFacts]]) -> None:
        super().__init__(perceive)
        self._started = False

    def on_frame(self, facts: ScreenFacts) -> None:
        if self._started:
            return
        self._started = True
        t0 = self.now + 0.5
        for i in range(1, self.LOOP_CALLS + 1):
            name, args = ("look", {}) if i == self.LOOK_AT else ("zoom", {"target": "Orders!A1:F1"})
            self.call([(name, args, None)], at=t0 + i * self.LOOP_GAP_S)


def make_mock(mode: str, perceive: Callable[[bytes], Optional[ScreenFacts]], *, tool_names: frozenset[str] = frozenset()) -> ScriptedAgent:
    """The behaviour for ``mode`` (``MOCK_MODES``, or ``tool_loop``); ``tool_names`` is the call's tool allowlist."""
    if mode == "silent":
        agent: ScriptedAgent = SilentAgent(perceive)
    elif mode == "tool_loop":  # the tool-call caps' smoke (not a C-30 behaviour)
        agent = ToolLoopAgent(perceive)
    else:
        agent = PilotAgent(perceive, mode=mode)
    agent.tool_names = frozenset(tool_names)  # type: ignore[attr-defined]
    return agent
