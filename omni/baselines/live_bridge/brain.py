"""The back brain's model: Azure OpenAI GPT-6 Luna or GPT-6 Astra through the Responses route, priced per request.

Plain version: every open model here is a fast voice in front of a slow thinker. Upstream the thinker was Codex (Gander,
Realtime Venus) or a chat model (DuplexOmni). This module is the one thing we swap in: the thinker's model. It sends one
Responses request (instructions, input items, function tools, images as input_image parts) to our Azure deployment and
returns the output items with the request's tokens and their price, so every call's record carries the brain's cost.

Route: ``POST {AZURE_API_BASE}/openai/v1/responses?api-version=preview`` with the ``api-key`` header, ``store: false``,
the same route GPT Live's client delegation uses (backends/openai_client_delegation.py, proven). GPT-6 Luna
only through Azure, never OpenRouter.

Prices (USD per 1M tokens: gpt-6-astra 10 in, 1 cached in, 50 out, and above 272k input tokens in one
request double the input rates and 1.5x the output rate; gpt-6-luna 0.10 in, 0.01 cached in, 0.50 out. Cached tokens are
part of ``input_tokens`` and are billed at the cached rate; reasoning tokens are part of ``output_tokens``.

Choosing the brain: ``--brain-model`` / ``--brain-effort`` on the server set the default; a session can pick its own with
a path prefix on the websocket URL, ``/brain/<model>[:<effort>]/...`` (for example
``ws://127.0.0.1:8765/brain/gpt-6-astra:medium/ws/google.ai...BidiGenerateContent``), so one loaded voice model serves
the Luna and the Astra rows without a reload. The key is never logged; error text is masked.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

PRICES: dict[str, dict[str, float]] = {
    "gpt-6-astra": {"in": 10.0, "cached": 1.0, "out": 50.0, "long_at": 272_000, "long_in": 2.0, "long_out": 1.5},
    "gpt-6-luna": {"in": 0.10, "cached": 0.01, "out": 0.50},
}
BRAIN_MODELS = tuple(PRICES)
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")
PATH_RE = re.compile(r"/brain/([A-Za-z0-9._-]+)(?::([a-z]+))?(?=/|$)")


def brain_usd(model: str, input_tokens: int, cached_tokens: int, output_tokens: int) -> float:
    """List price of one Responses request (cached tokens are a part of input_tokens)."""
    p = PRICES.get(model)
    if p is None:
        raise ValueError(f"no price for brain model {model!r}; known: {sorted(PRICES)}")
    cached = max(0, min(int(cached_tokens), int(input_tokens)))
    fresh = int(input_tokens) - cached
    k_in = k_out = 1.0
    if p.get("long_at") and input_tokens > p["long_at"]:
        k_in, k_out = p["long_in"], p["long_out"]
    return (fresh * p["in"] * k_in + cached * p["cached"] * k_in + int(output_tokens) * p["out"] * k_out) / 1e6


def brain_from_path(path: str) -> tuple[Optional[str], Optional[str]]:
    """``(model, effort)`` from a ``/brain/<model>[:<effort>]/`` path prefix, else ``(None, None)``."""
    m = PATH_RE.search(path or "")
    if not m:
        return None, None
    model, effort = m.group(1), m.group(2)
    if model not in PRICES:
        raise ValueError(f"unknown brain model {model!r} in the URL; known: {sorted(PRICES)}")
    if effort is not None and effort not in EFFORTS:
        raise ValueError(f"unknown brain effort {effort!r} in the URL; known: {EFFORTS}")
    return model, effort


def strip_brain_path(path: str) -> str:
    return PATH_RE.sub("", path or "", count=1)


def flat_tools(tools: list[dict]) -> list[dict]:
    """OpenAI chat-style tools ``{"type":"function","function":{...}}`` as Responses function tools."""
    out = []
    for t in tools or []:
        fn = t.get("function", t)
        out.append({"type": "function", "name": fn["name"], "description": fn.get("description", ""),
                    "parameters": fn.get("parameters") or {"type": "object", "properties": {}}})
    return out


@dataclass
class BrainReply:
    output: list[dict]
    text: str
    calls: list[dict]           # Responses function_call items: {"type","call_id","name","arguments",...}
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    reasoning_tokens: int
    usd: float
    latency_s: float
    status: Optional[str] = None
    raw: dict = field(default_factory=dict)


@dataclass
class BrainTotals:
    requests: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    usd: float = 0.0
    errors: int = 0

    def as_dict(self) -> dict:
        return {"requests": self.requests, "input_tokens": self.input_tokens, "cached_tokens": self.cached_tokens,
                "output_tokens": self.output_tokens, "reasoning_tokens": self.reasoning_tokens,
                "usd": round(self.usd, 6), "errors": self.errors}


class AzureBrain:
    """One brain model for one session. ``create`` is async; ``log`` is the session log (kind, **fields)."""

    def __init__(self, model: str, effort: Optional[str] = None, *, log: Any = None, max_output_tokens: int = 16000,
                 timeout_s: float = 180.0, api_version: str = "preview", endpoint_env: str = "AZURE_API_BASE",
                 key_env: str = "AZURE_API_KEY", on_usage: Any = None):
        if model not in PRICES:
            raise ValueError(f"unknown brain model {model!r}; known: {sorted(PRICES)}")
        self.model = model
        self.effort = effort
        self.log = log or (lambda kind, **f: None)
        self.max_output_tokens = max_output_tokens
        self.timeout_s = timeout_s
        self.api_version = api_version
        self.endpoint_env = endpoint_env
        self.key_env = key_env
        self.on_usage = on_usage        # async callable(BrainReply) or None: the session reports the cost upstream
        self.totals = BrainTotals()
        self._http: Any = None

    @property
    def label(self) -> str:
        return f"azure/responses/{self.model}" + (f":{self.effort}" if self.effort else "")

    async def create(self, *, instructions: Optional[str], input: list[dict], tools: Optional[list[dict]] = None,
                     purpose: str = "", text_format: Optional[dict] = None, effort: Optional[str] = "default",
                     max_output_tokens: Optional[int] = None, extra: Optional[dict] = None) -> BrainReply:
        payload: dict[str, Any] = {"model": self.model, "input": input, "store": False}
        if instructions:
            payload["instructions"] = instructions
        if tools:
            payload["tools"] = tools
            payload["parallel_tool_calls"] = False
        eff = self.effort if effort == "default" else effort
        if eff:
            payload["reasoning"] = {"effort": eff}
        if text_format:
            payload["text"] = {"format": text_format}
        payload["max_output_tokens"] = max_output_tokens or self.max_output_tokens
        if extra:
            payload.update(extra)
        t0 = time.monotonic()
        try:
            resp = await self._post(payload)
        except Exception as e:
            self.totals.errors += 1
            self.log("brain_error", model=self.model, purpose=purpose, error=self._mask(f"{type(e).__name__}: {e}")[:500])
            raise
        dt = time.monotonic() - t0
        out = resp.get("output") or []
        calls = [o for o in out if o.get("type") == "function_call"]
        text = "".join(str(p.get("text") or "") for o in out if o.get("type") == "message"
                       for p in o.get("content") or [] if isinstance(p, dict) and p.get("type") == "output_text").strip()
        u = resp.get("usage") or {}
        i, o = int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)
        cached = int((u.get("input_tokens_details") or {}).get("cached_tokens") or 0)
        reasoning = int((u.get("output_tokens_details") or {}).get("reasoning_tokens") or 0)
        usd = brain_usd(self.model, i, cached, o)
        t = self.totals
        t.requests += 1
        t.input_tokens += i
        t.cached_tokens += cached
        t.output_tokens += o
        t.reasoning_tokens += reasoning
        t.usd += usd
        n_img = sum(1 for it in input if isinstance(it.get("content"), list)
                    for p in it["content"] if isinstance(p, dict) and p.get("type") == "input_image")
        reply = BrainReply(out, text, calls, i, cached, o, reasoning, usd, dt, resp.get("status"), resp)
        self.log("brain_request", model=self.model, effort=eff, purpose=purpose, seconds=round(dt, 2),
                 input_tokens=i, cached_tokens=cached, output_tokens=o, reasoning_tokens=reasoning,
                 usd=round(usd, 6), images_in_request=n_img, items=len(input),
                 output_types=[x.get("type") for x in out], status=resp.get("status"),
                 total_usd=round(t.usd, 6))
        if self.on_usage is not None:
            await self.on_usage(reply)
        if resp.get("status") not in (None, "completed", "incomplete"):
            raise RuntimeError(f"azure response {resp.get('status')}: {resp.get('error')}")
        return reply

    def _mask(self, text: str) -> str:
        out = str(text)
        for name in (self.key_env, self.endpoint_env):
            v = os.environ.get(name)
            if v and len(v) >= 4:
                out = out.replace(v, "***").replace(v.rstrip("/"), "***")
        return out

    async def _post(self, payload: dict) -> dict:
        import httpx

        base = os.environ.get(self.endpoint_env, "").rstrip("/")
        key = os.environ.get(self.key_env, "")
        if not base or not key:
            raise RuntimeError(f"{self.endpoint_env} / {self.key_env} not set (start the bridge with --env-file)")
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=self.timeout_s)
        url = base + "/openai/v1/responses"
        last = "?"
        for attempt in range(3):
            try:
                r = await self._http.post(url, params={"api-version": self.api_version}, json=payload,
                                          headers={"api-key": key})
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = type(e).__name__
            else:
                if r.status_code == 200:
                    return r.json()
                last = f"HTTP {r.status_code}: {self._mask(r.text[:400])}"
                if r.status_code not in (408, 409, 429, 500, 502, 503, 504):
                    raise RuntimeError(last)
            self.log("brain_retry", model=self.model, attempt=attempt + 1, error=last[:200])
            await asyncio.sleep((2, 5, 10)[attempt])
        raise RuntimeError("azure request failed: " + last)

    async def close(self) -> None:
        if self._http is not None:
            try:
                await self._http.aclose()
            except Exception:
                pass
            self._http = None
