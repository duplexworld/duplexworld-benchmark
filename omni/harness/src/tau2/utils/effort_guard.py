"""Effort guard: stops a run whose user-side LLM is not at the reasoning effort it must run at.

Plain version: the simulated user runs GPT-6 Luna with reasoning off (effort none). The harness sets
``litellm.drop_params = True`` and litellm does not list ``reasoning_effort`` for ``azure/responses/gpt-6-luna``, so the
setting would be dropped without a word and Azure would run the model at its default, medium. Like a dial that looks
set to zero but is not wired to anything: this guard wires it and then checks the reading.

Two parts, both installed by ``install()`` (``tau2.utils.llm_utils`` calls it on import, so every world that imports the
harness is covered):

1. ``keep_effort``: litellm.completion and acompletion gain ``allowed_openai_params=["reasoning_effort"]`` whenever a
   reasoning_effort is given for a guarded model, so drop_params can no longer remove it.
2. The assert, at the HTTP layer (httpx sync and async ``send``, which litellm and the OpenAI SDK both use): every request
   whose body names a guarded model must carry the expected effort (``reasoning.effort`` or ``reasoning_effort``), and
   the reply must show 0 reasoning tokens. A miss is logged and the process is stopped (SIGTERM, then the error is
   raised), so the call ends before it spends more. ``DWO_EFFORT_GUARD_NO_KILL=1`` only raises (tests).

Guarded: ``gpt-6-luna`` on any route, expected effort ``none``. The fallback model is not guarded.
Code that calls an LLM without httpx must call ``check_request`` / ``check_response`` itself.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Optional

_ROOT = Path(os.environ.get("DWO_ROOT") or Path(__file__).resolve().parents[4])
TRIP_LOG = Path(os.environ.get("DWO_EFFORT_GUARD_LOG", str(_ROOT / "var" / "cache" / "effort_guard_trips.jsonl")))
INSTALLED = False


class EffortGuardError(RuntimeError):
    pass


def _norm(model: str) -> str:
    return (model or "").strip().lower()


def expected_effort(model: str) -> Optional[str]:
    """The effort a request to ``model`` must carry, or None when the model is not guarded."""
    return "none" if "gpt-6-luna" in _norm(model) else None


def _trip(reason: str, **info: Any) -> None:
    row = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "pid": os.getpid(), "reason": reason, **info}
    try:
        TRIP_LOG.parent.mkdir(parents=True, exist_ok=True)
        with TRIP_LOG.open("a") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass
    print(f"EFFORT GUARD TRIPPED: {reason} {json.dumps(info)[:400]}", file=sys.stderr, flush=True)
    if os.environ.get("DWO_EFFORT_GUARD_NO_KILL") != "1":
        os.kill(os.getpid(), signal.SIGTERM)
    raise EffortGuardError(reason)


def sent_effort(body: dict) -> Optional[str]:
    r = body.get("reasoning")
    if isinstance(r, dict) and r.get("effort") is not None:
        return _norm(str(r["effort"]))
    if body.get("reasoning_effort") is not None:
        return _norm(str(body["reasoning_effort"]))
    return None


def check_request(body: Any, where: str = "") -> Optional[str]:
    """Assert a request body carries the expected effort. Returns the expected effort (None if not guarded)."""
    if not isinstance(body, dict) or not body.get("model"):
        return None
    exp = expected_effort(str(body["model"]))
    if exp is None:
        return None
    got = sent_effort(body)
    if got != exp:
        _trip("effort not sent as required", model=body.get("model"), expected=exp, sent=got, where=where)
    return exp


def reasoning_tokens(reply: Any) -> Optional[int]:
    u = reply.get("usage") if isinstance(reply, dict) else None
    if not isinstance(u, dict):
        return None
    for k in ("output_tokens_details", "completion_tokens_details"):
        d = u.get(k)
        if isinstance(d, dict) and d.get("reasoning_tokens") is not None:
            return int(d["reasoning_tokens"])
    return None


def check_response(model: str, exp: Optional[str], reply: Any, where: str = "") -> None:
    if exp != "none" or "gpt-6-luna" not in _norm(model):
        return
    rt = reasoning_tokens(reply)
    if rt is not None and rt > 0:
        _trip("model reasoned at effort none", model=model, reasoning_tokens=rt, where=where)


def _body_of(request) -> Optional[dict]:
    try:
        raw = request.content
    except Exception:  # streamed body not read yet
        return None
    if not raw or raw[:1] not in (b"{", b"["):
        return None
    try:
        body = json.loads(raw)
    except Exception:
        return None
    return body if isinstance(body, dict) else None


def _after(response, model: str, exp: Optional[str], where: str) -> None:
    if "json" not in response.headers.get("content-type", ""):
        return  # streaming replies: the request check is the assert
    try:
        response.read()
        check_response(model, exp, response.json(), where)
    except EffortGuardError:
        raise
    except Exception:
        pass


async def _aafter(response, model: str, exp: Optional[str], where: str) -> None:
    if "json" not in response.headers.get("content-type", ""):
        return
    try:
        await response.aread()
        check_response(model, exp, response.json(), where)
    except EffortGuardError:
        raise
    except Exception:
        pass


def _keep_effort(kwargs: dict) -> dict:
    exp = expected_effort(str(kwargs.get("model", "")))
    if kwargs.get("reasoning_effort") is not None and exp is not None:
        allowed = list(kwargs.get("allowed_openai_params") or [])
        if "reasoning_effort" not in allowed:
            kwargs["allowed_openai_params"] = allowed + ["reasoning_effort"]
    return kwargs


def install() -> None:
    """Idempotent. Patches httpx (the assert) and litellm.completion / acompletion (keep the effort)."""
    global INSTALLED
    if INSTALLED:
        return
    import httpx

    orig_send, orig_asend = httpx.Client.send, httpx.AsyncClient.send

    def send(self, request, *a, **k):
        body = _body_of(request)
        exp = check_request(body, where=str(request.url.host)) if body else None
        response = orig_send(self, request, *a, **k)
        if exp is not None:
            _after(response, str(body.get("model")), exp, str(request.url.host))
        return response

    async def asend(self, request, *a, **k):
        body = _body_of(request)
        exp = check_request(body, where=str(request.url.host)) if body else None
        response = await orig_asend(self, request, *a, **k)
        if exp is not None:
            await _aafter(response, str(body.get("model")), exp, str(request.url.host))
        return response

    httpx.Client.send, httpx.AsyncClient.send = send, asend

    try:
        import litellm

        oc, oac = litellm.completion, litellm.acompletion

        def completion(*a, **k):
            return oc(*a, **_keep_effort(k))

        async def acompletion(*a, **k):
            return await oac(*a, **_keep_effort(k))

        litellm.completion, litellm.acompletion = completion, acompletion
    except Exception:
        pass
    INSTALLED = True
