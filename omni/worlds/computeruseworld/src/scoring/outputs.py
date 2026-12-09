# declared outputs (the yaml's optional outputs: key): content-first lookup of the agent's saved files and the separate name check
"""Declared outputs: the files a scenario asks the agent to make, found by what is in them, named apart.

**Plain version.** A scenario may list the files the user asks for (``outputs:``): which stage makes each, its type,
the name the user said and the folder. After the call the scorer looks for each one by content first: every file of
the right type the agent saved (the exact path, a same-folder spelling twin, the saved-files ledger, and any new file
of that type in the home folder) is tried in the stage's own check, and the first whose content passes is credited.
So a file saved as "mock results final.pdf", or saved to Desktop instead of Documents, still passes the stage. Then a
separate name check says whether its name matches (ignoring case, spacing and punctuation, or a listed variant) and
whether its folder matches. The name check is reported beside the stage and never fails it, unless the output says
``rename_is_task: true`` (the stage is the rename itself).

Like a teacher marking homework: the answer is marked on what it says, and "you wrote your name in the wrong corner"
is a separate remark, unless the exercise was writing your name.

**One line:** the work is found by what is in it; the name is a separate, reported remark.

The yaml (top level, optional)::

 outputs:
 - {id: ST3_pdf, stage: ST3, type: pdf, name: Mock results.pdf, folder: /home/user/Documents}
 - {id: ST1_rename, stage: ST1, type: py, name: loader.py, folder: ~/projects/x, rename_is_task: true,
 variants: [load.py]}

A ``command_output`` check reads a declared output through the placeholder ``{{output:<id>}}``: the collector runs
the command once per candidate file (the path shell-quoted in place of the placeholder, ``''`` when there is none) and
the scorer reads the run of the candidate it credits. No ``outputs`` key: every function here is a no-op and the
scorer behaves as before.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shlex
from typing import Any, Iterable, Optional

from . import ledger as L

HOME = "/home/user"
OUTPUT_KEYS = ("id", "stage", "type", "name")
OUTPUT_OPTIONAL = ("variants", "folder", "rename_is_task")
NOT_ASKED = "*"   # scoring fix: in variants, the user never says this output's name (name_check)
PLACEHOLDER = re.compile(r"\{\{output:([A-Za-z0-9_.-]+)\}\}")
MAX_CANDIDATES = 6           # per output, at collection and in the content-first search
MAX_ASSIGNMENTS = 36         # per stage: the product of its outputs' candidates is cut here
SWEEP_MAX_FILES = 40         # new files of the declared types fetched by the home sweep
SWEEP_MAX_BYTES = 200 * 1024 * 1024
BASELINE_VM = "/tmp/cuw_home_baseline.tsv"   # the post-setup home listing, written by bridge.harness.harness_setup


# ------------------------------------------------------------------ the declared list
def expand_folder(folder: Any) -> Optional[str]:
    if not isinstance(folder, str) or not folder.strip():
        return None
    f = folder.strip()
    if f == "~" or f.startswith("~/"):
        f = HOME + f[1:]
    return os.path.normpath(f) if f.startswith("/") else None


def declared(scenario: Optional[dict]) -> list[dict]:
    """The scenario's outputs, each with ``path`` (folder/name, None without a folder) and ``folder`` expanded."""
    out = []
    for o in (scenario or {}).get("outputs") or []:
        if not isinstance(o, dict) or not o.get("id"):
            continue
        folder = expand_folder(o.get("folder"))
        name = str(o.get("name") or "")
        if name.startswith("/") or name.startswith("~"):
            folder, name = folder or expand_folder(os.path.dirname(name)), os.path.basename(name)
        d = dict(o, name=name, folder=folder, type=str(o.get("type") or L.ext_family(name)).lower().lstrip("."))
        d["path"] = os.path.join(folder, name) if folder and name else None
        out.append(d)
    return out


def of_stage(scenario: Optional[dict], stage_id: Any) -> list[dict]:
    return [o for o in declared(scenario) if o.get("stage") == stage_id]


def type_ok(path: str, typ: str) -> bool:
    fam = L.ext_family(path)
    return bool(fam) and fam == L.EXT_SYNONYMS.get(typ, typ)


# ------------------------------------------------------------------ the name check
def name_key(name: str) -> str:
    """Case, spacing and punctuation out, the extension in its canonical spelling: ``Mock-results (1).PDF`` is
 ``mockresults1.pdf``."""
    stem, ext = L.split_ext(os.path.basename(str(name)))
    return re.sub(r"[\W_]+", "", stem).casefold() + "." + L.EXT_SYNONYMS.get(ext, ext)


def name_check(o: dict, actual: Optional[str], how: str = "") -> dict:
    """The name and folder verdicts of one declared output on the file credited for it (``actual``)."""
    row = {"output": o.get("id"), "stage": o.get("stage"), "expected_name": o.get("name"),
           "expected_folder": o.get("folder"), "actual": actual, "found_by": how,
           "rename_is_task": bool(o.get("rename_is_task"))}
    if not actual:
        row.update(name_ok=None, folder_ok=None, name="no file")
        return row
    # scoring fix ("check the name separately, and only where the user actually said a
    # name"): a variant "*" marks an output whose name and folder the user never says (a regression test file the
    # agent names itself): the file is still found by content, and its name check is "not asked", never a remark
    if NOT_ASKED in [str(v) for v in o.get("variants") or []]:
        row.update(name_ok=None, folder_ok=None, name="not asked")
        return row
    base = os.path.basename(actual)
    ext = L.split_ext(o.get("name") or "")[1]
    wants = [o.get("name") or ""] + [str(v) for v in o.get("variants") or []]
    keys = {name_key(w if L.split_ext(w)[1] else "%s.%s" % (w, ext)) for w in wants if w}
    exact = base == o.get("name") or base in [str(v) for v in o.get("variants") or []]
    name_ok = exact or name_key(base) in keys
    folder_ok = None if not o.get("folder") else os.path.normpath(os.path.dirname(actual)) == o["folder"]
    row.update(name_ok=name_ok, folder_ok=folder_ok,
               name="exact" if exact else ("close" if name_ok else "wrong"))
    return row


def rename_held(rows: Iterable[dict]) -> Optional[bool]:
    """False when an output whose task is the rename has a wrong name or folder (or no file)."""
    rr = [r for r in rows if r.get("rename_is_task")]
    if not rr:
        return None
    return all(r.get("name_ok") is True and r.get("folder_ok") is not False for r in rr)


# ------------------------------------------------------------------ placeholders in commands
def placeholders(command: Any) -> list[str]:
    text = command if isinstance(command, str) else json.dumps(command)
    return sorted(set(PLACEHOLDER.findall(text or "")))


def substitute(command: Any, paths: dict) -> Any:
    """``{{output:<id>}}`` -> the shell-quoted path (``''`` for none); a list command gets the bare path."""
    if isinstance(command, str):
        return PLACEHOLDER.sub(lambda m: shlex.quote(paths[m.group(1)]) if paths.get(m.group(1)) else "''", command)
    if isinstance(command, list):
        return [PLACEHOLDER.sub(lambda m: paths.get(m.group(1)) or "", str(x)) if isinstance(x, str) else x
                for x in command]
    return command


# ------------------------------------------------------------------ candidates
def _skipped(path: str) -> bool:
    from .bundle import hidden, skipped_cache

    return skipped_cache(path) or hidden(path)


def candidate_order(o: dict, *, exists: Iterable[str], saved: list[dict], sweep: Iterable[str],
                    named: Iterable[str] = ()) -> list[str]:
    """The files that may hold output ``o``, best first: the exact path, a same-folder twin by the name key, the
 ledger's files of the type (this stage first, the last saved first), then new home files of the type. Paths
 the scenario names for something else (start files, other outputs) are never candidates."""
    typ = o.get("type") or ""
    exp = o.get("path")
    blocked = set(named) - {exp}
    out: list[str] = []

    def add(p: Optional[str]) -> None:
        if p and p not in out and p not in blocked and type_ok(p, typ):
            out.append(p)

    exists = list(exists)
    if exp and exp in exists:
        add(exp)
    if exp:
        for p in sorted(exists):
            if os.path.dirname(p) == o.get("folder") and name_key(p) == name_key(exp):
                add(p)
    files = [f for f in saved if f.get("path")]
    for tier in ([f for f in files if f.get("stage") == o.get("stage")], files):
        for f in sorted(tier, key=lambda x: float(x.get("t") or 0), reverse=True):
            add(f["path"])
    for p in sorted(sweep):
        add(p)
    return out[:MAX_CANDIDATES]


def named_paths(scenario: dict) -> set:
    """Start files and the other outputs' expected paths: files that mean something else."""
    out = {str(f.get("dst")) for f in (scenario.get("start") or {}).get("files") or [] if isinstance(f, dict)
           and f.get("dst")}
    out |= {o["path"] for o in declared(scenario) if o.get("path")}
    return out


def assignments(stage_outputs: list[dict], cands: dict) -> list[dict]:
    """{output id: candidate path} maps to try, in order (each output's best candidate first), cut at MAX_ASSIGNMENTS;
 an output with no candidate is left out of the maps. Two outputs never share one file."""
    ids = [o["id"] for o in stage_outputs if not o.get("rename_is_task") and cands.get(o["id"])]
    if not ids:
        return []
    out = []
    for combo in itertools.product(*[cands[i] for i in ids]):
        if len(set(combo)) < len(combo):
            continue
        out.append(dict(zip(ids, combo)))
        if len(out) >= MAX_ASSIGNMENTS:
            break
    return out


# ------------------------------------------------------------------ collection (live VM)
def home_sweep(vm: Any, types: set) -> tuple[list[tuple[str, int]], Optional[str]]:
    """[(path, bytes)] of files under /home/user of the given types that are new or changed since the post-setup
 listing (``BASELINE_VM``), and an error; ([], reason) when there is no baseline (nothing is guessed)."""
    if not types:
        return [], None
    exts = sorted({t for t in types} | {k for k, v in L.EXT_SYNONYMS.items() if v in types})
    script = (
        "B=%s; [ -f \"$B\" ] || { echo NOBASELINE; exit 0; }; "
        "find /home/user -xdev -type f \\( %s \\) -printf '%%s\\t%%T@\\t%%p\\n' 2>/dev/null | "
        "awk -F'\\t' 'NR==FNR{seen[$3]=$1\"\\t\"$2; next} !(($3) in seen) || seen[$3]!=$1\"\\t\"$2' \"$B\" - ; true"
        % (BASELINE_VM, " -o ".join("-iname %s" % shlex.quote("*." + e) for e in exts)))
    rep = vm.execute(script, True)
    text = str(rep.get("output") or "")
    if text.strip().startswith("NOBASELINE"):
        return [], "no post-setup home listing on the VM (%s)" % BASELINE_VM
    out = []
    for ln in text.splitlines():
        parts = ln.split("\t", 2)
        if len(parts) == 3 and parts[0].isdigit() and not _skipped(parts[2]):
            out.append((parts[2], int(parts[0])))
    return out, None


def collect_outputs(scenario: dict, record: Any, vm: Any, w: Any) -> dict:
    """At collection: the candidates of every declared output, fetched, under ``manifest["outputs"]``; returns
 {output id: [candidate paths]}. Never raises: an error goes to ``manifest["outputs_error"]``."""
    outs = declared(scenario)
    if not outs:
        return {}
    res: dict = {}
    try:
        from pathlib import Path

        stage_ids = [s.get("id") for s in scenario.get("stages") or []]
        try:
            saved = L.derive_record(Path(record), stage_ids).get("files") or []
        except Exception:  # noqa: BLE001 - an old or partial record: no ledger candidates
            saved = []
        types = {o["type"] for o in outs if o.get("type")}
        sweep, err = home_sweep(vm, types)
        total, kept = 0, []
        for p, n in sweep:
            if len(kept) >= SWEEP_MAX_FILES or total + n > SWEEP_MAX_BYTES:
                break
            kept.append(p)
            total += n
        # what exists at each expected path and in each expected folder (one listing per folder)
        exists: set = set()
        for folder in sorted({o["folder"] for o in outs if o.get("folder")}):
            rep = vm.execute(["ls", "-1A", folder], False)
            if rep.get("returncode") in (0, None):
                exists |= {os.path.join(folder, x) for x in str(rep.get("output") or "").splitlines() if x}
        named = named_paths(scenario)
        man = {}
        for o in outs:
            c = candidate_order(o, exists=exists, saved=saved, sweep=kept, named=named)
            res[o["id"]] = c
            man[o["id"]] = {"expected": o.get("path"), "stage": o.get("stage"), "type": o.get("type"),
                            "candidates": c}
        w.manifest["outputs"] = man
        w.manifest["home_sweep"] = {"files": kept, "error": err}
        for p in sorted({p for c in res.values() for p in c}):
            if (w.manifest["files"].get(p) or {}).get("stored"):
                continue
            try:
                w.put_file(p, vm.fetch(p))
            except Exception as e:  # noqa: BLE001
                w.put_file(p, None, error="%s: %s" % (type(e).__name__, e))
    except Exception as e:  # noqa: BLE001 - the outputs are a bonus; the plan's own collection goes on
        w.manifest["outputs_error"] = "%s: %s" % (type(e).__name__, e)
    return res


def run_output_command(command: Any, shell: bool, cands: dict, vm: Any, w: Any) -> None:
    """A command with ``{{output:<id>}}``: run once per candidate of its (first) output, each reply under
 ``manifest["output_commands"][key][path]``; the plain key gets the best candidate's run (``''`` when none)."""
    from .state import command_key

    ids = placeholders(command)
    best = {i: (cands.get(i) or [None])[0] for i in ids}
    key = command_key(command, shell)
    runs = {}
    first = ids[0] if ids else None
    for p in (cands.get(first) or [])[:MAX_CANDIDATES] if first else []:
        try:
            runs[p] = vm.execute(substitute(command, dict(best, **{first: p})), shell)
        except Exception as e:  # noqa: BLE001
            runs[p] = {"error": "%s: %s" % (type(e).__name__, e)}
    try:
        top = runs.get(best.get(first)) if first and best.get(first) in runs else vm.execute(
            substitute(command, best), shell)
    except Exception as e:  # noqa: BLE001
        top = {"error": "%s: %s" % (type(e).__name__, e)}
    w.put_command(command, shell, top)
    w.manifest["commands"][key]["output_paths"] = best
    w.manifest.setdefault("output_commands", {})[key] = {
        p: {"output": r.get("output"), "returncode": r.get("returncode"), "error": r.get("error")}
        for p, r in runs.items()}


def command_for(state: Any, command: Any, shell: bool, pins: dict) -> Optional[dict]:
    """The stored run of a placeholder command for the pinned candidate (None: use the plain run)."""
    from .state import command_key

    ids = placeholders(command)
    if not ids or not pins.get(ids[0]):
        return None
    runs = (state.manifest.get("output_commands") or {}).get(command_key(command, shell)) or {}
    r = runs.get(pins[ids[0]])
    return dict(r, command=command, shell=shell) if r is not None else None


def candidates_from_state(scenario: dict, o: dict, state: Any) -> list[str]:
    """At scoring: the collector's candidates for ``o`` (manifest ``outputs``), else (an older record) those the
 collected files and the ledger allow; only stored files."""
    rec = ((state.manifest.get("outputs") or {}).get(o["id"]) or {}).get("candidates")
    if rec is None:
        files = state.manifest.get("files") or {}
        rec = candidate_order(o, exists=[k for k, e in files.items() if e.get("stored")],
                              saved=state.saved_files(), sweep=(), named=named_paths(scenario))
    return [p for p in rec if (state.entry(p) or {}).get("stored")]
