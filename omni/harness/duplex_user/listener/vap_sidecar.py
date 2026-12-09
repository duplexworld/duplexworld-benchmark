# the VAP "ears" sidecar on 127.0.0.1 (CPU only), fed by the call's own growing PCM files
"""VAP sidecar: one HTTP server on 127.0.0.1, one VAP engine per call session.

Run from the maai venv (see start_sidecar.sh). It never binds anything but 127.0.0.1 and never touches the GPU.

How audio gets here: the harness already appends every tick of the call's audio to two raw files in the record
(``<calc>/audio/agent_played_24k.pcm``, 24 kHz s16le, exactly what the user heard; ``<calc>/audio/user_16k.pcm``,
16 kHz s16le, what the user said), flushed per tick. A session tails both files, aligns them (both start at call
time 0), resamples the agent to 16 kHz and feeds VAP frame by frame (MaAI, 12.5 Hz, 80 ms frames). Nothing in the
harness's audio path changes.

API (JSON):
 POST /session {"calc_dir": str, "sid": str} -> {"ok": true}
 GET /cues?sid=S[&upto=T][&wait=W] -> the newest frame with t <= T (or the newest),
 waiting at most W s (default 0) for the engine to reach T; plus "behind_s" (audio time not yet processed)
 POST /close {"sid": str}
 GET /healthz

Cue fields (all 0 to 1; t in call seconds; channel 1 = agent, channel 2 = user):
 p_bc the user's backchannel chance now (MaAI bc head)
 p_turn_end the user is the next speaker within 0 to 600 ms (VAP p_now of the user)
 p_cutin the user is the next speaker 600 to 2000 ms ahead (VAP p_future of the user): a hold-free moment
 vad_agent, vad_user, step_ms
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.environ.setdefault("OMP_NUM_THREADS", "4")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402

from vap_engine import VapEngine, resample_to_16k  # noqa: E402

AGENT = "audio/agent_played_24k.pcm"
USER = "audio/user_16k.pcm"


class Session:
    def __init__(self, sid: str, calc_dir: Path, engine: VapEngine, log_dir: Path) -> None:
        self.sid, self.calc = sid, Path(calc_dir)
        self.engine = engine
        self.engine.reset()
        self.frames: list[dict] = []
        self.a_off = 0  # bytes read
        self.u_off = 0
        self.a_buf = np.zeros(0, np.int16)  # 24 kHz, read but not yet resampled
        self.u_buf = np.zeros(0, np.int16)
        self.cv = threading.Condition()
        self.stop = False
        self.t_fed = 0.0
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log = open(log_dir / f"{sid}.cues.jsonl", "w")
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _read(self, rel: str, off: int) -> tuple[bytes, int]:
        p = self.calc / rel
        if not p.exists():
            return b"", off
        with open(p, "rb") as f:
            f.seek(off)
            b = f.read()
        b = b[: len(b) - (len(b) % 2)]
        return b, off + len(b)

    def _run(self) -> None:
        while not self.stop:
            ab, self.a_off = self._read(AGENT, self.a_off)
            ub, self.u_off = self._read(USER, self.u_off)
            if ab:
                self.a_buf = np.concatenate([self.a_buf, np.frombuffer(ab, np.int16)])
            if ub:
                self.u_buf = np.concatenate([self.u_buf, np.frombuffer(ub, np.int16)])
            # aligned 16 kHz seconds available on both tracks, in whole 80 ms frames (1920 agent / 1280 user samples)
            n_frames = min(len(self.a_buf) // 1920, len(self.u_buf) // 1280, 3)  # small batches: cues publish as they come
            if n_frames == 0:
                time.sleep(0.04)
                continue
            a = resample_to_16k(self.a_buf[: n_frames * 1920], 24000)
            u = self.u_buf[: n_frames * 1280].astype(np.float32) / 32768.0
            self.a_buf, self.u_buf = self.a_buf[n_frames * 1920:], self.u_buf[n_frames * 1280:]
            a = a[: len(u)] if len(a) >= len(u) else np.pad(a, (0, len(u) - len(a)))
            out = self.engine.feed(a, u)
            with self.cv:
                for r in out:
                    r.pop("raw", None)
                    cue = {
                        "t": round(r["t"], 3), "p_bc": r["p_bc_user"], "p_turn_end": r["p_now"],
                        "p_cutin": r["p_future"], "vad_agent": r["vad_agent"], "vad_user": r["vad_user"],
                        "step_ms": round(r["step_ms"], 1),
                    }
                    self.frames.append(cue)
                    self.log.write(json.dumps(cue) + "\n")
                self.t_fed = len(self.frames) / self.engine.frame_hz
                self.log.flush()
                self.cv.notify_all()

    def cue(self, upto: float | None, wait: float) -> dict:
        deadline = time.monotonic() + wait
        with self.cv:
            while upto is not None and self.t_fed < upto and time.monotonic() < deadline:
                self.cv.wait(timeout=max(0.0, deadline - time.monotonic()))
            fr = self.frames
            if not fr:
                return {"t": None, "behind_s": upto}
            if upto is None:
                c = fr[-1]
            else:
                i = min(len(fr) - 1, max(0, int(upto * self.engine.frame_hz) - 1))
                while i > 0 and fr[i]["t"] > upto + 1e-6:
                    i -= 1
                c = fr[i]
            return {**c, "behind_s": max(0.0, (upto or 0.0) - self.t_fed)}


class Server:
    def __init__(self, log_dir: Path, threads: int) -> None:
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()
        self.log_dir = log_dir
        self.threads = threads
        self.engines: list[VapEngine] = []

    def engine(self) -> VapEngine:
        # one engine per live session; engines are reused after a session closes
        with self.lock:
            busy = {id(s.engine) for s in self.sessions.values() if not s.stop}
            for e in self.engines:
                if id(e) not in busy:
                    return e
        e = VapEngine(threads=self.threads)
        with self.lock:
            self.engines.append(e)
        return e


def make_handler(srv: Server):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, obj: dict) -> None:
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/healthz":
                return self._send(200, {"ok": True, "sessions": list(srv.sessions)})
            if u.path == "/cues":
                s = srv.sessions.get(q.get("sid", ""))
                if s is None:
                    return self._send(404, {"error": "no session"})
                upto = float(q["upto"]) if "upto" in q else None
                return self._send(200, s.cue(upto, float(q.get("wait", 0))))
            return self._send(404, {"error": "unknown path"})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/session":
                sid = body["sid"]
                old = srv.sessions.pop(sid, None)
                if old:
                    old.stop = True
                    old.thread.join(timeout=2)
                srv.sessions[sid] = Session(sid, Path(body["calc_dir"]), srv.engine(), srv.log_dir)
                return self._send(200, {"ok": True})
            if self.path == "/close":
                s = srv.sessions.pop(body.get("sid", ""), None)
                if s:
                    s.stop = True
                    s.thread.join(timeout=2)
                    s.log.close()
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "unknown path"})

    return H


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8890)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--log-dir", type=Path, default=Path("var/runs/sidecar_logs"))
    a = ap.parse_args()
    srv = Server(a.log_dir, a.threads)
    srv.engines.append(VapEngine(threads=a.threads))  # load once at start
    httpd = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(srv))
    print(f"vap sidecar on 127.0.0.1:{a.port}", flush=True)
    httpd.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
