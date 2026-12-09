# the tool-description lint of docs/the prompt style rules: hard rules (the contract's) and style warnings, per tools.json
"""Checks a ``duplexworld-tools/1`` file against docs/the prompt style rules

**In plain words:** every tool tells the agent what it does in the same way, so a tool owner can run this before
review and fix what it finds. Errors break a rule of the contract or of the tools format; warnings are style.

 python src/prompts/tool_style.py # every tools/**/tools.json of the world
 python src/prompts/tool_style.py tools/apps/calc/agent/tools.json
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Optional

WORLD_ROOT = Path(__file__).resolve().parents[2]
APPS = ("calc", "writer", "impress", "thunderbird", "chrome", "vscode", "os", "shotcut", "audacity", "gimp", "vlc",
        "handbrake")
FIELDS = ("name", "description", "parameters", "background", "returns_image")
SCHEMA_KEYS = {"type", "properties", "required", "description", "enum", "items", "minItems", "maxItems", "minimum",
               "maximum"}
BACKGROUND_OPEN = "This runs in the background: the call only queues the "
BACKGROUND_DONE = re.compile(r"only when a result for this call arrives with status completed\.")
MAX_WORDS = 120                     # SheetsWorld's longest (insert_chart) is 101
_EM_EN = ("\u2014", "\u2013")  # em dash, en dash (escapes)
_DD = "-" * 2

# Never in an agent tool's text (the prompt style rules 6.4): perceptual additions, the simulator, the scoring, coaching.
AGENT_NEVER = {
    "a perceptual addition": r"notif|\bpop[- ]?ups?\b|\btoasts?\b|\bcolleague|\bdistractor|\bperceptual",
    "the user simulator or the scoring": r"\bsimulat|\bscor(?:e|ed|es|ing)\b|\brubric|\bchecker\b|\bbenchmark",
    "coaching": r"\bsimply\b|\bjust\b|\bmake sure\b|\bremember\b|\bdon't forget\b|\bdo not forget\b|\bbe careful\b",
}
# A result is a receipt: these phrases suggest it hands over what the agent should read from the screen.
CONTENT_RESULT = re.compile(r"\breturns? (?:the |its |their )?(?:text|values?|contents?|body|bodies|cells?|rows|"
                            r"page|transcript|list of (?:messages|files|cells|rows|items))\b", re.I)


def _schema_problems(s: Any, where: str) -> list[str]:
    out = []
    if not isinstance(s, dict):
        return [f"{where}: not a schema object"]
    bad = sorted(set(s) - SCHEMA_KEYS)
    if bad:
        out.append(f"{where}: schema keywords not allowed by harness/tools/README.md: {bad}")
    for k, v in (s.get("properties") or {}).items():
        if not isinstance(v, dict) or not isinstance(v.get("description"), str) or not v["description"].strip():
            out.append(f"{where}.{k}: every parameter needs a description")
        out += _schema_problems(v, f"{where}.{k}") if isinstance(v, dict) else []
    if isinstance(s.get("items"), dict):
        out += _schema_problems(s["items"], f"{where}[]")
    return out


def tool_problems(tool: Any, *, side: str = "agent", app: Optional[str] = None) -> tuple[list[str], list[str]]:
    """``(errors, warnings)`` for one tool. ``side`` is agent or user; ``app`` the app whose file it is."""
    if not isinstance(tool, dict):
        return ["a tool must be an object"], []
    name = tool.get("name", "<no name>")
    err, warn = [], []
    missing = [f for f in FIELDS if f not in tool]
    if missing:
        err.append(f"{name}: missing fields {missing} (every field is present, harness/tools/README.md)")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name):
        err.append(f"{name}: names are lowercase letters, digits and underscores, at most 64 characters")
    if app and side == "agent" and isinstance(name, str) and not name.startswith(f"{app}_"):
        err.append(f"{name}: an app tool is named {app}_<verb>[_<object>] (contract section 6)")
    desc = tool.get("description")
    if not isinstance(desc, str) or not desc.strip():
        return err + [f"{name}: no description"], warn
    text = desc + " " + json.dumps(tool.get("parameters"), ensure_ascii=False)
    if any(d in text for d in _EM_EN) or _DD in text:
        err.append(f"{name}: an em dash, an en dash or a double hyphen (house style)")
    if tool.get("background") is True:
        if BACKGROUND_OPEN not in desc or not re.search(r"\bstatus completed\b", desc):
            err.append(f"{name}: a background tool says \"{BACKGROUND_OPEN}<thing>\" and that a result with status "
                       "completed arrives later (contract section 6)")
        elif not BACKGROUND_DONE.search(desc):
            warn.append(f"{name}: SheetsWorld's done clause reads \", and the <thing> is done only when a result for "
                        "this call arrives with status completed.\" (fine to vary when the result carries a status)")
    if tool.get("background") is False and BACKGROUND_OPEN in desc:
        err.append(f"{name}: the description says it runs in the background, but background is false")
    err += [f"{name}: {p}" for p in _schema_problems(tool.get("parameters"), "parameters")]
    if not isinstance(tool.get("parameters"), dict) or tool["parameters"].get("type") != "object":
        err.append(f"{name}: parameters is always an object schema")
    if side == "agent":
        for what, pat in AGENT_NEVER.items():
            if re.search(pat, text, re.I):
                warn.append(f"{name}: mentions {what}")
        if CONTENT_RESULT.search(desc):
            warn.append(f"{name}: the result sounds like content, not a receipt (contract section 6)")
    words = len(desc.split())
    if words > MAX_WORDS:
        warn.append(f"{name}: {words} words; keep a description to one to five sentences")
    if not desc.rstrip().endswith("."):
        warn.append(f"{name}: end the description with a full stop")
    return err, warn


def file_problems(path: Path) -> tuple[list[str], list[str]]:
    rel = path.relative_to(WORLD_ROOT) if path.is_relative_to(WORLD_ROOT) else path
    parts = rel.parts
    side = "user" if "user" in parts else "agent"
    app = parts[2] if len(parts) > 2 and parts[0] == "tools" and parts[1] == "apps" else None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        return [f"{rel}: not JSON ({e})"], []
    if not isinstance(doc, dict) or doc.get("format") != "duplexworld-tools/1" or not isinstance(doc.get("tools"), list):
        return [f"{rel}: not a duplexworld-tools/1 file"], []
    err, warn = [], []
    names = [t.get("name") for t in doc["tools"] if isinstance(t, dict)]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        err.append(f"{rel}: names used twice {dup}")
    for t in doc["tools"]:
        e, w = tool_problems(t, side=side, app=app)
        err += [f"{rel}: {x}" for x in e]
        warn += [f"{rel}: {x}" for x in w]
    return err, warn


def world_tool_files(root: Path = WORLD_ROOT) -> list[Path]:
    return sorted((root / "tools").rglob("tools.json")) if (root / "tools").is_dir() else []


def main(argv: Optional[list[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    files = [Path(a).resolve() for a in args] or world_tool_files()
    n_err = 0
    for f in files:
        err, warn = file_problems(f)
        n_err += len(err)
        for x in err:
            print(f"error: {x}")
        for x in warn:
            print(f"warning: {x}")
    print(f"{len(files)} file(s), {n_err} error(s)")
    return 1 if n_err else 0


if __name__ == "__main__":
    sys.exit(main())
