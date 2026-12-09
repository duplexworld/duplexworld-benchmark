# the VM's desktop sound in the agent's input, like sharing a screen "with system audio"
"""Desktop sound for a desktop-VM call: what the VM plays (a video in Chrome, Shotcut's playback) reaches the agent
mixed with the user's voice, tick by tick, and is kept in the record as its own track.

In plain words: the agent used to see the shared screen but hear only the user. With this on, it also hears the
computer, the way a colleague on a video call hears a clip when you share your screen with sound.

The pieces:

- ``DesktopAudioSpec``: ``desktop.desktop_audio`` in world.yaml (a scenario turns it on with
 ``settings_overrides.desktop.desktop_audio.enabled: true``). Off by default.
- the world's ``start`` hook (``'module:function'`` in the world package), called once per call with
 ``(vm base URL, spec mapping)`` after the VM is set up: it starts the capture inside the VM and returns where the
 raw PCM stream can be read, ``{"host", "port",...}`` (anything else it returns is kept for deployment.json). The
 stream is signed 16-bit little-endian mono at 16 kHz, the agent's own input format, sent as it plays.
- ``PcmStreamTap``: reads that stream on a thread into a small buffer; the loop takes exactly one tick of it per tick
 (``take``), padding with silence when the stream is behind and dropping the oldest audio when it is more than
 ``max_lag_ms`` ahead, so the desktop sound never drifts behind the screen.
- ``mix_pcm16``: the user's chunk plus the desktop chunk (after ``gain_db``), clipped to 16 bits.

Time alignment: at tick ``k`` the agent is sent the user's chunk of tick ``k-1`` (participant lag 1). The tap's
``take`` at the start of tick ``k`` returns the desktop sound that arrived during tick ``k-1``, so both voices in the
mixed chunk cover the same 200 ms of wall time. ``sync`` (at the first tick) drops what arrived before the call.
"""

from __future__ import annotations

import math
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

import numpy as np

__all__ = [
    "DESKTOP_AUDIO_KEYS",
    "SAMPLE_RATE",
    "BYTES_PER_S",
    "DesktopAudioError",
    "DesktopAudioSpec",
    "PcmStreamTap",
    "mix_pcm16",
    "open_desktop_audio",
]

SAMPLE_RATE = 16000
BYTES_PER_S = 2 * SAMPLE_RATE  # PCM16 mono

DESKTOP_AUDIO_KEYS = {
    "enabled": "true: the VM's sound is mixed into the agent's input and kept as audio/desktop_16k.wav (default false)",
    "start": "'module:function' in the world package: (VM base URL, spec) -> {host, port, ...} of the raw PCM stream",
    "gain_db": "gain on the desktop sound before the mix (default 0.0)",
    "max_lag_ms": "the most desktop audio held back; above it the oldest is dropped (default 400)",
    "connect_timeout_s": "how long to wait for the stream to connect and send its first bytes (default 10)",
    "on_failure": "refuse: the call stops before it starts when the stream cannot be opened; silence: it goes on "
                  "with silence and the record says so (default refuse)",
    "capture": "world values passed through to the start hook (for example the VM-side port and source)",
    "text_clip": "text mode only: {enabled (default false), seconds (default 6), tools (agent tools whose result is "
                 "followed by a clip of the VM's sound, attached as an audio part, no description)}",
}


class DesktopAudioError(RuntimeError):
    """The desktop sound could not be started (the call is refused when ``on_failure`` is ``refuse``)."""


@dataclass(frozen=True)
class DesktopAudioSpec:
    enabled: bool = False
    start: Optional[str] = None
    gain_db: float = 0.0
    max_lag_ms: float = 400.0
    connect_timeout_s: float = 10.0
    on_failure: str = "refuse"
    capture: Mapping[str, Any] = field(default_factory=dict)
    text_clip: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, raw: Optional[Mapping[str, Any]]) -> "DesktopAudioSpec":
        """``desktop.desktop_audio`` as given (None or absent: off). Unknown keys and bad values raise ValueError."""
        if raw is None:
            return cls()
        if not isinstance(raw, Mapping):
            raise ValueError(f"desktop.desktop_audio must be a mapping, got {type(raw).__name__}")
        unknown = set(raw) - set(DESKTOP_AUDIO_KEYS)
        if unknown:
            raise ValueError(f"desktop.desktop_audio: unknown keys {sorted(unknown)}; known: {sorted(DESKTOP_AUDIO_KEYS)}")
        spec = cls(
            enabled=bool(raw.get("enabled", False)),
            start=str(raw["start"]) if raw.get("start") else None,
            gain_db=float(raw.get("gain_db", 0.0)),
            max_lag_ms=float(raw.get("max_lag_ms", 400.0)),
            connect_timeout_s=float(raw.get("connect_timeout_s", 10.0)),
            on_failure=str(raw.get("on_failure", "refuse")),
            capture=dict(raw.get("capture") or {}),
            text_clip=dict(raw.get("text_clip") or {}),
        )
        tc = spec.text_clip
        if set(tc) - {"enabled", "seconds", "tools"}:
            raise ValueError(f"desktop.desktop_audio.text_clip: unknown keys {sorted(set(tc) - {'enabled', 'seconds', 'tools'})}")
        if not (0 < float(tc.get("seconds", 6.0)) <= 30):
            raise ValueError("desktop.desktop_audio.text_clip.seconds must be within 0 and 30")
        if spec.on_failure not in ("refuse", "silence"):
            raise ValueError(f"desktop.desktop_audio.on_failure must be refuse or silence, got {spec.on_failure!r}")
        if not (math.isfinite(spec.gain_db) and -60.0 <= spec.gain_db <= 20.0):
            raise ValueError(f"desktop.desktop_audio.gain_db must be within -60 and 20, got {spec.gain_db}")
        if not (math.isfinite(spec.max_lag_ms) and spec.max_lag_ms >= 50.0):
            raise ValueError(f"desktop.desktop_audio.max_lag_ms must be at least 50, got {spec.max_lag_ms}")
        if not (spec.connect_timeout_s > 0):
            raise ValueError("desktop.desktop_audio.connect_timeout_s must be positive")
        if spec.enabled and not spec.start:
            raise ValueError("desktop.desktop_audio.enabled needs a start hook ('module:function' in the world package)")
        return spec

    @property
    def gain(self) -> float:
        return float(10.0 ** (self.gain_db / 20.0))

    def to_json(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "start": self.start,
            "gain_db": self.gain_db,
            "max_lag_ms": self.max_lag_ms,
            "connect_timeout_s": self.connect_timeout_s,
            "on_failure": self.on_failure,
            "capture": dict(self.capture),
            "text_clip": dict(self.text_clip),
        }


def mix_pcm16(user: Optional[bytes], desktop: Optional[bytes], gain: float = 1.0) -> bytes:
    """``user + gain * desktop`` sample by sample, clipped to 16 bits; the result has the longer input's length (the
 shorter one counts as silence past its end). Either input may be None or empty."""
    u = np.frombuffer(user or b"", dtype="<i2")
    d = np.frombuffer(desktop or b"", dtype="<i2")
    n = max(len(u), len(d))
    out = np.zeros(n, dtype=np.float64)
    out[: len(u)] += u
    if len(d):
        out[: len(d)] += d.astype(np.float64) * float(gain)
    return np.clip(np.rint(out), -32768, 32767).astype("<i2").tobytes()


def _scale_pcm16(pcm: bytes, gain: float) -> bytes:
    if gain == 1.0 or not pcm:
        return pcm
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float64) * float(gain)
    return np.clip(np.rint(x), -32768, 32767).astype("<i2").tobytes()


class PcmStreamTap:
    """A raw PCM16 stream read on its own thread; the loop takes one tick of it at a time.

 ``connect`` is a callable returning an object with ``recv(n) -> bytes`` and ``close`` (a socket by default, a
 fake in tests). ``take(n)`` always returns exactly ``n`` bytes. Thread-safe: the reader thread appends, the loop
 takes. Counts are kept for run_meta (``stats``).
 """

    def __init__(
        self,
        connect: Callable[[], Any],
        *,
        max_lag_ms: float = 400.0,
        gain: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        recv_bytes: int = 4096,
    ) -> None:
        self._connect = connect
        self._max_lag = int(BYTES_PER_S * max_lag_ms / 1000.0) // 2 * 2
        self._gain = float(gain)
        self._clock = clock
        self._recv_bytes = int(recv_bytes)
        self._buf = bytearray()
        self._clip: Optional[bytearray] = None
        self._lock = threading.Lock()
        self._conn: Any = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._first = threading.Event()
        self._eof = False
        self._error: Optional[str] = None
        self._counts = {
            "bytes_in": 0,
            "bytes_out": 0,
            "ticks": 0,
            "underrun_ticks": 0,
            "silence_bytes": 0,
            "dropped_bytes": 0,
            "nonzero_ticks": 0,
            "synced_drop_bytes": 0,
        }
        self._t_connect: Optional[float] = None
        self._t_first: Optional[float] = None
        self._t_last: Optional[float] = None

    # ------------------------------------------------------------------ lifecycle
    def start(self, timeout_s: float = 10.0) -> dict[str, Any]:
        """Connect, start the reader and wait for the first bytes; raises DesktopAudioError on failure."""
        t0 = self._clock()
        try:
            self._conn = self._connect()
        except Exception as e:  # noqa: BLE001 - reported as the start failure
            raise DesktopAudioError(f"desktop audio connect failed: {type(e).__name__}: {e}") from e
        self._t_connect = self._clock()
        self._thread = threading.Thread(target=self._run, name="desktop-audio-tap", daemon=True)
        self._thread.start()
        if not self._first.wait(timeout_s):
            self.close()
            raise DesktopAudioError(f"desktop audio sent nothing within {timeout_s} s")
        if self._error is not None and self._t_first is None:
            raise DesktopAudioError(f"desktop audio stream failed: {self._error}")
        return {"connect_s": round(self._t_connect - t0, 4), "first_bytes_s": round((self._t_first or t0) - t0, 4)}

    def _run(self) -> None:
        conn = self._conn
        try:
            while not self._stop.is_set():
                b = conn.recv(self._recv_bytes)
                if not b:
                    self._eof = not self._stop.is_set()  # our own close is not the stream ending
                    break
                now = self._clock()
                with self._lock:
                    if self._clip is not None and len(self._clip) < 30 * BYTES_PER_S:
                        self._clip.extend(b)
                    self._buf.extend(b)
                    self._counts["bytes_in"] += len(b)
                    over = len(self._buf) - self._max_lag
                    if over > 0:
                        over = over + (over & 1)
                        del self._buf[:over]
                        self._counts["dropped_bytes"] += over
                    if self._t_first is None:
                        self._t_first = now
                    self._t_last = now
                self._first.set()
        except Exception as e:  # noqa: BLE001 - the loop goes on with silence; the record says why
            if not self._stop.is_set():
                self._error = f"{type(e).__name__}: {e}"
        finally:
            self._first.set()

    def close(self) -> dict[str, Any]:
        self._stop.set()
        conn, self._conn = self._conn, None
        if conn is not None:
            for name in ("shutdown",):
                fn = getattr(conn, name, None)
                if callable(fn):
                    try:
                        fn(socket.SHUT_RDWR)
                    except Exception:  # noqa: BLE001
                        pass
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
        if self._thread is not None:
            self._thread.join(2.0)
        return self.stats()

    # ------------------------------------------------------------------ loop side
    def sync(self, keep_bytes: int = 0) -> int:
        """Drop all but the newest ``keep_bytes`` (the call's first tick: nothing from before the call)."""
        keep = max(0, int(keep_bytes)) // 2 * 2
        with self._lock:
            drop = max(0, len(self._buf) - keep)
            if drop:
                del self._buf[:drop]
            self._counts["synced_drop_bytes"] += drop
        return drop

    def clip_begin(self) -> None:
        """Text mode: start keeping every byte that arrives (up to 30 s) for one clip; the loop's ``take`` is unused."""
        with self._lock:
            self._clip = bytearray()

    def clip_end(self) -> bytes:
        """The bytes kept since ``clip_begin`` (after the gain); the clip is closed."""
        with self._lock:
            got, self._clip = bytes(self._clip or b""), None
        return _scale_pcm16(got, self._gain)

    def take(self, n_bytes: int) -> bytes:
        """Exactly ``n_bytes`` of desktop sound (after the gain): the oldest held, silence-padded when short."""
        n = int(n_bytes)
        with self._lock:
            got = bytes(self._buf[:n])
            del self._buf[: len(got)]
        short = n - len(got)
        self._counts["ticks"] += 1
        self._counts["bytes_out"] += len(got)
        if short > 0:
            self._counts["underrun_ticks"] += 1
            self._counts["silence_bytes"] += short
            got = got + bytes(short)
        out = _scale_pcm16(got, self._gain)
        if any(out):
            self._counts["nonzero_ticks"] += 1
        return out

    @property
    def held_ms(self) -> float:
        with self._lock:
            return 1000.0 * len(self._buf) / BYTES_PER_S

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._eof and self._error is None

    def stats(self) -> dict[str, Any]:
        out = dict(self._counts)
        out.update(
            eof=self._eof,
            error=self._error,
            held_ms=round(self.held_ms, 1),
            max_lag_ms=round(1000.0 * self._max_lag / BYTES_PER_S, 1),
            gain=self._gain,
        )
        return out


class _SilentTap:
    """``on_failure: silence``: the call goes on, the desktop track is silence and the record names the failure."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        self._ticks = 0

    def start(self, timeout_s: float = 0.0) -> dict[str, Any]:
        return {"silent": True, "reason": self.reason}

    def sync(self, keep_bytes: int = 0) -> int:
        return 0

    def take(self, n_bytes: int) -> bytes:
        self._ticks += 1
        return bytes(int(n_bytes))

    def clip_begin(self) -> None:
        self._clip_t0 = time.monotonic()

    def clip_end(self) -> bytes:
        return bytes(2 * int(SAMPLE_RATE * max(0.0, time.monotonic() - getattr(self, "_clip_t0", time.monotonic()))))

    def close(self) -> dict[str, Any]:
        return self.stats()

    @property
    def alive(self) -> bool:
        return False

    def stats(self) -> dict[str, Any]:
        return {"silent": True, "reason": self.reason, "ticks": self._ticks}


def _tcp_connect(host: str, port: int, timeout_s: float) -> Callable[[], Any]:
    def connect() -> socket.socket:
        s = socket.create_connection((host, int(port)), timeout=timeout_s)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.settimeout(None)
        return s

    return connect


@dataclass
class DesktopAudio:
    """One call's desktop sound: the spec, the tap and what the world's start hook reported."""

    spec: DesktopAudioSpec
    tap: Any
    report: dict[str, Any]

    @property
    def gain(self) -> float:
        return self.spec.gain

    def to_json(self) -> dict[str, Any]:
        return {"spec": self.spec.to_json(), "report": dict(self.report)}


def open_desktop_audio(
    spec: DesktopAudioSpec,
    base_url: str,
    start_hook: Optional[Callable[[str, Mapping[str, Any]], Mapping[str, Any]]],
    *,
    connect: Optional[Callable[[Mapping[str, Any]], Callable[[], Any]]] = None,
) -> Optional[DesktopAudio]:
    """Start the world's capture and connect the tap. None when the spec is off.

 ``connect`` maps the hook's endpoint to a connect callable (tests pass a fake; by default a TCP socket to
 ``host:port``). With ``on_failure: refuse`` any failure raises ``DesktopAudioError``; with ``silence`` the call
 gets a silent tap and the report names the failure.
 """
    if not spec.enabled:
        return None
    t0 = time.monotonic()
    report: dict[str, Any] = {}
    try:
        if start_hook is None:
            raise DesktopAudioError(f"desktop.desktop_audio.start {spec.start!r} names no function")
        try:
            endpoint = dict(start_hook(str(base_url), dict(spec.capture)) or {})
        except DesktopAudioError:
            raise
        except Exception as e:  # noqa: BLE001 - reported as the start failure
            raise DesktopAudioError(f"desktop audio start hook raised {type(e).__name__}: {e}") from e
        report["endpoint"] = endpoint
        if endpoint.get("sample_rate", SAMPLE_RATE) != SAMPLE_RATE or endpoint.get("channels", 1) != 1:
            raise DesktopAudioError(f"desktop audio stream must be 16 kHz mono PCM16, the hook gave {endpoint}")
        if connect is None:
            if not endpoint.get("host") or not endpoint.get("port"):
                raise DesktopAudioError(f"desktop audio start hook gave no host and port: {endpoint}")
            conn = _tcp_connect(str(endpoint["host"]), int(endpoint["port"]), spec.connect_timeout_s)
        else:
            conn = connect(endpoint)
        tap = PcmStreamTap(conn, max_lag_ms=spec.max_lag_ms, gain=spec.gain)
        report["start"] = tap.start(spec.connect_timeout_s)
    except DesktopAudioError as e:
        if spec.on_failure == "refuse":
            raise
        report["failed"] = str(e)
        tap = _SilentTap(str(e))
    report["open_s"] = round(time.monotonic() - t0, 3)
    return DesktopAudio(spec=spec, tap=tap, report=report)
