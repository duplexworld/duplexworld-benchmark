# ComputerUseWorld code backend (VM side): read, write, edit, search and list files, run commands and jobs, each shown in VS Code
"""code_tools: the VM-side backend of the `code` app, the coding tools of the ide family.

Plain version. These are the tools a coding assistant has in an editor: read a file, write one, change an exact piece
of text in it, search the project, list its files, run a command and get back what it printed, and follow a command
left running in the background. What a tool fetched from the project is its result (the IDE exception to "results
are receipts", docs/CONTRACT.md section 6): the lines read, the matches found, the files listed, the command's output
and exit code. Everything stays visible to the user: each read is shown in an editor tab of VS Code, each edit goes
into the open editor (live, undoable), and each command is echoed, with its output, in a VS Code terminal named
"Assistant". Nothing here adds anything the agent did not ask for: no summaries, no lint, no tests after an edit.

How it reaches the desktop:
 - files: directly on the disk, except that an edit or an overwrite of a file VS Code has open (its folder is open
 in the window, or the file is in a tab) goes through the VS Code bridge's WorkspaceEdit (vscode.py), so the
 editor shows it at once and Ctrl+Z takes it back;
 - commands: `bash -c` in their own process group, as a core job (core.start_job: stdout and stderr interleaved in
 one log, the exit status in a file); a foreground command runs under `timeout`, a background one runs until it
 ends or is stopped;
 - the screen: the bridge's `reveal` (a read in a preview tab, the lines lit for a moment), `term` (the Assistant
 terminal: each command and its output as it runs, each search, listing and job read) and `diff`. Showing is
 cosmetic: a bridge that is down never fails a tool, the record says it was not shown (`_detail.shown`).

Where a path starts: a path that does not start with / or ~ is taken from the folder open in VS Code, else from the
home folder (the same rule as the vscode and os tools).

The result the agent gets: the receipt (`summary`, a short id) plus, through the harness's passthrough for this app
only (desktop.app_ops.output_passthrough in config/world.yaml), `output` and `exit_code` from `_detail`. The rest of
`_detail` (the whole log up to IDE_LIMITS record_log_max_bytes, the log's path, timings, how it was shown) is for the
call record only.

Limits come from config/world.yaml `ide:`; the harness adds them to every request as the hidden argument `limits`
(apps.registry.bridge_args). IDE_LIMITS below are the same defaults, for a request without them (tests, setup).

Ops for agent tools (tool `code_<verb>`): read_file write_file edit_file search list_files run job
Ops for the harness: locate snapshot run_status (the poll of a running command or a wait) show_diff
Python >= 3.8, standard library only.
"""
import codecs
import fnmatch
import json
import mimetypes
import os
import re
import time
import urllib.error
import urllib.request

try:  # same folder in the VM, or the app_ops package in the world
    from . import os_desktop as osd  # type: ignore
    from . import vscode as vs  # type: ignore
except Exception:  # noqa: BLE001
    import os_desktop as osd  # type: ignore
    import vscode as vs  # type: ignore

AppOpError = osd.AppOpError
VERSION = "code_tools-0.1"
APP = "code"

# config/world.yaml `ide:` (the harness sends its values as `limits`); these defaults match it
IDE_LIMITS = {
    "output_max_bytes": 8192,        # a command's output, a search's or a listing's: head and tail kept above this
    "read_lines": 300,               # lines a read returns when line_count is not given
    "read_lines_max": 600,           # the most lines one read returns
    "read_line_chars": 2000,         # a longer line is cut, and says so
    "read_max_bytes": 65536,         # a read stops early above this many bytes of text
    "run_timeout_s": 90,             # a foreground command's time limit when timeout_s is not given
    "run_timeout_max_s": 600,        # the longest a foreground command may run
    "inline_wait_s": 3.0,            # how long an op waits for a command before the harness polls it
    "job_wait_max_s": 600,           # the longest code_job's wait
    "search_max_matches": 200,       # matching lines a search returns
    "search_max_file_bytes": 4194304,  # files larger than this are not searched
    "list_max_entries": 500,         # entries a listing returns
    "record_log_max_bytes": 1048576,  # how much of a command's log the call record keeps (the full log stays in the VM)
}
MAX_COMMAND_CHARS = 20000
BACKGROUND_PEEK_S = 1.0              # a background command that ends within this is reported as ended
RUN_GRACE_S = 15.0                   # the poll gives up this long after a foreground command's timeout
TIMEOUT_KILL_AFTER_S = 5             # timeout -k: SIGKILL this long after SIGTERM
TIMEOUT_EXIT_CODES = (124, 137)      # timeout's own exit codes (time is up; killed after it)
IGNORED_DIRS = (".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
                ".pytest_cache", ".ruff_cache", ".tox", ".ipynb_checkpoints", ".cache")
SEARCH_LINE_CHARS = 300
JOB_META_EXT = ".code"               # <job dir>/<job id>.code: the command, its folder, the read offset
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
_JOB_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
_BINARY_MAGIC = ((b"\x89PNG", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"),
                 (b"%PDF", "application/pdf"), (b"PK\x03\x04", "application/zip"), (b"\x1f\x8b", "application/gzip"),
                 (b"\x7fELF", "application/x-executable"), (b"RIFF", "audio/x-wav or video"))


# --------------------------------------------------------------------------- arguments and limits
def limits(a):
    """IDE_LIMITS with the request's `limits` (config/world.yaml ide:) over them."""
    out = dict(IDE_LIMITS)
    got = a.get("limits")
    if got is None:
        return out
    if not isinstance(got, dict):
        raise AppOpError("bad_argument", "limits must be an object")
    unknown = sorted(set(got) - set(IDE_LIMITS))
    if unknown:
        raise AppOpError("bad_argument", "unknown limits %s" % unknown)
    for k, v in got.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            raise AppOpError("bad_argument", "limits.%s must be a positive number" % k)
        out[k] = v
    return out


def _int_arg(a, name, default=None, lo=None, hi=None):
    v = a.get(name, default)
    if v is None:
        return None
    if isinstance(v, bool):
        raise AppOpError("bad_argument", "%s must be a whole number" % name)
    try:
        if isinstance(v, str):
            v = v.strip()
        f = float(v)
    except (TypeError, ValueError):
        raise AppOpError("bad_argument", "%s must be a whole number" % name)
    if f != int(f):
        raise AppOpError("bad_argument", "%s must be a whole number" % name)
    v = int(f)
    if lo is not None and v < lo:
        raise AppOpError("bad_argument", "%s must be at least %d" % (name, lo))
    if hi is not None and v > hi:
        raise AppOpError("bad_argument", "%s must be at most %d" % (name, hi))
    return v


def _num_arg(a, name, default):
    v = a.get(name, default)
    if isinstance(v, bool):
        raise AppOpError("bad_argument", "%s must be a number of seconds" % name)
    try:
        return float(v)
    except (TypeError, ValueError):
        raise AppOpError("bad_argument", "%s must be a number of seconds" % name)


# --------------------------------------------------------------------------- where a path starts
def workspace_folder():
    """The first folder open in VS Code (vscode.open_folders: the bridge, else VS Code's record of its last window
 while a window's title names it), or None."""
    for f in vs.open_folders():
        if isinstance(f, str) and os.path.isdir(f):
            return f
    return None


def base_folder():
    return workspace_folder() or osd.HOME


def resolve(p):
    """A path as the agent wrote it: absolute, ~, or relative to the folder open in VS Code, else to the home folder
 (vscode.resolve_tool_path, the rule every ide tool follows)."""
    return vs.resolve_tool_path(p)[0]


def display(path, base=None):
    """A path as the tools show it: relative to the open folder when inside it, else with ~ for home."""
    base = base or workspace_folder()
    if base and (path == base or path.startswith(base.rstrip("/") + "/")):
        rel = os.path.relpath(path, base)
        return "." if rel == "." else rel
    return osd._short(path)

def not_found(given, path, lead=""):
    """not_found for a path the agent gave that is not there. A relative one names the folder it was taken from, worded
 as the vscode tools word it (vscode._missing), since both resolve it the same way; `lead` goes before the path."""
    s = given.strip() if isinstance(given, str) else ""
    if s and not s.startswith(("/", "~", "file://")):
        return AppOpError("not_found", lead + str(vs._missing(s, path, vs.open_folders())))
    return AppOpError("not_found", "%s%s does not exist" % (lead, display(path)))


# --------------------------------------------------------------------------- the bridge (cosmetic: never fails a tool)
def _core():
    return osd.core_module()


def request_auth():
    """The harness's per-call token of the request being served (core.current_auth), or None."""
    c = _core()
    fn = getattr(c, "current_auth", None) if c is not None else None
    return fn() if callable(fn) else None


def bridge_call(info, name, args=None, timeout=10.0):
    """vscode.bridge_call with the harness's token (the bridge refuses its acting endpoints without it once armed)."""
    headers = {"Content-Type": "application/json"}
    tok = request_auth()
    if tok:
        headers["X-CUW-Auth"] = tok
    req = urllib.request.Request("http://127.0.0.1:%d/%s" % (int(info["port"]), name),
                                 data=json.dumps(args or {}).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            reply = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise AppOpError("unavailable", "VS Code refused the request (HTTP %d)" % e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AppOpError("unavailable", "VS Code did not answer (%s)" % e)
    if not reply.get("ok"):
        raise AppOpError("failed", "VS Code refused: %s" % reply.get("error"))
    return reply.get("result")


def _live_bridge(path=None):
    """The running bridge of the window that has `path` in its folders (any window when path is None), or None."""
    wins = vs.bridge_windows()
    if path:
        wins = [w for w in wins if any(path == r or path.startswith(r.rstrip("/") + "/")
                                       for r in (w.get("folders") or []) if isinstance(r, str))] or wins
    for w in wins[:1]:
        try:
            bridge_call(w, "ping", timeout=3)
            return w
        except AppOpError:
            return None
    return None


def editor_bridge(path):
    """The bridge to edit `path` through: VS Code has the file's folder open, or the file open in a tab. None: the
 edit goes to the disk (VS Code reloads a file that changed on the disk when it has no unsaved changes)."""
    info = _live_bridge(path)
    if info is None:
        return None
    if any(path == r or path.startswith(r.rstrip("/") + "/") for r in (info.get("folders") or [])
           if isinstance(r, str)):
        return info
    try:
        st = bridge_call(info, "state", timeout=4) or {}
    except AppOpError:
        return None
    tabs = [t.get("path") for t in st.get("tabs") or [] if isinstance(t, dict)]
    return info if path in tabs else None


def show(name, args, path=None, timeout=5.0):
    """A cosmetic bridge call (reveal, term, diff): True when VS Code showed it, False otherwise."""
    try:
        info = _live_bridge(path)
        if info is None:
            return False
        res = bridge_call(info, name, args, timeout=timeout) or {}
        return bool(res.get("shown", True))
    except Exception:  # noqa: BLE001 - showing never fails the tool
        return False


def term_write(text, path=None):
    return show("term", {"action": "write", "text": text}, path)


# --------------------------------------------------------------------------- text
def clean_output(raw):
    """Bytes a program printed -> text as a terminal would leave it: UTF-8 (bad bytes replaced), colour and cursor
 codes removed, a line redrawn with carriage returns (a progress bar) kept as its last state."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    text = _ANSI.sub("", text).replace("\r\n", "\n")
    if "\r" in text:
        text = "\n".join(line.rsplit("\r", 1)[-1] if "\r" in line.rstrip("\r") else line.rstrip("\r")
                         for line in text.split("\n"))
    return text


def keep_head_and_tail(text, max_bytes, log_path=None, what="output"):
    """`text` when it fits in max_bytes; else its first and last lines with a line in between saying how much was
 left out and where the whole of it is."""
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text, False
    head_b, tail_b = int(max_bytes * 0.4), int(max_bytes * 0.6)
    head = data[:head_b].decode("utf-8", "ignore")
    tail = data[-tail_b:].decode("utf-8", "ignore")
    if "\n" in head:
        head = head[:head.rfind("\n") + 1]
    if "\n" in tail:
        tail = tail[tail.find("\n") + 1:]
    left_out = text[len(head):len(text) - len(tail)] if len(head) + len(tail) <= len(text) else ""
    lines = left_out.count("\n")
    where = "; the whole %s is in %s" % (what, log_path) if log_path else ""
    mid = "[... %d lines (%d bytes) left out here%s ...]\n" % (lines, len(left_out.encode("utf-8")), where)
    return head + mid + tail, True


def sniff_binary(path, head):
    """(mime type, True) when the file is not text, else (None, False)."""
    for magic, mime in _BINARY_MAGIC:
        if head.startswith(magic):
            return mime, True
    if b"\x00" in head:
        return mimetypes.guess_type(path)[0] or "application/octet-stream", True
    try:
        codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
    except UnicodeDecodeError:
        return mimetypes.guess_type(path)[0] or "application/octet-stream", True
    return None, False


def human_size(n):
    if n < 1024:
        return "%d B" % n
    for unit in ("KB", "MB", "GB"):
        n /= 1024.0
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit)
    return "%d B" % n


def _read_head(path, n=8192):
    with open(path, "rb") as f:
        return f.read(n)


def _eol_of(text):
    return "\r\n" if "\r\n" in text else "\n"


# --------------------------------------------------------------------------- code.read_file
def op_read_file(a):
    lim = limits(a)
    given = osd._str_arg(a, "path")
    path = resolve(given)
    if not os.path.exists(path):
        raise not_found(given, path)
    if os.path.isdir(path):
        raise AppOpError("bad_argument", "%s is a folder; list it with code_list_files" % display(path))
    try:
        size = os.path.getsize(path)
        head = _read_head(path)
    except OSError as e:
        raise AppOpError("permission_denied", "%s cannot be read: %s" % (display(path), e.strerror or e))
    start = _int_arg(a, "start_line", 1, lo=1)
    want = _int_arg(a, "line_count", int(lim["read_lines"]), lo=1)
    count = min(want, int(lim["read_lines_max"]))
    mime, binary = sniff_binary(path, head)
    if binary:
        shown = show("reveal", {"path": path, "binary": True}, path)
        return {"summary": "%s is not a text file: %s, %s." % (display(path), mime, human_size(size)),
                "_detail": {"output": "binary file: %s, %s" % (mime, human_size(size)), "binary": True,
                            "mime": mime, "size": size, "shown": shown}}
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("utf-8", "replace")
    lines = text.splitlines()
    total = len(lines)
    if total == 0:
        shown = show("reveal", {"path": path, "start": 1, "end": 1}, path)
        return {"summary": "%s is empty." % display(path), "_detail": {"output": "", "lines": [0, 0, 0],
                                                                       "shown": shown}}
    if start > total:
        raise AppOpError("bad_argument", "start_line %d is past the end of %s, which has %d lines"
                         % (start, display(path), total))
    out, used, last = [], 0, start - 1
    cut_lines = 0
    for n in range(start, min(total, start + count - 1) + 1):
        line = lines[n - 1]
        if len(line) > int(lim["read_line_chars"]):
            line = line[:int(lim["read_line_chars"])] + " [line cut at %d characters]" % int(lim["read_line_chars"])
            cut_lines += 1
        row = "%6d\t%s" % (n, line)
        if used + len(row.encode("utf-8")) + 1 > int(lim["read_max_bytes"]) and out:
            break
        out.append(row)
        used += len(row.encode("utf-8")) + 1
        last = n
    words = "Read lines %d to %d of %d of %s" % (start, last, total, display(path))
    if last < total:
        words += "; the file goes on after line %d" % last
    if want > count:
        words += " (a read returns at most %d lines)" % count
    shown = show("reveal", {"path": path, "start": start, "end": last}, path)
    return {"summary": words + ".", "_detail": {"output": "\n".join(out), "lines": [start, last, total],
                                                 "cut_lines": cut_lines, "size": size, "shown": shown}}


# --------------------------------------------------------------------------- code.write_file
def op_write_file(a):
    path = resolve(osd._str_arg(a, "path"))
    text = a.get("text")
    if not isinstance(text, str):
        raise AppOpError("bad_argument", "text must be a string")
    osd.refuse_gui_input(text, what="the text names")
    overwrite = osd._bool_arg(a, "overwrite", False)
    if os.path.isdir(path):
        raise AppOpError("exists", "%s is a folder" % display(path))
    existed = os.path.exists(path)
    if existed and not overwrite:
        raise AppOpError("exists", "%s already exists; set overwrite to replace it" % display(path))
    via = "disk"
    if existed:
        info = editor_bridge(path)
        if info is not None:
            doc = bridge_call(info, "doc", {"path": path})
            s, e, repl = vs.minimal_span(doc["text"], text)
            ls, cs = vs.offset_to_pos(doc["text"], s)
            le, ce = vs.offset_to_pos(doc["text"], e)
            res = bridge_call(info, "edit", {"path": path, "start": [ls, cs], "end": [le, ce], "text": repl,
                                             "save": True, "expect_version": doc["version"]})
            if res.get("applied") and res.get("saved"):
                via = "editor"
    if via == "disk":
        parent = os.path.dirname(path)
        try:
            os.makedirs(parent, exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        except OSError as e:
            raise AppOpError("permission_denied", "%s cannot be written: %s" % (display(path), e.strerror or e))
    n = len(text.splitlines())
    shown = show("reveal", {"path": path, "start": 1, "end": max(1, min(n, 40))}, path)
    return {"summary": "%s %s, %d line%s." % ("Replaced" if existed else "Wrote", display(path), n,
                                             "" if n == 1 else "s"),
            "_detail": {"via": via, "created": not existed, "bytes": len(text.encode("utf-8")), "shown": shown}}


# --------------------------------------------------------------------------- code.edit_file
def apply_exact_edit(text, old, new, replace_all):
    """(new text, occurrences replaced, 0-based offset of the first). Raises not_found or ambiguous."""
    if _eol_of(text) == "\r\n":
        old = old.replace("\r\n", "\n").replace("\n", "\r\n")
        new = new.replace("\r\n", "\n").replace("\n", "\r\n")
    n = text.count(old)
    if n == 0:
        raise AppOpError("not_found", "old_text is not in the file; it must match exactly, spaces, tabs and line "
                                      "breaks included")
    if n > 1 and not replace_all:
        raise AppOpError("ambiguous", "old_text appears %d times in the file; include more of the lines around it "
                                      "so it matches once, or set replace_all" % n)
    first = text.find(old)
    return (text.replace(old, new) if replace_all else text.replace(old, new, 1)), (n if replace_all else 1), first


def op_edit_file(a):
    given = osd._str_arg(a, "path")
    path = resolve(given)
    old = osd._str_arg(a, "old_text", allow_empty=False)
    new = a.get("new_text")
    if not isinstance(new, str):
        raise AppOpError("bad_argument", "new_text must be a string (empty to delete old_text)")
    if old == new:
        raise AppOpError("bad_argument", "new_text is the same as old_text")
    osd.refuse_gui_input(new, what="the text names")
    replace_all = osd._bool_arg(a, "replace_all", False)
    if not os.path.isfile(path):
        raise not_found(given, path)
    info = editor_bridge(path)
    if info is not None:
        for _ in range(2):
            doc = bridge_call(info, "doc", {"path": path})
            text = doc["text"]
            result, n, first = apply_exact_edit(text, old, new, replace_all)
            s, e, repl = vs.minimal_span(text, result)
            ls, cs = vs.offset_to_pos(text, s)
            le, ce = vs.offset_to_pos(text, e)
            res = bridge_call(info, "edit", {"path": path, "start": [ls, cs], "end": [le, ce], "text": repl,
                                             "save": True, "expect_version": doc["version"]})
            if res.get("conflict"):
                continue
            if not res.get("applied"):
                raise AppOpError("failed", "VS Code did not apply the edit")
            line = text.count("\n", 0, first) + 1
            shown = show("show_edit", {"path": path, "line": line - 1}, path)
            out = {"summary": _edit_words(path, n, line) + (" and saved it." if res.get("saved") else
                                                            "; VS Code has not saved it yet."),
                   "_detail": {"via": "editor", "replaced": n, "line": line, "saved": bool(res.get("saved")),
                               "shown": shown}}
            if res.get("was_dirty"):
                out["summary"] += " Changes not saved before were saved with it."
            return out
        raise AppOpError("busy", "the file kept changing while the edit was made")
    try:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    except UnicodeDecodeError:
        raise AppOpError("bad_argument", "%s is not a text file" % display(path))
    result, n, first = apply_exact_edit(text, old, new, replace_all)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(result)
    line = text.count("\n", 0, first) + 1
    shown = show("reveal", {"path": path, "start": line, "end": line + max(0, new.count("\n"))}, path)
    return {"summary": _edit_words(path, n, line) + " and saved it.",
            "_detail": {"via": "disk", "replaced": n, "line": line, "saved": True, "shown": shown}}


def _edit_words(path, n, line):
    if n == 1:
        return "Replaced the text at line %d of %s" % (line, display(path))
    return "Replaced %d occurrences in %s, the first at line %d" % (n, display(path), line)


# --------------------------------------------------------------------------- code.search
def _globs(text):
    if text is None:
        return []
    if not isinstance(text, str):
        raise AppOpError("bad_argument", "include must be a file pattern such as *.py")
    return [g.strip() for g in text.split(",") if g.strip()]


def _glob_match(rel, globs):
    if not globs:
        return True
    name = os.path.basename(rel)
    for g in globs:
        if fnmatch.fnmatch(name, g) or fnmatch.fnmatch(rel, g) or (g.startswith("**/") and
                                                                    fnmatch.fnmatch(rel, g[3:])):
            return True
    return False


def _walk_files(root, include_ignored=False, deadline=None):
    """Files under root (root itself when it is a file), sorted, skipping IGNORED_DIRS; stops at the deadline."""
    if os.path.isfile(root):
        yield root
        return
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if include_ignored or x not in IGNORED_DIRS)
        for fn in sorted(files):
            if deadline is not None and time.time() > deadline:
                return
            yield os.path.join(d, fn)


def op_search(a):
    lim = limits(a)
    pattern = osd._str_arg(a, "pattern", allow_empty=False)
    flags = re.IGNORECASE if osd._bool_arg(a, "ignore_case", False) else 0
    try:
        rx = re.compile(pattern, flags)
    except re.error as e:
        raise AppOpError("bad_argument", "the pattern is not a valid regular expression: %s" % e)
    ctx_n = _int_arg(a, "context_lines", 0, lo=0, hi=10)
    root = resolve(a["path"]) if a.get("path") else base_folder()
    if not os.path.exists(root):
        raise not_found(a.get("path"), root)
    globs = _globs(a.get("include"))
    base = root if os.path.isdir(root) else os.path.dirname(root)
    deadline = time.time() + max(2.0, osd.budget_left() - 6.0)
    rows, matches, files_hit, files_seen, stopped = [], 0, 0, 0, False
    max_matches = int(lim["search_max_matches"])
    for p in _walk_files(root, deadline=deadline):
        rel = os.path.relpath(p, base) if p != root else os.path.basename(p)
        if not _glob_match(rel, globs):
            continue
        try:
            if os.path.getsize(p) > int(lim["search_max_file_bytes"]) or sniff_binary(p, _read_head(p))[1]:
                continue
            with open(p, "rb") as f:
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            continue
        files_seen += 1
        hits = [i for i, line in enumerate(lines) if rx.search(line)]
        if not hits:
            continue
        files_hit += 1
        shown_rel = display(p)
        printed = set()
        for i in hits:
            if matches >= max_matches:
                stopped = True
                break
            matches += 1
            for j in range(max(0, i - ctx_n), min(len(lines), i + ctx_n + 1)):
                if j in printed:
                    continue
                printed.add(j)
                text = lines[j] if len(lines[j]) <= SEARCH_LINE_CHARS else lines[j][:SEARCH_LINE_CHARS] + " [...]"
                rows.append("%s%s%d%s %s" % (shown_rel, ":" if j == i else "-", j + 1, ":" if j == i else "-", text))
            if ctx_n:
                rows.append("--")
        if stopped:
            break
    timed_out = time.time() > deadline
    if ctx_n and rows and rows[-1] == "--":
        rows.pop()
    out, cut = keep_head_and_tail("\n".join(rows), int(lim["output_max_bytes"]))
    where = display(root) if root != base_folder() else "the open folder" if workspace_folder() else display(root)
    if matches == 0:
        words = "No line matches the pattern in %s." % where
    else:
        words = "%d matching line%s in %d file%s in %s." % (matches, "" if matches == 1 else "s", files_hit,
                                                          "" if files_hit == 1 else "s", where)
    if stopped:
        words += " The search stopped at %d matches; narrow the pattern, the path or include." % max_matches
    if timed_out:
        words += " The search ran out of time after %d files; narrow the path or include." % files_seen
    term_write("\n[search] %s%s in %s%s\n%s\n" % (pattern, " (any case)" if flags else "", where,
                                                  (" (" + ", ".join(globs) + ")") if globs else "", out or "no match"),
               root)
    return {"summary": words, "_detail": {"output": out, "matches": matches, "files": files_hit,
                                          "files_searched": files_seen, "cut": cut, "stopped": stopped,
                                          "timed_out": timed_out}}


# --------------------------------------------------------------------------- code.list_files
def _entry_row(p, rel):
    try:
        st = os.stat(p)
    except OSError:
        return "%s  (cannot be read)" % rel
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))
    if os.path.isdir(p):
        return "%s/  folder  %s" % (rel, when)
    return "%s  %s  %s" % (rel, human_size(st.st_size), when)


def op_list_files(a):
    lim = limits(a)
    root = resolve(a["path"]) if a.get("path") else base_folder()
    if not os.path.exists(root):
        raise not_found(a.get("path"), root)
    pattern = a.get("pattern")
    if pattern is not None and (not isinstance(pattern, str) or not pattern.strip()):
        raise AppOpError("bad_argument", "pattern must be a file pattern such as **/*.py")
    include_ignored = osd._bool_arg(a, "include_ignored", False)
    max_n = int(lim["list_max_entries"])
    rows, total = [], 0
    if os.path.isfile(root):
        rows, total = [_entry_row(root, display(root))], 1
    elif not pattern:
        try:
            names = sorted(os.listdir(root), key=lambda n: (not os.path.isdir(os.path.join(root, n)), n.lower()))
        except OSError as e:
            raise AppOpError("permission_denied", "%s cannot be listed: %s" % (display(root), e.strerror or e))
        for n in names:
            if not include_ignored and n in IGNORED_DIRS and os.path.isdir(os.path.join(root, n)):
                continue
            total += 1
            if len(rows) < max_n:
                rows.append(_entry_row(os.path.join(root, n), n))
    else:
        pats = _globs(pattern)
        deadline = time.time() + max(2.0, osd.budget_left() - 6.0)
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if include_ignored or x not in IGNORED_DIRS)
            for n in sorted(dirs + files):
                p = os.path.join(d, n)
                rel = os.path.relpath(p, root)
                if _glob_match(rel, pats):
                    total += 1
                    if len(rows) < max_n:
                        rows.append(_entry_row(p, rel))
            if time.time() > deadline:
                break
    out, cut = keep_head_and_tail("\n".join(rows), int(lim["output_max_bytes"]))
    where = display(root)
    words = ("%d entr%s in %s" % (total, "y" if total == 1 else "ies", where) if not pattern else
             "%d entr%s match %s in %s" % (total, "y" if total == 1 else "ies", pattern, where))
    if total > len(rows):
        words += "; the first %d are listed" % len(rows)
    term_write("\n[list] %s%s\n%s\n" % (where, (" " + pattern) if pattern else "", out or "(empty)"), root)
    return {"summary": words + ".", "_detail": {"output": out, "entries": total, "cut": cut or total > len(rows)}}


# --------------------------------------------------------------------------- commands and jobs
def _dispatcher():
    c = _core()
    if c is None:
        raise AppOpError("unavailable", "the dispatcher (core.py) is not importable")
    return c.DEFAULT


def job_base(jid):
    if not isinstance(jid, str) or not _JOB_ID.match(jid):
        raise AppOpError("bad_argument", "job_id %r is not a job id" % (jid,))
    return os.path.join(_dispatcher()._job_dir(), jid)


def read_meta(jid):
    try:
        with open(job_base(jid) + JOB_META_EXT) as f:
            return json.load(f)
    except (OSError, ValueError):
        raise AppOpError("not_found", "there is no job %s; code_run with background true gives a job id" % jid)


def write_meta(jid, meta):
    p = job_base(jid) + JOB_META_EXT
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(meta, f)
    os.replace(tmp, p)


def run_env():
    """The command's environment: the desktop's, the D0 guards in front (as in the desktop's terminals), plain
 output (no pager, no colour) and unbuffered Python, so stdout and stderr stay in the order they were printed."""
    env = osd.desktop_env()
    guard_bin = os.path.join(osd.CUW_DIR, "guard", "bin")
    guard_py = os.path.join(osd.CUW_DIR, "guard", "py")
    if os.path.isdir(guard_bin):
        env["PATH"] = guard_bin + ":" + env.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    if os.path.isdir(guard_py):
        env["PYTHONPATH"] = guard_py + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.update({"PAGER": "cat", "GIT_PAGER": "cat", "TERM": "dumb", "NO_COLOR": "1", "PYTHONUNBUFFERED": "1"})
    # OSWorld's own Flask server on port 5000 runs these ops; its reloader variables would make a Flask app the
    # agent starts take over that server's socket instead of opening its own (measured on cuw)
    for k in ("WERKZEUG_SERVER_FD", "WERKZEUG_RUN_MAIN"):
        env.pop(k, None)
    return env


def job_state(jid):
    """(state, exit code or None, elapsed seconds): state running, ended or stopped."""
    st = _dispatcher().job(jid)
    base = job_base(jid)
    meta = read_meta(jid)
    started = float(meta.get("started") or time.time())
    if st["state"] in ("running", "stopping"):
        return "running", None, time.time() - started
    try:
        ended = os.path.getmtime(base + ".rc")
    except OSError:
        ended = time.time()
    if st["state"] == "cancelled":
        return "stopped", None, ended - started
    if st["state"] == "lost":
        return "ended", None, ended - started
    return "ended", st.get("rc"), ended - started


def read_new_output(jid, meta, lim, upto_end=True):
    """The output a job printed since it was last read, shaped for the agent, and the whole of it for the record.
 Moves the job's read offset to what was read."""
    log = job_base(jid) + ".log"
    off = int(meta.get("read_offset") or 0)
    try:
        with open(log, "rb") as f:
            f.seek(off)
            raw = f.read()
    except OSError:
        raw = b""
    meta["read_offset"] = off + len(raw)
    write_meta(jid, meta)
    text = clean_output(raw)
    out, cut = keep_head_and_tail(text, int(lim["output_max_bytes"]), log)
    keep = int(lim["record_log_max_bytes"])
    return out, {"log": log, "log_text": text if len(raw) <= keep else text[:keep],
                 "log_bytes": len(raw), "log_truncated": len(raw) > keep, "cut": cut}


def ended_words(code, elapsed, timed_out=None, stopped=False):
    if stopped:
        return "It was stopped after %.1f s." % elapsed
    if timed_out:
        return "It did not finish within %d s and was stopped." % timed_out
    if code is None:
        return "It ended after %.1f s; its exit code is not known." % elapsed
    return "It exited with code %d after %.1f s." % (code, elapsed)


def finished(jid, meta, lim, prefix=""):
    """The reply of a foreground command that ended: its output, exit code and time."""
    state, code, elapsed = job_state(jid)
    timed_out = None
    if not meta.get("background") and code in TIMEOUT_EXIT_CODES and elapsed >= float(meta.get("timeout_s") or 0):
        timed_out, code = int(meta.get("timeout_s")), None
    out, rec = read_new_output(jid, meta, lim)
    words = ended_words(code, elapsed, timed_out, state == "stopped")
    detail = dict(rec, output=out, exit_code=code, elapsed_s=round(elapsed, 2), job=jid, timed_out=bool(timed_out))
    return (prefix + " " + words).strip(), detail


def op_run(a):
    lim = limits(a)
    command = osd._str_arg(a, "command", allow_empty=False)
    if len(command) > MAX_COMMAND_CHARS:
        raise AppOpError("bad_argument", "the command is longer than %d characters; write a script file and run it"
                         % MAX_COMMAND_CHARS)
    osd.refuse_gui_input(command)
    cwd = resolve(a["cwd"]) if a.get("cwd") else base_folder()
    if not os.path.isdir(cwd):
        raise not_found(a.get("cwd"), cwd, lead="the folder ")
    background = osd._bool_arg(a, "background", False)
    note = ""
    timeout_s = None
    if not background:
        timeout_s = _int_arg(a, "timeout_s", int(lim["run_timeout_s"]), lo=1)
        if timeout_s > int(lim["run_timeout_max_s"]):
            timeout_s, note = int(lim["run_timeout_max_s"]), " (timeout_s is at most %d)" % int(lim["run_timeout_max_s"])
        argv = ["timeout", "-k", str(TIMEOUT_KILL_AFTER_S), str(timeout_s), "/bin/bash", "-c", command]
    else:
        argv = ["/bin/bash", "-c", command]
    d = _dispatcher()
    started = time.time()
    jid = d.start_job("run" if not background else "job", argv, cwd=cwd, env=run_env())
    meta = {"id": jid, "command": command, "cwd": cwd, "background": background, "timeout_s": timeout_s,
            "started": started, "read_offset": 0, "limits": lim}
    write_meta(jid, meta)
    base = job_base(jid)
    shown = show("term", {"action": "run", "command": command, "cwd": osd._short(cwd), "log": base + ".log",
                          "rc": base + ".rc", "started": int(started * 1000), "background": background,
                          "job": jid}, cwd)
    if background:
        deadline = time.time() + BACKGROUND_PEEK_S
        while time.time() < deadline and job_state(jid)[0] == "running":
            time.sleep(0.1)
        if job_state(jid)[0] != "running":
            words, detail = finished(jid, meta, lim, "Started the command in the background as job %s." % jid)
            return {"summary": words, "job_id": jid, "_detail": dict(detail, shown=shown, background=True)}
        return {"summary": "Started the command in the background as job %s; it is running." % jid, "job_id": jid,
                "_detail": {"job": jid, "background": True, "log": base + ".log", "shown": shown}}
    wait = osd.capped_wait(min(float(lim["inline_wait_s"]), timeout_s + TIMEOUT_KILL_AFTER_S))
    deadline = time.time() + wait
    while time.time() < deadline and job_state(jid)[0] == "running":
        time.sleep(0.05)
    lead = "Ran the command%s." % note
    if job_state(jid)[0] != "running":
        words, detail = finished(jid, meta, lim, lead)
        return {"summary": words, "_detail": dict(detail, shown=shown)}
    until = started + timeout_s + TIMEOUT_KILL_AFTER_S + RUN_GRACE_S
    return {"state": "running", "id": jid, "summary": lead,
            "_detail": {"poll": {"op": "code.run_status", "args": {"id": jid, "until": round(until, 3)}},
                        "job": jid, "log": base + ".log", "shown": shown}}


def op_run_status(a):
    """The poll of a foreground command or of code_job's wait (harness only): running until the job ends or `until`
 passes, then completed with the new output, the exit code and the time."""
    jid = osd._str_arg(a, "id")
    meta = read_meta(jid)
    lim = dict(IDE_LIMITS, **(meta.get("limits") or {}))
    until = a.get("until")
    state, code, elapsed = job_state(jid)
    if state == "running" and (until is None or time.time() < float(until)):
        return {"state": "running", "id": jid, "summary": "Still running."}
    if state == "running":  # waited as long as asked: the output so far
        out, rec = read_new_output(jid, meta, lim)
        return {"state": "completed", "id": jid, "summary": "It is still running after %.1f s." % elapsed,
                "output": out, "exit_code": None, **rec}
    words, detail = finished(jid, meta, lim)
    return dict({"state": "completed", "id": jid, "summary": words}, **detail)


def op_job(a):
    lim = limits(a)
    jid = osd._str_arg(a, "job_id")
    meta = read_meta(jid)
    action = a.get("action") or "read"
    if action not in ("read", "wait", "stop"):
        raise AppOpError("bad_argument", "action must be read, wait or stop")
    state, code, elapsed = job_state(jid)
    if action == "stop":
        if state == "running":
            _dispatcher().cancel_job(jid)
            state, code, elapsed = job_state(jid)
        out, rec = read_new_output(jid, meta, lim)
        words = ("Stopped job %s after %.1f s." % (jid, elapsed) if state == "stopped" else
                 "Job %s had already ended. %s" % (jid, ended_words(code, elapsed)) if state == "ended" else
                 "Asked job %s to stop; it is still stopping." % jid)
        _mirror_chunk(jid, out, meta, words)
        return {"summary": words, "_detail": dict(rec, output=out, exit_code=code if state == "ended" else None,
                                                  job=jid)}
    if action == "wait" and state == "running":
        wait_s = _num_arg(a, "wait_s", 30.0)
        if wait_s < 0:
            raise AppOpError("bad_argument", "wait_s must be 0 or more")
        wait_s = min(wait_s, float(lim["job_wait_max_s"]))
        t0 = time.time()
        inline = osd.capped_wait(min(wait_s, float(lim["inline_wait_s"])))
        while time.time() - t0 < inline and job_state(jid)[0] == "running":
            time.sleep(0.05)
        if job_state(jid)[0] == "running" and wait_s > inline:
            return {"state": "running", "id": jid, "summary": "Waited for job %s." % jid,
                    "_detail": {"poll": {"op": "code.run_status", "args": {"id": jid, "until": round(t0 + wait_s, 3)}},
                                "job": jid}}
        state, code, elapsed = job_state(jid)
    out, rec = read_new_output(jid, meta, lim)
    if state == "running":
        words = "Job %s is still running after %.1f s." % (jid, elapsed)
    else:
        words = "Job %s ended. %s" % (jid, ended_words(code, elapsed, stopped=state == "stopped"))
    words += "" if out else " It printed nothing new."
    _mirror_chunk(jid, out, meta, words)
    return {"summary": words, "_detail": dict(rec, output=out, exit_code=code if state == "ended" else None, job=jid)}


def _mirror_chunk(jid, out, meta, words):
    term_write("\n[job %s] %s\n%s%s" % (jid, words, out, "" if not out or out.endswith("\n") else "\n"),
               meta.get("cwd"))


# --------------------------------------------------------------------------- harness ops
def op_show_diff(a):
    """Internal: show a file next to an earlier text of it in VS Code's diff editor (for a future vscode_show_diff
 tool and for tests). `before` is the earlier text; `title` the tab's title."""
    path = resolve(osd._str_arg(a, "path"))
    before = a.get("before")
    if not isinstance(before, str):
        raise AppOpError("bad_argument", "before must be the earlier text")
    if not os.path.isfile(path):
        raise AppOpError("not_found", "%s does not exist" % display(path))
    shown = show("diff", {"path": path, "before": before,
                          "title": a.get("title") or "%s (before) and now" % os.path.basename(path)}, path)
    return {"summary": "Showed the changes to %s." % display(path) if shown else
            "VS Code is not showing the changes (its bridge is not running).", "shown": shown}


def op_locate(a):
    """A place in a file on screen: the vscode backend's locate (anchor {line, file} and the like)."""
    return vs.op_locate(a)


def code_jobs():
    d = _dispatcher()._job_dir()
    out = []
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(JOB_META_EXT))
    except OSError:
        return out
    for n in names:
        jid = n[:-len(JOB_META_EXT)]
        try:
            meta = read_meta(jid)
            state, code, elapsed = job_state(jid)
        except AppOpError:
            continue
        out.append({"id": jid, "command": meta.get("command"), "cwd": meta.get("cwd"),
                    "background": bool(meta.get("background")), "state": state, "exit_code": code,
                    "elapsed_s": round(elapsed, 2), "log": job_base(jid) + ".log"})
    return out


def op_snapshot(a):
    """State for the checker and the state probe (never sent to the agent): the open folder and every command."""
    jobs = code_jobs()
    out = {"workspace": workspace_folder(), "jobs": jobs,
           "summary": "code snapshot: %d commands, %d running." % (len(jobs), sum(j["state"] == "running"
                                                                                  for j in jobs))}
    if a.get("paths"):
        out["files"], out["files_truncated"] = osd.snapshot_tree(a["paths"])
    return out


# --------------------------------------------------------------------------- registry
OPS = {
    "code.read_file": op_read_file,
    "code.write_file": op_write_file,
    "code.edit_file": op_edit_file,
    "code.search": op_search,
    "code.list_files": op_list_files,
    "code.run": op_run,
    "code.job": op_job,
    "code.run_status": op_run_status,
    "code.show_diff": op_show_diff,
    "code.locate": op_locate,
    "code.snapshot": op_snapshot,
}
AGENT_TOOLS = {"code_read_file": "code.read_file", "code_write_file": "code.write_file",
               "code_edit_file": "code.edit_file", "code_search": "code.search", "code_list_files": "code.list_files",
               "code_run": "code.run", "code_job": "code.job"}
# the ops whose replies may hand the agent `output` and `exit_code` (the harness's passthrough is per app: code)
OUTPUT_OPS = frozenset(AGENT_TOOLS.values())

# op: (class, required args, optional args, internal, long_running), for core.op. Reads, searches and listings
# are view ops: they change nothing but what VS Code shows. `limits` is added by the harness, never by the agent.
SPECS = {
    "code.read_file": ("view", ["path"], ["start_line", "line_count", "limits"], False, False),
    "code.write_file": ("mutating", ["path", "text"], ["overwrite", "limits"], False, False),
    "code.edit_file": ("mutating", ["path", "old_text", "new_text"], ["replace_all", "limits"], False, False),
    "code.search": ("view", ["pattern"], ["path", "include", "ignore_case", "context_lines", "limits"], False, False),
    "code.list_files": ("view", [], ["path", "pattern", "include_ignored", "limits"], False, False),
    "code.run": ("mutating", ["command"], ["cwd", "timeout_s", "background", "limits"], False, True),
    "code.job": ("mutating", ["job_id"], ["action", "wait_s", "limits"], False, True),
    "code.run_status": ("read", ["id"], ["until"], True, False),
    "code.show_diff": ("view", ["path", "before"], ["title"], True, False),
    "code.locate": ("read", ["anchor"], [], True, False),
    "code.snapshot": ("read", [], ["paths"], True, False),
}


def register(table):
    """Add this module's ops to a plain op table (tests and the stand-alone runner)."""
    table.update(OPS)
    return table


osd.register_with_core(SPECS, OPS)


def run(request):
    """Stand-alone runner (tests without core.py): JSON or dict in, JSON string out, as vscode.run."""
    t0 = time.time()
    try:
        req = json.loads(request) if isinstance(request, str) else dict(request)
        op = req.get("op")
        if op not in OPS:
            raise AppOpError("bad_argument", "unknown op %r" % op)
        receipt = OPS[op](dict(req.get("args") or {}))
        out = {"status": "running" if receipt.get("state") == "running" else "ok", "receipt": receipt, "error": None}
    except AppOpError as e:
        out = {"status": "error", "receipt": None,
               "error": {"code": e.code, "reason": e.reason, "message": e.message}, "effect": e.effect}
    if out.get("receipt") and "_detail" in out["receipt"]:
        out["detail"] = out["receipt"].pop("_detail")
    out["ms"] = int((time.time() - t0) * 1000)
    return json.dumps(out, ensure_ascii=True, default=str)


if __name__ == "__main__":
    import sys
    payload = sys.stdin.read() if len(sys.argv) > 1 and sys.argv[1] == "-" else (sys.argv[1] if len(sys.argv) > 1 else "")
    res = run(payload)
    print(res)
    sys.exit(0 if json.loads(res)["status"] != "error" else 1)
