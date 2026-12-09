# apparatus (notification via vm/notify.py, RegionResolver, postconfig) (harness C-18)
"""The CalcWorld apparatus (harness C-18, R-13, R-14).

Three jobs, none of them callable by the agent or the user:

1. **Notification** (B3). ``vm/notify.py`` over gdbus with an explicit ``DBUS_SESSION_BUS_ADDRESS`` and
 ``DISPLAY`` (``notify-send -p`` does not exist on Ubuntu 22.04, RV2 #1), or the LibreOffice infobar
 fallback. Show and close are APPARATUS records on the one ``InputLane``; title, body and
 ``persist_s`` come only from ``fixtures/seeds.json`` ``notification``, never from a request. The
 close runs at show COMPLETED + ``persist_s`` (``Apparatus.tick``) or at quiesce, whichever is first.
 A sham (a seed without the notification, or the ``sham`` setting) never reaches ``notify``: the ``ShamGate`` stops it, and this class
 refuses it again as a second line of defence.
2. **Regions** (``RegionResolver``). brief.yaml ``pointable_regions`` are resolved at P3 with exactly the
 ops brief.yaml names (``cell_to_screen`` or its alias ``cell_span_to_screen``, ``ui_rect``) through the
 ``VMReader`` geometry queue, and re-resolved without blocking after a scroll, a sheet change or the
 infobar prime (lane terminal callback).
3. **Postconfig** (C-20 step 7). The seed sidecar's ``evaluator.postconfig`` steps verbatim (activate
 window ``Orders.xlsx`` with ``strict: false`` per R-13, sleep, ctrl+s, sleep) as APPARATUS records.

Lane record contract (``orchestrator/action_executor.py`` ``ACTOR_OPS``). Every record this module
submits has ``actor = Actor.APPARATUS``, ``call_id = None`` and its own ``action_id``
(``apparatus-0001``,...):

========================== ================================================================= ======================
``name`` ``args`` executed as
========================== ================================================================= ======================
``notify_show`` ``{backend, title, body, argv}`` ``/execute`` argv
``notify_close`` ``{backend, notif_id, argv}`` ``/execute`` argv
``notify_prime`` ``{backend, argv}`` (infobar only) ``/execute`` argv
``pointer_move`` ``{xy_px: [x, y], move_s}`` (InfraGate cursor check) compiler pointer argv
``activate_window`` ``{window_name, strict}`` (postconfig) ``setup_activate_window``
``sleep`` ``{seconds}`` (postconfig) lane-side wait
``execute`` ``{argv}`` (postconfig) ``/execute`` argv
========================== ================================================================= ======================

``argv`` is compiled by ``CalcActionCompiler`` and carries the C-8 server-kill ``timeout`` prefix, since
the lane runs an APPARATUS argv verbatim; after the prefix the gdbus notify argv equals the sidecar's
``calcworld.notification.show_argv`` and ``close_argv_template`` (asserted at construction when
``argv_must_equal_sidecar``). For ``/execute`` records the lane stores the reply's parsed JSON line on
``ActionRecord.result``; the notification id is read from ``result["id"]``.

The lane hands back snapshots (``submit`` returns a copy; callbacks get a copy at the terminal state),
so this module reads outcomes only from the terminal snapshot its callback receives
(``wait_terminal`` returns it).

``Apparatus.on_terminal`` and ``RegionResolver.on_terminal`` are lane terminal callbacks: the builder
registers them with ``lane.on_terminal`` (after the C-7 callbacks), they never block, and they ignore
records they do not own.
"""

from __future__ import annotations

import copy
import hashlib
import json
import string
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Optional, Union

from loguru import logger

from tau2.domains.calc.errors import CalcError
from tau2.domains.calc.vm.compiler import CalcActionCompiler
from tau2.orchestrator.calc_types import TERMINAL_STATES, Actor

if TYPE_CHECKING:
    from tau2.domains.calc.config import CalcConfig
    from tau2.domains.calc.interfaces import (
        ActionRecord,
        EventSink,
        GeometryService,
        InputLane,
        VMReader,
    )

__all__ = [
    "ApparatusError",
    "NotifyNotes",
    "load_notify_notes",
    "NotifyStatus",
    "Apparatus",
    "RegionBox",
    "RegionResolver",
    "ALLOWED_REGION_OPS",
    "INFOBAR_ID",
    "POSTCONFIG_STEP_TYPES",
    "rect_xywh_to_xyxy",
    "rect_intersects",
    "rect_inside",
    "union_xyxy",
]

# vm/notify.py constants (README_VM Section 5); the infobar backend has one fixed id
INFOBAR_ID = "calcworld_notify"
# brief.yaml may name only these calc_ops 2.0 ops for a region (README_VM Section 2; RV2 #6, M-11)
ALLOWED_REGION_OPS: frozenset[str] = frozenset(
    {"cell_to_screen", "cell_span_to_screen", "ui_rect"}
)
# a world with its own VM-side ops (desktop.app_ops): Calc's locate, whose reply has the cell_to_screen shape
WORLD_REGION_OPS: frozenset[str] = frozenset({"calc.locate"})
# slice 7: a world pop-up's lane record by its delivery (desktop.scenario_tasks.popups; the names the world's call log
# reads) and the event posted when its show ends
WORLD_POPUP_RECORDS: Mapping[str, str] = {"notification": "notify_show", "email": "mail_deliver", "app": "app_toast"}
WORLD_POPUP_EVENTS: Mapping[str, str] = {"notification": "notify_show", "email": "mail_delivered", "app": "popup_shown"}
# OSWorld postconfig step types the sidecar uses (C-8 postconfig_steps; C-20 step 7)
POSTCONFIG_STEP_TYPES: tuple[str, ...] = ("activate_window", "sleep", "execute")
_TERMINAL_NAMES: frozenset[str] = frozenset(s.value for s in TERMINAL_STATES)

Rect = tuple[int, int, int, int]
RecordFactory = Callable[..., "ActionRecord"]
Clock = Callable[[], float]


class ApparatusError(CalcError, RuntimeError):
    """The apparatus cannot run as specified: a missing vm_notes entry, an argv that differs from the
 sidecar, a sham that reached ``notify``, a region that fails its setup checks, or a postconfig step
 that is not verbatim R-13. Raised at build or pre-loop time (fail closed), never inside the loop."""


# ------------------------------------------------------------------ rect helpers (x, y, w, h) vs (x0, y0, x1, y1)
def rect_xywh_to_xyxy(r: Sequence[Union[int, float]]) -> Rect:
    """``[x, y, w, h]`` (calc_ops and vm_notes format) to ``(x0, y0, x1, y1)`` with exclusive ends."""
    x, y, w, h = (int(round(v)) for v in r)
    return (x, y, x + w, y + h)


def rect_intersects(a: Rect, b: Rect) -> bool:
    """True when two ``(x0, y0, x1, y1)`` boxes share a positive area."""
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def rect_inside(inner: Rect, outer: Rect) -> bool:
    """True when ``inner`` lies entirely inside ``outer`` (both ``(x0, y0, x1, y1)``)."""
    return (
        inner[0] >= outer[0]
        and inner[1] >= outer[1]
        and inner[2] <= outer[2]
        and inner[3] <= outer[3]
    )


def union_xyxy(boxes: Sequence[Optional[Rect]]) -> Optional[Rect]:
    """Bounding box of every non-None box, or None."""
    real = [b for b in boxes if b is not None]
    if not real:
        return None
    return (
        min(b[0] for b in real),
        min(b[1] for b in real),
        max(b[2] for b in real),
        max(b[3] for b in real),
    )


def _pad_clip(r: Rect, pad: int, screen: Optional[tuple[int, int]]) -> Rect:
    x0, y0, x1, y1 = r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad
    x0, y0 = max(0, x0), max(0, y0)
    if screen is not None:
        x1, y1 = min(screen[0], x1), min(screen[1], y1)
    return (x0, y0, x1, y1)


def _xyxy_to_xywh(r: Rect) -> list[int]:
    return [r[0], r[1], r[2] - r[0], r[3] - r[1]]


def _state_name(state: Any) -> str:
    """Lane states are ``calc_types.ActionState`` (a StrEnum); fakes may use plain strings."""
    return str(getattr(state, "value", state))


# ------------------------------------------------------------------ vm_notes.json (C-14, C-27)
@dataclass(frozen=True)
class NotifyNotes:
    """The notification facts measured once per VM image by ``vm/probe_notify.py`` (``vm_notes.json``).

 Rects are ``(x0, y0, x1, y1)`` screen px. ``mask_rect_used`` is ``union(mask_rect, pad(residual_rect,
 pad_px))`` (C-14; ``probe_notify.py`` already folds a measured residual into ``mask_rect``, so the
 union is idempotent). ``source`` is ``measured_vm`` on the wall clock, ``measured_local`` only with
 ``run.clock = manual`` (C-14). ``cursor_sprite`` is ``measured_vm.cursor_sprite`` (or the local one).
 """

    backend: str
    source: Literal["measured_vm", "measured_local"]
    notes_path: Path
    notes_sha256: str
    mask_rect: Rect
    banner_rect: Optional[Rect]
    residual_rect: Optional[Rect]
    mask_rect_used: Rect
    first_visible_ms: Optional[float]
    screen_wh: Optional[tuple[int, int]]
    cursor_sprite: Optional[Mapping[str, Any]]
    image_digest: Optional[str]

    def to_json(self) -> dict[str, Any]:
        """The ``plot_plan.json`` / ``infra_gate.json`` view (rects as ``[x, y, w, h]``, R-14 units px)."""
        return {
            "backend": self.backend,
            "source": self.source,
            "notes_path": str(self.notes_path),
            "vm_notes_sha256": self.notes_sha256,
            "mask_rect": _xyxy_to_xywh(self.mask_rect),
            "notif_banner_rect": _xyxy_to_xywh(self.banner_rect)
            if self.banner_rect
            else None,
            "residual_rect": _xyxy_to_xywh(self.residual_rect)
            if self.residual_rect
            else None,
            "mask_rect_used": _xyxy_to_xywh(self.mask_rect_used),
            "first_visible_ms": self.first_visible_ms,
            "image_digest": self.image_digest,
        }


def load_notify_notes(
    cfg: CalcConfig, *, notes_path: Optional[Union[str, Path]] = None
) -> NotifyNotes:
    """Read ``measured_vm.notify.<backend>`` from ``vm.notes_path`` (C-14, C-27).

 The backend is ``apparatus.notify.backend`` (the config loader already requires it to equal
 ``user_feed.mask.backend``). On the wall clock the measured VM entry is required; a missing or null
 ``mask_rect`` fails closed. With ``run.clock = manual`` (the all-fake stack) the locally measured
 values are used, and ``user_feed.mask.source = fixed`` (tests only) is allowed only there.

 Raises:
 ApparatusError: missing file, missing entry or null mask rect where one is required.
 """
    c = cfg.calc
    backend = c.apparatus.notify.backend
    path = (
        Path(notes_path)
        if notes_path is not None
        else cfg.resolve_path(c.vm.notes_path)
    )
    manual = c.run.clock == "manual"
    if c.user_feed.mask.source == "fixed" and not manual:
        raise ApparatusError(
            "user_feed.mask.source fixed is for tests only and needs run.clock manual (C-14)"
        )
    try:
        raw = path.read_bytes()
        notes = json.loads(raw)
    except (OSError, ValueError) as e:
        raise ApparatusError(f"cannot read vm notes {path}: {e}") from e
    where = "measured_local" if manual else "measured_vm"
    section = notes.get(where) or {}
    entry = (section.get("notify") or {}).get(backend)
    if not isinstance(entry, Mapping) or not entry.get("mask_rect"):
        raise ApparatusError(
            f"{path} has no {where}.notify.{backend}.mask_rect: run vm/probe_notify.py "
            f"--where {'local' if manual else 'vm'} --backend {backend} on this image "
            "(fail closed, C-14, C-27)"
        )
    screen = entry.get("screen")
    screen_wh = (int(screen[0]), int(screen[1])) if screen else None
    mask = rect_xywh_to_xyxy(entry["mask_rect"])
    banner = (
        rect_xywh_to_xyxy(entry["banner_rect"]) if entry.get("banner_rect") else None
    )
    residual = (
        rect_xywh_to_xyxy(entry["residual_rect"])
        if entry.get("residual_rect")
        else None
    )
    used = mask
    if residual is not None and c.user_feed.mask.include_residual:
        used = union_xyxy(
            [mask, _pad_clip(residual, c.user_feed.mask.pad_px, screen_wh)]
        )
        assert used is not None
    fv = entry.get("first_visible_ms")
    return NotifyNotes(
        backend=backend,
        source=where,  # type: ignore[arg-type]
        notes_path=path,
        notes_sha256=hashlib.sha256(raw).hexdigest(),
        mask_rect=mask,
        banner_rect=banner,
        residual_rect=residual,
        mask_rect_used=used,
        first_visible_ms=float(fv) if fv is not None else None,
        screen_wh=screen_wh,
        cursor_sprite=section.get("cursor_sprite"),
        image_digest=section.get("image_digest"),
    )


# ------------------------------------------------------------------ notification state
@dataclass
class NotifyStatus:
    """The episode's one B3 notification (C-18). Mutated under the apparatus lock only."""

    notify_id: str
    show_action_id: str
    t_issued: float
    show_state: str = "QUEUED"
    show_ok: Optional[bool] = None
    notif_id: Optional[Union[int, str]] = None
    t_show_completed: Optional[float] = None
    close_due: Optional[float] = None
    close_action_id: Optional[str] = None
    close_reason: Optional[str] = None
    close_on_show_terminal: bool = False
    close_state: Optional[str] = None
    close_ok: Optional[bool] = None
    # ComputerUseWorld distractor: "task" (the B3 message) or "distractor" (the unrelated reminder)
    role: str = "task"


@dataclass
class _Owned:
    # show | close | prime | check_show | check_close | pointer | postconfig | window | window_repark
    purpose: str
    rec: Any
    done: threading.Event = field(default_factory=threading.Event)
    # the lane callback and a synchronous submit may both report one record
    handled: bool = False
    # an InfraGate show that outlived its wait: close it as soon as it completes
    close_when_done: bool = False
    # the terminal snapshot the lane delivered (the lane's records are copies, never live objects)
    final: Any = None
    # ComputerUseWorld: a window switch that parks the pointer and re-resolves regions when done
    repark: bool = False
    # slice 7: the world pop-up a wshow or wclose record belongs to
    popup: Optional[str] = None


class Apparatus:
    """Notification, regions and postconfig (harness C-18). Satisfies ``interfaces.Apparatus``.

 Args:
 cfg: the loaded ``CalcConfig``.
 lane: the episode's ``InputLane`` (every effect is an APPARATUS record on it).
 notification: ``seeds.json["notification"]`` (title, body, persist_s): the only content source.
 seed_notification: ``seeds.json[seed]["notification"]`` (False for a control seed).
 sham_notification: ``UserArmFlags.sham_notification`` (True with the ``sham`` setting).
 sidecar: the seed sidecar from ``environment.get_sidecar`` (argv and content cross-checks).
 regions: the episode's ``RegionResolver``.
 sink: the harness inbox (``notify_show`` and ``notify_close`` events, source ``apparatus``).
 now: the ``EpisodeClock.now`` used for ``t_issued`` stamps.
 geometry: the ``GeometryService``; refreshed after an infobar prime (C-15).
 notes: ``NotifyNotes``; loaded from ``vm.notes_path`` when None (fails closed when missing).
 record_factory: builds an ``ActionRecord`` from keyword fields; default is the lane's class
 ``tau2.orchestrator.action_executor.ActionRecord`` (imported when first needed).
 compiler: the ``CalcActionCompiler`` (default ``CalcActionCompiler.from_config(cfg)``).

 Raises:
 ApparatusError: the sidecar's notification or argv differ from what this config compiles.
 """

    def __init__(
        self,
        cfg: CalcConfig,
        *,
        lane: InputLane,
        notification: Mapping[str, Any],
        seed_notification: bool,
        sham_notification: bool,
        sidecar: Mapping[str, Any],
        regions: RegionResolver,
        sink: Optional[EventSink] = None,
        now: Optional[Clock] = None,
        geometry: Optional[GeometryService] = None,
        notes: Optional[NotifyNotes] = None,
        record_factory: Optional[RecordFactory] = None,
        compiler: Optional[CalcActionCompiler] = None,
        distractor: Optional[Mapping[str, Any]] = None,  # ComputerUseWorld distractor notification
        world_popups: Optional[Mapping[str, Mapping[str, Any]]] = None,  # slice 7: desktop.scenario_tasks.popups
    ) -> None:
        self._cfg = cfg
        self._compiler = compiler or CalcActionCompiler.from_config(cfg)
        if self._compiler.notify_backend != cfg.calc.apparatus.notify.backend:
            raise ApparatusError(
                "the compiler's notify backend differs from the config"
            )
        c = cfg.calc
        self._ncfg = c.apparatus.notify
        self._lane = lane
        self._sink = sink
        self._now: Clock = now or time.monotonic
        self._geometry = geometry
        self._regions = regions
        self._record_factory = record_factory
        self._seed_notification = bool(seed_notification)
        self._sham_notification = bool(sham_notification)
        self._lock = threading.Lock()
        self._owned: dict[str, _Owned] = {}
        self._n = 0
        self._status: Optional[NotifyStatus] = None
        # ComputerUseWorld distractor: a second, unrelated notification (None: CalcWorld, one per episode)
        self._dstatus: Optional[NotifyStatus] = None
        self.distractor_id: Optional[str] = None
        self.distractor_title = self.distractor_body = None
        self.distractor_persist_s: Optional[float] = None
        self._primed = False
        self.backend: str = self._ncfg.backend
        self.notes: NotifyNotes = notes if notes is not None else load_notify_notes(cfg)
        if self.notes.backend != self.backend:
            raise ApparatusError(
                f"vm notes backend {self.notes.backend!r} != apparatus.notify.backend {self.backend!r}"
            )
        try:
            self.title = str(notification["title"])
            self.body = str(notification["body"])
            self.persist_s = float(notification["persist_s"])
        except (KeyError, TypeError, ValueError) as e:
            raise ApparatusError(
                f"seeds.json notification needs title, body and persist_s: {e}"
            ) from e
        # slice 7: the world's pop-ups by id (each shown once, one up at a time); none: unchanged
        self._wplans: dict[str, dict[str, Any]] = self._check_world_plans(world_popups)
        self._wstatus: dict[str, NotifyStatus] = {}
        # a scenario task names its pop-ups (calcworld.world_popups): any other id is refused, never the seed's text
        self._world_mode = (sidecar.get("calcworld") or {}).get("world_popups") is not None
        self._check_sidecar(sidecar)
        if distractor:  # ComputerUseWorld distractor
            self._init_distractor(distractor, sidecar)

    # ---------------------------------------------------------------- argv (README_VM Section 5; C-8)
    # Every argv comes from CalcActionCompiler, prefixed with the C-8 server-kill ``timeout`` (the lane
    # runs ``args["argv"]`` of an APPARATUS record verbatim). Without the prefix, the gdbus show and
    # close equal the sidecar's ``show_argv`` and ``close_argv_template``.
    def unprefixed(self, argv: Sequence[str]) -> list[str]:
        """``argv`` without the C-8 prefix (for the sidecar comparison and the record)."""
        n = len(self._compiler.execute_prefix())
        if not self._compiler.has_prefix(argv):
            raise ApparatusError(f"argv lacks the C-8 timeout prefix: {list(argv)!r}")
        return list(argv[n:])

    def show_argv(self) -> list[str]:
        """``notify.py show`` with the seeds.json title and body, prefixed (C-8)."""
        return self._compiler.notify_show_argv(self.title, self.body)

    def close_argv(self, notif_id: Optional[Union[int, str]]) -> list[str]:
        """``notify.py close``: gdbus ``CloseNotification`` by id; infobar back to the neutral text."""
        if self.backend == "gdbus" and notif_id is None:
            raise ApparatusError(
                "gdbus close needs the notification id from the show reply"
            )
        try:
            return self._compiler.notify_close_argv(notif_id)
        except ValueError as e:
            raise ApparatusError(f"cannot close notification {notif_id!r}: {e}") from e

    def check_argv(self) -> list[str]:
        """``notify.py check`` (server information and capabilities; InfraGate, C-27), prefixed."""
        return self._compiler.notify_check_argv()

    def prime_argv(self) -> list[str]:
        """``notify.py prime --backend infobar`` (neutral infobar from t = 0); infobar only."""
        if self.backend != "infobar":
            raise ApparatusError("prime is for the infobar backend only")
        return self._compiler.notify_prime_argv()

    def _check_sidecar(self, sidecar: Mapping[str, Any]) -> None:
        sn = ((sidecar.get("calcworld") or {}).get("notification")) or {}
        enabled = sn.get("enabled", True) is not False
        if enabled != self._seed_notification:
            raise ApparatusError(
                f"sidecar notification enabled={enabled} disagrees with seeds.json notification="
                f"{self._seed_notification}"
            )
        if self._wplans or ((sidecar.get("calcworld") or {}).get("world_popups") is not None):
            # slice 7: a scenario task's pop-ups are the world's plans; they must be the sidecar's list
            want = sorted((sidecar.get("calcworld") or {}).get("world_popups") or [])
            if sorted(self._wplans) != want:
                raise ApparatusError(f"the world's pop-up plans {sorted(self._wplans)} are not the scenario's "
                                     f"pop-ups {want}")
            return
        if not enabled:
            # the control seed's sidecar carries no notification (s0n); the InfraGate check still
            # shows the seeds.json title and body, identical in every seed (C-27)
            return
        problems = []
        for key, mine in (("title", self.title), ("body", self.body)):
            if sn.get(key) != mine:
                problems.append(f"sidecar notification {key} differs from seeds.json")
        if sn.get("persist_s") is not None and float(sn["persist_s"]) != self.persist_s:
            problems.append("sidecar notification persist_s differs from seeds.json")
        if self._ncfg.argv_must_equal_sidecar and self.backend == "gdbus":
            if list(sn.get("show_argv") or []) != self.unprefixed(self.show_argv()):
                problems.append(
                    "compiled show argv differs from calcworld.notification.show_argv"
                )
            template = [
                "1" if a == "{id}" else a for a in (sn.get("close_argv_template") or [])
            ]
            if template != self.unprefixed(self.close_argv(1)):
                problems.append(
                    "compiled close argv differs from calcworld.notification.close_argv_template"
                )
        if problems:
            raise ApparatusError(
                "; ".join(problems) + " (C-18, argv_must_equal_sidecar)"
            )

    # a distractor: text from seeds.json ``seeds.<seed>.distractor_notification`` only,
    # argv pinned in the sidecar's ``calcworld.distractor_notification`` like the B3 message's
    def _init_distractor(self, d: Mapping[str, Any], sidecar: Mapping[str, Any]) -> None:
        try:
            self.distractor_id = str(d["notify_id"])
            self.distractor_title = str(d["title"])
            self.distractor_body = str(d["body"])
            self.distractor_persist_s = float(d["persist_s"])
        except (KeyError, TypeError, ValueError) as e:
            raise ApparatusError(
                f"seeds.json distractor_notification needs notify_id, title, body and persist_s: {e}"
            ) from e
        sn = ((sidecar.get("calcworld") or {}).get("distractor_notification")) or {}
        problems = []
        if not sn:
            problems.append("the sidecar has no calcworld.distractor_notification")
        for key, mine in (
            ("notify_id", self.distractor_id),
            ("title", self.distractor_title),
            ("body", self.distractor_body),
        ):
            if sn and sn.get(key) != mine:
                problems.append(f"sidecar distractor_notification {key} differs from seeds.json")
        if sn and sn.get("persist_s") is not None and float(sn["persist_s"]) != self.distractor_persist_s:
            problems.append("sidecar distractor_notification persist_s differs from seeds.json")
        if sn and self._ncfg.argv_must_equal_sidecar and self.backend == "gdbus":
            show = self._compiler.notify_show_argv(self.distractor_title, self.distractor_body)
            if list(sn.get("show_argv") or []) != self.unprefixed(show):
                problems.append(
                    "compiled distractor show argv differs from calcworld.distractor_notification.show_argv"
                )
            template = [
                "1" if a == "{id}" else a for a in (sn.get("close_argv_template") or [])
            ]
            if template != self.unprefixed(self.close_argv(1)):
                problems.append(
                    "compiled close argv differs from calcworld.distractor_notification.close_argv_template"
                )
        if problems:
            raise ApparatusError("; ".join(problems) + " (distractor, argv_must_equal_sidecar)")

    # ---------------------------------------------------------------- lane plumbing
    def _make_record(
        self, name: str, args: dict[str, Any], source: str
    ) -> ActionRecord:
        if self._record_factory is None:
            from tau2.orchestrator.action_executor import (  # the lane package owns it
                ActionRecord as _LaneRecord,
            )

            self._record_factory = _LaneRecord
        with self._lock:
            self._n += 1
            action_id = f"apparatus-{self._n:04d}"
        return self._record_factory(
            action_id=action_id,
            actor=Actor.APPARATUS,
            call_id=None,
            name=name,
            args=args,
            source=source,
            t_issued=self._now(),
        )

    def _submit(
        self, purpose: str, name: str, args: dict[str, Any], source: str
    ) -> ActionRecord:
        rec = self._make_record(name, args, source)
        owned = _Owned(purpose=purpose, rec=rec)
        with self._lock:
            self._owned[rec.action_id] = owned
        try:
            stored = self._lane.submit(rec)
        except Exception:
            with self._lock:
                self._owned.pop(rec.action_id, None)
            raise
        if stored is not rec and stored is not None:
            # the lane may hand back its own stored object; track that one
            with self._lock:
                owned.rec = stored
                self._owned[stored.action_id] = owned
            rec = stored
        if _state_name(rec.state) in _TERMINAL_NAMES:
            # a frozen lane answers at once (ORPHANED); the callback may already have run
            self.on_terminal(rec)
        return rec

    def wait_terminal(
        self, rec: ActionRecord, timeout_s: float
    ) -> Optional[ActionRecord]:
        """Block until an owned record is terminal (pre-loop and post-loop only).

 Returns the terminal snapshot delivered to ``on_terminal`` (or ``rec`` itself when it is
 already terminal), None on timeout. Needs ``on_terminal`` registered with the lane.
 """
        with self._lock:
            owned = self._owned.get(rec.action_id)
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            if owned is not None and owned.final is not None:
                return owned.final
            if _state_name(rec.state) in _TERMINAL_NAMES:
                return rec
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            if owned is not None:
                owned.done.wait(min(0.02, remaining))
            else:
                time.sleep(min(0.02, remaining))

    # ---------------------------------------------------------------- notification (C-18)
    def notify(self, notify_id: str, t0: float) -> ActionRecord:
        """Show the B3 notification as an APPARATUS lane record (``notify_show``).

 ``t0`` is the tick start that applied the request; the record's ``t_issued`` is the submit
 stamp. Never called for a sham: the ShamGate decides (C-17); this method refuses again.

 Raises:
 ApparatusError: the seed has no notification, the ``sham`` setting shams it, or a
 notification was already shown this episode.
 """
        if not self._seed_notification:
            raise ApparatusError(
                "notify reached the apparatus on a seed with notification false (sham)"
            )
        if self._sham_notification:
            raise ApparatusError(
                "notify reached the apparatus in a call with sham_notification (the sham setting)"
            )
        if notify_id in self._wplans:  # slice 7: a world pop-up from its delivery plan
            return self._world_notify(notify_id, t0)
        if self._world_mode:  # slice 7: a scenario task shows its own pop-ups only
            raise ApparatusError(f"{notify_id!r} is not a pop-up of this scenario ({sorted(self._wplans)})")
        # ComputerUseWorld distractor: a second notification, only when one is configured
        is_d = self.distractor_id is not None and notify_id == self.distractor_id
        with self._lock:
            have = self._dstatus if is_d else self._status
            if have is not None:
                raise ApparatusError(
                    f"notification {have.notify_id!r} was already shown this episode"
                )
        if not is_d and self.distractor_id is not None:
            # one banner at a time: the reminder still up is closed before the message, so the mask
            # region and the banner the agent sees stay the B3 one (the close goes first on the lane)
            self._close(True, "superseded")
        title = self.distractor_title if is_d else self.title
        body = self.distractor_body if is_d else self.body
        args = {
            "backend": self.backend,
            "title": title,
            "body": body,
            "argv": self._compiler.notify_show_argv(title, body) if is_d else self.show_argv(),
        }
        rec = self._make_record("notify_show", args, f"apparatus:{notify_id}")
        status = NotifyStatus(
            notify_id=notify_id, show_action_id=rec.action_id, t_issued=rec.t_issued,
            role="distractor" if is_d else "task",
        )
        owned = _Owned(purpose="dshow" if is_d else "show", rec=rec)
        with self._lock:
            if is_d:
                self._dstatus = status
            else:
                self._status = status
            self._owned[rec.action_id] = owned
        logger.debug(f"apparatus notify {notify_id} at t0={t0:.3f} ({self.backend})")
        try:
            stored = self._lane.submit(rec)
        except Exception:
            with self._lock:  # nothing was queued: the episode has no notification yet
                if is_d:
                    self._dstatus = None
                else:
                    self._status = None
                self._owned.pop(rec.action_id, None)
            raise
        if stored is not None and stored is not rec:
            with self._lock:
                owned.rec = stored
            rec = stored
        if _state_name(rec.state) in _TERMINAL_NAMES:
            self.on_terminal(rec)
        return rec

    # ---------------------------------------------------------------- world pop-ups (slice 7)
    @staticmethod
    def _check_world_plans(plans: Optional[Mapping[str, Mapping[str, Any]]]) -> dict[str, dict[str, Any]]:
        """The world's delivery plans, checked: a known ``via``, a show argv, a close with ``after_s``,
 ``argv_template`` and ``id_key`` (or none), an optional ``timeout_s`` up to 120 s, and no ``prime`` (an
 app pop-up that needs one at setup is not built)."""
        out: dict[str, dict[str, Any]] = {}
        for pid, plan in dict(plans or {}).items():
            plan = copy.deepcopy(dict(plan))
            argv = (plan.get("show") or {}).get("argv")
            problems = []
            if plan.get("via") not in WORLD_POPUP_RECORDS:
                problems.append(f"via {plan.get('via')!r} is not one of {sorted(WORLD_POPUP_RECORDS)}")
            if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
                problems.append("show.argv must be a non-empty list of str")
            close = plan.get("close")
            if close is not None and (not isinstance(close, Mapping) or not isinstance(close.get("argv_template"), list)
                                      or not isinstance(close.get("after_s"), (int, float))):
                problems.append("close must have after_s and argv_template")
            if plan.get("prime"):
                problems.append("a pop-up that needs a prime at setup is not built in the harness")
            t = plan.get("timeout_s")
            if t is not None and (isinstance(t, bool) or not isinstance(t, (int, float)) or not 1.0 < float(t) <= 120.0):
                problems.append(f"timeout_s {t!r} must be above 1 and at most 120 s")
            if problems:
                raise ApparatusError(f"world pop-up {pid!r}: " + "; ".join(problems))
            out[str(pid)] = plan
        return out

    def _world_argv(self, argv: Sequence[str], timeout_s: Optional[float]) -> list[str]:
        """A world pop-up's argv with the server-side kill prefix: the compiler's (execute_s) for a banner,
 one second under its own ``timeout_s`` for a delivery that waits longer (an email)."""
        if timeout_s is None:
            return list(self._compiler.execute_prefix()) + list(argv)
        return ["timeout", "-k", "0.5", f"{max(1.0, float(timeout_s) - 1.0):g}"] + list(argv)

    @property
    def world_popup_ids(self) -> list[str]:
        """The world pop-ups this apparatus can show (empty for a seed table call)."""
        return sorted(self._wplans)

    def world_status(self, popup_id: str) -> Optional[NotifyStatus]:
        """A copy of one world pop-up's state, or None before it is shown."""
        with self._lock:
            st = self._wstatus.get(popup_id)
            return copy.copy(st) if st is not None else None

    def _world_notify(self, pid: str, t0: float) -> ActionRecord:
        """Show one world pop-up (slice 7): whatever world pop-up is still up is closed first (reason
 ``superseded``; GNOME queues a second banner behind the first), then the plan's show argv runs as an
 APPARATUS record named by its delivery (``notify_show``, ``mail_deliver``, ``app_toast``), source
 ``apparatus:<id>``. Its close follows ``close.after_s`` after the show completed (``tick``)."""
        plan = self._wplans[pid]
        with self._lock:
            if pid in self._wstatus:
                raise ApparatusError(f"pop-up {pid!r} was already shown this episode")
            up = [p for p, st in self._wstatus.items() if st.close_action_id is None and st.show_ok is not False]
        for other in up:
            self._world_close(other, "superseded")
        via = str(plan["via"])
        timeout_s = plan.get("timeout_s")
        args: dict[str, Any] = {"backend": "world", "via": via, "popup": pid,
                                "argv": self._world_argv(plan["show"]["argv"], timeout_s)}
        if timeout_s is not None:
            args["timeout_s"] = float(timeout_s)
        rec = self._make_record(WORLD_POPUP_RECORDS[via], args, f"apparatus:{pid}")
        status = NotifyStatus(notify_id=pid, show_action_id=rec.action_id, t_issued=rec.t_issued, role=via)
        owned = _Owned(purpose="wshow", rec=rec, popup=pid)
        with self._lock:
            self._wstatus[pid] = status
            self._owned[rec.action_id] = owned
        logger.debug(f"apparatus world pop-up {pid} ({via}) at t0={t0:.3f}")
        try:
            stored = self._lane.submit(rec)
        except Exception:
            with self._lock:
                self._wstatus.pop(pid, None)
                self._owned.pop(rec.action_id, None)
            raise
        if stored is not None and stored is not rec:
            with self._lock:
                owned.rec = stored
            rec = stored
        if _state_name(rec.state) in _TERMINAL_NAMES:
            self.on_terminal(rec)
        return rec

    def _world_close(self, pid: str, reason: str) -> Optional[ActionRecord]:
        """Close or retire one world pop-up; idempotent. A banner closes by the id its show printed; an
 email retires Thunderbird's alert with the template as it is, only when the show printed an alert id; a
 pop-up without a close plan has nothing to close."""
        plan = self._wplans.get(pid) or {}
        close = plan.get("close")
        with self._lock:
            s = self._wstatus.get(pid)
            if s is None or s.close_action_id is not None:
                return None
            if s.show_ok is None:  # still being shown: close as soon as it is up
                if reason in ("superseded", "quiesce"):
                    s.close_on_show_terminal = True
                    s.close_reason = reason
                return None
            if not s.show_ok or not close:
                s.close_action_id = "none"
                return None
            notif_id = s.notif_id
            if notif_id is None:  # nothing to close by (no banner id, or Thunderbird showed no alert)
                s.close_action_id = "none"
                s.close_reason = reason
                return None
            s.close_reason = reason
            s.close_action_id = "pending"
        argv = [str(notif_id) if a == "{id}" else a for a in close["argv_template"]]
        rec = self._make_record("notify_close", {"backend": "world", "via": plan.get("via"), "popup": pid,
                                                 "notif_id": notif_id, "argv": self._world_argv(argv, None)},
                                f"apparatus:{pid}")
        with self._lock:
            s.close_action_id = rec.action_id
            self._owned[rec.action_id] = _Owned(purpose="wclose", rec=rec, popup=pid)
        try:
            stored = self._lane.submit(rec)
        except Exception:
            with self._lock:
                s.close_action_id = None
                s.close_reason = None
                self._owned.pop(rec.action_id, None)
            raise
        if stored is not None and stored is not rec:
            with self._lock:
                self._owned[rec.action_id].rec = stored
            rec = stored
        if _state_name(rec.state) in _TERMINAL_NAMES:
            self.on_terminal(rec)
        return rec

    def _world_on_terminal(self, rec: ActionRecord, owned: _Owned, state: str, t_done: float,
                           result: Mapping[str, Any]) -> Optional[tuple[str, dict[str, Any]]]:
        """A world pop-up's show or close ended (under the lock): its state and the event to post."""
        pid = str(owned.popup)
        s = self._wstatus.get(pid)
        plan = self._wplans.get(pid) or {}
        if s is None:
            return None
        if owned.purpose == "wshow" and s.show_action_id == rec.action_id and s.show_ok is None:
            s.show_state = state
            s.show_ok = state == "COMPLETED" and result.get("ok", True) is not False
            close = plan.get("close") or {}
            if s.show_ok:
                key = close.get("id_key") or "id"
                s.notif_id = result.get(key)
                s.t_show_completed = t_done
                s.close_due = t_done + float(close.get("after_s") or 0.0) if close else None
            return (WORLD_POPUP_EVENTS[str(plan.get("via"))],
                    {"notify_id": pid, "popup_id": pid, "via": plan.get("via"), "notif_id": s.notif_id,
                     "backend": "world", "action_id": rec.action_id, "t_issued": rec.t_issued,
                     "t_started": rec.t_started, "t_completed": rec.t_completed, "ok": s.show_ok,
                     "error_code": rec.error_code,
                     "detail": {k: v for k, v in result.items() if k not in ("ok",)} or None})
        if owned.purpose == "wclose" and s.close_action_id == rec.action_id:
            s.close_state = state
            s.close_ok = state == "COMPLETED"
            return ("notify_close", {"notify_id": pid, "popup_id": pid, "via": plan.get("via"),
                                     "notif_id": s.notif_id, "reason": s.close_reason, "action_id": rec.action_id,
                                     "t_completed": rec.t_completed, "ok": s.close_ok})
        return None

    def _world_tick(self, t_now: float) -> None:
        """Close the world pop-ups whose ``close.after_s`` has passed since their show completed."""
        with self._lock:
            due = [p for p, s in self._wstatus.items()
                   if s.show_ok and s.close_action_id is None and s.close_due is not None and t_now >= s.close_due]
        for p in due:
            self._world_close(p, "persist")

    @property
    def status(self) -> Optional[NotifyStatus]:
        """A copy of the episode notification state, or None before ``notify``."""
        with self._lock:
            return copy.copy(self._status)

    @property
    def distractor_status(self) -> Optional[NotifyStatus]:
        """ComputerUseWorld distractor: a copy of its state, or None before it is shown."""
        with self._lock:
            return copy.copy(self._dstatus)

    @property
    def is_open(self) -> bool:
        """The notification was shown and its close has not been submitted."""
        with self._lock:
            s = self._status
            return bool(s and s.show_ok and s.close_action_id is None)

    def tick(self, t_now: float) -> Optional[ActionRecord]:
        """Loop hook: submits the ``persist`` close once ``t_now >= show COMPLETED + persist_s``.

 Arithmetic plus one non-blocking ``lane.submit``; call it once per tick (S7). Chosen here: C-18
 schedules the close but names no method for it.
 """
        with self._lock:
            s = self._status
            due = (
                s is not None
                and s.show_ok
                and s.close_action_id is None
                and s.close_due is not None
                and t_now >= s.close_due
            )
            d = self._dstatus  # ComputerUseWorld distractor: its own persist close
            d_due = (
                d is not None
                and d.show_ok
                and d.close_action_id is None
                and d.close_due is not None
                and t_now >= d.close_due
            )
        if d_due:
            self._close(True, "persist")
        if self._wplans:  # slice 7: world pop-ups close on their own plan's time
            self._world_tick(t_now)
        if self._regions is not None and callable(getattr(self._regions, "tick", None)):
            self._regions.tick(t_now)  # slice 6: periodic re-resolution of world regions (off by default)
        if due:
            return self.close_notification("persist")
        return None

    def close_notification(
        self, reason: Literal["persist", "quiesce"]
    ) -> Optional[ActionRecord]:
        """Close the shown notification by id (``notify_close``); idempotent.

 Returns None when nothing is open. At ``quiesce`` a show still in flight is closed as soon as it
 completes (``close_on_quiesce``), so the banner never outlives the episode.
 """
        if reason not in ("persist", "quiesce"):
            raise ValueError(f"unknown close reason {reason!r}")
        if reason == "quiesce" and self.distractor_id is not None:  # ComputerUseWorld distractor
            self._close(True, "quiesce")
        if reason == "quiesce" and self._wplans:  # slice 7: every world pop-up still up
            with self._lock:
                ids = list(self._wstatus)
            for pid in ids:
                self._world_close(pid, "quiesce")
        return self._close(False, reason)

    def _close(self, distractor: bool, reason: str) -> Optional[ActionRecord]:
        """Close one notification by id (the B3 one, or the ComputerUseWorld distractor); idempotent."""
        with self._lock:
            s = self._dstatus if distractor else self._status
            if s is None or s.close_action_id is not None:
                return None
            if s.show_ok is None:
                if reason == "superseded":  # ComputerUseWorld distractor: close it once it is up
                    s.close_on_show_terminal = True
                    s.close_reason = reason
                elif reason == "quiesce" and self._ncfg.close_on_quiesce:
                    s.close_on_show_terminal = True
                return None
            if not s.show_ok:
                return None
            if reason == "quiesce" and not self._ncfg.close_on_quiesce:
                return None
            s.close_reason = reason
            s.close_action_id = "pending"
            notif_id = s.notif_id
        if self.backend == "gdbus" and notif_id is None:
            with self._lock:
                # recorded once and never retried: without the id there is nothing to close by
                s.close_action_id = "unclosable"
                s.close_state = "UNCLOSABLE"
                s.close_ok = False
            self._post(
                self._now(),
                "notify_close",
                {
                    "notify_id": s.notify_id,
                    "notif_id": None,
                    "reason": reason,
                    "action_id": None,
                    "t_completed": None,
                    "ok": False,
                    "error": "show reply carried no notification id",
                },
            )
            logger.error("notification close impossible: the show reply had no id")
            return None
        args = {
            "backend": self.backend,
            "notif_id": notif_id,
            "argv": self.close_argv(notif_id),
        }
        rec = self._make_record("notify_close", args, f"apparatus:{s.notify_id}")
        with self._lock:
            s.close_action_id = rec.action_id
            self._owned[rec.action_id] = _Owned(purpose="dclose" if distractor else "close", rec=rec)
        try:
            stored = self._lane.submit(rec)
        except Exception:
            with (
                self._lock
            ):  # not queued: a later tick or the quiesce close may try again
                s.close_action_id = None
                s.close_reason = None
                self._owned.pop(rec.action_id, None)
            raise
        if stored is not None and stored is not rec:
            with self._lock:
                self._owned[rec.action_id].rec = stored
            rec = stored
        if _state_name(rec.state) in _TERMINAL_NAMES:
            self.on_terminal(rec)
        return rec

    def prime(self) -> Optional[ActionRecord]:
        """Infobar backend only, at P3: a neutral infobar so layout and mask are constant from t = 0.

 Returns None for the gdbus backend (``notify.py prime`` is a no-op there). After the prime
 completes, geometry is refreshed and regions re-resolved (``infobar_prime``, C-15, C-18).
 """
        if self.backend != "infobar":
            return None
        args = {"backend": self.backend, "argv": self.prime_argv()}
        return self._submit("prime", "notify_prime", args, "apparatus:prime")

    @property
    def primed(self) -> bool:
        with self._lock:
            return self._primed

    def regions(self) -> RegionResolver:
        return self._regions

    # ---------------------------------------------------------------- InfraGate helpers (C-27)
    def show_for_check(self) -> ActionRecord:
        """The InfraGate's real show with the exact seeds.json title and body (every call and seed)."""
        args = {
            "backend": self.backend,
            "title": self.title,
            "body": self.body,
            "argv": self.show_argv(),
        }
        return self._submit("check_show", "notify_show", args, "apparatus:infra_gate")

    def close_for_check(self, notif_id: Optional[Union[int, str]]) -> ActionRecord:
        """The InfraGate's close by id (infobar: back to the neutral text)."""
        args = {
            "backend": self.backend,
            "notif_id": notif_id,
            "argv": self.close_argv(notif_id),
        }
        return self._submit("check_close", "notify_close", args, "apparatus:infra_gate")

    def close_check_when_done(self, show: ActionRecord) -> None:
        """An InfraGate show still in flight when the gate gave up: close it once it completes, so
 a banner never outlives the gate. A show already terminal is closed now if it completed."""
        with self._lock:
            owned = self._owned.get(show.action_id)
            if owned is None or owned.purpose != "check_show":
                raise ApparatusError(f"{show.action_id} is not an InfraGate show")
            final = owned.final
            if final is None:
                owned.close_when_done = True
        if final is not None and _state_name(final.state) == "COMPLETED":
            self._close_check_show(final)

    def _close_check_show(self, show: ActionRecord) -> None:
        result = show.result if isinstance(show.result, Mapping) else {}
        notif_id = INFOBAR_ID if self.backend == "infobar" else result.get("id")
        if self.backend == "gdbus" and notif_id is None:
            logger.error(
                "InfraGate show completed without an id; it cannot be closed by id"
            )
            return
        self.close_for_check(notif_id)

    def move_pointer(
        self,
        xy_px: tuple[int, int],
        move_s: float,
        *,
        source: str = "apparatus:infra_gate",
    ) -> ActionRecord:
        """An APPARATUS ``pointer_move`` (InfraGate cursor check and park, C-27)."""
        args = {"xy_px": [int(xy_px[0]), int(xy_px[1])], "move_s": float(move_s)}
        return self._submit("pointer", "pointer_move", args, source)

    # ---------------------------------------------------------------- window switch (ComputerUseWorld)
    def activate_window(
        self,
        window_name: str,
        strict: bool,
        *,
        repark_pointer: bool = False,
        source: str = "apparatus:switch_window",
    ) -> ActionRecord:
        """ComputerUseWorld: the user's window switch as an APPARATUS ``activate_window`` record
 (the postconfig path: ``setup_activate_window``, ``wmctrl``). With ``repark_pointer`` (back to the
 sheet), a COMPLETED switch is followed by a pointer park at ``vm.pointer.park_xy`` and, once that
 completes, a geometry refresh and a region re-resolution: LibreOffice 7.3 reports its window
 origin 25 px stale until the pointer moves inside the window. Each step
 posts ``window_switch`` or ``window_repark`` to the inbox. CalcWorld never calls this."""
        if not isinstance(window_name, str) or not window_name:
            raise ApparatusError("activate_window needs a window name")
        rec = self._make_record(
            "activate_window", {"window_name": window_name, "strict": bool(strict)}, source
        )
        owned = _Owned(purpose="window", rec=rec, repark=bool(repark_pointer))
        with self._lock:
            self._owned[rec.action_id] = owned
        try:
            stored = self._lane.submit(rec)
        except Exception:
            with self._lock:
                self._owned.pop(rec.action_id, None)
            raise
        if stored is not None and stored is not rec:
            with self._lock:
                owned.rec = stored
                self._owned[stored.action_id] = owned
            rec = stored
        if _state_name(rec.state) in _TERMINAL_NAMES:
            self.on_terminal(rec)
        return rec

    def _after_window(self, rec: ActionRecord, owned: _Owned, state: str, t_done: float) -> None:
        """ComputerUseWorld: post the switch, then park the pointer (``repark``) or refresh."""
        args = rec.args if isinstance(rec.args, Mapping) else {}
        self._post(
            t_done,
            "window_switch",
            {
                "action_id": rec.action_id,
                "window_name": args.get("window_name"),
                "strict": args.get("strict"),
                "source": rec.source,
                "ok": state == "COMPLETED",
                "error_code": rec.error_code,
                "t_issued": rec.t_issued,
                "t_completed": rec.t_completed,
                "repark": owned.repark,
            },
        )
        if state != "COMPLETED" or not owned.repark:
            return
        park = self._cfg.calc.vm.pointer.park_xy
        try:
            self._submit(
                "window_repark",
                "pointer_move",
                {"xy_px": [int(park[0]), int(park[1])], "move_s": 0.3},
                f"apparatus:window_repark:{rec.action_id}",
            )
        except Exception as e:  # noqa: BLE001 - a failed park is logged; the switch itself happened
            logger.error(f"apparatus window repark not submitted: {e!r}")
            self._post(t_done, "window_repark", {"after": rec.action_id, "ok": False, "error": repr(e)})

    def _after_repark(self, rec: ActionRecord, state: str, t_done: float) -> None:
        """ComputerUseWorld: the pointer is inside the sheet again; geometry and regions are re-read."""
        self._post(
            t_done,
            "window_repark",
            {"action_id": rec.action_id, "ok": state == "COMPLETED", "t_completed": rec.t_completed},
        )
        if state != "COMPLETED":
            return
        if self._geometry is not None:
            self._geometry.request_refresh("switch_window")
        self._regions.request_reresolve("switch_window")

    # ---------------------------------------------------------------- postconfig (C-20 step 7)
    def postconfig(self, sidecar: dict[str, Any]) -> list[ActionRecord]:
        """Submit the sidecar's ``evaluator.postconfig`` steps verbatim, in order, as APPARATUS records.

 Every step is validated before the first submit (all or nothing): ``activate_window`` must name
 ``vm.window_match`` with ``strict: false`` (R-13), ``sleep`` a non-negative number of seconds and
 ``execute`` a list argv. Returns ``[]`` when ``outcome.run_postconfig`` is false.

 Raises:
 ApparatusError: a missing or non-verbatim step list.
 """
        if not self._cfg.calc.outcome.run_postconfig:
            logger.info("outcome.run_postconfig is false: postconfig skipped")
            return []
        steps = ((sidecar.get("evaluator") or {}).get("postconfig")) or []
        if not steps:
            raise ApparatusError("the sidecar has no evaluator.postconfig steps (C-20)")
        planned: list[tuple[str, dict[str, Any]]] = []
        for i, step in enumerate(steps):
            kind = step.get("type")
            params = step.get("parameters") or {}
            if kind == "activate_window":
                name = params.get("window_name")
                if (
                    name != self._cfg.calc.vm.window_match
                    or params.get("strict") is not False
                ):
                    raise ApparatusError(
                        f"postconfig step {i}: activate_window must be {self._cfg.calc.vm.window_match!r} "
                        f"with strict false (R-13), got {params!r}"
                    )
                planned.append(
                    ("activate_window", {"window_name": name, "strict": False})
                )
            elif kind == "sleep":
                seconds = params.get("seconds")
                if not isinstance(seconds, (int, float)) or seconds < 0:
                    raise ApparatusError(f"postconfig step {i}: bad sleep {params!r}")
                planned.append(("sleep", {"seconds": float(seconds)}))
            elif kind == "execute":
                argv = params.get("command")
                if (
                    not isinstance(argv, list)
                    or not argv
                    or not all(isinstance(a, str) for a in argv)
                ):
                    raise ApparatusError(
                        f"postconfig step {i}: execute needs a list argv, got {argv!r}"
                    )
                planned.append(("execute", {"argv": list(argv)}))
            else:
                raise ApparatusError(
                    f"postconfig step {i}: type {kind!r} is not one of {POSTCONFIG_STEP_TYPES}"
                )
        try:
            compiled = self._compiler.postconfig_steps(sidecar)
        except ValueError as e:
            raise ApparatusError(f"postconfig does not compile: {e}") from e
        if [c.kind for c in compiled] != [name for name, _ in planned]:
            raise ApparatusError("compiled postconfig steps differ from the sidecar's")
        for (name, args), step in zip(planned, compiled, strict=True):
            if name == "execute":
                args["argv"] = list(
                    step.argv or ()
                )  # prefixed (C-8), run verbatim by the lane
        return [
            self._submit("postconfig", name, args, "apparatus:postconfig")
            for name, args in planned
        ]

    # ---------------------------------------------------------------- lane terminal callback
    def on_terminal(self, rec: ActionRecord) -> None:
        """Lane terminal callback (T2, never blocks): records owned notify, prime and check records."""
        try:
            self._on_terminal(rec)
        except Exception as e:  # a callback must never raise into the lane worker
            logger.exception(
                f"apparatus on_terminal failed for {getattr(rec, 'action_id', '?')}: {e}"
            )

    def _on_terminal(self, rec: ActionRecord) -> None:
        state = _state_name(rec.state)
        if state not in _TERMINAL_NAMES:
            return
        with self._lock:
            owned = self._owned.get(rec.action_id)
            if owned is None or owned.handled:
                return
            owned.handled = True
            owned.final = rec
        result = rec.result if isinstance(rec.result, Mapping) else {}
        t_done = rec.t_completed if rec.t_completed is not None else self._now()
        post: Optional[tuple[str, dict[str, Any]]] = None
        close_now = False
        after_prime = False
        world_shown: Optional[str] = None
        with self._lock:
            if owned.purpose in ("wshow", "wclose"):  # slice 7: a world pop-up
                post = self._world_on_terminal(rec, owned, state, t_done, result)
                st = self._wstatus.get(str(owned.popup))
                if owned.purpose == "wshow" and st is not None and st.show_ok:
                    world_shown = str(owned.popup)
                    close_now = st.close_on_show_terminal
            elif owned.purpose in ("show", "dshow"):  # dshow: ComputerUseWorld distractor
                s = self._dstatus if owned.purpose == "dshow" else self._status
                persist_s = self.distractor_persist_s if owned.purpose == "dshow" else self.persist_s
                if (
                    s is not None
                    and s.show_action_id == rec.action_id
                    and s.show_ok is None
                ):
                    s.show_state = state
                    s.show_ok = state == "COMPLETED"
                    if s.show_ok:
                        s.notif_id = (
                            INFOBAR_ID
                            if self.backend == "infobar"
                            else result.get("id")
                        )
                        s.t_show_completed = t_done
                        s.close_due = t_done + persist_s
                        close_now = s.close_on_show_terminal
                    post = (
                        "notify_show",
                        {
                            "notify_id": s.notify_id,
                            "notif_id": s.notif_id,
                            "backend": self.backend,
                            "action_id": rec.action_id,
                            "t_issued": rec.t_issued,
                            "t_started": rec.t_started,
                            "t_completed": rec.t_completed,
                            "ok": s.show_ok,
                            "error_code": rec.error_code,
                        },
                    )
                    if s.role == "distractor":  # ComputerUseWorld: which notification this is
                        post[1].update(role="distractor", title=self.distractor_title)
            elif owned.purpose in ("close", "dclose"):  # dclose: ComputerUseWorld distractor
                s = self._dstatus if owned.purpose == "dclose" else self._status
                if s is not None and s.close_action_id == rec.action_id:
                    s.close_state = state
                    s.close_ok = state == "COMPLETED"
                    post = (
                        "notify_close",
                        {
                            "notify_id": s.notify_id,
                            "notif_id": s.notif_id,
                            "reason": s.close_reason,
                            "action_id": rec.action_id,
                            "t_completed": rec.t_completed,
                            "ok": s.close_ok,
                        },
                    )
                    if s.role == "distractor":  # ComputerUseWorld: which notification this is
                        post[1]["role"] = "distractor"
            elif owned.purpose == "prime":
                if state == "COMPLETED":
                    self._primed = True
                    after_prime = True
            close_check = (
                owned.purpose == "check_show"
                and owned.close_when_done
                and state == "COMPLETED"
            )
        if owned.purpose == "window":  # ComputerUseWorld
            self._after_window(rec, owned, state, t_done)
        elif owned.purpose == "window_repark":  # ComputerUseWorld
            self._after_repark(rec, state, t_done)
        owned.done.set()
        if close_check:
            self._close_check_show(rec)
        if post is not None:
            self._post(t_done, post[0], post[1])
        if after_prime:
            if self._geometry is not None:
                self._geometry.request_refresh("infobar_prime")
            if "infobar_prime" in self._cfg.calc.apparatus.regions.reresolve_on:
                self._regions.request_reresolve("infobar_prime")
        if world_shown is not None and callable(getattr(self._regions, "activate", None)):
            # slice 6: the pop-up's own regions (its masks) are located from now on
            self._regions.activate(f"popup:{world_shown}", f"popup:{world_shown}")
        if close_now:
            if owned.purpose == "wshow":  # slice 7
                st = self._wstatus.get(str(owned.popup))
                self._world_close(str(owned.popup), (st.close_reason if st is not None else None) or "quiesce")
            elif owned.purpose == "dshow":  # ComputerUseWorld distractor
                self._close(True, s.close_reason or "quiesce")
            else:
                self.close_notification("quiesce")

    def _post(self, t_mono: float, kind: str, payload: dict[str, Any]) -> None:
        if self._sink is not None:
            self._sink.post(t_mono, kind, payload, source="apparatus")


# ------------------------------------------------------------------ regions (C-18; R-14; brief.yaml)
@dataclass(frozen=True)
class RegionBox:
    """A resolved pointable region (satisfies ``interfaces.RegionBox``).

 ``box_px`` and ``box_norm`` are ``(x0, y0, x1, y1)``; norm units are 0 to 1000 of the screen
 (``x_n = 1000 * x / W``, brief.yaml). ``aim_px`` is the op reply's ``aim`` when brief.yaml says
 ``aim_from: aim`` (R-14). ``wiggle_px`` is the B1E1 re-dwell waypoint when brief.yaml has one.
 """

    name: str
    sheet: Optional[str]
    box_px: Rect
    box_norm: Rect
    aim_px: Optional[tuple[int, int]]
    aim_norm: Optional[tuple[int, int]]
    op_reply: Mapping[str, Any]
    wiggle_px: Optional[tuple[int, int]] = None
    wiggle_norm: Optional[tuple[int, int]] = None
    wiggle_reply: Optional[Mapping[str, Any]] = None

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "sheet": self.sheet,
            "box_px": list(self.box_px),
            "box_norm": list(self.box_norm),
            "aim_px": list(self.aim_px) if self.aim_px else None,
            "aim_norm": list(self.aim_norm) if self.aim_norm else None,
            "wiggle_px": list(self.wiggle_px) if self.wiggle_px else None,
            "wiggle_norm": list(self.wiggle_norm) if self.wiggle_norm else None,
            "op_reply": dict(self.op_reply),
            "wiggle_reply": dict(self.wiggle_reply) if self.wiggle_reply else None,
        }


@dataclass
class _Job:
    region: str
    part: Literal["resolve", "wiggle"]
    op: str
    args: dict[str, Any]


class RegionResolver:
    """Resolves brief.yaml ``pointable_regions`` with ``cell_to_screen`` and ``ui_rect`` (C-18; R-14).

 Satisfies ``interfaces.RegionResolver``. ``resolve_all`` is the blocking P3 call; it fails closed
 when a region op returns ``visible: false``, when a region box intersects the notification mask
 (USER_SIM 6.3) or when the pointed header cell is the active cell (brief.yaml). Re-resolution after
 a scroll, a sheet change or the infobar prime is a non-blocking request served on the reader's
 geometry worker; until it finishes ``pending`` is True and ``epoch`` is unchanged, so the user's
 guard can hold pointing (USER_SIM 7.5). A failed re-resolution keeps the region out of
 ``current()`` and is recorded in ``history()``; it never raises inside the loop.

 Args:
 reader: the ``VMReader``; ops go to its ``geometry`` queue.
 cfg: the loaded ``CalcConfig`` (``apparatus.regions`` aim defaults and ``reresolve_on``).
 screen_wh: screen size in px (``vm.expect_screen_wh`` unless measured).
 variables: ``${name}`` values for region args (``pointed_column`` from the seed slots).
 mask_rect: ``NotifyNotes.mask_rect_used`` as ``(x0, y0, x1, y1)``; None skips the mask check.
 timeout_s: bound per op wait in ``resolve_all`` (default ``vm.timeouts.read_op_s`` times the
 read attempts).
 now: clock for history stamps.
 """

    def __init__(
        self,
        reader: VMReader,
        *,
        cfg: CalcConfig,
        screen_wh: tuple[int, int],
        variables: Mapping[str, str],
        mask_rect: Optional[Rect] = None,
        timeout_s: Optional[float] = None,
        now: Optional[Clock] = None,
        world_ops: Any = None,
        region_fn: Optional[Callable[..., Mapping[str, Any]]] = None,
    ) -> None:
        self._reader = reader
        self._cfg = cfg
        # slice 6: a world's own locate ops (any <app>.locate of its op table) and its reading of their
        # replies (desktop.scenario_tasks.region); a spec that names its ``app`` is read through region_fn. None: unchanged
        self._world = world_ops
        self._region_fn = region_fn
        self._waiting: dict[str, Mapping[str, Any]] = {}  # specs located only once their pop-up arrived
        # lazy resolution: a spec with ``defer_unready`` whose locate fails at P3 (its app is not ready, e.g.
        # VLC with no media yet) is deferred, not fatal; it is located when first needed (``resolve_now``) or by a
        # later re-resolution, and when that happened is kept
        self._deferred: dict[str, dict[str, Any]] = {}
        self._resolved_late: dict[str, dict[str, Any]] = {}
        self._unresolved: dict[str, dict[str, Any]] = {}
        self._set_up = False
        self._period_s: Optional[float] = None
        self._last_periodic: Optional[float] = None
        rc = cfg.calc.apparatus.regions
        self._aim = (rc.aim_x, rc.aim_y)
        self._reresolve_on = frozenset(rc.reresolve_on)
        self._screen = (int(screen_wh[0]), int(screen_wh[1]))
        self._vars = dict(variables)
        self._mask = mask_rect
        vm = cfg.calc.vm
        self._timeout_s = (
            timeout_s
            if timeout_s is not None
            else vm.timeouts.read_op_s * (vm.read_retries + 1)
            + vm.read_retry_backoff_s * vm.read_retries
        )
        self._now: Clock = now or time.monotonic
        self._lock = threading.Lock()
        self._specs: dict[str, Mapping[str, Any]] = {}
        self._boxes: dict[str, RegionBox] = {}
        self._epoch = 0
        self._pending = False
        self._again: Optional[str] = None
        self._history: list[dict[str, Any]] = []

    # ---------------------------------------------------------------- spec handling
    def _subst(self, value: Any) -> Any:
        if isinstance(value, str):
            try:
                return string.Template(value).substitute(self._vars)
            except (KeyError, ValueError) as e:
                raise ApparatusError(f"region arg {value!r} needs slot {e}") from e
        return value

    def _jobs(self, name: str, spec: Mapping[str, Any]) -> list[_Job]:
        jobs = []
        for part in ("resolve", "wiggle"):
            entry = spec.get(part)
            if entry is None:
                continue
            op = entry.get("op")
            if op not in ALLOWED_REGION_OPS and op not in WORLD_REGION_OPS and not self._world_locate(op):
                raise ApparatusError(
                    f"region {name}.{part} op {op!r} is not one of {sorted(ALLOWED_REGION_OPS)} (C-18)"
                )
            args = {k: self._subst(v) for k, v in (entry.get("args") or {}).items()}
            if op in ("cell_to_screen", "cell_span_to_screen"):
                args.setdefault("aim_x", self._aim[0])
                args.setdefault("aim_y", self._aim[1])
            jobs.append(_Job(region=name, part=part, op=op, args=args))  # type: ignore[arg-type]
        if not jobs or jobs[0].part != "resolve":
            raise ApparatusError(f"region {name} has no resolve op")
        return jobs

    def _world_locate(self, op: Any) -> bool:
        """An ``<app>.locate`` read op of the world's op table (slice 6)."""
        w = self._world
        return w is not None and isinstance(op, str) and op.endswith(".locate") and w.op_class(op) == "read"

    def _world_box(self, spec: Mapping[str, Any], reply: Mapping[str, Any]) -> tuple[Optional[tuple], Optional[tuple], Optional[str]]:
        """``(box xyxy, aim, why)`` of a world spec's locate reply, read by the world's ``region`` hook (the
 app's own rectangle form), else by the reply's ``rect_form`` (default x, y, w, h) and its ``aim``."""
        app = str(spec.get("app"))
        if self._region_fn is not None:
            got = dict(self._region_fn(app, dict(reply)))
            if not got.get("visible") or not got.get("box_px"):
                return None, None, f"visible false ({got.get('reason')})"
            box = tuple(int(v) for v in got["box_px"])
            aim = tuple(int(v) for v in got["aim_px"]) if got.get("aim_px") else None
            return box, aim, None
        if reply.get("visible") is False:
            return None, None, f"visible false ({reply.get('reason')})"
        rect = reply.get("visible_rect") or reply.get("rect")
        if not rect:
            return None, None, "no rect in the op reply"
        if reply.get("rect_form") == "xyxy":
            box = tuple(int(round(v)) for v in rect)
        else:
            box = rect_xywh_to_xyxy(rect)
        aim = tuple(int(v) for v in reply["aim"]) if reply.get("aim") else (
            (box[0] + box[2]) // 2, (box[1] + box[3]) // 2)
        return box, aim, None

    def _norm(self, xy: Sequence[int]) -> tuple[int, int]:
        w, h = self._screen
        return (int(round(1000 * xy[0] / w)), int(round(1000 * xy[1] / h)))

    def _box(
        self,
        name: str,
        spec: Mapping[str, Any],
        replies: Mapping[str, Mapping[str, Any]],
    ) -> tuple[Optional[RegionBox], Optional[str]]:
        """Build one box from its op replies, or return the reason it is invalid."""
        reply = replies["resolve"]
        op = spec["resolve"]["op"]
        if spec.get("app") is not None and self._world_locate(op):  # slice 6: a world spec
            wbox, waim, why = self._world_box(spec, reply)
            if wbox is None:
                return None, why
            return (
                RegionBox(name=name, sheet=spec.get("sheet"), box_px=wbox,
                          box_norm=self._norm(wbox[:2]) + self._norm(wbox[2:]),
                          aim_px=waim if spec.get("aim_from") == "aim" else None,
                          aim_norm=self._norm(waim) if waim and spec.get("aim_from") == "aim" else None,
                          op_reply=dict(reply)),
                None,
            )
        if op == "ui_rect":
            rect = reply.get("rect")
        else:
            if reply.get("visible") is not True:
                return None, f"visible false ({reply.get('reason')})"
            rect = reply.get("visible_rect") or reply.get("rect")
        if not rect:
            return None, "no rect in the op reply"
        box = rect_xywh_to_xyxy(rect)
        aim = None
        if spec.get("aim_from") == "aim":
            if not reply.get("aim"):
                return None, "aim_from aim but the reply has no aim"
            aim = (int(reply["aim"][0]), int(reply["aim"][1]))
        wiggle = None
        wiggle_reply = replies.get("wiggle")
        if wiggle_reply is not None:
            if wiggle_reply.get("visible") is not True or not wiggle_reply.get("aim"):
                return None, "wiggle waypoint not visible"
            wiggle = (int(wiggle_reply["aim"][0]), int(wiggle_reply["aim"][1]))
        return (
            RegionBox(
                name=name,
                sheet=spec.get("sheet"),
                box_px=box,
                box_norm=self._norm(box[:2]) + self._norm(box[2:]),
                aim_px=aim,
                aim_norm=self._norm(aim) if aim else None,
                op_reply=dict(reply),
                wiggle_px=wiggle,
                wiggle_norm=self._norm(wiggle) if wiggle else None,
                wiggle_reply=dict(wiggle_reply) if wiggle_reply else None,
            ),
            None,
        )

    @staticmethod
    def _payload(fut_result: Any, what: str) -> Mapping[str, Any]:
        if not getattr(fut_result, "ok", False):
            raise ApparatusError(
                f"{what} failed: {getattr(fut_result, 'error', None) or getattr(fut_result, 'transport_error', None)}"
            )
        payload = getattr(fut_result, "payload", None)
        if not isinstance(payload, Mapping):
            raise ApparatusError(f"{what}: no JSON payload in the reply")
        return payload

    # ---------------------------------------------------------------- P3 (blocking)
    def resolve_all(self, regions: Mapping[str, Any]) -> dict[str, RegionBox]:
        """Resolve every region now (P3; blocking allowed pre-loop) and run the setup checks.

 Raises:
 ApparatusError: an op not in brief.yaml's allowed set, an op failure or timeout, a region
 with ``visible: false``, a region intersecting the notification mask, or the pointed
 header cell being the active cell (fail closed, brief.yaml, USER_SIM 6.3).
 """
        specs = {name: dict(spec) for name, spec in regions.items()}
        # a world spec whose ``from`` is ``popup:<id>`` (a pop-up's mask) waits until that pop-up arrived
        waiting = {n: s for n, s in specs.items() if str(s.get("from") or "start") != "start"}
        specs = {n: s for n, s in specs.items() if n not in waiting}
        jobs = [j for name, spec in specs.items() for j in self._jobs(name, spec)]
        futures = [
            (
                j,
                self._reader.submit(
                    j.op, j.args, queue="geometry", tag=f"region:{j.region}:{j.part}"
                ),
            )
            for j in jobs
        ]
        replies: dict[str, dict[str, Mapping[str, Any]]] = {}
        deferred: dict[str, dict[str, Any]] = {}  # specs whose app was not ready at P3
        for j, fut in futures:
            try:
                res = fut.result(timeout=self._timeout_s)
            except Exception as e:
                raise ApparatusError(
                    f"region {j.region}.{j.part} {j.op} did not answer: {e}"
                ) from e
            try:
                replies.setdefault(j.region, {})[j.part] = self._payload(
                    res, f"region {j.region}.{j.part} {j.op}"
                )
            except ApparatusError as e:
                if not specs[j.region].get("defer_unready"):  # only a world target that asks for it
                    raise
                deferred[j.region] = {"reason": str(e), "t_deferred": self._now(), "at": "P3"}
        boxes: dict[str, RegionBox] = {}
        invalid: dict[str, str] = {}
        for name, spec in specs.items():
            if name in deferred:  # kept in the specs: re-resolutions and resolve_now try it again
                invalid[name] = "deferred: " + deferred[name]["reason"]
                continue
            box, why = self._box(name, spec, replies[name])
            if box is None:
                if spec.get("may_hide"):  # a world target may be behind another window at the start
                    invalid[name] = why or "invalid"
                    continue
                raise ApparatusError(
                    f"region {name}: {why} (setup fails closed, brief.yaml)"
                )
            if self._mask is not None and rect_intersects(box.box_px, self._mask) \
                    and spec.get("purpose") != "mask":  # a pop-up's own mask lies in the banner area
                if spec.get("may_hide"):  # logged: the user would not see what she points at
                    invalid[name] = "intersects the notification mask"
                    continue
                raise ApparatusError(
                    f"region {name} {list(box.box_px)} intersects the notification mask "
                    f"{list(self._mask)} (USER_SIM 6.3)"
                )
            boxes[name] = box
        self._check_active_cell(specs, replies)
        with self._lock:
            self._specs = specs
            self._waiting = waiting
            self._set_up = True
            self._boxes = boxes
            self._deferred = deferred
            self._epoch += 1
            self._history.append(self._entry("setup", boxes, invalid))
        return dict(boxes)

    # lazy resolution of a target whose app was not ready at P3
    def is_deferred(self, region: str) -> bool:
        """The region asked to be deferred (``defer_unready``) and has not been located yet."""
        with self._lock:
            return region in self._deferred

    def defers(self, region: str) -> bool:
        """The region may be located late: its spec has ``defer_unready`` (whether or not it was deferred at P3)."""
        with self._lock:
            return bool((self._specs.get(region) or {}).get("defer_unready"))

    def lazy_report(self) -> dict[str, Any]:
        """Which regions were deferred at P3, which were located late (and when, by what), which never were."""
        with self._lock:
            return {"deferred": copy.deepcopy(self._deferred), "resolved_late": copy.deepcopy(self._resolved_late),
                    "unresolved": copy.deepcopy(self._unresolved)}

    def resolve_now(self, region: str, *, reason: str = "point") -> Optional[RegionBox]:
        """Locate one ``defer_unready`` region now, against the live app state (blocking, bounded by the read timeout).

 The box is added to the current boxes (epoch bumped, so the user is pushed it) and when it was located is
 recorded. None when the region is unknown, does not defer, or still cannot be located (the reason is kept in
 ``lazy_report()['unresolved']``); never raises."""
        with self._lock:
            spec = self._specs.get(region)
        if spec is None or not spec.get("defer_unready"):
            return None
        t0 = self._now()
        try:
            jobs = self._jobs(region, spec)
            futs = [(j, self._reader.submit(j.op, j.args, queue="geometry", tag=f"region:{j.region}:{j.part}"))
                    for j in jobs]
            replies = {j.part: self._payload(f.result(timeout=self._timeout_s), f"{j.op}") for j, f in futs}
            box, why = self._box(region, spec, replies)
        except Exception as e:  # noqa: BLE001 - an app not ready, a timeout: the pointing falls back to words
            box, why = None, str(e)
        if box is not None and self._mask is not None and rect_intersects(box.box_px, self._mask):
            box, why = None, "intersects the notification mask"
        with self._lock:
            if box is None:
                self._unresolved[region] = {"reason": why or "invalid", "t": t0, "at": reason}
                self._history.append({"epoch": self._epoch, "reason": f"{reason}:unresolved", "t": t0,
                                      "boxes": {}, "invalid": {region: why or "invalid"}})
                return None
            self._unresolved.pop(region, None)
            self._boxes = {**self._boxes, region: box}
            self._epoch += 1
            self._note_late(region, reason, t0)
            self._history.append(self._entry(f"{reason}:resolved", {region: box}, {}))
        return box

    def _note_late(self, region: str, reason: str, t: float) -> None:
        """Caller holds the lock: a deferred region got its box now."""
        if region in self._deferred and region not in self._resolved_late:
            first = self._deferred[region]
            self._resolved_late[region] = {"t_deferred": first.get("t_deferred"), "t_resolved": t, "at": reason}

    def activate(self, source: str, reason: str) -> bool:
        """Start locating the waiting specs whose ``from`` is ``source`` (``popup:<id>``, once that pop-up
 arrived) and re-resolve now. True when any spec was waiting for it."""
        with self._lock:
            names = [n for n, s in self._waiting.items() if str(s.get("from")) == source]
            for n in names:
                self._specs[n] = self._waiting.pop(n)
        if names:
            self.request_reresolve(reason)
        return bool(names)

    def set_periodic(self, period_s: Optional[float]) -> None:
        """Re-resolve every ``period_s`` seconds of ``tick`` time (world specs move with their app)."""
        self._period_s = period_s

    def tick(self, t_now: float) -> None:
        """The periodic re-resolution (``set_periodic``); arithmetic plus a non-blocking request."""
        if self._period_s is None or not self._set_up:
            return
        if self._last_periodic is None:
            self._last_periodic = t_now
            return
        if t_now - self._last_periodic >= self._period_s:
            self._last_periodic = t_now
            self.request_reresolve("periodic")

    def _check_active_cell(
        self, specs: Mapping[str, Mapping[str, Any]], replies: Mapping[str, Any]
    ) -> None:
        aimed = {
            name: self._subst((spec["resolve"].get("args") or {}).get("cell"))
            for name, spec in specs.items()
            if spec.get("aim_from") == "aim"
            and (spec["resolve"].get("args") or {}).get("cell")
        }
        if not aimed:
            return
        fut = self._reader.submit(
            "get_view", {"pointer": False}, queue="geometry", tag="region:active_cell"
        )
        try:
            res = fut.result(timeout=self._timeout_s)
        except Exception as e:
            raise ApparatusError(
                f"get_view for the active-cell check did not answer: {e}"
            ) from e
        view = self._payload(res, "get_view").get("view") or {}
        for name, cell in aimed.items():
            sheet = specs[name].get("sheet")
            if view.get("active_cell") == cell and (
                sheet is None or view.get("sheet") == sheet
            ):
                raise ApparatusError(
                    f"region {name}: the pointed header cell {cell} is the active cell (brief.yaml)"
                )

    def _entry(
        self, reason: str, boxes: Mapping[str, RegionBox], invalid: Mapping[str, str]
    ) -> dict[str, Any]:
        return {
            "epoch": self._epoch,
            "reason": reason,
            "t": self._now(),
            "boxes": {n: b.to_json() for n, b in boxes.items()},
            "invalid": dict(invalid),
        }

    # ---------------------------------------------------------------- in-loop (non-blocking)
    def request_reresolve(self, reason: str) -> None:
        """Non-blocking: re-run the setup ops on the reader's geometry queue (C-18 triggers).

 Coalesced: a request while one is in flight runs once more after it. Ignored before
 ``resolve_all``.
 """
        with self._lock:
            if not self._specs:
                logger.debug(f"region re-resolve ({reason}) before setup or with no region: ignored")
                return
            if self._pending:
                self._again = reason
                return
            self._pending = True
            specs = dict(self._specs)
        try:
            jobs = [j for name, spec in specs.items() for j in self._jobs(name, spec)]
        except (
            ApparatusError
        ) as e:  # cannot happen after a successful setup; never raise in-loop
            logger.error(f"region re-resolve ({reason}) could not plan: {e}")
            with self._lock:
                self._pending = False
            return
        replies: dict[str, dict[str, Any]] = {}
        errors: dict[str, str] = {}
        remaining = [len(jobs)]

        def done(j: _Job, fut: Future) -> None:
            try:
                res = fut.result()
                payload = self._payload(res, f"{j.op}")
                replies.setdefault(j.region, {})[j.part] = payload
            except Exception as e:
                errors[j.region] = f"{j.part} {j.op}: {e}"
            with self._lock:
                remaining[0] -= 1
                last = remaining[0] == 0
            if last:
                self._finish_reresolve(reason, specs, replies, errors)

        for j in jobs:
            fut = self._reader.submit(
                j.op, j.args, queue="geometry", tag=f"region:{j.region}:{j.part}"
            )
            fut.add_done_callback(lambda f, j=j: done(j, f))

    def _finish_reresolve(
        self,
        reason: str,
        specs: Mapping[str, Mapping[str, Any]],
        replies: Mapping[str, Mapping[str, Any]],
        errors: Mapping[str, str],
    ) -> None:
        boxes: dict[str, RegionBox] = {}
        invalid: dict[str, str] = dict(errors)
        for name, spec in specs.items():
            if name in invalid:
                continue
            box, why = self._box(name, spec, replies.get(name, {"resolve": {}}))
            if box is None:
                invalid[name] = why or "invalid"
                continue
            if self._mask is not None and rect_intersects(box.box_px, self._mask) \
                    and spec.get("purpose") != "mask":  # a pop-up's own mask lies in the banner area
                invalid[name] = "intersects the notification mask"
                continue
            boxes[name] = box
        with self._lock:
            self._boxes = boxes
            self._epoch += 1
            for n in boxes:  # a deferred target a re-resolution located
                self._note_late(n, reason, self._now())
            self._history.append(self._entry(reason, boxes, invalid))
            again, self._again = self._again, None
            self._pending = False
        if invalid:
            logger.warning(
                f"region re-resolve ({reason}) left regions invalid: {invalid}"
            )
        if again is not None:
            self.request_reresolve(again)

    def on_terminal(self, rec: ActionRecord) -> None:
        """Lane terminal callback: request a re-resolution after the C-18 triggers (never blocks).

 A completed ``add_sheet``, ``show_sheet`` or ``rename_sheet`` (any actor) or user ``scroll``,
 filtered by ``apparatus.regions.reresolve_on``. The infobar prime is requested by the
 ``Apparatus`` itself.
 """
        try:
            if _state_name(rec.state) != "COMPLETED":
                return
            name = rec.name
            from tau2.orchestrator.action_executor import WORLD_VIEW_CHANGING

            name = WORLD_VIEW_CHANGING.get(name, name)  # a world tool as the calc_ops op it acts like
            if self._world is not None and self._has_world_specs():  # slice 6: any change may move a target
                actor = getattr(getattr(rec, "actor", None), "value", getattr(rec, "actor", None))
                if str(actor).lower() == "agent" and self._world.op_class(rec.name) in ("mutating", "view"):
                    self.request_reresolve("agent_op")
                    return
                if rec.name == "activate_window" or str(getattr(rec, "source", "") or "").startswith(
                        "apparatus:switch_window"):
                    self.request_reresolve("switch_window")
                    return
            if name == "scroll" and "scroll" in self._reresolve_on:
                self.request_reresolve("scroll")
            elif (
                name in ("add_sheet", "show_sheet", "rename_sheet")
                and name in self._reresolve_on
            ):
                self.request_reresolve(name)
        except Exception as e:  # a callback must never raise into the lane worker
            logger.exception(f"region on_terminal failed: {e}")

    def _has_world_specs(self) -> bool:
        with self._lock:
            return any(s.get("app") is not None for s in (*self._specs.values(), *self._waiting.values()))

    # ---------------------------------------------------------------- readers
    def aim_point(self, region: str) -> tuple[int, int]:
        """The R-14 aim of a currently valid region (the ``cell_to_screen`` reply's ``aim``).

 Raises:
 KeyError: the region is not currently valid, or it has no aim (``aim_from: null``).
 """
        with self._lock:
            box = self._boxes.get(region)
        if box is None or box.aim_px is None:
            raise KeyError(f"region {region!r} has no valid aim point")
        return box.aim_px

    def current(self) -> dict[str, RegionBox]:
        """The currently valid boxes (setup, or the newest finished re-resolution)."""
        with self._lock:
            return dict(self._boxes)

    @property
    def epoch(self) -> int:
        """Incremented by every finished resolution (setup is epoch 1)."""
        with self._lock:
            return self._epoch

    @property
    def pending(self) -> bool:
        """A re-resolution is in flight (pointing must wait, USER_SIM 7.5)."""
        with self._lock:
            return self._pending

    def history(self) -> list[dict[str, Any]]:
        """Every resolution with its op replies, for ``plot_plan.json`` (USER_SIM 9 and 12)."""
        with self._lock:
            return copy.deepcopy(self._history)
