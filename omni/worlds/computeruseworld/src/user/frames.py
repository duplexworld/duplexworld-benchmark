# the user's own screen frames after a pop-up arrived in an app: its rows masked, or the frame held back
"""``FrameGuard``: which frame of her own screen the user's model gets, so the user never sees a pop-up.

In plain words: the user must not notice a colleague's message before the agent mentions it. A desktop banner always
shows in the same place, and the harness already paints over that place in every frame the user gets (SheetsWorld's
constant mask). A new email is different: it shows as a new row in Thunderbird's message list, and the Inbox row
gets an unread count, wherever Thunderbird is on the screen (an app's own message bar, likewise, sits wherever its
window is). So once such a pop-up has arrived, every frame of the user's screen has those rows painted over with what
they showed before the pop-up was asked for (the same rows of the user's last earlier frame; one flat colour, the mean
under them, when there is none). Until the harness has located the rows, a frame taken after the arrival is not used
at all: the user keeps the last frame from before it.

Rules (``docs/USER.md`` section 4):

- A frame captured before the user asked for any email pop-up (``popup_fired``) is used as it is.
- A frame captured after that is used only once the pop-up has arrived (the harness's ``applied`` ack,
 ``popup_arrived``) and every mask region of that pop-up was located after the arrival (``update_regions``):
 visible regions are painted over, regions the locate op reports not visible (for example Thunderbird is behind
 another window) need no paint. Otherwise the frame is held back and the previous usable frame stays; a hold longer
 than ``hold_warn_s`` is logged as stuck. A refused pop-up (``popup_failed``) holds nothing back any more.
- Each push of regions is the whole set the harness located (``full=True``, the default): a mask region located
 after the arrival and missing from a later push is not forgotten. Its last box is still painted (logged once as
 ``stale``), so the user's screen never freezes and never shows the row bare; the next push that has it again
 replaces the box. A push with ``full=False`` only adds or replaces the regions it names.
- The region boxes are in 0 to 1000 screen units, so the frame's own size does not matter.
"""

from __future__ import annotations

import dataclasses
import io
from typing import Any, Mapping, Optional, Sequence

__all__ = ["FrameGuard", "paint_boxes"]


def paint_boxes(jpeg: bytes, boxes_norm: Sequence[Sequence[int]], *, pad_px: int = 0, quality: int = 85,
                screen: Sequence[int] = (1920, 1080), before: Optional[bytes] = None) -> bytes:
    """``jpeg`` with each box (0 to 1000 screen units) painted over. With ``before`` (a frame of the same size taken
 before the pop-up was asked for) each box shows what was there then; otherwise it is filled with the mean colour
 under it. ``pad_px`` is in screen pixels and is scaled to the frame."""
    from PIL import Image, ImageDraw, ImageStat

    img = Image.open(io.BytesIO(bytes(jpeg))).convert("RGB")
    w, h = img.size
    old = None
    if before:
        try:
            old = Image.open(io.BytesIO(bytes(before))).convert("RGB")
        except Exception:  # noqa: BLE001 - a broken earlier frame: the mean fill
            old = None
        if old is not None and old.size != img.size:
            old = None
    pad_x = pad_px * w / float(screen[0])
    pad_y = pad_px * h / float(screen[1])
    draw = ImageDraw.Draw(img)
    for b in boxes_norm:
        x0 = max(0, int(b[0] * w / 1000.0 - pad_x))
        y0 = max(0, int(b[1] * h / 1000.0 - pad_y))
        x1 = min(w, int(round(b[2] * w / 1000.0 + pad_x)))
        y1 = min(h, int(round(b[3] * h / 1000.0 + pad_y)))
        if x1 - x0 < 1 or y1 - y0 < 1:
            continue
        if old is not None:
            img.paste(old.crop((x0, y0, x1, y1)), (x0, y0))
            continue
        mean = tuple(int(v) for v in ImageStat.Stat(img.crop((x0, y0, x1, y1))).mean[:3])
        draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=mean)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=int(quality))
    return out.getvalue()


def _replace(frame: Any, jpeg: bytes) -> Any:
    if dataclasses.is_dataclass(frame):
        return dataclasses.replace(frame, jpeg=jpeg)
    from types import SimpleNamespace

    return SimpleNamespace(**{**vars(frame), "jpeg": jpeg})


class FrameGuard:
    """Masks or holds back the user's frames after email pop-ups (see the module docstring).

 Args:
 masks: popup id -> its mask region names (``Popup.mask_regions``); pop-ups without masks are not listed.
 pad_px, hold_warn_s: ``FramesCfg``.
 enabled: False passes every frame through (``frames.mask_new_mail`` off).
 """

    def __init__(self, masks: Mapping[str, Sequence[str]], *, pad_px: int = 6, hold_warn_s: float = 6.0,
                 enabled: bool = True, fill: str = "before") -> None:
        self.masks = {k: tuple(v) for k, v in masks.items() if v}
        self.pad_px = int(pad_px)
        self.hold_warn_s = float(hold_warn_s)
        self.enabled = bool(enabled)
        self.fill = fill if fill in ("before", "mean") else "before"
        self._before: dict[str, Any] = {}  # popup id -> the frame the user had when it was asked for
        self.fired: dict[str, float] = {}  # popup id -> when the user asked for it (frames from then on are affected)
        self.arrived: dict[str, float] = {}  # popup id -> when it arrived (the harness's ack time)
        self._regions: dict[str, tuple[Any, float]] = {}  # region name -> (region, when it was located)
        self._absent: dict[str, float] = {}  # region name -> since when a full push has left it out
        self._stale_logged: set[str] = set()
        self._current: Any = None
        self._held: Optional[dict[str, Any]] = None
        self.rows: list[dict[str, Any]] = []
        self.stats = {"passed": 0, "masked": 0, "held": 0, "stuck": 0, "stale": 0}

    def popup_fired(self, popup_id: str, t: float) -> None:
        """The user asked the harness to show it: the email cannot be on screen before this, and from now on every
 frame is held back until it has arrived and its rows were located after that."""
        if popup_id in self.masks and popup_id not in self.fired:
            self.fired[popup_id] = float(t)
            self._before[popup_id] = self._current

    def popup_arrived(self, popup_id: str, t: float) -> None:
        """The harness's ack: the message is listed in Thunderbird. Its rows must be located after this."""
        if popup_id in self.masks and popup_id not in self.arrived:
            self.fired.setdefault(popup_id, float(t))
            self.arrived[popup_id] = float(t)

    def popup_failed(self, popup_id: str) -> None:
        """The harness refused it (no email arrived): its frames are no longer held."""
        if popup_id in self.fired and popup_id not in self.arrived:
            del self.fired[popup_id]
            self.rows.append({"kind": "popup_failed", "popup": popup_id})

    def update_regions(self, regions: Mapping[str, Any], t: float, *, full: bool = True) -> None:
        """Regions the harness located at ``t`` (only the mask regions are kept). ``full``: the push is the whole set
 the harness has now, so a mask region of an arrived pop-up that it leaves out is marked absent (its last box
 stays in use, see the module docstring)."""
        got = set()
        for name, r in regions.items():
            if str(name).startswith("mask:"):
                self._regions[name] = (r, float(t))
                self._absent.pop(name, None)
                self._stale_logged.discard(name)
                got.add(name)
        if full:
            for pid, names in self.masks.items():
                if pid not in self.arrived:
                    continue
                for name in names:
                    if name not in got and name not in self._absent:
                        self._absent[name] = float(t)

    @property
    def current(self) -> Any:
        """The frame the user's next line request carries (None before the first frame)."""
        return self._current

    def offer(self, frame: Any) -> Any:
        """A new frame of the user's screen: becomes ``current`` (masked if needed) or is held back. Returns the frame
 that is current afterwards."""
        if frame is None or not getattr(frame, "jpeg", None):
            return self._current
        t = float(getattr(frame, "t_capture", 0.0))
        active = [p for p, tf in self.fired.items() if tf <= t + 1e-9] if self.enabled else []
        if not active:
            self._current = frame
            self._held = None
            self.stats["passed"] += 1
            return self._current
        boxes: list[tuple[str, tuple[int, int, int, int]]] = []
        missing: list[str] = []
        for pid in active:
            ta = self.arrived.get(pid)
            if ta is None:  # asked for, not yet listed: nothing to locate yet
                missing.append(f"arrival:{pid}")
                continue
            for name in self.masks[pid]:
                got = self._regions.get(name)
                if got is None or got[1] < ta:
                    missing.append(name)
                    continue
                r = got[0]
                if name in self._absent and name not in self._stale_logged:
                    self._stale_logged.add(name)
                    self.stats["stale"] += 1
                    self.rows.append({"kind": "stale", "t": t, "region": name, "since": self._absent[name],
                                      "located_t": got[1]})
                if getattr(r, "visible", True) and getattr(r, "box_norm", None):
                    b = tuple(int(v) for v in r.box_norm)
                    if b[2] > b[0] and b[3] > b[1]:
                        boxes.append((pid, b))  # type: ignore[arg-type]
        if missing:
            self.stats["held"] += 1
            if self._held is None:
                self._held = {"since": t, "seq": getattr(frame, "seq", None), "missing": missing, "stuck": False}
                self.rows.append({"kind": "hold", "t": t, "seq": getattr(frame, "seq", None), "missing": missing})
            elif not self._held["stuck"] and t - self._held["since"] >= self.hold_warn_s:
                self._held["stuck"] = True
                self.stats["stuck"] += 1
                self.rows.append({"kind": "stuck", "t": t, "since": self._held["since"], "missing": missing})
            return self._current
        self._held = None
        if boxes:
            try:
                jpeg = frame.jpeg
                for pid in dict.fromkeys(p for p, _ in boxes):  # each pop-up's boxes from its own earlier frame
                    prev = self._before.get(pid) if self.fill == "before" else None
                    jpeg = paint_boxes(jpeg, [b for p, b in boxes if p == pid], pad_px=self.pad_px,
                                       before=getattr(prev, "jpeg", None))
                frame = _replace(frame, jpeg)
            except Exception as e:  # noqa: BLE001 - a frame that cannot be painted is held back, never shown bare
                self.stats["held"] += 1
                self.rows.append({"kind": "paint_error", "t": t, "error": f"{type(e).__name__}: {e}"})
                return self._current
            self.stats["masked"] += 1
            self.rows.append({"kind": "masked", "t": t, "seq": getattr(frame, "seq", None),
                              "boxes": [list(b) for _, b in boxes], "fill": self.fill})
        else:
            self.stats["passed"] += 1
        self._current = frame
        return self._current

    def summary(self) -> dict[str, Any]:
        return {"masks": {k: list(v) for k, v in self.masks.items()}, "fired": dict(self.fired), "arrived": dict(self.arrived),
                "absent": dict(self._absent), "stats": dict(self.stats), "rows": list(self.rows)}
