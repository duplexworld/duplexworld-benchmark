# accessibility-tree read-out for ComputerUseWorld S3 and S4: fetch the VM's /accessibility XML, filter and linearize it the OSWorld way, cap it, and push it only when it changed
"""Screen text read-out from the VM's accessibility tree (ComputerUseWorld setups S3 and S4).

Plain version: the VM can describe what is on screen as a list of named items (buttons, menus,
spreadsheet cells, paragraphs, pop-ups). This module asks the VM for that list, keeps only what is
visible, writes it as one short table of text, and hands it to the adapter whenever it changed.

Provenance. The filter and the linearized table are adapted from OSWorld (xlang-ai/OSWorld,
Apache License 2.0, copy at ``third_party/OSWorld``, commit b138d34):

- ``judge_node`` and ``filter_nodes``: ``mm_agents/accessibility_tree_wrap/heuristic_retrieve.py``
 lines 38 to 102 (Ubuntu branch only).
- ``linearize``: ``mm_agents/agent.py`` lines 71 to 125, ``linearize_accessibility_tree``
 (Ubuntu branch only; OSWorld's first five tab separated columns, see change 6).
- ``cap_text``: ``mm_agents/agent.py`` lines 228 to 234, ``trim_accessibility_tree`` (same
 ``[...]`` marker; see the changes for the unit).

tau2 never imports OSWorld: the logic is copied here. Changes from OSWorld, each also logged in
the design notes:

1. ``eval`` of the ``"(x, y)"`` coordinate strings is replaced by a strict integer-pair parser.
2. Front window only (addition). AT-SPI marks a window "showing" even when another maximized window
 covers it, so OSWorld's tree lists every cell of a spreadsheet hidden behind a Writer window.
 Nodes of other top-level frames (and of the desktop) whose box lies fully inside the active
 window's box are dropped. Shell items (top bar, dock, notification banners) are always kept.
3. Empty spreadsheet cells are dropped (addition). OSWorld keeps a line for every visible cell,
 empty or not (its name is the cell address); on a maximized Calc window that is about 750 lines
 of which about 70 percent are empty, which would fill any reasonable cap before the data.
4. Top-level applications are put in a fixed order (by name). The OSWorld server builds them in a
 thread pool and returns them in completion order, so two fetches of an unchanged screen could
 differ only in order and look like a change.
5. The cap counts characters, not GPT-4 tokens (deterministic, no tokenizer download), and cuts at
 a line boundary. The cap value and why: ``DEFAULT_MAX_CHARS`` below.
6. The ``position`` and ``size`` columns are dropped (integrator decision, review round 1 item 26):
 the agent cannot click, digits cost about one Gemini token each, and the two columns were about
 half of every read-out. OSWorld's row is ``tag, name, text, class, description, position,
 size``; ours is its first five columns. Boxes are still read for the filter and change 2.
7. Sheet tabs are kept and toolbars go last (addition, ComputerUseWorld S4 record SW_S4_w1_1). OSWorld's
 role list has the Windows ``tabelement`` but not AT-SPI's ``page-tab``, so the Calc sheet tab
 ("Orders") never reached the read-out, while every sighted user sees it. ``page-tab`` nodes pass
 the same visibility and box tests as any other role (``EXTRA_ROLES``). Within an application,
 nodes inside a ``tool-bar`` come after all others, so the cap cuts toolbar buttons before the
 tab bar or the status bar.

Known OSWorld behaviour kept as is: the ``class`` and ``description`` columns read the Windows
attribute namespace even on Ubuntu (``attributes_ns_ubuntu`` in ``agent.py`` points at
``windows.example.org``), so they are always empty here, exactly as in OSWorld's own Ubuntu runs.
A notification's sender label has no ``enabled`` state, so only its body line passes the filter.
"""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator, Optional

__all__ = [
    "HEADER",
    "DEFAULT_MAX_CHARS",
    "DEFAULT_MIN_FETCH_INTERVAL_S",
    "DEFAULT_MIN_PUSH_INTERVAL_S",
    "DEFAULT_FETCH_TIMEOUT_S",
    "PUSH_POLICIES",
    "DEFAULT_PUSH_POLICY",
    "EXTRA_ROLES",
    "OSWORLD_COLUMNS_LINE",
    "TRUNCATION_MARKER",
    "FetchResult",
    "ReadOut",
    "judge_node",
    "filter_nodes",
    "linearize",
    "cap_text",
    "signature_of",
    "parse_xml_chunked",
    "build_readout",
    "fetch_accessibility_xml",
    "gzip_xml",
    "merge_notifications",
    "A11yFeed",
]

# OSWorld server namespaces on Ubuntu (desktop_env/server/main.py _accessibility_ns_map["ubuntu"])
NS_STATE = "https://accessibility.ubuntu.example.org/ns/state"
NS_COMPONENT = "https://accessibility.ubuntu.example.org/ns/component"
NS_VALUE = "https://accessibility.ubuntu.example.org/ns/value"
# OSWorld agent.py reads class and description here even on Ubuntu (kept: the columns stay empty)
NS_ATTRIBUTES_AS_OSWORLD_READS = (
    "https://accessibility.windows.example.org/ns/attributes"
)
NS_CLASS_WINDOWS = "https://accessibility.windows.example.org/ns/class"

_ST = "{%s}" % NS_STATE
_CP = "{%s}" % NS_COMPONENT

# The neutral first line of every pushed text (ComputerUseWorld brief: no coaching, just a label).
HEADER = "[Screen text read-out]"
TRUNCATION_MARKER = "[...]"
# OSWorld's header line minus its last two columns (change 6)
COLUMNS_LINE = "tag\tname\ttext\tclass\tdescription"
OSWORLD_COLUMNS_LINE = (
    "tag\tname\ttext\tclass\tdescription\tposition (top-left x&y)\tsize (w&h)"
)

# Cap: 12,000 characters. OSWorld's own cap is 10,000 GPT-4 tokens, sized for one stateless step; a
# Live session keeps every push in its context and bills it again on every later turn. Without the
# position and size columns (change 6) a maximized Calc window of the w1 sheet with all 9 columns
# filled (A to I: the 6 given ones plus Revenue, Discount, Big Order), 40 visible rows, is about
# 8,900 characters, so every visible cell fits with room for the toolbars; Writer in front is
# about 2,900. Lines come in screen-tree order (top bar and dock, menus, the sheet's cells, then
# toolbars and the status bar), so a larger screen loses the status bar first. Measured numbers:
# the design notes.
DEFAULT_MAX_CHARS = 12_000
# the project's rule: pushed on change, at most once a second. Fetches start at most once a second too;
# in practice one fetch takes 4 to 7 s on this VM (measured), which is the real limit.
DEFAULT_MIN_FETCH_INTERVAL_S = 1.0
DEFAULT_MIN_PUSH_INTERVAL_S = 1.0
DEFAULT_FETCH_TIMEOUT_S = 30.0
# When the adapter sends: per_user_turn (default, integrator decision, review round 1 item 26) sends
# only while the user is speaking (server voiceActivity), because a pushed text reaches the model
# with the user's next spoken turn anyway: the newest read-out if
# it changed since the last one sent, preceded by any read-out captured since then that showed a
# notification the newest one does not (so a pop-up that closed before she spoke stays observable).
# on_change sends every changed read-out at once (the project's first rule; stacked pushes cost tokens).
PUSH_POLICIES = ("per_user_turn", "on_change")
DEFAULT_PUSH_POLICY = "per_user_turn"
# Apps whose notification banners count as a pop-up (role "notification" in the tree).
_NOTIFICATION_ROLE = "notification"

# Roles OSWorld keeps (heuristic_retrieve.judge_node), verbatim, Windows names included.
_KEEP_SUFFIXES = (
    "item",
    "button",
    "heading",
    "label",
    "scrollbar",
    "searchbox",
    "textbox",
    "link",
    "tabelement",
    "textfield",
    "textarea",
    "menu",
)
_KEEP_TAGS = frozenset(
    {
        "alert",
        "canvas",
        "check-box",
        "combo-box",
        "entry",
        "icon",
        "image",
        "paragraph",
        "scroll-bar",
        "section",
        "slider",
        "static",
        "table-cell",
        "terminal",
        "text",
        "netuiribbontab",
        "start",
        "trayclockwclass",
        "traydummysearchcontrol",
        "uiimage",
        "uiproperty",
        "uiribboncommandbar",
    }
)
# Applications whose windows float above every other window (top bar, dock, notification banners).
_SHELL_APPS = frozenset({"gnome-shell"})
# Top-level roles that a front window can cover (normal windows and the desktop).
_OCCLUDABLE_TOPLEVEL_ROLES = frozenset({"frame"})
# Top-level roles that can be the front window.
_FRONT_ROLES = frozenset({"frame", "dialog", "alert", "file-chooser"})

# Change 7: roles kept on top of OSWorld's list (same visibility, usability and box tests).
EXTRA_ROLES: tuple[str, ...] = ("page-tab",)
# Change 7: nodes under this role are listed last within their application.
_TOOLBAR_ROLE = "tool-bar"

_PAIR_RE = re.compile(r"^\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)$")


def _pair(text: Optional[str]) -> tuple[int, int]:
    """``"(x, y)"`` to ``(x, y)``; anything else is ``(-1, -1)`` (OSWorld's default; no eval)."""
    if not text:
        return (-1, -1)
    m = _PAIR_RE.match(text.strip())
    if not m:
        return (-1, -1)
    return (int(m.group(1)), int(m.group(2)))


def _box(node: ET.Element) -> Optional[tuple[int, int, int, int]]:
    """``(x, y, w, h)`` of a node, or None when it has no on-screen box."""
    x, y = _pair(node.get(_CP + "screencoord"))
    w, h = _pair(node.get(_CP + "size"))
    if x < 0 or y < 0 or w <= 0 or h <= 0:
        return None
    return (x, y, w, h)


def _inside(inner: tuple[int, int, int, int], outer: tuple[int, int, int, int]) -> bool:
    ix, iy, iw, ih = inner
    ox, oy, ow, oh = outer
    return ix >= ox and iy >= oy and ix + iw <= ox + ow and iy + ih <= oy + oh


# ============================================================================== OSWorld filter
def judge_node(
    node: ET.Element, check_image: bool = False, extra_roles: Iterable[str] = ()
) -> bool:
    """OSWorld ``judge_node`` (Ubuntu branch): keep a visible, usable, named node with a real box.

 ``extra_roles`` (change 7) are kept on top of OSWorld's role list; the default is OSWorld's own.
 """
    tag = node.tag
    keeps = (
        tag.startswith("document")
        or tag.endswith(_KEEP_SUFFIXES)
        or tag in _KEEP_TAGS
        or tag in extra_roles
    )
    keeps = (
        keeps
        and node.get(_ST + "showing", "false") == "true"
        and node.get(_ST + "visible", "false") == "true"
        and (
            node.get(_ST + "enabled", "false") == "true"
            or node.get(_ST + "editable", "false") == "true"
            or node.get(_ST + "expandable", "false") == "true"
            or node.get(_ST + "checkable", "false") == "true"
        )
        and (
            node.get("name", "") != ""
            or (node.text is not None and len(node.text) > 0)
            or (check_image and node.get("image", "false") == "true")
        )
    )
    if not keeps:
        return False
    x, y = _pair(node.get(_CP + "screencoord"))
    w, h = _pair(node.get(_CP + "size"))
    return x >= 0 and y >= 0 and w > 0 and h > 0


def filter_nodes(root: ET.Element, check_image: bool = False) -> list[ET.Element]:
    """OSWorld ``filter_nodes``: every node of ``root`` (document order) that ``judge_node`` keeps."""
    return [node for node in root.iter() if judge_node(node, check_image)]


# ============================================================================== our additions
@dataclass(frozen=True)
class _Front:
    title: Optional[str]
    app: Optional[str]
    box: Optional[tuple[int, int, int, int]]


def _canonical_order(root: ET.Element) -> None:
    """Change 4: order the top-level applications by name (stable), in place."""
    apps = list(root)
    apps_sorted = sorted(apps, key=lambda a: a.get("name", ""))
    if apps_sorted != apps:
        for a in apps:
            root.remove(a)
        root.extend(apps_sorted)


def _front_window(root: ET.Element) -> _Front:
    """The active top-level window of a non-shell application (the one in front), if any."""
    for app in root:
        if app.get("name", "") in _SHELL_APPS:
            continue
        for top in app:
            if top.tag in _FRONT_ROLES and top.get(_ST + "active", "false") == "true":
                return _Front(
                    top.get("name") or None, app.get("name") or None, _box(top)
                )
    return _Front(None, None, None)


def _visible_nodes(
    root: ET.Element,
    front: _Front,
    check_image: bool = False,
    extra_roles: Iterable[str] = EXTRA_ROLES,
) -> tuple[list[ET.Element], int, set[int]]:
    """OSWorld's filter, then change 2 (nodes covered by the front window are dropped).

 Returns the kept nodes in document order, how many filter-passing nodes were covered, and the
 ids of nodes that sit inside a shell notification banner.
 """
    covered = 0
    kept: list[ET.Element] = []
    in_notification: set[int] = set()
    extra = tuple(extra_roles)
    # the root itself (desktop-frame) never passes the filter; walk app by app to know the owner
    for app in root:
        is_shell = app.get("name", "") in _SHELL_APPS
        if is_shell:
            for banner in app.iter(_NOTIFICATION_ROLE):
                in_notification.update(id(d) for d in banner.iter())
        in_toolbar = {id(d) for tb in app.iter(_TOOLBAR_ROLE) for d in tb.iter()}
        app_kept: list[ET.Element] = []
        if judge_node(app, check_image, extra):
            app_kept.append(app)
        for top in app:
            occludable = (
                not is_shell
                and front.box is not None
                and top.tag in _OCCLUDABLE_TOPLEVEL_ROLES
                and top.get(_ST + "active", "false") != "true"
            )
            for node in top.iter():
                if not judge_node(node, check_image, extra):
                    continue
                if occludable:
                    b = _box(node)
                    if b is not None and _inside(b, front.box):  # type: ignore[arg-type]
                        covered += 1
                        continue
                app_kept.append(node)
        # change 7: toolbars last within the application (stable), so the cap cuts them first
        kept.extend(n for n in app_kept if id(n) not in in_toolbar)
        kept.extend(n for n in app_kept if id(n) in in_toolbar)
    return kept, covered, in_notification


# ============================================================================== OSWorld linearize
def _quoted(text: str) -> str:
    return text if '"' not in text else '"{:}"'.format(text.replace('"', '""'))


def _node_text(node: ET.Element) -> str:
    if node.text:
        return _quoted(node.text)
    if node.get("{%s}class" % NS_CLASS_WINDOWS, "").endswith(
        "EditWrapper"
    ) and node.get("{%s}value" % NS_VALUE):
        return _quoted(node.get("{%s}value" % NS_VALUE, ""))
    return '""'


def linearize(nodes: Iterable[ET.Element]) -> tuple[str, int]:
    """OSWorld ``linearize_accessibility_tree`` rows for ``nodes``, minus empty table cells (change 3)
 and minus the position and size columns (change 6).

 Returns the text (header line first) and the number of empty cells dropped.
 """
    lines = [COLUMNS_LINE]
    empty_cells = 0
    for node in nodes:
        text = _node_text(node)
        if node.tag == "table-cell" and text == '""':
            empty_cells += 1
            continue
        lines.append(
            "{:}\t{:}\t{:}\t{:}\t{:}".format(
                node.tag,
                node.get("name", ""),
                text,
                node.get("{%s}class" % NS_ATTRIBUTES_AS_OSWORLD_READS, ""),
                node.get("{%s}description" % NS_ATTRIBUTES_AS_OSWORLD_READS, ""),
            )
        )
    return "\n".join(lines), empty_cells


def cap_text(text: str, max_chars: int) -> tuple[str, bool]:
    """OSWorld ``trim_accessibility_tree`` by characters (change 5): cut at the last whole line that
 fits and end with ``[...]``. Returns ``(text, truncated)``; the result never exceeds ``max_chars``."""
    if max_chars <= len(TRUNCATION_MARKER) + 1:
        raise ValueError(f"max_chars must exceed {len(TRUNCATION_MARKER) + 1}")
    if len(text) <= max_chars:
        return text, False
    budget = max_chars - len(TRUNCATION_MARKER) - 1  # room for "\n[...]"
    cut = text.rfind("\n", 0, budget + 1)
    head = text[:cut] if cut > 0 else text[:budget]
    return head + "\n" + TRUNCATION_MARKER, True


def signature_of(body: str) -> str:
    """Change signature: sha256 of the capped body (what the model would read), 16 hex characters."""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


# ============================================================================== one read-out
@dataclass(frozen=True)
class FetchResult:
    """One ``/accessibility`` fetch: the XML (or None), its stamps and size, or the error."""

    xml: Optional[str]
    t_req: float
    t_resp: float
    http_status: Optional[int] = None
    body_bytes: int = 0
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.xml is not None and self.error is None

    @property
    def fetch_ms(self) -> float:
        return round((self.t_resp - self.t_req) * 1000.0, 1)


@dataclass(frozen=True)
class ReadOut:
    """A filtered, capped read-out ready to push. ``text`` is exactly what the model gets."""

    text: str
    body: str
    signature: str
    front_window: Optional[str]
    front_app: Optional[str]
    n_nodes: int
    n_lines: int
    n_covered: int
    n_empty_cells: int
    truncated: bool
    chars_uncapped: int
    t_req: Optional[float] = None
    t_resp: Optional[float] = None
    xml_bytes: int = 0
    fetch_ms: Optional[float] = None
    fetch_seq: Optional[int] = None
    xml: Optional[str] = field(default=None, repr=False, compare=False)
    # names (or texts) of the visible nodes inside a shell notification banner, in order
    notifications: tuple[str, ...] = ()
    # a merged read-out (take_turn_readout): the newest one it was built from
    base: Optional["ReadOut"] = field(default=None, repr=False, compare=False)

    @property
    def chars(self) -> int:
        return len(self.text)

    @property
    def has_notification(self) -> bool:
        return bool(self.notifications)

    def summary(self) -> dict[str, Any]:
        """JSON-safe fields for events and the index (no text)."""
        return {
            "signature": self.signature,
            "chars": self.chars,
            "bytes": len(self.text.encode("utf-8")),
            "lines": self.n_lines,
            "nodes": self.n_nodes,
            "covered_dropped": self.n_covered,
            "empty_cells_dropped": self.n_empty_cells,
            "truncated": self.truncated,
            "chars_uncapped": self.chars_uncapped,
            "front_window": self.front_window,
            "front_app": self.front_app,
            "fetch_seq": self.fetch_seq,
            "t_req": self.t_req,
            "t_resp": self.t_resp,
            "fetch_ms": self.fetch_ms,
            "xml_bytes": self.xml_bytes,
            "notifications": list(self.notifications),
        }


def parse_xml_chunked(
    xml: str, chunk_chars: int = 65536, pause: Callable[[float], None] = time.sleep
) -> ET.Element:
    """Parse in 64 KB pieces, yielding the GIL between them (a 1.5 MB tree is 30 ms in one C call,
 about 1.4 ms per piece), so the adapter's 200 ms tick loop never waits on this thread."""
    parser = ET.XMLParser()
    for k in range(0, len(xml), chunk_chars):
        parser.feed(xml[k : k + chunk_chars])
        pause(0)
    return parser.close()


def build_readout(
    xml: str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    header: str = HEADER,
    check_image: bool = False,
    fetch: Optional[FetchResult] = None,
    fetch_seq: Optional[int] = None,
    keep_xml: bool = False,
    extra_roles: Iterable[str] = EXTRA_ROLES,
) -> ReadOut:
    """Parse one ``/accessibility`` XML and build the read-out (filter, front window, linearize, cap).

 Raises:
 ET.ParseError: the XML does not parse.
 """
    root = parse_xml_chunked(xml)
    _canonical_order(root)
    front = _front_window(root)
    nodes, covered, in_notification = _visible_nodes(
        root, front, check_image, extra_roles
    )
    notifications: list[str] = []
    for node in nodes:
        if id(node) in in_notification:
            label = node.get("name") or (node.text or "")
            if label and label not in notifications:
                notifications.append(label)
    full, empty_cells = linearize(nodes)
    room = max_chars - len(header) - 1
    body, truncated = cap_text(full, room)
    return ReadOut(
        text=f"{header}\n{body}",
        body=body,
        signature=signature_of(body),
        front_window=front.title,
        front_app=front.app,
        n_nodes=len(nodes) - empty_cells,
        n_lines=body.count("\n") + 1,
        n_covered=covered,
        n_empty_cells=empty_cells,
        truncated=truncated,
        chars_uncapped=len(header) + 1 + len(full),
        t_req=None if fetch is None else fetch.t_req,
        t_resp=None if fetch is None else fetch.t_resp,
        xml_bytes=len(xml.encode("utf-8")),
        fetch_ms=None if fetch is None else fetch.fetch_ms,
        fetch_seq=fetch_seq,
        xml=xml if keep_xml else None,
        notifications=tuple(notifications),
    )


# ============================================================================== fetch
def fetch_accessibility_xml(
    base_url: str,
    *,
    session: Any = None,
    timeout_s: float = DEFAULT_FETCH_TIMEOUT_S,
    clock: Callable[[], float] = time.monotonic,
) -> FetchResult:
    """``GET <base_url>/accessibility`` (OSWorld server, ``{"AT": "<xml>"}``). Never raises.

 The same plain HTTP the VM client uses for ``/screenshot`` (``vm/client.py``): one request, an
 explicit timeout, no retry. ``session`` is a ``requests.Session`` owned by the calling thread.
 """
    import requests

    sess = session if session is not None else requests
    url = base_url.rstrip("/") + "/accessibility"
    t_req = clock()
    try:
        r = sess.get(url, timeout=timeout_s)
    except Exception as exc:  # transport errors are data here, never a raise
        return FetchResult(
            None, t_req, clock(), error=f"{type(exc).__name__}: {exc}"[:300]
        )
    t_resp = clock()
    raw = r.content or b""
    if r.status_code != 200:
        return FetchResult(
            None, t_req, t_resp, r.status_code, len(raw), f"HTTP {r.status_code}"
        )
    try:
        xml = json.loads(raw.decode("utf-8"))["AT"]
    except Exception as exc:
        return FetchResult(
            None,
            t_req,
            t_resp,
            r.status_code,
            len(raw),
            f"bad body: {type(exc).__name__}",
        )
    if not isinstance(xml, str) or not xml:
        return FetchResult(None, t_req, t_resp, r.status_code, len(raw), "empty tree")
    return FetchResult(xml, t_req, t_resp, r.status_code, len(raw))


# ============================================================================== background feed
class A11yFeed:
    """Fetch, build and hold the newest read-out on a daemon thread; never blocks the caller.

 The fetch thread starts a fetch at most every ``min_fetch_interval_s`` (one fetch at a time, so
 in practice back to back: 4 to 7 s each on this VM). Every fetch outcome is queued for
 ``drain_fetches()`` so the adapter can log it on its own loop.

 Two ways to take what to send, both at most once per ``min_push_interval_s``:

 - ``take_turn_batch(now)`` (policy per_user_turn): the read-outs captured since the last send
 that showed a notification the newest one does not show (newest per distinct notification
 set, oldest first), then the newest read-out if it differs from the last one in the batch (or
 from the last one sent). ``mark_batch_sent`` records it and clears the notification buffer.
 - ``take_new(now)`` (policy on_change): the newest read-out if it differs from the last one
 sent; ``mark_sent`` records it.

 Args:
 fetch: no-argument callable returning a ``FetchResult`` (normally ``from_vm`` builds it).
 clock: the episode clock's ``now`` (stamps of take and sent).
 max_chars, header, check_image: as ``build_readout``.
 keep_xml: keep the raw XML on each read-out (so the pushed one can be saved).
 """

    def __init__(
        self,
        fetch: Callable[[], FetchResult],
        clock: Callable[[], float],
        *,
        max_chars: int = DEFAULT_MAX_CHARS,
        header: str = HEADER,
        min_fetch_interval_s: float = DEFAULT_MIN_FETCH_INTERVAL_S,
        min_push_interval_s: float = DEFAULT_MIN_PUSH_INTERVAL_S,
        check_image: bool = False,
        keep_xml: bool = True,
        sleep: Callable[[float], None] = time.sleep,
        max_fetch_log: int = 512,
    ) -> None:
        if min_fetch_interval_s < 0 or min_push_interval_s < 0:
            raise ValueError("intervals must be >= 0")
        self._fetch = fetch
        self._clock = clock
        self.max_chars = int(max_chars)
        self.header = header
        self.min_fetch_interval_s = float(min_fetch_interval_s)
        self.min_push_interval_s = float(min_push_interval_s)
        self._check_image = check_image
        self._keep_xml = keep_xml
        self._sleep = sleep
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._latest: Optional[ReadOut] = None
        self._last_sent: Optional[ReadOut] = None
        self._t_last_sent: Optional[float] = None
        self._fetch_log: deque[dict[str, Any]] = deque(maxlen=max_fetch_log)
        # read-outs with a notification captured since the last send, newest per notification set
        self._pending_notes: dict[tuple[str, ...], ReadOut] = {}
        self._sent_signatures: set[str] = set()
        self.batch_latest: Optional[ReadOut] = None
        self._seq = 0
        self.fetches = 0
        self.fetch_errors = 0
        self.sent = 0

    @classmethod
    def from_vm(
        cls,
        vm: Any,
        clock: Callable[[], float],
        *,
        timeout_s: float = DEFAULT_FETCH_TIMEOUT_S,
        session_factory: Optional[Callable[[], Any]] = None,
        **kwargs: Any,
    ) -> "A11yFeed":
        """A feed over a ``VMClient`` with a ``base_url`` (bound at reset, read at every fetch)."""
        holder: dict[str, Any] = {}

        def _fetch() -> FetchResult:
            base = getattr(vm, "base_url", None)
            if not base:
                t = clock()
                return FetchResult(None, t, t, error="VM base_url not bound yet")
            if "s" not in holder:
                if session_factory is not None:
                    holder["s"] = session_factory()
                else:
                    import requests

                    holder["s"] = requests.Session()
            return fetch_accessibility_xml(
                base, session=holder["s"], timeout_s=timeout_s, clock=clock
            )

        return cls(_fetch, clock, **kwargs)

    # ------------------------------------------------------------------ lifecycle
    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the fetch thread (idempotent)."""
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="a11y-feed", daemon=True)
        self._thread.start()

    def stop(self, timeout_s: float = 2.0) -> None:
        """Ask the thread to stop; a fetch in flight finishes in the background (daemon thread)."""
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout_s)

    def _run(self) -> None:
        while not self._stop.is_set():
            t_start = time.monotonic()
            self.poll_once()
            wait = self.min_fetch_interval_s - (time.monotonic() - t_start)
            if wait > 0:
                self._stop.wait(wait)

    # ------------------------------------------------------------------ one fetch
    def poll_once(self) -> Optional[ReadOut]:
        """Fetch and build once (the thread's body; tests call it directly)."""
        res = self._fetch()
        with self._lock:
            self._seq += 1
            seq = self._seq
        self.fetches += 1
        row: dict[str, Any] = {
            "fetch_seq": seq,
            "t_req": res.t_req,
            "t_resp": res.t_resp,
            "fetch_ms": res.fetch_ms,
            "http_status": res.http_status,
            "response_bytes": res.body_bytes,
        }
        readout: Optional[ReadOut] = None
        if res.ok:
            try:
                readout = build_readout(
                    res.xml,  # type: ignore[arg-type]
                    max_chars=self.max_chars,
                    header=self.header,
                    check_image=self._check_image,
                    fetch=res,
                    fetch_seq=seq,
                    keep_xml=self._keep_xml,
                )
            except Exception as exc:  # a bad tree is logged, never raised
                row["error"] = f"build: {type(exc).__name__}: {exc}"[:300]
        else:
            row["error"] = res.error
        if readout is None:
            self.fetch_errors += 1
            row["ok"] = False
        else:
            row.update(
                ok=True,
                signature=readout.signature,
                chars=readout.chars,
                front_window=readout.front_window,
                truncated=readout.truncated,
            )
        with self._lock:
            if readout is not None:
                prev = self._latest
                row["changed_vs_previous_fetch"] = (
                    prev is None or prev.signature != readout.signature
                )
                row["same_as_last_sent"] = (
                    self._last_sent is not None
                    and self._last_sent.signature == readout.signature
                )
                row["notifications"] = list(readout.notifications)
                if readout.has_notification:
                    key = readout.notifications
                    self._pending_notes.pop(key, None)
                    self._pending_notes[key] = (
                        readout  # newest per set, insertion order kept
                    )
                self._latest = readout
            self._fetch_log.append(row)
        return readout

    # ------------------------------------------------------------------ consumer side (adapter loop)
    def take_new(self, now: float) -> Optional[ReadOut]:
        """The newest read-out if it differs from the last push and the push interval has passed.

 Non-blocking (one short lock). Does not mark anything: call ``mark_sent`` after the send.
 """
        with self._lock:
            latest = self._latest
            if latest is None:
                return None
            if (
                self._last_sent is not None
                and latest.signature == self._last_sent.signature
            ):
                return None
            if (
                self._t_last_sent is not None
                and now - self._t_last_sent < self.min_push_interval_s
            ):
                return None
            return latest

    def mark_sent(self, readout: ReadOut, t_sent: float) -> None:
        with self._lock:
            self._last_sent = readout
            self._t_last_sent = t_sent
            self._sent_signatures.add(readout.signature)
            self.sent += 1
            sent_seq = readout.fetch_seq or 0
            self._pending_notes = {
                k: v
                for k, v in self._pending_notes.items()
                if (v.fetch_seq or 0) > sent_seq
            }

    def take_turn_batch(self, now: float) -> list[ReadOut]:
        """What to send for this user turn (policy per_user_turn), oldest first; may be empty.

 Notification read-outs whose notification set the newest read-out also shows are left out
 (the newest one carries it), as are any already sent. Non-blocking; nothing is marked.
 """
        with self._lock:
            latest = self._latest
            if latest is None:
                return []
            if (
                self._t_last_sent is not None
                and now - self._t_last_sent < self.min_push_interval_s
            ):
                return []
            batch = [
                ro
                for key, ro in self._pending_notes.items()
                if key != latest.notifications
                and ro.signature not in self._sent_signatures
                and ro.signature != latest.signature
            ]
            batch.sort(key=lambda ro: ro.fetch_seq or 0)
            reference = batch[-1] if batch else self._last_sent
            if reference is None or latest.signature != reference.signature:
                batch.append(latest)
            self.batch_latest = latest  # which one was newest when this batch was taken
            return batch

    def take_turn_readout(self, now: float) -> Optional[ReadOut]:
        """At most one read-out for this user turn (fix after froze with two in one turn).

 The newest read-out if it changed; when a pop-up was captured since the last send and the
 newest one no longer shows it, its notification lines are merged into the newest one (one
 message). Non-blocking; nothing is marked: call ``mark_turn_sent`` after the send.
 """
        batch = self.take_turn_batch(now)
        if not batch:
            return None
        latest = self.batch_latest
        notes = [ro for ro in batch if ro is not latest and ro.has_notification]
        if latest is None or not notes:
            return latest
        return merge_notifications(latest, notes, self.max_chars, self.header)

    def mark_turn_sent(self, readout: ReadOut, t_sent: float) -> None:
        """Record the one read-out sent this turn (a merged one counts as its newest base)."""
        with self._lock:
            sent = readout.base or readout
            self._sent_signatures.update({readout.signature, sent.signature})
            self._last_sent = sent
            self._t_last_sent = t_sent
            self.sent += 1
            self._pending_notes = {
                k: v
                for k, v in self._pending_notes.items()
                if (v.fetch_seq or 0) > (sent.fetch_seq or 0)
            }

    def mark_batch_sent(self, batch: list[ReadOut], t_sent: float) -> None:
        """Record a sent batch: the last one is now "last sent"; the notification buffer is cleared."""
        if not batch:
            return
        with self._lock:
            for ro in batch:
                self._sent_signatures.add(ro.signature)
            self._last_sent = batch[-1]
            self._t_last_sent = t_sent
            self.sent += len(batch)
            newest = max(ro.fetch_seq or 0 for ro in batch)
            self._pending_notes = {
                k: v
                for k, v in self._pending_notes.items()
                if (v.fetch_seq or 0) > newest
            }

    def drain_fetches(self) -> list[dict[str, Any]]:
        """Fetch outcomes since the last drain, oldest first."""
        with self._lock:
            rows = list(self._fetch_log)
            self._fetch_log.clear()
        return rows

    @property
    def latest(self) -> Optional[ReadOut]:
        with self._lock:
            return self._latest

    @property
    def last_sent(self) -> Optional[ReadOut]:
        with self._lock:
            return self._last_sent

    def stats(self) -> dict[str, Any]:
        return {
            "fetches": self.fetches,
            "fetch_errors": self.fetch_errors,
            "sent": self.sent,
            "max_chars": self.max_chars,
            "min_fetch_interval_s": self.min_fetch_interval_s,
            "min_push_interval_s": self.min_push_interval_s,
        }


def merge_notifications(
    latest: ReadOut, notes: list[ReadOut], max_chars: int, header: str = HEADER
) -> ReadOut:
    """The newest read-out with the notification lines of earlier ones put after the column line.

 Used when a pop-up showed and closed between two user turns: one message carries both the
 current screen and the pop-up the user may not have seen. Re-capped like any read-out.
 """
    have = set(latest.body.split("\n"))
    extra: list[str] = []
    names: list[str] = list(latest.notifications)
    for ro in notes:
        for line in ro.body.split("\n"):
            if line not in have and any(n and n in line for n in ro.notifications):
                extra.append(line)
                have.add(line)
        names.extend(n for n in ro.notifications if n not in names)
    lines = latest.body.split("\n")
    head = lines[:1] if lines and lines[0] == COLUMNS_LINE else []
    body, truncated = cap_text(
        "\n".join(head + extra + lines[len(head) :]), max_chars - len(header) - 1
    )
    return dataclasses.replace(
        latest,
        text=f"{header}\n{body}",
        body=body,
        signature=signature_of(body),
        n_lines=body.count("\n") + 1,
        truncated=truncated or latest.truncated,
        notifications=tuple(names),
        base=latest,
    )


def gzip_xml(xml: str) -> bytes:
    """Raw XML, gzipped for the record (a 1.5 MB tree is about 100 KB)."""
    return gzip.compress(xml.encode("utf-8"), mtime=0)


def iter_lines(readout: ReadOut) -> Iterator[str]:
    """The body lines without the column header (for tests and the demo)."""
    lines = readout.body.split("\n")
    return iter(lines[1:] if lines and lines[0] == COLUMNS_LINE else lines)
