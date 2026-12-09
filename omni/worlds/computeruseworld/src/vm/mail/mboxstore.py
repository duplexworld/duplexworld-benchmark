# Thunderbird Local Folders as mbox files (written while Thunderbird is closed, read back for the checker)
"""Thunderbird's Local Folders: one mbox file per folder under ``<profile>/Mail/Local Folders/``.

A subfolder ``Bills/2024`` is the file ``Bills.sbd/2024`` (Thunderbird's ``.sbd`` directories). Each message starts
with a ``From - <date>`` line and carries Thunderbird's status headers: ``X-Mozilla-Status`` (0001 read, 0004 flagged,
0002 replied, 1000 forwarded, 0008 deleted), ``X-Mozilla-Status2`` and ``X-Mozilla-Keys`` (tag keys, padded to 80
characters so Thunderbird can rewrite them in place). Thunderbird builds its ``.msf`` summaries on first open.

Write only while Thunderbird is closed (it keeps summaries of open folders in memory).
"""

import email
import email.policy
import os
import re
import time

STATUS = {"read": 0x0001, "replied": 0x0002, "flagged": 0x0004, "deleted": 0x0008, "forwarded": 0x1000}
_FROM_LINE = re.compile(rb"^(>*)From ", re.M)


def local_root(profile_dir):
    return os.path.join(profile_dir, "Mail", "Local Folders")


def folder_file(profile_dir, path):
    parts = [p for p in str(path).strip("/").split("/") if p]
    if not parts:
        raise ValueError("a Local Folders path names a folder")
    for p in parts:
        if p in (".", "..") or p.endswith(".sbd") or p.endswith(".msf") or "\\" in p:
            raise ValueError("bad Local Folders name %r" % path)
    d = local_root(profile_dir)
    for p in parts[:-1]:
        d = os.path.join(d, p + ".sbd")
    return os.path.join(d, parts[-1])


def ensure(profile_dir, path):
    """Create the folder's mbox file (and its parents' .sbd directories and empty parent mboxes)."""
    parts = [p for p in str(path).strip("/").split("/") if p]
    for i in range(1, len(parts) + 1):
        f = folder_file(profile_dir, "/".join(parts[:i]))
        os.makedirs(os.path.dirname(f), exist_ok=True)
        if not os.path.exists(f):
            open(f, "wb").close()
    return folder_file(profile_dir, path)


def _status_value(flags):
    v = 0
    for fl in flags or ():
        key = str(fl).lower().lstrip("\\")
        key = {"seen": "read", "passed": "forwarded"}.get(key, key)
        if key not in STATUS:
            raise ValueError("unknown flag %r" % fl)
        v |= STATUS[key]
    return v


def append(profile_dir, path, raw, flags=(), keys=(), when=None):
    """Append one message to a Local Folders mbox."""
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    f = ensure(profile_dir, path)
    t = when.timestamp() if hasattr(when, "timestamp") else (float(when) if when is not None else time.time())
    keys_line = " ".join(keys or ())
    head = ("From - %s\nX-Mozilla-Status: %04x\nX-Mozilla-Status2: 00000000\nX-Mozilla-Keys: %s\n" % (
        time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(t)), _status_value(flags),
        keys_line.ljust(80))).encode("utf-8")
    body = raw.replace(b"\r\n", b"\n")
    body = _FROM_LINE.sub(lambda m: m.group(1) + b">From ", body)
    if not body.endswith(b"\n"):
        body += b"\n"
    with open(f, "ab") as fh:
        size = fh.tell()
        if size:
            fh.write(b"\n")
        fh.write(head + body)
    return f


def import_mbox(profile_dir, path, data):
    """Copy an existing mbox (for example OSWorld's Bills folder) into a Local Folders folder."""
    f = ensure(profile_dir, path)
    with open(f, "ab") as fh:
        if fh.tell():
            fh.write(b"\n")
        fh.write(data)
    return f


def list_folders(profile_dir):
    root = local_root(profile_dir)
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        prefix = "" if rel == "." else "/".join(p[:-4] for p in rel.split(os.sep)) + "/"
        for fn in sorted(filenames):
            if fn.endswith(".msf") or fn.startswith(".") or fn.endswith(".dat") or fn.endswith(".json"):
                continue
            out.append(prefix + fn)
    return sorted(out)


def read_folder(profile_dir, path):
    """Messages of one mbox: [{raw, status, keys}] (deleted ones dropped)."""
    f = folder_file(profile_dir, path)
    try:
        with open(f, "rb") as fh:
            data = fh.read()
    except (IOError, OSError):
        return []
    out = []
    chunks = re.split(rb"(?m)^From .*\n", data)
    for chunk in chunks:
        if not chunk.strip():
            continue
        msg = email.message_from_bytes(chunk, policy=email.policy.compat32)
        status = int((msg.get("X-Mozilla-Status") or "0").strip() or "0", 16)
        if status & STATUS["deleted"]:
            continue
        keys = (msg.get("X-Mozilla-Keys") or "").split()
        out.append({"raw": re.sub(rb"(?m)^>(>*From )", rb"\1", chunk),
                    "flags": sorted(k for k, v in STATUS.items() if status & v and k != "deleted"),
                    "keys": keys})
    return out
