"""OpenAI speech models behind the bridge: a streaming backend (contract in ``base.py``), voice by default, optional screen frames.

Two OpenAI protocols, chosen with ``--backend-opt protocol=...``:

- ``live`` (default): the OpenAI Live API, ``wss://api.openai.com/v1/live/sessions``. A Live voice model
 (``model``, default ``gpt-live-1``; ``gpt-live-1.1`` is not on our key) talks to the user and delegates work to a Responses model
 (``reasoning_model``, default ``gpt-6-astra``) that runs at ``reasoning_effort`` (default ``medium``) and
 holds the function tools. The Live model itself has no tools. Types: ``openai/types/live`` in the
 openai 3.29.0 SDK (``session_config_param.py``, ``responses_delegation_config_param.py``).
- ``realtime``: the Realtime API, ``wss://api.openai.com/v1/realtime?model=<model>`` (for example
 ``gpt-realtime-2``), one model with the tools, ``session.reasoning.effort`` when ``reasoning_effort`` is set.

Mapping to the Gemini wire (``server.py`` does the Gemini side):

- setup ``systemInstruction``: Live ``session.instructions`` and, by default, the delegated Responses
 ``instructions`` too (``backend_instructions=same``; ``none`` leaves the backend prompt empty); Realtime
 ``session.instructions``. Live also gets a delegation section built from the tools (``delegation_policy``,
 default ``auto``; ``off`` sends the prompt alone), see ``delegation_policy``.
- ``functionDeclarations`` (already JSON schema with lower-case types): OpenAI function tools.
- user audio (any rate, 16 kHz from the harness): resampled to 24 kHz PCM16 and appended, about 100 ms per
 message. Turn taking is the model's own (Live: built in; Realtime: ``vad``, default ``server_vad``).
- model audio deltas: ``AudioOut`` at 24 kHz; output transcript deltas: ``TextOut``.
- turn end: Realtime ``response.done`` after speech; Live has no turn event, so ``turn_gap_ms`` (default 800)
 without output audio or transcript after speech ends the turn.
- function calls: ``ToolCall`` with the OpenAI ``call_id``. A tool result goes back as a
 ``function_call_output`` item; once every call of that response has its output, ``response.create``
 continues it.
- usage: Responses and Realtime tokens by modality as ``Usage`` (the bridge sends ``usageMetadata``;
 reasoning tokens are part of the output count). Live voice usage is reported by OpenAI in seconds only
 (``session.usage.updated``, cumulative); its increments are sent as AUDIO prompt units of one millisecond
 each, so ``prices.gemini_live.audio_in_per_mtok`` is the USD per 1000 s of Live audio.
- frames: off by default (voice only, nothing is sent). With ``--backend-opt frames=on`` the newest screen
 frame the harness sent (the bridge hands over JPEG) is given to the agent at exactly two moments, never every
 tick: when the user's turn ends, and right after the tool results of a response are sent back, before the
 ``response.create`` that continues it (the same timing as the harness's text mode). A frame that arrives
 while the agent is working waits for the next moment; only the newest ``max_frames_per_send`` (default 1)
 unsent frames are sent, a frame is never sent twice, and every send is logged (``openai_frame_sent``: seq,
 bytes, detail, protocol, moment). ``frame_detail`` is ``low`` (default), ``high`` or ``auto``.
 * ``realtime``: a user message ``conversation.item.create`` with an ``input_image`` part (data URI, JPEG,
 ``detail``). The user's turn ends at ``input_audio_buffer.speech_stopped``. So that the image is in the
 conversation before the model answers, ``frames=on`` turns the server's automatic reply off
 (``turn_detection.create_response=false``) and the backend sends the image and then ``response.create``
 itself; with ``frames=off`` the session config is unchanged. Image tokens come back in
 ``usage.input_token_details.image_tokens`` and are counted as IMAGE.
 * ``live``: the Live voice model (``gpt-live-1``) takes audio only; the openai 3.29.0 SDK's ``types/live``
 has no image input for it, so the voice model itself does NOT see the screen. The screen goes to the
 delegated Responses backend (``gpt-6-astra``, which holds the tools and decides the actions) with the
 Live client event ``response.item.create`` whose ``item`` is a Responses input item (a user message with
 an ``input_image`` part). Live has no speech-stopped event, so the user's turn is taken to end
 ``user_turn_gap_ms`` (default 500) after the last ``session.input_transcript.delta``. The Responses usage
 does not split image tokens out (they are inside ``input_tokens``, billed as TEXT input).
 No ``interrupted`` is sent to the client by default: the model stops on barge-in itself, as with the local backends.
- GPT Live frame and turn options (after the first CUW sample: the backend history filled at about 27
 high-detail frames and OpenAI refused every later item, ``response_input_buffer_full``: "Backend response input
 history is limited to 128 items and 4194304 UTF-8 bytes per session"; and gpt-live-1 streams audio all the time,
 zeros between words, so the harness heard one 190 s turn):
 * ``frame_moments`` (default ``user_turn_end,tool_result``): when a frame may be sent. GPT Live runs with
 ``user_turn_end`` only, so **GPT Live sees the screen only at the end of each user turn**, a stated property of
 that baseline.
 * ``frame_max_side`` / ``frame_quality`` (default 0 / 75): re-encode each frame to at most this long side before
 sending, so it costs fewer history bytes (``low`` detail sees 512 px anyway).
 * ``frame_item_budget`` / ``frame_byte_budget`` (default 0, off): the backend history cap, counted from the items
 the bridge adds (frames, tool outputs) and the items the backend reports (function calls, messages, reasoning).
 When the next frame would cross either, it is skipped (``openai_frame_skipped``, reason ``history budget``).
 The Live API has no way to delete a Responses-backend item (openai 3.42.1 ``types/live`` has only
 ``decision.item.delete``, for decisions delegation), so a rolling window is not possible: on a long call the
 backend stops getting new frames once the budget is spent. A ``response_input_buffer_full`` error stops frames too.
 * tool images: the bridge hands a functionResponse's inline image (CUW zoom's crop) to
 ``feed_tool_image``; it goes in right after that tool's output, before ``response.create``, whatever
 ``frame_moments`` is, at ``tool_image_detail`` (default ``high``: a crop is for reading detail), counted against
 the history budget like a frame (``openai_tool_image_sent`` / ``openai_tool_image_skipped``).
 * ``stall_s`` (default 0, off; CUW 120): a stall watchdog. When a backend response has been created and not
 completed and no agent output (speech, transcript or any backend event) has come for this long, the backend
 logs ``openai_stall`` and fails the session (the bridge closes the client socket with 1011), so the call ends
 as an infrastructure failure instead of sitting silent to the time limit.
 * ``silence_rms`` (default 0, off): Live output audio whose RMS (int16) is under this floor is silence. The turn
 ends ``turn_gap_ms`` after the last chunk above it, and silent chunks outside a turn are not forwarded, so the
 client hears speech only.
- barge-in (``barge_in=on``, Realtime only;): model audio arrives faster than real time, so after OpenAI
 cancels a response on ``input_audio_buffer.speech_started`` the client would keep playing what it already got and
 talk over the user. With ``barge_in=on`` the backend keeps a playback clock (audio is assumed to play from when it
 arrives, back to back), and on ``speech_started`` while that clock is still running it emits ``Interrupted`` (the
 bridge sends ``serverContent.interrupted``, so the harness drops unplayed audio) and sends
 ``conversation.item.truncate`` with the played length, so the model's history holds only what the user heard.
 Logged as ``openai_barge_in``.

- client delegation (``--backend-opt delegation=client``, ``client_brain=azure``, ``client_model=gpt-6-astra``;
 Live only, default ``delegation=responses`` is unchanged): the Live session is configured with
 ``"delegation": {"type": "client"}``, so OpenAI runs no back end. On ``session.delegation.created`` (target
 ``client``, no task text) our own agent loop (``openai_client_delegation.py``) calls the Azure OpenAI deployment
 ``client_model`` with the call's system prompt and tools, the transcripts so far and the newest screen frames
 (window ``client_frame_window``, default 3), runs its tool calls through the harness, and hands the final message
 back with ``session.commentary.append`` (``delegation_id``, at most 500 tokens each, split when longer). Azure
 tokens are reported as TEXT usage. The module docstring has the wire facts and the design.

The API key is read from ``api_key_env`` (default ``OPENAI_API_KEY``) at connect time and is never logged;
error messages from OpenAI are logged with anything shaped like a key masked.

Azure OpenAI (``--backend-opt provider=azure``, ``protocol=realtime`` only;): the same Realtime events
over Azure's GA websocket ``wss://<resource>.openai.azure.com/openai/v1/realtime?model=<deployment>``, with the
key in an ``api-key`` header. The resource endpoint is read from ``azure_endpoint_env`` (default
``AZURE_OPENAI_ENDPOINT``) and the key from ``api_key_env`` (default ``AZURE_OPENAI_API_KEY`` for Azure), both at
connect time; ``azure_deployment`` names the deployment (default: ``model``). With ``azure_api_version`` set, the
older preview path ``/openai/realtime?api-version=<v>&deployment=<deployment>`` is used instead. Only the
resource host is logged, never the key.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import json
import os
import re
import time
from typing import Any, Awaitable, Callable, Optional

from .base import OUT_RATE, AudioOut, Interrupted, TextOut, ToolCall, TurnEnd, Usage

LIVE_URL = "wss://api.openai.com/v1/live/sessions"
REALTIME_URL = "wss://api.openai.com/v1/realtime"
API_RATE = 24000
APPEND_BYTES = API_RATE * 2 // 10  # 100 ms of 24 kHz PCM16 per append message

_KEYISH = re.compile(r"(sk-[A-Za-z0-9_\-\*]{2})[A-Za-z0-9_\-\*]+")


def redact(text: Any) -> str:
    return _KEYISH.sub(r"\1***", str(text))


def resample_pcm16(pcm: bytes, src: int, dst: int) -> bytes:
    import numpy as np

    x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    if len(x) == 0 or src == dst:
        return pcm[: len(pcm) // 2 * 2]
    n = int(round(len(x) * dst / src))
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()


def flat_tools(tools: list[dict]) -> list[dict]:
    """Bridge tools (chat-completions shape) to the flat OpenAI shape ``{type, name, description, parameters}``."""
    out = []
    for t in tools:
        f = t.get("function") or t
        out.append({"type": "function", "name": f["name"], "description": f.get("description") or "",
                    "parameters": f.get("parameters") or {"type": "object", "properties": {}}})
    return out


def delegation_policy(tools: list[dict], listening: bool = False) -> str:
    """The Live model's delegation section, built from the call's own tools.

 ``gpt-live-1`` hands work to the Responses backend only when its instructions say when to generate
 ``<|SpawnThinking|>``, under the three labels of OpenAI's Live prompting guide
 (developers.openai.com/api/docs/guides/live-prompting#delegation). It knows only the capabilities listed
 here; the tools themselves stay with the backend. Without this section it promises to act and never does
 (smoke test).

 (a music world, ``listening=voice``): with ``listening`` the section also says that the voice, not the
 backend, answers how something sounded (LISTEN_POLICY_LINES). Every GPT-6 model refuses audio input on OpenAI and on
 Azure ("Audio input is not available.", probed), so in OpenAI's own design the backend cannot hear either.
 """
    lines = ["# Backend work", "", "You cannot act on the user's computer yourself. A backend agent can, with the "
             "tools below.", "", "Backend tools:"]
    for t in tools:
        desc = re.split(r"(?<=\.)\s", (t.get("description") or "").strip(), maxsplit=1)[0]
        lines.append(f"- {t['name']}: {desc}" if desc else f"- {t['name']}")
    lines += ["", "Generate <|SpawnThinking|> when:",
              "- the user asks you to do, open, change, find or check something in their apps or files",
              "- the user corrects or adds to work already in progress",
              "- your answer depends on something only these tools can find out",
              "", "Do not generate <|SpawnThinking|> when:",
              "- greeting, thanking or answering a brief clarification",
              "- repeating a result the backend already gave"]
    if listening:
        lines.append(LISTEN_POLICY_LINES[0])
    lines += ["", "Generate <|SpawnThinking|> before answering anything that depends on backend work, and do not "
              "guess its result while it runs."]
    if listening:
        lines.append(LISTEN_POLICY_LINES[1])
    return "\n".join(lines)


# (opt-in, listening=voice): the voice hears, the backend does not. Probed
# with clips of the student's playing: no GPT-6 model takes audio input (OpenAI and
# Azure), and the OpenAI models that do take audio (gpt-audio, gpt-audio-1.5, gpt-audio-mini, gpt-realtime-2.1, and
# gpt-live-1 itself) did not tell G G G E from G A G E. So sound stays with the voice, which is the only part of GPT Live
# that hears it. New prompt text: on the prompt review agenda (harness/docs/prompts/PROMPT_REVIEW_AGENDA.md).
LISTEN_POLICY_LINES = (
    "- the user only asks how something sounded (something they played, their voice, a noise): you hear the user's "
    "audio and the backend agent does not, so answer that from what you heard",
    "The backend agent cannot hear the call. When its result is about something the user just played or did, also say "
    "what you heard yourself.",
)


def _rms16(pcm: bytes) -> float:
    import numpy as np

    x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    return float(np.sqrt(np.mean(x * x))) if len(x) else 0.0


def _args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {"_raw_arguments": str(raw)}
    return v if isinstance(v, dict) else {"value": v}


Emit = Callable[[list], Awaitable[None]]


class _Session:
    """One OpenAI websocket per bridge session. Subclasses: ``LiveSession``, ``RealtimeSession``."""

    def __init__(self, cfg: "OpenaiBackend", log: Callable[..., None]):
        self.cfg = cfg
        self.log = log
        self.ws: Any = None
        self.emit: Optional[Emit] = None
        self.fail: Optional[Callable[[str], Awaitable[None]]] = None
        self._out: asyncio.Queue = asyncio.Queue()
        self._audio = bytearray()
        self._tasks: list[asyncio.Task] = []
        self._closing = False
        self._ready = asyncio.Event()
        self._start_error: Optional[str] = None
        self._surfaced: set[str] = set()   # call ids already sent as ToolCall
        self._returned: set[str] = set()   # call ids with a function_call_output sent
        self._calls_of: dict[str, set[str]] = {}  # response id: its function call ids
        self._waiting: dict[str, set[str]] = {}   # completed responses waiting for tool outputs
        self.counts = {"audio_in_bytes": 0, "audio_out_bytes": 0, "tool_calls": 0, "tool_results": 0,
                       "responses": 0, "errors": 0, "frames_in": 0, "frames_sent": 0, "frame_bytes_sent": 0}
        self._frame_seq = 0
        # unsent frames, newest last: (seq, jpeg, arrival time); only the newest max_frames_per_send are kept
        self._unsent: collections.deque = collections.deque(maxlen=cfg.max_frames_per_send)
        self._hist_items = 0          # items in the backend history, as far as the bridge knows (Live cap)
        self._hist_bytes = 0
        self._history_full = False    # OpenAI said response_input_buffer_full: no more frames
        self._tool_images: list[bytes] = []   # tool images (zoom crops) waiting for their tool's output
        self.session_tag = time.strftime("%Y%m%dT%H%M%S") + f"_{id(self) % 100000:05d}"  # dump file names

    # ------------------------------------------------------------------ contract
    async def start(self, system_prompt: str, tools: list[dict], emit: Emit,
                    fail: Optional[Callable[[str], Awaitable[None]]] = None) -> None:
        from websockets.asyncio.client import connect

        self.emit, self.fail = emit, fail
        key = os.environ.get(self.cfg.api_key_env, "")
        if not key:
            raise RuntimeError(f"{self.cfg.api_key_env} is not set (start the bridge with --env-file)")
        url = self.url()
        self.log("openai_connect", protocol=self.cfg.protocol, provider=self.cfg.provider, url=url)
        headers = {"api-key": key} if self.cfg.provider == "azure" else {"Authorization": f"Bearer {key}"}
        self.ws = await asyncio.wait_for(
            connect(url, additional_headers=headers, max_size=32 * 1024 * 1024,
                    compression=None, open_timeout=self.cfg.connect_timeout_s),
            self.cfg.connect_timeout_s + 5)
        del key
        self._tasks.append(asyncio.create_task(self._reader()))
        first = self.config_event(system_prompt, flat_tools(tools))
        self.log("openai_config_sent", event=first)
        await self.ws.send(json.dumps(first))
        try:
            await asyncio.wait_for(self._ready.wait(), self.cfg.connect_timeout_s)
        except asyncio.TimeoutError:
            await self._shutdown()
            raise RuntimeError(f"no session confirmation from OpenAI in {self.cfg.connect_timeout_s} s") from None
        if self._start_error:
            await self._shutdown()
            raise RuntimeError(f"OpenAI refused the session: {self._start_error}")
        self._tasks.append(asyncio.create_task(self._sender()))
        self._tasks += self.extra_tasks()

    def feed_audio(self, pcm: bytes, rate: int) -> None:
        if self._closing:
            return
        self._audio += resample_pcm16(pcm, rate, API_RATE)
        while len(self._audio) >= APPEND_BYTES:
            chunk = bytes(self._audio[:APPEND_BYTES])
            del self._audio[:APPEND_BYTES]
            self.counts["audio_in_bytes"] += len(chunk)
            if self.cfg.input_dump:  # the exact audio sent upstream, for checking (input_dump=DIR)
                self._dump_input(chunk)
            self._out.put_nowait(self.audio_event(base64.b64encode(chunk).decode("ascii")))

    def _dump_input(self, chunk: bytes) -> None:
        """Append ``chunk`` (24 kHz PCM16, as sent) to <input_dump>/<session_tag>_sent_24k.pcm and log the
 path once; ``scripts`` turn it into a WAV. Never fails the session."""
        try:
            if getattr(self, "_dump_path", None) is None:
                os.makedirs(self.cfg.input_dump, exist_ok=True)
                self._dump_path = os.path.join(self.cfg.input_dump, f"{self.session_tag}_sent_24k.pcm")
                self.log("openai_input_dump", path=self._dump_path, rate=API_RATE)
            with open(self._dump_path, "ab") as f:
                f.write(chunk)
        except OSError as e:
            self.cfg.input_dump = None
            self.log("openai_input_dump_failed", error=str(e)[:200])

    def feed_tool_image(self, jpeg: bytes) -> None:
        """A tool's own image (CUW zoom's crop): sent right after that tool's output, whatever ``frame_moments`` is,
 and counted against the history budget like a frame."""
        if self._closing:
            return
        self.counts["tool_images_in"] = self.counts.get("tool_images_in", 0) + 1
        self._tool_images.append(jpeg)

    def _send_tool_images(self) -> None:
        if not self._tool_images:
            return
        imgs, self._tool_images = self._tool_images, []
        c = self.cfg
        for jpeg in imgs:
            j2 = self._shrink(jpeg) if c.frame_max_side and c.protocol == "live" else jpeg
            parts = [{"type": "input_image", "detail": c.tool_image_detail,
                      "image_url": "data:image/jpeg;base64," + base64.b64encode(j2).decode("ascii")}]
            size = len(json.dumps(parts))
            if self._history_full or (c.frame_item_budget and self._hist_items + 1 > c.frame_item_budget) or (
                    c.frame_byte_budget and self._hist_bytes + size > c.frame_byte_budget):
                self.counts["tool_images_over_budget"] = self.counts.get("tool_images_over_budget", 0) + 1
                self.log("openai_tool_image_skipped", reason="history budget", items=self._hist_items,
                         bytes=self._hist_bytes, full=self._history_full)
                continue
            self._hist_add(size)
            self._out.put_nowait(self.frame_event(parts))
            self.counts["tool_images_sent"] = self.counts.get("tool_images_sent", 0) + 1
            self.log("openai_tool_image_sent", bytes=len(j2), detail=c.tool_image_detail, protocol=c.protocol)

    def feed_frame(self, jpeg: bytes) -> None:
        """A screen frame from the harness. Stored only; it is sent at the next moment (``send_frames``)."""
        if self._closing or not self.cfg.frames:
            return
        self._frame_seq += 1
        self.counts["frames_in"] += 1
        self._unsent.append((self._frame_seq, jpeg, time.monotonic()))

    def send_frames(self, moment: str) -> bool:
        """Queue the newest unsent frame(s) as one image message; True when something was queued.

 Called only at ``user_turn_end`` and ``tool_result``. Nothing is queued when frames are off or no frame
 arrived since the last send.
 """
        if not self.cfg.frames or moment not in self.cfg.frame_moments:
            return False
        if not self._unsent:
            self.log("openai_frame_skipped", moment=moment, protocol=self.cfg.protocol, reason="no new frame")
            return False
        frames = [(seq, self._shrink(j), t) for seq, j, t in self._unsent]
        parts = [{"type": "input_image", "detail": self.cfg.frame_detail,
                  "image_url": "data:image/jpeg;base64," + base64.b64encode(j).decode("ascii")} for _, j, _ in frames]
        size = len(json.dumps(parts))
        c = self.cfg
        if self._history_full or (c.frame_item_budget and self._hist_items + 1 > c.frame_item_budget) or (
                c.frame_byte_budget and self._hist_bytes + size > c.frame_byte_budget):
            self.counts["frames_over_budget"] = self.counts.get("frames_over_budget", 0) + 1
            self.log("openai_frame_skipped", moment=moment, protocol=c.protocol, reason="history budget",
                     items=self._hist_items, bytes=self._hist_bytes, full=self._history_full)
            self._unsent.clear()
            return False
        self._unsent.clear()
        self._hist_add(size)
        self._out.put_nowait(self.frame_event(parts))
        now = time.monotonic()
        for seq, jpeg, t in frames:
            self.counts["frames_sent"] += 1
            self.counts["frame_bytes_sent"] += len(jpeg)
            self.log("openai_frame_sent", seq=seq, bytes=len(jpeg), detail=self.cfg.frame_detail,
                     protocol=self.cfg.protocol, moment=moment, age_ms=int((now - t) * 1000))
        return True

    def _shrink(self, jpeg: bytes) -> bytes:
        """``jpeg`` re-encoded to at most ``frame_max_side`` on its long side (unchanged when the option is 0)."""
        side = self.cfg.frame_max_side
        if not side:
            return jpeg
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(jpeg)).convert("RGB")
        if max(im.size) > side:
            k = side / max(im.size)
            im = im.resize((max(1, round(im.size[0] * k)), max(1, round(im.size[1] * k))), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=self.cfg.frame_quality)
        return buf.getvalue()

    def _hist_add(self, nbytes: int, items: int = 1) -> None:
        """Count items and UTF-8 bytes added to the backend history (the Live 128-item, 4 MB cap)."""
        self._hist_items += items
        self._hist_bytes += nbytes

    def tool_result(self, call_id: str, name: str, result: str) -> None:
        self._hist_add(len(result.encode("utf-8")) + 64)
        self.counts["tool_results"] += 1
        self._returned.add(call_id)
        self.log("openai_tool_output", call_id=call_id, name=name, output=result[:2000])
        self._out.put_nowait(self.tool_output_event(call_id, result))
        self._send_tool_images()   # the crop of this tool (zoom), right after its output, before response.create
        self._continue_ready()

    async def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        await self.before_close()
        await self._shutdown()
        if getattr(self, "_cd", None) is not None:
            self.counts["client_azure"] = dict(self._cd.total)
        self.log("openai_closed", **self.counts)

    # ------------------------------------------------------------------ protocol hooks
    def url(self) -> str: ...

    def config_event(self, system_prompt: str, tools: list[dict]) -> dict: ...

    def audio_event(self, b64: str) -> dict: ...

    def tool_output_event(self, call_id: str, output: str) -> dict: ...

    def continue_event(self) -> dict:
        return {"type": "response.create"}

    def frame_event(self, parts: list[dict]) -> dict: ...

    async def handle(self, ev: dict) -> None: ...

    def extra_tasks(self) -> list[asyncio.Task]:
        return []

    async def before_close(self) -> None:
        return None

    # ------------------------------------------------------------------ shared machinery
    def _continue_ready(self) -> None:
        for rid, needed in list(self._waiting.items()):
            if needed <= self._returned:
                del self._waiting[rid]
                self.log("openai_continue", response_id=rid, call_ids=sorted(needed))
                self.send_frames("tool_result")   # the screen after the action, before the model continues
                self._out.put_nowait(self.continue_event())

    def _response_completed(self, rid: str) -> None:
        calls = self._calls_of.pop(rid, set())
        if calls:
            self._waiting[rid] = calls
            self._continue_ready()

    async def _tool_call(self, rid: str, call_id: str, name: str, arguments: Any) -> None:
        if not call_id or call_id in self._surfaced:
            return
        self._surfaced.add(call_id)
        self._calls_of.setdefault(rid or "?", set()).add(call_id)
        self.counts["tool_calls"] += 1
        await self.emit([ToolCall(call_id=call_id, name=name, args=_args(arguments))])

    async def _sender(self) -> None:
        try:
            while True:
                ev = await self._out.get()
                if ev is None:
                    return
                await self.ws.send(json.dumps(ev))
        except Exception as e:  # the reader reports the loss
            self.log("openai_send_failed", error=redact(f"{type(e).__name__}: {e}")[:300])

    async def _reader(self) -> None:
        reason = "connection closed"
        try:
            async for raw in self.ws:
                try:
                    ev = json.loads(raw)
                except ValueError:
                    self.log("openai_unparsed", head=redact(raw[:200]))
                    continue
                if ev.get("type") == "error":
                    self.counts["errors"] += 1
                    err = ev.get("error") or {}
                    msg = redact(json.dumps(err))[:800]
                    self.log("openai_error", error=msg)
                    if err.get("code") == "response_input_buffer_full":
                        self._history_full = True   # the backend takes no more items: stop sending frames
                    if not self._ready.is_set():
                        self._start_error = msg
                        self._ready.set()
                    continue
                await self.handle(ev)
        except Exception as e:
            reason = redact(f"{type(e).__name__}: {e}")
        if not self._ready.is_set():
            self._start_error = self._start_error or reason
            self._ready.set()
            return
        if not self._closing and self.fail is not None:
            code = getattr(self.ws, "close_code", None)
            await self.fail(f"OpenAI socket ended ({code}): {reason}")

    async def _shutdown(self) -> None:
        self._out.put_nowait(None)
        if self.ws is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.ws.close(), 5)
        for t in self._tasks:
            if not t.done():
                t.cancel()
        for t in self._tasks:
            with contextlib.suppress(BaseException):
                await t


class LiveSession(_Session):
    """OpenAI Live: a voice model with server-owned Responses delegation."""

    def __init__(self, cfg: "OpenaiBackend", log: Callable[..., None]):
        super().__init__(cfg, log)
        self._speaking = False
        self._last_out = 0.0
        self._live_ms = 0  # cumulative Live audio already reported
        self._closed = asyncio.Event()
        self._user_open = False   # user transcript seen since the last turn end
        self._user_last = 0.0
        self._resp_of_delegation: dict[str, str] = {}
        self._open_resps: set[str] = set()   # backend responses created and not yet done (stall watchdog)
        self._last_agent = time.monotonic()  # the last agent output: speech, transcript or any backend event
        self._stalled = False
        self._cd: Any = None   # ClientDelegator, set by start in client delegation mode

    async def start(self, system_prompt, tools, emit, fail=None) -> None:
        if self.cfg.delegation == "client":
            from .openai_client_delegation import ClientDelegator

            self._cd = ClientDelegator(self, system_prompt, tools, flat_tools(tools))
        try:
            await super().start(system_prompt, tools, emit, fail)
        except BaseException:
            if self._cd is not None:
                await self._cd.close()
            raise

    def url(self) -> str:
        return self.cfg.url or LIVE_URL

    def send_client_append(self, kind: str, delegation_id: str, content: str, event_id: str) -> None:
        """Client delegation: ``session.commentary.append`` (spoken) or ``session.thinking.append`` (silent)."""
        self.log("openai_client_append", append_type=kind, delegation_id=delegation_id, chars=len(content), event_id=event_id,
                 content=content[:600])
        self._out.put_nowait({"type": kind, "delegation_id": delegation_id, "content": content, "event_id": event_id})

    def feed_audio(self, pcm: bytes, rate: int) -> None:
        super().feed_audio(pcm, rate)
        if self._cd is not None and not self._closing:   # (client_audio): the user's audio for the hand-off
            self._cd.feed_audio(pcm, rate)

    def feed_frame(self, jpeg: bytes) -> None:
        if self._cd is not None and not self._closing:   # client delegation: the loop holds the screen, Live gets none
            self.counts["frames_in"] += 1
            self._cd.feed_frame(jpeg)
            return
        super().feed_frame(jpeg)

    def feed_tool_image(self, jpeg: bytes) -> None:
        if self._cd is not None and not self._closing:
            self.counts["tool_images_in"] = self.counts.get("tool_images_in", 0) + 1
            self._cd.feed_tool_image(jpeg)
            return
        super().feed_tool_image(jpeg)

    def tool_result(self, call_id: str, name: str, result: str) -> None:
        if self._cd is not None and self._cd.tool_result(call_id, name, result):
            return
        super().tool_result(call_id, name, result)

    def send_frames(self, moment: str) -> bool:
        return False if self._cd is not None else super().send_frames(moment)

    async def before_close(self) -> None:
        if self._cd is not None:
            await self._cd.close()
        await self._before_close_live()

    def config_event(self, system_prompt: str, tools: list[dict]) -> dict:
        c = self.cfg
        if c.delegation == "client":   # no Responses back end: the Live model only gets the delegation section
            deleg: dict[str, Any] = {"type": "client"}
            if c.ack_delay_ms is not None:
                deleg["acknowledgement_delay_ms"] = c.ack_delay_ms
            return {"type": "session.start", "session": {
                "model": c.model,
                "instructions": (system_prompt + "\n\n" + delegation_policy(tools, c.listening)
                                 if c.delegation_policy == "auto" else system_prompt),
                "audio": {"format": {"type": "audio/pcm", "rate": API_RATE}, "output": {"voice": c.voice}},
                "delegation": deleg}}
        responses: dict[str, Any] = {"model": c.reasoning_model, "tools": tools}
        if c.backend_instructions == "same":
            responses["instructions"] = system_prompt
        if c.listening:   # the server-side backend is told it does not hear, as the client backend is
            from .openai_client_delegation import NO_EAR_NOTE

            responses["instructions"] = ((responses.get("instructions") or "") + "\n\n" + NO_EAR_NOTE).strip()
        if c.reasoning_effort:
            responses["reasoning"] = {"effort": c.reasoning_effort}
        if c.parallel_tool_calls is not None:
            responses["parallel_tool_calls"] = c.parallel_tool_calls
        if c.max_output_tokens:
            responses["max_output_tokens"] = c.max_output_tokens
        session: dict[str, Any] = {
            "model": c.model,
            "instructions": (system_prompt + "\n\n" + delegation_policy(tools, c.listening)
                             if c.delegation_policy == "auto" else system_prompt),
            "audio": {"format": {"type": "audio/pcm", "rate": API_RATE}, "output": {"voice": c.voice}},
            "delegation": {"type": "responses", "responses": responses},
        }
        return {"type": "session.start", "session": session}

    def audio_event(self, b64: str) -> dict:
        return {"type": "session.input_audio.append", "audio": b64}

    def tool_output_event(self, call_id: str, output: str) -> dict:
        return {"type": "response.item.create",
                "item": {"type": "function_call_output", "call_id": call_id, "output": output}}

    def frame_event(self, parts: list[dict]) -> dict:
        # openai/types/live/response_item_create_event_param.py: item is a ResponseInputItemParam
        return {"type": "response.item.create", "item": {"type": "message", "role": "user", "content": parts}}

    def extra_tasks(self) -> list[asyncio.Task]:
        return [asyncio.create_task(self._turn_watch())]

    def check_user_turn(self, now: float) -> bool:
        """The user's turn ended: transcript deltas stopped for ``user_turn_gap_ms``. Sends the frame."""
        if self.cfg.frames and self._user_open and now - self._user_last > self.cfg.user_turn_gap_ms / 1000.0:
            self._user_open = False
            self.send_frames("user_turn_end")
            return True
        return False

    async def _before_close_live(self) -> None:
        if self.ws is None or not self._ready.is_set():
            return
        with contextlib.suppress(Exception):
            await self.ws.send(json.dumps({"type": "session.close"}))
            await asyncio.wait_for(self._closed.wait(), 5)

    async def _turn_watch(self) -> None:
        gap = self.cfg.turn_gap_ms / 1000.0
        while True:
            await asyncio.sleep(0.05)
            self.check_user_turn(time.monotonic())
            stall = self.cfg.stall_s
            if stall and self._open_resps and time.monotonic() - self._last_agent > stall and not self._stalled:
                # (lead): a backend response open with no agent output for stall_s is an infra hang
                # (gptlive calc_e2: created at 31.5 s, never completed, no error); the session fails, so the call
                # ends as infra and the runner retries it once
                self._stalled = True
                self.counts["stalls"] = self.counts.get("stalls", 0) + 1
                self.log("openai_stall", open_responses=sorted(self._open_resps), silent_s=round(time.monotonic() - self._last_agent, 1))
                if self.fail is not None:
                    await self.fail("backend response open with no agent output for %d s (stall_s)" % stall)
                return
            if self._speaking and time.monotonic() - self._last_out > gap:
                self._speaking = False
                await self.emit([TurnEnd()])

    async def _usage_seconds(self, seconds: Any, final: bool = False) -> None:
        try:
            ms = int(round(float(seconds) * 1000))
        except (TypeError, ValueError):
            return
        delta = ms - self._live_ms
        if delta > 0:
            self._live_ms = ms
            await self.emit([Usage(prompt={"AUDIO": delta}, note="live audio, 1 unit = 1 ms" + (" (final)" if final else ""))])

    async def handle(self, ev: dict) -> None:
        t = ev.get("type")
        if t == "session.output_audio.delta":
            pcm = base64.b64decode(ev.get("delta") or "")
            if pcm:
                self.counts["audio_out_bytes"] += len(pcm)
                floor = self.cfg.silence_rms
                loud = not floor or _rms16(pcm) >= floor
                if loud:
                    self._speaking, self._last_out = True, time.monotonic()
                    self._last_agent = self._last_out
                if loud or self._speaking:   # silence inside a turn is kept; silence between turns is dropped
                    await self.emit([AudioOut(pcm)])
                else:
                    self.counts["silence_dropped_bytes"] = self.counts.get("silence_dropped_bytes", 0) + len(pcm)
        elif t == "session.output_transcript.delta":
            if ev.get("delta"):
                self._speaking, self._last_out = True, time.monotonic()
                self._last_agent = self._last_out
                if self._cd is not None:
                    self._cd.on_agent_delta(ev["delta"])
                await self.emit([TextOut(ev["delta"])])
        elif t == "session.input_transcript.delta":
            self.log("openai_input_transcript", text=ev.get("delta"), start_ms=ev.get("start_ms"))
            if (ev.get("delta") or "").strip():
                self._user_open, self._user_last = True, time.monotonic()
            if self._cd is not None:
                self._cd.on_user_delta(ev.get("delta") or "")
        elif t == "session.started":
            s = ev.get("session") or {}
            self.log("openai_session_started", session_id=s.get("id"), model=s.get("model"),
                     delegation=s.get("delegation"), audio=s.get("audio"), expires_at=s.get("expires_at"))
            self._ready.set()
        elif t == "session.delegation.created":
            d = ev.get("delegation") or {}
            self.log("openai_delegation", id=d.get("id"), target=d.get("target"), response_id=d.get("response_id"),
                     offset_ms=ev.get("offset_ms"))
            if self._cd is not None and d.get("target") == "client" and d.get("id"):
                self._cd.on_created(d["id"])
        elif t in ("session.commentary.appended", "session.thinking.appended"):
            self.log("openai_client_append_ack", type=t, client_event_id=ev.get("client_event_id"),
                     start_ms=ev.get("start_ms"), end_ms=ev.get("end_ms"))
        elif t == "response.event":
            await self._responses_event(ev.get("delegation_id"), ev.get("event") or {})
        elif t == "session.usage.updated":
            await self._usage_seconds((ev.get("usage") or {}).get("seconds"))
        elif t == "session.closed":
            self.log("openai_session_closed", reason=ev.get("reason"), usage=ev.get("usage"))
            await self._usage_seconds((ev.get("usage") or {}).get("seconds"), final=True)
            self._closed.set()
        else:
            self.log("openai_event", type=t, event={k: v for k, v in ev.items() if k not in ("audio", "delta")})

    async def _responses_event(self, did: Optional[str], ev: dict) -> None:
        t = ev.get("type")
        resp = ev.get("response") or {}
        # agent output for the stall watchdog: items and response ends, never progress or keep-alive events (the
        # calc_e2_r2 hang kept the watchdog quiet; such events are counted by type in openai_closed)
        if t in ("response.created", "response.output_item.done", "response.completed", "response.failed",
                 "response.incomplete", "error"):
            self._last_agent = time.monotonic()
        else:
            key = "backend_event:" + str(t)
            self.counts[key] = self.counts.get(key, 0) + 1
        if t == "response.created":
            self._open_resps.add(resp.get("id") or did or "?")
            if did and resp.get("id"):
                self._resp_of_delegation[did] = resp["id"]
            self.counts["responses"] += 1
            self.log("openai_backend_response", delegation_id=did, response_id=resp.get("id"), status="created")
        elif t == "response.output_item.done":
            item = ev.get("item") or {}
            self._hist_add(len(json.dumps(item)))
            if item.get("type") == "function_call":
                rid = ev.get("response_id") or self._resp_of_delegation.get(did or "", did or "?")
                self.log("openai_backend_call", delegation_id=did, response_id=rid, call_id=item.get("call_id"),
                         name=item.get("name"), arguments=item.get("arguments"))
                await self._tool_call(rid, item.get("call_id"), item.get("name"), item.get("arguments"))
            elif item.get("type") in ("message", "reasoning"):
                text = "".join(str(c.get("text") or "") for c in item.get("content") or [] if isinstance(c, dict))
                self.log("openai_backend_item", delegation_id=did, item_type=item.get("type"), text=text[:2000])
        elif t in ("response.completed", "response.failed", "response.incomplete"):
            rid = resp.get("id") or self._resp_of_delegation.get(did or "", did or "?")
            self._open_resps.discard(rid)
            self._open_resps.discard(did or "?")
            u = resp.get("usage") or {}
            self.log("openai_backend_response", delegation_id=did, response_id=rid, status=t.split(".")[-1],
                     usage=u, error=resp.get("error"), incomplete=resp.get("incomplete_details"))
            if u:
                await self.emit([Usage(prompt={"TEXT": int(u.get("input_tokens") or 0)},
                                       response={"TEXT": int(u.get("output_tokens") or 0)},
                                       note=f"{self.cfg.reasoning_model} tokens, reasoning "
                                            f"{(u.get('output_tokens_details') or {}).get('reasoning_tokens')}, "
                                            f"cached {(u.get('input_tokens_details') or {}).get('cached_tokens')}")])
            if t == "response.completed":
                self._response_completed(rid)
        elif t == "error":
            self.counts["errors"] += 1
            self.log("openai_backend_error", delegation_id=did, error=redact(json.dumps(ev))[:800])
            if "response_input_buffer_full" in json.dumps(ev):
                self._history_full = True


class RealtimeSession(_Session):
    """OpenAI Realtime: one speech model with the tools."""

    def __init__(self, cfg: "OpenaiBackend", log: Callable[..., None]):
        super().__init__(cfg, log)
        self._spoke: set[str] = set()  # response ids that produced audio or transcript
        self._play_end = 0.0           # monotonic time the client finishes playing the audio sent so far
        self._play_item: Optional[str] = None   # the audio item now playing (the newest one sent)
        self._item_play: dict[str, list] = {}   # item id: [play start (monotonic), ms sent]
        self.counts["barge_ins"] = 0

    def _played(self, item_id: Optional[str], pcm_len: int) -> None:
        """Advance the playback clock by one audio delta of ``pcm_len`` bytes (24 kHz PCM16)."""
        now, dur = time.monotonic(), pcm_len / 2 / API_RATE
        self._play_end = max(self._play_end, now)
        if item_id and item_id not in self._item_play:
            self._item_play[item_id] = [self._play_end, 0.0]
        if item_id:
            self._item_play[item_id][1] += dur * 1000.0
            self._play_item = item_id
        self._play_end += dur

    async def _barge_in(self) -> None:
        """The user started speaking: if model audio may still be playing, drop it at the client and truncate."""
        now = time.monotonic()
        left = self._play_end - now
        if not self.cfg.barge_in or left <= 0.05:
            return
        self.counts["barge_ins"] += 1
        item, played = self._play_item, None
        if item and item in self._item_play:
            start, sent_ms = self._item_play[item]
            played = int(max(0.0, min(sent_ms, (now - start) * 1000.0)))
            self._out.put_nowait({"type": "conversation.item.truncate", "item_id": item, "content_index": 0,
                                  "audio_end_ms": played})
        self.log("openai_barge_in", unplayed_s=round(left, 3), item_id=item, audio_end_ms=played)
        self._play_end = now
        await self.emit([Interrupted()])

    def url(self) -> str:
        c = self.cfg
        if c.provider == "azure":
            base = (c.url or os.environ.get(c.azure_endpoint_env, "")).rstrip("/")
            if not base:
                raise RuntimeError(f"{c.azure_endpoint_env} is not set (start the bridge with --env-file)")
            scheme, _, rest = base.rpartition("://")
            base = ("ws" if scheme in ("http", "ws") else "wss") + "://" + rest   # https (the Azure form) -> wss
            if c.azure_api_version:
                return f"{base}/openai/realtime?api-version={c.azure_api_version}&deployment={c.azure_deployment}"
            return f"{base}/openai/v1/realtime?model={c.azure_deployment}"
        return f"{c.url or REALTIME_URL}?model={c.model}"

    def config_event(self, system_prompt: str, tools: list[dict]) -> dict:
        c = self.cfg
        session: dict[str, Any] = {
            "type": "realtime",
            "instructions": system_prompt,
            "output_modalities": ["audio"],
            "audio": {
                "input": {"format": {"type": "audio/pcm", "rate": API_RATE}, "turn_detection": self.turn_detection()},
                "output": {"format": {"type": "audio/pcm", "rate": API_RATE}, "voice": c.voice},
            },
            "tools": tools,
            "tool_choice": "auto",
        }
        if c.reasoning_effort:
            session["reasoning"] = {"effort": c.reasoning_effort}
        if c.parallel_tool_calls is not None:
            session["parallel_tool_calls"] = c.parallel_tool_calls
        if c.max_output_tokens:
            session["max_output_tokens"] = c.max_output_tokens
        return {"type": "session.update", "session": session}

    def turn_detection(self) -> dict:
        td: dict[str, Any] = {"type": self.cfg.vad}
        if self.cfg.frames and self.cfg.vad in ("server_vad", "semantic_vad"):
            td["create_response"] = False   # the backend sends the image, then response.create (see handle)
        return td

    def audio_event(self, b64: str) -> dict:
        return {"type": "input_audio_buffer.append", "audio": b64}

    def frame_event(self, parts: list[dict]) -> dict:
        return {"type": "conversation.item.create", "item": {"type": "message", "role": "user", "content": parts}}

    def tool_output_event(self, call_id: str, output: str) -> dict:
        return {"type": "conversation.item.create",
                "item": {"type": "function_call_output", "call_id": call_id, "output": output}}

    async def handle(self, ev: dict) -> None:
        t = ev.get("type")
        rid = ev.get("response_id") or (ev.get("response") or {}).get("id") or "?"
        if t in ("response.output_audio.delta", "response.audio.delta"):
            pcm = base64.b64decode(ev.get("delta") or "")
            if pcm:
                self.counts["audio_out_bytes"] += len(pcm)
                self._spoke.add(rid)
                self._played(ev.get("item_id"), len(pcm))
                await self.emit([AudioOut(pcm)])
        elif t in ("response.output_audio_transcript.delta", "response.audio_transcript.delta"):
            if ev.get("delta"):
                self._spoke.add(rid)
                await self.emit([TextOut(ev["delta"])])
        elif t == "response.output_item.done":
            item = ev.get("item") or {}
            if item.get("type") == "function_call":
                self.log("openai_call", response_id=rid, call_id=item.get("call_id"), name=item.get("name"),
                         arguments=item.get("arguments"))
                await self._tool_call(rid, item.get("call_id"), item.get("name"), item.get("arguments"))
        elif t == "response.function_call_arguments.done":
            await self._tool_call(rid, ev.get("call_id"), ev.get("name"), ev.get("arguments"))
        elif t == "response.done":
            resp = ev.get("response") or {}
            u = resp.get("usage") or {}
            self.counts["responses"] += 1
            self.log("openai_response_done", response_id=rid, status=resp.get("status"),
                     status_details=resp.get("status_details"), usage=u)
            events: list = []
            if rid in self._spoke:
                self._spoke.discard(rid)
                events.append(TurnEnd())
            if u:
                i, o = u.get("input_token_details") or {}, u.get("output_token_details") or {}
                prompt = {"TEXT": i.get("text_tokens") or 0, "AUDIO": i.get("audio_tokens") or 0,
                          "IMAGE": i.get("image_tokens") or 0}
                if not any(prompt.values()):
                    prompt = {"TEXT": u.get("input_tokens") or 0}
                response = {"TEXT": o.get("text_tokens") or 0, "AUDIO": o.get("audio_tokens") or 0}
                if not any(response.values()):
                    response = {"TEXT": u.get("output_tokens") or 0}
                events.append(Usage(prompt=prompt, response=response,
                                    note=f"{self.cfg.model} tokens, cached {i.get('cached_tokens')}"))
            if events:
                await self.emit(events)
            self._response_completed(rid)
        elif t in ("session.created", "session.updated"):
            s = ev.get("session") or {}
            self.log("openai_" + t.replace(".", "_"), model=s.get("model"), reasoning=s.get("reasoning"),
                     tools=[x.get("name") for x in s.get("tools") or []])
            if t == "session.updated":
                self._ready.set()
        elif t == "input_audio_buffer.speech_started" and self.cfg.barge_in:
            self.log("openai_input_audio_buffer_speech_started", audio_start_ms=ev.get("audio_start_ms"))
            await self._barge_in()
        elif t == "input_audio_buffer.speech_stopped" and self.cfg.frames and self.turn_detection().get("create_response") is False:
            self.log("openai_input_audio_buffer_speech_stopped", audio_start_ms=ev.get("audio_start_ms"))
            self.send_frames("user_turn_end")
            self._out.put_nowait(self.continue_event())   # the automatic reply is off while frames are on
        elif t in ("input_audio_buffer.speech_started", "input_audio_buffer.speech_stopped",
                   "conversation.item.input_audio_transcription.completed"):
            self.log("openai_" + t.replace(".", "_"), audio_start_ms=ev.get("audio_start_ms"),
                     transcript=ev.get("transcript"))
        elif t in ("response.created", "response.output_audio.done", "response.audio.done",
                   "response.output_audio_transcript.done", "response.audio_transcript.done", "rate_limits.updated",
                   "conversation.item.created", "conversation.item.added", "conversation.item.done",
                   "response.output_item.added", "response.content_part.added", "response.content_part.done",
                   "response.function_call_arguments.delta", "input_audio_buffer.committed",
                   "output_audio_buffer.started", "output_audio_buffer.stopped"):
            if t in ("response.output_audio_transcript.done", "response.audio_transcript.done"):
                self.log("openai_transcript_done", response_id=rid, transcript=ev.get("transcript"))
        else:
            self.log("openai_event", type=t)


class OpenaiBackend:
    """Factory and settings; one ``LiveSession`` or ``RealtimeSession`` per bridge session."""

    name = "openai"
    streaming = True
    concurrent = True

    def __init__(
        self,
        model_path: Optional[str] = None,
        protocol: str = "live",
        model: Optional[str] = None,
        reasoning_model: str = "gpt-6-astra",
        reasoning_effort: Optional[str] = "medium",
        voice: str = "marin",
        vad: str = "server_vad",
        backend_instructions: str = "same",
        delegation_policy: str = "auto",
        parallel_tool_calls: Any = None,
        max_output_tokens: Any = None,
        turn_gap_ms: Any = 800,
        url: Optional[str] = None,
        api_key_env: Optional[str] = None,
        connect_timeout_s: Any = 20,
        frames: Any = "off",
        frame_detail: str = "low",
        max_frames_per_send: Any = 1,
        user_turn_gap_ms: Any = 500,
        provider: str = "openai",
        barge_in: Any = "off",
        frame_moments: str = "user_turn_end,tool_result",
        frame_max_side: Any = 0,
        frame_quality: Any = 75,
        frame_item_budget: Any = 0,
        frame_byte_budget: Any = 0,
        silence_rms: Any = 0,
        tool_image_detail: str = "high",
        stall_s: Any = 0,
        azure_endpoint_env: str = "AZURE_OPENAI_ENDPOINT",
        azure_deployment: Optional[str] = None,
        azure_api_version: Optional[str] = None,
        delegation: str = "responses",
        client_brain: str = "azure",
        client_model: str = "gpt-6-astra",
        client_api_version: str = "preview",
        client_endpoint_env: str = "AZURE_API_BASE",
        client_key_env: str = "AZURE_API_KEY",
        client_max_steps: Any = 40,
        client_frame_window: Any = 3,
        client_frame_wait_ms: Any = 700,
        client_settle_ms: Any = 250,   # latency: was 600; counted from the last user text
        client_request_timeout_s: Any = 120,
        client_tool_timeout_s: Any = 240,
        client_price_in: Any = 10.0,
        client_price_out: Any = 50.0,
        ack_delay_ms: Any = None,
        client_audio: Any = "off",
        client_audio_max_s: Any = 30,
        client_audio_window: Any = 1,
        client_audio_floor_rms: Any = 30,
        client_audio_dump: Optional[str] = None,
        input_dump: Optional[str] = None,
        listening: str = "off",
    ):
        if protocol not in ("live", "realtime"):
            raise ValueError(f"protocol must be live or realtime, got {protocol!r}")
        if backend_instructions not in ("same", "none"):
            raise ValueError("backend_instructions must be same or none")
        if delegation not in ("responses", "client"):
            raise ValueError(f"delegation must be responses or client, got {delegation!r}")
        if delegation == "client" and protocol != "live":
            raise ValueError("delegation=client needs protocol=live")
        if client_brain != "azure":
            raise ValueError(f"client_brain must be azure, got {client_brain!r}")
        self.delegation = delegation
        self.client_brain = client_brain
        self.client_model = client_model
        self.client_api_version = client_api_version
        self.client_endpoint_env = client_endpoint_env
        self.client_key_env = client_key_env
        self.client_max_steps = int(client_max_steps)
        self.client_frame_window = int(client_frame_window)
        self.client_frame_wait_ms = float(client_frame_wait_ms or 0)
        self.client_settle_ms = float(client_settle_ms or 0)
        self.client_request_timeout_s = float(client_request_timeout_s)
        self.client_tool_timeout_s = float(client_tool_timeout_s)
        self.client_price_in = float(client_price_in)     # USD per 1M tokens, for the log only (Astra list)
        self.client_price_out = float(client_price_out)
        self.ack_delay_ms = int(ack_delay_ms) if ack_delay_ms not in (None, "") else None
        # (a music world): the user's audio to the Azure backend at each hand-off (openai_client_delegation)
        if str(client_audio).lower() not in ("1", "on", "true", "yes", "0", "off", "false", "no", ""):
            raise ValueError(f"client_audio must be on or off, got {client_audio!r}")
        self.client_audio = str(client_audio).lower() in ("1", "on", "true", "yes")
        if self.client_audio and delegation != "client":
            raise ValueError("client_audio=on needs delegation=client")
        self.client_audio_max_s = float(client_audio_max_s)
        self.client_audio_window = int(client_audio_window)
        self.client_audio_floor_rms = float(client_audio_floor_rms)
        self.client_audio_dump = client_audio_dump or None
        self.input_dump = input_dump or None   # write the audio sent upstream (24 kHz PCM16) to this dir
        # (a music world): listening=voice says, to the voice and to the backend, that only the voice hears the
        # call (delegation_policy, openai_client_delegation.NO_EAR_NOTE); off (the default) leaves every prompt as before
        if str(listening).lower() not in ("off", "voice", ""):
            raise ValueError(f"listening must be off or voice, got {listening!r}")
        self.listening = str(listening).lower() == "voice"
        if self.listening and protocol != "live":
            raise ValueError("listening=voice needs protocol=live")
        self.protocol = protocol
        self.model = model or ("gpt-live-1" if protocol == "live" else "gpt-realtime-2")
        self.reasoning_model = reasoning_model
        self.reasoning_effort = None if str(reasoning_effort).lower() in ("", "none_sent", "off") else reasoning_effort
        self.voice = voice
        self.vad = vad
        self.backend_instructions = backend_instructions
        if delegation_policy not in ("auto", "off"):
            raise ValueError("delegation_policy must be auto or off")
        self.delegation_policy = delegation_policy
        self.parallel_tool_calls = (None if parallel_tool_calls in (None, "") else
                                    str(parallel_tool_calls).lower() in ("1", "true", "yes"))
        self.max_output_tokens = int(max_output_tokens) if max_output_tokens not in (None, "") else None
        self.turn_gap_ms = float(turn_gap_ms)
        self.url = url
        if provider not in ("openai", "azure"):
            raise ValueError(f"provider must be openai or azure, got {provider!r}")
        if provider == "azure" and protocol != "realtime":
            raise ValueError("provider=azure supports protocol=realtime only")
        self.provider = provider
        self.frame_moments = frozenset(m.strip() for m in str(frame_moments).replace("+", ",").split(",") if m.strip())
        if not self.frame_moments <= {"user_turn_end", "tool_result"}:
            raise ValueError(f"frame_moments must be user_turn_end and/or tool_result, got {frame_moments!r}")
        self.frame_max_side = int(frame_max_side or 0)
        self.frame_quality = int(frame_quality)
        self.frame_item_budget = int(frame_item_budget or 0)
        self.frame_byte_budget = int(frame_byte_budget or 0)
        self.silence_rms = float(silence_rms or 0)
        if tool_image_detail not in ("low", "high", "auto"):
            raise ValueError(f"tool_image_detail must be low, high or auto, got {tool_image_detail!r}")
        self.tool_image_detail = tool_image_detail
        self.stall_s = float(stall_s or 0)   # Live: fail the session when a backend response is open this long with no output
        if str(barge_in).lower() not in ("1", "on", "true", "yes", "0", "off", "false", "no", ""):
            raise ValueError(f"barge_in must be on or off, got {barge_in!r}")
        self.barge_in = str(barge_in).lower() in ("1", "on", "true", "yes")
        if self.barge_in and protocol != "realtime":
            raise ValueError("barge_in=on needs protocol=realtime (Live has no speech-started event)")
        self.api_key_env = api_key_env or ("AZURE_OPENAI_API_KEY" if provider == "azure" else "OPENAI_API_KEY")
        self.azure_endpoint_env = azure_endpoint_env
        self.azure_deployment = azure_deployment or self.model
        self.azure_api_version = azure_api_version or None
        self.connect_timeout_s = float(connect_timeout_s)
        self.frames = str(frames).lower() in ("1", "on", "true", "yes")
        if str(frames).lower() not in ("1", "on", "true", "yes", "0", "off", "false", "no", ""):
            raise ValueError(f"frames must be on or off, got {frames!r}")
        if frame_detail not in ("low", "high", "auto"):
            raise ValueError(f"frame_detail must be low, high or auto, got {frame_detail!r}")
        self.frame_detail = frame_detail
        self.max_frames_per_send = int(max_frames_per_send)
        if self.max_frames_per_send < 1:
            raise ValueError("max_frames_per_send must be at least 1")
        self.user_turn_gap_ms = float(user_turn_gap_ms)

    def open_session(self, log: Optional[Callable[..., None]] = None) -> _Session:
        log = log or (lambda *a, **k: None)
        return LiveSession(self, log) if self.protocol == "live" else RealtimeSession(self, log)


def make_backend(model_path: Optional[str] = None, **opts: Any) -> OpenaiBackend:
    return OpenaiBackend(model_path=model_path, **opts)
