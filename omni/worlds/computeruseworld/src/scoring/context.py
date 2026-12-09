# what a check sees (scenario, start state, final state, call log, earlier stages) and shared helpers
"""``Ctx`` is handed to every check function, with the helpers most checks share: files by VM path, the reference a
part names (``to``), workbooks and sheets, value comparison, and quick failure (``Fail``)."""

from __future__ import annotations

import datetime as dt
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .calllog import CallLog
from .evidence import Evidence
from . import ledger as ledger_mod
from .registry import Need, SpecError
from .state import FinalState, NotCollected, StartState


class Fail(Exception):
    """A check that already knows its answer is no (for example the file is not there)."""


@dataclass
class Ctx:
    scenario: dict
    world: Path
    start: StartState
    state: FinalState
    log: CallLog
    config: dict = field(default_factory=dict)
    stage_results: dict = field(default_factory=dict)
    item: dict = field(default_factory=dict)
    role: str = "stage"
    siblings: list = field(default_factory=list)
    ev: Evidence = field(default_factory=Evidence)     # the running part's side-by-side evidence
    part: dict = field(default_factory=dict)           # the running part (it may carry name_is_task)
    names: list = field(default_factory=list)          # how each file the running item asked for was found
    _named: Optional[set] = field(default=None, repr=False)
    pins: dict = field(default_factory=dict)           # declared outputs (outputs.py): output id -> the file tried
    pin_paths: dict = field(default_factory=dict)      # the same, by the output's expected VM path

    # ---------------------------------------------------------------- files
    def strict_name(self) -> bool:
        """The running part's task is the name itself (``name_is_task: true`` on the part or on its stage): only the
 exact path counts."""
        return bool(self.part.get("name_is_task") or self.item.get("name_is_task"))

    def named_paths(self) -> set:
        """Every absolute path the scenario names (start files, result files, the paths in the checks): files with a
 meaning of their own, which the ledger never stands in for another name."""
        if self._named is None:
            out: set = set()

            def walk(v: Any) -> None:
                if isinstance(v, str):
                    if v.startswith("/") and os.path.splitext(v)[1]:
                        out.add(v)
                elif isinstance(v, dict):
                    for x in v.values():
                        walk(x)
                elif isinstance(v, (list, tuple)):
                    for x in v:
                        walk(x)

            sc = self.scenario or {}
            walk((sc.get("start") or {}).get("files"))
            walk((sc.get("evaluation") or {}).get("result_files"))
            walk([s.get("check") for s in sc.get("stages") or [] if isinstance(s, dict)])
            walk([s.get("oracle") for s in sc.get("stages") or [] if isinstance(s, dict)])
            self._named = out
        return self._named

    def _note_name(self, expected: str, rule: str, actual: Optional[str], name: str) -> None:
        for n in self.names:
            if n["expected"] == expected:
                return
        self.names.append({"expected": expected, "rule": rule, "actual": actual, "name": name})
        self.ev.saw("file_name", expected=expected, rule=rule, actual=actual, name=name)

    def _ledger_candidate(self, vm_path: str) -> tuple[Optional[Path], Optional[dict], Optional[str]]:
        """(local copy, ledger entry, undecided reason): the file the agent saved that stands in for ``vm_path``: the
 last one saved during the running stage with its format, else the last from any stage. A candidate that is
 in the ledger but was not fetched is a reason (the part cannot be decided), never a no."""
        fam = ledger_mod.ext_family(vm_path)
        # (t5 fix round 2): a file the ledger already gave this same path stays its stand-in (a stage
        # whose two checks read one misnamed file, handbrake_t5 av71 ST2); only files given to other paths are taken
        mine = [n["actual"] for n in self.names
                if n["expected"] == vm_path and str(n["rule"]).startswith("ledger") and n.get("actual")]
        if mine:
            e = self.state.entry(mine[0]) or {}
            if not e.get("error") and not e.get("missing"):
                return self.state.file(mine[0]), {"path": mine[0]}, None
        other = (self.named_paths() - {vm_path}) | {n["actual"] for n in self.names
                                                    if str(n["rule"]).startswith("ledger") and n.get("actual")
                                                    and n["expected"] != vm_path}
        cands = [f for f in self.state.saved_files()
                 if f.get("path") and f["path"] != vm_path and f["path"] not in other
                 and (not fam or ledger_mod.ext_family(f["path"]) == fam)]
        stage = self.item.get("id")
        tiers = [[f for f in cands if stage and f.get("stage") == stage], cands]
        reason = None
        for tier in tiers:
            for f in sorted(tier, key=lambda x: float(x.get("t") or 0), reverse=True):
                e = self.state.entry(f["path"])
                if e is None or e.get("error"):
                    reason = reason or ("the agent saved %s (%s, stage %s) but it was not collected%s"
                                        % (f["path"], f.get("tool"), f.get("stage"),
                                           ": %s" % e["error"] if e else ""))
                    continue
                if e.get("missing"):
                    continue
                return self.state.file(f["path"]), f, None       # may raise NotCollected (an unfinished job)
        return None, None, reason

    def locate(self, vm_path: str) -> Optional[Path]:
        """The file a check asks for, found in this order:
 the exact path; a file in the same folder whose name is equal after normalising letter case, whitespace,
 underscores, hyphens and extension synonyms; the file the agent saved (the ledger, ledger.py) with the
 expected format, during this stage first (the last one wins), then from any stage. A stage whose task is the
 name (``name_is_task``) takes the exact path only. How it was found goes to the evidence and ``self.names``;
 None when there is no such file. NotCollected when the call cannot tell."""
        vm_path = str(vm_path)
        strict = self.strict_name()
        if vm_path in self.pin_paths and not strict:
            # content first (outputs.py): the candidate file this pass of the stage's check tries for the output
            got = self.pin_paths[vm_path]
            rel = ledger_mod.name_relation(vm_path, got)
            self._note_name(vm_path, "content: %s" % got, got, rel)
            return self.state.file(got)
        f = self.state.file(vm_path, strict=strict)
        if f is not None:
            e = self.state.entry(vm_path) or {}
            twin = e.get("matched_name") or e.get("matched_case")
            if twin:
                self._note_name(vm_path, "normalised", str(twin), "close")
            else:
                self._note_name(vm_path, "exact", vm_path, "exact")
            return f
        folder = os.path.dirname(vm_path)
        want = ledger_mod.norm_name(vm_path)
        if not strict:
            twins = sorted(k for k, e in (self.state.manifest.get("files") or {}).items()
                           if k != vm_path and os.path.dirname(k) == folder and e.get("stored")
                           and ledger_mod.norm_name(k) == want)
            if len(twins) > 1:      # several: the one the agent saved last
                saved = [x["path"] for x in self.state.saved_files() if x.get("path") in twins]
                twins = [saved[-1]] if saved else twins[:1]
            if twins:
                self._note_name(vm_path, "normalised", twins[0], "close")
                return self.state.file(twins[0])
        try:
            local, entry, reason = self._ledger_candidate(vm_path)
        except NotCollected:
            if not strict:
                raise
            local, entry, reason = None, None, None
        if strict:
            self._note_name(vm_path, "none", entry["path"] if entry else None, "wrong" if entry else "none")
            return None
        if local is not None:
            self._note_name(vm_path, "ledger: %s" % entry["path"], entry["path"], "wrong")
            return local
        if reason:
            raise NotCollected(reason)
        self._note_name(vm_path, "none", None, "none")
        return None

    def final(self, vm_path: str, resolve: bool = False) -> Optional[Path]:
        """The file as the call left it (None: there is none). NotCollected when it was never fetched. With
 ``resolve`` the file is looked for as ``locate`` does (a differently spelled or named file the agent saved
 counts); without it only the exact path is read (an absence, a start file's hash)."""
        if resolve:
            return self.locate(str(vm_path))
        return self.state.file(str(vm_path), strict=self.strict_name())

    def must(self, vm_path: str) -> Path:
        p = self.locate(str(vm_path))
        if p is None:
            hint = ""
            if self.strict_name():
                got = [n for n in self.names if n["expected"] == str(vm_path) and n.get("actual")]
                hint = " (the name is the task here; the agent saved %s)" % got[0]["actual"] if got else \
                    " (the name is the task here)"
            raise Fail("there is no %s at the end of the call%s" % (vm_path, hint))
        return p

    def ref(self, to: Any, vm_path: Optional[str] = None) -> Path:
        """The reference file a part compares with: ``start`` (the start file at the same VM path), ``{path: <a file
 of the scenario's data folder>}`` (``gold/x.xlsx``), a bare such path, ``{library: <a file of the shared
 media library>}`` (``audio/voice/x.wav``), or ``{vm: <path>}`` (a final file)."""
        if to in (None, "start"):
            if not vm_path:
                raise SpecError("to: start needs the part's file")
            p = self.start.file(vm_path)
            if p is None:
                raise SpecError("%s is not one of the scenario's start files, so it has no start state" % vm_path)
            self.ev.source("truth", "%s at the start of the call" % vm_path, p)
            return p
        if isinstance(to, str):
            to = {"path": to}
        if isinstance(to, dict) and to.get("vm"):
            return self.must(to["vm"])
        if isinstance(to, dict) and to.get("library"):
            p = self.world / "data" / "media" / "library" / str(to["library"])
            if not p.exists():
                raise SpecError("the library file %s does not exist (data/media/library)" % to["library"])
            self.ev.source("truth", "the media library's %s" % to["library"], p)
            return p
        if isinstance(to, dict) and to.get("path"):
            p = self.start.local(str(to["path"]))
            if not p.exists():
                raise SpecError("the reference %s does not exist in the scenario's data" % to["path"])
            self.ev.source("truth", "the scenario's %s" % to["path"], p)
            return p
        raise SpecError("to must be start, a data file ({path}) or a final file ({vm}), got %r" % (to,))

    def setting(self, *keys: str, default: Any = None) -> Any:
        cur: Any = self.config
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur


# ------------------------------------------------------------------ needs helpers
def file_needs(*keys: str):
    """A needs function: the VM files named by these parameters (a path, a list of paths, or entries
 ``{match:...}`` naming the newest file a folder listing picks, media.path_needs)."""
    def needs(spec: dict, scen: dict) -> list:
        out = []
        for k in keys:
            v = spec.get(k)
            if isinstance(v, dict) and "match" not in v:
                v = v.get("vm")
            for p in (v if isinstance(v, list) else [v]):
                if isinstance(p, str) and p.startswith("/"):
                    out.append(Need("file", path=p))
                elif isinstance(p, dict) and "match" in p:
                    from .checks.media import path_needs

                    out += path_needs(p, scen)
        return out
    return needs


def combine(*fns):
    def needs(spec: dict, scen: dict) -> list:
        return [n for f in fns for n in f(spec, scen)]
    return needs


def param(spec: dict, key: str, kind: Any = None, default: Any = ...) -> Any:
    if key not in spec:
        if default is ...:
            raise SpecError("needs %s" % key)
        return default
    v = spec[key]
    if kind is not None and not isinstance(v, kind):
        raise SpecError("%s must be %s, got %r" % (key, getattr(kind, "__name__", kind), v))
    return v


# ------------------------------------------------------------------ workbooks
_WB: dict = {}


def workbook(path: Path, data_only: bool = True):
    import openpyxl

    key = (str(path), Path(path).stat().st_mtime_ns, data_only)
    if key not in _WB:
        if len(_WB) > 32:
            _WB.clear()
        try:
            _WB[key] = openpyxl.load_workbook(path, data_only=data_only)
        except Exception as e:  # noqa: BLE001 - an unreadable result file is a no, not a crash
            raise Fail("%s cannot be read as a workbook (%s: %s)" % (Path(path).name, type(e).__name__, e))
    return _WB[key]


def sheet_of(wb: Any, spec: dict, which: str = "the file") -> Any:
    """The sheet a part names: ``sheet`` (its name) or ``sheet_index`` (0 the first); the first sheet otherwise."""
    if spec.get("sheet") is not None:
        name = str(spec["sheet"])
        if name not in wb.sheetnames:
            raise Fail("%s has no sheet %r (sheets %s)" % (which, name, wb.sheetnames))
        return wb[name]
    i = int(spec.get("sheet_index", 0))
    if i >= len(wb.worksheets):
        raise Fail("%s has no sheet %d (sheets %s)" % (which, i + 1, wb.sheetnames))
    return wb.worksheets[i]


def header_column(ws: Any, header: str) -> Optional[Any]:
    """The row-1 cell whose text is ``header`` (case and outer spaces ignored)."""
    for c in ws[1]:
        if c.value is not None and norm_text(c.value) == norm_text(header):
            return c
    return None


# ------------------------------------------------------------------ comparing values
def norm_text(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v)).strip().lower() if v is not None else ""


def compare_flags(spec: dict) -> set:
    """``compare``: a list or a comma-separated text of flags: ``text`` (compare as text), ``trimmed`` (outer spaces
 aside), ``case-insensitive`` (any case), ``number`` (as numbers, within ``tolerance``)."""
    c = spec.get("compare")
    if c is None:
        return set()
    toks = c if isinstance(c, list) else re.split(r"\s*,\s*", str(c))
    out = set()
    for t in toks:
        t = str(t).strip().lower().replace("_", "-").replace(" ", "-")
        if t in ("text", "trimmed", "number"):
            out.add(t)
        elif t in ("case-insensitive", "any-case", "ignore-case"):
            out.add("case-insensitive")
        elif t:
            raise SpecError("compare flag %r is not text, trimmed, case-insensitive or number" % t)
    return out


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def as_text(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    return "" if v is None else str(v)


def same_value(a: Any, b: Any, flags: set = frozenset(), tol: float = 0.0) -> bool:
    """SheetsWorld's ``same_value`` with the compare flags: empty equals empty; numbers within ``tol`` (unless
 ``text``); else text, trimmed and case-folded as the flags say (trimmed by default, as SheetsWorld)."""
    if a in (None, "") and b in (None, ""):
        return True
    if "text" not in flags and _num(a) and _num(b):
        return math.isclose(float(a), float(b), rel_tol=0, abs_tol=max(tol, 1e-9))
    sa, sb = as_text(a), as_text(b)
    sa, sb = sa.strip(), sb.strip()
    if "case-insensitive" in flags:
        sa, sb = sa.lower(), sb.lower()
    return sa == sb


def rx(pattern: str, what: str = "pattern") -> re.Pattern:
    try:
        return re.compile(pattern)
    except (re.error, TypeError) as e:
        raise SpecError("%s %r does not compile: %s" % (what, pattern, e))


def cell_range(ws: Any, rng: str) -> list:
    try:
        cells = ws[rng]
    except (ValueError, KeyError) as e:
        raise SpecError("%r is not a range: %s" % (rng, e))
    if not isinstance(cells, tuple):
        return [cells]
    if cells and not isinstance(cells[0], tuple):
        return list(cells)
    return [c for row in cells for c in row]
