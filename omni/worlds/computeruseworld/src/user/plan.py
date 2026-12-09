# what a ComputerUseWorld scenario gives its user: point targets, windows, pop-ups, stage requests, user tools
"""The user's plan for one scenario, read from ``config/scenarios/<id>.yaml`` (and, for an email pop-up, the
scenario's mail seed). Nothing here calls the harness, a model or the VM.

In plain words: before the call starts, this reads the scenario and lists what the user can point at, which windows
the user can bring to the front, which pop-ups will appear and what triggers each one, and the three requests in
the user's own words (so the user's n-th request can be recognized when it is spoken).

- ``UserPlan.from_scenario(doc)``: the plan, with the scenario's asides (each perceptual addition's ``do`` text, never
 counted as a request) and the agent tools whose op is long-running (a background job the agent waits on).
- ``UserPlan.regions_to_resolve``: every screen region the harness must locate through ``<app>.locate``, with the
 exact op and arguments: the point targets (``pt:<name>``) from the start of the call, and for each email pop-up
 the new message's row and its folder's row (``mask:<popup>:row``, ``mask:<popup>:folder``) once it has arrived, and
 for each app pop-up the app's message bar (``mask:<popup>:bar``).
- ``user_tools(base_tools, plan)``: the user's tools for this scenario (``point_at`` with the scenario's targets,
 ``focus_window`` with its windows), from ``tools/audio_visual/user/tools.json``.
- ``check_user_parts(doc)``: problems in a scenario's pop-ups and point targets that the schema cannot see (the
 trigger tool is the scenario's, an email pop-up has its message in the mail seed, an app pop-up's bar can be
 masked,...), for validator.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = [
    "WORLD_ROOT",
    "PointTarget",
    "WindowChoice",
    "Trigger",
    "Popup",
    "StageInfo",
    "UserPlan",
    "PlanError",
    "user_tools",
    "check_user_parts",
    "harness_seed_parts",
    "aside_additions",
    "target_label",
    "LOCATE_ANCHOR_KEYS",
    "TOAST_BY_INFOBAR",
    "PERCEPTION_TOOLS",
    "TOAST_ANCHOR",
]

WORLD_ROOT = Path(__file__).resolve().parents[2]
TRIGGER_KINDS = ("after_tool_completed", "at_user_request", "after_stage_reported")
VIAS = ("notification", "email", "app")
# apps whose app-native pop-up is a LibreOffice infobar on the document (src/vm/notify.py infobar backend)
TOAST_BY_INFOBAR = frozenset({"calc", "writer", "impress"})
# agent tools the user never sees in the activity view (perception is not an action)
PERCEPTION_TOOLS = frozenset({"zoom", "look", "recall", "read_cells", "get_view"})
WORLD_ACTION_TOOLS = frozenset({"focus_window", "open_file", "cancel_pending"})
# the anchor keys each app's locate op takes (src/vm/app_ops/<module>.py, checked); a point
# target's anchor names at least one of them
LOCATE_ANCHOR_KEYS: dict[str, frozenset] = {
    "calc": frozenset({"cell", "range", "chart", "from", "infobar"}),
    "writer": frozenset({"text", "paragraph", "cell", "infobar"}),
    "impress": frozenset({"slide", "object", "infobar"}),
    "chrome": frozenset({"text", "label", "css", "find"}),
    "thunderbird": frozenset({"folder", "message", "compose", "window", "message_pane", "message_count"}),
    "vscode": frozenset({"line", "text", "explorer_item", "tab", "window"}),
    "code": frozenset({"line", "text", "explorer_item", "tab", "window"}),   # code.locate is vscode's locate
    "os": frozenset({"terminal_text", "file", "window"}),
    "shotcut": frozenset({"track", "clip", "timeline_clip", "time", "player", "player_frame_xy"}),
    "audacity": frozenset({"track", "time", "start", "end", "waveform_span"}),
    "gimp": frozenset({"x", "y", "box", "layer", "image"}),
    "vlc": frozenset({"time", "video", "video_point"}),
    "handbrake": frozenset({"window", "preview"}),
}
# a GNOME banner shows a long body cut short; above this many characters the whole text may not be on screen
BANNER_BODY_WARN_CHARS = 160
# the anchor that locates an app's own message bar (a LibreOffice infobar), so the user's frames can mask it
# office locate takes it since loop 2 (office_uno.locate_infobar); an app whose locate does not is refused
TOAST_ANCHOR = "infobar"


class PlanError(ValueError):
    """A scenario's user parts cannot be planned (a malformed pop-up, target or stage)."""


def target_label(name: str) -> str:
    """The words the user's ``point_at`` tool shows for a target: ``quantity_column`` -> ``quantity column``."""
    return " ".join(str(name).replace("_", " ").split())


@dataclass(frozen=True)
class PointTarget:
    """One ``point_targets`` entry: what the user can point at, located by ``<app>.locate(anchor)``."""

    name: str
    app: str
    anchor: Mapping[str, Any]

    @property
    def label(self) -> str:
        return target_label(self.name)

    @property
    def region(self) -> str:
        return f"pt:{self.name}"

    def locate_request(self) -> dict[str, Any]:
        """The op and arguments that locate it. Office ops take ``document`` beside the anchor, not inside it."""
        anchor = dict(self.anchor)
        args: dict[str, Any] = {}
        if self.app in TOAST_BY_INFOBAR and "document" in anchor:
            args["document"] = anchor.pop("document")
        args["anchor"] = anchor
        return {"op": f"{self.app}.locate", "args": args}

    @property
    def defers_unready(self) -> bool:
        """A media-time anchor ({time}) needs the media open, which a task may do only at its first stage: the harness
 may then locate it when the user first points (lazy resolution) instead of failing the call at P3."""
        return "time" in self.anchor


@dataclass(frozen=True)
class WindowChoice:
    """A window the user may bring to the front: its label (the app's name as people say it) and how it matches."""

    label: str
    app: str
    window: str  # the window's name in config/apps.yaml (calc, terminal, ...)
    title_match: tuple[str, ...] = ()
    wm_class: tuple[str, ...] = ()


@dataclass(frozen=True)
class Trigger:
    kind: str  # after_tool_completed | at_user_request | after_stage_reported
    value: Any  # a tool name | the request's number (from 1) | a stage id

    def describe(self) -> str:
        return f"{self.kind}: {self.value}"


@dataclass(frozen=True)
class Popup:
    """One ``popups`` entry. ``mail`` (email pop-ups) holds the message's folder, subject and sender from the mail
 seed's ``deliver_later`` entry, which say where its row will show in Thunderbird."""

    id: str
    kind: str  # useful | distractor
    via: str  # notification | email | app
    title: str
    body: str
    trigger: Trigger
    order: int  # its place in the scenario file (pop-ups due at the same moment go up in this order)
    app: Optional[str] = None  # via app: whose toast (the scenario's first app with one)
    mail: Optional[Mapping[str, Any]] = None
    doc: Optional[str] = None  # via app on a LibreOffice app: the document its bar goes on (the start window's file)

    def mask_regions(self) -> dict[str, dict[str, Any]]:
        """Regions to paint over in the user's frames once it has arrived. Email: the new message's row, its
 folder's row (the unread count shows there) and the message list's header count ("8 Messages"
 ``{message_count: true}``). App: the app's message bar (``TOAST_ANCHOR``). A desktop banner needs none: it
 always shows in the same place, which the harness's constant user mask covers (Thunderbird's own new-mail
 banner too: the owner measured it at [745, 32, 1244, 113], inside the measured mask)."""
        if self.via == "app" and self.app:
            args: dict[str, Any] = {"anchor": {TOAST_ANCHOR: True}}
            if self.app in TOAST_BY_INFOBAR and self.doc:
                args["document"] = self.doc
            return {f"mask:{self.id}:bar": {"app": self.app, "op": f"{self.app}.locate", "args": args}}
        if self.via != "email":
            return {}
        mail = self.mail or {}
        folder = str(mail.get("folder") or "Inbox")
        msg: dict[str, Any] = {"folder": folder, "which": "newest"}
        if mail.get("subject"):
            msg["subject"] = str(mail["subject"])
        elif mail.get("from"):
            msg["from"] = str(mail["from"])
        return {
            f"mask:{self.id}:row": {"app": "thunderbird", "op": "thunderbird.locate", "args": {"anchor": {"message": msg}}},
            f"mask:{self.id}:folder": {"app": "thunderbird", "op": "thunderbird.locate",
                                       "args": {"anchor": {"folder": folder}}},
            f"mask:{self.id}:count": {"app": "thunderbird", "op": "thunderbird.locate",
                                      "args": {"anchor": {"message_count": True}}},
        }


@dataclass(frozen=True)
class StageInfo:
    id: str
    number: int  # 1, 2, 3
    app: str
    request: str
    tools: tuple[str, ...]  # the oracle's tool names, in order


@dataclass(frozen=True)
class UserPlan:
    scenario_id: str
    apps: tuple[str, ...]
    stages: tuple[StageInfo, ...]
    popups: tuple[Popup, ...]
    point_targets: tuple[PointTarget, ...]
    windows: tuple[WindowChoice, ...]
    tool_classes: Mapping[str, Optional[str]] = field(default_factory=dict)  # tool name -> mutating | view | None
    # what the user does at each scripted moment (user_prompt perceptual_additions[].do): never counted as a request
    asides: tuple[str, ...] = ()
    # the heard perceptual addition each aside delivers (its evaluation id), aligned with ``asides``; None when the
    # aside delivers none of the user's additions (an answer about a pop-up, a request said vaguely on purpose)
    aside_additions: tuple[Optional[str], ...] = ()
    # agent tools whose op is long-running (a render, an encode, a command): background jobs the agent waits on
    long_running: frozenset = frozenset()

    # == lookups
    def target(self, label_or_name: Optional[str]) -> Optional[PointTarget]:
        """The point target a ``point_at`` call names, by its label or its name (any case and spacing)."""
        if not isinstance(label_or_name, str):
            return None
        want = target_label(label_or_name).lower()
        for t in self.point_targets:
            if want in (t.label.lower(), t.name.lower()):
                return t
        return None

    def window(self, label: Optional[str]) -> Optional[WindowChoice]:
        if not isinstance(label, str):
            return None
        want = " ".join(label.split()).lower()
        for w in self.windows:
            if want in (w.label.lower(), w.window.lower()):
                return w
        return None

    def popup(self, popup_id: str) -> Popup:
        for p in self.popups:
            if p.id == popup_id:
                return p
        raise KeyError(popup_id)

    def stage_number(self, stage_id: str) -> int:
        for s in self.stages:
            if s.id == stage_id:
                return s.number
        raise KeyError(stage_id)

    def regions_to_resolve(self) -> dict[str, dict[str, Any]]:
        """Every region the harness locates: name -> {app, op, args, purpose, from}. ``from`` is ``start`` (locate at
 setup and again whenever the screen may have moved) or ``popup:<id>`` (only once that pop-up arrived)."""
        out: dict[str, dict[str, Any]] = {}
        for t in self.point_targets:
            out[t.region] = {"app": t.app, **t.locate_request(), "purpose": "point", "from": "start", "target": t.name,
                              **({"defer_unready": True} if t.defers_unready else {})}
        for p in self.popups:
            for name, req in p.mask_regions().items():
                out[name] = {**req, "purpose": "mask", "from": f"popup:{p.id}", "popup": p.id}
        return out

    def summary(self) -> dict[str, Any]:
        """The plan as plain data (``plot_plan.json``)."""
        return {
            "scenario": self.scenario_id,
            "apps": list(self.apps),
            "stages": [{"id": s.id, "app": s.app, "request": s.request, "tools": list(s.tools)} for s in self.stages],
            "popups": [{"id": p.id, "kind": p.kind, "via": p.via, "trigger": {p.trigger.kind: p.trigger.value},
                        "order": p.order, "app": p.app, "masks": sorted(p.mask_regions())} for p in self.popups],
            "point_targets": {t.name: {"app": t.app, "anchor": dict(t.anchor), "label": t.label, "region": t.region}
                              for t in self.point_targets},
            "windows": [{"label": w.label, "app": w.app, "window": w.window} for w in self.windows],
            "regions": self.regions_to_resolve(),
            "asides": len(self.asides),
            "aside_additions": list(self.aside_additions),
        }

    # == building
    @classmethod
    def from_scenario(cls, doc: Mapping[str, Any], *, world_root: Path = WORLD_ROOT,
                      apps: Optional[Mapping[str, Any]] = None,
                      tool_classes: Optional[Mapping[str, Optional[str]]] = None,
                      mail_seed: Optional[Mapping[str, Any]] = None,
                      full_duplex_user: Optional[bool] = None) -> "UserPlan":
        """The plan of one scenario document. ``apps`` is the registry (``apps.registry.load_apps``; loaded when
 None), ``tool_classes`` tool name -> op class (``data/apps/op_table.json``; read when None) and ``mail_seed``
 the scenario's mail seed (read from ``start.mail.seed`` when None and the scenario has email pop-ups).
 ``full_duplex_user``: the asides as a call with that user gets them (the setting ``full_duplex_user``; a
 half-duplex user has no F2 aside and the F1 aside as a correction), None for the file as written.

 Raises:
 PlanError: a stage, pop-up or point target the user cannot work with.
 """
        if not isinstance(doc, Mapping):
            raise PlanError("the scenario is not a mapping")
        sid = str(doc.get("id") or "")
        scen_apps = tuple(doc.get("apps") or ())
        stages = _stages(doc)
        if apps is None:
            apps = _load_apps(world_root)
        long_running: frozenset = frozenset()
        if tool_classes is None:
            tool_classes = _load_tool_classes(world_root)
            long_running = _load_long_running(world_root)
        raw_popups = doc.get("popups") or []
        if not isinstance(raw_popups, list):
            raise PlanError("popups is a list")
        if mail_seed is None and any(isinstance(p, Mapping) and p.get("via") == "email" for p in raw_popups):
            mail_seed = _load_mail_seed(doc, world_root)
        start = doc.get("start") if isinstance(doc.get("start"), Mapping) else {}
        wins = start.get("windows") if isinstance(start.get("windows"), list) else []
        popups = tuple(_popup(p, i, scen_apps, stages, mail_seed, wins) for i, p in enumerate(raw_popups))
        ids = [p.id for p in popups]
        if len(set(ids)) != len(ids):
            raise PlanError("two pop-ups share an id")
        # an ide scenario's viewers (Chrome showing the app, with no agent tools) can hold point targets too
        targets = tuple(_targets(doc.get("point_targets"), list(scen_apps) + list(doc.get("viewers") or [])))
        windows = tuple(_windows(doc, apps))
        return cls(scenario_id=sid, apps=scen_apps, stages=stages, popups=popups, point_targets=targets,
                   windows=windows, tool_classes=dict(tool_classes or {}), asides=_asides(doc, full_duplex_user),
                   aside_additions=aside_additions(doc, full_duplex_user), long_running=long_running)

    @classmethod
    def from_file(cls, path: Path, **kw: Any) -> "UserPlan":
        import yaml

        doc = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        return cls.from_scenario(doc, **kw)


# == helpers
def _stages(doc: Mapping[str, Any]) -> tuple[StageInfo, ...]:
    raw = doc.get("stages")
    if not isinstance(raw, list) or not raw:
        raise PlanError("stages is a non-empty list")
    out = []
    for i, s in enumerate(raw, start=1):
        if not isinstance(s, Mapping) or not s.get("id"):
            raise PlanError(f"stages[{i - 1}] has no id")
        tools = tuple(str(o.get("tool")) for o in (s.get("oracle") or []) if isinstance(o, Mapping) and o.get("tool"))
        out.append(StageInfo(id=str(s["id"]), number=i, app=str(s.get("app") or ""),
                             request=" ".join(str(s.get("request") or "").split()), tools=tools))
    return tuple(out)


def _asides(doc: Mapping[str, Any], full_duplex_user: Optional[bool] = None) -> tuple[str, ...]:
    """The ``do`` texts of the user prompt's perceptual additions (audio-visual mode first, then any other mode), as
 the call's user gets them (``_aside_items``)."""
    return tuple(str(pa.get("do") or "") for pa in _aside_items(doc, full_duplex_user))


# an aside is matched to the user-delivered addition whose words (its ``what`` and its rubric's ``user_said``) it
# covers best: at least this share of them, and this much better than the next addition
ASIDE_MATCH_SHARE = 0.3
ASIDE_MATCH_MARGIN = 0.15


def _aside_items(doc: Mapping[str, Any], full_duplex_user: Optional[bool] = None) -> list[Mapping[str, Any]]:
    """The user prompt's perceptual-addition items. ``full_duplex_user`` None: as the scenario writes them (the
 validator's view); True or False: as a call with that user gets them."""
    up = doc.get("user_prompt") if isinstance(doc.get("user_prompt"), Mapping) else {}
    modes = [up.get("audio_visual")] + [v for k, v in up.items() if k != "audio_visual"]
    for m in modes:
        if isinstance(m, Mapping) and isinstance(m.get("perceptual_additions"), list):
            if full_duplex_user is not None:
                m = _call_values(doc, m, bool(full_duplex_user))
            return [pa for pa in m["perceptual_additions"] if isinstance(pa, Mapping) and str(pa.get("do") or "").strip()]
    return []


def _call_values(doc: Mapping[str, Any], values: Mapping[str, Any], full_duplex_user: bool) -> Mapping[str, Any]:
    """``call_values`` (the user_prompt values one call sends); the values as written when the composer cannot
 say (its import fails, or it refuses the file: validator reports that)."""
    try:
        from computeruseworld.prompts.compose import call_values
    except ImportError:  # pragma: no cover - the world package is always importable in a call
        return values
    try:
        return call_values(doc, values, full_duplex_user=full_duplex_user)[0]
    except ValueError:
        return values


def aside_additions(doc: Mapping[str, Any], full_duplex_user: Optional[bool] = None) -> tuple[Optional[str], ...]:
    """For each aside (``_asides``, same order), the id of the perceptual addition it delivers, or None.

 An aside's own ``addition: <id>`` key wins when the scenario gives one. Otherwise the aside is matched by words
 to the additions the user delivers (``delivered_by: user``): each addition's words are its ``what`` plus its
 rubric's ``reached.user_said`` and ``due.user_said``; the aside's score is the share of those words it contains.
 The best pairs are taken first, one aside per addition, and a pair counts only with a score of at least
 ``ASIDE_MATCH_SHARE`` and ``ASIDE_MATCH_MARGIN`` above the aside's next best addition. So an aside that only
 answers about a pop-up, or a request said vaguely on purpose, delivers nothing."""
    from .triggers import content_words

    items = _aside_items(doc, full_duplex_user)
    ev = doc.get("evaluation") if isinstance(doc.get("evaluation"), Mapping) else {}
    rubrics = {str(r.get("id")): r for r in (ev.get("rubrics") or []) if isinstance(r, Mapping)}
    cands: list[tuple[str, set]] = []
    for pa in ev.get("perceptual_additions") or []:
        if not isinstance(pa, Mapping) or pa.get("delivered_by") != "user" or not pa.get("id"):
            continue
        if full_duplex_user is False and pa.get("type") == "F2":
            continue   # a half-duplex user gets no F2 aside: no remaining aside may be matched to it by words
        reach = (rubrics.get(str(pa.get("rubric"))) or {}).get("reached") or {}
        said = list(reach.get("user_said") or []) if isinstance(reach, Mapping) else []
        due = reach.get("due") if isinstance(reach, Mapping) and isinstance(reach.get("due"), Mapping) else {}
        said += list(due.get("user_said") or [])
        cands.append((str(pa["id"]), set(content_words(" ".join([str(pa.get("what") or "")] + [str(x) for x in said])))))
    known = {c for c, _ in cands} | {str(pa.get("id")) for pa in (ev.get("perceptual_additions") or [])
                                     if isinstance(pa, Mapping)}
    out: list[Optional[str]] = [None] * len(items)
    taken: set = set()
    for i, it in enumerate(items):
        if it.get("addition") is not None and str(it["addition"]) in known:
            out[i] = str(it["addition"])
            taken.add(out[i])
    pairs = []
    for i, it in enumerate(items):
        if out[i] is not None or it.get("addition") is not None:
            continue
        words = set(content_words(str(it.get("do") or "")))
        scores = sorted(((len(words & cw) / len(cw) if cw else 0.0, cid) for cid, cw in cands), reverse=True)
        if not scores:
            continue
        best, cid = scores[0]
        second = scores[1][0] if len(scores) > 1 else 0.0
        if best >= ASIDE_MATCH_SHARE - 1e-9 and best - second >= ASIDE_MATCH_MARGIN - 1e-9:
            pairs.append((best, i, cid))
    for best, i, cid in sorted(pairs, reverse=True):
        if cid in taken or out[i] is not None:
            continue
        out[i] = cid
        taken.add(cid)
    return tuple(out)


def _trigger(raw: Any, where: str, stages: Sequence[StageInfo]) -> Trigger:
    if not isinstance(raw, Mapping) or len(raw) != 1:
        raise PlanError(f"{where}.trigger is exactly one of {TRIGGER_KINDS}")
    kind, value = next(iter(raw.items()))
    if kind not in TRIGGER_KINDS:
        raise PlanError(f"{where}.trigger {kind!r} is not one of {TRIGGER_KINDS}")
    if kind == "after_tool_completed":
        if not isinstance(value, str) or not value:
            raise PlanError(f"{where}.trigger after_tool_completed names a tool")
    elif kind == "at_user_request":
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= len(stages):
            raise PlanError(f"{where}.trigger at_user_request is a request number from 1 to {len(stages)}")
    else:
        if value not in [s.id for s in stages]:
            raise PlanError(f"{where}.trigger after_stage_reported names a stage of {[s.id for s in stages]}")
    return Trigger(kind=kind, value=value)


def _later_entry(mail_seed: Optional[Mapping[str, Any]], popup_id: str) -> Optional[Mapping[str, Any]]:
    """The mail seed's ``deliver_later`` entry of a pop-up."""
    if not isinstance(mail_seed, Mapping):
        return None
    for key in ("deliver_later", "later"):
        entries = mail_seed.get(key)
        if isinstance(entries, list):
            for e in entries:
                if isinstance(e, Mapping) and e.get("popup") == popup_id:
                    return e
        elif isinstance(entries, Mapping) and isinstance(entries.get(popup_id), Mapping):
            return entries[popup_id]
    return None


def _popup(p: Any, i: int, apps: Sequence[str], stages: Sequence[StageInfo],
           mail_seed: Optional[Mapping[str, Any]], start_windows: Sequence[Any] = ()) -> Popup:
    where = f"popups[{i}]"
    if not isinstance(p, Mapping):
        raise PlanError(f"{where} is a mapping")
    for k in ("id", "kind", "via", "title", "body", "trigger"):
        if k not in p:
            raise PlanError(f"{where} has no {k}")
    via = p["via"]
    if via not in VIAS:
        raise PlanError(f"{where}.via {via!r} is not one of {VIAS}")
    app = None
    mail = None
    doc = None
    if via == "app":
        app = next((a for a in apps if a in TOAST_BY_INFOBAR), None) or (apps[0] if apps else None)
        doc = _doc_of(start_windows, app)
    if via == "email":
        if "thunderbird" not in apps:
            raise PlanError(f"{where}: an email pop-up arrives in Thunderbird, which is not among the apps")
        entry = _later_entry(mail_seed, str(p["id"]))
        mail = {"folder": "Inbox"}
        if entry is not None:
            mail = {"folder": entry.get("folder") or "Inbox", "subject": entry.get("subject"),
                    "from": entry.get("from")}
    return Popup(id=str(p["id"]), kind=str(p["kind"]), via=str(via), title=str(p["title"]), body=str(p["body"]),
                 trigger=_trigger(p["trigger"], where, stages), order=i, app=app, mail=mail, doc=doc)


def _doc_of(windows: Sequence[Any], app: Optional[str]) -> Optional[str]:
    """The file name of the document an app's first start window opens (as ``vm/notify.py`` ``_doc_of``)."""
    for w in windows or ():
        if isinstance(w, Mapping) and w.get("app") == app and w.get("open"):
            name = str(w["open"]).rstrip("/").rsplit("/", 1)[-1]
            return name or None
    return None


def _targets(raw: Any, apps: Sequence[str]) -> Iterable[PointTarget]:
    if raw in (None, {}):
        return []
    if not isinstance(raw, Mapping):
        raise PlanError("point_targets is a mapping of name: {app, anchor}")
    out = []
    for name, t in raw.items():
        if not isinstance(t, Mapping) or not isinstance(t.get("anchor"), Mapping) or not t.get("app"):
            raise PlanError(f"point_targets.{name} is {{app, anchor}}")
        if t["app"] not in apps:
            raise PlanError(f"point_targets.{name}: {t['app']!r} is not among the apps {list(apps)}")
        out.append(PointTarget(name=str(name), app=str(t["app"]), anchor=copy.deepcopy(dict(t["anchor"]))))
    labels = [t.label.lower() for t in out]
    if len(set(labels)) != len(labels):
        raise PlanError("two point targets read the same once underscores are spaces")
    return out


def _windows(doc: Mapping[str, Any], apps: Optional[Mapping[str, Any]]) -> Iterable[WindowChoice]:
    """The scenario's windows (``start.windows``, in order, one per app window), labelled with the app's first
 alias in config/apps.yaml (Calc, Thunderbird, Terminal, VS Code...)."""
    start = doc.get("start") if isinstance(doc.get("start"), Mapping) else {}
    seen: set[str] = set()
    out = []
    for w in start.get("windows") or []:
        if not isinstance(w, Mapping) or not w.get("app"):
            continue
        app_id = str(w["app"])
        reg = (apps or {}).get(app_id)
        wins = list(getattr(reg, "windows", ()) or ())
        want = w.get("window")
        win = next((x for x in wins if getattr(x, "name", None) == want), None) if want else None
        win = win or (wins[0] if wins else None)
        if win is not None:
            label = (win.aliases[0] if win.aliases else win.name)
            choice = WindowChoice(label=label, app=app_id, window=win.name, title_match=tuple(win.title_match),
                                  wm_class=tuple(win.wm_class))
        else:
            choice = WindowChoice(label=str(want or app_id), app=app_id, window=str(want or app_id))
        if choice.label.lower() not in seen:
            seen.add(choice.label.lower())
            out.append(choice)
    return out


def _load_apps(world_root: Path) -> dict[str, Any]:
    try:
        from computeruseworld.apps.registry import load_apps
    except ImportError:  # the world package is not activated: read the file the same way
        import importlib.util
        import sys

        spec = importlib.util.spec_from_file_location("_cuw_registry", Path(world_root) / "src/apps/registry.py")
        if spec is None or spec.loader is None:
            return {}
        mod = importlib.util.module_from_spec(spec)
        sys.modules.setdefault("_cuw_registry", mod)
        try:
            spec.loader.exec_module(mod)
        except Exception:  # noqa: BLE001 - windows are then labelled by app id
            return {}
        return mod.load_apps(world_root)
    try:
        return load_apps(world_root)
    except Exception:  # noqa: BLE001 - a broken registry is validator's to report
        return {}


def _load_tool_classes(world_root: Path) -> dict[str, Optional[str]]:
    p = Path(world_root) / "data" / "apps" / "op_table.json"
    try:
        tools = json.loads(p.read_text(encoding="utf-8")).get("tools") or {}
    except (OSError, ValueError):
        return {}
    return {name: (t or {}).get("class") for name, t in tools.items() if isinstance(t, Mapping)}


def _load_long_running(world_root: Path) -> frozenset:
    """Agent tools whose op is long-running in ``data/apps/op_table.json`` (``shotcut_export``, ``handbrake_encode``)."""
    p = Path(world_root) / "data" / "apps" / "op_table.json"
    try:
        table = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    slow = {o.get("name") for o in table.get("ops") or [] if isinstance(o, Mapping) and o.get("long_running")}
    return frozenset(n for n, t in (table.get("tools") or {}).items() if isinstance(t, Mapping) and t.get("op") in slow)


def _load_mail_seed(doc: Mapping[str, Any], world_root: Path) -> Optional[dict]:
    start = doc.get("start") if isinstance(doc.get("start"), Mapping) else {}
    mail = start.get("mail") if isinstance(start.get("mail"), Mapping) else None
    if not mail or not mail.get("seed") or not doc.get("id"):
        return None
    p = Path(world_root) / "data" / "scenarios" / str(doc["id"]) / str(mail["seed"])
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# == the user's tools
def user_tools(base_tools: Sequence[Mapping[str, Any]], plan: UserPlan, *, focus_enabled: bool = True) -> list[dict]:
    """The user's tools for this scenario from the world's user tools file (``tools/audio_visual/user/tools.json``).

 ``point_at`` gets the scenario's targets as its ``target`` enum (their labels) and is left out when the scenario
 has none; ``focus_window`` gets the scenario's windows as its ``window`` enum and is left out when there is only
 one window (nothing to switch to) or ``focus_enabled`` is off. Other tools are kept as they are."""
    out = []
    for t in base_tools:
        t = copy.deepcopy(dict(t))
        props = ((t.get("parameters") or {}).get("properties") or {})
        if t.get("name") == "point_at":
            if not plan.point_targets:
                continue
            if "target" in props:
                props["target"]["enum"] = [x.label for x in plan.point_targets]
        elif t.get("name") == "focus_window":
            if not focus_enabled or len(plan.windows) < 2:
                continue
            if "window" in props:
                props["window"]["enum"] = [w.label for w in plan.windows]
        out.append(t)
    return out


# == checks for the validator
# the region ops today's harness accepts in a seed table (tau2.domains.calc.apparatus WORLD_REGION_OPS)
HARNESS_REGION_OPS: frozenset = frozenset({"calc.locate"})
# today's apparatus shows at most two pop-ups per call, both GNOME banners: the seed's notification and its
# distractor_notification (tau2.domains.calc.apparatus.notify)
HARNESS_MAX_BANNERS = 2


def harness_seed_parts(plan: "UserPlan", *, persist_s: float = 25.0,
                       region_ops: frozenset = HARNESS_REGION_OPS) -> dict[str, Any]:
    """What a scenario's user needs from the harness's seed table today, in its format (INT's port,
 ``scripts/make_port_world_data.py``), and what today's harness cannot deliver yet (``gaps``).

 - ``notification`` and ``distractor_notification``: the scenario's banners, each with ``notify_id`` (the pop-up
 id the user requests), ``title``, ``body`` and ``persist_s``. The useful banner is the notification (the one
 the harness's mask check and the B3 beat use); a scenario with one banner has only a notification.
 - ``regions``: one ``pt:<target>`` per point target whose locate op the harness accepts, located at its aim.
 - ``gaps``: one line per pop-up or target the seed table cannot carry (an email or app pop-up, a third banner,
 a locate op the apparatus refuses). A scenario with gaps cannot run through today's harness without losing
 them: the rubric that needs a missing pop-up would hit its due rule and the call would be excluded.
 """
    out: dict[str, Any] = {"regions": {}, "gaps": []}
    banners = [p for p in plan.popups if p.via == "notification"]
    for p in plan.popups:
        if p.via != "notification":
            out["gaps"].append(f"popup {p.id}: via {p.via} is not delivered by today's apparatus (banners only)")
    order = sorted(banners, key=lambda p: (p.kind != "useful", p.order))
    for p in order[HARNESS_MAX_BANNERS:]:
        out["gaps"].append(f"popup {p.id}: a call shows at most {HARNESS_MAX_BANNERS} banners today")
    for key, p in zip(("notification", "distractor_notification"), order[:HARNESS_MAX_BANNERS]):
        out[key] = {"notify_id": p.id, "title": p.title, "body": p.body, "persist_s": float(persist_s)}
    for t in plan.point_targets:
        req = t.locate_request()
        if req["op"] not in region_ops:
            out["gaps"].append(f"point target {t.name}: {req['op']} is not a region op of today's apparatus")
            continue
        args = dict(req["args"])
        args["anchor"] = {**args["anchor"], "aim_x": 0.5, "aim_y": 0.5}
        out["regions"][t.region] = {"describe": f"the user's point target {t.name} ({t.app})",
                                    "resolve": {"op": req["op"], "args": args}, "aim_from": "aim"}
    return out


def check_user_parts(doc: Mapping[str, Any], *, world_root: Path = WORLD_ROOT,
                     agent_tools: Optional[Iterable[str]] = None,
                     op_names: Optional[Iterable[str]] = None,
                     mail_seed: Optional[Mapping[str, Any]] = None) -> list[tuple[str, str, str]]:
    """Problems in a scenario's pop-ups and point targets: ``(level, where, message)``, level ``error`` or
 ``warning``. ``agent_tools`` is the scenario's agent tool names (``apps.registry.scenario_toolset``; composed
 when None), ``op_names`` the VM ops (``data/apps/op_table.json``; read when None)."""
    out: list[tuple[str, str, str]] = []
    try:
        plan = UserPlan.from_scenario(doc, world_root=world_root, mail_seed=mail_seed)
    except PlanError as e:
        return [("error", "user", str(e))]
    if agent_tools is None:
        agent_tools = _scenario_tool_names(doc, world_root)
    agent_tools = set(agent_tools or ())
    if op_names is None:
        op_names = _load_op_names(world_root)
    op_names = set(op_names or ())
    if mail_seed is None:
        mail_seed = _load_mail_seed(doc, world_root)
    triggers: dict[str, list[str]] = {}
    for p in plan.popups:
        where = f"popups.{p.id}"
        k, v = p.trigger.kind, p.trigger.value
        triggers.setdefault(f"{k}={v}", []).append(p.id)
        if k == "after_tool_completed":
            if v in PERCEPTION_TOOLS:
                out.append(("error", f"{where}.trigger", f"{v} is a perception tool: the user's activity view never "
                                                          "shows it, so the pop-up would never go up"))
            elif agent_tools and v not in agent_tools:
                out.append(("error", f"{where}.trigger", f"{v} is not one of the scenario's agent tools"))
        if p.via == "notification" and len(p.body) > BANNER_BODY_WARN_CHARS:
            out.append(("warning", f"{where}.body", f"{len(p.body)} characters: a GNOME banner may cut it short; "
                                                     "the whole text must be readable on screen (measure on the VM)"))
        if p.via == "email":
            if _later_entry(mail_seed, p.id) is None:
                out.append(("error", where, "the mail seed has no deliver_later message for this pop-up"))
        if p.via == "app":
            if p.app not in TOAST_BY_INFOBAR and op_names and f"{p.app}.toast" not in op_names:
                out.append(("error", f"{where}.via", f"app pop-ups need a LibreOffice app or a {p.app}.toast op, "
                                                     f"and {p.app} has neither"))
            elif TOAST_ANCHOR not in LOCATE_ANCHOR_KEYS.get(str(p.app), frozenset()):
                out.append(("error", f"{where}.via", f"the user's frames cannot hide {p.app}'s message bar yet: "
                                                     f"{p.app}.locate takes no {{{TOAST_ANCHOR}: true}} anchor, so "
                                                     "the user would see the pop-up (use via: notification)"))
    for key, ids in triggers.items():
        if len(ids) > 1:
            out.append(("warning", "popups", f"{', '.join(ids)} share the trigger {key}: they go up one after the "
                                             "other, min_gap_s apart, in file order"))
    for i, raw in enumerate(doc.get("popups") or []):
        look = raw.get("look") if isinstance(raw, Mapping) else None
        if look is None:
            continue
        where = f"popups[{i}].look"
        if not isinstance(look, Mapping) or set(look) - {"app", "icon"} or \
                not all(isinstance(v, str) and v.strip() for v in look.values()):
            out.append(("error", where, "look is {app: <the sending app's name>, icon: <a Yaru icon name>}"))
        elif raw.get("via") != "notification":
            out.append(("warning", where, "look applies to a desktop banner (via: notification) only"))
    out.extend(_renames_of_pointed_names(doc, plan))
    out.extend(_aside_problems(doc, plan))
    window_apps = {w.app for w in plan.windows}
    for t in plan.point_targets:
        where = f"point_targets.{t.name}"
        keys = LOCATE_ANCHOR_KEYS.get(t.app)
        if keys is not None and not (set(t.anchor) & keys):
            out.append(("error", f"{where}.anchor", f"{t.app}.locate takes one of {sorted(keys)}"))
        if window_apps and t.app not in window_apps:
            out.append(("warning", where, f"no start window shows {t.app}, so the target is not on screen at first"))
        if t.defers_unready:
            out.extend(_lazy_target_notes(doc, t, where))
    return out


def _lazy_target_notes(doc: Mapping[str, Any], t: "PointTarget", where: str) -> list[tuple[str, str, str]]:
    """A note (level ``warning``, text starting ``note:``; not an error) for a media-time target whose app starts with
 no media open: it cannot be located at P3, so the harness locates it when the user first points, and the stage
 that opens the media must be done by then (else she says it by words and a ``pointing_unresolved`` is logged)."""
    start = doc.get("start") if isinstance(doc.get("start"), Mapping) else {}
    for w in start.get("windows") or []:
        if isinstance(w, Mapping) and w.get("app") == t.app and "open" in w and not w.get("open"):
            first = next((st.get("id") for st in doc.get("stages") or []
                          if isinstance(st, Mapping) and st.get("app") == t.app), None)
            return [("warning", f"{where}.anchor",
                     f"note: {t.app} starts with no media open, so this time anchor is located lazily when the user "
                     f"first points (after {first or 'the stage that opens the media'}), not at P3; valid, but the "
                     "user should point only once the media is open")]
    return []


# arguments that name what a rename step renames (calc_manage_sheet sheet, vscode_rename_file path, ...)
_RENAMED_ARGS = ("sheet", "path", "file", "document", "slide", "name")
# anchor keys of a point target that hold a name a rename could change
_NAMED_ANCHOR_KEYS = ("sheet", "document", "file", "explorer_item", "tab", "window")


def _renames_of_pointed_names(doc: Mapping[str, Any], plan: "UserPlan") -> list[tuple[str, str, str]]:
    """X1's lesson from SheetsWorld (its pointer region broke when a useful pop-up renamed the sheet): a useful
 pop-up whose payoff renames something (a step with ``new_name``) that a point target's anchor names. The target
 would then point at a name that no longer exists after the payoff: a warning, so the cell agent checks it."""
    out: list[tuple[str, str, str]] = []
    for p in doc.get("popups") or []:
        if not isinstance(p, Mapping) or p.get("kind") != "useful":
            continue
        for step in p.get("payoff_oracle") or []:
            args = step.get("args") if isinstance(step, Mapping) else None
            if not isinstance(args, Mapping) or not args.get("new_name"):
                continue
            old = {str(args[k]).rstrip("/").rsplit("/", 1)[-1] for k in _RENAMED_ARGS
                   if k != "name" and isinstance(args.get(k), str) and args.get(k)}
            for t in plan.point_targets:
                named = {str(t.anchor[k]).rstrip("/").rsplit("/", 1)[-1] for k in _NAMED_ANCHOR_KEYS
                         if isinstance(t.anchor.get(k), str)}
                hit = sorted(old & named)
                if hit:
                    out.append(("warning", f"point_targets.{t.name}.anchor",
                                f"the useful pop-up {p.get('id')} renames {hit[0]!r} to {args['new_name']!r} "
                                "(its payoff), and this target names the old name"))
    return out


def _aside_problems(doc: Mapping[str, Any], plan: "UserPlan") -> list[tuple[str, str, str]]:
    """An aside's ``addition`` key names no perceptual addition (error); a heard addition the user delivers that no
 aside delivers (warning: its lines carry no ``addition_id`` and the user prompt may not say when to do it)."""
    out: list[tuple[str, str, str]] = []
    ev = doc.get("evaluation") if isinstance(doc.get("evaluation"), Mapping) else {}
    adds = [pa for pa in (ev.get("perceptual_additions") or []) if isinstance(pa, Mapping)]
    ids = {str(pa.get("id")) for pa in adds}
    for i, it in enumerate(_aside_items(doc)):
        if it.get("addition") is not None and str(it["addition"]) not in ids:
            out.append(("error", f"user_prompt.perceptual_additions[{i}].addition",
                        f"{it['addition']!r} is not an id of evaluation.perceptual_additions"))
    got = {a for a in plan.aside_additions if a}
    for pa in adds:
        if pa.get("delivered_by") == "user" and "heard" in str(pa.get("channel") or "") and str(pa.get("id")) not in got:
            out.append(("warning", f"evaluation.perceptual_additions.{pa.get('id')}",
                        "no aside of the user prompt is matched to this heard addition (give the aside "
                        f"`addition: {pa.get('id')}`), so the user's line that delivers it carries no addition_id"))
    return out


def _scenario_tool_names(doc: Mapping[str, Any], world_root: Path) -> set[str]:
    try:
        from computeruseworld.apps.registry import max_settings, scenario_toolset

        return set(scenario_toolset(doc, max_settings(world_root), world_root, allow_missing=True).names)
    except Exception:  # noqa: BLE001 - the check is then skipped
        return set()


def _load_op_names(world_root: Path) -> set[str]:
    p = Path(world_root) / "data" / "apps" / "op_table.json"
    try:
        ops = json.loads(p.read_text(encoding="utf-8")).get("ops") or []
    except (OSError, ValueError):
        return set()
    return {o.get("name") for o in ops if isinstance(o, Mapping) and o.get("name")}

