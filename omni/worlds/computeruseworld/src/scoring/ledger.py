# the saved-files ledger and the name rules the resolver uses
"""What the agent wrote to disk, and under which name, derived from the call's own record.

Plain words: when an agent tool saves, exports, encodes, downloads, copies, moves or archives a file, its reply (in
``actions.jsonl``) says where the file went. This module reads those replies after the call and lists each file with
its format, the time it was completed and the stage that was in progress. The collector then fetches every listed file
(so a file saved under a slightly wrong name is kept), and the resolver (``Ctx.final``) judges content on it. the project's
rule: "if the task is about renaming only then check exact name, otherwise only check content."

Everything here is harness-side: it reads ``actions.jsonl`` and ``events.jsonl`` and changes no app_op.

The ledger is ``post/saved_files.json``::

 {"schema": "cuw-saved-files-1", "files": [{"path", "tool", "kind", "action_id", "format", "t", "stage",
 "source", "certain", "job", "job_state"}],
 "unattributed": [{"tool", "action_id", "t", "stage", "command"}]}

``path`` is absolute on the VM (None when the reply names no absolute path: a relative code path, a glob). ``source``
says where the path came from (``detail.path``, ``job.outputs``, ``args.path``...), ``certain`` is False when the
path is a guess (a copy's destination folder plus the source's file name). ``unattributed`` lists shell commands
that look like they write files (``os_run_command``, ``code_run``, ``vscode_run_in_terminal``): their outputs cannot be
derived from a reply, so they are reported, not fetched.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Optional

SCHEMA = "cuw-saved-files-1"
HOME = "/home/user"

# extensions that are the same format under two spellings
EXT_SYNONYMS = {"jpeg": "jpg", "tiff": "tif", "htm": "html", "mpeg": "mpg"}

# tools whose reply names the file(s) they wrote: tool name -> kind
WRITER_TOOLS = {
    "calc_save": "save", "impress_save": "save", "writer_save": "save",
    "audacity_export_audio": "export", "gimp_export_image": "export", "shotcut_export": "export",
    "vlc_snapshot_frame": "snapshot", "vlc_convert": "convert",
    "handbrake_encode": "encode", "handbrake_start_queue": "encode",
    "chrome_download": "download", "thunderbird_save_attachments": "save",
    "os_copy": "copy", "os_move": "move", "os_archive": "archive",
    "code_write_file": "create", "vscode_create_file": "create", "vscode_rename_file": "rename",
}
SHELL_TOOLS = ("os_run_command", "code_run", "vscode_run_in_terminal")
WRITING_WORDS = re.compile(r"(\bcp\b|\bmv\b|\bffmpeg\b|\bconvert\b|\bzip\b|\btar\b|\btee\b|\bsoffice\b|\bpandoc\b|"
                           r"\bsox\b|\bwget\b|\bcurl\b|\bsed -i\b|\binstall\b|>|\s-o\s|--output)")


# ------------------------------------------------------------------ names
def split_ext(name: str) -> tuple[str, str]:
    stem, ext = os.path.splitext(name)
    return stem, ext.lstrip(".").lower()


def ext_family(path: str) -> str:
    """A path's extension in its canonical spelling (``jpeg`` is ``jpg``); "" for none."""
    ext = split_ext(os.path.basename(str(path or "")))[1]
    return EXT_SYNONYMS.get(ext, ext)


def norm_name(name: str) -> str:
    """A file name with letter case, whitespace, underscores and hyphens taken out and the extension in its
 canonical spelling: ``Supplier Invoices October Checked.xlsx`` equals ``supplier_invoices-october checked.XLSX``."""
    stem, ext = split_ext(os.path.basename(str(name)))
    return re.sub(r"[\s_\-]+", "", stem).casefold() + "." + EXT_SYNONYMS.get(ext, ext)


def name_relation(expected: str, actual: str) -> str:
    """``exact`` (same path), ``close`` (same folder, same name after the normalisation), else ``wrong``."""
    if expected == actual:
        return "exact"
    if os.path.dirname(expected) == os.path.dirname(actual) and norm_name(expected) == norm_name(actual):
        return "close"
    return "wrong"


def expand(p: Any) -> Optional[str]:
    """An absolute VM path from a tool's text (``~`` is /home/user); None for a relative path or a glob."""
    if not isinstance(p, str) or not p.strip():
        return None
    p = p.strip()
    if p == "~" or p.startswith("~/"):
        p = HOME + p[1:]
    if not p.startswith("/") or any(c in p for c in "*?[]"):
        return None
    return os.path.normpath(p)


# ------------------------------------------------------------------ deriving
def _agent(a: dict) -> bool:
    return str(a.get("actor", "")).upper() in ("AGENT", "ACTOR.AGENT")


def _landed_ok(a: dict) -> Optional[dict]:
    """The reply of an agent call that took effect, else None."""
    state = str(a.get("state") or "").upper().split(".")[-1]
    res = a.get("result")
    if state not in ("COMPLETED", "CANCEL_LATE") or not isinstance(res, dict):
        return None
    if res.get("ok") is False or str(res.get("status", "completed")) != "completed" or res.get("error"):
        return None
    return res


def _job_outputs(detail: dict) -> tuple[list, dict]:
    job = detail.get("job") if isinstance(detail.get("job"), dict) else {}
    return [o for o in (job.get("outputs") or []) if isinstance(o, str)], job


def _paths_of(tool: str, args: dict, res: dict) -> list[tuple[Optional[str], str, bool, dict]]:
    """[(path, source, certain, extra)] the call wrote. A path is None when the reply gives none we can use."""
    detail = res.get("detail") if isinstance(res.get("detail"), dict) else {}
    receipt = res.get("receipt") if isinstance(res.get("receipt"), dict) else {}
    out: list[tuple[Optional[str], str, bool, dict]] = []
    if tool in ("calc_save", "impress_save", "writer_save", "chrome_download"):
        p = expand(detail.get("path"))
        if p:
            out.append((p, "detail.path", True, {"how": detail.get("how")}))
    elif tool == "audacity_export_audio":
        m = re.search(r'Export2: Filename="([^"]+)"', json.dumps(detail.get("commands") or []).replace('\\"', '"'))
        p = expand(m.group(1) if m else args.get("path"))
        if p:
            out.append((p, "detail.commands" if m else "args.path", True, {}))
    elif tool in ("gimp_export_image", "vlc_snapshot_frame"):
        p = expand(args.get("path"))
        if p is None:
            m = re.search(r" to (/\S.*?)\.?$", str(receipt.get("summary") or ""))
            p = expand(m.group(1)) if m else None
        if p:
            out.append((p, "args.path", True, {}))
    elif tool in ("shotcut_export", "vlc_convert", "handbrake_encode", "handbrake_start_queue"):
        outs, job = _job_outputs(detail)
        extra = {"job": job.get("id") or receipt.get("id"), "job_state": job.get("state") or receipt.get("state")}
        for o in outs:
            out.append((expand(o), "job.outputs", True, extra))
        for o in detail.get("paths") or []:
            if expand(o) not in [x[0] for x in out]:
                out.append((expand(o), "detail.paths", True, extra))
        if not out:
            p = expand(args.get("destination") or args.get("file") or args.get("output"))
            if p:
                out.append((p, "args", False, extra))
    elif tool == "thunderbird_save_attachments":
        bridge = detail.get("bridge") if isinstance(detail.get("bridge"), dict) else {}
        for o in bridge.get("paths") or []:
            out.append((expand(o), "detail.bridge.paths", True, {}))
    elif tool in ("os_copy", "os_move"):
        dest = expand(args.get("destination"))
        srcs = [s for s in (args.get("sources") or []) if isinstance(s, str)]
        for s in srcs:
            sp = expand(s)
            if dest is None:
                continue
            if sp is None:      # a glob: the names are not in the reply
                out.append((None, "args.sources(glob)", False, {"pattern": s, "folder": dest}))
                continue
            out.append((os.path.join(dest, os.path.basename(sp)), "args.destination+source", False, {}))
            if len(srcs) == 1 and split_ext(dest)[1]:      # a copy given a file name: the destination itself
                out.append((dest, "args.destination", False, {}))
    elif tool == "os_archive":
        if str(args.get("action") or "compress").lower().startswith("compress"):
            p = expand(args.get("archive") or args.get("destination"))
            if p:
                out.append((p, "args.archive", True, {}))
    elif tool in ("code_write_file", "vscode_create_file"):
        p = expand(args.get("path"))
        if p is None:
            m = re.search(r"(~/\S+|/\S+)", str(receipt.get("summary") or ""))
            p = expand(m.group(1)) if m else None
        out.append((p, "args.path" if p else "relative", bool(p), {} if p else {"raw": args.get("path")}))
    elif tool == "vscode_rename_file":
        old = expand(args.get("path"))
        if old and args.get("new_name"):
            out.append((os.path.join(os.path.dirname(old), str(args["new_name"])), "args.new_name", True, {}))
    return out


def stage_of(t: float, stage_ids: list, counted: list, reports: list) -> Optional[str]:
    """The stage in progress at time ``t``: the last stage whose request was counted by then (``counted`` [(t, n)]),
 else the first stage whose report is not before ``t`` (``reports`` [(t, stage)])."""
    n = 0
    for tc, k in counted:
        if tc <= t:
            n = max(n, int(k))
    if n and stage_ids and n <= len(stage_ids):
        return str(stage_ids[n - 1])
    for tr, st in sorted(reports):
        if tr >= t:
            return st
    return None


def derive(actions: Iterable[dict], events: Iterable[dict] = (), stage_ids: Optional[list] = None) -> dict:
    """The ledger of one call, from its actions and events (both as lists of dicts)."""
    counted, reports = [], []
    for e in events:
        p = e.get("payload") or {}
        if e.get("kind") == "user_plan_request_counted" and isinstance(p.get("n"), int):
            counted.append((float(p.get("t", e.get("t_mono")) or 0.0), p["n"]))
        elif e.get("kind") in ("stage_reported", "user_plan_stage_reported"):
            st = str(p.get("stage") or p.get("stage_id") or "")
            if st:
                reports.append((float(e.get("t_mono") or 0.0), st))
    if not stage_ids:
        stage_ids = [s for _t, s in sorted(reports)]
    files, unattributed = [], []
    for a in sorted((x for x in actions if _agent(x)), key=lambda x: float(x.get("t_completed") or x.get("t_started") or 0)):
        tool = str(a.get("name") or "")
        res = _landed_ok(a)
        if res is None:
            continue
        args = a.get("args") if isinstance(a.get("args"), dict) else {}
        t = float(a.get("t_completed") or a.get("t_started") or 0.0)
        stage = stage_of(t, stage_ids, counted, reports)
        if tool in SHELL_TOOLS:
            cmd = str(args.get("command") or "")
            if WRITING_WORDS.search(cmd):
                unattributed.append({"tool": tool, "action_id": a.get("action_id"), "t": round(t, 3), "stage": stage,
                                     "command": cmd[:200]})
            continue
        kind = WRITER_TOOLS.get(tool)
        if kind is None:
            continue
        for path, source, certain, extra in _paths_of(tool, args, res):
            detail = res.get("detail") if isinstance(res.get("detail"), dict) else {}
            fmt = str(detail.get("format") or "").lower() or (split_ext(path)[1] if path else "")
            row = {"path": path, "tool": tool, "kind": kind, "action_id": a.get("action_id"),
                   "format": EXT_SYNONYMS.get(fmt, fmt), "t": round(t, 3), "stage": stage, "source": source,
                   "certain": certain}
            row.update({k: v for k, v in extra.items() if v is not None})
            files.append(row)
    return {"schema": SCHEMA, "files": files, "unattributed": unattributed}


def derive_record(record: Path, stage_ids: Optional[list] = None) -> dict:
    """The ledger of the call record at ``record`` (a folder with actions.jsonl and events.jsonl)."""
    from .calllog import jlines

    record = Path(record)
    return derive(jlines(record / "actions.jsonl"), jlines(record / "events.jsonl"), stage_ids)


def write(record: Path, ledger: dict) -> Path:
    p = Path(record) / "post" / "saved_files.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ledger, indent=1, ensure_ascii=False) + "\n")
    return p


def load(record_post: Path) -> Optional[dict]:
    p = Path(record_post) / "saved_files.json"
    try:
        return json.loads(p.read_text()) if p.is_file() else None
    except ValueError:
        return None


def fetchable(ledger: dict, limit: int = 60) -> list[str]:
    """The absolute paths the collector fetches, oldest first, each once."""
    seen: list[str] = []
    for f in ledger.get("files") or []:
        p = f.get("path")
        if p and p not in seen:
            seen.append(p)
    return seen[-limit:]
