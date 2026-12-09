# client for the CUW Bridge add-on's 127.0.0.1 command socket inside Thunderbird (stdlib only)
"""Talk to the Thunderbird add-on in ``addon/``: one JSON line out, one JSON line back, one connection per command.

 from cuw_mail import bridge
 bridge.call("ping") # {"bridge": "cuw-bridge-1.0", "version": "115.10.1",...}
 bridge.call("find_messages", {"folder": "Inbox", "from": "Dana"})

Errors arrive as ``BridgeError(code, message)`` with the dispatcher's codes (bad_argument, not_found, ambiguous,
too_large, unavailable, app_error, timeout). The port is 7790 unless ``CUW_TB_BRIDGE_PORT`` or the Thunderbird pref
``cuw.bridge.port`` says otherwise.
"""

import json
import os
import socket
import time

DEFAULT_PORT = int(os.environ.get("CUW_TB_BRIDGE_PORT", "7790"))
HOST = "127.0.0.1"


class BridgeError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


def call(op, args=None, timeout=25.0, port=None):
    """Run one bridge command; returns its result or raises BridgeError."""
    req = {"op": op, "args": args or {}, "timeout_ms": int(max(1.0, timeout - 1.0) * 1000)}
    payload = (json.dumps(req, ensure_ascii=True) + "\n").encode("ascii")
    try:
        s = socket.create_connection((HOST, port or DEFAULT_PORT), timeout=min(timeout, 5.0))
    except OSError as e:
        raise BridgeError("unavailable", "Thunderbird is not running, or its bridge add-on is not loaded (%s)" % e)
    try:
        s.settimeout(timeout)
        s.sendall(payload)
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(1 << 16)
            if not chunk:
                break
            buf += chunk
    except socket.timeout:
        raise BridgeError("timeout", "Thunderbird did not answer %s within %.0f s" % (op, timeout))
    except OSError as e:
        raise BridgeError("unavailable", "the bridge connection failed: %s" % e)
    finally:
        try:
            s.close()
        except OSError:
            pass
    if not buf.strip():
        raise BridgeError("unavailable", "the bridge closed the connection without an answer")
    try:
        reply = json.loads(buf.decode("utf-8"))
    except ValueError as e:
        raise BridgeError("app_error", "unreadable bridge reply: %s" % e)
    if reply.get("ok"):
        return reply.get("result")
    err = reply.get("error") or {}
    raise BridgeError(err.get("code") or "app_error", err.get("message") or "the bridge reported an error")


def available(timeout=1.0, port=None):
    try:
        call("ping", timeout=timeout, port=port)
        return True
    except BridgeError:
        return False


def wait_ready(timeout=40.0, port=None, need_listener=True):
    """Ping until the bridge answers (and its background page listens); returns the ping result."""
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        try:
            r = call("ping", timeout=3.0, port=port)
            if not need_listener or r.get("listeners", 0) > 0:
                return r
            last = BridgeError("unavailable", "the bridge's background page is not listening yet")
        except BridgeError as e:
            last = e
        time.sleep(0.5)
    raise last or BridgeError("unavailable", "the bridge did not answer")
