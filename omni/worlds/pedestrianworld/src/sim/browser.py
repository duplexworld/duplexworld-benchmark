# Pedestrian world's City, the JSON-lines client of the call sidecar (web/tools/sidecar.mjs); ported from the original Midtown world's src/sim/browser.py at commit 54db5cd , cut down
"""Talk to the city sidecar (``web/tools/sidecar.mjs``) over stdin and stdout, one JSON object per line.

In plain words: the 3D city runs in a hidden browser; this is the remote control. Every request that changes the world
is written to an op log with the tick it happened at (``ops``), so a replay can press the same buttons at the same
moments and get the same world back.
"""
from __future__ import annotations

import base64
import collections
import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any, Optional

START_TIMEOUT_S = 300.0
CALL_TIMEOUT_S = 120.0
STDERR_TAIL = 2000
TICK_HZ = 24          # the sidecar's one tick, 1/24 s
CHANGES = ("walk_path", "walk_stop", "place", "close", "boards")   # ops that change the world (logged with their tick)


class CityError(RuntimeError):
    """The sidecar refused a request, timed out or stopped."""


class City:
    kind = "browser"

    def __init__(self, node: str, web: Path, stderr_path: Optional[Path] = None, env: Optional[dict] = None):
        self._stderr_path = Path(stderr_path) if stderr_path else None
        self._stderr_file = open(self._stderr_path, "ab") if self._stderr_path else None
        self._tail: collections.deque = collections.deque(maxlen=200)
        self._proc = subprocess.Popen([node, "tools/sidecar.mjs"], cwd=str(web), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=self._stderr_file or subprocess.PIPE, text=True, bufsize=1,
                                      env={**os.environ, **(env or {})})
        if self._stderr_file is None:
            threading.Thread(target=self._drain, daemon=True).start()
        self._lock = threading.Lock()
        self.tick = 0
        self.ops: list[dict] = []     # every world-changing op: {tick, op, ...}

    def _drain(self) -> None:
        for line in iter(self._proc.stderr.readline, ""):
            self._tail.append(line[-STDERR_TAIL:])

    def stderr_tail(self) -> str:
        if self._stderr_path is not None:
            try:
                with open(self._stderr_path, "rb") as f:
                    f.seek(max(0, f.seek(0, 2) - STDERR_TAIL))
                    return f.read().decode("utf-8", "replace")
            except OSError as e:
                return f"(cannot read {self._stderr_path}: {e})"
        return "".join(self._tail)[-STDERR_TAIL:]

    def _call(self, timeout: float, **req: Any) -> dict:
        with self._lock:
            if self._proc.poll() is not None:
                raise CityError(f"sidecar stopped ({self._proc.returncode}): {self.stderr_tail()}")
            self._proc.stdin.write(json.dumps(req) + "\n")
            self._proc.stdin.flush()
            box: dict = {}
            th = threading.Thread(target=lambda: box.setdefault("line", self._proc.stdout.readline()), daemon=True)
            th.start()
            th.join(timeout)
            line = box.get("line")
            if not line:
                raise CityError(f"{req.get('op')}: no reply within {timeout:.0f} s; stderr: {self.stderr_tail()[-400:]}")
            reply = json.loads(line)
            if not reply.get("ok"):
                raise CityError(f"{req.get('op')}: {reply.get('error')}")
            if isinstance(reply.get("tick"), int):
                self.tick = reply["tick"]
            if req.get("op") in CHANGES:
                self.ops.append({"tick": self.tick, **{k: v for k, v in req.items()}})
            return reply

    # ---- requests
    def start(self, width: int = 1280, height: int = 720, query: str = "") -> dict:
        return self._call(START_TIMEOUT_S, op="start", width=width, height=height, query=query)

    def where(self) -> dict:
        return self._call(CALL_TIMEOUT_S, op="where")

    def view(self, mode: str) -> dict:
        return self._call(CALL_TIMEOUT_S, op="view", mode=mode)

    def place(self, x: float, z: float, heading: float) -> dict:
        return self._call(CALL_TIMEOUT_S, op="place", x=float(x), z=float(z), heading=float(heading))

    def walk_path(self, points: list) -> dict:
        return self._call(CALL_TIMEOUT_S, op="walk_path", points=list(points))

    def walk_stop(self) -> dict:
        return self._call(CALL_TIMEOUT_S, op="walk_stop")

    def run(self, n: int, *, rows: bool = True, digest: bool = True, shots: Optional[list] = None,
            folder: Optional[Path] = None, quality: int = 95) -> dict:
        """``n`` ticks of 1/24 s; ``shots`` (1-based ticks of this request) take a picture each, written into ``folder``
 (a replay) or returned as JPEG bytes in ``pics[i]["jpeg"]``."""
        req: dict = {"op": "tick", "n": int(n), "rows": rows, "digest": digest, "shots": list(shots or []), "quality": int(quality)}
        if folder is not None:
            req["dir"] = str(folder)
        r = self._call(CALL_TIMEOUT_S + n * 2.0, **req)
        for p in r.get("pics") or []:
            if "jpeg" in p:
                p["jpeg"] = base64.b64decode(p["jpeg"])
        return r

    def picture(self, quality: int = 95) -> dict:
        r = self._call(CALL_TIMEOUT_S, op="picture", quality=int(quality))
        r["jpeg"] = base64.b64decode(r["jpeg"])
        return r

    def signal(self, slot: int) -> dict:
        return self._call(CALL_TIMEOUT_S, op="signal", slot=int(slot))

    def close(self, closure_id: str, a, b, half_width: float = 0.6) -> dict:
        return self._call(CALL_TIMEOUT_S, op="close", id=str(closure_id), a=list(a), b=list(b), half_width=float(half_width))

    def boards(self, boards: list) -> dict:
        return self._call(CALL_TIMEOUT_S, op="boards", boards=list(boards))

    def stop(self) -> None:
        try:
            if self._proc.poll() is None:
                self._call(30.0, op="stop")
        except CityError:
            pass
        finally:
            if self._proc.poll() is None:
                self._proc.kill()
            self._proc.wait(timeout=10)
            if self._stderr_file is not None and not self._stderr_file.closed:
                self._stderr_file.close()
