# run OSWorld's own metrics and getters, unchanged, in OSWorld's venv (src/scoring/osworld.py calls it)
"""Read jobs as JSON on stdin, print results as JSON on stdout after a marker line. Run with OSWorld's python:

 PYTHONNOUSERSITE=1 <osworld venv>/bin/python -s osworld_driver.py <osworld root> < jobs.json

Generalized from SheetsWorld's ``src/scoring/osworld_driver.py`` (compare_table, load_charts) and the harness's
``scripts/calcworld/osworld_shim_main.py`` (OSWorld imported through namespace stubs, so grading never imports
DesktopEnv, playwright or the providers; each metrics or getters module is imported alone, unmodified). Jobs:

- ``{"id", "kind": "getter", "type", "config", "env": {"base_url", "cache_dir"}}``: OSWorld's ``get_<type>(env,
 config)`` on a minimal env (vm_ip, server_port, ports, vm_platform Linux, cache_dir, a ``PythonController``; the
 ``setup_controller`` only when a getter asks for it). Answers ``{"value"}``.
- ``{"id", "kind": "evaluate", "func", "conj", "result", "expected", "options"}``: OSWorld's metric(s) on the
 getter values, as ``DesktopEnv.evaluate`` combines them (a list of funcs with ``conj`` and or or; ``expected``
 absent or None calls the metric without it). Answers ``{"score", "metrics": [{"func", "score"} or {"func",
 "error"}]}``. A metric that raises scores 0 with its error named, never a pass.
- ``{"id", "kind": "load_charts", "file", "sheet", "chart_props"}`` and ``{"id", "kind": "compare_table",
 "result", "expected", "rules", "per_rule"}``: SheetsWorld's two jobs, unchanged.
- ``{"id", "kind": "extract_text", "file"}``: a PDF's, docx's or pptx's text, one line per paragraph (pymupdf,
 python-docx and python-pptx live only in OSWorld's venv).
- ``{"id", "kind": "rule_objects", "result", "expected", "rule"}``: for one ``chart`` or ``pivot_table`` rule of
 ``compare_table``, the objects each side of the rule loads (OSWorld's ``load_charts`` / ``load_pivot_tables`` on the
 sheets ``sheet_idx0`` and ``sheet_idx1`` name, read as compare_table reads them), for the evidence only.
"""

import ast
import json
import os
import sys
import types

MARK = "@@cuw_osworld_driver_result@@"
_STUBS = [
    ("desktop_env", "desktop_env"),
    ("desktop_env.evaluators", "desktop_env/evaluators"),
    ("desktop_env.evaluators.metrics", "desktop_env/evaluators/metrics"),
    ("desktop_env.evaluators.getters", "desktop_env/evaluators/getters"),
]


def install_stubs(root):
    if root not in sys.path:
        sys.path.insert(0, root)
    for name, sub in _STUBS:
        if name in sys.modules:
            continue
        mod = types.ModuleType(name)
        mod.__path__ = [os.path.join(root, sub)]
        sys.modules[name] = mod


def export_map(root, package):
    """{public name: module} from a package's ``__init__.py`` ``from .module import (...)`` lines."""
    path = os.path.join(root, "desktop_env", "evaluators", package, "__init__.py")
    with open(path) as f:
        tree = ast.parse(f.read())
    out = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
            for a in node.names:
                out[a.asname or a.name] = node.module
    return out


class Env(object):
    """The parts of DesktopEnv OSWorld's getters read."""

    def __init__(self, root, base_url=None, cache_dir=None, chromium_port=None, vlc_port=None, vm_machine=None):
        from urllib.parse import urlsplit

        u = urlsplit(base_url or "http://127.0.0.1:5000")
        self.vm_ip = u.hostname
        self.server_port = u.port or 5000
        # the host ports of this VM's Chrome DevTools and VLC web interface; OSWorld's own defaults only when the job names none
        self.chromium_port = int(chromium_port or 9222)
        self.vlc_port = int(vlc_port or 8080)
        self.vm_platform = "Linux"
        self.vm_machine = vm_machine or "x86_64"     # read by get_active_url_from_accessTree
        self.cache_dir = cache_dir or "."
        self._root = root
        self._setup = None
        self.controller = None
        if base_url:
            from desktop_env.controllers.python import PythonController

            self.controller = PythonController(self.vm_ip, self.server_port)

    @property
    def setup_controller(self):
        if self._setup is None:
            from desktop_env.controllers.setup import SetupController

            self._setup = SetupController(vm_ip=self.vm_ip, server_port=self.server_port,
                                          chromium_port=self.chromium_port, vlc_port=self.vlc_port,
                                          cache_dir=self.cache_dir)
        return self._setup


def resolve(root, package, name, cache):
    key = (package, name)
    if key not in cache:
        mods = export_map(root, package)
        if name not in mods:
            raise KeyError("OSWorld's %s has no %r" % (package, name))
        import importlib

        mod = importlib.import_module("desktop_env.evaluators.%s.%s" % (package, mods[name]))
        cache[key] = getattr(mod, name)
    return cache[key]


def run_getter(root, job, cache):
    os.makedirs(job["env"].get("cache_dir") or ".", exist_ok=True)
    e = job["env"]
    env = Env(root, e.get("base_url"), e.get("cache_dir"), e.get("chromium_port"), e.get("vlc_port"), e.get("vm_machine"))
    fn = resolve(root, "getters", "get_%s" % job["type"], cache)
    return {"value": fn(env, job["config"])}


def as_list(x, n):
    return x if isinstance(x, list) else [x] * n


def run_evaluate(root, job, cache):
    funcs = job["func"] if isinstance(job["func"], list) else [job["func"]]
    many = isinstance(job["func"], list)
    results = job["result"] if many else [job["result"]]
    expected = job.get("expected")
    expected = (expected if many else [expected]) if expected is not None else [None] * len(funcs)
    options = job.get("options")
    options = (options if many else [options]) if options is not None else [{}] * len(funcs)
    metrics = []
    for f, res, exp, opt in zip(funcs, results, expected, options):
        try:
            fn = resolve(root, "metrics", f, cache)
            score = fn(res, exp, **(opt or {})) if exp is not None else fn(res, **(opt or {}))
            metrics.append({"func": f, "score": float(score)})
        except Exception as e:  # noqa: BLE001 - reported, scored 0, never a pass
            metrics.append({"func": f, "score": 0.0, "error": "%s: %s" % (type(e).__name__, str(e)[:300])})
    scores = [m["score"] for m in metrics]
    if not many:
        total = scores[0]
    elif job.get("conj", "and") == "or":
        total = 1.0 if any(s == 1.0 for s in scores) else max(scores)
    else:
        total = 0.0 if any(s == 0.0 for s in scores) else sum(scores) / len(scores)
    return {"score": total, "metrics": metrics}


def extract_text(path):
    """A document's text: PDF pages (pymupdf), docx paragraphs and table cells (python-docx), pptx shapes, tables and
 notes (python-pptx), one line per paragraph."""
    low = path.lower()
    if low.endswith(".pdf"):
        import fitz

        with fitz.open(path) as doc:
            return "\n".join(page.get_text() for page in doc)
    if low.endswith(".docx"):
        import docx

        d = docx.Document(path)
        lines = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                lines.append("\t".join(c.text for c in row.cells))
        return "\n".join(lines)
    if low.endswith(".pptx"):
        import pptx

        prs = pptx.Presentation(path)
        lines = []
        for i, slide in enumerate(prs.slides, 1):
            lines.append("@@slide %d" % i)
            for sh in slide.shapes:
                if sh.has_text_frame:
                    lines.extend(p.text for p in sh.text_frame.paragraphs)
                if getattr(sh, "has_table", False) and sh.has_table:
                    for row in sh.table.rows:
                        lines.append("\t".join(c.text for c in row.cells))
            if slide.has_notes_slide:
                lines.append("@@notes %d" % i)
                lines.append(slide.notes_slide.notes_text_frame.text)
        return "\n".join(lines)
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "replace")


def sheet_of(idx, result_wb, expected_wb):
    """(workbook, sheet name) for a compare_table sheet index: an int or RI<n> (the result's n-th), RN<name> (the
 result's sheet of that name), EI<n> and EN<name> (the expected's)."""
    if isinstance(idx, int):
        return result_wb, result_wb.sheetnames[idx] if idx < len(result_wb.sheetnames) else ""
    side = result_wb if idx[0] == "R" else expected_wb
    if idx[1] == "I":
        n = int(idx[2:])
        return side, side.sheetnames[n] if n < len(side.sheetnames) else ""
    return side, idx[2:]


def rule_objects(job):
    import openpyxl
    from desktop_env.evaluators.metrics.utils import load_charts, load_pivot_tables

    rule = job["rule"]
    wr, we = openpyxl.load_workbook(job["result"]), openpyxl.load_workbook(job["expected"])
    load = load_charts if rule.get("type") == "chart" else load_pivot_tables
    out = {}
    for k in ("sheet_idx0", "sheet_idx1"):
        wb, name = sheet_of(rule[k], wr, we)
        got = load(wb, name, **rule) if name else {}
        out[k] = {"sheet": name, "objects": json.loads(json.dumps(got, default=str))}
    return out


def main():
    root = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.environ.get("CALC_OSWORLD_ROOT", "")
    install_stubs(root)
    import logging

    logging.disable(logging.CRITICAL)
    jobs = json.load(sys.stdin)["jobs"]
    out = {}
    cache = {}
    real_stdout = sys.stdout
    sys.stdout = sys.stderr  # OSWorld's code prints; replies go after the marker on the real stdout
    try:
        for job in jobs:
            try:
                if job["kind"] == "getter":
                    out[job["id"]] = run_getter(root, job, cache)
                elif job["kind"] == "evaluate":
                    out[job["id"]] = run_evaluate(root, job, cache)
                elif job["kind"] == "load_charts":
                    import openpyxl
                    from desktop_env.evaluators.metrics.utils import load_charts

                    wb = openpyxl.load_workbook(job["file"])
                    out[job["id"]] = {"charts": load_charts(wb, job["sheet"], chart_props=job["chart_props"])}
                elif job["kind"] == "rule_objects":
                    out[job["id"]] = rule_objects(job)
                elif job["kind"] == "extract_text":
                    out[job["id"]] = {"text": extract_text(job["file"])}
                elif job["kind"] == "compare_table":
                    from desktop_env.evaluators.metrics.table import compare_table

                    r = {"score": float(compare_table(job["result"], job["expected"], rules=job["rules"]))}
                    if job.get("per_rule"):
                        r["rules"] = []
                        for rule in job["rules"]:
                            try:
                                r["rules"].append({"type": rule.get("type"), "score": float(
                                    compare_table(job["result"], job["expected"], rules=[rule]))})
                            except Exception as e:  # noqa: BLE001
                                r["rules"].append({"type": rule.get("type"), "error": "%s: %s" % (type(e).__name__, e)})
                    out[job["id"]] = r
                else:
                    out[job["id"]] = {"error": "unknown job kind %r" % job["kind"]}
            except Exception as e:  # noqa: BLE001 - a job that cannot run is reported, never a pass
                out[job["id"]] = {"error": "%s: %s" % (type(e).__name__, str(e)[:400])}
    finally:
        sys.stdout = real_stdout
    sys.stdout.write("\n" + MARK + "\n" + json.dumps(out, default=str) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
