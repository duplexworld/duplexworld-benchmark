# the VM's desktop sound as a raw PCM stream for the harness (desktop.desktop_audio.start)
"""Start the VM-side capture of the desktop sound and say where the harness reads it.

How the VM makes sound: the OSWorld Ubuntu VM has no sound card (qemu gets no audio device), and PulseAudio runs
its "Dummy Output" null sink (``auto_null``). Every app (Chrome, Shotcut, VLC) still plays into that sink in real
time, and its monitor source carries exactly what a speaker would play. ``parec`` records the monitor as 16 kHz mono
PCM16 (Pulse resamples and downmixes), and ``socat`` serves it on the VM's port 5055, one ``parec`` per connection.
``vm_up.sh`` publishes that port on the host as ``127.0.0.1:18300+SLOT``; the guest listener binds the VM's own
address only (the container forwards to it), so nothing new listens on the host's interfaces.

Measured on slot 23: a 1 kHz tone written to Pulse reached the host socket 6 ms later (median of 40,
max 6.1 ms); the stream runs at 31999 bytes per second against 32000 nominal; a VLC video's sound arrived at full
level. The first connection after the sink has been idle waits about 2 s while Pulse wakes the sink, which is why the
harness opens the stream at P5, before the call starts.

``start_desktop_audio(base_url, capture)`` is the world's ``desktop.desktop_audio.start`` hook. ``capture`` holds
``vm_port`` (5055), ``source`` (``@DEFAULT_MONITOR@``), ``latency_ms`` (20) and ``host_port_base`` (18300).
"""

from __future__ import annotations

import shlex
from typing import Any, Mapping
from urllib.parse import urlparse

from .setup.vmclient import VMClient, parse_json_line

SERVER_PORT_BASE = 15100
HOST_PORT_BASE = 18300
VM_PORT = 5055
SOURCE = "@DEFAULT_MONITOR@"
LATENCY_MS = 20
SAMPLE_RATE = 16000
TAG = "cuw_desktop_audio"


def host_endpoint(base_url: str, host_port_base: int = HOST_PORT_BASE) -> tuple[str, int]:
    """The host side of a slot's sound stream: the server URL's slot (port minus 15100) on 18300 + slot."""
    u = urlparse(base_url)
    port = int(u.port or 0)
    slot = port - SERVER_PORT_BASE
    if not 21 <= slot <= 29:
        raise ValueError(f"desktop audio: {base_url} is not a ComputerUseWorld slot server (15121 to 15129)")
    return (u.hostname or "127.0.0.1", int(host_port_base) + slot)


def guest_script(vm_port: int = VM_PORT, source: str = SOURCE, latency_ms: int = LATENCY_MS) -> str:
    """The bash the VM runs: stop an earlier capture, start socat plus parec on the VM's own address, and print one
 JSON line with what it found (address, default sink, listening)."""
    parec = (
        f"parec -d {shlex.quote(source)} --raw --format=s16le --rate={SAMPLE_RATE} --channels=1 "
        f"--latency-msec={int(latency_ms)} --process-time-msec={int(latency_ms)} --client-name={TAG}"
    )
    return f"""
export XDG_RUNTIME_DIR=/run/user/$(id -u)
# stop an earlier capture by its pid file (a pattern kill would match this very script's command line)
[ -f /tmp/{TAG}.pid ] && kill $(cat /tmp/{TAG}.pid) 2>/dev/null && sleep 0.2
ip=$(ip -4 -o addr show scope global | awk '{{print $4}}' | cut -d/ -f1 | head -n1)
[ -n "$ip" ] || {{ echo '{{"ok": false, "error": "no IPv4 address"}}'; exit 0; }}
command -v parec >/dev/null && command -v socat >/dev/null || {{ echo '{{"ok": false, "error": "parec or socat missing"}}'; exit 0; }}
sink=$(pactl get-default-sink 2>/dev/null)
setsid nohup socat TCP-LISTEN:{int(vm_port)},bind=$ip,reuseaddr,fork EXEC:{shlex.quote(parec)} \\
  >/tmp/{TAG}.log 2>&1 </dev/null &
echo $! >/tmp/{TAG}.pid
for i in $(seq 1 50); do ss -ltn | grep -q "$ip:{int(vm_port)} " && break; sleep 0.1; done
listening=false; ss -ltn | grep -q "$ip:{int(vm_port)} " && listening=true
echo "{{\\"ok\\": $listening, \\"vm_ip\\": \\"$ip\\", \\"sink\\": \\"$sink\\"}}"
"""


def start_desktop_audio(base_url: str, capture: Mapping[str, Any]) -> dict[str, Any]:
    """``desktop.desktop_audio.start``: start the capture in the VM behind ``base_url``; return the stream's endpoint."""
    cap = dict(capture or {})
    vm_port = int(cap.get("vm_port", VM_PORT))
    host, port = host_endpoint(base_url, int(cap.get("host_port_base", HOST_PORT_BASE)))
    client = VMClient(base_url=base_url)
    r = client.sh(guest_script(vm_port, str(cap.get("source", SOURCE)), int(cap.get("latency_ms", LATENCY_MS))),
                  timeout=30.0)
    info = parse_json_line(r.get("output")) or {}
    if not info.get("ok"):
        raise RuntimeError(f"desktop audio capture did not start in the VM: {info or r}")
    return {
        "host": host,
        "port": port,
        "sample_rate": SAMPLE_RATE,
        "channels": 1,
        "format": "s16le",
        "vm_port": vm_port,
        "vm_ip": info.get("vm_ip"),
        "sink": info.get("sink"),
        "source": str(cap.get("source", SOURCE)),
    }
