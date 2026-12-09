# user fallback: Astra: the user simulator's fallback model, one default for every world
"""Which model writes the user's line when GPT-6 Luna does not answer.

Plain version: the user simulator normally thinks with GPT-6 Luna, a small fast model. When Luna times out or errors,
the same request goes once to GPT-6 Astra, a larger model on the same Azure account, so the user still says something.
The next line tries Luna again. Like a call centre that rings a senior colleague when the usual one does not pick up,
and goes back to the usual one for the next call.

Rules:

1. The fallback is ``MODEL`` (``azure/responses/gpt-6-astra``, the Responses route, the default Azure resource of
 ``AZURE_API_BASE``; no ``api_base`` of its own).
2. Its reasoning effort is ``EFFORT`` (``low``): gpt-6-astra refuses ``none`` with HTTP 400 (probed ``harness/duplex_user/tools/run_full.sh``), and low is its lowest level. No temperature (reasoning models refuse it).
 Timeout, retries and the token cap are the primary's (``args_for_fallback``). No hedge: a second identical Astra
 request would double the dearer side.
3. A timeout, a 429 or a 5xx is ``transient``: that one step goes to Astra and the next step starts on Luna again.
 Any other failure (a 400 or 404 that refuses the request's shape) is sticky where a world keeps the call on the
 fallback, as before. Astra costs about 100 times Luna per token, so one slow Luna answer must not move the whole
 call onto Astra.
4. Every world books Astra at ``PRICE`` (USD per million tokens, OpenAI's list).
 Cached input is booked at the full input rate where a world does not read cached tokens (errs high).

``harness/tests/test_user_fallback_all_worlds.py`` fails when a world's config names another user fallback.

API: ``MODEL``, ``EFFORT``, ``PRICE``, ``POLICY_VERSION``, ``args_for_fallback``, ``spec``, ``status_of``,
``transient``, ``fallback_problems``, ``check_world_config``.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping, Optional, Union

POLICY_VERSION = "user_fallback"
MODEL = "azure/responses/gpt-6-astra"
EFFORT = "low"
PRICE = {"in_per_mtok": 10.0, "cached_per_mtok": 1.0, "out_per_mtok": 50.0,
         "source": "OpenAI list for gpt-6-astra"}
RETIRED = ("gpt-5.6-luna",)  # earlier user fallbacks; a world config that still names one as a fallback fails the gate

_KEEP = ("timeout", "num_retries", "max_completion_tokens", "max_tokens", "max_output_tokens")
LIST_KEYS = ("llm", "aux_llm", "decision_llm")  # world.yaml keys holding a model chain (tried in order)


def args_for_fallback(primary_args: Optional[Mapping[str, Any]] = None) -> dict:
    """The fallback's litellm arguments: the primary's timeout, retries and token cap; effort ``EFFORT``; nothing else."""
    a = dict(primary_args or {})
    out = {k: a[k] for k in _KEEP if k in a}
    out["reasoning_effort"] = EFFORT
    return out


def spec(primary_spec: Optional[Mapping[str, Any]] = None) -> dict:
    """``{"model": MODEL, "args": ...}`` for a chain whose first entry is ``primary_spec``."""
    return {"model": MODEL, "args": args_for_fallback((primary_spec or {}).get("args"))}


def status_of(exc: BaseException) -> Optional[int]:
    for a in ("status_code", "code", "status"):
        v = getattr(exc, a, None)
        if isinstance(v, int):
            return v
    resp = getattr(exc, "response", None)
    v = getattr(resp, "status_code", None)
    return v if isinstance(v, int) else None


def transient(exc: Union[BaseException, int, None]) -> bool:
    """A timeout, a 429 or a 5xx: worth one try on the fallback, and Luna again on the next step."""
    if isinstance(exc, BaseException):
        name = type(exc).__name__
        if "Timeout" in name or isinstance(exc, TimeoutError):
            return True
        code = status_of(exc)
    else:
        code = exc
    return code is not None and (code in (408, 429) or code >= 500)


# ------------------------------------------------------------------ the gate (every world's config)
def _chains(node: Any, where: str):
    """(where, model, position) for every model a config chain names after its first entry, and every fallback_model."""
    if isinstance(node, Mapping):
        for k, v in node.items():
            w = f"{where}.{k}" if where else str(k)
            if k == "fallback_model" and v:
                yield w, str(v), 1
            elif k in LIST_KEYS and isinstance(v, list) and all(isinstance(x, Mapping) and "model" in x for x in v):
                for i, x in enumerate(v):
                    yield f"{w}[{i}]", str(x["model"]), i
            else:
                yield from _chains(v, w)
    elif isinstance(node, list):
        for i, x in enumerate(node):
            yield from _chains(x, f"{where}[{i}]")


def _price_keys(node: Any) -> set:
    keys: set = set()
    if isinstance(node, Mapping):
        for k, v in node.items():
            if k == "prices" and isinstance(v, Mapping):
                keys |= {str(x) for x in v}
            keys |= _price_keys(v)
    elif isinstance(node, list):
        for x in node:
            keys |= _price_keys(x)
    return keys


def fallback_problems(cfg: Mapping[str, Any], *, where: str = "", priced_in_code: bool = False) -> list[str]:
    """Problems in one parsed world config: a user fallback other than ``MODEL``, or ``MODEL`` used with no price."""
    out = []
    used = False
    for w, model, pos in _chains(cfg, ""):
        if pos == 0:
            continue
        if model != MODEL:
            out.append(f"{where}: {w} is {model!r}; the user fallback is {MODEL!r} (tau2.user.fallback)")
        else:
            used = True
    if used and not priced_in_code and MODEL not in _price_keys(cfg):
        out.append(f"{where}: {MODEL!r} is a fallback but no prices table lists it")
    return out


def check_world_config(world_root: Union[str, os.PathLike]) -> list[str]:
    """``config/world.yaml`` of a world, scanned with ``fallback_problems``. A world that prices the user in code
 (its ``src`` imports this module's ``PRICE``) needs no prices entry."""
    import yaml

    root = Path(world_root)
    p = root / "config" / "world.yaml"
    if not p.is_file():
        return []
    src = root / "src"
    in_code = src.is_dir() and any("fallback.PRICE" in f.read_text(encoding="utf-8", errors="ignore")
                                   for f in src.rglob("*.py") if "__pycache__" not in f.parts)
    return fallback_problems(yaml.safe_load(p.read_text(encoding="utf-8")) or {}, where=str(p), priced_in_code=in_code)
