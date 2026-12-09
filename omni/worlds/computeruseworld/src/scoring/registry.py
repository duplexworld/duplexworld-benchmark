# the registry of check kinds: what each reads, which roles it serves, what it needs from the VM
"""Every check kind registers here, once, with a decorator:

 @check("rows_equal_by_key", roles=("stage", "rubric"), reads=("final state",), needs=file_needs("file"))
 def rows_equal_by_key(spec, ctx) -> Outcome:...

- ``roles``: ``stage`` (a stage's check), ``rubric`` (a rubric's check), or both.
- ``reads``: ``final state`` (what the desktop ended in, collected from the VM), ``call log`` (the call's own
 events and actions), or both. A part that carries ``reads`` must name some of these and nothing else (SheetsWorld
 refuses a label that drifts from what the check reads; a kind with several forms may read only one source in a
 given form).
- ``needs(spec, scenario)``: what the collector must fetch from the VM for this part (files, command outputs, app
 snapshots, site queries); ``[]`` for call-log kinds.
- ``params``: the parameter names the kind accepts (anything else is a spec error, so a typo is caught by
 ``lint`` and not silently ignored). ``required``: those it cannot run without. ``validate(part)``: raises
 ``SpecError`` for a form ``lint`` can see is unreadable without any state.

A check function returns an ``Outcome`` (passed, note, extra) or raises ``SpecError`` when the scenario's
parameters cannot be read; that part is then a scorer error, never a pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

ROLES = ("stage", "rubric")
READS = ("final state", "call log")
# keys any part may carry besides its kind's parameters: never read by a check
META = ("by", "kind", "reads", "what", "label", "note", "why", "read", "diagnostic", "evidence_truth", "addition",
        "decides_target", "name_is_task")


class SpecError(ValueError):
    """A check's parameters in the scenario file cannot be read (missing, wrong type, prose where a rule is due)."""


@dataclass
class Outcome:
    passed: Optional[bool]          # None: could not be decided (the part is reported, never a pass)
    note: str
    extra: dict = field(default_factory=dict)


@dataclass
class Need:
    """One thing the collector fetches from the VM: ``file`` (path), ``command`` (command, shell), ``snapshot``
 (app), ``mail`` (the thunderbird snapshot plus every spooled message), ``find`` (a folder listing, then every
 file the ``query`` match picks)."""
    what: str
    path: Optional[str] = None
    command: Any = None
    shell: bool = False
    app: Optional[str] = None
    site: Optional[str] = None
    query: Optional[str] = None

    def key(self) -> tuple:
        import json

        return (self.what, self.path, json.dumps(self.command, sort_keys=True), self.shell, self.app, self.site,
                self.query)


@dataclass
class Kind:
    name: str
    fn: Callable[[dict, Any], Outcome]
    roles: tuple
    reads: tuple
    needs: Callable[[dict, dict], list]
    params: Optional[tuple]
    required: tuple
    doc: str
    validate: Optional[Callable[[dict], None]] = None


KINDS: dict[str, Kind] = {}


def check(name: str, roles: Iterable[str] = ("stage", "rubric"), reads: Iterable[str] = ("final state",),
          needs: Optional[Callable[[dict, dict], list]] = None, params: Optional[Iterable[str]] = None,
          required: Iterable[str] = (), validate: Optional[Callable[[dict], None]] = None) -> Callable:
    """Register a check kind (see the module docstring)."""
    roles, reads = tuple(roles), tuple(reads)
    assert set(roles) <= set(ROLES) and roles, roles
    assert set(reads) <= set(READS) and reads, reads

    def deco(fn: Callable) -> Callable:
        if name in KINDS:
            raise RuntimeError("check kind %r registered twice" % name)
        KINDS[name] = Kind(name, fn, roles, reads, needs or (lambda spec, scen: []),
                           tuple(params) if params is not None else None, tuple(required),
                           (fn.__doc__ or "").strip(), validate)
        return fn
    return deco


def load_all() -> dict[str, Kind]:
    """Import every check module once (they register on import)."""
    from .checks import load  # noqa: F401  (the import registers)

    load()
    return KINDS


def kinds_by_role() -> dict[str, list[str]]:
    load_all()
    return {r: sorted(k for k, v in KINDS.items() if r in v.roles) for r in ROLES}


# ------------------------------------------------------------------ a check as a flat list of parts
def parts(check_block: Any) -> list[dict]:
    """A check in any accepted form as the flat list of parts that must all hold, each ``{"by": "osworld", "func",...}`` or ``{"by": "ours", "kind",...parameters}``. The forms (as ``schema.normalize_check``):
 ``{by: osworld, func,...}``; ``{by: ours, kind: X,...}``; SheetsWorld's ``{by: ours, reads, X: {...}, Y: {...}}``
 (one key per kind, all must hold); and ``{all_of: [checks]}``."""
    if not isinstance(check_block, dict):
        raise SpecError("a check is a mapping, got %r" % (check_block,))
    if "all_of" in check_block:
        if not isinstance(check_block["all_of"], list) or not check_block["all_of"]:
            raise SpecError("all_of is a non-empty list of checks")
        return [p for part in check_block["all_of"] for p in parts(part)]
    if check_block.get("by") == "osworld" or "kind" in check_block:
        return [dict(check_block)]
    meta = {k: check_block[k] for k in ("by", "reads") if k in check_block}
    out = []
    for k, v in check_block.items():
        if k in ("by", "reads"):
            continue
        p = dict(meta, kind=k)
        if isinstance(v, dict):
            p.update(v)
        else:
            p["value"] = v
        out.append(p)
    if not out:
        raise SpecError("a check names no kind")
    return out


def lint_part(part: dict, role: str) -> list[str]:
    """Problems with one part's form (not its data): unknown kind, wrong role, a reads label that does not match,
 unknown or missing parameters."""
    load_all()
    by = part.get("by")
    if part.get("diagnostic") not in (None, True, False):
        return ["diagnostic is true or false"]
    if part.get("diagnostic") and role != "stage":
        return ["diagnostic parts belong to stage checks (OSWorld's whole-task score next to the scoped check)"]
    if by == "osworld":
        if role == "rubric":
            return ["a rubric is checked by ours (OSWorld has no rubric checks)"]
        from .osworld import lint_osworld

        return lint_osworld(part)
    if by != "ours":
        return ["by must be osworld or ours, got %r" % (by,)]
    name = part.get("kind")
    kind = KINDS.get(name)
    if kind is None:
        return ["unknown check kind %r" % (name,)]
    out = []
    if role not in kind.roles:
        out.append("%s is a %s check, not a %s check" % (name, " or ".join(kind.roles), role))
    if "reads" in part:
        got = part["reads"] if isinstance(part["reads"], list) else [part["reads"]]
        if not got or not set(got) <= set(kind.reads):   # a kind with several forms may read only one of its sources
            out.append("%s reads %s, but the part says reads %s" % (name, list(kind.reads), got))
    if kind.params is not None:
        unknown = sorted(set(part) - set(META) - set(kind.params))
        if unknown:
            out.append("%s takes no parameter %s (it takes %s)" % (name, unknown, sorted(kind.params)))
    missing = [k for k in kind.required if k not in part]
    if missing:
        out.append("%s needs %s" % (name, missing))
    out += lint_rules(part, name)
    if kind.validate is not None and not missing:
        try:
            kind.validate(part)
        except (SpecError, KeyError, TypeError, ValueError) as e:
            out.append("%s: %s" % (name, e))
    return out


def lint_rules(part: dict, name: str) -> list[str]:
    """Rules inside a part that must be machine-readable: tool-call rules (``action``, ``stale``, ``commit``,
 ``no_tool_call_matches``) and the prose keys that are not rules (``no_action``)."""
    from .calllog import action_matcher

    out = []
    for k in ("action", "stale", "no_stale_write"):
        if k in part:
            try:
                action_matcher(part[k], k)
            except SpecError as e:
                out.append("%s: %s" % (name, e))
    nd = part.get("not_described_before")
    if isinstance(nd, dict) and nd.get("action") is not None:
        try:
            action_matcher(nd["action"], "not_described_before.action")
        except SpecError as e:
            out.append("%s: %s" % (name, e))
    c = part.get("commit")
    if c is not None:
        if isinstance(c, dict) and "smtp_to_any" in c:
            from .checks.conversation import addresses

            try:
                addresses(c["smtp_to_any"])
            except SpecError as e:
                out.append("%s: commit.%s" % (name, e))
        else:
            try:
                action_matcher(c, "commit")
            except SpecError as e:
                out.append("%s: %s" % (name, e))
    if part.get("no_tool_calls") is not None:
        try:
            action_matcher({"tools": list(part["no_tool_calls"])}, "no_tool_calls")
        except (SpecError, TypeError) as e:
            out.append("%s: %s" % (name, e))
    for r in part.get("no_tool_call_matches") or []:
        try:
            action_matcher(r, "no_tool_call_matches")
        except SpecError as e:
            out.append("%s: %s" % (name, e))
    if part.get("no_action") is not None:
        out.append("%s: no_action is prose; write no_tool_call_matches rules and final-state parts" % name)
    return out
