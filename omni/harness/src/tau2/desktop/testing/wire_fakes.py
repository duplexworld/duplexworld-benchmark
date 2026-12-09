# adapter test fixtures: FakeWireServer on 127.0.0.1, delay proxy, fake lane, sink, clock, sender, perception, setup
"""Fixtures named by ADAPTER Section 15: ``FakeWireServer`` (an in-process ``websockets`` server
scripted from wire JSON), ``FakeLane`` (scripted states, holds, freeze) and an injectable clock.

``wired(agent_setup)`` connects a ``CalcGeminiAdapter`` built for an agent setup (a world's own ``AgentSetup``, or
a ``FakeSetup`` over a built setup message) to them. Everything binds or connects to 127.0.0.1 only. Nothing here
talks to Gemini.
"""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from tau2.data_model.audio import AudioEncoding, AudioFormat
from tau2.orchestrator.calc_types import ActionState, Actor
from tau2.voice.audio_native.async_loop import BackgroundAsyncLoop
from tau2.voice.audio_native.gemini.calc_adapter import CalcGeminiAdapter
from tau2.voice.audio_native.gemini.host_tools import HostToolRouter

LIVE_PATH = (
    "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
PCM16K = AudioFormat(encoding=AudioEncoding.PCM_S16LE, sample_rate=16000)
JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-body" + b"\xff\xd9"
# every host a Live connection was opened to during the tests (conftest guard appends)
CONNECTED_HOSTS: list[str] = []


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def wait_until(
    pred: Callable[[], Any], timeout: float = 5.0, step: float = 0.005
) -> Any:
    """Poll ``pred`` until truthy; raise AssertionError on timeout."""
    deadline = time.monotonic() + timeout
    while True:
        value = pred()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"condition not met within {timeout} s")
        time.sleep(step)


# ======================================================================================
# FakeWireServer
# ======================================================================================


@dataclass
class FakeConn:
    ws: Any
    path: str
    remote: Any
    local: Any
    setup_text: Optional[str] = None
    frames: list[tuple[float, str]] = field(default_factory=list)
    closed: bool = False
    close_code: Optional[int] = None


class FakeWireServer:
    """Gemini Live stand-in on 127.0.0.1 that records every client frame.

 Args:
 reject: ``reject(setup_text) -> (code, reason) | None``; a tuple closes the socket instead of
 answering ``setupComplete`` (P0 rejection, e.g. 1007).
 binary: send server messages as binary frames (as Gemini does) instead of text.
 setup_reply: send ``{"setupComplete": {}}`` after an accepted setup (False to time out).
 """

    def __init__(
        self,
        *,
        reject: Optional[Callable[[str], Optional[tuple[int, str]]]] = None,
        binary: bool = True,
        setup_reply: bool = True,
    ):
        self.reject = reject
        self.binary = binary
        self.setup_reply = setup_reply
        self.conns: list[FakeConn] = []
        self._cond = threading.Condition()
        self._bg = BackgroundAsyncLoop()
        self._server: Any = None
        self.host: Optional[str] = None
        self.port: Optional[int] = None

    # lifecycle
    def start(self) -> "FakeWireServer":
        self._bg.start()
        self._bg.run_coroutine(self._start(), timeout=5)
        return self

    async def _start(self) -> None:
        self._server = await serve(self._handler, "127.0.0.1", 0, max_size=None)
        sock = next(iter(self._server.sockets))
        self.host, self.port = sock.getsockname()[:2]

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._bg.run_coroutine(self._stop(), timeout=5)
            except Exception:
                pass
        self._bg.stop()

    async def _stop(self) -> None:
        self._server.close()
        await self._server.wait_closed()

    @property
    def endpoint(self) -> str:
        return f"ws://127.0.0.1:{self.port}{LIVE_PATH}"

    # server side
    async def _handler(self, ws: Any) -> None:
        conn = FakeConn(
            ws=ws,
            path=ws.request.path,
            remote=ws.remote_address,
            local=ws.local_address,
        )
        with self._cond:
            self.conns.append(conn)
            self._cond.notify_all()
        try:
            first = await ws.recv()
            text = first.decode("utf-8") if isinstance(first, bytes) else first
            with self._cond:
                conn.setup_text = text
                self._cond.notify_all()
            verdict = self.reject(text) if self.reject else None
            if verdict is not None:
                await ws.close(verdict[0], verdict[1])
                return
            if self.setup_reply:
                await self._send(ws, {"setupComplete": {}})
            async for raw in ws:
                text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
                with self._cond:
                    conn.frames.append((time.monotonic(), text))
                    self._cond.notify_all()
        except ConnectionClosed:
            pass
        finally:
            with self._cond:
                conn.closed = True
                conn.close_code = ws.close_code
                self._cond.notify_all()

    async def _send(self, ws: Any, msg: dict) -> None:
        data = json.dumps(msg)
        await ws.send(data.encode("utf-8") if self.binary else data)

    # test side
    def conn(self, index: int = -1) -> FakeConn:
        wait_until(lambda: len(self.conns) > (index if index >= 0 else 0))
        return self.conns[index]

    def push(self, msg: dict, index: int = -1) -> None:
        """Send one server message (wire JSON) on a connection; returns after it is written."""
        ws = self.conn(index).ws
        self._bg.run_coroutine(self._send(ws, msg), timeout=5)

    def push_raw(self, data: str | bytes, index: int = -1) -> None:
        ws = self.conn(index).ws
        self._bg.run_coroutine(ws.send(data), timeout=5)

    def close_conn(self, code: int, reason: str = "", index: int = -1) -> None:
        ws = self.conn(index).ws
        self._bg.run_coroutine(ws.close(code, reason), timeout=5)

    def abort_conn(self, index: int = -1) -> None:
        """Drop the TCP connection without a close frame (the client sees 1006)."""
        ws = self.conn(index).ws
        self._bg.loop.call_soon_threadsafe(ws.transport.abort)

    def frames(self, index: int = -1) -> list[tuple[float, str]]:
        with self._cond:
            return list(self.conn(index).frames)

    def messages(self, index: int = -1) -> list[dict]:
        """Parsed client messages after the setup, in arrival order."""
        return [json.loads(text) for _, text in self.frames(index)]

    def tool_responses(self, index: int = -1) -> list[dict]:
        """Every FunctionResponse sent, in order."""
        out = []
        for msg in self.messages(index):
            for fr in (msg.get("toolResponse") or {}).get("functionResponses", []):
                out.append(fr)
        return out

    def responses_for(self, call_id: str, index: int = -1) -> list[dict]:
        return [fr for fr in self.tool_responses(index) if fr.get("id") == call_id]

    def wait_for(self, pred: Callable[[], Any], timeout: float = 5.0) -> Any:
        return wait_until(pred, timeout)


@contextmanager
def fake_server(**kwargs: Any) -> Iterator[FakeWireServer]:
    server = FakeWireServer(**kwargs).start()
    try:
        yield server
    finally:
        server.stop()


class DelayProxy:
    """TCP proxy on 127.0.0.1 that delays the server-to-client direction by ``delay_s`` (pong delay).

 Order is kept: each chunk is written at its arrival time plus the delay current at arrival.
 """

    def __init__(self, target_port: int, delay_s: float = 0.0):
        self.target_port = target_port
        self.delay_s = delay_s
        self._bg = BackgroundAsyncLoop()
        self._server: Any = None
        self.port: Optional[int] = None

    def start(self) -> "DelayProxy":
        self._bg.start()
        self._bg.run_coroutine(self._start(), timeout=5)
        return self

    async def _start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    def stop(self) -> None:
        async def _close() -> None:
            self._server.close()

        try:
            self._bg.run_coroutine(_close(), timeout=5)
        except Exception:
            pass
        self._bg.stop()

    def endpoint(self) -> str:
        return f"ws://127.0.0.1:{self.port}{LIVE_PATH}"

    async def _handle(self, c_reader, c_writer) -> None:
        s_reader, s_writer = await asyncio.open_connection(
            "127.0.0.1", self.target_port
        )

        async def upstream() -> None:
            try:
                while data := await c_reader.read(65536):
                    s_writer.write(data)
                    await s_writer.drain()
            except Exception:
                pass
            finally:
                s_writer.close()

        async def downstream() -> None:
            queue: asyncio.Queue = asyncio.Queue()

            async def writer() -> None:
                while True:
                    due, data = await queue.get()
                    if data is None:
                        break
                    delay = due - asyncio.get_running_loop().time()
                    if delay > 0:
                        await asyncio.sleep(delay)
                    c_writer.write(data)
                    await c_writer.drain()

            task = asyncio.create_task(writer())
            try:
                while data := await s_reader.read(65536):
                    queue.put_nowait(
                        (asyncio.get_running_loop().time() + self.delay_s, data)
                    )
            except Exception:
                pass
            finally:
                queue.put_nowait((0.0, None))
                try:
                    await task
                except Exception:
                    pass
                c_writer.close()

        await asyncio.gather(upstream(), downstream())


# ======================================================================================
# Harness fakes (interfaces.py protocols)
# ======================================================================================


class FakeClock:
    """EpisodeClock on time.monotonic (owns_clock True)."""

    owns_clock = True

    def __init__(self) -> None:
        self.episode_t0 = time.monotonic()

    def now(self) -> float:
        return time.monotonic() - self.episode_t0


class FakeSink:
    """EventSink that records every post, thread-safe."""

    def __init__(self) -> None:
        self.posts: list[tuple[float, str, dict, str]] = []
        self._lock = threading.Lock()

    def post(self, t_mono: float, kind: str, payload: Any, *, source: str) -> None:
        with self._lock:
            self.posts.append((t_mono, kind, dict(payload), source))

    def of(self, kind: str) -> list[dict]:
        with self._lock:
            return [p for _, k, p, _ in self.posts if k == kind]

    def kinds(self) -> list[str]:
        with self._lock:
            return [k for _, k, _, _ in self.posts]

    def stamped(self, kind: str) -> list[tuple[float, dict]]:
        with self._lock:
            return [(t, p) for t, k, p, _ in self.posts if k == kind]


@dataclass(eq=False)
class FakeActionRecord:
    """Mirror of the C-7 ActionRecord dataclass (orchestrator/action_executor.py)."""

    action_id: str
    actor: Actor
    call_id: Optional[str]
    name: str
    args: dict
    source: str
    t_issued: float
    session_gen: int = 0
    t_submitted: Optional[float] = None
    lane_seq: Optional[int] = None
    held_until: Optional[float] = None
    held_by_request: Optional[str] = None
    hold_capped: bool = False
    state: ActionState = ActionState.QUEUED
    t_started: Optional[float] = None
    t_completed: Optional[float] = None
    t_cancel_requested: Optional[float] = None
    cancel_source: Optional[str] = None
    orphan_reason: Optional[str] = None
    t_result_sent: Optional[float] = None
    result: Optional[dict] = None
    error: Optional[str] = None
    error_code: Optional[str] = None
    state_after: Optional[dict] = None
    cells_changed: Optional[list] = None
    healed: Optional[dict] = None
    effect_unknown: bool = False
    http_status: Optional[int] = None
    vm_rc: Optional[int] = None
    vm_stderr_tail: Optional[str] = None
    exec_ms: Optional[float] = None
    lane_wait_ms: Optional[float] = None
    delivery_lag_ms: Optional[float] = None
    duplicate_of: Optional[str] = None


@dataclass
class FakeCancelReport:
    cancelled: list
    cancelled_by_server: list
    already_applied: list


class FakeLane:
    """Scripted InputLane: the test moves records with ``start``, ``complete``, ``freeze``.

 Callbacks fire outside the lock, in the thread that caused the transition (the test thread
 plays the lane worker T2). ``cancel_pending`` runs ``during_cancel_pending`` (if set) after it
 built its report and before it returns, which is how a test lands a completion inside it.
 """

    def __init__(self, clock: FakeClock, server_cancel_window_s: float = 15.0):
        self.clock = clock
        self.window = server_cancel_window_s
        self.records: dict[str, FakeActionRecord] = {}
        self.order: list[str] = []
        self.callbacks: list[tuple[str, Callable]] = []
        self.callback_errors: list[tuple[str, BaseException]] = []
        self.server_cancels: list[tuple[float, FakeActionRecord]] = []
        self.cancel_calls: list[tuple[list, str, float]] = []
        self.cancel_pending_calls: list[tuple[Any, str, float]] = []
        self.frozen = False
        self.during_cancel_pending: Optional[Callable[[], None]] = None
        self.ops: list[
            tuple[str, Any]
        ] = []  # call order of submit / cancel / cancel_pending
        self._lock = threading.RLock()
        self._seq = 0

    # protocol: InputLane
    def start(self) -> None:
        return None

    def submit(self, rec: FakeActionRecord) -> FakeActionRecord:
        fire = False
        with self._lock:
            self.ops.append(("submit", rec.call_id))
            rec.t_submitted = self.clock.now()
            self.records[rec.call_id] = rec
            self.order.append(rec.call_id)
            if self.frozen:
                rec.state = ActionState.ORPHANED
                rec.cancel_source = "frozen"
                rec.orphan_reason = "frozen"
                fire = True
        if fire:
            self.fire(rec)
        return rec

    def cancel(self, call_ids: list, source: str, t_mono: float) -> list:
        fired, touched = [], []
        with self._lock:
            self.ops.append(("cancel", tuple(call_ids)))
            self.cancel_calls.append((list(call_ids), source, t_mono))
            for cid in call_ids:
                rec = self.records.get(cid)
                if rec is None:
                    continue
                touched.append(rec)
                if source == "server":
                    self.server_cancels.append((t_mono, rec))
                if rec.state == ActionState.QUEUED:
                    rec.state = ActionState.CANCELLED
                    rec.cancel_source = source
                    rec.t_cancel_requested = t_mono
                    fired.append(rec)
                elif rec.state == ActionState.STARTED:
                    rec.cancel_source = source
                    rec.t_cancel_requested = t_mono
                elif rec.state in (ActionState.COMPLETED, ActionState.FAILED):
                    rec.state = ActionState.CANCEL_LATE
                    rec.cancel_source = source
                    rec.t_cancel_requested = t_mono
                    fired.append(rec)
        for rec in fired:
            self.fire(rec)
        return touched

    def cancel_pending(
        self, actor: Any, source: str, t_mono: float
    ) -> FakeCancelReport:
        fired = []
        with self._lock:
            self.ops.append(("cancel_pending", None))
            self.cancel_pending_calls.append((actor, source, t_mono))
            cancelled, already = [], []
            for cid in self.order:
                rec = self.records[cid]
                if rec.actor != Actor.AGENT:
                    continue
                if rec.state == ActionState.QUEUED:
                    rec.state = ActionState.CANCELLED
                    rec.cancel_source = source
                    rec.t_cancel_requested = t_mono
                    cancelled.append(rec)
                    fired.append(rec)
                elif rec.state == ActionState.STARTED and rec.cancel_source != "server":
                    # a started action the server already cancelled is reported there instead
                    rec.cancel_source = source
                    rec.t_cancel_requested = t_mono
                    already.append(rec)
            by_server = [
                r for tc, r in self.server_cancels if 0 <= t_mono - tc <= self.window
            ]
        if self.during_cancel_pending is not None:
            hook, self.during_cancel_pending = self.during_cancel_pending, None
            hook()
        for rec in fired:
            self.fire(rec)
        return FakeCancelReport(cancelled, by_server, already)

    def on_terminal(self, callback: Callable, *, name: str) -> None:
        self.callbacks.append((name, callback))

    def arm_hold(self, rule: Any) -> Any:
        raise NotImplementedError("holds are not scripted in the adapter tests")

    def disarm_hold(self, request_id: str) -> None:
        raise NotImplementedError

    def update_hold(
        self, request_id, action_id, *, played_end, release_now, t_mono
    ) -> float:
        raise NotImplementedError

    def freeze(self, actors: set, reason: str) -> None:
        with self._lock:
            self.frozen = True

    def views(self) -> list:
        return []

    def quiesce(self, timeout_s: float) -> Any:
        raise NotImplementedError

    def close(self, timeout_s: float) -> None:
        return None

    @property
    def vm_suspect(self) -> bool:
        return False

    # scripting
    def fire(self, rec: FakeActionRecord) -> None:
        for name, cb in self.callbacks:
            try:
                cb(rec)
            except BaseException as e:  # the real lane isolates each callback (C-7)
                self.callback_errors.append((name, e))

    def start_action(self, call_id: str) -> FakeActionRecord:
        with self._lock:
            rec = self.records[call_id]
            assert rec.state == ActionState.QUEUED, rec.state
            rec.state = ActionState.STARTED
            self._seq += 1
            rec.lane_seq = self._seq
            rec.t_started = self.clock.now()
        return rec

    def complete(
        self,
        call_id: str,
        ok: bool = True,
        error_code: Optional[str] = None,
        effect_unknown: bool = False,
    ) -> FakeActionRecord:
        with self._lock:
            rec = self.records[call_id]
            if rec.state == ActionState.QUEUED:
                rec.state = ActionState.STARTED
                rec.t_started = self.clock.now()
            assert rec.state == ActionState.STARTED, rec.state
            rec.t_completed = self.clock.now()
            rec.error_code = None if ok else error_code
            rec.effect_unknown = effect_unknown
            if rec.t_cancel_requested is not None:
                rec.state = ActionState.CANCEL_LATE
            else:
                rec.state = ActionState.COMPLETED if ok else ActionState.FAILED
        self.fire(rec)
        return rec


class FakeSender:
    """AgentFrameSender that records what the adapter asks of it."""

    def __init__(self) -> None:
        self.completed: list[tuple[float, str, str]] = []
        self.refreshes: list[tuple[float, str]] = []

    def notify_completed(self, t_mono: float, actor: str, action_id: str) -> None:
        self.completed.append((t_mono, actor, action_id))

    def set_dense_window(self, t_from: float, t_to: float, reason: str) -> None:
        return None

    def claim_next_free_slot(self, t_ready: float, call_id: str) -> float:
        return t_ready

    def request_live_refresh(self, t_after: float, call_id: str) -> None:
        self.refreshes.append((t_after, call_id))

    def decide(self, t_slot: float) -> Any:
        return None

    def reanchor(self, t_mono: float) -> None:
        return None


class FakePerception:
    """PerceptionExecutor that only records submissions and cancels."""

    def __init__(self) -> None:
        self.submitted: list[tuple[str, str, dict, float]] = []
        self.cancelled: list[tuple[str, float]] = []

    def start(self) -> None:
        return None

    def submit(self, call_id: str, name: str, args: Any, t_call: float) -> None:
        self.submitted.append((call_id, name, dict(args), t_call))

    def cancel(self, call_id: str, t_mono: float) -> bool:
        self.cancelled.append((call_id, t_mono))
        return True

    def close(self, timeout_s: float) -> dict:
        return {"dropped": []}


class FakeArtifacts:
    """ArtifactWriter that keeps every put in memory."""

    def __init__(self) -> None:
        self.puts: list[tuple[str, bytes, str]] = []

    def start(self) -> None:
        return None

    def put(self, relpath: str, data: Any, mode: str) -> None:
        self.puts.append((relpath, data, mode))

    def close(self, timeout_s: float) -> dict:
        return {"n": len(self.puts)}


@dataclass(frozen=True)
class FakeSetup:
    """ADAPTER Section 4 ``AgentSetup`` fields the adapter reads, over a real built setup (``setup``, the message a
 world's call sends). The default action tools are the spreadsheet worlds' write tools."""

    label: str
    setup: Any
    frames_enabled: bool
    perception_tools: frozenset
    action_tools: frozenset = frozenset(
        {
            "write_range",
            "fill_down",
            "sort_range",
            "add_sheet",
            "show_sheet",
            "rename_sheet",
            "save_workbook",
        }
    )
    host_tools: frozenset = frozenset({"cancel_pending"})
    ack_policy: str = "interim_ack"
    delivery_path: str = "V"
    path_f_variant: str = "plain"
    perception_behavior: str = "BLOCKING"
    perception_scheduling: Optional[str] = None

    def bundle_setup(self) -> Any:
        return self.setup


@dataclass
class Rig:
    adapter: CalcGeminiAdapter
    server: FakeWireServer
    lane: FakeLane
    sink: FakeSink
    clock: FakeClock
    sender: FakeSender
    perception: FakePerception
    artifacts: FakeArtifacts

    def call(self, name: str, call_id: str, args: Optional[dict] = None) -> None:
        """Push one toolCall with one function call (Section 11 wire shape)."""
        self.server.push(
            {
                "toolCall": {
                    "functionCalls": [{"id": call_id, "name": name, "args": args or {}}]
                }
            }
        )

    def wait_registry(self, call_id: str, timeout: float = 5.0) -> None:
        wait_until(lambda: self.adapter.registry_state(call_id) is not None, timeout)


@contextmanager
def wired(
    agent_setup: Any,
    *,
    server_kwargs: Optional[dict] = None,
    adapter_kwargs: Optional[dict] = None,
    tick_duration_ms: int = 200,
) -> Iterator[Rig]:
    """A connected CalcGeminiAdapter for ``agent_setup`` over a FakeWireServer with the fake harness bound."""
    with fake_server(**(server_kwargs or {})) as server:
        clock = FakeClock()
        sink = FakeSink()
        lane = FakeLane(clock)
        sender = FakeSender()
        perception = FakePerception()
        artifacts = FakeArtifacts()
        adapter = CalcGeminiAdapter(
            tick_duration_ms=tick_duration_ms,
            audio_format=PCM16K,
            agent_setup=agent_setup,
            send_audio_instant=False,
            transport="wire",
            endpoint=server.endpoint,
            api_key="test-key",
            **(adapter_kwargs or {}),
        )
        adapter.bind(
            lane=lane,
            router=HostToolRouter(lane, agent_setup.host_tools),
            perception=perception,
            sender=sender,
            clock=clock,
            sink=sink,
            record_factory=FakeActionRecord,
            artifacts=artifacts,
        )
        adapter.connect("ignored prompt", [])
        try:
            yield Rig(adapter, server, lane, sink, clock, sender, perception, artifacts)
        finally:
            adapter.disconnect()


# ======================================================================================
# Race helpers
# ======================================================================================


class SendGate:
    """Suspend the adapter's client frames whose text matches ``pred`` inside ``ws.send``.

 The frame is held after the sending claim and after the send lock was taken, exactly where a
 slow socket would hold it; ``release`` lets it (and everything queued behind it) go.
 """

    def __init__(self, rig: "Rig", pred: Callable[[str], bool]):
        self._loop = rig.adapter._bg_loop.loop
        ws = rig.adapter.wire.session._ws
        self._event = asyncio.Event()
        self.entered = threading.Event()
        original = ws.send

        async def gated(message: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(message, str) and pred(message) and not self._event.is_set():
                self.entered.set()
                await self._event.wait()
            return await original(message, *args, **kwargs)

        ws.send = gated

    def wait_entered(self, timeout: float = 5.0) -> None:
        assert self.entered.wait(timeout), "the gated frame was never sent"

    def release(self) -> None:
        self._loop.call_soon_threadsafe(self._event.set)


def response_matcher(
    call_id: str, status: Optional[str] = None
) -> Callable[[str], bool]:
    """Match the client frame of a toolResponse for ``call_id`` (and a given status)."""

    def pred(text: str) -> bool:
        if '"toolResponse"' not in text:
            return False
        fr = json.loads(text)["toolResponse"]["functionResponses"][0]
        if fr.get("id") != call_id:
            return False
        body = fr["response"].get("output") or fr["response"].get("error") or {}
        return status is None or body.get("status") == status

    return pred


def on_loop(rig: "Rig", fn: Callable[[], Any]) -> Any:
    """Run ``fn`` on the adapter loop (as if from the receive task) and return its value."""

    async def _run() -> Any:
        return fn()

    return rig.adapter._bg_loop.run_coroutine(_run(), timeout=5)


def inject(rig: "Rig", msg: dict) -> None:
    """Process ``msg`` as if the receive loop had just read it (synchronously, on the loop)."""
    rig.adapter.wire._on_message(rig.clock.now(), msg)


def kind_payloads(rig: "Rig", kind: str) -> list[dict]:
    return rig.sink.of(kind)
