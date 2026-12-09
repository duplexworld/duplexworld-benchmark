# find and close this user's running Thunderbird (the seeder rewrites its profile only while it is closed)
"""Thunderbird's processes, read from /proc (stdlib only, no psutil in the VM).

``pids`` lists the live Thunderbird main processes of the current user: the deb's binary is ``thunderbird``, the
Mozilla tarball's ``thunderbird-bin``; content processes carry ``-contentproc`` and are left out, as are zombies.
``stop`` closes Thunderbird the way a window manager does (SIGTERM, then SIGKILL after the timeout).
"""

import os
import time

COMM = ("thunderbird", "thunderbird-bin")


def pids():
    out = []
    uid = os.getuid()
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % d) as f:
                comm = f.read().strip()
            if comm not in COMM:
                continue
            with open("/proc/%s/stat" % d) as f:
                state = f.read().rsplit(")", 1)[1].split()[0]
            if state == "Z" or os.stat("/proc/%s" % d).st_uid != uid:
                continue
            with open("/proc/%s/cmdline" % d, "rb") as f:
                if b"-contentproc" in f.read():
                    continue
            out.append(int(d))
        except (IOError, OSError, IndexError):
            continue
    return out


def running():
    return bool(pids())


def stop(timeout=10.0):
    """Close every Thunderbird of this user; True when it closed before the timeout (no SIGKILL needed)."""
    for pid in pids():
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    t0 = time.time()
    while pids() and time.time() - t0 < timeout:
        time.sleep(0.25)
    clean = not pids()
    for pid in pids():
        try:
            os.kill(pid, 9)
        except OSError:
            pass
    time.sleep(0.5)
    return clean
