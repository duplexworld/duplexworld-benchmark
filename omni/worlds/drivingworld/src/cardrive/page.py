# C07, the page's client: the built Bay Area in a hidden browser, through web/tools/sidecar.mjs
"""Copied from NYC World, tag N13-moving-life (commit 5b96ada), src/sim/browser.py (its City); adapted for the car.

``CarPage`` starts the Node sidecar (``web/tools/sidecar.mjs``) and talks to it one JSON line each way, with a time
limit on every request; the sidecar opens the page in a hidden browser (software WebGL) on the manual clock, so the
world moves only when asked and a drive replays exactly::

 with CarPage(web) as page:
 page.start(query="seed=1&traffic=80")
 page.act("car", "start", {"spot": "market-4th"})
 page.act("car", "tool", "set_wipers", {"mode": "low"})
 page.drive(2.0) # world time; the car looked at every quarter second
 jpeg = page.picture("cabin")
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Optional


class PageError(RuntimeError):
    pass


class CarPage:
    def __init__(self, web: Path, *, node: Optional[str] = None, log: Optional[Path] = None, env: Optional[dict] = None):
        self.web = Path(web)
        self.node = node or shutil.which("node") or "node"
        self.log, self.env = log, env
        self.proc: Optional[subprocess.Popen] = None
        self._err: Any = None

    def __enter__(self) -> "CarPage":
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def _open(self) -> None:
        self._err = open(self.log, "w") if self.log else None
        self.proc = subprocess.Popen([self.node, "tools/sidecar.mjs"], cwd=self.web, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self._err or subprocess.DEVNULL, text=True, bufsize=1, env=self.env)

    def _call(self, timeout: float = 120.0, **req: Any) -> dict:
        if self.proc is None:
            self._open()
        assert self.proc and self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        box: dict = {}
        reader = threading.Thread(target=lambda: box.update(line=self.proc.stdout.readline()), daemon=True)
        reader.start()
        reader.join(timeout)
        if reader.is_alive():
            # (a late reply would answer the next request: the sidecar goes, and the page with it)
            self._kill()
            raise PageError(f"{req.get('op')}: no reply in {timeout:.0f} s")
        line = box.get("line") or ""
        if not line:
            raise PageError(f"{req.get('op')}: the sidecar stopped (see {self.log or 'its stderr'})")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise PageError(f"{req.get('op')}: {reply.get('error')}")
        return reply

    def start(self, width: int = 1280, height: int = 720, query: str = "") -> dict:
        return self._call(300.0, op="start", width=width, height=height, query=query)

    def act(self, layer: str, action: str, *args: Any, timeout: float = 180.0) -> Any:
        return self._call(timeout, op="act", layer=layer, action=action, args=list(args))["result"]

    def drive(self, seconds: float) -> dict:
        return self._call(60.0 + seconds * 20, op="drive", seconds=seconds)

    def settle(self) -> None:
        self._call(180.0, op="settle")

    def route(self) -> dict:
        """The planned route from the car on (its links' ids and coarse points) and the destination; reads only (the
 film's map)."""
        r = self._call(60.0, op="route")
        return {"ids": r.get("ids") or [], "pts": r.get("pts") or [], "dest": r.get("dest")}

    def picture(self, view: Optional[str] = None, quality: int = 85) -> bytes:
        return base64.b64decode(self._call(120.0, op="picture", view=view, quality=quality)["jpeg"])

    def _kill(self) -> None:
        if self.proc is not None:
            self.proc.kill()
            self.proc.wait(timeout=10)
            self.proc = None
        if self._err is not None:
            self._err.close()
            self._err = None

    def stop(self) -> None:
        if self.proc is None:
            return
        try:
            self._call(30.0, op="stop")
        except Exception:  # noqa: BLE001 (stopping: whatever the sidecar says, it goes)
            pass
        if self.proc is not None:
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        self._kill()
