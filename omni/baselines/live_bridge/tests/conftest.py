"""Bridge fixtures: start ``python -m live_bridge.server`` (fake backend, scripted Luna) in the model env.

The tests themselves run in the harness env, because they drive the bridge with the harness's own client
(``LiveWireSession``, ``GeminiWireProvider``, ``CalcGeminiAdapter``):

 cd baselines
 PYTHONNOUSERSITE=1 TMPDIR=var/tmp \\
 var/envs/tau2av/bin/python -s -m pytest live_bridge/tests -q

``LIVE_BRIDGE_PYTHON`` names the bridge's interpreter (default: the minicpmo env). The Azure variables are
removed from the bridge's environment, so no test can reach Luna.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import pytest

OMNI = Path(__file__).resolve().parents[2]
BRIDGE_PY = os.environ.get("LIVE_BRIDGE_PYTHON", "var/envs/minicpmo/bin/python")
LIVE_PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
TEST_KEY = "not-a-real-key-7f3a9c"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Bridge:
    port: int
    proc: subprocess.Popen
    log_dir: Path
    stdout_path: Path

    @property
    def endpoint(self) -> str:
        return f"ws://127.0.0.1:{self.port}{LIVE_PATH}"

    def health(self) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/healthz", timeout=2) as r:
            return json.loads(r.read())

    def session_logs(self) -> list[list[dict]]:
        out = []
        for p in sorted(self.log_dir.glob("*.jsonl")):
            out.append([json.loads(line) for line in p.read_text().splitlines() if line.strip()])
        return out

    def wait_closed(self, n_sessions: int, timeout: float = 15.0) -> list[list[dict]]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            logs = self.session_logs()
            if len(logs) >= n_sessions and all(any(r["kind"] == "close" for r in s) for s in logs[:n_sessions]):
                return logs
            time.sleep(0.1)
        raise AssertionError(f"{n_sessions} closed session logs not found in {self.log_dir}")


@contextmanager
def run_bridge(tmp_path: Path, *extra: str, stub: bool = True) -> Iterator[Bridge]:
    port = free_port()
    log_dir = tmp_path / "bridge_logs"
    stdout_path = tmp_path / "bridge_stdout.log"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AZURE", "OPENAI", "CALC_LUNA"))}
    env["PYTHONNOUSERSITE"] = "1"
    cmd = [BRIDGE_PY, "-s", "-m", "live_bridge.server", "--backend", "fake", "--host", "127.0.0.1",
           "--port", str(port), "--log-dir", str(log_dir), *(("--luna-stub",) if stub else ()), *extra]
    with open(stdout_path, "w") as out:
        proc = subprocess.Popen(cmd, cwd=OMNI, env=env, stdout=out, stderr=subprocess.STDOUT)
    bridge = Bridge(port, proc, log_dir, stdout_path)
    try:
        end = time.monotonic() + 60
        while True:
            if proc.poll() is not None:
                raise AssertionError(f"bridge exited: {stdout_path.read_text()[-2000:]}")
            try:
                if bridge.health().get("ok"):
                    break
            except OSError:
                pass
            if time.monotonic() > end:
                raise AssertionError("bridge not ready in 60 s")
            time.sleep(0.2)
        yield bridge
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)


@pytest.fixture
def bridge(tmp_path: Path) -> Iterator[Bridge]:
    with run_bridge(tmp_path, "--backend-opt", 'tool_args={"text": "hi"}') as b:
        yield b
