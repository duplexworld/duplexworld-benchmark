# a <app>.locate reply turned into the region the user's pointer aims at (and a frame mask covers)
"""``region_from_locate``: one ``<app>.locate`` reply (``src/vm/app_ops``) to a ``UserRegion``.

In plain words: every app can say where something is on the screen ("cell E1 is at these pixels"), but the apps
write the rectangle two ways. This turns any of their answers into the same thing: a box in 0 to 1000 screen units,
the pixel the pointer should land on, and whether the thing is visible at all.

The two rectangle forms (measured in the modules):

- ``[x, y, width, height]``: LibreOffice (``office_uno.locate_result``) and Chrome (``chrome._to_screen``), which also
 give ``visible_rect`` in the same form and an ``aim`` point (50 % across, 25 % down);
- ``[x0, y0, x1, y1]``: every other app, as ``core.py`` documents; ``os_desktop.rect_reply`` (also VS Code) adds an
 ``aim``; the rest give only ``rect`` (the aim is then the centre).

A reply may say which it uses with ``rect_form: "xywh" | "xyxy"``; otherwise the app's form above is used, and when
the reply's ``aim`` lies outside the box read that way but inside the box read the other way, the other way is used
(logged in ``form``). ``UserRegion`` has the attributes the user code reads from the harness's ``ResolvedRegion``
(``name``, ``box_norm``, ``aim_px``, ``sheet``, ``visible``), so either can be pushed to the user.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

__all__ = ["UserRegion", "region_from_locate", "XYWH_APPS", "to_resolved", "not_visible"]

XYWH_APPS = frozenset({"calc", "writer", "impress", "chrome"})
SCREEN = (1920, 1080)


@dataclass(frozen=True)
class UserRegion:
    name: str
    box_norm: tuple[int, int, int, int]  # x0, y0, x1, y1 in 0 to 1000 screen units
    aim_px: Optional[tuple[int, int]]  # where the pointer lands; None when not visible
    visible: bool = True
    app: Optional[str] = None
    box_px: Optional[tuple[int, int, int, int]] = None  # x0, y0, x1, y1 in screen pixels
    reason: Optional[str] = None  # why not visible (off_screen, covered, window_hidden, sheet_not_shown, error)
    form: str = ""  # how the rectangle was read: xywh, xyxy, or <form>_by_aim when the aim settled it
    sheet: Optional[str] = None
    wiggle_px: Optional[tuple[int, int]] = None
    active_cell: bool = False
    detail: Mapping[str, Any] = field(default_factory=dict)


def not_visible(name: str, app: Optional[str], reason: str, detail: Optional[Mapping[str, Any]] = None) -> UserRegion:
    return UserRegion(name=name, box_norm=(0, 0, 0, 0), aim_px=None, visible=False, app=app, reason=reason,
                      detail=dict(detail or {}))


def _quad(v: Any) -> Optional[tuple[float, float, float, float]]:
    if not isinstance(v, (list, tuple)) or len(v) != 4:
        return None
    try:
        return tuple(float(x) for x in v)  # type: ignore[return-value]
    except (TypeError, ValueError):
        return None


def _pair(v: Any) -> Optional[tuple[float, float]]:
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        return None
    try:
        return float(v[0]), float(v[1])
    except (TypeError, ValueError):
        return None


def _as_xyxy(q: tuple[float, float, float, float], form: str) -> tuple[float, float, float, float]:
    if form == "xywh":
        return q[0], q[1], q[0] + q[2], q[1] + q[3]
    return q


def _inside(p: tuple[float, float], b: tuple[float, float, float, float], tol: float = 1.0) -> bool:
    return b[0] - tol <= p[0] <= b[2] + tol and b[1] - tol <= p[1] <= b[3] + tol


def region_from_locate(name: str, app: Optional[str], reply: Mapping[str, Any], *,
                       screen: Sequence[int] = SCREEN) -> UserRegion:
    """The region of one locate reply. ``reply`` is the op's result: the dispatcher reply's ``receipt`` (with
 ``detail`` merged in is fine), or the bare result of an app module's op function. A failed reply (``ok`` false or
 an ``error``) is a region that is not visible, with the reason."""
    if not isinstance(reply, Mapping):
        return not_visible(name, app, "error", {"reply": repr(reply)[:200]})
    if reply.get("ok") is False or reply.get("error"):
        err = reply.get("error")
        msg = err.get("message") if isinstance(err, Mapping) else err
        return not_visible(name, app, "error", {"error": str(msg)[:300]})
    body = reply.get("receipt") if isinstance(reply.get("receipt"), Mapping) else reply
    if isinstance(reply.get("detail"), Mapping):
        body = {**dict(reply["detail"]), **dict(body)}
    if body.get("visible") is False:
        return not_visible(name, app, str(body.get("reason") or "not_visible"))
    raw = _quad(body.get("visible_rect")) or _quad(body.get("rect"))
    if raw is None:
        return not_visible(name, app, "no_rect")
    form = body.get("rect_form")
    if form not in ("xywh", "xyxy"):
        form = "xywh" if app in XYWH_APPS else "xyxy"
    box = _as_xyxy(raw, form)
    aim = _pair(body.get("aim"))
    if aim is not None and not _inside(aim, box):
        other = "xyxy" if form == "xywh" else "xywh"
        alt = _as_xyxy(raw, other)
        if _inside(aim, alt) and alt[2] >= alt[0] and alt[3] >= alt[1]:
            box, form = alt, f"{other}_by_aim"
    x0, y0, x1, y1 = box
    if x1 < x0 or y1 < y0:
        return not_visible(name, app, "bad_rect", {"rect": list(raw), "form": form})
    sw, sh = int(screen[0]), int(screen[1])
    cx0, cy0 = max(0.0, min(x0, sw)), max(0.0, min(y0, sh))
    cx1, cy1 = max(0.0, min(x1, sw)), max(0.0, min(y1, sh))
    if cx1 - cx0 < 1 or cy1 - cy0 < 1:
        return not_visible(name, app, "off_screen", {"rect": list(raw), "form": form})
    if aim is None:
        aim = ((cx0 + cx1) / 2.0, (cy0 + cy1) / 2.0)
    ax = int(round(max(cx0, min(aim[0], cx1 - 1))))
    ay = int(round(max(cy0, min(aim[1], cy1 - 1))))

    def norm(v: float, size: int) -> int:
        return int(max(0, min(1000, round(v * 1000.0 / size))))

    box_norm = (norm(cx0, sw), norm(cy0, sh), norm(cx1, sw), norm(cy1, sh))
    return UserRegion(
        name=name, box_norm=box_norm, aim_px=(ax, ay), visible=True, app=app,
        box_px=(int(round(cx0)), int(round(cy0)), int(round(cx1)), int(round(cy1))), form=str(form),
        sheet=body.get("sheet") if isinstance(body.get("sheet"), str) else None,
    )


def to_resolved(region: UserRegion, *, allow_hidden: bool = False) -> Any:
    """The harness's ``ResolvedRegion`` of a region (for ``plot_plan.json`` and the harness's own checks).

 A region that is not visible raises, unless ``allow_hidden``: it is then a ``ResolvedRegion`` with
 ``visible=False``, an empty box and no aim (the reason is lost; push the ``UserRegion`` itself to keep it)."""
    from tau2.desktop.types import ResolvedRegion

    if not region.visible:
        if not allow_hidden:
            raise ValueError(f"region {region.name!r} is not visible: {region.reason}")
        return ResolvedRegion(name=region.name, box_norm=(0, 0, 0, 0), sheet=region.sheet, aim_px=None,
                              wiggle_px=None, visible=False, active_cell=False)
    return ResolvedRegion(name=region.name, box_norm=region.box_norm, sheet=region.sheet, aim_px=region.aim_px,
                          wiggle_px=region.wiggle_px, visible=True, active_cell=False)


def region_hook(app: Optional[str], reply: Mapping[str, Any]) -> dict[str, Any]:
    """The harness's ``desktop.hooks.region`` (``tau2.desktop.call.WORLD_HOOKS``, slice 6): one ``<app>.locate``
 reply read in the app's own rectangle form (``region_from_locate``), as ``{visible, box_px [x0, y0, x1, y1],
 aim_px [x, y], reason}``. A region that is not visible has no box and no aim, and says why."""
    r = region_from_locate("hook", app, reply)
    return {"visible": bool(r.visible), "box_px": list(r.box_px) if r.visible and r.box_px else None,
            "aim_px": list(r.aim_px) if r.visible and r.aim_px else None, "reason": r.reason}
