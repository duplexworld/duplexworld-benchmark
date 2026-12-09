# VISTA-style model-directed inspection (X9): a lossless frame archive and an inspect handler, off by default
"""Model-directed inspection of the frames the agent already received (X9, ``docs/INSPECT_TOOL.md``).

In plain words: the harness keeps every video frame it sent, like a photo album, and the agent may ask to look
again, closely, at any part of any of them. The close-up is cut exactly from the frame it received and enlarged; it
is never a new picture and nothing is drawn on it.

Parts, all world-agnostic (no world runtime is imported):

- ``FrameArchive``: every frame sent, indexed by frame number and by call time (seconds since the call started).
 It references the files each world already writes (nothing is copied) or holds the bytes it is given, unchanged,
 so a crop is cut from exactly the JPEG the agent received. Loaders: ``from_calc_record`` (CalcWorld and
 ComputerUseWorld, ``calc/frames/agent/<seq>.jpg`` with ``frame_sent`` events), ``from_sent_log`` (a text world and
 HomeWorld, ``sent.jsonl`` rows of kind ``frame``), ``from_record`` (detects which).
- ``inspect(archive, question, views)``: 1 to 16 views, each with a label, a frame (by number, by call time, by
 seconds before now, default the latest) and an optional region; returns exact crops enlarged proportionally to fit
 ``max_side`` (Lanczos by default, nearest as an option), as PNG, with the label, frame number, frame time, region and
 sizes in the reply text. Never raises for bad arguments: the result has ``ok`` False and a clear text.
- ``to_function_response``: shapes a result like the calc adapter's path F tool replies (text plus inline images).
- ``InspectSettings`` and ``InspectTool``: ``enabled`` is False by default, so a world that builds the tool without
 turning it on exposes nothing and refuses every call. No world builds it today.

Region units (default ``norm1000``): x, y, width, height in 0 to 1000 across the whole frame, 0,0 at the top left (the
box convention Gemini models are trained on, and the 0 to 999 screen rectangles ComputerUseWorld's zoom already takes).
``fraction`` (0 to 1) and ``pixel`` (the archived frame's own pixels) are the alternatives. A region must start inside
the frame and have a positive size; a far edge past the frame is clamped to the edge and the reply says so.
"""

from __future__ import annotations

import base64
import bisect
import hashlib
import io
import json
import math
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping, Optional, Sequence, Union

from PIL import Image

__all__ = [
    "MAX_VIEWS",
    "DEFAULT_MAX_SIDE",
    "REGION_UNITS",
    "RESAMPLE_NAMES",
    "DRAFT_DECLARATION_PATH",
    "ArchivedFrame",
    "FrameArchive",
    "InspectImage",
    "InspectResult",
    "InspectSettings",
    "InspectTool",
    "inspect",
    "to_function_response",
    "load_draft_declaration",
]

MAX_VIEWS = 16
DEFAULT_MAX_SIDE = 1024
MAX_QUESTION_CHARS = 500
MAX_LABEL_CHARS = 80
MIN_CROP_PX = 2
REGION_UNITS: dict[str, Optional[float]] = {"norm1000": 1000.0, "fraction": 1.0, "pixel": None}
RESAMPLE_NAMES: dict[str, Image.Resampling] = {
    "lanczos": Image.Resampling.LANCZOS,
    "nearest": Image.Resampling.NEAREST,
}
VIEW_KEYS = frozenset({"label", "frame", "t", "seconds_ago", "region"})
REGION_KEYS = ("x", "y", "width", "height")
DRAFT_DECLARATION_PATH = Path(__file__).with_name("inspect_tool_draft.json")
_EPS = 1e-9

ImageSource = Union[bytes, bytearray, memoryview, str, Path]


# ====================================================================================================== archive
@dataclass(frozen=True)
class ArchivedFrame:
    """One frame the agent received: its number, its call time and where its exact bytes are."""

    seq: int
    t: float
    path: Optional[Path] = None
    data: Optional[bytes] = None
    meta: Mapping[str, Any] = field(default_factory=dict)

    def read_bytes(self) -> bytes:
        if self.data is not None:
            return self.data
        if self.path is None:
            raise FileNotFoundError(f"frame {self.seq} has neither bytes nor a path")
        return Path(self.path).read_bytes()

    def open(self) -> Image.Image:
        """The decoded frame as RGB (fully loaded, the file is closed)."""
        with Image.open(io.BytesIO(self.read_bytes())) as im:
            return im.convert("RGB")


class FrameArchive:
    """Every frame sent to the agent, by number and by call time. Thread-safe: a sender may add while a tool reads.

 Frames are kept in call-time order (ties by number). ``at_time(t)`` is the frame the agent had at ``t``: the last
 one sent at or before ``t``.
 """

    def __init__(self, *, source: str = "memory") -> None:
        self.source = source
        self._lock = threading.Lock()
        self._keys: list[tuple[float, int]] = []
        self._frames: list[ArchivedFrame] = []
        self._by_seq: dict[int, ArchivedFrame] = {}
        self.load_notes: dict[str, Any] = {}

    # ------------------------------------------------------------------ building
    def add(self, seq: int, t: float, image: ImageSource, meta: Optional[Mapping[str, Any]] = None) -> ArchivedFrame:
        """Archive one sent frame. ``image`` is the bytes as sent (kept as they are) or the path of the file a world
 already wrote (referenced, not copied). A frame number may be added once."""
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise TypeError(f"frame number must be an int, got {seq!r}")
        t = float(t)
        if not math.isfinite(t):
            raise ValueError(f"frame {seq}: time {t!r} is not finite")
        if isinstance(image, (bytes, bytearray, memoryview)):
            frame = ArchivedFrame(seq=seq, t=t, data=bytes(image), meta=dict(meta or {}))
        elif isinstance(image, (str, Path)):
            frame = ArchivedFrame(seq=seq, t=t, path=Path(image), meta=dict(meta or {}))
        else:
            raise TypeError(f"frame {seq}: image must be bytes or a path, got {type(image).__name__}")
        key = (t, seq)
        with self._lock:
            if seq in self._by_seq:
                raise ValueError(f"frame {seq} is already archived")
            i = bisect.bisect_right(self._keys, key)
            self._keys.insert(i, key)
            self._frames.insert(i, frame)
            self._by_seq[seq] = frame
        return frame

    # ------------------------------------------------------------------ lookups
    def __len__(self) -> int:
        with self._lock:
            return len(self._frames)

    def __iter__(self) -> Iterator[ArchivedFrame]:
        return iter(self.frames)

    @property
    def frames(self) -> list[ArchivedFrame]:
        with self._lock:
            return list(self._frames)

    def latest(self) -> Optional[ArchivedFrame]:
        with self._lock:
            return self._frames[-1] if self._frames else None

    def first(self) -> Optional[ArchivedFrame]:
        with self._lock:
            return self._frames[0] if self._frames else None

    def by_frame(self, seq: int) -> Optional[ArchivedFrame]:
        with self._lock:
            return self._by_seq.get(seq)

    def at_time(self, t: float) -> Optional[ArchivedFrame]:
        """The last frame sent at or before ``t`` (the one the agent had then); None before the first frame."""
        with self._lock:
            i = bisect.bisect_right(self._keys, (float(t) + _EPS, math.inf))
            return self._frames[i - 1] if i > 0 else None

    def span(self) -> Optional[tuple[float, float]]:
        with self._lock:
            return (self._frames[0].t, self._frames[-1].t) if self._frames else None

    def seq_range(self) -> Optional[tuple[int, int]]:
        with self._lock:
            return (min(self._by_seq), max(self._by_seq)) if self._by_seq else None

    # ------------------------------------------------------------------ loaders (read only; nothing is copied)
    @classmethod
    def from_calc_record(cls, record: Union[str, Path]) -> "FrameArchive":
        """A CalcWorld or ComputerUseWorld record: ``calc/frames/agent/<seq>.jpg`` are the exact bytes the frame sender
 sent; their times are the ``frame_sent`` events in ``calc/events.jsonl`` (``t_mono``, seconds since the
 episode clock started; ``payload.capture_id`` is the frame number). ``record`` is the ``calc`` directory or
 a run root holding exactly one ``artifacts/task_*/sim_*/calc``. Zoom images (``frames/perception``, sent
 inside tool replies) are left out: they are not part of the video."""
        calc = _find_calc_dir(Path(record))
        arc = cls(source=f"calc:{calc}")
        missing, dup, n_perception = 0, 0, 0
        with (calc / "events.jsonl").open() as fh:
            for line in fh:
                if '"frame_sent"' not in line:
                    continue
                ev = json.loads(line)
                if ev.get("kind") != "frame_sent":
                    continue
                p = ev.get("payload") or {}
                kind = p.get("payload_kind", p.get("kind"))
                seq = p.get("capture_id")
                if kind == "perception":
                    n_perception += 1
                    continue  # zoom images: inside tool replies, not part of the archive by default
                if kind not in (None, "passive") or seq is None:
                    continue
                path = calc / "frames" / "agent" / f"{int(seq):06d}.jpg"
                if not path.is_file():
                    missing += 1
                    continue
                if arc.by_frame(int(seq)) is not None:
                    dup += 1
                    continue
                arc.add(int(seq), float(ev["t_mono"]), path,
                        {"trigger": p.get("trigger"), "same_pixels_as": p.get("same_pixels_as"),
                         "media_resolution": p.get("media_resolution"), "t_capture": p.get("t_capture")})
        arc.load_notes.update(missing_files=missing, duplicates=dup, perception_frames_skipped=n_perception)
        return arc

    @classmethod
    def from_sent_log(cls, run_dir: Union[str, Path]) -> "FrameArchive":
        """A text world or HomeWorld record: ``sent.jsonl`` rows of kind ``frame`` are the video frames sent,
 with their call time ``t``, their number (``seq`` in a text world, ``n`` in HomeWorld) and the file ``path``
 relative to the run directory (a repeated text world picture points at its first file). Stills sent as
 clientContent and tool-reply pictures are other kinds and are not video."""
        root = Path(run_dir)
        arc = cls(source=f"sent_log:{root}")
        missing, dup = 0, 0
        with (root / "sent.jsonl").open() as fh:
            for i, line in enumerate(fh):
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                if row.get("kind") != "frame" or not row.get("path"):
                    continue
                seq = row.get("seq", row.get("n"))
                seq = int(seq) if seq is not None else i + 1
                path = root / row["path"]
                if not path.is_file():
                    missing += 1
                    continue
                if arc.by_frame(seq) is not None:
                    dup += 1
                    continue
                meta = {k: row[k] for k in ("summary", "pose", "during_assistant", "realtime") if k in row}
                arc.add(seq, float(row["t"]), path, meta)
        arc.load_notes.update(missing_files=missing, duplicates=dup)
        return arc


    @classmethod
    def from_record(cls, record: Union[str, Path]) -> "FrameArchive":
        """Detect the layout: a calc record (``events.jsonl`` plus ``frames/agent``), else a ``sent.jsonl`` log."""
        p = Path(record)
        try:
            return cls.from_calc_record(p)
        except FileNotFoundError:
            pass
        if (p / "sent.jsonl").is_file():
            return cls.from_sent_log(p)
        raise FileNotFoundError(f"{p}: no calc record (frames/agent, events.jsonl) and no sent.jsonl")


def _find_calc_dir(p: Path) -> Path:
    if (p / "frames" / "agent").is_dir() and (p / "events.jsonl").is_file():
        return p
    found = [d for d in p.glob("artifacts/task_*/sim_*/calc") if (d / "frames" / "agent").is_dir()]
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        raise ValueError(f"{p}: {len(found)} calc records; name one")
    raise FileNotFoundError(f"{p}: no calc record with frames/agent")


# ====================================================================================================== results
@dataclass(frozen=True)
class InspectImage:
    index: int  # 1-based, the view's position in the call
    label: str
    png: bytes
    width: int
    height: int

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.png).hexdigest()


@dataclass
class InspectResult:
    ok: bool
    text: str
    question: Optional[str] = None
    views: list[dict[str, Any]] = field(default_factory=list)
    images: list[InspectImage] = field(default_factory=list)
    error: Optional[str] = None

    def record(self) -> dict[str, Any]:
        """A JSON-safe log row (image sizes and hashes, not the bytes)."""
        return {
            "ok": self.ok,
            "question": self.question,
            "text": self.text,
            "error": self.error,
            "views": self.views,
            "images": [{"index": im.index, "label": im.label, "width": im.width, "height": im.height,
                        "png_bytes": len(im.png), "sha256": im.sha256} for im in self.images],
        }


def _refuse(text: str, question: Optional[str] = None) -> InspectResult:
    return InspectResult(ok=False, text=text, question=question, error=text)


class _ViewError(ValueError):
    pass


# ====================================================================================================== handler
def inspect(
    archive: FrameArchive,
    question: Any,
    views: Any,
    *,
    max_side: int = DEFAULT_MAX_SIDE,
    resample: str = "lanczos",
    region_units: str = "norm1000",
    max_views: int = MAX_VIEWS,
    max_scale: Optional[float] = None,
    now: Optional[float] = None,
) -> InspectResult:
    """Exact close-ups of archived frames, one per view, in the order asked.

 ``views``: a list of mappings with ``label`` (required) and at most one of ``frame`` (number), ``t`` (call time,
 the frame at or before it), ``seconds_ago`` (before ``now``); none of them means the latest frame. ``region``
 (optional) is ``{x, y, width, height}`` in ``region_units``; none means the whole frame. Each crop is enlarged by
 one factor on both sides so its long side fits ``max_side`` (never shrunk below its own pixels; ``max_scale``
 caps the factor). ``now`` defaults to the latest frame's time. Any invalid view refuses the whole call.
 """
    if resample not in RESAMPLE_NAMES:
        return _refuse(f"inspect is misconfigured: resample {resample!r} is not one of {sorted(RESAMPLE_NAMES)}")
    if region_units not in REGION_UNITS:
        return _refuse(f"inspect is misconfigured: region units {region_units!r} are not one of {sorted(REGION_UNITS)}")
    if not isinstance(max_side, int) or isinstance(max_side, bool) or max_side < 1:
        return _refuse(f"inspect is misconfigured: max_side {max_side!r} must be a positive whole number")
    if not isinstance(question, str) or not question.strip():
        return _refuse("inspect refused: say what you want to find out in question (it was empty).")
    question = question.strip()
    if len(question) > MAX_QUESTION_CHARS:
        return _refuse(f"inspect refused: question is longer than {MAX_QUESTION_CHARS} characters.", question)
    if not isinstance(views, (list, tuple)) or not views:
        return _refuse(f"inspect refused: give 1 to {max_views} views.", question)
    if len(views) > max_views:
        return _refuse(f"inspect refused: {len(views)} views asked, at most {max_views} in one call.", question)
    latest = archive.latest()
    if latest is None:
        return _refuse("inspect refused: no video frame has been received yet.", question)
    now_t = float(now) if now is not None else latest.t

    plans = []
    for i, raw in enumerate(views, start=1):
        try:
            plans.append(_plan_view(archive, i, raw, now_t, region_units))
        except _ViewError as e:
            return _refuse(f"inspect refused: view {i}: {e}", question)

    out_views: list[dict[str, Any]] = []
    images: list[InspectImage] = []
    for plan in plans:
        frame: ArchivedFrame = plan["frame"]
        try:
            src = frame.open()
        except Exception as e:  # noqa: BLE001 - an unreadable archived file is reported, never raised
            return _refuse(f"inspect failed: view {plan['index']}: frame {frame.seq} could not be read "
                           f"({type(e).__name__}).", question)
        w, h = src.size
        try:
            box, clamped = _pixel_box(plan["region"], w, h, region_units)
        except _ViewError as e:
            return _refuse(f"inspect refused: view {plan['index']}: {e}", question)
        crop = src.crop(box)
        cw, ch = crop.size
        ow, oh, factor = _enlarged_size(cw, ch, max_side, max_scale)
        shown = crop if (ow, oh) == (cw, ch) else crop.resize((ow, oh), RESAMPLE_NAMES[resample])
        buf = io.BytesIO()
        shown.save(buf, format="PNG")
        images.append(InspectImage(index=plan["index"], label=plan["label"], png=buf.getvalue(), width=ow, height=oh))
        out_views.append({
            "index": plan["index"],
            "label": plan["label"],
            "frame": frame.seq,
            "t": round(frame.t, 3),
            "seconds_before_now": round(now_t - frame.t, 3),
            "selected_by": plan["selected_by"],
            "region": plan["region"],
            "region_units": region_units,
            "clamped": clamped,
            "crop_px": {"left": box[0], "top": box[1], "width": cw, "height": ch},
            "frame_px": {"width": w, "height": h},
            "image_px": {"width": ow, "height": oh},
            "scale": round(factor, 4),
            "resample": resample if (ow, oh) != (cw, ch) else "none",
        })
    return InspectResult(ok=True, text=_reply_text(out_views, latest, now_t), question=question,
                         views=out_views, images=images)


def _num(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
        raise _ViewError(f"{what} must be a number, got {v!r}")
    return float(v)


def _plan_view(archive: FrameArchive, i: int, raw: Any, now_t: float, units: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise _ViewError("each view must be an object with a label")
    extra = set(raw) - VIEW_KEYS
    if extra:
        raise _ViewError(f"unknown field(s) {sorted(extra)}; a view takes label, frame, t, seconds_ago, region")
    label = raw.get("label")
    if not isinstance(label, str) or not label.strip():
        raise _ViewError("label is required (a few words naming what this view shows)")
    label = label.strip()
    if len(label) > MAX_LABEL_CHARS:
        raise _ViewError(f"label is longer than {MAX_LABEL_CHARS} characters")
    chosen = [k for k in ("frame", "t", "seconds_ago") if raw.get(k) is not None]
    if len(chosen) > 1:
        raise _ViewError(f"choose the frame one way only (got {', '.join(chosen)})")
    first, last = archive.first(), archive.latest()
    if not chosen:
        frame, how = last, "latest"
    elif chosen[0] == "frame":
        n = _num(raw["frame"], "frame")
        if n != int(n):
            raise _ViewError(f"frame must be a whole number, got {raw['frame']!r}")
        frame = archive.by_frame(int(n))
        if frame is None:
            rng = archive.seq_range()
            raise _ViewError(f"there is no frame {int(n)}; frames run from {rng[0]} to {rng[1]}")
        how = "frame"
    else:
        if chosen[0] == "t":
            t = _num(raw["t"], "t")
        else:
            ago = _num(raw["seconds_ago"], "seconds_ago")
            if ago < 0:
                raise _ViewError("seconds_ago must be 0 or more")
            t = now_t - ago
        frame = archive.at_time(t)
        if frame is None:
            raise _ViewError(f"no frame had been received by {t:.1f} s; the first frame is at {first.t:.1f} s "
                             f"({now_t - first.t:.1f} s before now)")
        how = chosen[0]
    region = raw.get("region")
    if region is not None:
        if not isinstance(region, Mapping):
            raise _ViewError("region must be an object with x, y, width, height")
        bad = set(region) - set(REGION_KEYS)
        miss = [k for k in REGION_KEYS if region.get(k) is None]
        if bad or miss:
            raise _ViewError(f"region takes exactly x, y, width, height (missing {miss}, unknown {sorted(bad)})")
        region = {k: _num(region[k], f"region {k}") for k in REGION_KEYS}
        extent = REGION_UNITS[units]
        if region["width"] <= 0 or region["height"] <= 0:
            raise _ViewError("region width and height must be more than 0")
        if region["x"] < 0 or region["y"] < 0:
            raise _ViewError("region x and y must be 0 or more (0,0 is the top left)")
        if extent is not None and (region["x"] >= extent or region["y"] >= extent):
            raise _ViewError(f"region starts outside the frame (x and y must be below {extent:g})")
    return {"index": i, "label": label, "frame": frame, "selected_by": how, "region": region}


def _pixel_box(region: Optional[Mapping[str, float]], w: int, h: int, units: str) -> tuple[tuple[int, int, int, int], bool]:
    if region is None:
        return (0, 0, w, h), False
    extent = REGION_UNITS[units]
    sx, sy = (w / extent, h / extent) if extent is not None else (1.0, 1.0)
    left = math.floor(region["x"] * sx + _EPS)
    top = math.floor(region["y"] * sy + _EPS)
    right = math.ceil((region["x"] + region["width"]) * sx - _EPS)
    bottom = math.ceil((region["y"] + region["height"]) * sy - _EPS)
    if left >= w or top >= h:
        raise _ViewError(f"region starts outside the frame ({w} by {h} pixels)")
    clamped = right > w or bottom > h
    right, bottom = min(right, w), min(bottom, h)
    if right - left < MIN_CROP_PX or bottom - top < MIN_CROP_PX:
        raise _ViewError(f"region is smaller than {MIN_CROP_PX} pixels of the frame on a side; make it larger")
    return (left, top, right, bottom), clamped


def _enlarged_size(cw: int, ch: int, max_side: int, max_scale: Optional[float]) -> tuple[int, int, float]:
    """One factor for both sides (proportional), so the long side fits ``max_side``; never below 1 (never shrunk)."""
    factor = max_side / max(cw, ch)
    if max_scale is not None:
        factor = min(factor, float(max_scale))
    factor = max(factor, 1.0)
    return max(1, int(round(cw * factor))), max(1, int(round(ch * factor))), factor


def _fmt(v: float) -> str:
    return f"{v:g}" if v == int(v) else f"{v:.3g}" if abs(v) < 10 else f"{v:.1f}"


def _reply_text(views: Sequence[Mapping[str, Any]], latest: ArchivedFrame, now_t: float) -> str:
    unit_word = {"norm1000": "0 to 1000 across the frame", "fraction": "fractions of the frame",
                 "pixel": "pixels of the frame"}
    lines = [f"{len(views)} close-up{'s' if len(views) != 1 else ''} follow{'' if len(views) != 1 else 's'}, in the "
             f"order asked: exact crops of video frames you received, enlarged, with nothing added. "
             f"The latest frame is {latest.seq} at {latest.t:.1f} s."]
    for v in views:
        r = v["region"]
        where = "the whole frame" if r is None else (
            f"region x {_fmt(r['x'])}, y {_fmt(r['y'])}, width {_fmt(r['width'])}, height {_fmt(r['height'])} "
            f"({unit_word[v['region_units']]}){', clamped at the frame edge' if v['clamped'] else ''}")
        ago = v["seconds_before_now"]
        when = "now" if abs(ago) < 0.05 else f"{ago:.1f} s before now"
        lines.append(
            f"{v['index']}. \"{v['label']}\": frame {v['frame']} at {v['t']:.1f} s ({when}); {where}; "
            f"{v['crop_px']['width']} by {v['crop_px']['height']} pixels of the {v['frame_px']['width']} by "
            f"{v['frame_px']['height']} frame, shown at {v['image_px']['width']} by {v['image_px']['height']}.")
    return "\n".join(lines)


# ====================================================================================================== reply shape
def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:32] or "view"


def to_function_response(
    result: InspectResult,
    *,
    call_id: str,
    name: str = "inspect",
    ref_names: bool = False,
) -> dict[str, Any]:
    """The keyword arguments of the Gemini wire ``send_tool_response`` (``id``, ``name``, ``response``, ``parts``),
 shaped like the calc adapter's path F perception replies: ``{"output": {...}}`` with the images as inline parts
 (``ref_names`` adds ``displayName`` and a ``$ref`` per view, as ``path_f_variant: ref`` does). A refused call is
 ``{"error": {...}}`` with no parts."""
    if not result.ok:
        return {"id": call_id, "name": name,
                "response": {"error": {"status": "refused", "text": result.text}}, "parts": None}
    views_out = []
    parts = []
    for v, im in zip(result.views, result.images):
        inline: dict[str, Any] = {"mimeType": "image/png", "data": base64.b64encode(im.png).decode("ascii")}
        row = {"label": v["label"], "frame": v["frame"], "t": v["t"], "region": v["region"],
               "image_px": v["image_px"]}
        if ref_names:
            ref = f"inspect_{im.index:02d}_{_slug(im.label)}.png"
            inline["displayName"] = ref
            row["image"] = {"$ref": ref}
        views_out.append(row)
        parts.append({"inlineData": inline})
    return {"id": call_id, "name": name,
            "response": {"output": {"status": "ok", "text": result.text, "views": views_out}}, "parts": parts}


# ====================================================================================================== tool (off)
@dataclass(frozen=True)
class InspectSettings:
    """Proposed setups keys (``inspect.*``); every world default is off."""

    enabled: bool = False
    max_views: int = MAX_VIEWS
    max_side: int = DEFAULT_MAX_SIDE
    max_scale: Optional[float] = None
    resample: str = "lanczos"
    region_units: str = "norm1000"
    ref_names: bool = False

    @classmethod
    def from_mapping(cls, m: Optional[Mapping[str, Any]]) -> "InspectSettings":
        m = dict(m or {})
        unknown = set(m) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"inspect settings: unknown keys {sorted(unknown)}")
        s = cls(**m)
        if s.resample not in RESAMPLE_NAMES:
            raise ValueError(f"inspect settings: resample {s.resample!r} not in {sorted(RESAMPLE_NAMES)}")
        if s.region_units not in REGION_UNITS:
            raise ValueError(f"inspect settings: region_units {s.region_units!r} not in {sorted(REGION_UNITS)}")
        if not 1 <= s.max_views <= MAX_VIEWS:
            raise ValueError(f"inspect settings: max_views must be 1 to {MAX_VIEWS}")
        return s


def load_draft_declaration(path: Union[str, Path] = DRAFT_DECLARATION_PATH) -> dict[str, Any]:
    """The draft function declaration (one entry of ``functionDeclarations``) from the draft JSON file."""
    doc = json.loads(Path(path).read_text())
    return doc["tools"][0]["functionDeclarations"][0]


class InspectTool:
    """What a world would build: the archive, the settings and the handler. Off by default: ``declaration()`` is None
 and every call is refused, so building it changes nothing the agent sees."""

    name = "inspect"

    def __init__(self, archive: FrameArchive, settings: Optional[InspectSettings] = None) -> None:
        self.archive = archive
        self.settings = settings or InspectSettings()

    @property
    def enabled(self) -> bool:
        return self.settings.enabled

    def declaration(self) -> Optional[dict[str, Any]]:
        return load_draft_declaration() if self.settings.enabled else None

    def handle(self, args: Any, *, now: Optional[float] = None) -> InspectResult:
        if not self.settings.enabled:
            return _refuse("inspect is not available in this setup.")
        if not isinstance(args, Mapping):
            return _refuse("inspect refused: arguments must be an object with question and views.")
        extra = set(args) - {"question", "views"}
        if extra:
            return _refuse(f"inspect refused: unknown argument(s) {sorted(extra)}; it takes question and views.")
        s = self.settings
        return inspect(self.archive, args.get("question"), args.get("views"), max_side=s.max_side,
                       resample=s.resample, region_units=s.region_units, max_views=s.max_views,
                       max_scale=s.max_scale, now=now)

    def function_response(self, result: InspectResult, *, call_id: str) -> dict[str, Any]:
        return to_function_response(result, call_id=call_id, name=self.name, ref_names=self.settings.ref_names)
