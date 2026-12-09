# plain HTTP client for a ComputerUseWorld VM's OSWorld server (execute, run_python, upload, fetch, background jobs).
"""The OSWorld VM server's endpoints that ComputerUseWorld uses, and nothing else.

Plain words: the VM runs OSWorld's small web server on port 5000 (127.0.0.1:15100+slot on the host). This client
sends it commands, Python snippets and files. It never drives the screen (no pyautogui actions here).

Endpoints used (OSWorld commit b138d34, desktop_env/server/main.py):
- POST /execute {command, shell} -> {status, output, error, returncode}; the server kills it after 120 s
- POST /run_python {code} -> {status, output, error, return_code}; killed after 30 s
- POST /setup/upload form file_path + file_data
- POST /file form file_path -> raw bytes
- GET /screenshot -> PNG
- POST /setup/launch {command, shell} -> starts a detached process (used for GUI apps)
- POST /setup/activate_window {window_name, strict, by_class}
"""
from __future__ import annotations

import json
import os
import shlex
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

import requests

SUDO_PASSWORD = "password"  # OSWorld's public image: user "user", sudo password "password" (desktop_env client_password)


class VMError(RuntimeError):
    """A VM request failed at the transport or reported an error."""


@dataclass
class VMClient:
    base_url: str
    timeout_s: float = 60.0
    session: requests.Session = field(default_factory=requests.Session)

    # ------------------------------------------------------------------ raw endpoints
    def get(self, path: str, timeout: Optional[float] = None) -> requests.Response:
        return self.session.get(self.base_url + path, timeout=timeout or self.timeout_s)

    def post_json(self, path: str, payload: dict, timeout: Optional[float] = None) -> requests.Response:
        return self.session.post(self.base_url + path, json=payload, timeout=timeout or self.timeout_s)

    def alive(self, timeout: float = 10.0) -> bool:
        try:
            return self.get("/screenshot", timeout=timeout).status_code == 200
        except requests.RequestException:
            return False

    def execute(self, command, shell: bool = False, timeout: float = 130.0) -> dict:
        """POST /execute. Returns the server's JSON plus _http; returncode is the command's exit code."""
        r = self.post_json("/execute", {"command": command, "shell": shell}, timeout=timeout)
        try:
            d = r.json()
        except ValueError:
            d = {"status": "error", "output": "", "error": r.text[:500], "returncode": None}
        d["_http"] = r.status_code
        return d

    def sh(self, script: str, timeout: float = 130.0) -> dict:
        return self.execute(["bash", "-c", script], timeout=timeout)

    def sh_ok(self, script: str, timeout: float = 130.0) -> str:
        """Run a bash script; raise VMError unless it exits 0. Returns its stdout."""
        d = self.sh(script, timeout=timeout)
        if d.get("returncode") != 0:
            raise VMError("VM command failed (exit %s): %s\n%s" % (
                d.get("returncode"), script[:200], ((d.get("error") or "") + (d.get("output") or ""))[-800:]))
        return d.get("output") or ""

    def sudo(self, script: str, timeout: float = 130.0) -> dict:
        """Run a bash script as root through sudo -S (the OSWorld image's password)."""
        cmd = "echo %s | sudo -S -p '' bash -c %s" % (shlex.quote(SUDO_PASSWORD), shlex.quote(script))
        return self.sh(cmd, timeout=timeout)

    def run_python(self, code: str, timeout: float = 35.0) -> dict:
        r = self.post_json("/run_python", {"code": code}, timeout=timeout)
        try:
            d = r.json()
        except ValueError:
            d = {"status": "error", "output": None, "error": r.text[:500]}
        d["_http"] = r.status_code
        return d

    def upload_bytes(self, data: bytes, vm_path: str, timeout: float = 120.0) -> None:
        r = self.session.post(self.base_url + "/setup/upload", data={"file_path": vm_path},
                              files={"file_data": (os.path.basename(vm_path), data)}, timeout=timeout)
        if r.status_code != 200:
            raise VMError("upload to %s failed: HTTP %s %s" % (vm_path, r.status_code, r.text[:300]))

    def upload(self, local_path: str, vm_path: str, timeout: float = 300.0) -> None:
        with open(local_path, "rb") as fp:
            r = self.session.post(self.base_url + "/setup/upload", data={"file_path": vm_path},
                                  files={"file_data": (os.path.basename(vm_path), fp)}, timeout=timeout)
        if r.status_code != 200:
            raise VMError("upload %s to %s failed: HTTP %s %s" % (local_path, vm_path, r.status_code, r.text[:300]))

    def fetch_file(self, path: str, timeout: float = 60.0) -> bytes:
        r = self.session.post(self.base_url + "/file", data={"file_path": path}, timeout=timeout)
        if r.status_code != 200:
            raise VMError("fetch %s failed: HTTP %s" % (path, r.status_code))
        return r.content

    def screenshot(self, timeout: float = 10.0) -> bytes:
        r = self.get("/screenshot", timeout=timeout)
        r.raise_for_status()
        return r.content

    def launch(self, command, shell: bool = False, timeout: float = 30.0) -> dict:
        """POST /setup/launch: start a detached process (OSWorld's `launch` config step uses this)."""
        r = self.post_json("/setup/launch", {"command": command, "shell": shell}, timeout=timeout)
        return {"_http": r.status_code, "text": r.text[:300]}

    def activate_window(self, window_name: str, strict: bool = False, by_class: bool = False,
                        timeout: float = 15.0) -> bool:
        r = self.post_json("/setup/activate_window",
                           {"window_name": window_name, "strict": strict, "by_class": by_class}, timeout=timeout)
        return r.status_code == 200

    # ------------------------------------------------------------------ helpers
    def sha256(self, vm_path: str) -> Optional[str]:
        out = (self.sh("sha256sum %s 2>/dev/null" % shlex.quote(vm_path)).get("output") or "").split()
        return out[0] if out else None

    def run_bg(self, script: str, name: str, timeout_s: float = 1800.0, poll_s: float = 3.0,
               as_root: bool = False, on_poll=None) -> dict:
        """Run a long bash script detached from /execute's 120 s limit and poll for its exit code.

 The script's output goes to /tmp/cuw_<name>.log in the VM. Returns {rc, log_tail, s}; rc None on timeout."""
        tag = "%s_%s" % (name, uuid.uuid4().hex[:6])
        log, rcf, body = "/tmp/cuw_%s.log" % tag, "/tmp/cuw_%s.rc" % tag, "/tmp/cuw_%s.sh" % tag
        self.upload_bytes(("set -o pipefail\n" + script + "\n").encode(), body)
        runner = "bash %s" % body
        if as_root:
            runner = "echo %s | sudo -S -p '' bash %s" % (shlex.quote(SUDO_PASSWORD), body)
        launch = ("rm -f %s; setsid bash -c %s > %s 2>&1 < /dev/null &"
                  % (rcf, shlex.quote("( %s ) ; echo $? > %s" % (runner, rcf)), log))
        self.sh(launch)
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            time.sleep(poll_s)
            try:
                d = self.sh("cat %s 2>/dev/null" % rcf, timeout=30)
            except requests.RequestException:
                continue
            if on_poll is not None:
                on_poll(time.time() - t0)
            rc_text = (d.get("output") or "").strip()
            if rc_text:
                out = self.sh("tail -c 20000 %s" % log).get("output") or ""
                return {"rc": int(rc_text), "log_tail": out, "s": round(time.time() - t0, 1), "log": log}
        out = self.sh("tail -c 20000 %s" % log).get("output") or ""
        return {"rc": None, "log_tail": out, "s": round(time.time() - t0, 1), "log": log, "error": "timeout"}


def slot_url(slot: int) -> str:
    """The OSWorld server URL of ComputerUseWorld slot 21 to 29 (docs/VM.md)."""
    if not 21 <= int(slot) <= 29:
        raise ValueError("ComputerUseWorld slots are 21 to 29, not %r" % slot)
    return "http://127.0.0.1:%d" % (15100 + int(slot))


def slot_ports(slot: int) -> dict[str, Any]:
    s = int(slot)
    if not 21 <= s <= 29:
        raise ValueError("ComputerUseWorld slots are 21 to 29, not %r" % slot)
    return {"server": 15100 + s, "vnc": 18100 + s, "chrome_devtools": 19300 + s, "vlc_http": 18200 + s,
            "desktop_audio": 18300 + s,
            "container": "cuw-vm-%d" % s}


def parse_json_line(output: Optional[str]) -> Optional[dict]:
    """The last line of `output` that parses as a JSON object, or None."""
    for line in reversed((output or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                v = json.loads(line)
            except ValueError:
                continue
            if isinstance(v, dict):
                return v
    return None
