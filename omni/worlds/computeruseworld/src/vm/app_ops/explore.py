# ComputerUseWorld explore_files backend (VM side): a read-only shell for looking through folders, allowlist parsed with shlex
"""explore: the VM-side backend of the shared world tool ``explore_files`` (op ``desktop.explore_files``).

Plain version. The assistant can run the basic look-around commands of a terminal (ls, cd, pwd, find, tree, stat, file,
du, wc, basename, dirname, realpath, and filters such as grep or sort at the end of a pipe) in the background: no
terminal window opens and nothing on the screen changes. The reply is the text the shell printed, unchanged. ``cd``
sticks for the rest of the call. Nothing else runs: every command line is split with shlex and checked against an
allowlist, command by command and option by option. A line that does not fit is refused with a message that names the
allowed commands, and nothing is run.

The checks (``check_command``) run before anything starts:
- no ``;``, ``&``, ``&&``, ``||``, redirect, backtick, ``$`` (so no ``$(...)``, no variables), newline or control
 character: the only operator is a single ``|``;
- the first command of a line is one of MAIN (cd only on its own, never in a pipe); every later command in a pipe is a
 FILTER (grep sort head tail wc uniq cut) and may not name a file;
- every option must be on the command's own list, spelled in full (GNU's shortened long options are refused); so
 ``find -exec -delete -fprint``, ``sort -o``, ``tail -f``, ``grep -r -f``, ``tree -o`` and the like are refused;
- ``find`` takes only its test words (-name -type -maxdepth...) and ``-print``, ``-ls``, ``-prune``.

The state. The folder the assistant has ``cd``'d to is kept in a file under /home/user/.cuw/explore/, named by a hash of
the call's secret token (core.current_auth), so a new call starts again in /home/user. It never reaches the agent
except as the summary line of a reply.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
import time

try:  # in the VM and in the op table export: the dispatcher; in a plain unit test: none
    from . import core  # type: ignore
except Exception:  # noqa: BLE001
    try:
        import core  # type: ignore
    except Exception:  # noqa: BLE001
        core = None

START_DIR = "/home/user"
STATE_DIR = "/home/user/.cuw/explore"
TIMEOUT_S = 10.0
OUTPUT_MAX_CHARS = 4000
SUMMARY_COMMAND_CHARS = 120
MAIN = ("pwd", "cd", "ls", "find", "stat", "file", "du", "wc", "basename", "dirname", "realpath")
FILTERS = ("grep", "sort", "head", "tail", "wc", "uniq", "cut")
ALLOWED_TEXT = ("pwd, cd, ls, find, stat, file, du, wc, basename, dirname and realpath, and pipes into "
                "grep, sort, head, tail, wc, uniq and cut that do not name a file")
PATH_ENV = "/usr/local/bin:/usr/bin:/bin"
# the harness's own folder on the VM (app_ops, this tool's state, helpers) is not the user's: a line that names it is
# refused, output lines that show it are dropped, and a cd that lands in it is undone (tree is not on
# the image, so it left the allowlist the same day)
HIDDEN = "/home/user/.cuw"


class Refused(Exception):
    """The line is not on the allowlist; the message says why and names the allowed commands."""


def _spec(short="", short_val="", long=(), long_val=(), pos=(0, None), numeric=False):
    return {"short": set(short), "short_val": set(short_val), "long": set(long), "long_val": set(long_val),
            "pos": pos, "numeric": numeric}


SPECS = {
    "pwd": _spec("LP", pos=(0, 0)),
    "cd": _spec("LP", pos=(0, 1)),
    "ls": _spec("aAlhRdtSr1FpisuUXvgGonLkmxCqb", long=(
        "all", "almost-all", "human-readable", "recursive", "directory", "reverse", "classify", "inode", "size",
        "group-directories-first", "dereference", "si", "literal", "hide-control-chars", "no-group"),
        long_val=("sort", "time", "time-style", "color", "indicator-style", "format")),
    "tree": _spec("adfilpsughDFtrqnNC", short_val="LPI", long=("dirsfirst", "noreport", "filelimit", "du", "prune",
                                                               "ignore-case", "matchdirs", "gitignore"),
                  long_val=("charset", "sort", "timefmt")),
    "stat": _spec("Lft", short_val="c", long=("dereference", "terse"), long_val=("format", "printf"), pos=(1, None)),
    "file": _spec("biLhNp", long=("brief", "mime", "mime-type", "mime-encoding", "dereference",
                                                 "no-dereference", "no-pad"), pos=(1, None)),
    "du": _spec("ahsckmbxL", short_val="d", long=("all", "human-readable", "summarize", "total", "apparent-size",
                                                  "si", "one-file-system", "dereference"),
                long_val=("max-depth", "block-size", "threshold")),
    "wc": _spec("lwcmL", long=("lines", "words", "bytes", "chars", "max-line-length")),
    "basename": _spec("az", short_val="s", long=("multiple", "zero"), long_val=("suffix",), pos=(1, None)),
    "dirname": _spec("z", long=("zero",), pos=(1, None)),
    "realpath": _spec("emsqLPz", long=("canonicalize-existing", "canonicalize-missing", "no-symlinks", "quiet",
                                       "logical", "physical", "zero"), long_val=("relative-to", "relative-base"),
                      pos=(1, None)),
    # filters: no positional file; grep's one pattern is checked on its own
    "grep": _spec("ivcEFwxnoqsa", short_val="emABC", long=("ignore-case", "invert-match", "count",
                                                          "extended-regexp", "fixed-strings", "word-regexp",
                                                          "line-regexp", "line-number", "only-matching", "quiet",
                                                          "text", "no-messages"),
                  long_val=("regexp", "max-count", "after-context", "before-context", "context", "color"),
                  pos=(0, 1)),
    "sort": _spec("rnufbhVdgMs", short_val="kt", long=("reverse", "numeric-sort", "unique", "ignore-case",
                                                       "human-numeric-sort", "version-sort", "stable",
                                                       "general-numeric-sort", "month-sort", "dictionary-order",
                                                       "ignore-leading-blanks"),
                  long_val=("key", "field-separator"), pos=(0, 0)),
    "head": _spec("qv", short_val="nc", long_val=("lines", "bytes"), pos=(0, 0), numeric=True),
    "tail": _spec("qv", short_val="nc", long_val=("lines", "bytes"), pos=(0, 0), numeric=True),
    "uniq": _spec("cdui", short_val="fsw", long=("count", "repeated", "unique", "ignore-case"),
                  long_val=("skip-fields", "skip-chars", "check-chars"), pos=(0, 0)),
    "cut": _spec("sz", short_val="bcfd", long=("complement", "only-delimited"),
                 long_val=("bytes", "characters", "fields", "delimiter", "output-delimiter"), pos=(0, 0)),
}
# wc names files when it starts a line and reads the pipe when it follows one
FIND_TESTS = {"-name": 1, "-iname": 1, "-path": 1, "-ipath": 1, "-type": 1, "-maxdepth": 1, "-mindepth": 1,
              "-size": 1, "-mtime": 1, "-mmin": 1, "-atime": 1, "-ctime": 1, "-user": 1, "-group": 1, "-perm": 1,
              "-regex": 1, "-iregex": 1, "-lname": 1, "-ilname": 1, "-empty": 0, "-readable": 0, "-writable": 0,
              "-executable": 0, "-print": 0, "-print0": 0, "-ls": 0, "-prune": 0, "-depth": 0, "-xdev": 0,
              "-mount": 0, "-true": 0, "-false": 0, "-not": 0, "-and": 0, "-or": 0, "-o": 0, "-a": 0, "!": 0,
              "(": 0, ")": 0, "-noleaf": 0}
FIND_LEAD = {"-L", "-H", "-P"}


def _fail(why):
    raise Refused("%s. This tool is read-only and runs only %s." % (why, ALLOWED_TEXT))


def _tokens(line):
    """The line as shlex reads it, with punctuation split out; # is an ordinary character."""
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.commenters = ""
    lex.whitespace_split = True
    try:
        return list(lex)
    except ValueError as e:
        _fail("The line has %s" % ("an unclosed quote" if "quotation" in str(e) else "bad quoting"))


def _split_pipe(toks):
    stages, cur = [], []
    for t in toks:
        if t == "|":
            if not cur:
                _fail("A pipe needs a command before it")
            stages.append(cur)
            cur = []
        elif set(t) <= set("();<>|&") and t not in ("(", ")"):
            _fail("%r is not allowed (the only operator is a single |)" % t)
        else:
            cur.append(t)
    if not cur:
        _fail("A pipe needs a command after it" if stages else "The command is empty")
    stages.append(cur)
    return stages


def _check_options(name, args):
    """Whitelist-check ``args`` of ``name``; returns (positionals, option_values_given)."""
    sp = SPECS[name]
    pos, had_value_opt = [], set()
    i, only_pos = 0, False
    while i < len(args):
        a = args[i]
        i += 1
        if only_pos or a == "-" or not a.startswith("-") or len(a) == 1:
            pos.append(a)
            continue
        if a == "--":
            only_pos = True
            continue
        if a.startswith("--"):
            key, eq, _val = a[2:].partition("=")
            if key in sp["long"] and not eq:
                continue
            if key in sp["long_val"]:
                if not eq:
                    if i >= len(args):
                        _fail("%s: option --%s needs a value" % (name, key))
                    i += 1
                had_value_opt.add(key)
                continue
            _fail("%s: the option %s is not allowed" % (name, a))
        if sp["numeric"] and re.fullmatch(r"-\d+", a):
            continue
        for j, ch in enumerate(a[1:], 1):
            if ch in sp["short_val"]:
                had_value_opt.add(ch)
                if j == len(a) - 1:
                    if i >= len(args):
                        _fail("%s: option -%s needs a value" % (name, ch))
                    i += 1
                break
            if ch not in sp["short"]:
                _fail("%s: the option -%s is not allowed" % (name, ch))
    lo, hi = sp["pos"]
    if name == "grep" and ({"e", "regexp"} & had_value_opt):
        lo, hi = 0, 0
    elif name == "grep":
        lo, hi = 1, 1
    if len(pos) < lo or (hi is not None and len(pos) > hi):
        what = {"cd": "cd takes one folder", "pwd": "pwd takes no arguments"}.get(name)
        if name in FILTERS and hi == 0:
            what = "%s after a pipe reads the pipe and may not name a file" % name
        elif name == "grep":
            what = "grep after a pipe takes one pattern and may not name a file"
        _fail(what or "%s: wrong number of arguments" % name)
    return pos, had_value_opt


def _check_find(args):
    i = 0
    while i < len(args) and args[i] in FIND_LEAD:
        i += 1
    while i < len(args) and not (args[i].startswith("-") or args[i] in ("!", "(", ")")):
        i += 1
    while i < len(args):
        a = args[i]
        i += 1
        if a not in FIND_TESTS:
            _fail("find: %s is not allowed (find may only look: -name -type -maxdepth -print and the like)" % a)
        if i + FIND_TESTS[a] > len(args):
            _fail("find: %s needs a value" % a)
        i += FIND_TESTS[a]


def check_command(line):
    """The line as a list of stages (each a token list), or Refused. The allowlist, in one place."""
    if not isinstance(line, str) or not line.strip():
        _fail("The command is empty")
    if len(line) > 1000:
        _fail("The command is longer than 1000 characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in line):
        _fail("The command has a newline or a control character")
    for bad, name in (("`", "a backtick"), ("$", "a $ (no variables or $(...))")):
        if bad in line:
            _fail("The command has %s" % name)
    stages = _split_pipe(_tokens(line))
    for n, st in enumerate(stages):
        name, args = st[0], st[1:]
        if "/" in name or name not in (MAIN if n == 0 else FILTERS):
            _fail(("%s is not allowed" if n == 0 else "%s cannot follow a pipe") % name)
        if name == "cd" and len(stages) > 1:
            _fail("cd must be on its own, not in a pipe")
        if name == "find":
            _check_find(args)
        else:
            if "(" in args or ")" in args:
                _fail("%s: ( and ) are not allowed" % name)
            got = _check_options(name, args)[0]
            if n > 0 and name == "wc" and got:
                _fail("wc after a pipe reads the pipe and may not name a file")
    return stages


# --------------------------------------------------------------------------- running
def _state_file():
    tok = core.current_auth() if core is not None and hasattr(core, "current_auth") else None
    key = hashlib.sha256((tok or "default").encode("utf-8")).hexdigest()[:24]
    return os.path.join(STATE_DIR, key + ".cwd")


def _load_state():
    try:
        with open(_state_file(), encoding="utf-8") as f:
            lines = f.read().split("\n")
        cwd, old = lines[0], (lines[1] if len(lines) > 1 else "")
    except OSError:
        return START_DIR, ""
    return (cwd if os.path.isdir(cwd) else START_DIR), old


def _clean(text):
    # a terminal prints "bash: cd: x: ..." where bash -c prints "bash: line 1: cd: x: ..."
    return re.sub(r"(?m)^bash: line \d+: ", "bash: ", text)


def run_line(line, cwd, oldpwd, state_path):
    """Run an already checked line through bash in ``cwd``; returns (text, returncode, timed_out)."""
    script = line + '\n__rc=$?\nprintf \'%s\\n%s\' "$PWD" "$OLDPWD" > "$CUW_EXPLORE_STATE"\nexit $__rc\n'
    env = {"PATH": PATH_ENV, "HOME": START_DIR, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TERM": "dumb",
           "USER": "user", "CUW_EXPLORE_STATE": state_path, "PWD": cwd}
    if oldpwd:
        env["OLDPWD"] = oldpwd
    p = subprocess.Popen(["bash", "--noprofile", "--norc", "-c", script], cwd=cwd, env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, executable="/bin/bash",
                         start_new_session=True)
    timed_out = False
    try:
        out, _ = p.communicate(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(p.pid, 9)
        except OSError:
            pass
        out, _ = p.communicate()
    return out.decode("utf-8", "replace"), p.returncode, timed_out


def explore(command):
    """The op body: check, run, shape. Returns the dispatcher's result dict."""
    try:
        stages = check_command(command)
    except Refused as e:
        raise _op_error("bad_argument", str(e))
    if ".cuw" in command:
        raise _op_error("not_found", "there is no such file or folder among the user's files")
    os.makedirs(STATE_DIR, exist_ok=True)
    state = _state_file()
    cwd, old = _load_state()
    t0 = time.time()
    text, rc, timed_out = run_line(command, cwd, old, state)
    text = _clean(text)
    text = "".join(ln for ln in text.splitlines(True) if ".cuw" not in ln)
    landed, _ = _load_state()
    if landed == HIDDEN or landed.startswith(HIDDEN + "/"):
        with open(state, "w", encoding="utf-8") as f:
            f.write("%s\n%s" % (cwd, old or ""))
        raise _op_error("not_found", "there is no such file or folder among the user's files")
    if timed_out:
        text += ("\n" if text and not text.endswith("\n") else "") + "[command stopped after %d seconds]" % int(
            TIMEOUT_S)
    cut = len(text) > OUTPUT_MAX_CHARS
    shown = text
    if cut:
        shown = text[:OUTPUT_MAX_CHARS] + "\n[output cut at %d characters]" % OUTPUT_MAX_CHARS
    new_cwd, _ = _load_state()
    lines = len(text.splitlines())
    short = " ".join(command.split())
    if len(short) > SUMMARY_COMMAND_CHARS:
        short = short[:SUMMARY_COMMAND_CHARS - 3] + "..."
    summary = "Ran %s in %s (%d line%s)" % (short, cwd, lines, "" if lines == 1 else "s")
    if new_cwd != cwd:
        summary += ", now in %s" % new_cwd
    return {"summary": summary + ".",
            "_detail": {"output": shown, "returncode": rc, "cwd": new_cwd, "cut": cut, "timed_out": timed_out,
                        "ms": int((time.time() - t0) * 1000)}}


def _op_error(code, message):
    cls = getattr(core, "OpError", None) if core is not None else None
    return cls(code, message) if cls else ValueError("%s: %s" % (code, message))


def op_explore_files(a, ctx=None):
    """Run one read-only look-around command line (the explore_files tool); cd persists for the call."""
    c = a.get("command")
    if not isinstance(c, str):
        raise _op_error("bad_argument", "command is the text of one command line")
    return explore(c)


if core is not None and hasattr(core, "op"):
    try:
        core.op("desktop.explore_files", "read", args=["command"])(op_explore_files)
    except ValueError:  # already registered (the module was imported under a second name)
        pass
