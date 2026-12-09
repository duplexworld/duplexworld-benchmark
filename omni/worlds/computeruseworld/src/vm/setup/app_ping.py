# runs INSIDE the VM (python3.10): one round trip on each app's live-control channel, as one JSON line.
"""Ping an app's live-control channel: the door its tools use, not just "is the window there".

Plain words: for each app we knock on the door its tools will use and wait for an answer: LibreOffice's UNO
socket, Chrome's DevTools port, Audacity's script pipe, GIMP's Script-Fu server, VLC's web interface.

Run: /usr/bin/python3 app_ping.py CHANNEL CHANNEL is uno | cdp | audacity | scriptfu | vlc
Prints {"channel", "ok", "detail" or "error", "ms"}.
"""
import base64
import json
import os
import socket
import struct
import sys
import time
import urllib.request

UNO_PORT = 2002
CDP_PORT = 1337
SCRIPTFU_PORT = 10008
VLC_PORT = 8080
VLC_PASSWORD = "password"   # the image's ~/.config/vlc/vlcrc (OSWorld's)
AUDACITY_PIPE_DIR = "/tmp"  # mod-script-pipe makes <dir>/audacity_script_pipe.{to,from}.<uid>


def ping_uno():
    import uno  # python3-uno
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
    ctx = resolver.resolve("uno:socket,host=127.0.0.1,port=%d;urp;StarOffice.ComponentContext" % UNO_PORT)
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    comps = desktop.getComponents().createEnumeration()
    n = 0
    while comps.hasMoreElements():
        comps.nextElement()
        n += 1
    return {"documents": n}


def ping_cdp():
    with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % CDP_PORT, timeout=5) as r:
        v = json.loads(r.read().decode())
    with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % CDP_PORT, timeout=5) as r:
        tabs = [t for t in json.loads(r.read().decode()) if t.get("type") == "page"]
    return {"browser": v.get("Browser"), "pages": len(tabs)}


AUDACITY_STARTING = "starting up"   # Audacity's title while it starts ("Audacity is starting up...")


def audacity_windows():
    """Titles of the Audacity windows on screen (wmctrl -lx, WM_CLASS audacity.Audacity)."""
    import subprocess
    out = subprocess.run(["wmctrl", "-lx"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         universal_newlines=True, timeout=5).stdout
    titles = []
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 3 and parts[2].lower() == "audacity.audacity":
            titles.append(parts[4] if len(parts) > 4 else "")
    return titles


def audacity_ready(titles):
    """Audacity takes script commands only once its start-up is over: a window is up and none says "starting up".
 Pure (the titles come from audacity_windows)."""
    return bool(titles) and not any(AUDACITY_STARTING in t.lower() for t in titles)


def wait_audacity_ready(timeout=40.0, grace=1.5, windows=audacity_windows, sleep=time.sleep, clock=time.time):
    """Wait until audacity_ready, then `grace` seconds more. A command sent while Audacity 2.4.2 still said
 "starting up" crashed it (segfault, measured  on cuw); 3.7.8 left it unanswered. So nothing may touch
 the pipe before this."""
    t0 = clock()
    while clock() - t0 < timeout:
        if audacity_ready(windows()):
            sleep(grace)
            if audacity_ready(windows()):
                return round(clock() - t0, 1)
        sleep(0.5)
    raise RuntimeError("Audacity did not finish starting within %ss (windows: %s)" % (timeout, windows()))


def ping_audacity(timeout=10.0):
    """mod-script-pipe, the way Audacity's own pipe_test.py talks to it: both pipes stay open, a command line goes
 in, reply lines come back ending with "BatchCommand finished:..." and an empty line.

 Measured on cuw (Audacity 3.7.8): three pings in a row each answered (about 1.5 s each, against 17 ms on
 2.4.2), so a closed session did not end scripting with this open and close order; broker assumes one
 session per Audacity run. A command sent before start-up ends got no answer on 3.7.8 (the pipes exist 0.2 s
 after launch, long before the window) and crashed 2.4.2: hence wait_audacity_ready first. Ping only an Audacity
 that is about to be closed (smoke tests, the image build), never one a scenario will use."""
    import select
    uid = os.getuid()
    to_p = os.path.join(AUDACITY_PIPE_DIR, "audacity_script_pipe.to.%d" % uid)
    from_p = os.path.join(AUDACITY_PIPE_DIR, "audacity_script_pipe.from.%d" % uid)
    wait_audacity_ready()
    if not (os.path.exists(to_p) and os.path.exists(from_p)):
        raise RuntimeError("no mod-script-pipe pipes (is Audacity running with the module enabled?)")
    try:  # non-blocking open fails at once when nobody reads the pipe, instead of hanging
        wfd = os.open(to_p, os.O_WRONLY | os.O_NONBLOCK)
    except OSError as e:
        raise RuntimeError("Audacity is not reading its pipe (not running, or still starting): %s" % e)
    os.set_blocking(wfd, True)
    w = os.fdopen(wfd, "w")
    rfd = os.open(from_p, os.O_RDONLY)   # raw fd: select and a buffered reader do not mix
    buf, lines = b"", []
    try:
        w.write('Message: Text="cuw-ping"\n')
        w.flush()
        t0 = time.time()
        while time.time() - t0 < timeout:
            ready, _, _ = select.select([rfd], [], [], max(0.1, timeout - (time.time() - t0)))
            if not ready:
                break
            chunk = os.read(rfd, 4096)
            if not chunk:
                break
            buf += chunk
            lines = buf.decode("utf-8", "replace").split("\n")
            if any(ln.startswith("BatchCommand finished") for ln in lines) and buf.endswith(b"\n\n"):
                break
    finally:
        w.close()
        os.close(rfd)
    ok = any("cuw-ping" in ln for ln in lines) and any(ln.startswith("BatchCommand finished: OK") for ln in lines)
    if not ok:
        raise RuntimeError("unexpected reply: %r" % lines[-5:])
    return {"reply": [ln for ln in lines if ln][-1]}


def ping_scriptfu(expr="(car (gimp-version))"):
    """GIMP 2.10 Script-Fu server protocol: 'G', 2-byte length, script; reply 'G', error byte, 2-byte length, text."""
    body = expr.encode()
    with socket.create_connection(("127.0.0.1", SCRIPTFU_PORT), timeout=10) as s:
        s.sendall(b"G" + struct.pack(">H", len(body)) + body)
        head = b""
        while len(head) < 4:
            chunk = s.recv(4 - len(head))
            if not chunk:
                raise RuntimeError("connection closed")
            head += chunk
        magic, err, n = head[:1], head[1], struct.unpack(">H", head[2:4])[0]
        text = b""
        while len(text) < n:
            chunk = s.recv(n - len(text))
            if not chunk:
                break
            text += chunk
    if magic != b"G" or err != 0:
        raise RuntimeError("Script-Fu error %r: %s" % (err, text.decode(errors="replace")))
    return {"gimp_version": text.decode(errors="replace").strip()}


def ping_vlc():
    req = urllib.request.Request("http://127.0.0.1:%d/requests/status.json" % VLC_PORT)
    req.add_header("Authorization", "Basic " + base64.b64encode((":" + VLC_PASSWORD).encode()).decode())
    with urllib.request.urlopen(req, timeout=5) as r:
        st = json.loads(r.read().decode())
    return {"state": st.get("state"), "version": st.get("version")}


PINGS = {"uno": ping_uno, "cdp": ping_cdp, "audacity": ping_audacity, "scriptfu": ping_scriptfu, "vlc": ping_vlc}


def main(argv):
    ch = argv[0] if argv else ""
    if ch not in PINGS:
        print(json.dumps({"channel": ch, "ok": False, "error": "channel must be one of %s" % sorted(PINGS)}))
        return 2
    t0 = time.time()
    try:
        detail = PINGS[ch]()
        print(json.dumps({"channel": ch, "ok": True, "detail": detail, "ms": round((time.time() - t0) * 1000)}))
        return 0
    except Exception as e:  # noqa: BLE001 - reported as the ping's answer
        print(json.dumps({"channel": ch, "ok": False, "error": "%s: %s" % (type(e).__name__, e),
                          "ms": round((time.time() - t0) * 1000)}))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
