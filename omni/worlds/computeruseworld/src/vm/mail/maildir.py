# the server-side mailbox (Maildir++ as Dovecot reads it): folders, delivery, flags, read-back (stdlib)
"""The user's server-side mailbox, the one Dovecot's ``imap`` serves to Thunderbird.

Layout (Dovecot's default Maildir++): the root holds INBOX (``cur/ new/ tmp/``); every other folder is a sibling
directory named ``.`` plus its path with ``.`` between levels (``Archive/2024`` is ``.Archive.2024``). The IMAP
hierarchy separator is ``/`` (``dovecot-preauth.conf``), so a folder name may not contain ``.`` or ``/``.

Flags live in the file name after ``:2,``: D draft, F flagged, P passed (forwarded), R replied, S seen, T trashed.
Keywords (Thunderbird's tags such as ``$label1``) are lowercase letters mapped by the folder's ``dovecot-keywords``.

A new message is written to ``tmp/`` then renamed into ``new/`` (no flags) or ``cur/`` (with flags), the way every
delivery agent does it, so Dovecot (and Thunderbird through IMAP IDLE) picks it up at once while running.
"""

import email
import email.policy
import itertools
import os
import re
import shutil
import socket
import time

FLAG_LETTERS = {"draft": "D", "flagged": "F", "passed": "P", "replied": "R", "seen": "S", "trashed": "T"}
LETTER_FLAGS = {v: k for k, v in FLAG_LETTERS.items()}
STANDARD_FOLDERS = ("Drafts", "Sent", "Trash", "Junk", "Archives", "Templates")
_BAD_NAME = re.compile(r"[./\\\x00-\x1f\x7f]")
_counter = itertools.count()


class MaildirError(ValueError):
    """A folder name or a store operation the Maildir cannot take."""


def check_folder_name(path):
    """``Archive/2024`` -> ['Archive', '2024']; raises on names Maildir++ cannot hold."""
    if not isinstance(path, str) or not path.strip():
        raise MaildirError("a folder needs a name")
    parts = [p for p in path.strip().split("/")]
    for p in parts:
        if not p.strip() or _BAD_NAME.search(p) or p != p.strip():
            raise MaildirError("folder name %r: no dots, slashes, control characters or edge spaces in a level"
                               % path)
    if parts[0].upper() == "INBOX":
        parts[0] = "INBOX"
    return parts


def folder_dir(root, path):
    """The directory of a folder: INBOX is the root itself."""
    parts = check_folder_name(path)
    if parts == ["INBOX"]:
        return root
    return os.path.join(root, "." + ".".join(parts))


def ensure(root, path="INBOX"):
    """Create a folder (and its parents) if missing; returns its directory."""
    parts = check_folder_name(path)
    dirs = [root] + [folder_dir(root, "/".join(parts[:i])) for i in range(1, len(parts) + 1)
                     if parts[:i] != ["INBOX"]]
    for d in dirs:
        for sub in ("cur", "new", "tmp"):
            p = os.path.join(d, sub)
            if not os.path.isdir(p):
                os.makedirs(p, 0o700)
        if d != root:
            marker = os.path.join(d, "maildirfolder")
            if not os.path.exists(marker):
                open(marker, "w").close()
    return dirs[-1]


def init(root, folders=STANDARD_FOLDERS):
    """A fresh mailbox with INBOX and the standard folders."""
    ensure(root, "INBOX")
    for f in folders:
        ensure(root, f)
    return root


def reset(root):
    """Remove the whole mailbox, Dovecot's index files included (a fresh UIDVALIDITY next time)."""
    if os.path.isdir(root):
        shutil.rmtree(root)


def list_folders(root):
    """Every folder path in the mailbox, INBOX first."""
    if not os.path.isdir(root):
        return []
    out = ["INBOX"]
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if name.startswith(".") and name not in (".", "..") and os.path.isdir(os.path.join(d, "cur")):
            out.append(name[1:].replace(".", "/"))
    return out


def _keywords_file(d):
    return os.path.join(d, "dovecot-keywords")


def read_keywords(d):
    """The folder's keyword table: index -> name."""
    out = {}
    try:
        with open(_keywords_file(d)) as f:
            for line in f:
                idx, _, name = line.strip().partition(" ")
                if idx.isdigit() and name:
                    out[int(idx)] = name
    except (IOError, OSError):
        pass
    return out


def keyword_letters(d, keywords):
    """Letters for keyword names, adding unknown names to the folder's table (at most 26 per folder)."""
    table = read_keywords(d)
    by_name = {v: k for k, v in table.items()}
    letters = []
    changed = False
    for kw in keywords:
        if kw not in by_name:
            idx = next(i for i in range(27) if i not in table)
            if idx >= 26:
                raise MaildirError("a folder holds at most 26 keywords")
            table[idx] = kw
            by_name[kw] = idx
            changed = True
        letters.append(chr(ord("a") + by_name[kw]))
    if changed:
        with open(_keywords_file(d), "w") as f:
            for idx in sorted(table):
                f.write("%d %s\n" % (idx, table[idx]))
    return "".join(sorted(set(letters)))


def _flag_letters(flags):
    out = []
    for fl in flags or ():
        key = str(fl).lower().lstrip("\\")
        if key not in FLAG_LETTERS:
            raise MaildirError("unknown flag %r (draft, flagged, passed, replied, seen, trashed)" % fl)
        out.append(FLAG_LETTERS[key])
    return "".join(sorted(set(out)))


def deliver(root, raw, folder="INBOX", flags=(), keywords=(), when=None, recent=True):
    """Write one message into a folder; returns the file path. ``when`` (epoch or datetime) becomes the file time,
 which Dovecot reports as the message's arrival time. ``recent=False`` files it in ``cur/``: IMAP does not
 report it as \\Recent, so Thunderbird shows it as already there (no new-mail alert); seeds use that, while a
 message that should pop up as new mail during the call keeps the default."""
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    d = ensure(root, folder)
    letters = _flag_letters(flags)
    kw = keyword_letters(d, list(keywords or ()))
    now = time.time()
    base = "%d.M%dP%dQ%d.%s,S=%d" % (int(now), int((now % 1) * 1e6), os.getpid(), next(_counter),
                                     socket.gethostname().replace("/", "_").replace(":", "_"), len(raw))
    tmp = os.path.join(d, "tmp", base)
    with open(tmp, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    if letters or kw or not recent:
        dest = os.path.join(d, "cur", base + ":2," + letters + kw)
    else:
        dest = os.path.join(d, "new", base)
    if when is not None:
        ts = when.timestamp() if hasattr(when, "timestamp") else float(when)
        os.utime(tmp, (ts, ts))
    os.rename(tmp, dest)
    return dest


def parse_info(filename):
    """A Maildir file name to (flags, keyword letters)."""
    _, sep, info = filename.partition(":2,")
    if not sep:
        return [], ""
    flags = sorted(LETTER_FLAGS[c] for c in info if c in LETTER_FLAGS)
    kws = "".join(c for c in info if "a" <= c <= "z")
    return flags, kws


def read_folder(root, folder="INBOX", with_raw=False):
    """The messages of one folder: file, flags, keywords, arrival time (and the raw bytes if asked)."""
    d = folder_dir(root, folder)
    if not os.path.isdir(os.path.join(d, "cur")):
        raise MaildirError("no folder %r" % folder)
    table = read_keywords(d)
    out = []
    for sub in ("new", "cur"):
        p = os.path.join(d, sub)
        for name in sorted(os.listdir(p)):
            full = os.path.join(p, name)
            if not os.path.isfile(full):
                continue
            flags, kw = parse_info(name)
            item = {"file": os.path.join(sub, name), "flags": flags, "recent": sub == "new",
                    "keywords": [table.get(ord(c) - ord("a"), c) for c in kw],
                    "arrived": os.path.getmtime(full)}
            if with_raw:
                with open(full, "rb") as f:
                    item["raw"] = f.read()
            out.append(item)
    out.sort(key=lambda m: (m["arrived"], m["file"]))
    return out


def message_ids(root, folder):
    """{Message-ID: flags} of one folder (headers only are read); a message flagged trashed is left out, as IMAP
 clients hide a \\Deleted message waiting for expunge."""
    out = {}
    d = folder_dir(root, folder)
    for m in read_folder(root, folder):
        if "trashed" in m["flags"]:
            continue
        try:
            with open(os.path.join(d, m["file"]), "rb") as f:
                head = f.read(16384).split(b"\n\n", 1)[0]
        except (IOError, OSError):
            continue
        msg = email.message_from_bytes(head + b"\n\n", policy=email.policy.compat32)
        mid = (msg.get("Message-ID") or "").strip()
        if mid:
            out[mid] = m["flags"]
    return out


def find_message_id(root, message_id):
    """Folders holding a message with this Message-ID (headers only are read)."""
    want = message_id.strip()
    hits = []
    for folder in list_folders(root):
        for m in read_folder(root, folder):
            path = os.path.join(folder_dir(root, folder), m["file"])
            try:
                with open(path, "rb") as f:
                    head = f.read(16384).split(b"\n\n", 1)[0]
            except (IOError, OSError):
                continue
            msg = email.message_from_bytes(head + b"\n\n", policy=email.policy.compat32)
            if (msg.get("Message-ID") or "").strip() == want:
                hits.append(folder)
    return hits
