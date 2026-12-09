# tools in the neutral format (duplexworld-tools/1, named tau2-av-tools/1 before): load, gate by settings, convert per agent family
"""Every tools file, in the harness and in each world, uses one neutral format (see ``harness/tools/README.md``).
A call gets ``shared/`` plus its mode's folder (``audio_visual`` or ``voice``), harness first, then the world's.
A boolean setting with the same name as a tool switches that tool on or off (``zoom: false`` drops ``zoom``).
The adapters below change only the packaging, never a name, a description or the parameters.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from tau2.worlds.settings import mode as settings_mode
from tau2.worlds.world import HARNESS_ROOT, World, WorldError

FORMAT = "duplexworld-tools/1"  # the DuplexWorld tool format (was tau2-av-tools/1)
LEGACY_FORMATS = ("tau2-av-tools/1",)  # still read, so older records and pinned copies load
TOOL_KEYS = ("name", "description", "parameters", "background", "returns_image")
SCHEMA_KEYS = {"type", "properties", "required", "description", "enum", "items", "minItems", "maxItems",
               "minimum", "maximum"}
TYPES = {"object", "string", "number", "integer", "boolean", "array"}
_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")


@dataclass(frozen=True)
class ToolSet:
    agent: list[dict]
    user: list[dict]
    sources: dict[str, list[str]] = field(default_factory=dict)  # file -> the tool names it gave


def _check_schema(s: Any, where: str) -> None:
    if not isinstance(s, dict):
        raise WorldError(f"{where}: a schema must be an object")
    bad = set(s) - SCHEMA_KEYS
    if bad:
        raise WorldError(f"{where}: schema keywords not allowed {sorted(bad)}")
    if "type" in s and s["type"] not in TYPES:
        raise WorldError(f"{where}: type {s['type']!r} not allowed")
    for k, v in (s.get("properties") or {}).items():
        _check_schema(v, f"{where}.{k}")
    if "items" in s:
        _check_schema(s["items"], f"{where}[]")


def validate(obj: Any, where: str) -> list[dict]:
    """The tools of one file, checked against the format; raises ``WorldError``."""
    if not isinstance(obj, dict) or obj.get("format") not in (FORMAT,) + LEGACY_FORMATS or not isinstance(obj.get("tools"), list):
        raise WorldError(f"{where}: not a {FORMAT} file (an object with 'format' and 'tools')")
    for t in obj["tools"]:
        if not isinstance(t, dict) or list(t) != list(TOOL_KEYS):
            raise WorldError(f"{where}: every tool has exactly the keys {TOOL_KEYS} in that order")
        if not _NAME.fullmatch(t["name"]):
            raise WorldError(f"{where}: tool name {t['name']!r} must be lowercase snake_case, at most 64 characters")
        if not isinstance(t["description"], str) or not t["description"].strip():
            raise WorldError(f"{where}: {t['name']} has no description")
        p = t["parameters"]
        if not isinstance(p, dict) or p.get("type") != "object" or "properties" not in p or "required" not in p:
            raise WorldError(f"{where}: {t['name']}.parameters must be an object schema with properties and required")
        _check_schema(p, f"{where}: {t['name']}.parameters")
        if not isinstance(t["background"], bool) or not isinstance(t["returns_image"], bool):
            raise WorldError(f"{where}: {t['name']}: background and returns_image are true or false")
    return obj["tools"]


def load_tools(world: World, settings: Mapping[str, Any]) -> ToolSet:
    """The agent's and the user's tools for one call."""
    m = settings_mode(settings)
    out: dict[str, list[dict]] = {"agent": [], "user": []}
    sources: dict[str, list[str]] = {}
    for base in (HARNESS_ROOT / "tools", world.path("tools")):
        for folder in ("shared", m):
            for side in ("agent", "user"):
                f: Path = base / folder / side / "tools.json"
                if not f.is_file():
                    continue
                tools = validate(json.loads(f.read_text(encoding="utf-8")), str(f))
                kept = [t for t in tools if not (isinstance(settings.get(t["name"]), bool) and not settings[t["name"]])]
                out[side].extend(copy.deepcopy(kept))
                sources[str(f)] = [t["name"] for t in kept]
    for side, tools in out.items():
        names = [t["name"] for t in tools]
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            raise WorldError(f"{world.name}: {side} tools named twice {dup}")
    return ToolSet(agent=out["agent"], user=out["user"], sources=sources)


# ------------------------------------------------------------------ adapters (packaging only)
def to_gemini(tools: list[dict]) -> list[dict]:
    """Gemini Live setup ``tools``: one ``functionDeclarations`` block; ``background`` becomes ``behavior``."""
    return [{"functionDeclarations": [
        {"name": t["name"], "description": t["description"],
         "behavior": "NON_BLOCKING" if t["background"] else "BLOCKING",
         "parametersJsonSchema": copy.deepcopy(t["parameters"])} for t in tools]}]


def to_openai_chat(tools: list[dict]) -> list[dict]:
    """OpenAI Chat Completions (and litellm, the user simulators): ``{"type": "function", "function": {...}}``."""
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": copy.deepcopy(t["parameters"])}} for t in tools]


def to_openai_realtime(tools: list[dict]) -> list[dict]:
    """OpenAI Realtime session ``tools``: the flat function shape."""
    return [{"type": "function", "name": t["name"], "description": t["description"],
             "parameters": copy.deepcopy(t["parameters"])} for t in tools]


def to_anthropic(tools: list[dict]) -> list[dict]:
    """Anthropic Messages ``tools``: ``input_schema`` for the parameters."""
    return [{"name": t["name"], "description": t["description"], "input_schema": copy.deepcopy(t["parameters"])}
            for t in tools]


def to_prompt_block(tools: list[dict]) -> str:
    """For a model whose template has no tools support: the list as one JSON block for its system prompt."""
    return json.dumps([{"name": t["name"], "description": t["description"], "parameters": t["parameters"]}
                       for t in tools], indent=1, ensure_ascii=False)
