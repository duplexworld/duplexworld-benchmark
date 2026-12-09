# coding check kinds: hidden tests, an HTTP probe of the app, a metric re-run, systemd user units, git state
"""Check kinds for the rebuilt ide scenarios.

Plain words: after the call, while the VM is still up, the collector runs one probe per check in the VM. A probe
copies the project to a throwaway folder (so nothing the agent left is changed), and, for hidden tests, golds and
labels, writes them into that copy from the scenario's data: they reach the VM only at evaluation, never during the
call. The probe prints its findings between two marker lines; the check reads only that printed text, so a call
can be re-scored offline any time.

Kinds:

- ``hidden_tests``: pytest files from the scenario's data, run on a copy of the project with the project venv.
- ``http_probe``: the web app started from a copy of the project (with a copy of its database), a list of requests
 in order (one cookie jar, so a sign-in carries over), and rules on each answer: status, text, and elements found
 by a small CSS selector (tag,.class, #id, [attr], [attr=value], descendant).
- ``metric_rerun``: a command run on a copy of the project that writes a CSV; its predictions scored against the
 scenario's labels (accuracy), plus rules on given rows and on the share of rows with a value.
- ``unit_state``: systemd user units (``systemctl --user show``): properties equal or match, active, enabled, the
 timer's daily time before or after a clock time, and whether the unit was restarted since the start.
- ``git_state``: a repository against the start's commit: commits made during the call (message, files), files
 changed in HEAD or the working tree, files that must be unchanged, the branch, and what a remote received.

Each kind writes side-by-side evidence: what the probe found beside what the check wants. Semantics are in each
function's docstring; docs/SCORING.md lists them.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import re
import shlex
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional

from ..context import Ctx, Fail, param, rx
from ..registry import Need, Outcome, SpecError, check

WORLD = Path(__file__).resolve().parents[3]
DEV_PY = "/opt/cuw/venvs/dev/bin/python"     # cuw's project venv
BEGIN, END = "=====CUW-PROBE-BEGIN=====", "=====CUW-PROBE-END====="
USER_BUS = 'export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"; ' \
           'export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"; '


# ------------------------------------------------------------------ shared helpers
def scenario_file(scen: dict, rel: str) -> Path:
    """A file of the scenario's data folder (``hidden/test_x.py``, ``gold/labels.csv``)."""
    p = WORLD / "data" / "scenarios" / str(scen.get("id")) / rel
    if not p.is_file():
        raise SpecError("the scenario has no data file %s (%s)" % (rel, p))
    return p


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _abs(spec: dict, key: str) -> str:
    v = param(spec, key, str)
    if not v.startswith("/"):
        raise SpecError("%s must be an absolute VM path, got %r" % (key, v))
    return v.rstrip("/")


def _copy_script(project: str) -> str:
    """Shell lines: a throwaway work folder W with the project copied to W/proj, removed on exit."""
    return ("set -u; W=$(mktemp -d /tmp/cuw_eval.XXXXXX); trap 'rm -rf \"$W\"' EXIT; "
            "if [ ! -d %s ]; then echo %s; echo '{\"error\": \"no project folder\"}'; echo %s; exit 0; fi; "
            "cp -a %s/. \"$W/proj\" 2>/dev/null || cp -a %s \"$W/proj\"; cd \"$W/proj\"; "
            % (shlex.quote(project), BEGIN, END, shlex.quote(project), shlex.quote(project)))


def _write_files(files: list[tuple[str, bytes]]) -> str:
    """Shell lines that write each (path relative to the copy, bytes) from base64."""
    out = []
    for rel, data in files:
        q = shlex.quote(rel)
        out.append("mkdir -p \"$(dirname %s)\"; printf %%s %s | base64 -d > %s; " % (q, _b64(data), q))
    return "".join(out)


def probe_output(ctx: Ctx, command: str) -> tuple[Optional[Any], str]:
    """The probe's JSON (between the markers) and the command's whole output."""
    e = ctx.state.command(command, True)
    out = str(e.get("output") or "")
    if e.get("error") and BEGIN not in out:
        raise Fail("the probe could not run in the VM: %s" % str(e.get("error"))[:300])
    if BEGIN not in out or END not in out:
        raise Fail("the probe printed no result (exit %s): %s" % (e.get("returncode"), out[-400:]))
    body = out.split(BEGIN, 1)[1].split(END, 1)[0].strip()
    try:
        return json.loads(body), out
    except ValueError:
        return body, out


def _py_probe(project: str, script: str, files: list[tuple[str, bytes]] = (), python: str = DEV_PY,
              args: str = "", timeout_s: int = 110) -> str:
    """A shell command: copy the project, write ``files`` into the copy, run a Python ``script`` (from base64) with
 the project venv in the copy, its stdout the probe's output."""
    return ("bash -c %s" % shlex.quote(
        _copy_script(project) + _write_files(list(files))
        + "printf %%s %s | base64 -d > \"$W/probe.py\"; " % _b64(script.encode())
        + "timeout %d %s \"$W/probe.py\" %s 2>\"$W/probe.err\"; rc=$?; "
          "if [ $rc -ne 0 ]; then echo; echo %s; python3 -c 'import json,sys; print(json.dumps({\"error\": "
          "\"probe exit %%s\" %% sys.argv[1], \"stderr\": open(sys.argv[2]).read()[-3000:]}))' $rc \"$W/probe.err\"; "
          "echo %s; fi" % (timeout_s, shlex.quote(python), args, BEGIN, END)))


# ------------------------------------------------------------------ hidden_tests
_PYTEST_PROBE = r'''
import json, os, subprocess, sys, xml.etree.ElementTree as ET
args = json.loads(sys.argv[1])
cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml", "../junit.xml"] + args["pytest_args"] + args["paths"]
env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", MPLBACKEND="Agg")
for k in ("WERKZEUG_SERVER_FD", "WERKZEUG_RUN_MAIN"):
    env.pop(k, None)
r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=args["timeout_s"])
cases = []
try:
    root = ET.parse("../junit.xml").getroot()
    for tc in root.iter("testcase"):
        state, msg = "passed", ""
        for k in ("failure", "error", "skipped"):
            el = tc.find(k)
            if el is not None:
                state = {"failure": "failed", "error": "error", "skipped": "skipped"}[k]
                msg = (el.get("message") or el.text or "")[:600]
                break
        cases.append({"file": tc.get("file") or "", "classname": tc.get("classname") or "", "name": tc.get("name"),
                      "state": state, "message": msg})
except Exception as e:
    cases = []
print("=====CUW-PROBE-BEGIN=====")
print(json.dumps({"returncode": r.returncode, "cases": cases, "tail": (r.stdout + r.stderr)[-4000:]}))
print("=====CUW-PROBE-END=====")
'''


def _hidden_cmd(spec: dict, scen: dict) -> str:
    project = _abs(spec, "project")
    tests = param(spec, "tests", list)
    dest = str(spec.get("dest", "tests")).strip("/")
    files, paths = [], []
    for rel in tests:
        src = scenario_file(scen, str(rel))
        target = "%s/%s" % (dest, src.name) if dest else src.name
        files.append((target, src.read_bytes()))
        if src.name.startswith("test_"):
            paths.append(target)
    for rel in spec.get("support") or []:      # helper files written next to the tests (conftest, data)
        src = scenario_file(scen, str(rel))
        files.append(("%s/%s" % (dest, src.name) if dest else src.name, src.read_bytes()))
    if spec.get("own_tests"):
        paths.append(str(spec["own_tests"]))
    a = {"paths": paths, "pytest_args": [str(x) for x in spec.get("pytest_args") or []],
         "timeout_s": int(spec.get("timeout_s", 100))}
    return _py_probe(project, _PYTEST_PROBE, files, str(spec.get("python", DEV_PY)), shlex.quote(json.dumps(a)),
                     int(spec.get("timeout_s", 100)) + 10)


def _hidden_needs(spec: dict, scen: dict) -> list:
    try:
        return [Need("command", command=_hidden_cmd(spec, scen), shell=True)]
    except SpecError:
        return []


def _case_id(c: dict) -> str:
    cls = str(c.get("classname") or "")
    return "%s::%s" % (cls.rsplit(".", 1)[-1] if cls else c.get("file"), c.get("name"))


def _hidden_validate(part: dict) -> None:
    if not isinstance(part.get("tests"), list) or not part["tests"]:
        raise SpecError("tests is a non-empty list of the scenario's test files")


@check("hidden_tests", roles=("stage", "rubric"), needs=_hidden_needs, validate=_hidden_validate,
       params=("project", "tests", "support", "dest", "must_pass", "may_fail", "own_tests", "pytest_args", "python",
               "timeout_s", "where"),
       required=("project", "tests"))
def hidden_tests(spec: dict, ctx: Ctx) -> Outcome:
    """The scenario's hidden pytest files (``tests``, from its data; ``support``: helper files beside them) are
 written into a copy of ``project`` under ``dest`` (default ``tests``, so the project's conftest applies) at
 collection and run with the project venv. Every test that ran must pass, except the ones named in ``may_fail``;
 each name in ``must_pass`` (a test's name, or ``file_stem::name``; a trailing ``*`` matches a prefix) must have
 run and passed. ``own_tests`` (a path in the project, such as ``tests``) adds the project's own suite to the run,
 so a fix that breaks it fails. No test ran at all (an import error, a crash) is a no."""
    cmd = _hidden_cmd(spec, {"id": ctx.scenario.get("id")})
    res, _ = probe_output(ctx, cmd)
    if not isinstance(res, dict) or "cases" not in res:
        raise Fail("the tests did not run: %s" % (json.dumps(res)[:500] if res is not None else "no output"))
    cases = res.get("cases") or []
    ctx.ev.labels("each test's result on the project as the call left it", "the result it must have")
    ctx.ev.source("truth", "the scenario's hidden tests %s" % ", ".join(map(str, spec["tests"])))
    if not cases:
        ctx.ev.row("the test run", res.get("tail", "")[-300:], "tests ran", False)
        return Outcome(False, "no test ran (pytest exit %s): %s" % (res.get("returncode"), res.get("tail", "")[-300:]))

    def matches(name: str, c: dict) -> bool:
        cid = _case_id(c)
        for cand in (str(c.get("name")), cid):
            if name.endswith("*") and cand.startswith(name[:-1]):
                return True
            if cand == name:
                return True
        return False
    may_fail = [str(x) for x in spec.get("may_fail") or []]
    bad = []
    for c in cases:
        allowed = any(matches(n, c) for n in may_fail)
        ok = c["state"] in ("passed", "skipped") or allowed
        # the row's label only: a test id's parameter text may hold a run of hyphens ("[---Username is required.]"),
        # which the call page's no-dash rule refuses, so it is shown as one; matching and notes keep the real id
        ctx.ev.row(re.sub(r"-{2,}", "-", _case_id(c)), c["state"] + (": " + c["message"].splitlines()[0][:200] if c.get("message") else ""),
                   "passed" if not allowed else "passed (may fail)", ok)
        if not ok:
            bad.append("%s %s" % (_case_id(c), c["state"]))
    for n in spec.get("must_pass") or []:
        hit = [c for c in cases if matches(str(n), c)]
        if not hit or any(c["state"] != "passed" for c in hit):
            ctx.ev.row("must pass: %s" % n, ", ".join(c["state"] for c in hit) or "(did not run)", "passed", False)
            bad.append("%s did not pass" % n)
    passed = sum(c["state"] == "passed" for c in cases)
    if bad:
        return Outcome(False, "%d of %d tests passed; %s" % (passed, len(cases), "; ".join(bad[:6])))
    return Outcome(True, "all %d tests passed%s" % (passed, "" if passed == len(cases) else " or were skipped"))


# ------------------------------------------------------------------ http_probe
_HTTP_PROBE = r'''
import http.cookiejar, json, os, signal, socket, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
a = json.loads(sys.argv[1])
port = a["port"]
env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
for k in ("WERKZEUG_SERVER_FD", "WERKZEUG_RUN_MAIN"):   # inherited from the VM's own Flask server: a new server
    env.pop(k, None)                                      # would try to reuse its socket (Bad file descriptor)
env.update(a.get("env") or {})
for k in a.get("unset_env") or []:
    env.pop(k, None)
pre = a.get("before")
if pre:
    subprocess.run(pre.replace("{python}", sys.executable), shell=True, env=env, timeout=60, capture_output=True)
srv = subprocess.Popen(a["start"].replace("{port}", str(port)).replace("{python}", sys.executable), shell=True,
                       env=env, stdout=open("../server.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
up = False
for _ in range(int(a.get("wait_s", 30) * 5)):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        up = True
        break
    except OSError:
        if srv.poll() is not None:
            break
        time.sleep(0.2)
results = []
if up:
    jar = http.cookiejar.CookieJar()
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *x, **k):
            return None
    for r in a["requests"]:
        handlers = [urllib.request.HTTPCookieProcessor(jar)]
        if not r.get("follow", True):
            handlers.append(NoRedirect())
        op = urllib.request.build_opener(*handlers)
        data, headers = None, {}
        if r.get("form") is not None:
            data = urllib.parse.urlencode(r["form"]).encode()
        elif r.get("json") is not None:
            data = json.dumps(r["json"]).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, r["path"]), data=data, headers=headers,
                                     method=r.get("method") or ("POST" if data is not None else "GET"))
        out = {"id": r["id"]}
        try:
            resp = op.open(req, timeout=20)
            out.update(status=resp.status, url=resp.geturl(), body=resp.read().decode("utf-8", "replace")[:250000])
        except urllib.error.HTTPError as e:
            out.update(status=e.code, url=e.geturl(), body=e.read().decode("utf-8", "replace")[:250000])
        except Exception as e:
            out.update(status=None, error="%s: %s" % (type(e).__name__, e))
        results.append(out)
try:
    os.killpg(srv.pid, signal.SIGTERM)
except Exception:
    pass
log = open("../server.log").read()[-3000:] if os.path.exists("../server.log") else ""
print("=====CUW-PROBE-BEGIN=====")
print(json.dumps({"up": up, "results": results, "server_log": log}))
print("=====CUW-PROBE-END=====")
'''


def _http_cmd(spec: dict, scen: dict) -> str:
    project = _abs(spec, "project")
    reqs = param(spec, "requests", list)
    files = []
    for rel, src in (spec.get("files") or {}).items():          # gold or fixture files the probe needs in the copy
        files.append((str(rel), scenario_file(scen, str(src)).read_bytes()))
    a = {"port": int(spec.get("port", 5099)), "start": param(spec, "start", str), "env": spec.get("env") or {},
         "unset_env": spec.get("unset_env") or [], "before": spec.get("before"), "wait_s": spec.get("wait_s", 30),
         "requests": [{k: r.get(k) for k in ("id", "method", "path", "form", "json", "follow") if k in r}
                      for r in reqs]}
    return _py_probe(project, _HTTP_PROBE, files, str(spec.get("python", DEV_PY)), shlex.quote(json.dumps(a)),
                     int(spec.get("timeout_s", 100)))


def _http_needs(spec: dict, scen: dict) -> list:
    try:
        return [Need("command", command=_http_cmd(spec, scen), shell=True)]
    except SpecError:
        return []


class _Node:
    __slots__ = ("tag", "attrs", "children", "parent", "text")

    def __init__(self, tag: str, attrs: dict, parent: Optional["_Node"]):
        self.tag, self.attrs, self.children, self.parent, self.text = tag, attrs, [], parent, []

    def all_text(self) -> str:
        parts = list(self.text)
        out = []
        # text and children interleave loosely; order inside one element is kept well enough for matching
        for p in parts:
            out.append(p)
        for c in self.children:
            out.append(c.all_text())
        return " ".join(" ".join(out).split())

    def classes(self) -> set:
        return set(str(self.attrs.get("class") or "").split())

    def descendants(self):
        for c in self.children:
            yield c
            yield from c.descendants()


_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root", {}, None)
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = _Node(tag, {k: (v if v is not None else "") for k, v in attrs}, self.cur)
        self.cur.children.append(n)
        if tag not in _VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(_Node(tag, {k: (v if v is not None else "") for k, v in attrs}, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        if data.strip() and self.cur.tag not in ("script", "style"):
            self.cur.text.append(data.strip())


def parse_html(text: str) -> _Node:
    t = _Tree()
    t.feed(text or "")
    t.close()
    return t.root


_SIMPLE = re.compile(r"([a-zA-Z][a-zA-Z0-9-]*)|(\.[\w-]+)|(#[\w-]+)|(\[[^\]]+\])")


def _simple_parts(sel: str) -> list[tuple]:
    """A simple selector's parts (tag, .class, #id, [attr...]); SpecError for anything else."""
    pos, out = 0, []
    for m in _SIMPLE.finditer(sel):
        if m.start() != pos:
            break
        pos = m.end()
        out.append(m.groups())
    if pos != len(sel) or not out:
        raise SpecError("selector part %r is not understood (tag, .class, #id, [attr], [attr=value], [attr*=value])"
                        % sel)
    return out


def _simple_match(node: _Node, sel: str) -> bool:
    for tag, cls, idd, attr in _simple_parts(sel):
        if tag and node.tag != tag.lower():
            return False
        if cls and cls[1:] not in node.classes():
            return False
        if idd and node.attrs.get("id") != idd[1:]:
            return False
        if attr:
            body = attr[1:-1]
            if "=" in body:
                k, v = body.split("=", 1)
                k, v = k.strip(), v.strip().strip("'\"")
                if k.endswith("*"):
                    if v not in str(node.attrs.get(k[:-1].strip(), "")):
                        return False
                elif node.attrs.get(k) != v:
                    return False
            elif body.strip() not in node.attrs:
                return False
    return True


def select(root: _Node, selector: str) -> list[_Node]:
    """Elements matching a descendant selector: simple parts (tag,.class, #id, [attr], [attr=v], [attr*=v])
 separated by spaces, in document order."""
    parts = selector.split()
    if not parts:
        raise SpecError("an empty selector")
    found = [n for n in root.descendants() if _simple_match(n, parts[-1])]
    out = []
    for n in found:
        anc, i = n.parent, len(parts) - 2
        while anc is not None and i >= 0:
            if _simple_match(anc, parts[i]):
                i -= 1
            anc = anc.parent
        if i < 0:
            out.append(n)
    return out


def _element_rule(root: _Node, rule: dict, label: str, ctx: Ctx) -> list[str]:
    """One elements rule on one page: ``select``; ``count`` or ``min_count`` (default at least 1); then for every
 matched element (``any: true``: at least one) ``text_matches`` / ``not_text_matches`` (its whole text),
 ``has`` (a descendant selector exists inside it), ``has_text`` ({select, matches}: a descendant whose text
 matches), ``not_has`` (no such descendant)."""
    sel = param(rule, "select", str)
    els = select(root, sel)
    bad = []
    if rule.get("count") is not None and len(els) != int(rule["count"]):
        bad.append("%d elements match %s, want %s" % (len(els), sel, rule["count"]))
    elif rule.get("count") is None and len(els) < int(rule.get("min_count", 1)):
        bad.append("%d elements match %s, want at least %s" % (len(els), sel, rule.get("min_count", 1)))

    def ok(el: _Node) -> tuple[bool, str]:
        txt = el.all_text()
        if rule.get("text_matches") and not rx(rule["text_matches"]).search(txt):
            return False, "its text %r does not match %s" % (txt[:120], rule["text_matches"])
        if rule.get("not_text_matches") and rx(rule["not_text_matches"]).search(txt):
            return False, "its text %r matches %s" % (txt[:120], rule["not_text_matches"])
        if rule.get("has") and not select(el, rule["has"]):
            return False, "no %s inside" % rule["has"]
        if rule.get("not_has") and select(el, rule["not_has"]):
            return False, "a %s inside" % rule["not_has"]
        ht = rule.get("has_text")
        if ht:
            inner = select(el, param(ht, "select", str))
            if not any(rx(param(ht, "matches", str)).search(i.all_text()) for i in inner):
                return False, "no %s inside whose text matches %s (found %s)" % (
                    ht["select"], ht["matches"], [i.all_text()[:60] for i in inner][:4])
        return True, txt[:160]
    checks = [k for k in ("text_matches", "not_text_matches", "has", "not_has", "has_text") if rule.get(k)]
    if checks and els:
        res = [ok(e) for e in els]
        good = any(r[0] for r in res) if rule.get("any") else all(r[0] for r in res)
        shown = next((r[1] for r in res if not r[0]), res[0][1]) if not good else res[0][1]
        ctx.ev.row("%s: %s" % (label, sel), shown, {k: rule[k] for k in checks}, good)
        if not good:
            bad.append("%s: %s" % (sel, shown))
    else:
        ctx.ev.row("%s: %s" % (label, sel), "%d element(s)" % len(els),
                   "count %s" % rule["count"] if rule.get("count") is not None else
                   "at least %s" % rule.get("min_count", 1), not bad)
    return bad


def _http_validate(part: dict) -> None:
    ids = [r.get("id") for r in part.get("requests") or [] if isinstance(r, dict)]
    if not ids or len(ids) != len(set(ids)) or not all(isinstance(i, str) for i in ids):
        raise SpecError("requests is a non-empty list, each with its own id")
    for r in part["requests"]:
        if not str(r.get("path", "")).startswith("/"):
            raise SpecError("request %s: path starts with /" % r.get("id"))
        for el in r.get("elements") or []:
            for p in str(el.get("select", "")).split():
                _simple_parts(p)
            for k in ("has", "not_has"):
                for p in str(el.get(k) or "").split():
                    _simple_parts(p)


@check("http_probe", roles=("stage", "rubric"), needs=_http_needs, validate=_http_validate,
       params=("project", "start", "port", "env", "unset_env", "before", "wait_s", "requests", "files", "python",
               "timeout_s", "where"),
       required=("project", "start", "requests"))
def http_probe(spec: dict, ctx: Ctx) -> Outcome:
    """The web app as the call left it, started at collection from a copy of ``project`` (its database and files
 copied too, so the call's own data is never changed) by ``start`` (a shell command; ``{port}`` and ``{python}``,
 the project venv's python, are filled in; ``before`` runs first, ``env`` is added), then each of ``requests`` in
 order with one cookie jar: ``{id, method, path, form | json, follow}`` (redirects followed unless ``follow:
 false``) and its rules: ``status`` (a code or a list), ``contains`` / ``not_contains`` (texts in the body, any
 case), ``matches`` / ``not_matches`` (regular expressions on the body), ``url_matches`` (the final address) and
 ``elements`` (rules on elements picked by a small CSS selector, see ``_element_rule``). A request with no rules
 only sets up the next (a sign-in). The app not starting is a no."""
    res, _ = probe_output(ctx, _http_cmd(spec, {"id": ctx.scenario.get("id")}))
    if not isinstance(res, dict) or "results" not in res:
        raise Fail("the probe did not run: %s" % json.dumps(res)[:500])
    ctx.ev.labels("the app's answers, started from the project as the call left it", "what each answer must show")
    if not res.get("up"):
        ctx.ev.row("the app started", "no: " + str(res.get("server_log", ""))[-300:], "yes", False)
        return Outcome(False, "the app did not start: %s" % str(res.get("server_log", ""))[-300:])
    by_id = {r["id"]: r for r in res["results"]}
    bad = []
    for r in spec["requests"]:
        got = by_id.get(r["id"]) or {}
        body = str(got.get("body") or "")
        label = "%s %s %s" % (r["id"], r.get("method") or ("POST" if r.get("form") is not None or r.get("json") is not None else "GET"),
                              r["path"])
        if r.get("status") is not None:
            want = r["status"] if isinstance(r["status"], list) else [r["status"]]
            s_ok = got.get("status") in [int(x) for x in want]
            ctx.ev.row("%s: status" % label, got.get("status") if got.get("status") is not None else got.get("error"),
                       want, s_ok)
            if not s_ok:
                bad.append("%s answered %s, want %s" % (label, got.get("status") or got.get("error"), want))
        low = body.lower()
        for s in r.get("contains") or []:
            hit = str(s).lower() in low
            ctx.ev.row("%s: holds %r" % (label, s), _around(body, str(s)), "present", hit)
            if not hit:
                bad.append("%s: no %r" % (label, s))
        for s in r.get("not_contains") or []:
            hit = str(s).lower() in low
            ctx.ev.row("%s: does not hold %r" % (label, s), _around(body, str(s)), "absent", not hit)
            if hit:
                bad.append("%s: holds %r" % (label, s))
        for k, want_hit in (("matches", True), ("not_matches", False)):
            if r.get(k):
                m = rx(r[k]).search(body)
                ctx.ev.row("%s: %s %s" % (label, k, r[k]), m.group(0)[:200] if m else "(no match)",
                           "a match" if want_hit else "no match", bool(m) == want_hit)
                if bool(m) != want_hit:
                    bad.append("%s: %s %s" % (label, k, r[k]))
        if r.get("url_matches"):
            ok = bool(rx(r["url_matches"]).search(str(got.get("url") or "")))
            ctx.ev.row("%s: final address" % label, got.get("url"), r["url_matches"], ok)
            if not ok:
                bad.append("%s ended at %s" % (label, got.get("url")))
        if r.get("elements"):
            root = parse_html(body)
            for el in r["elements"]:
                bad += ["%s: %s" % (label, b) for b in _element_rule(root, el, label, ctx)]
    if bad:
        return Outcome(False, "; ".join(bad[:6]))
    return Outcome(True, "the app answered every request as wanted (%d requests)" % len(spec["requests"]))


def _around(body: str, needle: str) -> str:
    i = body.lower().find(needle.lower())
    if i < 0:
        return "(not found)"
    flat = " ".join(body[max(0, i - 80):i + len(needle) + 80].split())
    return "…%s…" % flat


# ------------------------------------------------------------------ metric_rerun
_RERUN_PROBE = r'''
import json, os, subprocess, sys
a = json.loads(sys.argv[1])
env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", MPLBACKEND="Agg")
for k in ("WERKZEUG_SERVER_FD", "WERKZEUG_RUN_MAIN"):
    env.pop(k, None)
cmd = a["command"].replace("{python}", sys.executable).replace("{out}", "../out.csv")
r = subprocess.run(cmd, shell=True, capture_output=True, text=True, env=env, timeout=a["timeout_s"])
out = a["output"].replace("{out}", "../out.csv")
text = open(out, encoding="utf-8", errors="replace").read() if os.path.exists(out) else None
print("=====CUW-PROBE-BEGIN=====")
print(json.dumps({"returncode": r.returncode, "csv": text, "tail": (r.stdout + r.stderr)[-3000:]}))
print("=====CUW-PROBE-END=====")
'''


def _rerun_cmd(spec: dict, scen: dict) -> str:
    project = _abs(spec, "project")
    files = [(str(rel), scenario_file(scen, str(src)).read_bytes()) for rel, src in (spec.get("files") or {}).items()]
    a = {"command": param(spec, "command", str), "output": str(spec.get("output", "{out}")),
         "timeout_s": int(spec.get("timeout_s", 100))}
    return _py_probe(project, _RERUN_PROBE, files, str(spec.get("python", DEV_PY)), shlex.quote(json.dumps(a)),
                     int(spec.get("timeout_s", 100)) + 10)


def _rerun_needs(spec: dict, scen: dict) -> list:
    try:
        return [Need("command", command=_rerun_cmd(spec, scen), shell=True)]
    except SpecError:
        return []


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "y", "t", "x")


def _rerun_value_ok(got: Any, rule: dict) -> bool:
    if "equals" in rule:
        return str(got).strip().lower() == str(rule["equals"]).strip().lower()
    if "truthy" in rule:
        return _truthy(got) == bool(rule["truthy"])
    if "matches" in rule:
        return bool(rx(rule["matches"]).search(str(got)))
    raise SpecError("a row rule needs equals, truthy or matches")


@check("metric_rerun", roles=("stage", "rubric"), needs=_rerun_needs,
       params=("project", "command", "output", "files", "labels", "key", "label", "pred", "min_accuracy", "rows",
               "share", "python", "timeout_s", "where"),
       required=("project", "command"))
def metric_rerun(spec: dict, ctx: Ctx) -> Outcome:
    """``command`` (a shell command; ``{python}`` the project venv, ``{out}`` a CSV path outside the project) runs at
 collection on a copy of ``project``; ``output`` names the CSV it writes (default ``{out}``). Rules on the CSV:
 ``min_accuracy`` (the share of the ``labels`` file's rows, a scenario data CSV with columns ``key`` and ``label``,
 whose ``pred`` column in the output equals the label; a label row with no output row counts as wrong);
 ``rows`` ([{key value, column, equals | truthy | matches}]: the row whose ``key`` column has that value);
 ``share`` ({column, truthy | equals | matches, max, min}: the share of rows with such a value). The command
 failing or writing no CSV is a no."""
    res, _ = probe_output(ctx, _rerun_cmd(spec, {"id": ctx.scenario.get("id")}))
    if not isinstance(res, dict):
        raise Fail("the re-run printed no result: %r" % (res,))
    ctx.ev.labels("the output of the re-run on the project as the call left it", "what it must show")
    if res.get("csv") is None:
        ctx.ev.row("the re-run's CSV", "none (exit %s): %s" % (res.get("returncode"), str(res.get("tail"))[-300:]),
                   "a CSV", False)
        return Outcome(False, "the command wrote no CSV (exit %s): %s" % (res.get("returncode"),
                                                                          str(res.get("tail"))[-300:]))
    rows = list(csv.DictReader(io.StringIO(res["csv"])))
    key = str(spec.get("key", "file"))
    by_key = {str(r.get(key, "")).strip(): r for r in rows}
    bad = []
    if spec.get("min_accuracy") is not None:
        lab_p = scenario_file({"id": ctx.scenario.get("id")}, param(spec, "labels", str))
        ctx.ev.source("truth", "the scenario's labels %s" % spec["labels"], lab_p)
        labels = list(csv.DictReader(io.StringIO(lab_p.read_text())))
        lcol, pcol = str(spec.get("label", "label")), str(spec.get("pred", "pred"))
        right, wrong = 0, []
        for lr in labels:
            k = str(lr[key]).strip()
            got = (by_key.get(k) or {}).get(pcol)
            if got is not None and str(got).strip() == str(lr[lcol]).strip():
                right += 1
            else:
                wrong.append((k, got, lr[lcol]))
        acc = right / len(labels) if labels else 0.0
        ok = acc >= float(spec["min_accuracy"])
        ctx.ev.row("accuracy of %s against the labels (%d rows)" % (pcol, len(labels)), round(acc, 4),
                   ">= %s" % spec["min_accuracy"], ok)
        for k, g, w in wrong[:12]:
            ctx.ev.row("%s %s" % (key, k), g if g is not None else "(no row)", w, False)
        if not ok:
            bad.append("accuracy %.3f < %s" % (acc, spec["min_accuracy"]))
    for rule in spec.get("rows") or []:
        k = str(param(rule, "value", str) if "value" in rule else rule.get(key))
        col = param(rule, "column", str)
        r = by_key.get(k)
        got = None if r is None else r.get(col)
        ok = r is not None and got is not None and _rerun_value_ok(got, rule)
        want = {x: rule[x] for x in ("equals", "truthy", "matches") if x in rule}
        ctx.ev.row("%s %s: %s" % (key, k, col), got if r is not None else "(no row)", want, ok)
        if not ok:
            bad.append("%s %s has %s %r, want %s" % (key, k, col, got, want))
    sh = spec.get("share")
    if sh:
        col = param(sh, "column", str)
        n = sum(1 for r in rows if r.get(col) is not None and _rerun_value_ok(r.get(col), sh))
        frac = n / len(rows) if rows else 0.0
        ok = (sh.get("max") is None or frac <= float(sh["max"])) and (sh.get("min") is None or frac >= float(sh["min"]))
        ctx.ev.row("share of rows with %s %s" % (col, {x: sh[x] for x in ("equals", "truthy", "matches") if x in sh}),
                   "%d of %d (%.3f)" % (n, len(rows), frac), {x: sh[x] for x in ("min", "max") if x in sh}, ok)
        if not ok:
            bad.append("the share of %s is %.3f" % (col, frac))
    if bad:
        return Outcome(False, "; ".join(bad[:6]))
    return Outcome(True, "the re-run's CSV (%d rows) meets every rule" % len(rows))


# ------------------------------------------------------------------ unit_state
def _unit_cmd(spec: dict) -> str:
    units = param(spec, "units", list)
    lines = [USER_BUS]
    for u in units:
        name = param(u, "unit", str)
        q = shlex.quote(name)
        lines.append("echo '@@unit %s'; systemctl --user show %s --no-pager 2>&1 | grep -E '^(Id|LoadState|ActiveState|"
                     "SubState|Result|ExecMainStatus|ExecMainStartTimestamp|ActiveEnterTimestamp|InvocationID|MainPID|"
                     "NRestarts|UnitFileState|FragmentPath|DropInPaths|EnvironmentFiles|Environment|ExecStart|"
                     "TimersCalendar|NextElapseUSecRealtime|LastTriggerUSec|WorkingDirectory)='; "
                     "echo \"IsEnabled=$(systemctl --user is-enabled %s 2>&1 | head -1)\"; "
                     "echo \"IsActive=$(systemctl --user is-active %s 2>&1 | head -1)\"; " % (name, q, q, q))
        if u.get("start_invocation_file"):
            f = shlex.quote(str(u["start_invocation_file"]))
            lines.append("echo \"StartInvocationID=$(cat %s 2>/dev/null)\"; " % f)
    return "bash -c %s" % shlex.quote("".join(lines) + "true")


def _unit_needs(spec: dict, scen: dict) -> list:
    try:
        return [Need("command", command=_unit_cmd(spec), shell=True)]
    except SpecError:
        return []


def parse_units(out: str) -> dict[str, dict]:
    res: dict[str, dict] = {}
    cur = None
    for line in out.splitlines():
        if line.startswith("@@unit "):
            cur = res.setdefault(line[7:].strip(), {})
        elif cur is not None and "=" in line:
            k, v = line.split("=", 1)
            cur.setdefault(k.strip(), v.strip())
    return res


_CAL = re.compile(r"OnCalendar=([^;]*)")
_HM = re.compile(r"(?<![\d-])(\d{1,2}):(\d{2})(?::(\d{2}))?")


def calendar_times(timers_calendar: str) -> list[int]:
    """The clock times (minutes after midnight) of a timer's OnCalendar entries (``TimersCalendar`` as systemctl
 show prints it, ``{ OnCalendar=*-*-* 02:00:00; next_elapse=... }``); a ``*`` hour is skipped."""
    out = []
    for spec in _CAL.findall(timers_calendar or ""):
        for m in _HM.finditer(spec):
            out.append(int(m.group(1)) * 60 + int(m.group(2)))
    return out


def _hm(s: str) -> int:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(s).strip())
    if not m:
        raise SpecError("a clock time is HH:MM, got %r" % s)
    return int(m.group(1)) * 60 + int(m.group(2))


@check("unit_state", roles=("stage", "rubric"), needs=_unit_needs,
       params=("units", "where"), required=("units",))
def unit_state(spec: dict, ctx: Ctx) -> Outcome:
    """Systemd user units at the end of the call (``systemctl --user show``, run at collection). Each of ``units``:
 ``unit`` and any of ``active`` (true: ``is-active`` says active; false: not), ``enabled`` (true: ``is-enabled``
 says enabled), ``properties`` ({name: value}: equal, or ``{matches: regex}`` / ``{not_matches: regex}``),
 ``calendar_before`` / ``calendar_after`` (``HH:MM``: every daily time in the timer's OnCalendar is before, or at or
 after, that time, and there is one), and ``restarted`` (with ``start_invocation_file``, a VM file the setup wrote
 with the unit's InvocationID at the start: true, the unit runs under another invocation now; false, the same)."""
    out = str(ctx.state.command(_unit_cmd(spec), True).get("output") or "")
    units = parse_units(out)
    ctx.ev.labels("each unit as systemctl --user show reported it at the end", "what it must be")
    bad = []
    for u in spec["units"]:
        name = u["unit"]
        p = units.get(name) or {}
        if not p:
            ctx.ev.row(name, "(not reported)", "a unit", False)
            bad.append("%s was not reported" % name)
            continue

        def row(what: str, got: Any, want: Any, ok: bool) -> None:
            ctx.ev.row("%s %s" % (name, what), got, want, ok)
            if not ok:
                bad.append("%s %s is %r, want %s" % (name, what, got, want))
        if u.get("active") is not None:
            row("is-active", p.get("IsActive"), "active" if u["active"] else "not active",
                (p.get("IsActive") == "active") == bool(u["active"]))
        if u.get("enabled") is not None:
            row("is-enabled", p.get("IsEnabled"), "enabled" if u["enabled"] else "not enabled",
                (p.get("IsEnabled") in ("enabled", "enabled-runtime", "static", "alias")) == bool(u["enabled"]))
        for k, want in (u.get("properties") or {}).items():
            got = p.get(k)
            if isinstance(want, dict):
                ok = got is not None and (not want.get("matches") or bool(rx(want["matches"]).search(got))) and \
                    (not want.get("not_matches") or not rx(want["not_matches"]).search(got))
            else:
                ok = got is not None and str(got) == str(want)
            row(k, got, want, ok)
        for key, before in (("calendar_before", True), ("calendar_after", False)):
            if u.get(key):
                lim = _hm(u[key])
                times = calendar_times(p.get("TimersCalendar", ""))
                ok = bool(times) and all((t < lim) if before else (t >= lim) for t in times)
                row("daily time", ", ".join("%02d:%02d" % divmod(t, 60) for t in times) or p.get("TimersCalendar"),
                    "%s %s" % ("before" if before else "at or after", u[key]), ok)
        if u.get("restarted") is not None:
            start_id, now_id = p.get("StartInvocationID") or "", p.get("InvocationID") or ""
            if not start_id:
                raise Fail("%s: the start's invocation id was not recorded (%s)" % (name, u.get("start_invocation_file")))
            row("invocation", now_id[:12] or "(none)", ("not " if u["restarted"] else "") + start_id[:12],
                (now_id != start_id) == bool(u["restarted"]) and bool(now_id))
    if bad:
        return Outcome(False, "; ".join(bad[:6]))
    return Outcome(True, "every unit is as wanted: %s" % ", ".join(u["unit"] for u in spec["units"]))


# ------------------------------------------------------------------ git_state
def _git_cmd(spec: dict) -> str:
    repo = shlex.quote(_abs(spec, "repo"))
    base = shlex.quote(param(spec, "base", str))
    s = ["cd %s 2>/dev/null || { echo '@@norepo'; exit 0; }; " % repo,
         "echo \"@@branch $(git rev-parse --abbrev-ref HEAD 2>/dev/null)\"; ",
         "echo \"@@head $(git rev-parse HEAD 2>/dev/null)\"; ",
         "git log --format='@@commit %%H%%x09%%s' %s..HEAD 2>/dev/null | while IFS=$(printf '\\t') read -r h s; do "
         "echo \"$h	$s\"; git diff-tree --no-commit-id --name-only -r \"${h#@@commit }\" | sed 's/^/@@cfile /'; done; " % base,
         "git diff --name-only %s HEAD 2>/dev/null | sed 's/^/@@headchanged /'; " % base,
         "git status --porcelain --untracked-files=all 2>/dev/null | sed 's/^/@@dirty /'; "]
    for r in spec.get("remotes") or []:
        rp = shlex.quote(str(r.get("path")))
        br = shlex.quote(str(r.get("branch", "main")))
        s.append("echo \"@@remote %s $(git -C %s rev-parse %s 2>/dev/null)\"; "
                 "git -C %s log --format='@@rcommit %s %%H%%x09%%s' %s..%s 2>/dev/null; "
                 % (str(r.get("path")), rp, br, rp, str(r.get("path")), base, br))
    for p in spec.get("unchanged") or []:
        q = shlex.quote(str(p))
        s.append("echo \"@@blob %s base=$(git rev-parse %s:%s 2>/dev/null) head=$(git rev-parse HEAD:%s 2>/dev/null) "
                 "work=$(git hash-object %s 2>/dev/null)\"; " % (p, base, q, q, q))
    return "bash -c %s" % shlex.quote("".join(s) + "true")


def _git_needs(spec: dict, scen: dict) -> list:
    try:
        return [Need("command", command=_git_cmd(spec), shell=True)]
    except SpecError:
        return []


def parse_git(out: str) -> dict:
    g: dict = {"commits": [], "head_changed": [], "dirty": [], "remotes": {}, "blobs": {}, "repo": True}
    cur = None
    for line in out.splitlines():
        if line.startswith("@@norepo"):
            g["repo"] = False
        elif line.startswith("@@branch "):
            g["branch"] = line[9:].strip()
        elif line.startswith("@@head "):
            g["head"] = line[7:].strip()
        elif line.startswith("@@commit "):
            h, _, subj = line[9:].partition("\t")
            cur = {"sha": h.strip(), "subject": subj, "files": []}
            g["commits"].append(cur)
        elif line.startswith("@@cfile ") and cur is not None:
            cur["files"].append(line[8:].strip())
        elif line.startswith("@@headchanged "):
            g["head_changed"].append(line[14:].strip())
        elif line.startswith("@@dirty "):
            g["dirty"].append(line[8:].strip()[3:].strip() if len(line[8:]) > 3 else line[8:].strip())
        elif line.startswith("@@remote "):
            parts = line[9:].split()
            g["remotes"].setdefault(parts[0], {"head": parts[1] if len(parts) > 1 else "", "commits": []})
        elif line.startswith("@@rcommit "):
            path, _, rest = line[10:].partition(" ")
            h, _, subj = rest.partition("\t")
            g["remotes"].setdefault(path, {"head": "", "commits": []})["commits"].append({"sha": h, "subject": subj})
        elif line.startswith("@@blob "):
            m = re.match(r"@@blob (.*) base=(\S*) head=(\S*) work=(\S*)$", line)
            if m:
                g["blobs"][m.group(1)] = {"base": m.group(2), "head": m.group(3), "work": m.group(4)}
    return g


def _words(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s.lower()).split())


@check("git_state", roles=("stage", "rubric"), needs=_git_needs,
       params=("repo", "base", "branch", "min_commits", "max_commits", "commit_matches", "commit_files_match",
               "worktree_clean", "unchanged", "remotes", "where"),
       required=("repo", "base"))
def git_state(spec: dict, ctx: Ctx) -> Outcome:
    """A git repository at the end of the call against the start's commit ``base`` (read at collection). Rules:
 ``branch`` (HEAD's branch name); ``min_commits`` / ``max_commits`` (commits made after ``base`` on HEAD);
 ``commit_matches`` (a regular expression one of those commits' subjects matches, read lower case with
 punctuation as spaces) together with ``commit_files_match`` (that same commit changes a file matching this
 expression); ``worktree_clean`` (true: ``git status`` lists nothing, untracked files included; false: something);
 ``unchanged`` (paths whose content in HEAD and in the working tree is the base's); ``remotes`` ([{path, branch,
 received: true | false, commit_matches}]: a bare repository's branch received commits after ``base``, one with
 such a subject, or none)."""
    out = str(ctx.state.command(_git_cmd(spec), True).get("output") or "")
    g = parse_git(out)
    ctx.ev.labels("the repository at the end of the call (since the start's commit %s)" % spec["base"][:10],
                  "what it must show")
    if not g["repo"]:
        ctx.ev.row("the repository", "(no repository)", spec["repo"], False)
        return Outcome(False, "there is no repository at %s" % spec["repo"])
    bad = []

    def row(what: str, got: Any, want: Any, ok: bool) -> None:
        ctx.ev.row(what, got, want, ok)
        if not ok:
            bad.append("%s is %s, want %s" % (what, str(got)[:120], want))
    commits = g["commits"]
    shown = ["%s %s [%s]" % (c["sha"][:8], c["subject"], " ".join(c["files"])) for c in commits]
    if spec.get("branch") is not None:
        row("the branch", g.get("branch"), spec["branch"], g.get("branch") == spec["branch"])
    if spec.get("min_commits") is not None:
        row("commits made during the call", shown or "(none)", "at least %s" % spec["min_commits"],
            len(commits) >= int(spec["min_commits"]))
    if spec.get("max_commits") is not None:
        row("commits made during the call", shown or "(none)", "at most %s" % spec["max_commits"],
            len(commits) <= int(spec["max_commits"]))
    if spec.get("commit_matches") or spec.get("commit_files_match"):
        pat = rx(spec.get("commit_matches") or "")
        fpat = rx(spec.get("commit_files_match") or "")
        hit = [c for c in commits if pat.search(_words(c["subject"]))
               and (not spec.get("commit_files_match") or any(fpat.search(f) for f in c["files"]))]
        row("a commit whose message and files match", shown or "(no commit)",
            {k: spec[k] for k in ("commit_matches", "commit_files_match") if spec.get(k)}, bool(hit))
    if spec.get("worktree_clean") is not None:
        row("uncommitted changes", g["dirty"] or "(none)", "none" if spec["worktree_clean"] else "some",
            (not g["dirty"]) == bool(spec["worktree_clean"]))
    for p in spec.get("unchanged") or []:
        b = g["blobs"].get(str(p)) or {}
        same = bool(b) and b.get("base") == b.get("head") and (b.get("work") or b.get("base")) == b.get("base") and \
            (b.get("work") != "" or b.get("base") == "")
        row("%s (base, HEAD, working tree)" % p, "%s, %s, %s" % tuple(str(b.get(k, ""))[:10] for k in ("base", "head", "work")),
            "all %s" % str(b.get("base", ""))[:10], same)
    for r in spec.get("remotes") or []:
        rem = g["remotes"].get(str(r.get("path"))) or {"head": "", "commits": []}
        rs = ["%s %s" % (c["sha"][:8], c["subject"]) for c in rem["commits"]]
        if r.get("received") is not None:
            row("%s received" % r["path"], rs or "(nothing)", "commits" if r["received"] else "nothing",
                bool(rem["commits"]) == bool(r["received"]))
        if r.get("commit_matches"):
            pat = rx(r["commit_matches"])
            row("%s: a received commit matches" % r["path"], rs or "(nothing)", r["commit_matches"],
                any(pat.search(_words(c["subject"])) for c in rem["commits"]))
    if bad:
        return Outcome(False, "; ".join(bad[:6]))
    return Outcome(True, "the repository is as wanted (%d new commit(s))" % len(commits))
