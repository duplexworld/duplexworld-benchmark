"""Delegation executor: the back-end agent that runs a front model's ``<delegate>`` request.

Realtime-Venus's front model never calls tools. It says ``<delegate>request</delegate>`` and its design hands
the request to a back-end agent. Here that agent is Azure GPT-5.6 Luna through litellm, given the session's
system prompt as context, the request, the newest screen frame and the session's tools. Each function call
it makes goes to the harness as a Gemini ``toolCall`` (through ``DelegationHost.call_tool``); the result goes
back to Luna with the newest frame, until Luna answers in plain text. That text is handed to the front model
(``backend.inject_backend_text``). Caps: ``max_tool_calls`` per delegation and ``wall_cap_s`` per delegation.
One delegation runs at a time; one more waits (a newer request replaces the waiting one).

Credentials come from the environment (``load_env_file`` reads ``--env-file`` with python-dotenv,
``override=False``, then maps the aliases). No value is ever printed, logged or returned; every error text
is passed through ``redact`` first.
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Protocol

LUNA_IN_PER_MTOK = 0.22
LUNA_OUT_PER_MTOK = 1.32
DEFAULT_DEPLOYMENT = "gpt-5.6-luna"

# target name, aliases (first set one wins); the same table as the harness's calc envfile
ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("AZURE_API_KEY", ("AZURE_OPENAI_API_KEY",)),
    ("AZURE_API_BASE", ("AZURE_OPENAI_ENDPOINT",)),
    ("AZURE_API_VERSION", ("OPENAI_API_VERSION", "AZURE_OPENAI_API_VERSION")),
    ("CALC_LUNA_AZURE_DEPLOYMENT", ("AZURE_OPENAI_LUNA_DEPLOYMENT",)),
)
SECRET_NAMES = ("AZURE_API_KEY", "AZURE_OPENAI_API_KEY", "AZURE_API_BASE", "AZURE_OPENAI_ENDPOINT")

BACKEND_AGENT_PROMPT = """\
You are the back-end agent of a voice assistant. The voice assistant is talking with the user live and cannot \
use tools itself, so it hands you one task at a time in plain English. Do the task by calling the tools. You \
see the user's screen as an image, and after each tool result you get the newest screen.

When the task is done, or cannot be done, stop calling tools and reply with one or two short sentences in plain \
words: what you did, what you found, and anything the voice assistant must tell the user. Your reply is passed \
to the voice assistant, not shown to the user. Do not ask questions; if something you need is missing, say so \
in your reply. Do only what the task asks.

The voice assistant's own instructions follow, for context: they describe the user, the task and the rules.

<assistant_instructions>
{system_prompt}
</assistant_instructions>"""


def load_env_file(path: Optional[str]) -> dict[str, list[str]]:
    """Load ``path`` (``override=False``), then copy aliases onto unset targets. Returns names only."""
    from dotenv import dotenv_values, load_dotenv

    report: dict[str, list[str]] = {"loaded": [], "kept": [], "aliased": [], "missing": []}
    if path:
        p = Path(path).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"--env-file {p} does not exist")
        names = list(dotenv_values(p).keys())
        report["kept"] = sorted(n for n in names if os.environ.get(n))
        load_dotenv(p, override=False)
        report["loaded"] = sorted(n for n in names if n not in report["kept"])
    for target, aliases in ALIASES:
        if os.environ.get(target):
            continue
        for alias in aliases:
            if os.environ.get(alias):
                os.environ[target] = os.environ[alias]
                report["aliased"].append(f"{target}<-{alias}")
                break
    report["missing"] = [n for n in ("AZURE_API_KEY", "AZURE_API_BASE", "AZURE_API_VERSION") if not os.environ.get(n)]
    return report


def load_env_files(paths: Optional[list[str]]) -> dict[str, list[str]]:
    """Load several ``--env-file`` values, a later file winning over an earlier one for the same name.

 Each file is loaded with ``override=False``, so a name already in the process environment always wins (as with one
 file); the files are read last to first so the last file sets a shared name first. Returns names only, merged."""
    merged: dict[str, list[str]] = {"loaded": [], "kept": [], "aliased": [], "missing": [], "files": []}
    for p in reversed(list(paths or [])):
        rep = load_env_file(p)
        for k in ("loaded", "kept", "aliased"):
            merged[k] = sorted(set(merged[k]) | set(rep[k]))
        merged["files"].insert(0, str(p))
    merged["kept"] = [n for n in merged["kept"] if n not in merged["loaded"]]
    merged["missing"] = [n for n in ("AZURE_API_KEY", "AZURE_API_BASE", "AZURE_API_VERSION") if not os.environ.get(n)]
    return merged


def redact(text: str) -> str:
    """``text`` with every credential value of the environment replaced by ``***``."""
    out = str(text)
    for name in SECRET_NAMES:
        v = os.environ.get(name)
        if v and len(v) >= 4:
            out = out.replace(v, "***")
            out = out.replace(v.rstrip("/"), "***")
    return out


def luna_usd(prompt_tokens: int, completion_tokens: int) -> float:
    return (prompt_tokens * LUNA_IN_PER_MTOK + completion_tokens * LUNA_OUT_PER_MTOK) / 1e6


@dataclass
class LunaReply:
    content: str
    tool_calls: list[dict]  # [{"id", "name", "arguments": str}]
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    latency_s: float = 0.0


class LunaClient(Protocol):
    model: str

    def complete(self, messages: list[dict], tools: list[dict], tool_choice: Optional[str]) -> LunaReply: ...


@dataclass
class AzureLuna:
    """litellm ``azure/<deployment>``; credentials read from the environment at call time."""

    deployment: str = ""
    # litellm sends a gpt-5.4+ call with tools and reasoning_effort to the Responses API, which this Azure
    # resource answers with 404 (seen); so it is only sent on calls without tools
    reasoning_effort: Optional[str] = None
    max_completion_tokens: int = 2048
    timeout_s: float = 45.0
    num_retries: int = 1

    def __post_init__(self) -> None:
        if not self.deployment:
            self.deployment = os.environ.get("CALC_LUNA_AZURE_DEPLOYMENT") or DEFAULT_DEPLOYMENT

    @property
    def model(self) -> str:
        return f"azure/{self.deployment}"

    def complete(self, messages: list[dict], tools: list[dict], tool_choice: Optional[str]) -> LunaReply:
        import litellm

        litellm.drop_params = True
        litellm.suppress_debug_info = True
        kwargs: dict[str, Any] = dict(
            model=self.model,
            messages=messages,
            api_key=os.environ.get("AZURE_API_KEY"),
            api_base=os.environ.get("AZURE_API_BASE"),
            api_version=os.environ.get("AZURE_API_VERSION"),
            max_completion_tokens=self.max_completion_tokens,
            timeout=self.timeout_s,
            num_retries=self.num_retries,
        )
        if self.reasoning_effort and not tools:
            kwargs["reasoning_effort"] = self.reasoning_effort
        if tools:
            kwargs["tools"] = tools
            kwargs["parallel_tool_calls"] = False
            if tool_choice:
                kwargs["tool_choice"] = tool_choice
        t0 = time.monotonic()
        try:
            resp = litellm.completion(**kwargs)
        except Exception as e:  # the exception text may carry the endpoint: redact before it leaves
            raise RuntimeError(f"Luna call failed: {type(e).__name__}: {redact(str(e))[:500]}") from None
        dt = time.monotonic() - t0
        msg = resp.choices[0].message
        calls = []
        for tc in getattr(msg, "tool_calls", None) or []:
            fn = tc.function
            calls.append({"id": tc.id, "name": fn.name, "arguments": fn.arguments or "{}"})
        u = getattr(resp, "usage", None)
        ptd = getattr(u, "prompt_tokens_details", None)
        ctd = getattr(u, "completion_tokens_details", None)
        return LunaReply(
            content=msg.content or "",
            tool_calls=calls,
            prompt_tokens=int(getattr(u, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(u, "completion_tokens", 0) or 0),
            cached_tokens=int(getattr(ptd, "cached_tokens", 0) or 0) if ptd is not None else 0,
            reasoning_tokens=int(getattr(ctd, "reasoning_tokens", 0) or 0) if ctd is not None else 0,
            latency_s=dt,
        )


class DelegationHost(Protocol):
    """What the bridge session gives the runner."""

    async def call_tool(self, name: str, args: dict, timeout_s: float) -> dict:
        """Send a Gemini ``toolCall`` and return the final ``FunctionResponse`` (``id``, ``name``, ``response``,
 ``parts``); raises ``asyncio.TimeoutError``."""

    async def frame_after(self, t: float, wait_s: float) -> Optional[bytes]:
        """The newest JPEG, waiting up to ``wait_s`` for one that arrived after monotonic time ``t``."""

    def latest_frame(self) -> Optional[bytes]: ...

    async def report_usage(self, prompt_tokens: int, completion_tokens: int) -> None: ...

    def inject(self, text: str) -> None: ...

    def log(self, kind: str, **fields: Any) -> None: ...


def _image_part(jpeg: bytes, detail: str) -> dict:
    url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
    return {"type": "image_url", "image_url": {"url": url, "detail": detail}}


def _drop_old_images(messages: list[dict]) -> None:
    """Keep only the newest image in the context; older ones become a short note (bounds the cost)."""
    seen = False
    for m in reversed(messages):
        content = m.get("content")
        if not isinstance(content, list):
            continue
        new = []
        for part in reversed(content):
            if part.get("type") == "image_url":
                if seen:
                    part = {"type": "text", "text": "[an earlier screen image, removed]"}
                seen = True
            new.append(part)
        m["content"] = list(reversed(new))


@dataclass
class DelegationStats:
    n: int = 0
    replaced: int = 0
    tool_calls: int = 0
    luna_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    usd: float = 0.0
    timeouts: int = 0
    errors: int = 0
    durations_s: list = field(default_factory=list)


class DelegationRunner:
    """One back-end agent per bridge session (see the module docstring)."""

    def __init__(
        self,
        *,
        luna: LunaClient,
        host: DelegationHost,
        system_prompt: str,
        tools: list[dict],
        max_tool_calls: int = 12,
        wall_cap_s: float = 120.0,
        image_detail: str = "auto",
        tool_result_chars: int = 6000,
        frame_settle_s: float = 1.5,
        prompt_template: str = BACKEND_AGENT_PROMPT,
    ):
        self.luna = luna
        self.host = host
        self.system_prompt = system_prompt
        self.tools = tools
        self.max_tool_calls = max_tool_calls
        self.wall_cap_s = wall_cap_s
        self.image_detail = image_detail
        self.tool_result_chars = tool_result_chars
        self.frame_settle_s = frame_settle_s
        self.prompt_template = prompt_template
        self.stats = DelegationStats()
        self._task: Optional[asyncio.Task] = None
        self._queued: Optional[str] = None
        self._seq = 0
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="luna")

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def submit(self, text: str) -> None:
        if self.busy:
            if self._queued is not None:
                self.stats.replaced += 1
                self.host.log("delegate_replaced", old=self._queued, new=text)
            else:
                self.host.log("delegate_queued", text=text)
            self._queued = text
            return
        self._task = asyncio.get_running_loop().create_task(self._drain(text))

    async def _drain(self, text: str) -> None:
        while text is not None:
            try:
                await self._run(text)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # one failed delegation never takes the session down
                self.stats.errors += 1
                self.host.log("delegate_error", error=redact(f"{type(e).__name__}: {e}")[:500])
                self.host.inject("The back-end agent failed, so the task was not done.")
            text, self._queued = self._queued, None

    async def close(self) -> None:
        self._queued = None
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._pool.shutdown(wait=False, cancel_futures=True)

    async def _luna(self, messages: list[dict], tool_choice: Optional[str], timeout_s: float) -> LunaReply:
        _drop_old_images(messages)
        loop = asyncio.get_running_loop()
        fut = loop.run_in_executor(self._pool, self.luna.complete, messages, self.tools, tool_choice)
        reply = await asyncio.wait_for(fut, timeout=max(1.0, timeout_s))
        self.stats.luna_calls += 1
        self.stats.prompt_tokens += reply.prompt_tokens
        self.stats.completion_tokens += reply.completion_tokens
        usd = luna_usd(reply.prompt_tokens, reply.completion_tokens)
        self.stats.usd += usd
        await self.host.report_usage(reply.prompt_tokens, reply.completion_tokens)
        return reply

    async def _run(self, request: str) -> None:
        self._seq += 1
        n = self._seq
        self.stats.n += 1
        t0 = time.monotonic()
        deadline = t0 + self.wall_cap_s
        calls_done: list[str] = []
        self.host.log("delegate_start", n=n, request=request)
        system = self.prompt_template.format(system_prompt=self.system_prompt)
        first: list[dict] = [{"type": "text", "text": f"Task from the voice assistant: {request}"}]
        frame = self.host.latest_frame()
        if frame:
            first += [{"type": "text", "text": "The screen now:"}, _image_part(frame, self.image_detail)]
        messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": first}]
        final: Optional[str] = None
        tool_choice: Optional[str] = None
        while final is None:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            try:
                reply = await self._luna(messages, tool_choice, left)
            except asyncio.TimeoutError:
                break
            self.host.log(
                "luna_reply", n=n, content=reply.content, tool_calls=reply.tool_calls,
                prompt_tokens=reply.prompt_tokens, completion_tokens=reply.completion_tokens,
                cached_tokens=reply.cached_tokens, reasoning_tokens=reply.reasoning_tokens,
                latency_s=round(reply.latency_s, 3), usd=luna_usd(reply.prompt_tokens, reply.completion_tokens),
            )
            if not reply.tool_calls or tool_choice == "none":
                final = reply.content.strip() or "The back-end agent finished without a reply."
                break
            messages.append({
                "role": "assistant",
                "content": reply.content or None,
                "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                    for c in reply.tool_calls
                ],
            })
            images: list[bytes] = []
            t_last = time.monotonic()
            for c in reply.tool_calls:
                if len(calls_done) >= self.max_tool_calls:
                    content = f"Not run: the limit of {self.max_tool_calls} tool calls for this task was reached."
                elif deadline - time.monotonic() <= 0:
                    content = "Not run: the time limit for this task was reached."
                else:
                    content, imgs = await self._call(n, c, deadline)
                    calls_done.append(c["name"])
                    images += imgs
                    t_last = time.monotonic()
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": content})
            follow: list[dict] = []
            for img in images:
                follow += [{"type": "text", "text": "Image returned by the tool:"}, _image_part(img, self.image_detail)]
            settle = min(self.frame_settle_s, max(0.0, deadline - time.monotonic()))
            frame = await self.host.frame_after(t_last, settle)
            if frame:
                follow += [{"type": "text", "text": "The screen now:"}, _image_part(frame, self.image_detail)]
            if follow:
                messages.append({"role": "user", "content": follow})
            if len(calls_done) >= self.max_tool_calls:
                tool_choice = "none"
        dur = time.monotonic() - t0
        self.stats.durations_s.append(round(dur, 3))
        if final is None:
            self.stats.timeouts += 1
            done = ", ".join(calls_done) if calls_done else "none"
            final = (f"The task was not finished within {int(self.wall_cap_s)} seconds. "
                     f"Tool calls made: {done}.")
        self.host.log("delegate_done", n=n, final=final, tool_calls=calls_done, duration_s=round(dur, 3))
        self.host.inject(final)

    async def _call(self, n: int, c: dict, deadline: float) -> tuple[str, list[bytes]]:
        try:
            args = json.loads(c["arguments"] or "{}")
        except json.JSONDecodeError:
            return "Error: the arguments were not valid JSON.", []
        if not isinstance(args, dict):
            return "Error: the arguments must be a JSON object.", []
        self.stats.tool_calls += 1
        try:
            fr = await self.host.call_tool(c["name"], args, max(0.5, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            self.host.log("delegate_tool_timeout", n=n, name=c["name"])
            return "No result: the tool did not answer before the time limit.", []
        text = json.dumps(fr.get("response"), ensure_ascii=False)
        if len(text) > self.tool_result_chars:
            text = text[: self.tool_result_chars] + " ...[cut]"
        images = []
        for p in fr.get("parts") or []:
            inline = (p or {}).get("inlineData") or {}
            if str(inline.get("mimeType", "")).startswith("image/") and inline.get("data"):
                try:
                    images.append(base64.b64decode(inline["data"]))
                except ValueError:
                    pass
        return text, images



class ScriptedLuna:
    """Test stand-in for Luna (``--luna-stub``): no network. The first call of a delegation asks for one tool
 (``tool_name``, else the first tool) with ``tool_args``; the call after its result answers ``final_text``.
 Every reply reports ``prompt_tokens`` and ``completion_tokens``."""

    model = "stub/luna"

    def __init__(self, tool_name: Optional[str] = None, tool_args: Optional[dict] = None,
                 final_text: str = "Done: the echo tool answered.", prompt_tokens: int = 1234,
                 completion_tokens: int = 56):
        self.tool_name = tool_name
        self.tool_args = tool_args if tool_args is not None else {"text": "from luna"}
        self.final_text = final_text
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.calls: list[list[dict]] = []

    def complete(self, messages: list[dict], tools: list[dict], tool_choice: Optional[str]) -> LunaReply:
        self.calls.append(messages)
        answered = any(m.get("role") == "tool" for m in messages)
        if answered or not tools or tool_choice == "none":
            tool_text = next((m["content"] for m in reversed(messages) if m.get("role") == "tool"), "")
            return LunaReply(f"{self.final_text} Result: {tool_text[:200]}", [], self.prompt_tokens,
                             self.completion_tokens)
        name = self.tool_name or tools[0]["function"]["name"]
        call = {"id": f"stub_{len(self.calls)}", "name": name, "arguments": json.dumps(self.tool_args)}
        return LunaReply("", [call], self.prompt_tokens, self.completion_tokens)
