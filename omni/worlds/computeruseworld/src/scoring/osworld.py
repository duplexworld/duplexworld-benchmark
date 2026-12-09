# by: osworld parts: OSWorld's getters at collection, its metrics at scoring, unchanged, in its venv
"""A stage part ``{by: osworld, func, result, expected, options[, conj]}`` is an OSWorld evaluator block, run the
way ``DesktopEnv.evaluate`` runs it, with OSWorld's own code (``osworld_driver.py`` in OSWorld's venv):

- **at collection** (live VM): each getter that reads the VM (``vm_file``, ``vm_command_line``, and every other
 type except the local ones) runs as OSWorld's ``get_<type>`` against the VM, its files cached under
 ``post/collected/osworld/<part key>/``, its value stored in the manifest;
- **at scoring** (offline): the local getters run too (``local_file``, ``rule``; and ours, ``scenario_file``: a file
 under ``data/scenarios/<id>/``, copied in as ``local_file`` would, so a test suite finds the files next to it),
 then the metric(s) on the values, combined as DesktopEnv does (``conj`` and or or).

A part passes when OSWorld's score is 1.0. The note names each metric's score (and an error when one raised).
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from .registry import Outcome

WORLD = Path(__file__).resolve().parents[2]
HARNESS = Path(os.environ.get("DWO_HARNESS", WORLD.parent.parent / "harness"))
OSWORLD_ROOT = Path(os.environ.get("CALC_OSWORLD_ROOT", HARNESS / "third_party" / "OSWorld"))
OSWORLD_PY = os.environ.get("CALC_OSWORLD_PYTHON") or str(Path(os.environ.get("DWO_ROOT", WORLD.parent.parent)) / "var/envs/osworld-calc/bin/python")
DRIVER = Path(__file__).resolve().parent / "osworld_driver.py"
MARK = "@@cuw_osworld_driver_result@@"
LOCAL_GETTERS = ("local_file", "rule", "scenario_file")


@lru_cache(maxsize=2)
def exports(package: str) -> dict:
    """{name: module} of OSWorld's metrics or getters package (its __init__ read as text, nothing imported)."""
    p = OSWORLD_ROOT / "desktop_env" / "evaluators" / package / "__init__.py"
    out = {}
    if not p.is_file():
        return out
    for node in ast.parse(p.read_text()).body:
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
            for a in node.names:
                out[a.asname or a.name] = node.module
    return out


def _listify(part: dict) -> tuple[list, list, list, list, bool]:
    many = isinstance(part.get("func"), list)
    funcs = list(part["func"]) if many else [part.get("func")]
    n = len(funcs)

    def lst(key: str, default: Any) -> list:
        v = part.get(key, None)
        if v is None:
            return [default] * n
        if many:
            return list(v) if isinstance(v, list) else [v] * n
        return [v]
    return funcs, lst("result", None), lst("expected", None), lst("options", {}), many


FILE_GETTERS = ("vm_file", "local_file", "scenario_file", "cloud_file")


def cache_names(g: Any) -> list[str]:
    """The file names a file getter writes into the part's one cache folder (its ``dest``, or the path's base name
 where OSWorld's getter falls back to it), one per file of a ``multi`` getter."""
    if not isinstance(g, dict) or g.get("type") not in FILE_GETTERS:
        return []
    paths = g.get("path") if isinstance(g.get("path"), list) else [g.get("path")]
    dests = g.get("dest") if isinstance(g.get("dest"), list) else [g.get("dest")] * len(paths)
    return [str(d) if d else os.path.basename(str(p or "")) for p, d in zip(paths, dests)]


def lint_osworld(part: dict) -> list[str]:
    out = []
    allowed = {"by", "func", "conj", "result", "expected", "options", "reads", "what", "label", "note", "why", "evidence_truth",
               "diagnostic"}
    if set(part) - allowed:
        out.append("by: osworld takes %s, not %s" % (sorted(allowed), sorted(set(part) - allowed)))
    if not part.get("func"):
        return out + ["by: osworld names func"]
    funcs, results, expecteds, options, many = _listify(part)
    mets, gets = exports("metrics"), exports("getters")
    for f in funcs:
        if mets and f not in mets:
            out.append("OSWorld has no metric %r" % f)
    if many and not all(len(x) == len(funcs) for x in (results, expecteds, options)):
        out.append("a list of funcs needs result, expected and options lists of the same length")
    for g in results + expecteds:
        if g is None:
            continue
        if not isinstance(g, dict) or not g.get("type"):
            out.append("a getter is a mapping with a type, got %r" % (g,))
        elif g["type"] != "scenario_file" and gets and "get_%s" % g["type"] not in gets:
            out.append("OSWorld has no getter get_%s" % g["type"])
    if part.get("reads") and set(part["reads"] if isinstance(part["reads"], list) else [part["reads"]]) != {"final state"}:
        out.append("by: osworld reads the final state")
    if part.get("conj") not in (None, "and", "or"):
        out.append("conj is and or or")
    # OSWorld runs every getter of a part into one cache folder, results first: an expected file with a result's
    # name overwrites the fetched result, and the metric then compares the gold with itself (always a pass)
    got = {n for g in results for n in cache_names(g)}
    clash = sorted(got & {n for g in expecteds for n in cache_names(g)})
    if clash:
        out.append("the expected getter writes %s, the name the result was fetched as, so OSWorld's cache would "
                   "overwrite the result with the gold (always a pass): give the expected getter its own dest" % clash)
    return out


def run_driver(jobs: list[dict], timeout: int = 900) -> dict:
    if not jobs:
        return {}
    env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONPATH=str(OSWORLD_ROOT))
    env.setdefault("TMPDIR", "var/tmp")
    proc = subprocess.run([OSWORLD_PY, "-s", str(DRIVER), str(OSWORLD_ROOT)], input=json.dumps({"jobs": jobs}),
                          capture_output=True, text=True, env=env, timeout=timeout)
    if proc.returncode != 0 or MARK not in proc.stdout:
        raise RuntimeError("OSWorld driver failed (rc %s): %s" % (proc.returncode, proc.stderr[-800:]))
    return json.loads(proc.stdout.rsplit(MARK, 1)[1])


def _stored(value: Any, cache: Path, root: Path) -> Any:
    """A getter value with paths inside the cache folder written as {"stored": <path relative to root>}."""
    if isinstance(value, list):
        return [_stored(v, cache, root) for v in value]
    if isinstance(value, str) and value.startswith(str(cache)) and os.path.exists(value):
        return {"stored": os.path.relpath(value, root)}
    return value


SLOT_BASE = {"server": 15100, "chromium_port": 19300, "vlc_port": 18200}   # docs/VM.md, section 2


def vm_ports(vm: Any) -> dict:
    """The host ports OSWorld's getters need besides the server's: the VM's own ``chromium_port`` and ``vlc_port``
 when it has them, else slot rule (slot = the server's port minus 15100; DevTools 19300 + slot, VLC
 18200 + slot); without them for a server outside the slots (``collect_osworld`` then refuses the getters that
 read those ports)."""
    from urllib.parse import urlsplit

    out = {k: getattr(vm, k) for k in ("chromium_port", "vlc_port") if getattr(vm, k, None)}
    try:
        port = urlsplit(str(getattr(vm, "base_url", "") or "")).port
    except ValueError:
        port = None
    if port and 21 <= port - SLOT_BASE["server"] <= 29:
        slot = port - SLOT_BASE["server"]
        out.setdefault("chromium_port", SLOT_BASE["chromium_port"] + slot)
        out.setdefault("vlc_port", SLOT_BASE["vlc_port"] + slot)
    out["vm_machine"] = getattr(vm, "vm_machine", None) or "x86_64"
    return out


# OSWorld's getters that read the VM's Chrome DevTools or VLC web port (from getters/chrome.py and vlc.py at b138d34;
# tests/test_scoring_loop3.py re-derives the lists from the source so they cannot drift)
PORT_GETTERS = {
    "chromium_port": ("info_from_website", "chrome_appearance_mode_ui", "page_info", "open_tabs_info",
                      "active_tab_info", "active_tab_url_and_body_text", "pdf_from_url", "chrome_saved_address",
                      "number_of_search_results", "active_tab_html_parse", "gotoRecreationPage_and_get_html_content"),
    "vlc_port": ("vlc_playing_info",),
}


def collect_osworld(scenario: dict, writer: Any, vm: Any) -> None:
    """Run every VM-reading getter of every by: osworld part against the live VM (OSWorld's getters, unchanged). A
 getter that reads Chrome's or VLC's port on a VM whose port is unknown (not a slot, no port given) is refused with
 an error: OSWorld's defaults 9222 and 8080 would read whatever listens on the host."""
    from .evaluate import all_parts

    jobs, where = [], {}
    ports = vm_ports(vm)
    refused: dict = {}
    for item, _role, part, key in all_parts(scenario, with_keys=True):
        if part.get("by") != "osworld":
            continue
        funcs, results, expecteds, _o, _m = _listify(part)
        cache = writer.root / "osworld" / key
        for side, getters in (("result", results), ("expected", expecteds)):
            for i, g in enumerate(getters):
                if not isinstance(g, dict) or g.get("type") in LOCAL_GETTERS:
                    continue
                jid = "%s|%s|%d" % (key, side, i)
                where[jid] = (key, side, i, cache)
                need = next((port for port, names in PORT_GETTERS.items() if g["type"] in names), None)
                if need and not ports.get(need):
                    refused[jid] = {"error": "get_%s needs the VM's %s, which is unknown for %s (not a ComputerUseWorld "
                                             "slot, none given); OSWorld's default would read the host's" % (
                                                 g["type"], need, getattr(vm, "base_url", "the VM"))}
                    continue
                jobs.append({"id": jid, "kind": "getter", "type": g["type"], "config": g,
                             "env": dict(ports, base_url=vm.base_url, cache_dir=str(cache))})
    if not where:
        return
    out = dict(run_driver(jobs) if jobs else {}, **refused)
    vals: dict = {}
    for jid, (key, side, i, cache) in where.items():
        r = out.get(jid) or {"error": "no answer from the driver"}
        slot = vals.setdefault(key, {"result": {}, "expected": {}})
        slot[side][str(i)] = {"error": r["error"]} if "error" in r else {
            "value": _stored(r.get("value"), cache, writer.root)}
    for key, v in vals.items():
        writer.put_osworld(key, v)


def prepare(part: dict, key: str, state: Any, start: Any, tmp: Path) -> tuple[Optional[dict], Optional[Outcome]]:
    """The evaluate job for one part (or an Outcome when its getters cannot give values). The part's collected cache
 folder is copied to a temporary one, where the local getters put their files too, as OSWorld's one cache_dir."""
    from .state import NotCollected

    funcs, results, expecteds, options, many = _listify(part)
    work = tmp / key
    try:
        got = state.osworld(key) if any(isinstance(g, dict) and g.get("type") not in LOCAL_GETTERS
                                        for g in results + expecteds) else {"result": {}, "expected": {}}
    except NotCollected as e:
        return None, Outcome(None, "not collected: %s" % e)
    src = Path(state.root) / "osworld" / key
    if src.is_dir():
        shutil.copytree(src, work, dirs_exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    def value(side: str, i: int, g: Any) -> tuple[Any, Optional[str]]:
        if g is None:
            return None, None
        t = g.get("type")
        if t == "rule":
            return g.get("rules"), None
        if t in ("local_file", "scenario_file"):
            p = Path(g["path"])
            if not p.is_absolute():
                p = start.local(str(g["path"])) if t == "scenario_file" else (
                    WORLD / p if (WORLD / p).exists() else start.local(str(g["path"])))
            if not p.exists():
                return None, "the %s %s does not exist" % (t, g["path"])
            dest = work / g.get("dest", p.name)
            if p.is_dir():
                shutil.copytree(p, dest, dirs_exist_ok=True)
            else:
                shutil.copyfile(p, dest)
            return str(dest), None
        e = (got.get(side) or {}).get(str(i))
        if e is None:
            return None, "the %s getter %d was not collected" % (side, i)
        if "error" in e:
            return None, "OSWorld's get_%s failed at collection: %s" % (t, e["error"])
        return _rebase(state.resolve(e.get("value")), src, work), None

    res, exp = [], []
    for i, g in enumerate(results):
        v, err = value("result", i, g)
        if err:   # a getter that raised or was never run: the state is unknown, never a no (a missing file is None)
            return None, Outcome(None, "not collected: %s" % err)
        res.append(v)
    for i, g in enumerate(expecteds):
        v, err = value("expected", i, g)
        if err:
            return None, Outcome(None, "spec or collection error: %s" % err)
        exp.append(v)
    renames = {}
    if ((getattr(start, "scenario", None) or {}).get("evaluation") or {}).get("sheets_by_position"):
        # SheetsWorld's expected_for: the answer key OSWorld compares with carries the result's sheet names, position
        # by position, when the agent renamed a sheet (a useful addition's payoff must not fail the diagnostic; INT)
        for i, (r, e) in enumerate(zip(res, exp)):
            if _is_xlsx(r) and _is_xlsx(e):
                out, rn = expected_for(Path(r), Path(e), work)
                exp[i] = str(out)
                renames.update(rn)
    job = {"kind": "evaluate", "func": funcs if many else funcs[0], "conj": part.get("conj", "and"),
           "result": res if many else res[0],
           "expected": (exp if many else exp[0]) if any(g is not None for g in expecteds) else None,
           "options": options if many else options[0]}
    if renames:
        job["renamed"] = renames
    return job, None


# ------------------------------------------------------------------ sheets found by position (SheetsWorld's, verbatim)
def _is_xlsx(v: Any) -> bool:
    return isinstance(v, str) and v.lower().endswith((".xlsx", ".xlsm")) and os.path.isfile(v)


def sheet_names(p: Path) -> list[str]:
    import openpyxl

    wb = openpyxl.load_workbook(p, read_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def qsheet(name: str) -> str:
    """A sheet name as a reference writes it: quoted when it holds anything but letters, digits, _ and ."""
    import re

    return name if re.fullmatch(r"[A-Za-z_][\w.]*", name) else "'%s'" % name.replace("'", "''")


def renamed_copy(src: Path, dst: Path, renames: dict[str, str]) -> None:
    """A copy of xlsx ``src`` with sheets renamed (``renames``: {old: new}) as LibreOffice writes a rename: the name in
 xl/workbook.xml, and every reference to it in the charts, the defined names and the cell formulas (SheetsWorld's
 scripts/evaluate.py ``renamed_copy``, unchanged)."""
    import re
    import zipfile

    def xml(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "&apos;").replace('"', "&quot;")

    def ref(old: str) -> "re.Pattern":
        o = "(?:%s|%s)" % (re.escape(old), re.escape(xml(old)))
        return re.compile(r"(?:&apos;%s&apos;|'%s'|(?<![\w.'])%s)!" % (o, o, o))

    marks = {old: "\x00%d\x00" % i for i, old in enumerate(renames)}
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zo:
        for info in zi.infolist():
            data = zi.read(info.filename)
            name = info.filename
            if name == "xl/workbook.xml" or re.fullmatch(r"xl/(charts/chart|worksheets/sheet)\d+\.xml", name):
                text = data.decode("utf-8")
                for old, mark in marks.items():
                    if name == "xl/workbook.xml":
                        text = re.sub(r'(<sheet\b[^>]*\bname=")%s(")' % re.escape(xml(old)),
                                      lambda m: m.group(1) + mark + m.group(2), text)
                    text = ref(old).sub(lambda m: mark + "!", text)
                for old, mark in marks.items():
                    new = renames[old]
                    text = text.replace('name="%s"' % mark, 'name="%s"' % xml(new)).replace(mark + "!", xml(qsheet(new)) + "!")
                data = text.encode("utf-8")
            zo.writestr(info, data)


def expected_for(result: Path, expected: Path, tmp: Path) -> tuple[Path, dict]:
    """``expected`` itself, or a copy whose sheets carry the result's names, position by position, when any differs."""
    renames = {w: g for w, g in zip(sheet_names(expected), sheet_names(result)) if g != w}
    if not renames:
        return expected, {}
    out = tmp / ("renamed_%s" % expected.name)
    renamed_copy(expected, out, renames)
    return out, renames


def _rebase(value: Any, src: Path, work: Path) -> Any:
    if isinstance(value, list):
        return [_rebase(v, src, work) for v in value]
    if isinstance(value, str) and value.startswith(str(src)):
        return str(work) + value[len(str(src)):]
    return value


def outcome(part: dict, r: dict) -> Outcome:
    if "error" in r:
        return Outcome(False, "OSWorld's code could not run: %s" % r["error"], {"osworld": r})
    each = ", ".join("%s %s%s" % (m["func"], m["score"], " (raised %s)" % m["error"] if m.get("error") else "")
                     for m in r.get("metrics") or [])
    ok = float(r.get("score", 0.0)) == 1.0
    return Outcome(ok, "OSWorld %s: %s" % (each or part.get("func"), r.get("score")), {"osworld": r})


def score_parts(items: list[tuple[str, dict]], state: Any, start: Any) -> dict[str, Outcome]:
    """Score every (key, by: osworld part) in one driver run."""
    out: dict[str, Outcome] = {}
    jobs = []
    with tempfile.TemporaryDirectory(prefix="cuw_osworld_", dir=os.environ.get("TMPDIR")) as tmp:
        for key, part in items:
            job, early = prepare(part, key, state, start, Path(tmp))
            if early is not None:
                out[key] = early
            else:
                jobs.append(dict(job, id=key))
        try:
            res = run_driver(jobs)
        except Exception as e:  # noqa: BLE001 - the driver itself failed: nothing decided
            for j in jobs:
                out[j["id"]] = Outcome(None, "OSWorld's driver failed: %s" % e)
            return out
        texts = _doc_texts(jobs)
        for j in jobs:
            part = dict(items)[j["id"]]
            o = outcome(part, res.get(j["id"]) or {"error": "no answer"})
            if j.get("renamed"):
                o.note += " (against the answer key with its sheets renamed like the result's: %s)" % ", ".join(
                    "%s to %s" % kv for kv in j["renamed"].items())
            try:
                o.extra["evidence"] = evidence(part, j, o, texts, start)
            except Exception as e:  # noqa: BLE001 - evidence never changes a verdict
                o.extra["evidence"] = {"rows": [], "error": "%s: %s" % (type(e).__name__, e)}
            out[j["id"]] = o
    for key, o in out.items():
        if "evidence" not in o.extra:
            from .evidence import Evidence

            o.extra["evidence"] = Evidence().to_dict(dict(items)[key], o.note, o.passed)
    return out


def _pairs(job: dict) -> list[tuple[int, Any, Any]]:
    many = isinstance(job["func"], list)
    res = job["result"] if many else [job["result"]]
    exp = job["expected"] if many and isinstance(job["expected"], list) else [job["expected"]] * len(res)
    return [(i, r, e) for i, (r, e) in enumerate(zip(res, exp))]


def _flat(v: Any) -> list:
    return [x for y in v for x in _flat(y)] if isinstance(v, list) else [v]


def _is_file(v: Any) -> bool:
    return isinstance(v, str) and os.path.isfile(v)


def _doc_texts(jobs: list[dict]) -> dict:
    """The text of every docx, pptx and pdf a job compares, read in OSWorld's venv (it has the readers)."""
    from .evidence import DOC_EXT

    paths = sorted({v for j in jobs for _i, r, e in _pairs(j) for v in _flat(r) + _flat(e)
                    if _is_file(v) and Path(v).suffix.lower() in DOC_EXT})
    if not paths:
        return {}
    try:
        got = run_driver([{"id": p, "kind": "extract_text", "file": p} for p in paths], timeout=300)
    except Exception:  # noqa: BLE001
        return {}
    return {p: (got.get(p) or {}).get("text") for p in paths}


def evidence(part: dict, job: dict, o: Outcome, texts: dict, start: Any = None) -> dict:
    """OSWorld's part side by side: each file the result getter fetched next to the expected getter's file (a
 workbook cell by cell, a text line by line, a document by its text), or the values and rules compared. With the
 part's ``evidence_truth`` (a scenario data file, read by no check; S3), the result file of the same name (else the
 first) is shown beside that file instead, for a part whose expected getter gives a test or rules, not a gold."""
    from .evidence import Evidence, files_side_by_side, short

    ev = Evidence("what OSWorld's result getter fetched", "what OSWorld's expected getter gave (the gold or rules)")
    funcs, results, expecteds, _o, _m = _listify(part)
    if part.get("evidence_truth") and start is not None:
        truth = start.local(str(part["evidence_truth"]))
        rs = [x for _i, r, _e in _pairs(job) for x in _flat(r) if _is_file(x)]
        mine = next((x for x in rs if Path(x).name == truth.name), rs[0] if rs else None)
        ev.labels(truth="the scenario's %s (evidence only; the verdict is OSWorld's)" % part["evidence_truth"])
        files_side_by_side(ev, "%s beside %s" % (Path(mine).name if mine else "(no result file)", truth.name),
                           Path(mine) if mine else None, truth if truth.is_file() else None,
                           doc_text=lambda p: texts.get(str(p)))
        for m in (o.extra.get("osworld") or {}).get("metrics") or []:
            ev.row("OSWorld %s score" % m.get("func"), m.get("score"), 1.0, float(m.get("score") or 0) == 1.0)
        return ev.to_dict(part, o.note, o.passed)
    metrics = (o.extra.get("osworld") or {}).get("metrics") or []
    show = _shown_alternatives(job, metrics)
    for (i, r, e), f, gr, ge in zip(_pairs(job), funcs, results, expecteds):
        if i not in show:
            continue
        tag = "%s" % f if len(funcs) == 1 else "%s (%d of %d)" % (f, i + 1, len(funcs))
        opts = _o[i] if isinstance(_o, list) and i < len(_o) and isinstance(_o[i], dict) else (
            _o if isinstance(_o, dict) else {})
        rules = [x for x in opts.get("rules") or [] if isinstance(x, dict)]
        if isinstance(gr, dict):
            ev.source("result", "get_%s %s" % (gr.get("type"), short(gr.get("path") or gr.get("command") or "", 160)))
        if isinstance(ge, dict):
            ev.source("truth", "get_%s %s" % (ge.get("type"), short(ge.get("path") or ge.get("rules") or "", 160)))
        rs, es = _flat(r), _flat(e)
        if any(_is_file(x) for x in rs) and any(_is_file(x) for x in es):
            for k, (a, b) in enumerate(zip(rs, es)):
                lab = tag if len(rs) == 1 else "%s file %d" % (tag, k + 1)
                pa, pb = Path(a) if _is_file(a) else None, Path(b) if _is_file(b) else None
                # the sheets the rules name, paired
                sheets = [(x["sheet_idx0"], x["sheet_idx1"]) for x in rules if "sheet_idx0" in x and "sheet_idx1" in x]
                files_side_by_side(ev, lab, pa, pb, doc_text=lambda p: texts.get(str(p)), sheets=sheets or None)
                if pa is not None and pb is not None:
                    _rule_objects_rows(ev, lab, pa, pb, [x for x in rules if x.get("type") in ("chart", "pivot_table")])
        else:
            ev.row(tag, [os.path.basename(x) if _is_file(x) else x for x in rs] if len(rs) > 1 else
                   (os.path.basename(rs[0]) if _is_file(rs[0]) else rs[0]),
                   e if e is not None else "(no expected value; options %s)" % short(job.get("options")), None)
    for k, m in enumerate(metrics):
        # one row per metric, numbered when several
        ev.row("OSWorld %s score%s" % (m.get("func"), " (%d of %d)" % (k + 1, len(metrics)) if len(metrics) > 1 else ""),
               m.get("score"), 1.0, float(m.get("score") or 0) == 1.0)
    return ev.to_dict(part, o.note, o.passed)


def _shown_alternatives(job: dict, metrics: list) -> set:
    """The metric indexes the evidence shows: all, except that alternatives over the very same files (a conj or of one
 rule written several ways) show only the one that scored best."""
    pairs = _pairs(job)
    if len(pairs) > 1 and job.get("conj") == "or" and len({json.dumps([r, e], default=str) for _i, r, e in pairs}) == 1:
        scores = [float(m.get("score") or 0) for m in metrics] or [0.0]
        return {max(range(len(scores)), key=lambda k: (scores[k], -k))}
    return {i for i, _r, _e in pairs}


def _rule_objects_rows(ev: Any, lab: str, a: Path, b: Path, rules: list) -> None:
    """For chart and pivot_table rules: each side's loaded charts or pivot fields (OSWorld's loaders), side by side."""
    if not rules or a.suffix.lower() not in (".xlsx", ".xlsm") or b.suffix.lower() not in (".xlsx", ".xlsm"):
        return
    from .evidence import short

    try:
        got = run_driver([{"id": str(k), "kind": "rule_objects", "result": str(a), "expected": str(b), "rule": r}
                          for k, r in enumerate(rules)], timeout=300)
    except Exception as e:  # noqa: BLE001 - evidence never changes a verdict
        ev.row("%s: the rules' %s (not loaded: %s)" % (lab, "charts or pivots", short(e, 80)), None, None, None)
        return
    for k, r in enumerate(rules):
        g = got.get(str(k)) or {}
        if "error" in g:
            ev.row("%s: %s rule %d" % (lab, r.get("type"), k + 1), g["error"], None, None)
            continue
        x, y = g.get("sheet_idx0") or {}, g.get("sheet_idx1") or {}
        ev.row("%s: %s on %s beside %s" % (lab, "the charts" if r.get("type") == "chart" else "the pivot table fields",
                                           x.get("sheet") or "(no sheet)", y.get("sheet") or "(no sheet)"),
               x.get("objects") or "(none)", y.get("objects") or "(none)", (x.get("objects") or {}) == (y.get("objects") or {}))
