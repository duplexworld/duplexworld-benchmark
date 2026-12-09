# scoring fix: "any tool that achieved X": a rule naming one tool also counts the other tools that do the same thing
"""The same effect through another tool.

**Plain version.** A check that waits for "the README was edited" used to look only for the tools the scenario's author
listed, so an agent that edited the README with a shell command (``sed -i... README.md``) or sent the reply from the
draft window instead of the compose window was marked as never having done it. Here every rule that names tool calls
also counts:

1. the other tools of the same kind, with the rule's own conditions (``SAME_KIND``): sending mail from the compose
 window or from a draft, writing a file with the coding tools or VS Code, running a command in any terminal,
 renaming in the file manager or in VS Code, encoding now or through the queue;
2. a shell command, in any of the three terminals, that does the same to the same file (``shell_effects``): it writes
 the file (a redirection, ``tee``, ``sed -i``, ``perl -i``, a Python write, ``cp`` or ``mv`` onto it), bins or deletes
 it, copies or moves it, zips or tars it, makes the folder, or changes its permissions. The file is the rule's own
 ``path_matches`` (or, when it has none, its ``args_match``) tested on the paths the command touches, so ``cat
 README.md`` reads and is not counted.

Like a teacher who accepts the right answer worked on scrap paper as well as on the answer sheet.

**One line:** what the agent achieved counts, whichever of its tools it used.

``with_effects`` wraps ``calllog.action_matcher``: the rule's own test first, then the two widenings above. The wrapper
is installed by ``checks.load`` into the check modules that match tool calls (conversation, speech); calllog.py
itself is unchanged.
"""

from __future__ import annotations

import json
import os
import re
import shlex
from typing import Any, Callable, Optional

# tools that do the same thing and take the same kind of arguments: a rule naming one counts them all
SAME_KIND = (
    ("thunderbird_compose", "thunderbird_edit_draft"),                                    # a mail sent (then: send)
    ("code_write_file", "code_edit_file", "vscode_edit_file", "vscode_create_file"),       # a file written or edited
    ("code_run", "vscode_run_in_terminal", "os_run_command"),                              # a command run
    ("os_move", "vscode_rename_file"),                                                     # a file moved or renamed
    ("handbrake_encode", "handbrake_add_to_queue"),                                        # an encode made
)
SHELL_TOOLS = ("code_run", "vscode_run_in_terminal", "os_run_command")
# what a tool does to a file, for its shell equivalent
EFFECT_OF = {
    "code_write_file": "write", "code_edit_file": "write", "vscode_edit_file": "write", "vscode_create_file": "write",
    "os_trash": "remove", "os_copy": "copy", "os_move": "move", "vscode_rename_file": "move", "os_archive": "archive",
    "os_create_folder": "mkdir", "os_set_permissions": "chmod",
}
# the rule keys a shell call cannot stand in for (a range, a sheet, exact arguments other than paths)
_NO_SHELL_KEYS = ("sheet", "range_overlaps", "command_matches")
_PATHISH = ("path", "file", "dst", "src", "destination", "source", "folder", "dir", "target", "document", "name")
_PY_WRITE = re.compile(r"\.write(?:_text|_bytes)?\(|open\([^)]*['\"](?:w|a|r\+|wb|ab)['\"]|shutil\.(?:copy|move)|os\.(?:replace|rename|remove)")


def _segments(text: str) -> list[list[str]]:
    """The simple commands of a shell line as word lists, quotes kept together; a redirection target follows its
 operator as ``>`` (or ``>>``) then the file."""
    lex = shlex.shlex(text, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        toks = list(lex)
    except ValueError:
        toks = text.split()
    segs, cur = [], []
    for t in toks:
        if t in ("&&", "||", ";", "|", "&", "\n", "(", ")", ";;"):
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def shell_effects(command: str, cwd: str = "") -> list[tuple[str, str]]:
    """(effect, path) for what a shell command does to files, best effort: effect is write, remove, copy, move,
 archive, mkdir or chmod; a path relative to a ``cd`` in the command (or ``cwd``) is also given absolute."""
    out: list[tuple[str, str]] = []
    here = cwd or ""
    text = str(command or "")
    # a Python or here-document program that writes: every quoted path in it is a write target
    if _PY_WRITE.search(text):
        for m in re.finditer(r"['\"]([\w~][\w./~-]*[./][\w./~-]*)['\"]", text):
            out.append(("write", m.group(1)))
    head = text.split("<<", 1)[0] if "<<" in text else text
    for w in _segments(head):
        rest = []
        i = 0
        while i < len(w):
            t = w[i]
            if re.fullmatch(r"[12&]?>>?|&>", t) and i + 1 < len(w):
                if w[i + 1] not in ("/dev/null", "&1", "&2"):
                    out.append(("write", w[i + 1]))
                i += 2
                continue
            if re.fullmatch(r"[12]?>&[12]|<", t):
                i += 2 if t == "<" else 1
                continue
            rest.append(t)
            i += 1
        w = rest
        while w and (re.fullmatch(r"\w+=\S*", w[0]) or w[0] in ("sudo", "env", "command", "nohup", "time", "xargs")):
            w = w[1:]
        if not w:
            continue
        cmd, args = os.path.basename(w[0]), w[1:]
        files = [x for x in args if not x.startswith("-")]
        if cmd == "cd" and files:
            here = files[0] if files[0].startswith("/") else os.path.join(here or "/", files[0])
            continue
        if cmd in ("sed", "perl") and any(re.fullmatch(r"-[a-zA-Z]*i\S*|--in-place\S*", x) for x in args):
            if cmd == "sed" and not any(x in ("-e", "-f", "--expression") for x in args):
                out += [("write", f) for f in files[1:]]
            else:
                out += [("write", f) for f in files if "." in f and not re.search(r"\s", f)]
        elif cmd == "tee":
            out += [("write", f) for f in files]
        elif cmd in ("touch", "truncate", "install", "patch", "dd"):
            out += [("write", f) for f in files]
        elif cmd in ("rm", "unlink", "trash-put", "trash", "shred", "rmdir"):
            out += [("remove", f) for f in files]
        elif cmd == "gio" and args[:1] in (["trash"], ["remove"]):
            out += [("remove", f) for f in files[1:]]
        elif cmd == "mv" and files:
            out += [("move", f) for f in files] + [("write", files[-1])]
            if re.search(r"\.local/share/Trash|/Trash(/|$)", files[-1]):
                out += [("remove", f) for f in files[:-1]]
        elif cmd in ("cp", "rsync", "ditto") and files:
            out += [("copy", f) for f in files] + [("write", files[-1])]
        elif cmd in ("zip", "tar", "7z", "gzip", "xz", "bzip2"):
            out += [("archive", f) for f in files]
        elif cmd == "mkdir":
            out += [("mkdir", f) for f in files]
        elif cmd in ("chmod", "chown", "chgrp") and files:
            out += [("chmod", f) for f in files[1:]]
        elif cmd == "git" and args[:1] and args[0] in ("apply", "checkout", "restore", "mv", "rm", "am"):
            out += [("write", f) for f in files[1:]]
    full: list[tuple[str, str]] = []
    for eff, p in out:
        full.append((eff, p))
        if p.startswith("~/"):
            full.append((eff, "/home/user/" + p[2:]))
        elif here and not p.startswith("/"):
            full.append((eff, os.path.normpath(os.path.join(here, p))))
    return full


def _rule_rx(spec: dict) -> Optional[re.Pattern]:
    """The rule's file pattern for a shell stand-in: path_matches, else args_match, else exact path arguments."""
    for k in ("path_matches", "args_match"):
        v = spec.get(k)
        if isinstance(v, str) and v:
            try:
                return re.compile(v)
            except re.error:
                return None
    a = spec.get("args") or (spec.get("args_match") if isinstance(spec.get("args_match"), dict) else None) or {}
    paths = [str(v) for k, v in a.items() if any(p in k for p in _PATHISH) and isinstance(v, (str, int, float))]
    if paths:
        return re.compile("|".join(re.escape(p) for p in paths))
    return None


def _shell_ok(spec: dict) -> bool:
    if any(spec.get(k) for k in _NO_SHELL_KEYS):
        return False
    a = spec.get("args") or (spec.get("args_match") if isinstance(spec.get("args_match"), dict) else None) or {}
    return all(any(p in k for p in _PATHISH) for k in a)


def _tools(spec: dict) -> list[str]:
    return [spec["tool"]] if spec.get("tool") else list(spec.get("tools") or [])


def with_effects(matcher: Callable) -> Callable:
    """``matcher`` (calllog.action_matcher) widened by SAME_KIND and shell_effects (the module docstring)."""

    def widened(spec: Any, what: str = "action"):
        test, desc = matcher(spec, what)            # the rule's own test; also validates it as before
        if isinstance(spec, list):
            subs = [widened(x, what) for x in spec]
            return (lambda a: any(t(a) for t, _d in subs)), desc
        if isinstance(spec, str):
            spec = {"tool": spec}
        if not isinstance(spec, dict):
            return test, desc
        tools = _tools(spec)
        if not tools:
            return test, desc
        extra = sorted({t for g in SAME_KIND if set(g) & set(tools) for t in g} - set(tools))
        same = None
        if extra:
            same, _ = matcher(dict({k: v for k, v in spec.items() if k not in ("tool", "tools")}, tools=extra), what)
        effects = sorted({EFFECT_OF[t] for t in tools if t in EFFECT_OF})
        shell_tools = [t for t in SHELL_TOOLS if t not in tools]
        rx = _rule_rx(spec) if effects and shell_tools and _shell_ok(spec) else None
        if same is None and rx is None:
            return test, desc

        def test2(a: dict) -> bool:
            if test(a):
                return True
            if same is not None and same(a):
                return True
            if rx is not None and a.get("name") in shell_tools:
                args = a.get("args") or {}
                for eff, p in shell_effects(str(args.get("command") or args.get("cmd") or ""), str(args.get("cwd") or "")):
                    if eff in effects and rx.search(p):
                        return True
                    if eff in effects and rx.search(json.dumps({"path": p})):
                        return True
            return False
        more = []
        if extra:
            more.append(", ".join(extra))
        if rx is not None:
            more.append("a shell command that does the same (%s)" % ", ".join(effects))
        return test2, desc + " (or the same through %s)" % "; ".join(more)

    widened.__wrapped__ = matcher
    return widened
