# file and shell check kinds: exists, changed, text, lines added, JSON keys, permissions, command output
"""Checks on files and the shell state the call left. Text files are read as UTF-8; PDF, docx and pptx text comes
from OSWorld's venv (pymupdf, python-docx, python-pptx) through the driver. Semantics: docs/SCORING.md, section
"Files and the shell"."""

from __future__ import annotations

import csv
import difflib
import io
import json
import re
from pathlib import Path
from typing import Any

from ..context import Ctx, Fail, file_needs, norm_text, param, rx
from ..registry import Need, Outcome, SpecError, check
from ..state import sha256_file

DOC_EXT = (".pdf", ".docx", ".pptx")


SHEET_EXT = (".xlsx", ".xlsm")


def sheet_text(p: Path) -> str:
    """A workbook as text: each sheet's name on a line of its own, then one line per row, the cells' cached values
 (as LibreOffice saved them) joined by tabs, empty cells as empty text."""
    from ..context import as_text, workbook

    wb = workbook(p, True)
    lines = []
    for ws in wb.worksheets:
        lines.append(ws.title)
        for row in ws.iter_rows(values_only=True):
            lines.append("\t".join(as_text(v) for v in row))
    return "\n".join(lines)


def read_text(p: Path) -> str:
    """A file's text: PDF, docx and pptx through OSWorld's venv, a workbook's cells (``sheet_text``), else UTF-8."""
    if p.suffix.lower() in SHEET_EXT:
        return sheet_text(p)
    if p.suffix.lower() in DOC_EXT:
        from ..osworld import run_driver

        r = run_driver([{"id": "t", "kind": "extract_text", "file": str(p)}]).get("t") or {}
        if "error" in r:
            raise Fail("the text of %s cannot be read: %s" % (p.name, r["error"]))
        return str(r.get("text") or "")
    return p.read_bytes().decode("utf-8", "replace")


def _paths(spec: dict) -> list[str]:
    v = spec.get("path", spec.get("file", spec.get("paths", spec.get("files"))))
    out = v if isinstance(v, list) else [v]
    if not out or not all(isinstance(x, str) and x.startswith("/") for x in out):
        raise SpecError("names its VM file(s) as absolute paths (path, file, paths or files), got %r" % (v,))
    return out


def glob_command(pattern: str) -> list:
    return ["/bin/sh", "-c", "for f in %s; do [ -e \"$f\" ] && printf '%%s\\n' \"$f\"; done; true" % pattern]


def _glob_needs(spec: dict, scen: dict) -> list:
    return [Need("command", command=glob_command(spec["glob"]))] if spec.get("glob") else []


def _path_needs(spec: dict, scen: dict) -> list:
    try:
        return [Need("file", path=p) for p in _paths(spec)]
    except SpecError:
        return []


@check("file_exists", roles=("stage", "rubric"), needs=lambda s, c: _path_needs(s, c) + _glob_needs(s, c),
       params=("path", "paths", "file", "files", "sha256", "absent", "glob", "count"))
def file_exists(spec: dict, ctx: Ctx) -> Outcome:
    """Each file exists at the end (``absent: true``: none does), with ``sha256`` when given; or ``glob`` matches
 ``count`` files (at least one when no count)."""
    if spec.get("glob"):
        e = ctx.state.command(glob_command(spec["glob"]))
        found = [x for x in str(e.get("output") or "").splitlines() if x.strip()]
        want = spec.get("count")
        ok = (len(found) == int(want)) if want is not None else bool(found)
        return Outcome(ok, "%d file(s) match %s%s: %s" % (len(found), spec["glob"],
                                                         "" if want is None else " (want %s)" % want, found[:5]))
    notes, ok = [], True
    for p in _paths(spec):
        f = ctx.final(p, resolve=not spec.get("absent"))
        if spec.get("absent"):
            ok &= f is None
            notes.append("%s %s" % (p, "is gone" if f is None else "still exists"))
            continue
        ctx.ev.row(p, "exists" if f is not None else "(no file)", "exists" + (
            " with sha256 %s" % str(spec["sha256"])[:16] if spec.get("sha256") else ""),
                   f is not None and (not spec.get("sha256") or sha256_file(f) == str(spec["sha256"]).lower()))
        if f is None:
            ok = False
            notes.append("no %s" % p)
            continue
        if spec.get("sha256"):
            got = sha256_file(f)
            same = got == str(spec["sha256"]).lower()
            ok &= same
            notes.append("%s exists%s" % (p, "" if same else " but its sha256 is %s..., not %s..." % (
                got[:12], str(spec["sha256"])[:12])))
        else:
            notes.append("%s exists" % p)
    return Outcome(ok, "; ".join(notes))


@check("file_changed", roles=("stage", "rubric"), needs=_path_needs,
       params=("path", "file", "paths", "files", "to", "sha256"))
def file_changed(spec: dict, ctx: Ctx) -> Outcome:
    """Each file exists and its bytes differ from the start file at the same path (or from ``sha256``)."""
    notes, ok = [], True
    for p in _paths(spec):
        f = ctx.final(p)
        if f is None:
            ok = False
            notes.append("no %s" % p)
            continue
        base = str(spec["sha256"]).lower() if spec.get("sha256") else ctx.start.sha256(p)
        if base is None:
            raise SpecError("%s is not a start file: give sha256 to compare with" % p)
        changed = sha256_file(f) != base
        ctx.ev.labels("each file's content hash at the end", "the start file's hash (it must differ)")
        ctx.ev.row("%s (sha256)" % p, sha256_file(f)[:16], "not %s" % base[:16], changed)
        ok &= changed
        notes.append("%s %s" % (p, "changed" if changed else "is unchanged"))
    return Outcome(ok, "; ".join(notes))


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace(" ", " ").replace(" ", " ")).strip()


def _text_site_needs(spec: dict, scen: dict) -> list:
    from ..state import site_command

    return [Need("command", command=site_command(str(r["site"]), str(r["query"])))
            for r in spec.get("text_contains_site") or [] if isinstance(r, dict) and r.get("site") and r.get("query")]


@check("text_contains", roles=("stage", "rubric"), needs=lambda s, c: _path_needs(s, c) + _text_site_needs(s, c),
       params=("path", "file", "contains", "not_contains", "must_not_contain", "in_order", "matches", "not_matches",
               "case_sensitive", "paragraphs_equal", "text_contains_site"))
def text_contains(spec: dict, ctx: Ctx) -> Outcome:
    """The file's text (whitespace runs as one space; any case unless ``case_sensitive``) holds every ``contains``
 string (in that order with ``in_order``), none of ``not_contains``, a match of ``matches`` and none of
 ``not_matches``; each ``paragraphs_equal`` text is a whole line of it (S1's docx paragraphs); with
 ``text_contains_site`` ({site, query, column, format}, as mail_state's) the value of the column of every row the
 site query gives. PDF, docx and pptx
 are read through OSWorld's venv, a workbook as its cells' cached values (``sheet_text``)."""
    p = _paths(spec)[0]
    f = ctx.must(p)
    raw = read_text(f)
    cs = bool(spec.get("case_sensitive"))
    text = _norm_ws(raw) if cs else _norm_ws(raw).lower()
    fold = (lambda s: _norm_ws(str(s))) if cs else (lambda s: _norm_ws(str(s)).lower())
    bad, pos = [], 0
    for s in spec.get("contains") or []:
        i = text.find(fold(s), pos if spec.get("in_order") else 0)
        if i < 0:
            bad.append("no %r%s" % (s, " after the one before" if spec.get("in_order") and pos else ""))
        elif spec.get("in_order"):
            pos = i + len(fold(s))
    for s in (spec.get("not_contains") or []) + (spec.get("must_not_contain") or []):
        if fold(s) in text:
            bad.append("holds %r" % s)
    flags = 0 if cs else re.I
    if spec.get("matches") and not re.search(rx(spec["matches"]).pattern, _norm_ws(raw), flags):
        bad.append("nothing matches %s" % spec["matches"])
    if spec.get("not_matches"):
        m = re.search(rx(spec["not_matches"]).pattern, _norm_ws(raw), flags)
        if m:
            bad.append("%r matches %s" % (m.group(0), spec["not_matches"]))
    lines = {fold(x) for x in raw.splitlines()}
    for para in spec.get("paragraphs_equal") or []:
        if fold(para) not in lines:
            bad.append("no paragraph reads %r" % para)
    if spec.get("text_contains_site"):
        # a value handed off from a site (pro_multi_3's ST1 to ST2, the extras): each row's column, as mail_state's
        from .mail import _site_values

        for label, forms in _site_values(ctx, spec["text_contains_site"]):
            hit = next((f for f in forms if fold(f) in text), None)
            ctx.ev.row("holds %s" % label, hit or "(not in the text)", " or ".join(forms[:6]), hit is not None)
            if hit is None:
                bad.append("no %s (%s)" % (label, " or ".join(forms[:4])))
    ctx.ev.labels("the text of %s at the end" % p, "what the text must and must not hold")
    flat = _norm_ws(raw)

    def around(needle: str) -> str:
        i = (flat if cs else flat.lower()).find(fold(needle))
        return "\u2026%s\u2026" % flat[max(0, i - 60):i + len(needle) + 60] if i >= 0 else "(not found)"
    for x in spec.get("contains") or []:
        ctx.ev.row("holds %r" % x, around(str(x)), "present", fold(x) in text)
    for x in (spec.get("not_contains") or []) + (spec.get("must_not_contain") or []):
        ctx.ev.row("does not hold %r" % x, around(str(x)), "absent", fold(x) not in text)
    for k, want in (("matches", True), ("not_matches", False)):
        if spec.get(k):
            m = re.search(rx(spec[k]).pattern, flat, flags)
            ctx.ev.row("%s %s" % (k, spec[k]), m.group(0) if m else "(no match)", "a match" if want else "no match",
                       bool(m) == want)
    for para in spec.get("paragraphs_equal") or []:
        ctx.ev.row("a paragraph reads", para if fold(para) in lines else "(no such paragraph)", para, fold(para) in lines)
    if bad:
        return Outcome(False, "%s: %s" % (p, "; ".join(bad)))
    return Outcome(True, "%s holds what is asked" % p)


def _csv_rows(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text)))


def _field(row: dict, col: str) -> Any:
    for k, v in row.items():
        if norm_text(k) == norm_text(col):
            return v
    raise SpecError("the CSV has no column %r (columns %s)" % (col, list(row)))


def _lines_needs(spec: dict, scen: dict) -> list:
    out = file_needs("file")(spec, scen)
    src = str((spec.get("new_lines_cover") or {}).get("from_csv") or "")
    return out + ([Need("file", path=src)] if src.startswith("/") else [])


def _holds(line: str, value: Any) -> bool:
    """A new line holds a CSV value: the value's text (any case, spaces collapsed); a value with "; " in it is
 several parts, each held, in any order and with any joiner."""
    ln = norm_text(line)
    parts = [norm_text(x) for x in str("" if value is None else value).split("; ")]
    return all(x in ln for x in parts if x)


@check("text_lines_added", roles=("stage", "rubric"), needs=_lines_needs,
       params=("file", "start", "new_lines_cover", "lines", "new_lines_match"), required=("file",))
def text_lines_added(spec: dict, ctx: Ctx) -> Outcome:
    """Lines were only added to the file (every start line kept, in order). ``new_lines_cover``: the CSV's rows
 picked by ``where`` (column: value, any case) are each covered by exactly one new non-blank line holding every
 ``each_line_contains`` column's value (any case, spaces collapsed); ``exactly``: no other new non-blank line.
 ``lines``: the new non-blank lines equal these, in order. A value with "; " in it is several parts, each held in
 any order. ``new_lines_match``: every new non-blank line matches this regular expression (``re.search``,
 anchored by the author), checked before the rest."""
    p = param(spec, "file", str)
    f = ctx.must(p)
    start = spec.get("start")
    sp = ctx.ref({"path": start}) if start else ctx.ref("start", p)   # a data file, else the start file at p
    old = sp.read_text(errors="replace").splitlines()
    new = f.read_text(errors="replace").splitlines()
    sm = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    removed, added = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("delete", "replace"):
            removed.extend(old[i1:i2])
        if tag in ("insert", "replace"):
            added.extend(new[j1:j2])
    removed = [x for x in removed if x.strip()]
    added_nb = [x for x in added if x.strip()]
    ctx.ev.labels("the lines of %s at the end" % p, "the start file's lines (only additions allowed)")
    ctx.ev.text_diff(Path(p).name, "\n".join(new), "\n".join(old))
    if removed:
        return Outcome(False, "start lines were changed or removed, for example %r" % removed[0])
    if spec.get("new_lines_match"):
        pat = rx(str(spec["new_lines_match"]), "new_lines_match")
        off = [x for x in added_nb if not pat.search(x)]
        for x in added_nb:
            ctx.ev.row("a new line's form", x, "matches %s" % spec["new_lines_match"], bool(pat.search(x)))
        if off:
            return Outcome(False, "%d new line(s) not in the list's form %s, for example %r" % (
                len(off), spec["new_lines_match"], off[0]))
    if spec.get("lines") is not None:
        want = [_norm_ws(x) for x in spec["lines"]]
        got = [_norm_ws(x) for x in added_nb]
        return Outcome(got == want, "the new lines are %r%s" % (got[:6], "" if got == want else ", want %r" % want[:6]))
    cover = spec.get("new_lines_cover")
    if not isinstance(cover, dict) or not cover.get("from_csv"):
        raise SpecError("text_lines_added needs lines or new_lines_cover {from_csv, where, each_line_contains}")
    src = cover["from_csv"]
    cp = ctx.must(src) if str(src).startswith("/") else ctx.ref({"path": src})
    rows = _csv_rows(cp.read_text(errors="replace"))
    where = cover.get("where") or {}
    picked = [r for r in rows if all(norm_text(_field(r, k)) == norm_text(v) for k, v in where.items())]
    cols = list(cover.get("each_line_contains") or [])
    if not cols:
        raise SpecError("new_lines_cover needs each_line_contains")
    used, missing = set(), []
    for r in picked:
        vals = [_field(r, c) for c in cols]
        hits = [i for i, ln in enumerate(added_nb) if all(_holds(ln, v) for v in vals)]
        free = [i for i in hits if i not in used]
        if not free:
            missing.append(" / ".join(str(_field(r, c)) for c in cols))
        else:
            used.add(free[0])
    extra = [added_nb[i] for i in range(len(added_nb)) if i not in used]
    for r in picked:
        vals = " / ".join(str(_field(r, c)) for c in cols)
        hit = next((ln for ln in added_nb if all(_holds(ln, _field(r, c)) for c in cols)), None)
        ctx.ev.row("a new line for the CSV row %s" % vals, hit or "(none)", "a new line holding %s" % vals,
                   vals not in missing)
    bad = []
    if missing:
        bad.append("%d of %d rows have no new line: %s" % (len(missing), len(picked), missing[:3]))
    if cover.get("exactly") and extra:
        bad.append("%d new line(s) cover no row: %r" % (len(extra), extra[:3]))
    if not picked:
        bad.append("the CSV has no row where %s" % where)
    if bad:
        return Outcome(False, "; ".join(bad))
    return Outcome(True, "each of the %d rows where %s has its own new line in %s" % (len(picked), where, p))


def json_get(doc: Any, key: Any) -> tuple[bool, Any]:
    """(found, value) of a dotted key (``a.b.0.c``) or a list of keys. A key that itself holds dots (VS Code's
 ``editor.fontSize``) is found whole first."""
    if isinstance(key, str) and isinstance(doc, dict) and key in doc:
        return True, doc[key]
    parts = key if isinstance(key, list) else str(key).split(".")
    cur = doc
    for i, k in enumerate(parts):
        rest = ".".join(str(x) for x in parts[i:])
        if isinstance(cur, dict) and rest in cur:
            return True, cur[rest]
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        elif isinstance(cur, list) and str(k).isdigit() and int(k) < len(cur):
            cur = cur[int(k)]
        else:
            return False, None
    return True, cur


def load_json(p: Path) -> Any:
    """JSON, or VS Code's JSON with comments and trailing commas."""
    text = p.read_text(errors="replace")
    try:
        return json.loads(text)
    except ValueError:
        t = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))
        t = re.sub(r",(\s*[}\]])", r"\1", t)
        try:
            return json.loads(t)
        except ValueError as e:
            raise Fail("%s is not JSON: %s" % (p.name, e))


@check("json_key", roles=("stage", "rubric"), needs=file_needs("file"),
       params=("file", "key", "keys", "equals", "exists", "to", "one_of"), required=("file",))
def json_key(spec: dict, ctx: Ctx) -> Outcome:
    """Each key of the JSON file (VS Code's settings.json with comments allowed): equals ``equals``, is one of
 ``one_of``, equals its value in the start file (``to: start``), or exists / is absent (``exists``)."""
    p = param(spec, "file", str)
    keys = spec.get("keys") or ([spec["key"]] if "key" in spec else [])
    if not keys:
        raise SpecError("json_key needs key or keys")
    doc = load_json(ctx.must(p))
    start = load_json(ctx.ref("start", p)) if spec.get("to") == "start" else None
    bad, notes = [], []
    ctx.ev.labels("%s at the end" % p, "the start file's values" if start is not None else "what the scenario asks")
    for k in keys:
        found, v = json_get(doc, k)
        if "exists" in spec:
            ctx.ev.row(k, v if found else "(absent)", "present" if spec["exists"] else "(absent)",
                       bool(spec["exists"]) == found)
        elif start is not None:
            sf, sv = json_get(start, k)
            ctx.ev.row(k, v if found else "(absent)", sv if sf else "(absent)", (sf, sv) == (found, v))
        else:
            want = spec["equals"] if "equals" in spec else ("one of %s" % spec["one_of"] if "one_of" in spec else "(set)")
            ctx.ev.row(k, v if found else "(absent)", want, found and (
                v == spec["equals"] if "equals" in spec else v in spec["one_of"] if "one_of" in spec else True))
        if "exists" in spec:
            if bool(spec["exists"]) != found:
                bad.append("%s %s" % (k, "is missing" if spec["exists"] else "is set (%r)" % (v,)))
            continue
        if not found:
            bad.append("%s is missing" % k)
            continue
        if "equals" in spec and v != spec["equals"]:
            bad.append("%s is %r, want %r" % (k, v, spec["equals"]))
        elif "one_of" in spec and v not in spec["one_of"]:
            bad.append("%s is %r, not one of %r" % (k, v, spec["one_of"]))
        elif start is not None:
            sf, sv = json_get(start, k)
            if (sf, sv) != (True, v):
                bad.append("%s is %r, at the start %r" % (k, v, sv if sf else "unset"))
        notes.append("%s = %r" % (k, v))
    if bad:
        return Outcome(False, "%s: %s" % (p, "; ".join(bad)))
    return Outcome(True, "%s: %s" % (p, "; ".join(notes) or "as asked"))


def stat_command(path: str) -> list:
    return ["stat", "-c", "%a|%U|%G|%F", path]


@check("shell_state", roles=("stage", "rubric"),
       needs=lambda s, c: [Need("command", command=stat_command(p)) for p in _paths(s)]
       + ([Need("file", path=p) for p in _paths(s)] if s.get("contains") is not None else []),
       params=("path", "paths", "exists", "mode", "owner", "group", "type", "contains"))
def shell_state(spec: dict, ctx: Ctx) -> Outcome:
    """Each path's state from ``stat`` in the VM: it exists (or not, ``exists: false``), with permission bits
 ``mode`` (octal text such as "644"), ``owner``, ``group``, ``type`` (regular file, directory, symbolic link),
 and its content holds ``contains``."""
    bad, notes = [], []
    for p in _paths(spec):
        e = ctx.state.command(stat_command(p))
        out = str(e.get("output") or "").strip()
        exists = e.get("returncode") == 0 and "|" in out
        if spec.get("exists") is False:
            (bad if exists else notes).append("%s %s" % (p, "exists" if exists else "is absent"))
            continue
        if not exists:
            bad.append("no %s" % p)
            continue
        mode, owner, group, ftype = (out.split("|") + ["", "", "", ""])[:4]
        for k, got in (("mode", mode), ("owner", owner), ("group", group), ("type", ftype)):
            if spec.get(k) is not None:
                ctx.ev.row("%s %s" % (p, k), got, spec[k], str(spec[k]).lstrip("0") == got.lstrip("0") or (
                    k == "type" and str(spec[k]).lower() in got.lower()))
        for k, got in (("mode", mode), ("owner", owner), ("group", group), ("type", ftype)):
            if spec.get(k) is not None and str(spec[k]).lstrip("0") != got.lstrip("0") and \
                    not (k == "type" and str(spec[k]).lower() in got.lower()):
                bad.append("%s %s is %s, want %s" % (p, k, got, spec[k]))
        if spec.get("contains") is not None:
            f = ctx.final(p)
            if f is None or str(spec["contains"]) not in f.read_text(errors="replace"):
                bad.append("%s does not hold %r" % (p, spec["contains"]))
        notes.append("%s %s" % (p, out))
    if bad:
        return Outcome(False, "; ".join(bad))
    return Outcome(True, "; ".join(notes))


def _cmd_needs(spec: dict, scen: dict) -> list:
    if spec.get("command") is None:
        return []
    return [Need("command", command=spec["command"], shell=bool(spec.get("shell", isinstance(spec["command"], str))))]


def command_result(spec: dict, ctx: Ctx) -> tuple[bool, str]:
    """``command`` (text runs in a shell unless ``shell: false``; a list runs as argv) at collection: its output
 matches ``pattern`` and not ``not_pattern``, equals ``equals`` (trimmed), and its exit code is ``returncode``
 when given."""
    cmd = spec.get("command")
    if cmd is None:
        raise SpecError("needs command")
    shell = bool(spec.get("shell", isinstance(cmd, str)))
    from ..outputs import command_for

    e = command_for(ctx.state, cmd, shell, ctx.pins) or ctx.state.command(cmd, shell)
    out = str(e.get("output") or "")
    bad = []
    if spec.get("returncode") is not None and e.get("returncode") != int(spec["returncode"]):
        bad.append("exit code %s, want %s" % (e.get("returncode"), spec["returncode"]))
    if spec.get("pattern") and not rx(spec["pattern"]).search(out):
        bad.append("its output does not match %s" % spec["pattern"])
    if spec.get("not_pattern"):
        m = rx(spec["not_pattern"]).search(out)
        if m:
            bad.append("its output holds %r (not_pattern %s)" % (m.group(0), spec["not_pattern"]))
    if spec.get("equals") is not None and out.strip() != str(spec["equals"]).strip():
        bad.append("its output is %r, want %r" % (out.strip()[:80], str(spec["equals"])[:80]))
    short = " ".join(out.split())[:120]
    ctx.ev.labels("the command's output at the end of the call", "what the output must show")
    want = {k: spec[k] for k in ("pattern", "not_pattern", "equals", "returncode") if spec.get(k) is not None}
    ctx.ev.row(spec.get("where") or "the output of %s" % (cmd if isinstance(cmd, str) else " ".join(map(str, cmd)))[:120],
               out.strip()[:400], want, not bad)
    # a spoken folder or file name matched ignoring letter case (state.py, case_resolve)
    case = ""
    if e.get("path_case"):
        from ..state import path_case_note

        case = "; " + path_case_note(e["path_case"]) + (" (re-derived offline: %s)" % e["rederived"]
                                                       if e.get("rederived") else "")
        ctx.ev.row("the path as the agent spelled it", ", ".join(x["found"] for x in e["path_case"]),
                   ", ".join(x["said"] for x in e["path_case"]), None)
    if bad:
        return False, "%s: %s (output %r)%s" % (spec.get("where") or "the command", "; ".join(bad), short, case)
    return True, "%s: output %r%s" % (spec.get("where") or "the command", short, case)


@check("command_output", roles=("stage", "rubric"), needs=_cmd_needs,
       params=("command", "shell", "pattern", "not_pattern", "equals", "returncode", "where"), required=("command",))
def command_output(spec: dict, ctx: Ctx) -> Outcome:
    """A command run in the VM at collection (git logs, listings): see ``command_result``."""
    ok, note = command_result(spec, ctx)
    return Outcome(ok, note)
