# PerceptionExecutor, the look / zoom / recall / read_cells / get_view host tools (ADAPTER G18, G30)
"""Perception host tools: the look, zoom, recall, read_cells and get_view settings (ADAPTER_CHANGES Section 7; brief R-7; harness C-15).

The executor runs on its own worker thread (T5), never on the tick thread or the InputLane. A call is
``submit``-ted on ``toolCall`` arrival and served in arrival order; its result goes to the adapter's:class:`~tau2.domains.calc.interfaces.PerceptionResultSink`, which takes the sending claim so a
server-cancelled id is never answered (R-17).

Images (``look``, ``zoom``, ``recall``) are copies made for the assistant and are labelled so (7.3): a 28 px
black label strip burned on top, widened to fit the label on narrow crops, and a ``note`` in the result.
Delivery (7.5):

- **path V**: the image is a video message at the next free 1 s slot (claimed here through
 ``AgentFrameSender.claim_next_free_slot``; ``immediate`` when PV1 lifts the cap), sent with the per-message
 ``mediaResolution`` override, then the text ``toolResponse``, then the adapter calls
 ``AgentFrameSender.request_live_refresh`` (E4) so the live screen is the newest frame again;
- **path F**: one ``toolResponse`` with the image in ``parts``; no slot is claimed.

The adapter reports the actual send times through:meth:`PerceptionExecutor.on_delivered`; that call posts
``frame_sent {kind: perception}`` and the ``perception`` event with the latency breakdown
(``t_call, fresh_wait_ms, geometry_ms, crop_ms, encode_ms, slot_wait_ms, t_image_sent, t_response_sent,
total_ms, path``). When the p95 of ``total_ms`` on a path is above its target (path V 1.2 s, path F and text
tools 0.5 s; ``metrics_config.yaml`` ``PERCEPTION_P95``), ``degraded_reasons`` holds
``perception_latency``.

Freshness (7.1): the newest native frame is used; if an action finished after its ``t_resp``,
``capturer.capture_now(0.4, after_t=t_done)`` reuses an in-flight capture taken after the finish instead of
queueing a second ``/screenshot``. ``zoom`` never scrolls: off-screen targets return ``not_visible``.

Another window in front (ComputerUseWorld's Writer switch): the cell geometry comes from the Calc view,
which still reports its grid while Writer covers the screen, so a range crop would show the wrong pixels.
When a:class:`ForegroundLog` is wired (``spreadsheet_on_screen``), a cell-range ``zoom`` or ``recall`` on a
frame captured while the spreadsheet was not confirmed in front returns ``not_visible`` with reason
``spreadsheet_not_on_screen``; a ``screen:`` rectangle is still cropped, without the column and row bands.
"""

from __future__ import annotations

import io
import math
import queue
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Optional, Union

from loguru import logger
from PIL import Image, ImageDraw, ImageFont

from tau2.voice.audio_native.gemini.arms import (
    IMAGE_PERCEPTION_TOOLS,
    TEXT_PERCEPTION_TOOLS,
    AgentSetup,
)

if TYPE_CHECKING:
    from tau2.domains.calc.interfaces import (
        ArtifactWriter,
        EpisodeClock,
        EventSink,
        ExecResult,
        FrameRing,
        GeometryService,
        KeyframeLog,
        PerceptionResultSink,
        ScreenCapturer,
        ScreenFrame,
        ViewSnapshot,
        VMReader,
    )
    from tau2.voice.audio_native.gemini.frame_sender import AgentFrameSender

__all__ = [
    "LABEL_STRIP_PX",
    "COL_BAND_PX",
    "ROW_BAND_PX",
    "PAD_PX",
    "P95_TARGETS_S",
    "EVENT_SOURCE",
    "PerceptionError",
    "ScreenTarget",
    "RangeTarget",
    "parse_target",
    "parse_a1_range",
    "col2idx",
    "idx2col",
    "zoom_label",
    "look_label",
    "recall_label",
    "perception_note",
    "burn_label",
    "render_zoom",
    "render_full",
    "encode_jpeg",
    "PerceptionResult",
    "PerceptionExecutor",
    "ForegroundLog",
    "SPREADSHEET_NOT_ON_SCREEN_DETAIL",
    "SPREADSHEET_LAYOUT_NOT_READY_DETAIL",
]

LABEL_STRIP_PX = 28
COL_BAND_PX = 22
ROW_BAND_PX = 40
PAD_PX = 6
LABEL_FONT_PX = 18
BAND_FONT_PX = 16
ZOOM_JPEG_Q = 90  # 4:4:4
FULL_JPEG_Q = 85
RECALL_MIN_S, RECALL_MAX_S = 0.5, 300.0
P95_TARGETS_S: Mapping[str, float] = {"path_V": 1.2, "path_F": 0.5, "text": 0.5}
EVENT_SOURCE = "perception"
_EPS = 1e-6

Outcome = Literal[
    "ok",
    "not_visible",
    "too_large",
    "bad_target",
    "bad_argument",
    "not_available",
    "failed",
]


class PerceptionError(RuntimeError):
    """Wiring error: submit before start or after close, a tool outside the call's tools, a duplicate call id."""


# the zoom refusals while another window is in front (ComputerUseWorld setup S2; model-facing text, listed
# for the project's review in the design notes)
SPREADSHEET_NOT_ON_SCREEN_DETAIL = (
    "The spreadsheet is not on screen: another window is in front, so its cells cannot be shown in a "
    "close-up."
)
SPREADSHEET_LAYOUT_NOT_READY_DETAIL = (
    "The spreadsheet has only just come back on screen, so its cells cannot be located yet. Try again in a "
    "moment."
)


class ForegroundLog:
    """Which window is in front over episode time, so a cell-range crop is never cut from a frame
 showing another window (ComputerUseWorld window switch; the Calc view keeps reporting its grid geometry while
 Writer covers it, so ``cell_to_screen`` and the view snapshot are wrong then).

 Fed by the lane's terminal callback (:meth:`on_terminal`: every ``activate_window`` record of any actor,
 and completed ``pointer_move`` records) or directly through:meth:`note_switch` and:meth:`note_pointer`.

 - A switch is uncertain (None) from its start until it completes; a failed switch whose effect is
 unknown stays uncertain until the next known switch.
 - Back on the spreadsheet, LibreOffice 7.3 reports its window origin 25 px stale until the pointer moves
 inside the window; the apparatus re-parks the pointer). With ``pointer_settle``
 the spreadsheet counts as in front only from the first completed pointer move after the switch back;:meth:`in_front_since` gives that time, and a crop also needs a view snapshot read after it.
 - The spreadsheet is in front at the start (the seed setup activates and maximises it).

 ``spreadsheet_match`` is the non-strict title match of the spreadsheet window (``vm.window_match``).
 """

    def __init__(
        self,
        spreadsheet_match: str,
        *,
        in_front_at_start: bool = True,
        pointer_settle: bool = True,
    ) -> None:
        if not spreadsheet_match:
            raise ValueError("ForegroundLog needs a spreadsheet window match")
        self._match = spreadsheet_match.casefold()
        self._pointer_settle = bool(pointer_settle)
        self._lock = threading.Lock()
        # (t_from, state) steps in time order; state True (spreadsheet in front), False, or None (unknown)
        self._steps: list[tuple[float, Optional[bool]]] = [(-math.inf, bool(in_front_at_start))]
        self._awaiting_pointer: Optional[float] = None
        self.switches: list[dict[str, Any]] = []

    def note_switch(
        self,
        window_name: str,
        t_started: float,
        t_completed: Optional[float],
        *,
        effect: Literal["done", "unknown", "none"] = "done",
    ) -> None:
        """Record one window activation: ``done`` (completed), ``unknown`` (failed, effect unknown) or
 ``none`` (failed or cancelled before it could act; the state is kept)."""
        if effect == "none":
            return
        to_sheet = self._match in str(window_name).casefold()
        t0 = float(t_started)
        with self._lock:
            self._insert(t0, None)
            self._awaiting_pointer = None
            if effect == "done" and t_completed is not None:
                if to_sheet and self._pointer_settle:
                    self._awaiting_pointer = float(t_completed)  # in front once the pointer moved inside
                else:
                    self._insert(float(t_completed), to_sheet)
            self.switches.append(
                {
                    "window": str(window_name),
                    "t_started": t0,
                    "t_completed": t_completed,
                    "spreadsheet": to_sheet,
                    "effect": effect,
                }
            )

    def note_pointer(self, t_completed: float) -> None:
        """A pointer move completed: after a switch back it settles the spreadsheet's window origin."""
        with self._lock:
            if self._awaiting_pointer is not None and t_completed >= self._awaiting_pointer - _EPS:
                self._insert(float(t_completed), True)
                self._awaiting_pointer = None

    def _insert(self, t: float, state: Optional[bool]) -> None:
        """Keep the steps in time order; of two steps at the same time the one noted later wins."""
        i = len(self._steps)
        while i > 0 and self._steps[i - 1][0] > t:
            i -= 1
        self._steps.insert(i, (t, state))

    def on_terminal(self, rec: Any) -> None:
        """Lane terminal callback: ``activate_window`` records (any actor) and completed pointer moves."""
        name = getattr(rec, "name", None)
        state = str(getattr(rec, "state", ""))
        if name == "pointer_move":
            if state == "COMPLETED" and getattr(rec, "t_completed", None) is not None:
                self.note_pointer(float(rec.t_completed))
            return
        if name != "activate_window":
            return
        args = getattr(rec, "args", None) or {}
        t_started = getattr(rec, "t_started", None)
        if t_started is None:  # cancelled before it started: nothing happened on screen
            return
        if state == "COMPLETED":
            effect = "done"
        elif getattr(rec, "effect_unknown", False):
            effect = "unknown"
        else:
            effect = "none"
        self.note_switch(
            str(args.get("window_name", "")),
            t_started,
            getattr(rec, "t_completed", None),
            effect=effect,  # type: ignore[arg-type]
        )

    def state_at(self, t: float) -> Optional[bool]:
        """True (spreadsheet in front), False, or None (unknown) at episode time ``t``."""
        with self._lock:
            return self._step_at(float(t))[1]

    def in_front_since(self, t: float) -> Optional[float]:
        """When the spreadsheet came (and stayed) in front, for a time ``t`` at which it is in front; None
 when it is not in front at ``t``. ``-inf`` means since the start."""
        with self._lock:
            t_from, state = self._step_at(float(t))
            return t_from if state is True else None

    def during(self, t0: float, t1: float) -> Optional[bool]:
        """True only when the spreadsheet was in front for the whole of ``[t0, t1]`` (a capture's
 ``t_req`` to ``t_resp``); False when it was known to be behind at some point; else None."""
        lo, hi = (float(t0), float(t1)) if t0 <= t1 else (float(t1), float(t0))
        with self._lock:
            states = [self._step_at(lo)[1]] + [st for t_from, st in self._steps if lo < t_from <= hi]
        if all(st is True for st in states):
            return True
        if any(st is False for st in states):
            return False
        return None

    def _step_at(self, t: float) -> tuple[float, Optional[bool]]:
        step: tuple[float, Optional[bool]] = (-math.inf, None)
        for t_from, st in self._steps:
            if t_from <= t + _EPS:
                step = (t_from, st)
            else:
                break
        return step


# =============================================================================================
# A1 and target parsing
# =============================================================================================


def col2idx(letters: str) -> int:
    """0-based column index of ``A``, ``B``, ..., ``AA``."""
    n = 0
    for ch in letters.upper():
        if not "A" <= ch <= "Z":
            raise ValueError(f"bad column {letters!r}")
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def idx2col(i: int) -> str:
    s = ""
    i += 1
    while i > 0:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _qsheet(name: str) -> str:
    """Quote a sheet name for an A1 reference when it needs it (spaces or punctuation)."""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return name
    return "'" + name.replace("'", "''") + "'"


@dataclass(frozen=True)
class ScreenTarget:
    """``screen:x0,y0,x1,y1`` in 0 to 999 coordinates across the whole screen."""

    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def text(self) -> str:
        return f"screen:{self.x0},{self.y0},{self.x1},{self.y1}"

    def box_px(self, w: int, h: int) -> tuple[int, int, int, int]:
        """Pixel box ``(x0, y0, x1, y1)`` (exclusive end); 0..999 covers the full width and height."""
        return (
            int(math.floor(self.x0 * w / 1000.0)),
            int(math.floor(self.y0 * h / 1000.0)),
            min(w, int(math.ceil((self.x1 + 1) * w / 1000.0))),
            min(h, int(math.ceil((self.y1 + 1) * h / 1000.0))),
        )


@dataclass(frozen=True)
class RangeTarget:
    """``[Sheet!]A1[:B2]``; columns and rows are 0-based and ordered (``c0 <= c1``, ``r0 <= r1``)."""

    sheet: Optional[str]
    c0: int
    r0: int
    c1: int
    r1: int

    @property
    def a1(self) -> str:
        tl = f"{idx2col(self.c0)}{self.r0 + 1}"
        br = f"{idx2col(self.c1)}{self.r1 + 1}"
        return tl if tl == br else f"{tl}:{br}"

    def text_on(self, sheet: str) -> str:
        return f"{_qsheet(self.sheet or sheet)}!{self.a1}"


_SCREEN_RE = re.compile(
    r"^\s*screen\s*:\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*$",
    re.I,
)
_RANGE_RE = re.compile(
    r"^\s*(?:(?P<sheet>'(?:[^']|'')+'|[^!:']+)!)?"
    r"\$?(?P<c0>[A-Za-z]{1,3})\$?(?P<r0>\d{1,7})"
    r"(?::\$?(?P<c1>[A-Za-z]{1,3})\$?(?P<r1>\d{1,7}))?\s*$"
)


def parse_a1_range(text: str) -> RangeTarget:
    """Parse ``[Sheet!]A1[:B2]``; raises ValueError."""
    m = _RANGE_RE.match(text or "")
    if not m:
        raise ValueError(f"not an A1 range: {text!r}")
    sheet = m.group("sheet")
    if sheet is not None:
        sheet = sheet.strip()
        if sheet.startswith("'"):
            sheet = sheet[1:-1].replace("''", "'")
    c0, r0 = col2idx(m.group("c0")), int(m.group("r0")) - 1
    c1 = col2idx(m.group("c1")) if m.group("c1") else c0
    r1 = int(m.group("r1")) - 1 if m.group("r1") else r0
    if r0 < 0 or r1 < 0:
        raise ValueError(f"row 0 does not exist: {text!r}")
    return RangeTarget(
        sheet or None, min(c0, c1), min(r0, r1), max(c0, c1), max(r0, r1)
    )


def parse_target(text: Any) -> Union[ScreenTarget, RangeTarget]:
    """Parse a zoom or recall target (ADAPTER 7.4); raises ValueError (``bad_target``)."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("target must be a non-empty string")
    m = _SCREEN_RE.match(text)
    if m:
        x0, y0, x1, y1 = (int(g) for g in m.groups())
        if max(x0, y0, x1, y1) > 999 or x0 >= x1 or y0 >= y1:
            raise ValueError(
                f"screen rectangle must be 0 to 999 with x0 < x1 and y0 < y1: {text!r}"
            )
        return ScreenTarget(x0, y0, x1, y1)
    if text.strip().lower().startswith("screen"):
        raise ValueError(f"screen target must be screen:x0,y0,x1,y1: {text!r}")
    return parse_a1_range(text)


# =============================================================================================
# Labels and notes (ADAPTER 7.3; RV3 Issue 5)
# =============================================================================================


def _fmt_s(seconds: float) -> str:
    """``0.3``, ``2.5``, ``12``: one decimal below 10 s, whole seconds above."""
    seconds = max(0.0, float(seconds))
    if seconds >= 10.0:
        return str(int(round(seconds)))
    v = round(seconds, 1)
    return str(int(v)) if v == int(v) else f"{v:.1f}"


def zoom_label(target: str, frame: int) -> str:
    return f"CLOSE-UP FOR ASSISTANT, NOT THE LIVE SCREEN | {target} | frame {frame}"


def look_label(frame: int, age_s: float) -> str:
    return (
        f"SNAPSHOT FOR ASSISTANT | whole screen | frame {frame} | {_fmt_s(age_s)} s old"
    )


def recall_label(age_s: float, frame: int, target: Optional[str] = None) -> str:
    mid = f" | {target}" if target else ""
    return f"PAST SCREEN, {_fmt_s(age_s)} s AGO, NOT CURRENT{mid} | frame {frame}"


def perception_note(
    tool: str,
    path: str,
    *,
    frame: int,
    target: Optional[str] = None,
    seconds: Optional[float] = None,
) -> str:
    """The ``note`` of a path V or path F image result (7.3 table; Section 11 (g) and (h))."""
    if tool == "zoom":
        if path == "V":
            return (
                f"Your close-up of {target} is the latest video frame, labelled CLOSE-UP frame {frame}. "
                "It is a magnified copy made for you; the user's screen did not change, and the live "
                "view continues in the next frame."
            )
        return (
            f"The attached image is your close-up of {target}, frame {frame}. It is a magnified copy "
            "made for you, not the live screen."
        )
    if tool == "look":
        if path == "V":
            return (
                f"Your snapshot of the whole screen is the latest video frame, labelled SNAPSHOT frame "
                f"{frame}. It is a copy made for you; the live view continues in the next frame."
            )
        return (
            f"The attached image is your snapshot of the whole screen, frame {frame}. It is a copy made "
            "for you, not the live screen."
        )
    if tool == "recall":
        what = "The latest video frame" if path == "V" else "The attached image"
        of = f" (a close-up of {target})" if target else ""
        return (
            f"{what}, labelled PAST SCREEN frame {frame}{of}, shows the screen as it was "
            f"{_fmt_s(seconds or 0.0)} seconds ago. The screen may have changed since."
        )
    raise ValueError(f"no note for tool {tool!r}")


# =============================================================================================
# Rendering (reference: probe_gemini38.zoom_image, burn_label)
# =============================================================================================

_FONT_PATHS = (
    "/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
_font_cache: dict[int, Any] = {}
_font_lock = threading.Lock()


def _font(px: int) -> Any:
    with _font_lock:
        if px not in _font_cache:
            f = None
            for p in _FONT_PATHS:
                if Path(p).exists():
                    f = ImageFont.truetype(p, px)
                    break
            _font_cache[px] = f if f is not None else ImageFont.load_default(size=px)
        return _font_cache[px]


def _label_width(text: str) -> int:
    return int(_font(LABEL_FONT_PX).getlength(text)) + 12


def burn_label(img: Image.Image, text: str) -> Image.Image:
    """A copy of ``img`` with the 28 px black label strip on top, widened so the label fits."""
    w = max(img.size[0], _label_width(text))
    out = Image.new("RGB", (w, img.size[1] + LABEL_STRIP_PX), (255, 255, 255))
    out.paste(img, (0, LABEL_STRIP_PX))
    d = ImageDraw.Draw(out)
    d.rectangle([0, 0, w, LABEL_STRIP_PX], fill=(0, 0, 0))
    d.text(
        (6, LABEL_STRIP_PX // 2),
        text,
        font=_font(LABEL_FONT_PX),
        fill=(255, 255, 255),
        anchor="lm",
    )
    return out


def render_zoom(
    img: Image.Image,
    box: tuple[int, int, int, int],
    *,
    label: str,
    cols: Sequence[tuple[str, int, int]] = (),
    rows: Sequence[tuple[int, int, int]] = (),
    long_side: int = 768,
) -> tuple[Image.Image, dict[str, Any]]:
    """Crop ``box`` (native px, exclusive end), bicubic-scale so crop plus margins is ``long_side`` on the
 long side, add the 22 px column-letter band, the 40 px row-number band and the label strip.

 ``cols`` are ``(letter, x0, x1)`` and ``rows`` ``(row_number, y0, y1)`` in native px; labels whose centre
 falls outside the crop are left out. Returns the canvas and ``{scale, crop_native, sent_size}``.
 """
    x0, y0, x1, y1 = box
    crop = img.crop(box)
    cw, ch = crop.size
    if cw <= 0 or ch <= 0:
        raise ValueError(f"empty crop box {box}")
    top, left = LABEL_STRIP_PX + COL_BAND_PX, ROW_BAND_PX
    s = min((long_side - left) / cw, (long_side - top) / ch)
    sw, sh = max(1, round(cw * s)), max(1, round(ch * s))
    scaled = crop.resize((sw, sh), Image.BICUBIC)
    canvas = Image.new(
        "RGB", (max(sw + left, _label_width(label)), sh + top), (255, 255, 255)
    )
    canvas.paste(scaled, (left, top))
    d = ImageDraw.Draw(canvas)
    d.rectangle([0, 0, canvas.size[0], LABEL_STRIP_PX], fill=(0, 0, 0))
    d.text(
        (6, LABEL_STRIP_PX // 2),
        label,
        font=_font(LABEL_FONT_PX),
        fill=(255, 255, 255),
        anchor="lm",
    )
    band_y = LABEL_STRIP_PX + COL_BAND_PX // 2
    for letter, a, b in cols:
        cx = (a + b) / 2.0
        if x0 <= cx < x1:
            d.text(
                (left + (cx - x0) * s, band_y),
                letter,
                font=_font(BAND_FONT_PX),
                fill=(0, 0, 0),
                anchor="mm",
            )
    for num, a, b in rows:
        cy = (a + b) / 2.0
        if y0 <= cy < y1:
            d.text(
                (left // 2, top + (cy - y0) * s),
                str(num),
                font=_font(BAND_FONT_PX),
                fill=(0, 0, 0),
                anchor="mm",
            )
    return canvas, {
        "scale": round(s, 4),
        "crop_native": [cw, ch],
        "sent_size": list(canvas.size),
    }


def render_full(img: Image.Image, *, label: str, long_side: int = 1280) -> Image.Image:
    """The whole frame scaled to ``long_side`` with the label strip on top (``look``, ``recall``)."""
    if max(img.size) != long_side:
        s = long_side / max(img.size)
        img = img.resize(
            (max(1, round(img.size[0] * s)), max(1, round(img.size[1] * s))),
            Image.LANCZOS,
        )
    return burn_label(img, label)


def encode_jpeg(img: Image.Image, quality: int, *, subsampling: int = 2) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality, subsampling=subsampling)
    return buf.getvalue()


# =============================================================================================
# Geometry helpers over a ViewSnapshot (ADAPTER 7.2)
# =============================================================================================


def _visible_bounds(snap: ViewSnapshot) -> Optional[tuple[int, int, int, int]]:
    try:
        v = parse_a1_range(snap.visible_range)
    except ValueError:
        return None
    return v.c0, v.r0, v.c1, v.r1


def _edges_in(
    snap: ViewSnapshot, c0: int, r0: int, c1: int, r1: int
) -> tuple[list[tuple[str, int, int]], list[tuple[int, int, int]]]:
    cols = []
    for c in range(c0, c1 + 1):
        e = snap.col_edges.get(idx2col(c))
        if e is not None:
            cols.append((idx2col(c), int(e[0]), int(e[1])))
    rows = []
    for r in range(r0, r1 + 1):
        e = snap.row_edges.get(r + 1)
        if e is None:
            e = snap.row_edges.get(str(r + 1))  # type: ignore[call-overload]
        if e is not None:
            rows.append((r + 1, int(e[0]), int(e[1])))
    return cols, rows


def _all_edges(
    snap: ViewSnapshot,
) -> tuple[list[tuple[str, int, int]], list[tuple[int, int, int]]]:
    cols = [(str(k), int(v[0]), int(v[1])) for k, v in snap.col_edges.items()]
    rows = [(int(k), int(v[0]), int(v[1])) for k, v in snap.row_edges.items()]
    return cols, rows


def _mean_size(edges: Sequence[tuple[Any, int, int]]) -> Optional[float]:
    sizes = [b - a for _, a, b in edges if b > a]
    return sum(sizes) / len(sizes) if sizes else None


# =============================================================================================
# Executor
# =============================================================================================


@dataclass
class PerceptionResult:
    """What one call produced, before delivery. ``output`` is the ``toolResponse`` output object."""

    output: dict[str, Any]
    outcome: str
    image: Optional[bytes] = None
    image_long_side: Optional[int] = None
    frame: Optional[ScreenFrame] = None
    crop_rect: Optional[list[int]] = None
    geometry_mode: Optional[str] = None
    timings: dict[str, float] = field(default_factory=dict)
    error: bool = False  # True sends ``response: {"error": output}``
    geometry_epoch_mismatch: bool = (
        False  # the snapshot valid at capture was unknown; current one used
    )


@dataclass
class _Call:
    call_id: str
    name: str
    args: dict[str, Any]
    t_call: float
    state: str = "queued"  # queued, running, delivered, cancelled, dropped, finalized
    t_start: Optional[float] = None
    t_cancel: Optional[float] = None
    cancel_after_delivery: bool = False
    result: Optional[PerceptionResult] = None
    path: Optional[str] = None
    image_slot_t: Optional[float] = None
    t_ready: Optional[float] = None


class PerceptionExecutor:
    """Perception host tools on one worker thread (ADAPTER Section 7; satisfies ``interfaces.PerceptionExecutor``).

 Constructor arguments (all late-bound parts come in through ``interfaces`` protocols):
 agent_setup: the episode's:class:`AgentSetup` (tools allowed, delivery path, slot policy, sizes).
 clock: ``EpisodeClock``; every time here is ``clock.now()`` (``t_mono``).
 sink: ``PerceptionResultSink`` (the adapter).
 ring, keyframes, capturer: frames for ``look``, ``zoom`` and ``recall``.
 geometry: ``GeometryService`` (view snapshot for ``zoom`` and the visible range for ``read_cells``).
 reader: ``VMReader``; ``read_cells``, ``get_view`` and per-call ``cell_to_screen`` use its
 ``perception`` queue, never behind a geometry refresh (RV1 #20).
 sender: ``AgentFrameSender``; path V images claim its next free slot; its ``last_completion_t``
 drives the 7.1 freshness rule.
 events: optional ``EventSink`` for ``frame_sent``, ``perception``, ``perception_image_orphaned``.
 writer: optional ``ArtifactWriter``; images go to ``frames/perception/<call_id>.jpg``.
 snapshot_lookup: optional ``view_epoch -> ViewSnapshot`` for ``recall`` with a target when the
 snapshot valid at that capture is no longer current (keyframes store it, C-15).
 last_completion_t: optional override of the freshness source (defaults to ``sender``).
 p95_targets_s: ``{"path_V", "path_F", "text"}`` thresholds (``PERCEPTION_P95``).
 foreground: optional ``ForegroundLog`` (which window was in front for each capture).
 """

    def __init__(
        self,
        agent_setup: AgentSetup,
        *,
        clock: EpisodeClock,
        sink: PerceptionResultSink,
        ring: Optional[FrameRing] = None,
        keyframes: Optional[KeyframeLog] = None,
        capturer: Optional[ScreenCapturer] = None,
        geometry: Optional[GeometryService] = None,
        reader: Optional[VMReader] = None,
        sender: Optional[AgentFrameSender] = None,
        events: Optional[EventSink] = None,
        writer: Optional[ArtifactWriter] = None,
        snapshot_lookup: Optional[Callable[[int], Optional[ViewSnapshot]]] = None,
        last_completion_t: Optional[Callable[[], Optional[float]]] = None,
        capture_now_timeout_s: float = 0.4,
        reader_timeout_s: float = 2.0,
        p95_targets_s: Optional[Mapping[str, float]] = None,
        foreground: Optional[ForegroundLog] = None,
    ) -> None:
        """``foreground``: a cell-range crop needs the spreadsheet in front for the whole capture
 (``during``) and a view snapshot read after it came back (``in_front_since``); None means the
 spreadsheet is always in front (CalcWorld)."""
        self.agent_setup = agent_setup
        self._foreground = foreground
        self._clock = clock
        self._sink = sink
        self._ring = ring
        self._keyframes = keyframes
        self._capturer = capturer
        self._geometry = geometry
        self._reader = reader
        self._sender = sender
        self._events = events
        self._writer = writer
        self._snapshot_lookup = snapshot_lookup
        self._last_completion_t = last_completion_t
        self._capture_now_timeout_s = capture_now_timeout_s
        self._reader_timeout_s = reader_timeout_s
        self._targets = dict(P95_TARGETS_S if p95_targets_s is None else p95_targets_s)
        self._check_wiring()
        self._lock = threading.Lock()
        self._calls: dict[str, _Call] = {}
        self._queue: queue.Queue[Optional[str]] = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._started = False
        self._closed = False
        self._snapshots: dict[int, ViewSnapshot] = {}
        self._latency_ms: dict[str, list[float]] = {k: [] for k in self._targets}

    def _check_wiring(self) -> None:
        tools = self.agent_setup.perception_tools
        missing: list[str] = []
        if tools & IMAGE_PERCEPTION_TOOLS:
            for name, part in (
                ("ring", self._ring),
                ("keyframes", self._keyframes),
                ("capturer", self._capturer),
                ("geometry", self._geometry),
            ):
                if part is None:
                    missing.append(name)
            if (
                self.agent_setup.delivery_path == "V"
                and self.agent_setup.perception_slot_policy == "next_free_slot"
            ):
                if self._sender is None:
                    missing.append("sender")
        if tools & TEXT_PERCEPTION_TOOLS and self._reader is None:
            missing.append("reader")
        if missing:
            raise PerceptionError(
                f"{self.agent_setup.label}: PerceptionExecutor needs {sorted(set(missing))}"
            )

    # ================================================================== lifecycle
    def start(self) -> None:
        """Start the worker (harness P8)."""
        with self._lock:
            if self._started:
                return
            if self._closed:
                raise PerceptionError("start after close")
            self._started = True
            self._worker = threading.Thread(
                target=self._run, name="calc-perception", daemon=True
            )
            self._worker.start()

    def submit(
        self, call_id: str, name: str, args: Mapping[str, Any], t_call: float
    ) -> None:
        """Queue one call (adapter loop, on ``toolCall`` arrival); returns at once."""
        if name not in self.agent_setup.perception_tools:
            raise PerceptionError(f"{self.agent_setup.label} has no perception tool {name!r}")
        if not call_id:
            raise PerceptionError("empty call_id")
        with self._lock:
            if not self._started or self._closed:
                raise PerceptionError("submit while the executor is not running")
            if call_id in self._calls:
                raise PerceptionError(f"duplicate call_id {call_id!r}")
            self._calls[call_id] = _Call(call_id, name, dict(args or {}), float(t_call))
        self._queue.put(call_id)

    def cancel(self, call_id: str, t_mono: float) -> bool:
        """Server cancellation (ADAPTER 8.3 rule 4): drop the result of an in-flight call.

 Returns True if the result was dropped before delivery. After delivery the adapter's sending claim
 suppresses the response; if the adapter then reports a path V image as sent without a response,
 ``perception_image_orphaned`` is posted (see:meth:`on_delivered`).
 """
        with self._lock:
            c = self._calls.get(call_id)
            if c is None:
                return False
            never_ran = c.state == "queued"
            if c.state in ("queued", "running"):
                c.state = "cancelled"
                c.t_cancel = float(t_mono)
                dropped = True
            else:
                if c.state == "delivered":
                    c.cancel_after_delivery = True
                dropped = False
        if never_ran:
            self._finalize_cancelled(call_id)  # the worker skips it; record it now
        return dropped

    def close(self, timeout_s: float) -> Mapping[str, Any]:
        """Quiesce (C-20): finish the queue within ``timeout_s``, then drop what is left.

 Returns ``{"dropped": [call_id,...], "unreported": [...], "n_calls", "degraded_reasons",
 "latency"}``; the harness emits ``perception_dropped`` from it.
 """
        with self._lock:
            already = self._closed
            self._closed = True
        if not already:
            self._queue.put(None)
        if self._worker is not None:
            self._worker.join(max(0.0, timeout_s))
        dropped: list[str] = []
        unreported: list[str] = []
        with self._lock:
            for c in self._calls.values():
                if c.state in ("queued", "running"):
                    c.state = "dropped"
                    dropped.append(c.call_id)
                elif c.state == "delivered":
                    unreported.append(c.call_id)
        t_close = self._clock.now()
        for cid in dropped:
            c = self._calls[cid]
            self._post(
                t_close,
                "perception",
                self._perception_payload(
                    c,
                    c.result,
                    outcome="dropped",
                    t_image_sent=None,
                    t_response_sent=None,
                ),
            )
        for cid in unreported:
            self._finalize(cid, t_image_sent=None, t_response_sent=None, reported=False)
        return {
            "dropped": dropped,
            "unreported": unreported,
            "n_calls": len(self._calls),
            "degraded_reasons": list(self.degraded_reasons),
            "latency": self.latency_summary(),
        }

    # ================================================================== adapter report
    def on_delivered(
        self,
        call_id: str,
        *,
        t_image_sent: Optional[float],
        t_response_sent: Optional[float],
    ) -> None:
        """The adapter's report after its sends returned: ``t_image_sent`` (path V video message, or the
 response time on path F) and ``t_response_sent`` (None when the sending claim refused the
 response, for example after a server cancellation)."""
        self._finalize(
            call_id,
            t_image_sent=t_image_sent,
            t_response_sent=t_response_sent,
            reported=True,
        )

    # ================================================================== latency
    @property
    def degraded_reasons(self) -> tuple[str, ...]:
        """``("perception_latency",)`` when any path's p95 is above its target (ADAPTER 7.5)."""
        with self._lock:
            for group, values in self._latency_ms.items():
                p = _p95(values)
                if p is not None and p > self._targets[group] * 1000.0 + _EPS:
                    return ("perception_latency",)
        return ()

    def latency_summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                group: {
                    "n": len(v),
                    "p95_ms": _p95(v),
                    "target_ms": self._targets[group] * 1000.0,
                }
                for group, v in self._latency_ms.items()
            }

    # ================================================================== worker
    def _run(self) -> None:
        while True:
            call_id = self._queue.get()
            if call_id is None:
                return
            with self._lock:
                c = self._calls.get(call_id)
                if c is None or c.state != "queued":
                    continue
                c.state = "running"
                c.t_start = self._clock.now()
            try:
                res = self.run_call(c.name, c.args, call_id=call_id)
            except Exception as e:  # never let one call kill the worker
                logger.exception(f"perception {c.name} {call_id} failed")
                res = PerceptionResult(
                    output={
                        "status": "failed",
                        "reason": "internal_error",
                        "detail": f"{type(e).__name__}: {e}",
                    },
                    outcome="failed",
                    error=True,
                )
            res.timings["queue_wait_ms"] = _ms((c.t_start or c.t_call) - c.t_call)
            self._deliver(call_id, res)

    def _deliver(self, call_id: str, res: PerceptionResult) -> None:
        t_ready = self._clock.now()
        path = "F" if res.image is None else self.agent_setup.delivery_path
        slot_t: Optional[float] = None
        with self._lock:
            c = self._calls[call_id]
            if c.state != "running":  # cancelled or dropped while running
                c.result = res
                cancelled = c.state == "cancelled"
            else:
                cancelled = False
                if res.image is not None and path == "V":
                    if self.agent_setup.perception_slot_policy == "next_free_slot":
                        assert self._sender is not None
                        slot_t = self._sender.claim_next_free_slot(t_ready, call_id)
                    else:
                        slot_t = t_ready  # PV1: bursts above 1 fps are kept, the image goes at once
                    res.timings["slot_wait_ms"] = _ms(slot_t - t_ready)
                c.state = "delivered"
                c.result, c.path, c.image_slot_t, c.t_ready = res, path, slot_t, t_ready
        if cancelled:
            self._finalize_cancelled(call_id)
            return
        if c.state != "delivered":
            return
        if res.image is not None and self._writer is not None:
            self._writer.put(f"frames/perception/{call_id}.jpg", res.image, "file")
        response = {"error": res.output} if res.error else {"output": res.output}
        timings = dict(res.timings)
        timings["t_call"] = c.t_call
        timings["t_ready"] = t_ready
        try:
            self._sink.deliver_perception_result(
                call_id,
                c.name,
                response,
                image_jpeg=res.image,
                image_slot_t=slot_t,
                path=path,  # type: ignore[arg-type]
                timings=timings,
            )
        except Exception:
            logger.exception(f"perception {call_id}: deliver_perception_result raised")

    # ================================================================== finalize and events
    def _finalize_cancelled(self, call_id: str) -> None:
        with self._lock:
            c = self._calls[call_id]
            if c.state == "finalized":
                return
            c.state = "finalized"
            t = c.t_cancel if c.t_cancel is not None else self._clock.now()
            res = c.result
        self._post(
            t,
            "perception",
            self._perception_payload(
                c, res, outcome="cancelled", t_image_sent=None, t_response_sent=None
            ),
        )

    def _finalize(
        self,
        call_id: str,
        *,
        t_image_sent: Optional[float],
        t_response_sent: Optional[float],
        reported: bool,
    ) -> None:
        with self._lock:
            c = self._calls.get(call_id)
            if c is None or c.state != "delivered":
                if c is None:
                    logger.warning(
                        f"perception on_delivered for unknown call {call_id}"
                    )
                return
            c.state = "finalized"
            res = c.result
            assert res is not None
            group = "text" if res.image is None else f"path_{c.path}"
            if t_response_sent is not None:
                self._latency_ms.setdefault(group, []).append(
                    _ms(t_response_sent - c.t_call)
                )
        if res.image is not None and t_image_sent is not None:
            self._post(
                t_image_sent,
                "frame_sent",
                self._frame_sent_payload(c, res, t_image_sent),
            )
            if c.path == "V" and self._sender is not None:
                # E4 (G30); idempotent if the adapter already armed it right after the image
                self._sender.request_live_refresh(t_image_sent, call_id)
        if (
            c.cancel_after_delivery
            and t_image_sent is not None
            and t_response_sent is None
        ):
            self._post(
                t_image_sent,
                "perception_image_orphaned",
                {
                    "call_id": call_id,
                    "tool": c.name,
                    "frame": res.frame.seq if res.frame else None,
                },
            )
        outcome = (
            res.outcome
            if t_response_sent is not None
            else ("suppressed" if reported else res.outcome)
        )
        t_evt = (
            t_response_sent
            if t_response_sent is not None
            else (t_image_sent if t_image_sent is not None else self._clock.now())
        )
        payload = self._perception_payload(
            c,
            res,
            outcome=outcome,
            t_image_sent=t_image_sent,
            t_response_sent=t_response_sent,
        )
        if not reported:
            payload["delivery_unreported"] = True
        self._post(t_evt, "perception", payload)

    def _perception_payload(
        self,
        c: _Call,
        res: Optional[PerceptionResult],
        *,
        outcome: str,
        t_image_sent: Optional[float],
        t_response_sent: Optional[float],
    ) -> dict[str, Any]:
        tm = dict(res.timings) if res is not None else {}
        if (
            res is not None
            and res.image is not None
            and t_image_sent is not None
            and c.t_ready is not None
        ):
            tm["slot_wait_ms"] = _ms(t_image_sent - c.t_ready)  # actual, not planned
        return {
            "call_id": c.call_id,
            "tool": c.name,
            "args": dict(c.args),
            "t_call": c.t_call,
            "t_ready": c.t_ready,
            "t_image_sent": t_image_sent,
            "t_response_sent": t_response_sent,
            "total_ms": _ms(t_response_sent - c.t_call)
            if t_response_sent is not None
            else None,
            "outcome": outcome,
            "status": res.output.get("status") if res is not None else None,
            "frame": res.frame.seq
            if res is not None and res.frame is not None
            else None,
            "crop_rect": res.crop_rect if res is not None else None,
            "path": c.path,
            "image_slot_t": c.image_slot_t,
            "geometry_mode": res.geometry_mode if res is not None else None,
            "geometry_epoch_mismatch": res.geometry_epoch_mismatch
            if res is not None
            else None,
            "queue_wait_ms": tm.get("queue_wait_ms"),
            "fresh_wait_ms": tm.get("fresh_wait_ms"),
            "geometry_ms": tm.get("geometry_ms"),
            "crop_ms": tm.get("crop_ms"),
            "encode_ms": tm.get("encode_ms"),
            "slot_wait_ms": tm.get("slot_wait_ms"),
            "fresh": tm.get("fresh"),
        }

    def _frame_sent_payload(
        self, c: _Call, res: PerceptionResult, t_sent: float
    ) -> dict[str, Any]:
        f = res.frame
        slot = None
        if c.image_slot_t is not None and self._sender is not None and c.path == "V":
            slot = self._sender.slot_of(c.image_slot_t)
        return {
            "capture_id": f.seq if f is not None else None,
            "kind": "perception",
            "tool": c.name,
            "call_id": c.call_id,
            "trigger": None,
            "slot": slot,
            "t_slot": c.image_slot_t,
            "t_capture": f.t_req if f is not None else None,
            "age_ms": _ms(t_sent - f.t_resp) if f is not None else None,
            "bytes": len(res.image or b""),
            "long_side": res.image_long_side,
            "media_resolution": (
                _short_media(self.agent_setup.perception_media_resolution)
                if c.path == "V"
                else None
            ),
            "same_pixels_as": None,
            "path": c.path,
        }

    def _post(self, t_mono: float, kind: str, payload: dict[str, Any]) -> None:
        if self._events is not None:
            self._events.post(t_mono, kind, payload, source=EVENT_SOURCE)

    # ================================================================== the tools (synchronous core)
    def run_call(
        self, name: str, args: Mapping[str, Any], *, call_id: str = ""
    ) -> PerceptionResult:
        """Run one tool synchronously and return its result (the worker's body; tests call it directly)."""
        if name not in self.agent_setup.perception_tools:
            raise PerceptionError(f"{self.agent_setup.label} has no perception tool {name!r}")
        args = dict(args or {})
        if name == "zoom":
            return self._zoom(args, call_id)
        if name == "look":
            return self._look(args)
        if name == "recall":
            return self._recall(args, call_id)
        if name == "read_cells":
            return self._read_cells(args, call_id)
        if name == "get_view":
            return self._get_view(args, call_id)
        raise PerceptionError(f"unknown perception tool {name!r}")

    @property
    def _delivered_as(self) -> str:
        return "video_frame" if self.agent_setup.delivery_path == "V" else "inline_image"

    # ==== frames
    def _done_t(self) -> Optional[float]:
        if self._last_completion_t is not None:
            return self._last_completion_t()
        if self._sender is not None:
            return self._sender.last_completion_t
        return None

    def _fresh_frame(self, timings: dict[str, float]) -> Optional[ScreenFrame]:
        """ADAPTER 7.1: newest native frame, or a capture taken after the last finished action."""
        assert self._ring is not None and self._capturer is not None
        now = self._clock.now()
        newest = self._ring.newest_before(now + _EPS)
        t_done = self._done_t()
        timings["fresh_wait_ms"] = 0.0
        timings["fresh"] = 1.0
        if t_done is not None and (newest is None or t_done > newest.t_resp):
            t0 = self._clock.now()
            fresh = self._capturer.capture_now(
                self._capture_now_timeout_s, after_t=t_done
            )
            timings["fresh_wait_ms"] = _ms(self._clock.now() - t0)
            if fresh is not None:
                return fresh
            timings["fresh"] = (
                0.0  # 400 ms bound hit; serve the newest frame, logged stale
            )
        elif newest is None:
            t0 = self._clock.now()
            newest = self._capturer.capture_now(self._capture_now_timeout_s)
            timings["fresh_wait_ms"] = _ms(self._clock.now() - t0)
        return newest

    def _decode(self, f: ScreenFrame) -> Image.Image:
        img = Image.open(io.BytesIO(f.native_jpeg))
        return img.convert("RGB")

    # ==== geometry
    def _current_snapshot(self) -> Optional[ViewSnapshot]:
        assert self._geometry is not None
        snap = self._geometry.current()
        if snap is not None:
            with self._lock:
                self._snapshots[snap.view_epoch] = snap
        return snap

    def _snapshot_for_epoch(self, epoch: Optional[int]) -> Optional[ViewSnapshot]:
        cur = self._current_snapshot()
        if epoch is None or (cur is not None and cur.view_epoch == epoch):
            return cur
        with self._lock:
            cached = self._snapshots.get(epoch)
        if cached is not None:
            return cached
        if self._snapshot_lookup is not None:
            snap = self._snapshot_lookup(epoch)
            if snap is not None:
                with self._lock:
                    self._snapshots[epoch] = snap
                return snap
        return None

    def _reader_call(self, op: str, args: dict[str, Any], call_id: str) -> ExecResult:
        assert self._reader is not None
        fut = self._reader.submit(op, args, queue="perception", tag=call_id or op)
        return fut.result(timeout=self._reader_timeout_s)

    # ==== zoom and recall-with-target
    def _crop_target(
        self,
        target_text: Any,
        frame: ScreenFrame,
        snap: Optional[ViewSnapshot],
        *,
        call_id: str,
        label_fn: Callable[[str], str],
        timings: dict[str, float],
        live: bool,
    ) -> PerceptionResult:
        """Shared crop path of ``zoom`` (live frame) and ``recall`` with a target (stored geometry)."""
        try:
            tgt = parse_target(target_text)
        except ValueError as e:
            return PerceptionResult(
                {"status": "bad_target", "detail": str(e)}, "bad_target"
            )
        # another window in front, or just back: the Calc geometry may not match the pixels
        fg = self._foreground
        sheet_in_front = True if fg is None else fg.during(frame.t_req, frame.t_resp)
        if isinstance(tgt, RangeTarget) and fg is not None:
            reason = detail = None
            if sheet_in_front is not True:
                reason, detail = "spreadsheet_not_on_screen", SPREADSHEET_NOT_ON_SCREEN_DETAIL
            else:
                since = fg.in_front_since(frame.t_req)
                if snap is not None and since is not None and snap.t_resp < since - _EPS:
                    reason, detail = "spreadsheet_layout_not_ready", SPREADSHEET_LAYOUT_NOT_READY_DETAIL
            if reason is not None:
                shown_sheet = snap.sheet_shown if snap is not None else None
                return PerceptionResult(
                    {
                        "status": "not_visible",
                        "reason": reason,
                        "target": tgt.text_on(shown_sheet) if shown_sheet else tgt.a1,
                        "detail": detail,
                    },
                    "not_visible",
                    frame=frame,
                )
        t0 = self._clock.now()
        img = self._decode(frame)
        W, H = img.size
        geometry_mode = "snapshot"
        extra: dict[str, Any] = {}
        cols: list[tuple[str, int, int]] = []
        rows: list[tuple[int, int, int]] = []
        if isinstance(tgt, ScreenTarget):
            target_str = shown = tgt.text
            box = tgt.box_px(W, H)
            if snap is not None and sheet_in_front is True:  # no grid bands over another window
                cols, rows = _all_edges(snap)
            row_h = _mean_size(rows) if rows else None
            col_w = _mean_size(cols) if cols else None
        else:
            if snap is None:
                return PerceptionResult(
                    {
                        "status": "not_available" if not live else "failed",
                        "reason": "no_geometry",
                        "detail": "No screen layout is known for that frame, so the range cannot be located.",
                    },
                    "not_available" if not live else "failed",
                    frame=frame,
                    error=live,
                )
            sheet = tgt.sheet or snap.sheet_shown
            target_str = tgt.text_on(snap.sheet_shown)
            if sheet.casefold() != snap.sheet_shown.casefold():
                return PerceptionResult(
                    {
                        "status": "not_visible",
                        "reason": "sheet_not_active",
                        "target": target_str,
                        "sheet_shown": snap.sheet_shown,
                    },
                    "not_visible",
                    frame=frame,
                )
            all_cols, all_rows = _all_edges(snap)
            row_h, col_w = _mean_size(all_rows), _mean_size(all_cols)
            if snap.frozen_or_split:
                # frozen or split panes: per-call cell_to_screen (7.2, geometry_mode per_call)
                geometry_mode = "per_call"
                tg = self._clock.now()
                er = self._reader_call(
                    "cell_to_screen",
                    {"sheet": snap.sheet_shown, "range": tgt.a1},
                    call_id,
                )
                timings["geometry_ms"] = _ms(self._clock.now() - tg)
                p = er.payload or {}
                if not er.ok:
                    return PerceptionResult(
                        {
                            "status": "failed",
                            "reason": "vm_error",
                            "detail": er.error or "cell_to_screen failed",
                        },
                        "failed",
                        frame=frame,
                        error=True,
                        geometry_mode=geometry_mode,
                    )
                if not p.get("visible"):
                    out = {
                        "status": "not_visible",
                        "reason": p.get("reason") or "off_screen",
                        "target": target_str,
                    }
                    if out["reason"] == "sheet_not_active":
                        out["sheet_shown"] = snap.sheet_shown
                    else:
                        out["visible_range"] = snap.visible_range
                    return PerceptionResult(
                        out, "not_visible", frame=frame, geometry_mode=geometry_mode
                    )
                x, y, w, h = (int(v) for v in (p.get("visible_rect") or p["rect"]))
                box = (x, y, x + w, y + h)
                shown = tgt.a1
                cols, rows = _edges_in(snap, tgt.c0, tgt.r0, tgt.c1, tgt.r1)
            else:
                vb = _visible_bounds(snap)
                if vb is None:
                    return PerceptionResult(
                        {
                            "status": "failed",
                            "reason": "no_geometry",
                            "detail": "visible range unknown",
                        },
                        "failed",
                        frame=frame,
                        error=True,
                    )
                vc0, vr0, vc1, vr1 = vb
                c0, r0 = max(tgt.c0, vc0), max(tgt.r0, vr0)
                c1, r1 = min(tgt.c1, vc1), min(tgt.r1, vr1)
                cols, rows = (
                    _edges_in(snap, c0, r0, c1, r1)
                    if c0 <= c1 and r0 <= r1
                    else ([], [])
                )
                if not cols or not rows:
                    return PerceptionResult(
                        {
                            "status": "not_visible",
                            "reason": "off_screen",
                            "target": target_str,
                            "visible_range": snap.visible_range,
                        },
                        "not_visible",
                        frame=frame,
                    )
                inter = RangeTarget(None, c0, r0, c1, r1)
                shown = inter.a1
                if (c0, r0, c1, r1) != (tgt.c0, tgt.r0, tgt.c1, tgt.r1):
                    extra["clipped_to"] = shown
                box = (
                    min(a for _, a, _ in cols),
                    min(a for _, a, _ in rows),
                    max(b for _, _, b in cols),
                    max(b for _, _, b in rows),
                )
        if "geometry_ms" not in timings:
            timings["geometry_ms"] = _ms(self._clock.now() - t0)
        bx0, by0, bx1, by1 = box
        bx0, by0 = max(0, bx0 - PAD_PX), max(0, by0 - PAD_PX)
        bx1, by1 = min(W, bx1 + PAD_PX), min(H, by1 + PAD_PX)
        if bx1 <= bx0 or by1 <= by0:
            return PerceptionResult(
                {"status": "not_visible", "reason": "off_screen", "target": target_str},
                "not_visible",
                frame=frame,
                geometry_mode=geometry_mode,
            )
        native_long = max(bx1 - bx0, by1 - by0)
        cap = self.agent_setup.zoom_max_native_long_side
        if native_long > cap:
            usable = cap - 2 * PAD_PX
            out = {
                "status": "too_large",
                "target": target_str,
                "max_rows": int(usable // row_h) if row_h else None,
                "max_cols": int(usable // col_w) if col_w else None,
                "detail": "The target is too big to read in one close-up; zoom on a smaller part.",
            }
            return PerceptionResult(
                out, "too_large", frame=frame, geometry_mode=geometry_mode
            )
        tc = self._clock.now()
        canvas, meta = render_zoom(
            img,
            (bx0, by0, bx1, by1),
            label=label_fn(target_str),
            cols=cols,
            rows=rows,
            long_side=self.agent_setup.perception_image_long_side,
        )
        timings["crop_ms"] = _ms(self._clock.now() - tc)
        te = self._clock.now()
        jpeg = encode_jpeg(canvas, ZOOM_JPEG_Q, subsampling=0)
        timings["encode_ms"] = _ms(self._clock.now() - te)
        row_px = None
        if rows:
            row_px = round((rows[0][2] - rows[0][1]) * meta["scale"], 1)
        elif row_h:
            row_px = round(row_h * meta["scale"], 1)
        out = {
            "status": "ok",
            "frame": frame.seq,
            "target": target_str,
            "shown": shown,
            "row_px": row_px,
        }
        out.update(extra)
        return PerceptionResult(
            out,
            "ok",
            image=jpeg,
            image_long_side=max(canvas.size),
            frame=frame,
            crop_rect=[bx0, by0, bx1 - bx0, by1 - by0],
            geometry_mode=geometry_mode,
        )

    def _zoom(self, args: Mapping[str, Any], call_id: str) -> PerceptionResult:
        timings: dict[str, float] = {}
        frame = self._fresh_frame(timings)
        if frame is None:
            return self._no_frame(timings)
        snap = self._snapshot_for_epoch(frame.view_epoch)
        mismatch = False
        if snap is None:
            # a fresh capture can be newer than the last geometry refresh; the current view is the best
            # available layout for a live frame, and the mismatch is logged
            snap = self._current_snapshot()
            mismatch = snap is not None
        elif self._foreground is not None:
            # the frame's snapshot was read before the spreadsheet came back (stale window origin);
            # a current snapshot read since then describes the same live screen
            since = self._foreground.in_front_since(frame.t_req)
            if since is not None and snap.t_resp < since - _EPS:
                cur = self._current_snapshot()
                if cur is not None and cur.t_resp >= since - _EPS:
                    snap, mismatch = cur, True
        res = self._crop_target(
            args.get("target"),
            frame,
            snap,
            call_id=call_id,
            label_fn=lambda t: zoom_label(t, frame.seq),
            timings=timings,
            live=True,
        )
        res.timings.update(timings)
        res.geometry_epoch_mismatch = mismatch
        if res.outcome == "ok":
            age_ms = _ms(self._clock.now() - frame.t_resp)
            res.output["age_ms"] = round(age_ms)
            res.output["delivered_as"] = self._delivered_as
            res.output["note"] = perception_note(
                "zoom",
                self.agent_setup.delivery_path,
                frame=frame.seq,
                target=res.output["target"],
            )
        return res

    def _look(self, args: Mapping[str, Any]) -> PerceptionResult:
        timings: dict[str, float] = {}
        frame = self._fresh_frame(timings)
        if frame is None:
            return self._no_frame(timings)
        timings["geometry_ms"] = 0.0
        tc = self._clock.now()
        age_s = max(0.0, tc - frame.t_resp)
        canvas = render_full(
            self._decode(frame),
            label=look_label(frame.seq, age_s),
            long_side=self.agent_setup.look_long_side,
        )
        timings["crop_ms"] = _ms(self._clock.now() - tc)
        te = self._clock.now()
        jpeg = encode_jpeg(canvas, FULL_JPEG_Q)
        timings["encode_ms"] = _ms(self._clock.now() - te)
        out = {
            "status": "ok",
            "frame": frame.seq,
            "age_ms": round(age_s * 1000.0),
            "delivered_as": self._delivered_as,
            "note": perception_note("look", self.agent_setup.delivery_path, frame=frame.seq),
        }
        return PerceptionResult(
            out,
            "ok",
            image=jpeg,
            image_long_side=max(canvas.size),
            frame=frame,
            crop_rect=[0, 0, frame.w, frame.h],
            timings=timings,
        )

    def _recall(self, args: Mapping[str, Any], call_id: str) -> PerceptionResult:
        assert self._ring is not None and self._keyframes is not None
        timings: dict[str, float] = {"fresh_wait_ms": 0.0}
        raw = args.get("seconds_ago")
        if (
            isinstance(raw, bool)
            or not isinstance(raw, (int, float))
            or not (RECALL_MIN_S - _EPS <= float(raw) <= RECALL_MAX_S + _EPS)
        ):
            return PerceptionResult(
                {
                    "status": "bad_argument",
                    "detail": f"seconds_ago must be a number from {RECALL_MIN_S} to {int(RECALL_MAX_S)}.",
                },
                "bad_argument",
                timings=timings,
            )
        now = self._clock.now()
        t_at = now - float(raw)
        cands = [
            f
            for f in (self._keyframes.at_or_before(t_at), self._ring.at_or_before(t_at))
            if f is not None
        ]
        if not cands:
            return PerceptionResult(
                {
                    "status": "not_available",
                    "seconds_ago": raw,
                    "detail": "No stored frame from that time.",
                },
                "not_available",
                timings=timings,
            )
        frame = max(cands, key=lambda f: (f.t_req, f.seq))
        age_s = max(0.0, now - frame.t_req)
        target = args.get("target")
        if target not in (None, ""):
            snap = self._snapshot_for_epoch(frame.view_epoch)
            res = self._crop_target(
                target,
                frame,
                snap,
                call_id=call_id,
                label_fn=lambda t: recall_label(age_s, frame.seq, t),
                timings=timings,
                live=False,
            )
            res.timings.update(timings)
            if res.outcome != "ok":
                return res
            out = res.output
            note_target = out["target"]
        else:
            tc = self._clock.now()
            canvas = render_full(
                self._decode(frame),
                label=recall_label(age_s, frame.seq),
                long_side=self.agent_setup.look_long_side,
            )
            timings["geometry_ms"] = 0.0
            timings["crop_ms"] = _ms(self._clock.now() - tc)
            te = self._clock.now()
            jpeg = encode_jpeg(canvas, FULL_JPEG_Q)
            timings["encode_ms"] = _ms(self._clock.now() - te)
            out = {"status": "ok", "frame": frame.seq}
            res = PerceptionResult(
                out,
                "ok",
                image=jpeg,
                image_long_side=max(canvas.size),
                frame=frame,
                crop_rect=[0, 0, frame.w, frame.h],
                timings=timings,
            )
            note_target = None
        out["seconds_ago"] = raw
        out["t_rel_s"] = round(-age_s, 3)
        out["age_ms"] = round(age_s * 1000.0)
        out["delivered_as"] = self._delivered_as
        out["note"] = perception_note(
            "recall",
            self.agent_setup.delivery_path,
            frame=frame.seq,
            target=note_target,
            seconds=age_s,
        )
        return res

    def _no_frame(self, timings: dict[str, float]) -> PerceptionResult:
        return PerceptionResult(
            {
                "status": "failed",
                "reason": "no_frame",
                "detail": "No screen capture is available yet.",
            },
            "failed",
            timings=timings,
            error=True,
        )

    # ==== text tools (C, AOR)
    def _read_cells(self, args: Mapping[str, Any], call_id: str) -> PerceptionResult:
        timings: dict[str, float] = {
            "fresh_wait_ms": 0.0,
            "crop_ms": 0.0,
            "encode_ms": 0.0,
        }
        rng, what = args.get("range"), args.get("what", "display")
        if not isinstance(rng, str) or not rng.strip():
            return PerceptionResult(
                {
                    "status": "bad_argument",
                    "detail": "range is required, for example Orders!A1:D10.",
                },
                "bad_argument",
                timings=timings,
            )
        if what not in ("display", "formula"):
            return PerceptionResult(
                {
                    "status": "bad_argument",
                    "detail": "what must be display or formula.",
                },
                "bad_argument",
                timings=timings,
            )
        t0 = self._clock.now()
        er = self._reader_call("read_cells", {"range": rng, "what": what}, call_id)
        timings["geometry_ms"] = _ms(self._clock.now() - t0)
        p = er.payload or {}
        if er.ok:
            out = {
                "status": "ok",
                "tsv": p.get("tsv", ""),
                "visible_part": p.get("visible_part"),
                "clipped": bool(p.get("clipped", False)),
            }
            return PerceptionResult(out, "ok", timings=timings)
        return self._map_read_error(er, timings)

    def _get_view(self, args: Mapping[str, Any], call_id: str) -> PerceptionResult:
        timings: dict[str, float] = {
            "fresh_wait_ms": 0.0,
            "crop_ms": 0.0,
            "encode_ms": 0.0,
        }
        t0 = self._clock.now()
        er = self._reader_call("get_view", {}, call_id)
        timings["geometry_ms"] = _ms(self._clock.now() - t0)
        if not er.ok:
            return self._map_read_error(er, timings)
        view = (er.payload or {}).get("view") or {}
        out = {"status": "ok"}
        for k in (
            "sheet",
            "visible_range",
            "active_cell",
            "selection",
            "pointer_cell",
            "edit_mode",
            "dialog",
        ):
            out[k] = view.get(k)
        return PerceptionResult(out, "ok", timings=timings)

    def _map_read_error(
        self, er: ExecResult, timings: dict[str, float]
    ) -> PerceptionResult:
        """calc_ops error strings ``not_visible: ...``, ``too_large: ...``, ``bad_argument: ...`` (7.4)."""
        msg = (
            (er.payload or {}).get("error")
            or er.error
            or er.transport_error
            or "VM read failed"
        )
        msg = str(msg)
        head, _, detail = msg.partition(":")
        head = head.strip()
        detail = detail.strip() or msg
        if head == "not_visible":
            snap = self._geometry.current() if self._geometry is not None else None
            out = {
                "status": "not_visible",
                "detail": detail,
                "visible_range": snap.visible_range if snap is not None else None,
            }
            return PerceptionResult(out, "not_visible", timings=timings)
        if head == "too_large":
            return PerceptionResult(
                {"status": "too_large", "detail": detail}, "too_large", timings=timings
            )
        if head == "bad_argument":
            return PerceptionResult(
                {"status": "bad_argument", "detail": detail},
                "bad_argument",
                timings=timings,
            )
        return PerceptionResult(
            {"status": "failed", "reason": "vm_error", "detail": msg},
            "failed",
            timings=timings,
            error=True,
        )


def _ms(seconds: float) -> float:
    return round(seconds * 1000.0, 1)


def _p95(values: Sequence[float]) -> Optional[float]:
    """Nearest-rank p95 (conservative on small samples: with fewer than 20 calls it is the maximum)."""
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def _short_media(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    return value.replace("MEDIA_RESOLUTION_", "")
