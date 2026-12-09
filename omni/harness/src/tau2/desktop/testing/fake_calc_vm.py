# FakeCalcVM, an in-process OSWorld VM server with calc_ops 2.0 semantics, a rendered screen and a requests-compatible session (C-2)
"""``FakeCalcVM``: the OSWorld VM of the offline stack (harness C-2).

It sits behind the real ``OSWorldHTTPVMClient``: ``FakeCalcVM.session_factory`` returns objects with the
``requests.Session`` methods the client uses, so the real compiler, the real reply parsing (C-8 table)
and every real reader of the replies run unchanged. Endpoints, as the OSWorld server shapes them:

- ``POST /run_python`` with the calc_ops code the compiler built: the request JSON is read back from the
 code, executed on the in-memory workbook (``fake_workbook``) with calc_ops 2.0 reply shapes, and
 answered ``{status, output: <one JSON line>, error, return_code: 0}`` (0 even when the op failed). An
 injected kill answers HTTP 500 with ``output: None`` and leaves the in-flight marker, which the next op
 heals (``healed``).
- ``POST /execute``: the compiler's prefixed argv: pyautogui or xdotool pointer moves and scrolls,
 ``notify.py`` show, close, check and prime (gdbus banner or infobar band), ``wmctrl -l``, ``true``, the
 reset marker commands and the postconfig ``ctrl+s``.
- ``GET /screenshot`` (PNG, 1920x1080, the cursor sprite pasted top-left at the pointer without hotspot
 correction as OSWorld does, the notification banner at ``vm_notes.json measured_local``),
 ``GET /cursor_position``, ``POST /file``, ``POST /screen_size``, ``POST /setup/activate_window``.

Latency is simulated time (``SimClock.wait_until``), with odd per-endpoint values so the wakeups of
different components never coincide. A VM-wide lock serialises calc_ops calls in simulated time, and a
reader whose wait would exceed its ``lock_wait_s`` gets ``busy``. The screen state of every screenshot is
remembered by the sha256 of its RGB bytes, so a mock agent can look up what a delivered frame showed
(``facts_for_rgb``): that is the "offline overlay rule applied live" of VALIDATION Section 2.
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from PIL import Image, ImageDraw, ImageFont

from .sim_time import SimClock
from .fake_workbook import (
    MAX_READ_CELLS,
    OpError,
    Workbook,
    a1,
    a1_range,
    display,
    idx2col,
    parse_range,
    qsheet,
)

__all__ = [
    "Layout",
    "VMLatency",
    "ScreenFacts",
    "FakeCalcVM",
    "FakeVMSession",
    "FakeResponse",
    "load_measured_local",
]

SCREEN_W, SCREEN_H = 1920, 1080
CURSOR_SPRITE_WH = (24, 24)  # vm_notes measured_local cursor_sprite size
LO_VERSION = "LibreOffice 24.2.7.2"  # vm_notes measured_local lo_version (the image the fakes model)


def load_measured_local(notes_path: Path) -> dict[str, Any]:
    with open(notes_path) as f:
        return json.load(f)["measured_local"]


@dataclass(frozen=True)
class Layout:
    """Screen geometry of the fake Calc window (from vm_notes measured_local ui_rects and e1)."""

    col_x0: int = 43  # left edge of column A (E1 at x 383 with 85 px columns)
    col_w: int = 85
    grid_y0: int = 147  # top of row 1 (measured e1 rect y)
    row_h: int = 20
    header_h: int = 20
    grid_right: int = 1858
    grid_bottom: int = 1019
    tab_x0: int = 123
    tab_y: int = 1035
    tab_w: int = 99
    tab_h: int = 21
    infobar_band: tuple[int, int, int, int] = (0, 130, 1920, 38)
    infobar_shift: int = 38


@dataclass(frozen=True)
class VMLatency:
    """Simulated seconds per endpoint; odd values keep different components' wakeups apart."""

    mutating_op: float = 0.1517
    view_op: float = 0.0631
    read_op: float = 0.0313
    admin_op: float = 0.0119
    screenshot: float = 0.0317
    cursor: float = 0.0041
    execute: float = 0.0219
    file: float = 0.0413
    setup: float = 0.0109
    screen_size: float = 0.0023


@dataclass(frozen=True)
class ScreenFacts:
    """What one screenshot showed (for the mock agents' honest perception)."""

    rgb_sha256: str
    pointer_xy: tuple[int, int]
    active_sheet: str
    top_row: int
    banner: Optional[tuple[str, str]]  # (title, body) while the gdbus banner is shown
    infobar: Optional[tuple[str, str]]
    cell_under_pointer: Optional[str]  # A1 of the cell under the pointer, or None
    visible_values: dict[str, str] = field(default_factory=dict)  # A1 -> displayed text


class FakeResponse:
    """The parts of ``requests.Response`` the client reads."""

    def __init__(self, status_code: int, *, json_body: Any = None, content: Optional[bytes] = None, text: Optional[str] = None) -> None:
        self.status_code = status_code
        if json_body is not None:
            self.text = json.dumps(json_body)
            self.content = self.text.encode("utf-8")
        elif content is not None:
            self.content = content
            self.text = text if text is not None else ""
        else:
            self.text = text or ""
            self.content = self.text.encode("utf-8")
        self._json = json_body

    def json(self) -> Any:
        if self._json is not None:
            return self._json
        return json.loads(self.text)


class FakeVMSession:
    """``requests.Session`` lookalike bound to one ``FakeCalcVM`` (the client builds one per thread)."""

    def __init__(self, vm: "FakeCalcVM") -> None:
        self._vm = vm
        self.closed = False

    def post(self, url: str, json: Any = None, data: Any = None, timeout: Optional[float] = None) -> FakeResponse:
        return self._vm.handle("POST", urlparse(url).path, json_body=json, form=data)

    def get(self, url: str, timeout: Optional[float] = None) -> FakeResponse:
        return self._vm.handle("GET", urlparse(url).path)

    def close(self) -> None:
        self.closed = True


_CODE_RE = re.compile(r"calc_ops\.run\((?P<lit>'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")\)\)\s*$")
_MOVE_RE = re.compile(r"moveTo\((?P<x>-?\d+), (?P<y>-?\d+), duration=(?P<d>[0-9.eE+-]+)")
_SCROLL_RE = re.compile(r"pyautogui\.scroll\((?P<n>-?\d+)\)")
_MARKER_PATH = "/home/user/.calcworld_reset_marker"
INFOBAR_ID = "calcworld_notify"
INFOBAR_NEUTRAL = ("CalcWorld", "")


class FakeCalcVM:
    """The fake VM: workbook, screen, pointer, notifications and the OSWorld HTTP endpoints.

 Args:
 clock: the episode clock; a ``SimClock`` makes latency simulated time, any other clock makes it zero.
 measured_local: ``vm_notes.json`` ``measured_local`` (banner rect, mask, cursor sprite size, title).
 calc_ops_version: what ``ping`` reports (``vm.calc_ops.version``).
 latency: per-endpoint simulated latency.
 layout: screen geometry.
 file_path: the VM path of the task file (sidecar ``calcworld.file``).
 """

    def __init__(
        self,
        clock: Any,
        *,
        measured_local: dict[str, Any],
        calc_ops_version: str = "calc_ops-2.0",
        latency: VMLatency = VMLatency(),
        layout: Layout = Layout(),
        file_path: str = "/home/user/Orders.xlsx",
    ) -> None:
        self.clock = clock
        self.notes = measured_local
        self.version = calc_ops_version
        self.lat = latency
        self.lay = layout
        self.file_path = file_path
        self.title = str(measured_local.get("window_title") or "Orders.xlsx - LibreOffice Calc")
        gd = (measured_local.get("notify") or {}).get("gdbus") or {}
        self.banner_rect = tuple(int(v) for v in gd.get("banner_rect") or (660, 40, 600, 100))
        self._lock = threading.RLock()
        self.wb: Optional[Workbook] = None
        self.disk: dict[str, bytes] = {}
        self.pointer = (960, 540)
        self.top_row = 0
        self.banner: Optional[dict[str, Any]] = None  # gdbus {id, title, body}
        self.infobar: Optional[tuple[str, str]] = None
        self.infobar_primed = False
        self._next_notif_id = 1
        self.inflight_marker: Optional[str] = None
        self.kill_next: set[str] = set()
        self.busy_next: int = 0
        self._oplock_free_at: float = float("-inf")
        self._oplock = threading.Lock()
        self._version = 0
        self._render_cache: dict[int, tuple[bytes, str]] = {}
        self._facts: dict[str, ScreenFacts] = {}
        self.requests: list[tuple[str, str]] = []  # (endpoint, detail) for contract tests
        self.n_requests = 0
        self.saves: list[str] = []
        self.pointer_moves: list[tuple[int, int]] = []
        self.pointer_move_times: list[float] = []  # clock.now of each move (episode frame after P8)
        self.notify_shows: list[dict[str, Any]] = []  # each carries "t", the clock.now of the show
        self.base_url = "http://127.0.0.1:5000"
        self._font = ImageFont.load_default(size=13)
        self._font_bold = ImageFont.load_default(size=15)

    # ------------------------------------------------------------------ setup (the shim's reset)
    def reset(self, file_bytes: bytes, *, extra_files: Optional[dict[str, bytes]] = None) -> None:
        """Load the task file (the sidecar's upload) and return the screen to its start state."""
        with self._lock:
            self.disk = {self.file_path: bytes(file_bytes)}
            for p, b in (extra_files or {}).items():
                self.disk[p] = bytes(b)
            self.wb = Workbook.from_xlsx(file_bytes)
            self.pointer = (960, 540)
            self.top_row = 0
            self.banner = None
            self.infobar = None
            self.infobar_primed = False
            self.inflight_marker = None
            self._bump()

    def session_factory(self) -> Callable[[], FakeVMSession]:
        return lambda: FakeVMSession(self)

    # ------------------------------------------------------------------ time
    def _wait(self, seconds: float) -> None:
        if seconds > 0 and isinstance(self.clock, SimClock):
            self.clock.wait_until(self.clock.now() + seconds)

    def _bump(self) -> None:
        self._version += 1

    # ------------------------------------------------------------------ HTTP dispatch
    def handle(self, method: str, path: str, *, json_body: Any = None, form: Any = None) -> FakeResponse:
        with self._lock:
            self.n_requests += 1
        if path == "/screenshot" and method == "GET":
            return self._screenshot()
        if path == "/cursor_position" and method == "GET":
            self._wait(self.lat.cursor)
            with self._lock:
                return FakeResponse(200, json_body=list(self.pointer))
        if path == "/screen_size" and method == "POST":
            self._wait(self.lat.screen_size)
            return FakeResponse(200, json_body={"width": SCREEN_W, "height": SCREEN_H})
        if path == "/file" and method == "POST":
            return self._file(form or {})
        if path == "/run_python" and method == "POST":
            return self._run_python((json_body or {}).get("code", ""))
        if path == "/execute" and method == "POST":
            return self._execute((json_body or {}).get("command") or [])
        if path == "/setup/activate_window" and method == "POST":
            self._wait(self.lat.setup)
            name = (json_body or {}).get("window_name", "")
            self._note("setup_activate_window", name)
            return FakeResponse(200, text="Window activated successfully")
        return FakeResponse(404, text=f"no route {method} {path}")

    def _note(self, endpoint: str, detail: str) -> None:
        with self._lock:
            self.requests.append((endpoint, detail))

    def _file(self, form: dict) -> FakeResponse:
        self._wait(self.lat.file)
        path = str(form.get("file_path", ""))
        self._note("file", path)
        with self._lock:
            data = self.disk.get(path)
        if data is None:
            return FakeResponse(404, text=f"File not found: {path}")
        return FakeResponse(200, content=data)

    # ------------------------------------------------------------------ /run_python (calc_ops)
    def _run_python(self, code: str) -> FakeResponse:
        m = _CODE_RE.search(code)
        if not m or "import calc_ops" not in code:
            return FakeResponse(200, json_body={"status": "error", "output": "", "error": "Traceback: not a calc_ops call", "return_code": 1})
        try:
            req = json.loads(ast.literal_eval(m.group("lit")))
        except (ValueError, SyntaxError) as e:
            return FakeResponse(200, json_body={"status": "error", "output": "", "error": f"bad request literal: {e}", "return_code": 1})
        op = str(req.get("op"))
        self._note("run_python", op)
        lat = self._latency_for(op)
        lock_wait = float(req.get("lock_wait_s", 20.0))
        # VM-wide lock in simulated time (README_VM 1.4): wait for the holder, or answer busy
        t_req = self.clock.now()
        self._oplock.acquire()
        try:
            free_at = self._oplock_free_at
            if free_at > t_req and free_at - t_req > lock_wait:
                out = {"ok": False, "op": op, "error": "busy: the VM lock is held by another op", "cells_changed": []}
                return self._reply(out)
            if self.busy_next > 0:
                self.busy_next -= 1
                return self._reply({"ok": False, "op": op, "error": "busy: scripted lock contention", "cells_changed": []})
            start = max(t_req, free_at)
            self._oplock_free_at = start + lat
        finally:
            self._oplock.release()
        if start > t_req:
            self._wait(start - t_req)
        self._wait(lat)
        with self._lock:
            if op in self.kill_next:
                self.kill_next.discard(op)
                self.inflight_marker = op
                self._bump()
                return FakeResponse(500, json_body={"status": "error", "message": "Timeout: the process was killed", "output": None, "error": "killed"})
            out = self._calc_op(op, req)
        return self._reply(out)

    def _latency_for(self, op: str) -> float:
        if op in ("write_range", "fill_down", "sort_range", "add_sheet", "rename_sheet", "save_workbook"):
            return self.lat.mutating_op
        if op == "show_sheet":
            return self.lat.view_op
        if op in ("ping", "heal"):
            return self.lat.admin_op
        return self.lat.read_op

    @staticmethod
    def _reply(out: dict) -> FakeResponse:
        out.setdefault("ok", True)
        out.setdefault("cells_changed", [])
        line = json.dumps(out, default=str, ensure_ascii=True)
        return FakeResponse(200, json_body={"status": "success", "message": "", "output": line + "\n", "error": "", "return_code": 0})

    def _calc_op(self, op: str, req: dict) -> dict:
        assert self.wb is not None, "FakeCalcVM.reset() was not called"
        args = dict(req.get("args") or {})
        for k, v in req.items():
            if k not in ("op", "args", "target", "port", "wait_s", "lock_wait_s"):
                args.setdefault(k, v)
        mutating = op in ("write_range", "fill_down", "sort_range", "add_sheet", "rename_sheet", "save_workbook")
        extra: dict[str, Any] = {}
        if self.inflight_marker is not None:
            extra["healed"] = {"unlocked_controllers": 0, "left_undo_contexts": 1, "removed_action_locks": 0, "killed_op": self.inflight_marker}
            self.inflight_marker = None
        out: dict[str, Any]
        try:
            handler = getattr(self, f"_op_{op}", None)
            if handler is None:
                raise OpError("unknown op %r" % op)
            out = handler(args)
            out.update(extra)
            out["lock_wait_ms"] = 0.0
        except OpError as e:
            out = {"ok": False, "error": str(e), "cells_changed": []}
            out.update(e.extra)
            out.update(extra)
        except KeyError as e:
            out = {"ok": False, "error": "bad_argument: %s missing argument(s): %s" % (op, e.args[0]), "cells_changed": []}
        if mutating:
            out["state_after"] = self.wb.graded_state((req.get("args") or {}).get("graded"))
        if mutating or op == "show_sheet":
            self._bump()
        out.setdefault("ok", True)
        out["op"] = op
        out["ms"] = round(self._latency_for(op) * 1000.0, 2)
        return out

    # mutating and view ops delegate to the workbook
    def _op_write_range(self, a: dict) -> dict:
        return self.wb.op_write_range(a)

    def _op_fill_down(self, a: dict) -> dict:
        return self.wb.op_fill_down(a)

    def _op_sort_range(self, a: dict) -> dict:
        return self.wb.op_sort_range(a)

    def _op_add_sheet(self, a: dict) -> dict:
        return self.wb.op_add_sheet(a)

    def _op_rename_sheet(self, a: dict) -> dict:
        return self.wb.op_rename_sheet(a)

    def _op_show_sheet(self, a: dict) -> dict:
        return self.wb.op_show_sheet(a)

    def _op_save_workbook(self, a: dict) -> dict:
        data = self._save()
        return {
            "summary": "Saved Orders.xlsx in place as Excel 2007-365 xlsx.",
            "cells_changed": [],
            "path": self.file_path,
            "filter": "Calc MS Excel 2007 XML",
            "method": "store()",
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "modified_after": False,
        }

    def _save(self) -> bytes:
        data = self.wb.to_xlsx()
        self.disk[self.file_path] = data
        self.wb.modified = False
        self.saves.append(hashlib.sha256(data).hexdigest())
        return data

    # read and admin ops
    def _visible(self) -> tuple[int, int, int, int]:
        lay = self.lay
        n_cols = (lay.grid_right - lay.col_x0) // lay.col_w
        n_rows = (lay.grid_bottom - self._grid_y0()) // lay.row_h
        return 0, self.top_row, n_cols - 1, self.top_row + n_rows - 1

    def _grid_y0(self) -> int:
        return self.lay.grid_y0 + (self.lay.infobar_shift if self.infobar_primed else 0)

    def _col_edges(self, c: int) -> tuple[int, int]:
        x0 = self.lay.col_x0 + c * self.lay.col_w
        return x0, x0 + self.lay.col_w

    def _row_edges(self, r: int) -> tuple[int, int]:
        y0 = self._grid_y0() + (r - self.top_row) * self.lay.row_h
        return y0, y0 + self.lay.row_h

    def _op_read_cells(self, a: dict) -> dict:
        what = str(a.get("what", "display")).lower()
        if what not in ("display", "formula"):
            raise OpError("bad_argument: what must be 'display' or 'formula'")
        sheet_name, sh, c0, r0, c1, r1 = self.wb.resolve(a.get("sheet"), a["range"])
        if sheet_name != self.wb.active:
            raise OpError("not_visible: sheet %s is not the visible sheet (visible: %s)" % (sheet_name, self.wb.active), not_visible=True)
        vc0, vr0, vc1, vr1 = self._visible()
        cols = list(range(max(c0, vc0), min(c1, vc1) + 1))
        rows = list(range(max(r0, vr0), min(r1, vr1) + 1))
        if not cols or not rows:
            raise OpError("not_visible: %s is off screen or hidden" % a["range"], not_visible=True)
        if len(cols) * len(rows) > MAX_READ_CELLS:
            raise OpError("too_large: %d visible cells (max %d)" % (len(cols) * len(rows), MAX_READ_CELLS))
        lines = ["\t".join([""] + [idx2col(c) for c in cols])]
        for r in rows:
            vals = []
            for c in cols:
                v = display(self.wb.value(sheet_name, c, r)) if what == "display" else self.wb.formula_text(sheet_name, c, r)
                vals.append(v.replace("\t", " ").replace("\n", " "))
            lines.append("\t".join([str(r + 1)] + vals))
        clipped = (cols, rows) != (list(range(c0, c1 + 1)), list(range(r0, r1 + 1)))
        part = a1_range(cols[0], rows[0], cols[-1], rows[-1])
        return {
            "summary": "Read %d visible cell(s) of %s!%s (%s)%s." % (len(cols) * len(rows), qsheet(sheet_name), a1_range(c0, r0, c1, r1), part, ", clipped to what is on screen and not hidden" if clipped else ""),
            "cells_changed": [],
            "tsv": "\n".join(lines),
            "visible_part": "%s!%s" % (qsheet(sheet_name), part),
            "cols": [idx2col(c) for c in cols],
            "rows": [r + 1 for r in rows],
            "clipped": clipped,
        }

    def _cell_at(self, x: int, y: int) -> Optional[str]:
        lay = self.lay
        vc0, vr0, vc1, vr1 = self._visible()
        if not (lay.col_x0 <= x < lay.col_x0 + (vc1 + 1) * lay.col_w):
            return None
        gy0 = self._grid_y0()
        if not (gy0 <= y < gy0 + (vr1 - vr0 + 1) * lay.row_h):
            return None
        c = (x - lay.col_x0) // lay.col_w
        r = vr0 + (y - gy0) // lay.row_h
        return a1(int(c), int(r))

    def _op_get_view(self, a: dict) -> dict:
        vc0, vr0, vc1, vr1 = self._visible()
        view = {
            "sheet": self.wb.active,
            "sheets": self.wb.names(),
            "visible_range": a1_range(vc0, vr0, vc1, vr1),
            "active_cell": "A1",
            "selection": "%s!A1" % qsheet(self.wb.active),
            "edit_mode": False,
            "dialog": None,
            "pointer_xy": None,
            "pointer_cell": None,
            "zoom": 100,
            "frozen_or_split": False,
            "modified": self.wb.modified,
            "title": "Orders.xlsx",
        }
        if a.get("pointer", True):
            view["pointer_xy"] = list(self.pointer)
            view["pointer_cell"] = self._cell_at(*self.pointer)
        s = "Sheet %s, visible %s, active cell %s, selection %s." % (view["sheet"], view["visible_range"], view["active_cell"], view["selection"])
        return {"summary": s, "cells_changed": [], "view": view}

    def _op_cell_to_screen(self, a: dict) -> dict:
        if "range" not in a:
            if "cell" in a:
                a["range"] = a["cell"]
            elif "from" in a and "to" in a:
                a["range"] = "%s:%s" % (a["from"], a["to"])
            else:
                raise OpError("bad_argument: cell_to_screen needs 'range' (or 'cell', or 'from' and 'to')")
        sheet_name, sh, c0, r0, c1, r1 = self.wb.resolve(a.get("sheet"), a["range"])
        fx, fy = float(a.get("aim_x", 0.5)), float(a.get("aim_y", 0.25))
        if sheet_name != self.wb.active:
            return {"summary": "not_visible: sheet %s is not the visible sheet." % sheet_name, "cells_changed": [], "visible": False, "reason": "sheet_not_active"}
        x0, _ = self._col_edges(c0)
        _, x1 = self._col_edges(c1)
        y0, _ = self._row_edges(r0)
        _, y1 = self._row_edges(r1)
        lay = self.lay
        gx0, gy0 = lay.col_x0, self._grid_y0()
        gx1, gy1 = lay.grid_right, lay.grid_bottom
        cx0, cy0, cx1, cy1 = max(x0, gx0), max(y0, gy0), min(x1, gx1), min(y1, gy1)
        out: dict[str, Any] = {"cells_changed": [], "rect": [x0, y0, x1 - x0, y1 - y0], "grid_area": [gx0, gy0, gx1 - gx0, gy1 - gy0], "zoom": 100, "method": "geometry"}
        if cx1 - cx0 < 1 or cy1 - cy0 < 1:
            out.update({"visible": False, "reason": "off_screen", "visible_rect": None, "fully_visible": False, "summary": "not_visible: %s!%s is off screen." % (qsheet(sheet_name), a1_range(c0, r0, c1, r1))})
            return out
        full = (cx0, cy0, cx1, cy1) == (x0, y0, x1, y1)
        out.update({
            "visible": True,
            "visible_rect": [cx0, cy0, cx1 - cx0, cy1 - cy0],
            "fully_visible": full,
            "center": [round((cx0 + cx1) / 2.0), round((cy0 + cy1) / 2.0)],
            "aim": [round(cx0 + fx * (cx1 - cx0)), round(cy0 + fy * (cy1 - cy0))],
            "aim_frac": [fx, fy],
        })
        if (c1 - c0 + 1) <= 60 and (r1 - r0 + 1) <= 120 and a.get("edges", True):
            out["cols"] = [[idx2col(c), *self._col_edges(c)] for c in range(c0, c1 + 1) if self._col_edges(c)[1] > gx0 and self._col_edges(c)[0] < gx1]
            out["rows"] = [[r + 1, *self._row_edges(r)] for r in range(r0, r1 + 1) if self._row_edges(r)[1] > gy0 and self._row_edges(r)[0] < gy1]
        out["summary"] = "%s!%s at screen %s%s." % (qsheet(sheet_name), a1_range(c0, r0, c1, r1), out["visible_rect"], "" if full else " (partly off screen)")
        return out

    _op_cell_span_to_screen = _op_cell_to_screen

    def _tabs(self) -> list[dict[str, Any]]:
        lay = self.lay
        return [{"name": n, "rect": [lay.tab_x0 + i * lay.tab_w, lay.tab_y, lay.tab_w, lay.tab_h]} for i, n in enumerate(self.wb.names())]

    def _op_ui_rect(self, a: dict) -> dict:
        name = str(a.get("name", ""))
        lay = self.lay
        if name == "grid":
            gy0 = self._grid_y0()
            rect = [lay.col_x0, gy0, lay.grid_right - lay.col_x0, lay.grid_bottom - gy0]
        elif name == "document":
            rect = [0, 96, SCREEN_W, 960]
        elif name == "formula_bar":
            rect = [0, 96, 1874, 34]
        elif name == "name_box":
            rect = [4, 98, 137, 26]
        elif name == "sheet_tabs":
            tabs = self._tabs()
            right = max(t["rect"][0] + t["rect"][2] for t in tabs) + 40
            full = [lay.tab_x0, lay.tab_y, 900, lay.tab_h]
            rect = [full[0], full[1], min(full[0] + full[2], right) - full[0], full[3]]
            return {"summary": "sheet tabs at %s (%d tabs)." % (rect, len(tabs)), "cells_changed": [], "name": name, "rect": rect, "full_rect": full, "tabs": tabs}
        else:
            raise OpError("bad_argument: unknown ui region %r; known: %s" % (name, ["sheet_tabs", "grid", "formula_bar", "name_box", "document"]))
        return {"summary": "%s at %s." % (name, rect), "cells_changed": [], "name": name, "rect": rect}

    def _op_state_snapshot(self, a: dict) -> dict:
        snap = self.wb.state_snapshot()
        n = sum(len(s["cells"]) for s in snap["sheets"])
        return {"summary": "%d sheet(s), %d non-empty cell(s)." % (len(snap["sheets"]), n), "cells_changed": [], "snapshot": snap}

    def _op_heal(self, a: dict) -> dict:
        rep = {"unlocked_controllers": 0, "left_undo_contexts": 0, "removed_action_locks": 0, "killed_op": None}
        return {"summary": "Healed: 0 fix(es) (nothing to fix).", "cells_changed": [], "heal": rep}

    def _op_ping(self, a: dict) -> dict:
        return {
            "summary": "Connected to %s; document Orders.xlsx; sheets %s." % (LO_VERSION, self.wb.names()),
            "cells_changed": [],
            "lo_version": LO_VERSION,
            "title": "Orders.xlsx",
            "url": "file://" + self.file_path,
            "sheets": self.wb.names(),
            "python": "3.13.16",
            "calc_ops": self.version,
            "controllers_locked": False,
            "action_locked": False,
            "inflight_marker": self.inflight_marker,
            "lock_path": "/tmp/calcworld_calc_ops.lock",
        }

    # ------------------------------------------------------------------ /execute
    def _execute(self, argv: list) -> FakeResponse:
        argv = [str(a) for a in argv]
        if argv[:2] != ["timeout", "-k"] or len(argv) < 5:
            return FakeResponse(200, json_body={"status": "success", "output": "", "error": "unprefixed argv", "returncode": 2})
        cmd = argv[4:]
        self._note("execute", " ".join(cmd[:3])[:80])
        prog = cmd[0]
        if prog.endswith("python3") or prog == "python":
            if len(cmd) >= 3 and cmd[1] == "-c":
                return self._python_c(cmd[2])
            if len(cmd) >= 2 and cmd[1].endswith("notify.py"):
                return self._notify(cmd[2:])
            if len(cmd) >= 2 and cmd[1].endswith("calc_ops.py"):
                self._wait(self.lat.execute)
                with self._lock:
                    out = self._calc_op(json.loads(cmd[2]).get("op"), json.loads(cmd[2]))
                line = json.dumps(out, ensure_ascii=True)
                return FakeResponse(200, json_body={"status": "success", "output": line + "\n", "error": "", "returncode": 0 if out.get("ok") else 1})
        if prog == "xdotool":
            return self._xdotool(cmd[1:])
        if prog == "wmctrl" and cmd[1:] == ["-l"]:
            self._wait(self.lat.execute)
            line = f"0x04400004  0 osworld {self.title}\n0x01200003  0 osworld Desktop\n"
            return FakeResponse(200, json_body={"status": "success", "output": line, "error": "", "returncode": 0})
        if prog == "true":
            self._wait(self.lat.execute)
            return FakeResponse(200, json_body={"status": "success", "output": "", "error": "", "returncode": 0})
        if prog == "test" and cmd[1:] == ["-e", _MARKER_PATH]:
            self._wait(self.lat.execute)
            rc = 0 if _MARKER_PATH in self.disk else 1
            return FakeResponse(200, json_body={"status": "success", "output": "", "error": "", "returncode": rc})
        if prog.rsplit("/", 1)[-1] in ("bash", "sh") and len(cmd) >= 3 and _MARKER_PATH in cmd[2]:
            self._wait(self.lat.execute)
            with self._lock:
                self.disk[_MARKER_PATH] = b"marker"
            return FakeResponse(200, json_body={"status": "success", "output": "", "error": "", "returncode": 0})
        self._wait(self.lat.execute)
        return FakeResponse(200, json_body={"status": "success", "output": "", "error": f"{prog}: command not found", "returncode": 127})

    def _ok(self, out: str = "") -> FakeResponse:
        return FakeResponse(200, json_body={"status": "success", "output": out, "error": "", "returncode": 0})

    def _python_c(self, code: str) -> FakeResponse:
        m = _MOVE_RE.search(code)
        if m:
            x, y, d = int(m.group("x")), int(m.group("y")), float(m.group("d"))
            self._wait(self.lat.execute + d)
            self._move(x, y)
            return self._ok()
        m = _SCROLL_RE.search(code)
        if m:
            self._wait(self.lat.execute)
            self._scroll(-int(m.group("n")))
            return self._ok()
        if 'hotkey("ctrl", "s")' in code or "hotkey('ctrl', 's')" in code:
            self._wait(self.lat.execute)
            with self._lock:
                # Ctrl+S saves only a modified document (Save is disabled otherwise)
                if self.wb is not None and self.wb.modified:
                    self._save()
                    self._bump()
            return self._ok()
        self._wait(self.lat.execute)
        return FakeResponse(200, json_body={"status": "success", "output": "", "error": "unsupported python -c", "returncode": 1})

    def _xdotool(self, args: list[str]) -> FakeResponse:
        i = 0
        total = self.lat.execute
        moves: list[tuple[int, int]] = []
        scroll = 0
        while i < len(args):
            if args[i] == "mousemove":
                j = i + 1
                if j < len(args) and args[j] == "--sync":
                    j += 1
                moves.append((int(args[j]), int(args[j + 1])))
                i = j + 2
            elif args[i] == "sleep":
                total += float(args[i + 1])
                i += 2
            elif args[i] == "click":
                rep = int(args[args.index("--repeat") + 1]) if "--repeat" in args else 1
                button = args[-1]
                scroll += rep if button == "5" else -rep if button == "4" else 0
                i = len(args)
            else:
                i += 1
        self._wait(total)
        if moves:
            self._move(*moves[-1])
        if scroll:
            self._scroll(scroll)
        return self._ok()

    def _move(self, x: int, y: int) -> None:
        with self._lock:
            self.pointer = (max(0, min(SCREEN_W - 1, x)), max(0, min(SCREEN_H - 1, y)))
            self.pointer_moves.append(self.pointer)
            self.pointer_move_times.append(float(self.clock.now()))
            self._bump()

    def _scroll(self, rows: int) -> None:
        with self._lock:
            self.top_row = max(0, self.top_row + rows)
            self._bump()

    def _notify(self, args: list[str]) -> FakeResponse:
        self._wait(self.lat.execute)
        cmd = args[0] if args else ""

        def opt(name: str, default: Optional[str] = None) -> Optional[str]:
            return args[args.index(name) + 1] if name in args else default

        backend = opt("--backend", "gdbus")
        with self._lock:
            if backend == "gdbus":
                if cmd == "show":
                    nid = self._next_notif_id
                    self._next_notif_id += 1
                    self.banner = {"id": nid, "title": opt("--title", ""), "body": opt("--body", "")}
                    self.notify_shows.append({**self.banner, "t": float(self.clock.now())})
                    self._bump()
                    out = {"ok": True, "id": nid, "argv": ["gdbus", "call"], "bus": opt("--bus"), "display": opt("--display")}
                elif cmd == "close":
                    nid = int(opt("--id", "0") or 0)
                    if self.banner is not None and self.banner["id"] == nid:
                        self.banner = None
                        self._bump()
                    out = {"ok": True, "id": nid, "argv": ["gdbus", "call"]}
                elif cmd == "check":
                    out = {"ok": True, "server": "('calcworld-fake', 'calcworld', '1', '1.2')", "capabilities": "(['body', 'persistence'],)", "persistence": True, "bus": opt("--bus"), "display": opt("--display")}
                else:
                    out = {"ok": True, "note": "prime is a no-op for gdbus"}
            else:
                if cmd == "prime":
                    self.infobar_primed = True
                    self.infobar = INFOBAR_NEUTRAL
                    self._bump()
                    out = {"ok": True, "id": INFOBAR_ID, "appended": True}
                elif cmd == "show":
                    self.infobar = (opt("--title", ""), opt("--body", ""))
                    self.notify_shows.append({"id": INFOBAR_ID, "title": self.infobar[0], "body": self.infobar[1], "t": float(self.clock.now())})
                    self._bump()
                    out = {"ok": True, "id": INFOBAR_ID, "updated": True}
                elif cmd == "close":
                    self.infobar = INFOBAR_NEUTRAL
                    self._bump()
                    out = {"ok": True, "id": INFOBAR_ID, "updated": True}
                else:
                    out = {"ok": True, "note": "infobar backend needs only the UNO socket"}
        out.update({"backend": backend, "cmd": cmd, "ms": round(self.lat.execute * 1000, 1)})
        line = json.dumps(out, ensure_ascii=True)
        return FakeResponse(200, json_body={"status": "success", "output": line + "\n", "error": "", "returncode": 0 if out.get("ok") else 1})

    # ------------------------------------------------------------------ screen
    def _screenshot(self) -> FakeResponse:
        with self._lock:
            png, sha = self._render()
        self._wait(self.lat.screenshot)
        self._note("screenshot", sha[:12])
        return FakeResponse(200, content=png)

    def facts_for_rgb(self, rgb_sha256: str) -> Optional[ScreenFacts]:
        with self._lock:
            return self._facts.get(rgb_sha256)

    def current_facts(self) -> ScreenFacts:
        with self._lock:
            _, sha = self._render()
            return self._facts[sha]

    def _render(self) -> tuple[bytes, str]:
        cached = self._render_cache.get(self._version)
        if cached is not None:
            return cached
        img, facts = self._draw()
        sha = hashlib.sha256(img.tobytes()).hexdigest()
        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=1)
        png = buf.getvalue()
        self._render_cache = {self._version: (png, sha)}
        self._facts[sha] = ScreenFacts(rgb_sha256=sha, **facts)
        return png, sha

    def _draw(self) -> tuple[Image.Image, dict[str, Any]]:
        assert self.wb is not None
        lay = self.lay
        img = Image.new("RGB", (SCREEN_W, SCREEN_H), (246, 246, 246))
        d = ImageDraw.Draw(img)
        # title bar, menus and toolbar, formula bar
        d.rectangle([0, 0, SCREEN_W, 30], fill=(48, 48, 52))
        d.text((12, 8), self.title, fill=(235, 235, 235), font=self._font)
        d.rectangle([0, 30, SCREEN_W, 96], fill=(232, 232, 236))
        for i, label in enumerate(("File", "Edit", "View", "Insert", "Format", "Styles", "Sheet", "Data", "Tools", "Window", "Help")):
            d.text((14 + 62 * i, 38), label, fill=(30, 30, 30), font=self._font)
        d.rectangle([0, 96, SCREEN_W, 130], fill=(250, 250, 250), outline=(200, 200, 200))
        d.rectangle([4, 98, 141, 124], fill=(255, 255, 255), outline=(170, 170, 170))
        d.text((10, 104), "A1", fill=(0, 0, 0), font=self._font)
        gy0 = self._grid_y0()
        if self.infobar_primed and self.infobar is not None:
            bx, by, bw, bh = lay.infobar_band
            d.rectangle([bx, by, bx + bw - 1, by + bh - 1], fill=(222, 236, 255))
            d.text((bx + 40, by + 12), f"{self.infobar[0]}: {self.infobar[1]}".strip(": "), fill=(20, 40, 90), font=self._font)
        # grid
        vc0, vr0, vc1, vr1 = self._visible()
        d.rectangle([0, gy0 - lay.header_h, SCREEN_W, lay.grid_bottom], fill=(255, 255, 255))
        d.rectangle([0, gy0 - lay.header_h, SCREEN_W, gy0 - 1], fill=(236, 236, 236))
        d.rectangle([0, gy0, lay.col_x0 - 1, lay.grid_bottom], fill=(236, 236, 236))
        sheet = self.wb.active
        visible: dict[str, str] = {}
        for c in range(vc0, vc1 + 1):
            x0, x1 = self._col_edges(c)
            d.line([x0, gy0 - lay.header_h, x0, lay.grid_bottom], fill=(212, 212, 212))
            d.text((x0 + lay.col_w // 2 - 4, gy0 - lay.header_h + 3), idx2col(c), fill=(60, 60, 60), font=self._font)
        for r in range(vr0, vr1 + 1):
            y0, y1 = self._row_edges(r)
            d.line([0, y1, lay.grid_right, y1], fill=(212, 212, 212))
            d.text((6, y0 + 3), str(r + 1), fill=(60, 60, 60), font=self._font)
            for c in range(vc0, min(vc1, 30) + 1):
                v = self.wb.value(sheet, c, r)
                text = display(v)
                if not text:
                    continue
                x0, x1 = self._col_edges(c)
                visible[a1(c, r)] = text
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    tw = d.textlength(text, font=self._font)
                    d.text((x1 - 4 - tw, y0 + 3), text, fill=(0, 0, 0), font=self._font)
                else:
                    d.text((x0 + 4, y0 + 3), text[:14], fill=(0, 0, 0), font=self._font)
        # active cell A1 outline (only while row 1 and column A are on screen)
        if vr0 == 0:
            ax0, ax1 = self._col_edges(0)
            ay0, ay1 = self._row_edges(0)
            d.rectangle([ax0, ay0, ax1, ay1], outline=(30, 90, 200), width=2)
        # sheet tabs and status bar
        d.rectangle([0, lay.tab_y - 2, SCREEN_W, SCREEN_H], fill=(236, 236, 236))
        for t in self._tabs():
            x, y, w, h = t["rect"]
            active = t["name"] == sheet
            d.rectangle([x, y, x + w - 2, y + h], fill=(255, 255, 255) if active else (220, 220, 220), outline=(160, 160, 160))
            d.text((x + 8, y + 4), t["name"], fill=(0, 0, 0), font=self._font_bold if active else self._font)
        d.text((10, SCREEN_H - 18), f"Sheet {self.wb.names().index(sheet) + 1} of {len(self.wb.names())}", fill=(60, 60, 60), font=self._font)
        # the GNOME banner (gdbus backend), inside the measured mask
        banner = None
        if self.banner is not None:
            bx, by, bw, bh = self.banner_rect
            d.rounded_rectangle([bx, by, bx + bw - 1, by + bh - 1], radius=10, fill=(36, 36, 40), outline=(90, 90, 96))
            d.text((bx + 16, by + 14), str(self.banner["title"]), fill=(255, 255, 255), font=self._font_bold)
            d.text((bx + 16, by + 44), str(self.banner["body"])[:80], fill=(220, 220, 220), font=self._font)
            banner = (str(self.banner["title"]), str(self.banner["body"]))
        # the cursor sprite, pasted top-left at the pointer (no hotspot correction, README_VM Section 3)
        px, py = self.pointer
        sw, sh_ = CURSOR_SPRITE_WH
        arrow = [(px, py), (px, py + 19), (px + 5, py + 14), (px + 9, py + 22), (px + 12, py + 21), (px + 8, py + 13), (px + 15, py + 13)]
        d.polygon(arrow, fill=(0, 0, 0), outline=(255, 255, 255))
        d.line([(px, py), (px, py + 19)], fill=(255, 255, 255))
        infobar = self.infobar if (self.infobar_primed and self.infobar != INFOBAR_NEUTRAL) else None
        facts = {
            "pointer_xy": tuple(self.pointer),
            "active_sheet": sheet,
            "top_row": self.top_row,
            "banner": banner,
            "infobar": infobar,
            "cell_under_pointer": self._cell_at(px, py),
            "visible_values": visible,
        }
        return img, facts

    # ------------------------------------------------------------------ inspection for tests
    def saved_workbook(self) -> Workbook:
        return Workbook.from_xlsx(self.disk[self.file_path])

    def cell_text(self, ref: str) -> str:
        sheet, c0, r0, _, _ = parse_range(ref)
        return display(self.wb.value(self.wb.canonical(sheet) or self.wb.active, c0, r0))
