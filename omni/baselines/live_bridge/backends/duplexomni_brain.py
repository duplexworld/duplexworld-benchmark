# Portions of this file are copied or adapted from DuplexOmni, https://github.com/MuyeHuang/DuplexOmni (revision 33bfba1a),
# Copyright its authors, licensed under the Apache License, Version 2.0 (see licenses/Apache-2.0.txt).
# Changes: the System2Agent class and its system prompt are copied from simulate_video_v8.py; the chat model is swapped and tools are native tools of that model.
"""DuplexOmni System 2 with an Azure GPT-6 model as its chat model.

Plain version: DuplexOmni is a fast voice (System 1) that, when it wants help, writes [THINK]. Upstream a slow chat model
(System 2, gpt-4.1 by default) then reads the conversation plus the last 50 video frames and writes short 【...】 phrases
that System 1 speaks one at a time. This module is that System 2, copied almost line for line from upstream's
``System2Agent`` (simulate_video_v8.py, called SV8 below; omni_realtime_server.py is OS). The ONLY changes are the model
(Azure GPT-6 Luna or Astra instead of the chat endpoint) and one added feature the authors' design allows
(README.md:139-142, CONCEPTS.md:21-23: S2 "can be a stronger LLM, a retrieval system, a tool agent"): the session's desktop
tools are native tools of that model. See live_bridge/FAITHFULNESS.md for every difference.

Wiring. The stepped backend (duplexomni.py) runs System 1 and the slice clock. At a [THINK] it emits ``ToBrain`` with the
consolidated context and the S2 frame ring; at a [WAIT] it emits ``ToBrain`` {"kind": "wait"}. This runtime (on the
bridge's event loop) is ``System2Agent``: it starts, stops and restarts the S2 task and pushes each 【...】 match onto the
backend's lock-protected phrase queue (``backend.push_s2_command``), which the backend hands out one per slice with
upstream's gap (SV8:547-570).

S2 system prompt: SV8:68-77 (video call, Chinese) verbatim, then the session system prompt (the scenario's role and rules)
as scenario context. OS:84-95 reads S2_SYSTEM_PROMPT from the environment; that is upstream's configuration surface for
this text, and here the same surface is the session system prompt appended after the verbatim prompt.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from typing import Any, Optional

# SV8:68-77 verbatim (copied by script from the upstream file).
S2_SYSTEM_PROMPT_VIDEO = """你是指导 System 1 说话的 System 2，当前场景是视频通话。用户和 System 1 正在共同观看同一段视频。

你的任务是根据当前视频画面内容，指导 System 1 自然地回应用户的观察和问题。给出简短、口语化、可直接念出的话术。每条用【】包起来。

核心风格：
- 回应要锚定画面里可见的具体细节，不要泛泛而谈。
- 不要提及画面中还没出现的内容。
必须说的多一些，丰富一些。多用【】包裹写东西。发送 2 个【】，描述过的东西就不要再重复说了
仔细看用户在问什么，最后给出答案。问的是英文就说英文。
"""
S2_FRAMES_LINE = "以上是当前视频画面帧序列，请根据画面内容指导 System 1 回应。"   # SV8:496-505
S2_PATTERN = re.compile(r"【(.*?)】")   # SV8:519-531 (no DOTALL, as upstream)
STOP_GRACE_S = 1.0                      # SV8:408-436, 437-453: wait up to 1.0 s, then cancel
S2_MAX_TOKENS = 2048                    # SV8:506-513 max_tokens
TOOL_CALL_TIMEOUT_S = 3600.0            # no timeout beyond the harness' own call length; call_tool needs a number
S2_FRAME_SHORT_SIDE = 720               # SV8:610-632 s2 frame: 720 short side, q95
S2_FRAME_QUALITY = 95


def s2_instructions(session_system_prompt: str) -> str:
    """The video S2 prompt verbatim, then the scenario's instructions (OS:84 S2_SYSTEM_PROMPT is the override surface)."""
    base = (session_system_prompt or "").strip()
    return f"{S2_SYSTEM_PROMPT_VIDEO}\n{base}" if base else S2_SYSTEM_PROMPT_VIDEO


def extract_commands(text: str) -> list[str]:
    """SV8:519-531: every 【(.*?)】 match, whole (with brackets); text outside the brackets is discarded."""
    return [f"【{m.group(1)}】" for m in S2_PATTERN.finditer(text or "")]


def _jpeg_part(jpeg: bytes) -> dict:
    b64 = base64.b64encode(jpeg).decode("ascii")
    return {"type": "input_image", "image_url": f"data:image/jpeg;base64,{b64}", "detail": "auto"}


def frames_message(frames: list[bytes]) -> dict:
    """SV8:496-505: N image parts then the Chinese line, one temporary user message (not stored in history)."""
    return {"role": "user", "content": [_jpeg_part(f) for f in frames] + [{"type": "input_text", "text": S2_FRAMES_LINE}]}


class DuplexomniBrain:
    """System2Agent (SV8:386-570) with an AzureBrain as the chat model and the session's desktop tools."""

    def __init__(self, *, host: Any, brain: Any, backend: Any, system_prompt: str, tools: list[dict]) -> None:
        from ..brain import flat_tools

        self.host, self.brain, self.backend = host, brain, backend
        self.instructions = s2_instructions(system_prompt)
        self.tools = flat_tools(tools or []) or None
        self.history: list[dict] = []         # SV8:386, 428-429: persists across THINKs, never trimmed (text items only)
        self.thinking_task: Optional[asyncio.Task] = None
        self.is_thinking = False
        self.should_stop = False
        self._events: Optional[asyncio.Queue] = None
        self._worker: Optional[asyncio.Task] = None
        self._tool_tasks: set = set()
        self.stats = {"thinks": 0, "waits": 0, "stops_graceful": 0, "cancellations": 0, "s2_requests": 0,
                      "brain_tool_calls": 0, "phrases_queued": 0, "replies_dropped_after_stop": 0,
                      "tool_results_dropped": 0, "errors": 0}

    # lifecycle

    def start(self) -> None:
        self._events = asyncio.Queue()
        self._worker = asyncio.ensure_future(self._control_loop())

    async def close(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
        t = self.thinking_task
        if t is not None and not t.done():
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
        for t in list(self._tool_tasks):
            t.cancel()
        self.is_thinking = False

    def on_backend_event(self, payload: dict) -> None:
        """Sync, on the event loop. Events are handled in order by one worker (SV8 awaits them in the slice loop)."""
        if self._events is None:
            self.start()
        self._events.put_nowait(payload)

    def on_delegate(self, text: str) -> None:
        self.host.log("duplexomni_delegate_ignored", text=text[:200])   # brain mode never emits Delegate

    def summary(self) -> dict:
        b = self.backend
        return {**self.stats, "history_items": len(self.history), "phrases_delivered": getattr(b, "s2_delivered", 0),
                "phrases_queued_backend": getattr(b, "s2_pushed", 0), "model": getattr(self.brain, "label", None)}

    # SV8:403-453 trigger_think / trigger_wait

    async def _control_loop(self) -> None:
        while True:
            payload = await self._events.get()
            try:
                kind = payload.get("kind")
                if kind == "think":
                    await self.trigger_think(payload.get("context") or "", payload.get("frames") or [])
                elif kind == "wait":
                    await self.trigger_wait()
                else:
                    self.host.log("duplexomni_unknown_event", payload_kind=str(kind))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - logged only, as SV8 logs and goes on
                self.stats["errors"] += 1
                self.host.log("duplexomni_control_error", error=f"{type(e).__name__}: {e}"[:300])

    async def _stop_running(self) -> None:
        """SV8:415-428 / 441-451: should_stop, wait up to 1.0 s, then cancel."""
        t = self.thinking_task
        if not (self.is_thinking and t is not None and not t.done()):
            return
        self.should_stop = True
        done, _ = await asyncio.wait({t}, timeout=STOP_GRACE_S)
        if done:
            self.stats["stops_graceful"] += 1
        else:
            t.cancel()
            self.stats["cancellations"] += 1
            self.host.log("duplexomni_s2_cancelled", after_s=STOP_GRACE_S)
            await asyncio.gather(t, return_exceptions=True)
        self.is_thinking = False

    async def trigger_think(self, context: str, frames: list[bytes]) -> None:
        self.stats["thinks"] += 1
        self.host.log("duplexomni_think", running=self.is_thinking, context=context[:2000], frames=len(frames))
        await self._stop_running()
        if context:                                    # SV8:429: the text context is stored, frames are not
            self.history.append({"role": "user", "content": context})
        self.should_stop = False
        self.is_thinking = True
        self.thinking_task = asyncio.ensure_future(self._continuous_thinking(list(frames)))

    async def trigger_wait(self) -> None:
        self.stats["waits"] += 1
        self.host.log("duplexomni_wait", running=self.is_thinking)
        await self._stop_running()                     # the queue is NOT cleared (SV8:437-453)

    # SV8:455-545 _continuous_thinking, with the tool loop added

    async def _continuous_thinking(self, frames: list[bytes]) -> None:
        loop_items: list[tuple[dict, bool]] = []       # (item, keep_in_history); images are temporary
        first = True
        try:
            while True:
                items = list(self.history) + [it for it, _ in loop_items]
                if first and frames:
                    items.append(frames_message(frames))   # SV8:496-505, only on the first request (cost)
                elif not first:
                    newest = self.host.latest_frame()
                    if newest:
                        items.append({"role": "user", "content": [_jpeg_part(_s2_frame(newest))]})
                first = False
                self.stats["s2_requests"] += 1
                # SV8:506-513: temperature 1.0 and top_k 20 are not sent (reasoning models reject them);
                # enable_thinking False is effort "none" (the backend's brain_default_effort)
                reply = await self.brain.create(instructions=self.instructions, input=items, tools=self.tools,
                                                purpose="duplexomni_s2", effort="default",
                                                max_output_tokens=S2_MAX_TOKENS)
                if self.should_stop:                   # SV8:511-514: chunks after the stop signal are ignored
                    self.stats["replies_dropped_after_stop"] += 1
                    self.host.log("duplexomni_reply_dropped_after_stop", text=reply.text[:300], calls=len(reply.calls))
                    return
                # SV8:519-531: the whole text of every reply, also one that carries tool calls
                for cmd in extract_commands(reply.text):
                    self.backend.push_s2_command(cmd)
                    self.stats["phrases_queued"] += 1
                    self.host.log("duplexomni_s2_command", command=cmd)
                if reply.text:                         # the assistant text is history as soon as it is queued (SV8:532)
                    loop_items.append(({"role": "assistant", "content": [{"type": "output_text", "text": reply.text}]},
                                       True))
                if not reply.calls:
                    return
                for c in reply.calls:
                    if self.should_stop:
                        return
                    text, images = await self._run_tool(c)
                    # call, output, then the tool's images right after its output; a call cancelled mid-flight is not kept
                    loop_items.append(({"type": "function_call", "call_id": c["call_id"], "name": c["name"],
                                        "arguments": c.get("arguments") or "{}"}, True))
                    loop_items.append(({"type": "function_call_output", "call_id": c["call_id"], "output": text}, True))
                    if images:
                        loop_items.append(({"role": "user", "content": [_jpeg_part(i) for i in images]}, False))
        except asyncio.CancelledError:
            self.host.log("duplexomni_s2_task_cancelled")
            raise
        except Exception as e:  # noqa: BLE001 - SV8:538-540 logs the error and ends the task
            self.stats["errors"] += 1
            self.host.log("duplexomni_s2_error", error=f"{type(e).__name__}: {e}"[:400])
        finally:
            # SV8:532-536: what was completed stays in history (also after a stop); images are not stored
            self.history += [it for it, keep in loop_items if keep]
            self.is_thinking = False
            self.should_stop = False

    async def _run_tool(self, call: dict) -> tuple[str, list[bytes]]:
        """Send one desktop tool call to the harness. A call already sent finishes even if S2 is cancelled; its result
 is then dropped and logged."""
        name = call["name"]
        try:
            args = json.loads(call.get("arguments") or "{}")
            if not isinstance(args, dict):
                args = {"value": args}
        except ValueError:
            args = {}
            self.host.log("duplexomni_tool_bad_arguments", name=name, arguments=str(call.get("arguments"))[:300])
        self.stats["brain_tool_calls"] += 1
        task = asyncio.ensure_future(self.host.call_tool(name, args, TOOL_CALL_TIMEOUT_S))
        self._tool_tasks.add(task)
        task.add_done_callback(self._tool_tasks.discard)
        try:
            fr = await asyncio.shield(task)
        except asyncio.CancelledError:
            def _late(t: asyncio.Task, name: str = name) -> None:
                self.stats["tool_results_dropped"] += 1
                self.host.log("duplexomni_tool_result_dropped", name=name, ok=not t.cancelled() and t.exception() is None)
            task.add_done_callback(_late)
            raise
        except Exception as e:  # noqa: BLE001 - logged only; the model gets an empty output
            self.stats["errors"] += 1
            self.host.log("duplexomni_tool_error", name=name, error=f"{type(e).__name__}: {e}"[:300])
            return "", []
        images: list[bytes] = []
        for p in fr.get("parts") or []:
            inline = (p or {}).get("inlineData") or {} if isinstance(p, dict) else {}
            if str(inline.get("mimeType", "")).startswith("image/") and inline.get("data"):
                try:
                    images.append(base64.b64decode(inline["data"]))
                except ValueError:
                    pass
        return json.dumps(fr.get("response"), ensure_ascii=False), images


def _s2_frame(jpeg: bytes) -> bytes:
    """The newest bridge frame in S2's frame format (SV8:610-632: 720 short side, q95); the raw frame if it cannot resize."""
    from .duplexomni import resize_frame

    try:
        return resize_frame(jpeg, S2_FRAME_SHORT_SIDE, S2_FRAME_QUALITY)[0]
    except Exception:  # noqa: BLE001
        return jpeg
