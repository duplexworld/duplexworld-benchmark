# offline tests of app_ping.py: each live-control round trip against a fake on loopback or a FIFO
"""app_ping.py without a VM: a fake Script-Fu server, fake Audacity pipes (FIFOs), a fake VLC web interface and a fake
Chrome DevTools endpoint, all on 127.0.0.1 or in tmp_path."""
import base64
import json
import os
import socket
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

WORLD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORLD / "src" / "vm" / "setup"))
import app_ping  # noqa: E402


def serve_http(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def json_handler(routes, need_auth=None):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if need_auth and self.headers.get("Authorization") != need_auth:
                self.send_response(401)
                self.end_headers()
                return
            body = json.dumps(routes.get(self.path.split("?")[0], {})).encode()
            self.send_response(200 if self.path.split("?")[0] in routes else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return H


def test_vlc_ping(monkeypatch):
    auth = "Basic " + base64.b64encode(b":password").decode()
    srv = serve_http(json_handler({"/requests/status.json": {"state": "stopped", "version": "3.0.16 Vetinari"}}, auth))
    monkeypatch.setattr(app_ping, "VLC_PORT", srv.server_address[1])
    assert app_ping.ping_vlc() == {"state": "stopped", "version": "3.0.16 Vetinari"}
    monkeypatch.setattr(app_ping, "VLC_PASSWORD", "wrong")
    with pytest.raises(Exception):
        app_ping.ping_vlc()
    srv.shutdown()


def test_cdp_ping(monkeypatch):
    srv = serve_http(json_handler({"/json/version": {"Browser": "Chrome/130.0.6723.58"},
                                   "/json/list": [{"type": "page"}, {"type": "service_worker"}, {"type": "page"}]}))
    monkeypatch.setattr(app_ping, "CDP_PORT", srv.server_address[1])
    assert app_ping.ping_cdp() == {"browser": "Chrome/130.0.6723.58", "pages": 2}
    srv.shutdown()


def fake_scriptfu(reply: bytes, err: int = 0):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    seen = {}

    def run():
        conn, _ = srv.accept()
        head = conn.recv(3)
        n = struct.unpack(">H", head[1:3])[0]
        seen["magic"], seen["script"] = head[:1], conn.recv(n).decode()
        conn.sendall(b"G" + bytes([err]) + struct.pack(">H", len(reply)) + reply)
        conn.close()
        srv.close()
    threading.Thread(target=run, daemon=True).start()
    return srv.getsockname()[1], seen


def test_scriptfu_ping(monkeypatch):
    port, seen = fake_scriptfu(b'"2.10.30"')
    monkeypatch.setattr(app_ping, "SCRIPTFU_PORT", port)
    assert app_ping.ping_scriptfu() == {"gimp_version": '"2.10.30"'}
    assert seen == {"magic": b"G", "script": "(car (gimp-version))"}


def test_scriptfu_error(monkeypatch):
    port, _ = fake_scriptfu(b"Error: unbound variable", err=1)
    monkeypatch.setattr(app_ping, "SCRIPTFU_PORT", port)
    with pytest.raises(RuntimeError, match="Script-Fu error"):
        app_ping.ping_scriptfu()


def make_pipes(d: Path):
    uid = os.getuid()
    to_p, from_p = d / ("audacity_script_pipe.to.%d" % uid), d / ("audacity_script_pipe.from.%d" % uid)
    os.mkfifo(to_p)
    os.mkfifo(from_p)
    return to_p, from_p


@pytest.fixture
def audacity_up(monkeypatch):
    """Audacity's start-up is over (the window check needs wmctrl, which the host lacks)."""
    monkeypatch.setattr(app_ping, "wait_audacity_ready", lambda *a, **k: 0.0)


def test_audacity_ping(monkeypatch, tmp_path, audacity_up):
    to_p, from_p = make_pipes(tmp_path)
    monkeypatch.setattr(app_ping, "AUDACITY_PIPE_DIR", str(tmp_path))
    got = {}

    def audacity():  # what mod-script-pipe does: read a command line, answer, end with an empty line
        with open(to_p) as r, open(from_p, "w") as w:
            got["cmd"] = r.readline()
            w.write("cuw-ping\nBatchCommand finished: OK\n\n")
            w.flush()
    t = threading.Thread(target=audacity, daemon=True)
    t.start()
    assert app_ping.ping_audacity(timeout=5) == {"reply": "BatchCommand finished: OK"}
    t.join(5)
    assert got["cmd"] == 'Message: Text="cuw-ping"\n'


def test_audacity_not_reading(monkeypatch, tmp_path, audacity_up):
    make_pipes(tmp_path)  # pipes left behind, nobody reading them: fail at once, never hang
    monkeypatch.setattr(app_ping, "AUDACITY_PIPE_DIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="not reading its pipe"):
        app_ping.ping_audacity(timeout=2)


def test_audacity_no_pipes(monkeypatch, tmp_path, audacity_up):
    monkeypatch.setattr(app_ping, "AUDACITY_PIPE_DIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="no mod-script-pipe pipes"):
        app_ping.ping_audacity()


def test_audacity_ready_rule():
    assert not app_ping.audacity_ready([])
    assert not app_ping.audacity_ready(["Audacity is starting up..."])
    assert not app_ping.audacity_ready(["Audacity", "Audacity is starting up..."])
    assert app_ping.audacity_ready(["Audacity"])
    assert app_ping.audacity_ready(["vo_raw"])          # 3.x names the window after the project


class Clock:
    def __init__(self):
        self.t = 0.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_wait_audacity_ready_waits_out_the_startup_window():
    clock = Clock()
    seq = iter([[], ["Audacity is starting up..."], ["Audacity is starting up..."], ["Audacity"], ["Audacity"]])
    last = {"w": []}

    def windows():
        last["w"] = next(seq, last["w"])
        return last["w"]
    s = app_ping.wait_audacity_ready(timeout=30, grace=1.5, windows=windows, sleep=clock.sleep, clock=clock.time)
    assert s >= 1.5 and last["w"] == ["Audacity"]


def test_wait_audacity_ready_times_out():
    clock = Clock()
    with pytest.raises(RuntimeError, match="did not finish starting"):
        app_ping.wait_audacity_ready(timeout=5, windows=lambda: ["Audacity is starting up..."],
                                     sleep=clock.sleep, clock=clock.time)


def test_main_unknown_channel(capsys):
    assert app_ping.main(["nope"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False
