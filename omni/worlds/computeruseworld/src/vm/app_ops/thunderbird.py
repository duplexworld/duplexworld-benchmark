# Thunderbird ops for the VM-side dispatcher: the eight mail tools, locate, snapshot, delivery and seeds
"""thunderbird: the ``thunderbird.*`` ops.

In plain words: every mail tool the agent has (write or answer a message, finish a draft, show a message, star or
move messages, save attachments, make a folder, make a filter, change the signature) arrives here as an op, is
checked, and is carried out inside the running Thunderbird by the CUW Bridge add-on (``cuw_mail/addon``), which
uses Thunderbird's own compose window, folder pane and settings. So the screen shows exactly what a person would see.
Mail itself lives on the VM's local mail server (``cuw_mail/mailserver.py``: Dovecot's imap plus a small SMTP sink).

Agent ops (one per tool in ``tools/apps/thunderbird/agent/tools.json``):
 thunderbird.compose edit_draft show update_messages save_attachments create_folder create_filter
 set_identity
Harness ops (internal):
 thunderbird.locate anchor -> screen rectangle (pointing, deixis)
 thunderbird.snapshot server mailbox + SMTP spool + Thunderbird's own state, for the checker
 thunderbird.deliver a new message arrives in a folder now: {popup} from the seed
 thunderbird.load_seed a scenario's mail seed (bundle) written before Thunderbird starts
 thunderbird.wait_ready after Thunderbird opens: wait until it lists the seeded mail, then arm new-mail alerts
 thunderbird.status mail server and bridge health
 thunderbird.discard_compose close open message windows without saving (setup resets)

Messages are named as the message list shows them: ``{folder, from, subject}`` plus ``which`` (newest, oldest, all)
or ``received`` (YYYY-MM-DD) when that is not enough. Receipts say what was done, never message content.
"""

import base64
import importlib
import importlib.util
import json
import os
import re
import sys
import time
import uuid

from . import core

APP = "thunderbird"
HOME = os.environ.get("CUW_HOME", "/home/user")
CONFIG_PATH = os.environ.get("CUW_MAIL_CONFIG", os.path.join(HOME, ".cuw-mail", "server.json"))
BRIDGE_TIMEOUT_S = 20.0
KINDS = ("new", "reply", "reply_all", "forward")
THEN = ("keep_open", "save_draft", "send")
WHICH = ("only", "newest", "oldest", "all")
HOW = ("list", "tab", "window")
MSG_KEYS = ("folder", "from", "subject", "which", "received")
FIELDS = ("subject", "from", "to", "cc", "to_or_cc", "any_address", "body")
OPS = ("contains", "does_not_contain", "is", "is_not", "begins_with", "ends_with")
ACTIONS = ("move_to_folder", "copy_to_folder", "forward", "add_tag", "mark_read", "mark_unread", "star", "delete",
           "set_priority", "stop")
VALUE_ACTIONS = ("move_to_folder", "copy_to_folder", "forward", "add_tag", "set_priority")
PRIORITIES = ("highest", "high", "normal", "low", "lowest")
WHEN = ("new_mail", "manual", "after_sending", "archiving", "periodic")
COMPOSE_FIELDS = ("to", "cc", "bcc", "subject", "body", "attachments", "send", "from")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ADDR = re.compile(r"^[^@\s<>\"]+@[^@\s<>\"]+\.[A-Za-z0-9-]+$")
MAX_ATTACHMENTS = 10
MAX_TEXT = 20000


# == helpers
def mail_pkg():
    """The cuw_mail package: uploaded next to cuw_app_ops in the VM, ``src/vm/mail`` in the repository."""
    if "cuw_mail" in sys.modules:
        return sys.modules["cuw_mail"]
    try:
        return importlib.import_module("cuw_mail")
    except ImportError:
        pass
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for d in (os.path.join(here, "cuw_mail"), os.path.join(here, "mail")):
        init = os.path.join(d, "__init__.py")
        if os.path.isfile(init):
            spec = importlib.util.spec_from_file_location("cuw_mail", init, submodule_search_locations=[d])
            mod = importlib.util.module_from_spec(spec)
            sys.modules["cuw_mail"] = mod
            spec.loader.exec_module(mod)
            return mod
    raise core.OpError("unavailable", "the cuw_mail package is not installed next to cuw_app_ops")


def mail(name):
    mail_pkg()
    return importlib.import_module("cuw_mail." + name)


def config():
    ms = mail("mailserver")
    path = CONFIG_PATH if os.path.isfile(CONFIG_PATH) else None
    try:
        return ms.load_config(path)
    except (ValueError, IOError, OSError) as e:
        raise core.OpError("unavailable", "the mail server config %s is unreadable: %s" % (CONFIG_PATH, e))


# The bridge client; tests replace it with a fake (a function op, args, timeout -> result, raising BridgeError).
_BRIDGE = None


def set_bridge(fn):
    """Tests: route bridge calls to ``fn(op, args, timeout)``; None restores the socket client."""
    global _BRIDGE
    _BRIDGE = fn


def bridge(op, args=None, timeout=BRIDGE_TIMEOUT_S, mutating=False):
    b = mail("bridge")
    try:
        if _BRIDGE is not None:
            return _BRIDGE(op, args or {}, timeout)
        return b.call(op, args or {}, timeout=timeout)
    except b.BridgeError as e:
        code = e.code if e.code in core.ERROR_CODES else "app_error"
        effect = "none" if (not mutating or code in ("bad_argument", "not_found", "ambiguous", "unavailable",
                                                     "too_large")) else "unknown"
        raise core.OpError(code, e.message, effect=effect)


def _bad(msg):
    return core.OpError("bad_argument", msg)


def _str(a, key, required=False, max_len=2000):
    v = a.get(key)
    if v is None:
        if required:
            raise _bad("%s is required" % key)
        return None
    if not isinstance(v, str):
        raise _bad("%s is text" % key)
    v = v.strip()
    if required and not v:
        raise _bad("%s must not be empty" % key)
    if len(v) > max_len:
        raise core.OpError("too_large", "%s is longer than %d characters" % (key, max_len))
    return v


def _bool(a, key):
    v = a.get(key)
    if v is None:
        return None
    if not isinstance(v, bool):
        raise _bad("%s is true or false" % key)
    return v


def _enum(a, key, values, default=None):
    v = a.get(key, default)
    if v is None:
        return None
    if v not in values:
        raise _bad("%s is one of %s" % (key, ", ".join(values)))
    return v


def _addresses(a, key):
    """A list of recipients, each 'name@domain' or 'Name <name@domain>'."""
    v = a.get(key)
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise _bad("%s is a list of email addresses" % key)
    out = []
    for x in v:
        x = x.strip()
        if not x:
            continue
        m = re.match(r"^(.*)<([^<>]+)>\s*$", x)
        addr = (m.group(2) if m else x).strip()
        if "," in x and not m:
            raise _bad("%s: put each address in its own list item" % key)
        if not _ADDR.match(addr):
            raise _bad("%r is not an email address" % x)
        out.append(x)
    if len(out) > 50:
        raise core.OpError("too_large", "%s has more than 50 addresses" % key)
    return out


def _paths(a, key):
    v = a.get(key)
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise _bad("%s is a list of file paths" % key)
    if len(v) > MAX_ATTACHMENTS:
        raise core.OpError("too_large", "at most %d attachments at a time" % MAX_ATTACHMENTS)
    out = []
    for p in v:
        p = os.path.expanduser(p.strip())
        if not p.startswith("/"):
            raise _bad("%r is not a full path; give it from the root, for example /home/user/Documents/report.pdf"
                       % p)
        if not os.path.isfile(p):
            raise core.OpError("not_found", "there is no file at %s" % p)
        out.append(p)
    return out


def _msg_ref(v, key="message", allow_all=False):
    """{folder, from?, subject?, which?, received?}: a message as the message list shows it."""
    if not isinstance(v, dict):
        raise _bad("%s is an object with the folder, and the sender or subject as shown in the message list" % key)
    extra = sorted(set(v) - set(MSG_KEYS))
    if extra:
        raise _bad("%s: unknown keys %s; it takes %s" % (key, ", ".join(extra), ", ".join(MSG_KEYS)))
    out = {"folder": _str(v, "folder", required=True, max_len=300)}
    for k in ("from", "subject"):
        s = _str(v, k, max_len=500)
        if s:
            out[k] = s
    rec = _str(v, "received", max_len=10)
    if rec:
        if not _DATE.match(rec):
            raise _bad("received is a date written YYYY-MM-DD, for example 2026-10-14")
        out["received"] = rec
    which = _enum(v, "which", WHICH if allow_all else WHICH[:3], default="only")
    out["which"] = which
    if not (out.get("from") or out.get("subject") or out.get("received")) and which == "only":
        raise _bad("%s: name the sender or the subject as shown in the message list" % key)
    return out


def _text(a, key):
    v = a.get(key)
    if v is None:
        return None
    if not isinstance(v, str):
        raise _bad("%s is text" % key)
    if len(v) > MAX_TEXT:
        raise core.OpError("too_large", "%s is longer than %d characters" % (key, MAX_TEXT))
    return v


def _detail(r):
    return {"bridge": r}


MAIN_CLASS = "mail.thunderbird"          # WM_CLASS of Thunderbird's main window (measured on cuw and in the dev image)
COMPOSE_CLASS = "msgcompose.thunderbird"  # a message window ("Write: <subject> - Thunderbird")
MAIN_ROLE = "3pane"   # WM_WINDOW_ROLE of the main window; a message opened in its own window shares the main
                      # window's WM_CLASS but has the role messageWindow (measured on cuw)


def _role(ctx, wid):
    try:
        rc, out, _err = ctx.sh(["xprop", "-id", "0x%08x" % wid, "WM_WINDOW_ROLE"], timeout=3.0)
    except Exception:  # noqa: BLE001 - no xprop: the role is unknown
        return None
    m = re.search(r'=\s*"([^"]*)"', out or "")
    return m.group(1) if rc == 0 and m else None


def _bring_to_front(ctx, compose_subject=None):
    """Bring Thunderbird's main window, or the message window with that subject, to the front, as a person does
 before looking at it: GNOME does not let an app raise its own window, so the window manager is asked. Best
 effort, for the harness's detail: {raised, why?}."""
    if ctx is None:
        return None
    try:
        wins = core._windows(ctx)
    except Exception as e:  # noqa: BLE001 - no window list (no X, no wmctrl): the tool's change is still made
        return {"raised": False, "why": str(e)[:160]}
    if compose_subject is None:
        cands = [w for w in wins if str(w.get("wm_class", "")).lower() == MAIN_CLASS]
        if len(cands) > 1:   # the main window and messages opened in their own windows: keep the main one
            cands = [w for w in cands if _role(ctx, w["id"]) == MAIN_ROLE]
    else:
        comp = [w for w in wins if str(w.get("wm_class", "")).lower() == COMPOSE_CLASS]
        want = " ".join(str(compose_subject).split()).lower()
        cands = [w for w in comp if want and want in " ".join(w["title"].split()).lower()]
        if not cands and len(comp) == 1:
            cands = comp
    if len(cands) != 1:
        return {"raised": False, "why": "%d matching windows" % len(cands)}
    w = cands[0]
    if w.get("active"):
        return {"raised": True, "already": True}
    try:
        rc, _out, err = ctx.sh(["wmctrl", "-i", "-a", "0x%08x" % w["id"]], timeout=5.0)
        if rc != 0:
            return {"raised": False, "why": (err or "").strip()[:160] or "wmctrl %s" % rc}
        deadline = time.time() + 1.5
        while time.time() < deadline:
            if core._active_window(ctx) == w["id"]:
                return {"raised": True}
            time.sleep(0.1)
    except Exception as e:  # noqa: BLE001
        return {"raised": False, "why": str(e)[:160]}
    return {"raised": False, "why": "the window did not come to the front"}


# == agent ops
@core.op("thunderbird.compose", "mutating", args=["kind"],
         optional=["message", "to", "cc", "bcc", "subject", "body", "attachments", "then", "from_address"])
def compose(a, ctx):
    """Write a new message, or a reply, reply to all or forward of a message in the list; keep it open, save it
 as a draft, or send it."""
    kind = _enum(a, "kind", KINDS)
    then = _enum(a, "then", THEN, default="keep_open")
    req = {"mode": kind, "then": then, "to": _addresses(a, "to"), "cc": _addresses(a, "cc"),
           "bcc": _addresses(a, "bcc"), "attachments": _paths(a, "attachments")}
    subject = _str(a, "subject", max_len=500)
    if subject:
        req["subject"] = subject
    body = _text(a, "body")
    if body:
        req["body"] = body
    sender = _str(a, "from_address", max_len=300)
    if sender:
        if not _ADDR.match(sender):
            raise _bad("from_address is one of your own email addresses")
        req["from"] = sender
    if kind == "new":
        if a.get("message") is not None:
            raise _bad("a new message answers no message; leave message out, or use kind reply or forward")
        if then == "send" and not req["to"]:
            raise _bad("a message to send needs at least one address in to")
        if then == "send" and not subject:
            raise _bad("a message to send needs a subject")
    else:
        req["message"] = _msg_ref(a.get("message"))
        if kind == "forward" and not req["to"]:
            raise _bad("a forward needs at least one address in to")
    r = bridge("compose", req, mutating=True)
    noun = {"new": "message", "reply": "reply", "reply_all": "reply to all", "forward": "forward"}[kind]
    action = r.get("action")
    front = _bring_to_front(ctx, r.get("subject") or subject or "") if action == "opened" else None
    summary = {"sent": "Sent the %s." % noun, "draft_saved": "Saved the %s to Drafts." % noun,
               "opened": "Opened the %s in a message window." % noun}.get(action, "Done.")
    out = {"summary": summary, "action": action, "kind": kind, "attachments": r.get("attachments", 0),
           "_detail": dict(_detail(r), front=front)}
    if r.get("message_id"):
        out["id"] = "msg-" + str(r["message_id"]).split("@")[0][-8:]
    return out


@core.op("thunderbird.edit_draft", "mutating", args=["subject"],
         optional=["add_to", "add_cc", "add_bcc", "remove_recipients", "new_subject", "replace_text", "add_text",
                   "attachments", "remove_attachments", "then"])
def edit_draft(a, ctx):
    """Change a message that is open in a message window (or saved in Drafts), named by its subject; then keep
 it open, save it, or send it. Recipients, text and attachments can be added, taken out or replaced, so a change
 of mind is undone with this same tool. Every change is checked before any is made."""
    req = {"subject": _str(a, "subject", required=True, max_len=500),
           "add_to": _addresses(a, "add_to"), "add_cc": _addresses(a, "add_cc"),
           "add_bcc": _addresses(a, "add_bcc"), "remove_recipients": _names(a, "remove_recipients", "recipients"),
           "attachments": _paths(a, "attachments"),
           "remove_attachments": _names(a, "remove_attachments", "attachment names", MAX_ATTACHMENTS),
           "then": _enum(a, "then", THEN, default="keep_open")}
    ns = _str(a, "new_subject", max_len=500)
    if ns:
        req["new_subject"] = ns
    rt = a.get("replace_text")
    if rt is not None:
        if not isinstance(rt, dict) or set(rt) - {"find", "replace"}:
            raise _bad("replace_text is {find, replace}: the text as shown in the message, and what goes there")
        find = _str(rt, "find", required=True, max_len=2000)
        rep = _text(rt, "replace")
        req["replace_text"] = {"find": find, "replace": rep or ""}
    txt = _text(a, "add_text")
    if txt:
        req["add_text"] = txt
    added = set(r.lower() for k in ("add_to", "add_cc", "add_bcc") for r in req[k])
    if added & set(r.lower() for r in req["remove_recipients"]):
        raise _bad("the same recipient is both added and removed")
    changes = [k for k in ("add_to", "add_cc", "add_bcc", "remove_recipients", "attachments", "remove_attachments")
               if req[k]] + [k for k in ("new_subject", "replace_text", "add_text") if k in req]
    if not changes and req["then"] == "keep_open":
        raise _bad("say what to change, or then: save_draft or send")
    r = bridge("edit_draft", req, mutating=True)
    action = r.get("action")
    front = _bring_to_front(ctx, r.get("subject") or req.get("new_subject") or req["subject"]) \
        if action == "opened" else None
    tail = {"sent": " and sent it", "draft_saved": " and saved it to Drafts", "opened": ""}.get(action, "")
    summary = ("Updated the message%s." % tail) if changes else {
        "sent": "Sent the message.", "draft_saved": "Saved the message to Drafts."}.get(action, "Done.")
    return {"summary": summary, "action": action, "changed": changes, "attachments": r.get("attachments", 0),
            "_detail": dict(_detail(r), front=front)}


def _names(a, key, what, limit=50):
    """A list of names as the screen shows them (recipients, attachments): non-empty texts."""
    v = a.get(key)
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise _bad("%s is a list of %s, as shown in the message window" % (key, what))
    out = [x.strip() for x in v if x.strip()]
    if len(out) > limit:
        raise core.OpError("too_large", "%s has more than %d items" % (key, limit))
    for x in out:
        if len(x) > 300:
            raise core.OpError("too_large", "%s: an item is longer than 300 characters" % key)
    return out


@core.op("thunderbird.show", "view", args=["folder"], optional=["message", "how", "attachment"])
def show(a, ctx):
    """Show a folder in the message list, and optionally select one of its messages so it shows in the reading
 pane (or open it in its own tab or window), or open one of its attachments in a tab."""
    folder = _str(a, "folder", required=True, max_len=300)
    req = {"folder": folder, "how": _enum(a, "how", HOW, default="list")}
    if a.get("message") is not None:
        m = a["message"]
        if not isinstance(m, dict):
            raise _bad("message is an object with the sender or subject as shown in the message list")
        m = dict(m, folder=folder)
        req["message"] = {k: v for k, v in _msg_ref(m).items() if k != "folder"}
    att = _str(a, "attachment", max_len=300)
    if att:
        if "message" not in req:
            raise _bad("an attachment belongs to a message: name the message too")
        req["attachment"] = att
    r = bridge("show", req)
    front = None if (r.get("shown") == "message" and req["how"] == "window") else _bring_to_front(ctx)
    if r.get("shown") == "attachment":
        summary = "Opened the attachment in a tab."
    elif r.get("shown") == "message":
        summary = {"list": "Showing the message.", "tab": "Opened the message in a tab.",
                   "window": "Opened the message in a window."}[req["how"]]
    else:
        summary = "Showing the folder."
    return {"summary": summary, "_detail": dict(_detail(r), front=front)}


@core.op("thunderbird.update_messages", "mutating", args=["messages"],
         optional=["star", "read", "add_tags", "remove_tags", "move_to", "copy_to", "delete"])
def update_messages(a, ctx):
    """Star or unstar, mark read or unread, tag, move, copy or delete messages named as in the message list."""
    sel = _msg_ref(a.get("messages"), key="messages", allow_all=True)
    req = {"messages": sel}
    for k in ("star", "read", "delete"):
        v = _bool(a, k)
        if v is not None:
            req["flag" if k == "star" else k] = v
    for k in ("add_tags", "remove_tags"):
        v = a.get(k)
        if v is None:
            continue
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
            raise _bad("%s is a list of tag names, as shown in the Tag menu" % k)
        req[k] = [x.strip() for x in v]
    for k in ("move_to", "copy_to"):
        v = _str(a, k, max_len=300)
        if v:
            req[k] = v
    if sum(1 for k in ("move_to", "copy_to") if k in req) + (1 if req.get("delete") else 0) > 1:
        raise _bad("choose one of move_to, copy_to or delete")
    if req.get("delete") is False:
        req.pop("delete")
    acts = [k for k in ("flag", "read", "add_tags", "remove_tags", "move_to", "copy_to", "delete") if k in req]
    if not acts:
        raise _bad("say what to do: star, read, add_tags, remove_tags, move_to, copy_to or delete")
    r = bridge("update_messages", req, mutating=True)
    server = _await_server(r, req, ctx)
    n = int(r.get("count") or 0)
    words = []
    if "flag" in req:
        words.append("starred" if req["flag"] else "unstarred")
    if "read" in req:
        words.append("marked read" if req["read"] else "marked unread")
    if "add_tags" in req or "remove_tags" in req:
        words.append("tagged")
    if "move_to" in req:
        words.append("moved")
    if "copy_to" in req:
        words.append("copied")
    if req.get("delete"):
        words.append("deleted")
    what = ", ".join(words[:-1]) + (" and " if len(words) > 1 else "") + words[-1]
    # No count in the receipt: with {which: all} or a sender, a count would tell the agent how many messages there
    # are, which it should read off the list. The plural follows what the agent named, not
    # what matched; the count is the harness's, in _detail.
    out = {"summary": "%s the message%s." % (what[:1].upper() + what[1:], "s" if sel["which"] == "all" else ""),
           "_detail": dict(_detail(r), server=server, count=n)}
    if r.get("created_tags"):
        out["new_tags"] = r["created_tags"]
    return out


def _imap_path(ref):
    """A bridge folder ref of an IMAP folder to its server mailbox name (/INBOX/Suppliers -> INBOX/Suppliers)."""
    if not ref or not ref.get("imap") or not ref.get("path"):
        return None
    return mail("seed").server_path(ref["path"].strip("/"))


SERVER_WAIT_S = 8.0


def _await_server(r, req, ctx, wait_s=None):
    """After a move, copy or delete, wait until the server's mailbox shows it (Thunderbird plays queued IMAP moves
 back when a folder is next updated, so the bridge is asked to update the folders between looks). Returns what
 was seen, for the harness: the checker reads the server, and the screen already shows the change."""
    if not r.get("dest") or not r.get("message_ids"):
        return None
    try:
        cfg = config()
    except core.OpError:
        return None
    md = mail("maildir")
    root = os.path.join(cfg["mail_root"], "Maildir")
    mids = set(m.strip().strip("<>") for m in r["message_ids"])
    src, dst = _imap_path(r.get("source")), _imap_path(r.get("dest"))
    moving = "move_to" in req or req.get("delete")

    def ids(folder):
        return set(k.strip("<>") for k in md.message_ids(root, folder))

    def done():
        try:
            if moving and src and mids & ids(src):
                return False
            if dst and not mids <= ids(dst):
                return False
        except md.MaildirError:
            return False
        return True

    wait_s = SERVER_WAIT_S if wait_s is None else wait_s
    budget = min(wait_s, (ctx.budget_s() - 2.0) if ctx else wait_s)
    t0 = time.time()
    while not done():
        if time.time() - t0 > budget:
            return {"in_sync": False, "waited_s": round(time.time() - t0, 2)}
        try:
            bridge("sync_folders", {"folders": [f["display"] for f in (r.get("source"), r.get("dest")) if f]},
                   timeout=10.0)
        except core.OpError:
            pass
        time.sleep(0.3)
    return {"in_sync": True, "waited_s": round(time.time() - t0, 2)}


@core.op("thunderbird.save_attachments", "mutating", args=["message", "to_folder"], optional=["names", "save_as"])
def save_attachments(a, ctx):
    """Save attachments of one message, named as in the message list, into a folder on disk."""
    req = {"message": _msg_ref(a.get("message")), "to_dir": _str(a, "to_folder", required=True, max_len=500)}
    if not req["to_dir"].startswith("/"):
        raise _bad("to_folder is a full path, for example /home/user/Documents")
    names = a.get("names")
    if names is not None:
        if not isinstance(names, list) or not all(isinstance(x, str) and x.strip() for x in names):
            raise _bad("names is a list of attachment names, as shown under the message")
        req["names"] = [x.strip() for x in names]
    sa = _str(a, "save_as", max_len=255)
    if sa:
        if "/" in sa:
            raise _bad("save_as is a file name, not a path; the folder goes in to_folder")
        req["save_as"] = sa
    r = bridge("save_attachments", req, mutating=True)
    n = int(r.get("count") or 0)
    # No count: without names it would say how many attachments the message has (read from the screen instead).
    named = req.get("names") or []
    out = {"summary": "Saved the attachment%s to %s." % ("" if len(named) == 1 or sa else "s", req["to_dir"]),
           "_detail": dict(_detail(r), count=n)}
    if sa:
        out["file"] = os.path.join(req["to_dir"], sa)
    return out


@core.op("thunderbird.create_folder", "mutating", args=["name"], optional=["parent"])
def create_folder(a, ctx):
    """Create a mail folder under a folder or an account, as shown in the folder pane."""
    name = _str(a, "name", required=True, max_len=120)
    if "/" in name or "\\" in name:
        raise _bad("a folder name has no slashes; put the folder it goes in under parent")
    parent = _str(a, "parent", max_len=300)
    if not parent:
        parent = _default_account_name()
    r = bridge("create_folder", {"parent": parent, "name": name}, mutating=True)
    return {"summary": "Created the folder %s under %s." % (name, parent), "_detail": _detail(r)}


def _default_account_name():
    try:
        st = bridge("state", {"messages": False})
        for acc in st.get("accounts") or []:
            if acc.get("default"):
                return acc["name"]
    except core.OpError:
        pass
    raise core.OpError("bad_argument", "name the parent folder or account as shown in the folder pane")


@core.op("thunderbird.create_filter", "mutating", args=["name", "actions"],
         optional=["conditions", "match", "when", "account", "enabled", "run_now_on"])
def create_filter(a, ctx):
    """Create a message filter (Tools, Message Filters): conditions on incoming mail and what to do with it."""
    req = {"name": _str(a, "name", required=True, max_len=200),
           "match": _enum(a, "match", ("all", "any", "every_message"), default="all")}
    conds = a.get("conditions") or []
    if not isinstance(conds, list):
        raise _bad("conditions is a list of {field, op, value}")
    clean = []
    for c in conds:
        if not isinstance(c, dict) or set(c) - {"field", "op", "value"}:
            raise _bad("a condition is {field, op, value}")
        f = _enum(c, "field", FIELDS)
        o = _enum(c, "op", OPS)
        v = c.get("value")
        if f is None or o is None or not isinstance(v, str) or not v.strip():
            raise _bad("a condition needs field, op and a value")
        clean.append({"field": f, "op": o, "value": v.strip()})
    if req["match"] == "every_message":
        if clean:
            raise _bad("match every_message takes no conditions")
    elif not clean:
        raise _bad("give at least one condition, or match every_message")
    req["conditions"] = clean
    acts = a.get("actions")
    if not isinstance(acts, list) or not acts:
        raise _bad("actions is a list of at least one {action, value}")
    clean_a = []
    for x in acts:
        if not isinstance(x, dict) or set(x) - {"action", "value"}:
            raise _bad("an action is {action, value}")
        act = _enum(x, "action", ACTIONS)
        if act is None:
            raise _bad("an action needs its action")
        val = x.get("value")
        if act in VALUE_ACTIONS:
            if not isinstance(val, str) or not val.strip():
                raise _bad("the action %s needs a value" % act)
            val = val.strip()
            if act == "set_priority" and val.lower() not in PRIORITIES:
                raise _bad("set_priority takes highest, high, normal, low or lowest")
            if act == "set_priority":
                val = val.lower()
            if act == "forward" and not _ADDR.match(val):
                raise _bad("forward takes an email address")
            clean_a.append({"action": act, "value": val})
        else:
            if val not in (None, ""):
                raise _bad("the action %s takes no value" % act)
            clean_a.append({"action": act})
    req["actions"] = clean_a
    when = a.get("when")
    if when is not None:
        if not isinstance(when, list) or not when or any(w not in WHEN for w in when):
            raise _bad("when is a list from %s" % ", ".join(WHEN))
        req["when"] = list(when)
    acct = _str(a, "account", max_len=300)
    if acct:
        req["account"] = acct
    en = _bool(a, "enabled")
    if en is not None:
        req["enabled"] = en
    run = _str(a, "run_now_on", max_len=300)
    if run:
        if when is not None and "manual" not in when:
            raise _bad("run_now_on needs manual among when")
        req["run_now_on"] = run
    r = bridge("create_filter", req, mutating=True)
    summary = "Created the filter %s%s." % (req["name"], " and ran it on %s" % run if run else "")
    return {"summary": summary, "_detail": _detail(r)}


@core.op("thunderbird.set_identity", "mutating", args=[],
         optional=["identity", "name", "email", "organization", "reply_to", "signature", "signature_html",
                   "quote_original", "reply_position"])
def set_identity(a, ctx):
    """Change the sending identity's settings: name, address, organization, reply-to, signature, quoting."""
    req = {}
    for k, n in (("identity", 300), ("name", 200), ("email", 300), ("organization", 200), ("reply_to", 300)):
        v = a.get(k)
        if v is not None:
            if not isinstance(v, str):
                raise _bad("%s is text" % k)
            req[k] = v.strip()
    for k in ("email", "reply_to"):
        if req.get(k) and not _ADDR.match(req[k]):
            raise _bad("%s is an email address" % k)
    sig = a.get("signature")
    if sig is not None:
        if not isinstance(sig, str) or len(sig) > 5000:
            raise _bad("signature is text, at most 5000 characters")
        req["signature"] = sig
        req["signature_html"] = bool(_bool(a, "signature_html"))
    elif a.get("signature_html") is not None:
        raise _bad("signature_html goes with a signature")
    q = _bool(a, "quote_original")
    if q is not None:
        req["quote_original"] = q
    rp = _enum(a, "reply_position", ("above", "below"))
    if rp:
        req["reply_position"] = rp
    if not [k for k in req if k != "identity"]:
        raise _bad("say what to change")
    r = bridge("set_identity", req, mutating=True)
    changed = r.get("changed") or []
    return {"summary": "Updated the %s." % _join([c.replace("_", " ") for c in changed]), "changed": changed,
            "_detail": _detail(r)}


def _join(words):
    words = list(words) or ["identity"]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


# == harness ops
@core.op("thunderbird.properties", "read", optional=["folder"])
def properties(a, ctx):
    """The folder shown (or the folder named) and the selected message, as the folder's Properties and the message
 list show them: the folder's name and its total and unread counts; the message's sender, subject, date and
 attachment names. Reads only, brings no window to the front (contract section 6)."""
    want = _str(a, "folder", max_len=300)
    cfg = config()
    root = os.path.join(cfg["mail_root"], "Maildir")
    md, msg = mail("maildir"), mail("message")
    names = md.list_folders(root)
    selected = []
    shown = None
    try:
        ui = bridge("ui_state", {}).get("mail_tab") or {}
        shown = ((ui.get("folder") or {}).get("path") or "").strip("/") or None
        selected = ui.get("selected") or []
    except core.OpError:
        pass
    if want:
        hit = [n for n in names if n.lower() == want.lower().strip("/")]
        if not hit:
            raise core.OpError("not_found", "no folder named %s; the folders are %s" % (want, ", ".join(names)))
        folder, selected = hit[0], []
    else:
        hit = [n for n in names if shown and n.lower() == shown.lower()]
        folder = hit[0] if hit else None
        if folder is None:
            return {"summary": "Mail folders: %s. The folder shown could not be read." % ", ".join(names)}
    items = []
    for m in md.read_folder(root, folder, with_raw=True):
        if "trashed" in m["flags"]:
            continue
        s = msg.summarize(m.pop("raw"))
        s["seen"] = "seen" in m["flags"]
        items.append(s)
    unread = sum(1 for i in items if not i["seen"])
    out = "Folder %s: %d message%s, %d unread; folders: %s." % (
        folder, len(items), "" if len(items) == 1 else "s", unread, ", ".join(names))
    ids = set(str(x).strip("<>") for x in selected)  # the add-on's ids have no angle brackets
    sel = [i for i in items if str(i.get("message_id") or "").strip("<>") in ids]
    if sel:
        parts = []
        for i in sel[:3]:
            atts = [x["name"] for x in i.get("attachments") or []]
            parts.append("from %s, subject %s, dated %s, %s" % (i.get("from"), i.get("subject"), i.get("date"),
                         ("attachments " + ", ".join(atts)) if atts else "no attachments"))
        out += " Selected message: " + " | ".join(parts) + "."
    elif not want:
        out += " No message is selected."
    return {"summary": out}


@core.op("thunderbird.locate", "read", args=["anchor"], internal=True)
def locate(a, ctx):
    """A screen rectangle for an anchor: {folder}, {message: {folder, from, subject, which}}, {compose: subject,
 field?: to|cc|bcc|subject|body|attachments|send|from}, {window: main}, {message_pane: true} or {message_count: true}
 (the message list's header count, "8 Messages", which changes when an email pop-up arrives). ``reveal: true``
 in a folder or message anchor first brings it into view, as a person scrolls before pointing (the user's
 pointer only; it changes the view, never the mail)."""
    anchor = a["anchor"]
    if not isinstance(anchor, dict) or not anchor:
        raise _bad("anchor is an object")
    req = {}
    if "message" in anchor:
        ref = _msg_ref(anchor["message"])
        hit = bridge("find_messages", ref)
        msgs = hit.get("messages") or []
        if len(msgs) != 1:
            raise core.OpError("not_found" if not msgs else "ambiguous",
                               "no message matches the anchor" if not msgs else "more than one message matches the anchor")
        req = {"folder": ref["folder"], "message_id": msgs[0]["message_id"]}
    elif "folder" in anchor:
        req = {"folder": anchor["folder"]}
    elif "compose" in anchor:
        req = {"compose": anchor["compose"]}
        if anchor.get("field"):
            req["field"] = anchor["field"]
    elif anchor.get("window") == "main":
        req = {"window": "main"}
    elif anchor.get("message_pane"):
        req = {"message_pane": True}
    elif anchor.get("message_count"):
        req = {"message_count": True}
    else:
        raise _bad("anchor is {folder}, {message}, {compose, field}, {window: main}, {message_pane: true} or "
                   "{message_count: true}")
    if anchor.get("reveal") and ("folder" in req or "message_id" in req):
        req["reveal"] = True
    r = bridge("locate", {"anchor": req})
    out = {"summary": "Located." if r.get("visible") else "Not visible on screen.", "rect": r.get("rect"),
           "visible": bool(r.get("visible"))}
    if r.get("reason"):
        out["reason"] = r["reason"]
    return out


def _server_view(cfg, max_per_folder=500, include_deleted=False):
    """Every server folder's messages. A message flagged deleted (IMAP \\Deleted, waiting for expunge, as a
 replaced draft is) is left out unless include_deleted."""
    md, msg = mail("maildir"), mail("message")
    root = os.path.join(cfg["mail_root"], "Maildir")
    folders = {}
    for f in md.list_folders(root):
        items = []
        for m in md.read_folder(root, f, with_raw=True)[-max_per_folder:]:
            if "trashed" in m["flags"] and not include_deleted:
                continue
            s = msg.summarize(m.pop("raw"))
            s.update(flags=m["flags"], keywords=m["keywords"], recent=m["recent"])
            items.append(s)
        folders[f] = items
    return folders


def _local_view(profile_dir, max_per_folder=500):
    mb, msg = mail("mboxstore"), mail("message")
    out = {}
    for f in mb.list_folders(profile_dir):
        items = []
        for m in mb.read_folder(profile_dir, f)[-max_per_folder:]:
            s = msg.summarize(m["raw"])
            s.update(flags=m["flags"], keys=m["keys"])
            items.append(s)
        out[f] = items
    return out


def _now_iso():
    import datetime as _dt
    return _dt.datetime.now().astimezone().isoformat()


def _iso_epoch(iso):
    import datetime as _dt
    try:
        return _dt.datetime.fromisoformat(str(iso)).timestamp()
    except (TypeError, ValueError):
        return None


def _profile_dir():
    return os.path.join(HOME, ".thunderbird", mail("profile").PROFILE_NAME)


@core.op("thunderbird.snapshot", "read", optional=["client", "server", "max_per_folder", "include_deleted"],
         internal=True)
def snapshot(a, ctx):
    """The mail state for the checker: the server mailbox (every folder, flags, attachments), everything sent over
 SMTP, Thunderbird's own view (accounts, identities, filters, tags, open message windows) and its files."""
    cfg = config()
    n = int(a.get("max_per_folder") or 500)
    # the VM's own clock when the snapshot was taken: a scenario's start.clock may set the VM's time far from the
    # host's, and every time below (sent, delivered, seeded dates) is on the VM's clock; the collector subtracts
    # (vm_epoch minus its own time) to put them on the call's clock
    out = {"summary": "", "clock": {"vm_epoch": time.time(), "vm_iso": _now_iso()}, "server": None, "sent": [],
           "client": None, "local_folders": None, "disk": {}, "seed": None, "delivered": []}
    if a.get("server", True):
        out["server"] = _server_view(cfg, n, bool(a.get("include_deleted")))
        out["sent"] = mail("mailserver").read_spool(cfg["mail_root"])
        for e in out["sent"]:
            e["epoch"] = _iso_epoch(e.get("time"))
    prof = _profile_dir()
    out["local_folders"] = _local_view(prof, n) if os.path.isdir(prof) else {}
    pr = mail("profile")
    prefs = pr.read_prefs(os.path.join(prof, "prefs.js"))
    out["disk"]["identity_prefs"] = {k: v for k, v in prefs.items() if k.startswith("mail.identity.")}
    filters = {}
    for base in ("ImapMail", "Mail"):
        d = os.path.join(prof, base)
        if os.path.isdir(d):
            for sub in sorted(os.listdir(d)):
                fr = os.path.join(d, sub, "msgFilterRules.dat")
                if os.path.isfile(fr):
                    filters["%s/%s" % (base, sub)] = pr.read_filter_rules(fr)
    out["disk"]["filters"] = filters
    try:
        with open(os.path.join(cfg["mail_root"], "seed_applied.json")) as f:
            out["seed"] = json.load(f)
    except (IOError, OSError, ValueError):
        pass
    if isinstance(out["seed"], dict):
        # the seeded messages as a list, the form the checker reads: [{id, message_id, folder, date}]
        rep = out["seed"].get("report") or {}
        out["seed"]["messages"] = [dict(v, id=k) for k, v in sorted((rep.get("messages") or {}).items())]
        out["seed"]["later"] = sorted((rep.get("later") or {}).keys())
    out["delivered"] = []
    try:
        with open(os.path.join(cfg["mail_root"], mail("seed").DELIVERED_FILE)) as f:
            out["delivered"] = [json.loads(x) for x in f if x.strip()]
    except (IOError, OSError, ValueError):
        pass
    if a.get("client", True):
        try:
            st = bridge("state", {"max_messages_per_folder": n})
            st.update(bridge("ui_state", {}))
            st["available"] = True
            out["client"] = st
        except core.OpError as e:
            out["client"] = {"available": False, "error": e.message}
    nsrv = sum(len(v) for v in (out["server"] or {}).values())
    out["summary"] = "%d server messages, %d sent, client %s." % (
        nsrv, len(out["sent"]), "up" if (out["client"] or {}).get("available") else "down")
    return out


@core.op("thunderbird.deliver", "mutating", optional=["popup", "message", "folder", "wait_s", "refresh"],
         internal=True)
def deliver(a, ctx):
    """A new message arrives in a server folder now (default Inbox), as if a colleague had just sent it, and the
 op waits until Thunderbird lists it. ``popup`` delivers the seed's deliver_later message of that pop-up id; ``message`` delivers an ad hoc one (from, subject, body, to?, cc?, attachments?, date?). The
 receipt's ``seen_at`` is what a pop-up's due rule needs; every delivery is logged in delivered.jsonl."""
    cfg = config()
    md, msg, sd = mail("maildir"), mail("message"), mail("seed")
    popup = _str(a, "popup", max_len=200)
    if popup and a.get("message") is not None:
        raise _bad("give popup or message, not both")
    if popup:
        try:
            entry, key = sd.later_entry(cfg["mail_root"], popup)
        except sd.SeedError as e:
            raise core.OpError("not_found", str(e))
        entry = dict(entry)
        folder = a.get("folder") or entry.pop("folder", None) or "Inbox"
    else:
        m = a.get("message")
        if not isinstance(m, dict):
            raise _bad("give popup (a pop-up id of the mail seed) or message: from, subject, body, and optionally "
                       "to, cc, attachments, date")
        entry = dict(m)
        key = "deliver/%s" % uuid.uuid4().hex
        folder = a.get("folder") or entry.pop("folder", None) or "Inbox"
        atts = []
        for att in entry.get("attachments") or []:
            if isinstance(att, dict) and att.get("path"):
                with open(att["path"], "rb") as f:
                    atts.append({"name": att.get("name") or os.path.basename(att["path"]),
                                 "b64": base64.b64encode(f.read()).decode("ascii")})
            else:
                atts.append(att)
        if atts:
            entry["attachments"] = atts
    if "raw_b64" not in entry and not entry.get("to"):
        acct = _account(cfg)
        if acct:
            entry["to"] = [acct["email"]]
    entry.pop("popup", None)
    entry.pop("note", None)
    entry.pop("raw_sha256", None)
    if sd.is_local(folder):
        raise _bad("a message arrives in a server folder, not in Local Folders")
    try:
        raw, when, mid = sd.build_entry(entry, key)
    except (msg.MessageError, sd.SeedError) as e:
        raise _bad(str(e))
    t0 = time.time()
    path = md.deliver(os.path.join(cfg["mail_root"], "Maildir"), raw, sd.server_path(folder), when=when)
    out = {"summary": "Delivered.", "message_id": mid, "folder": folder, "file": path, "delivered_at": t0,
           "client_seen": False}
    if popup:
        out["popup"] = popup
    if a.get("refresh", True):
        try:
            bridge("refresh", {"folder": folder})
        except core.OpError as e:
            out["refresh_error"] = e.message
    wait_s = float(a.get("wait_s", 10.0))
    deadline = time.time() + min(wait_s, ctx.budget_s() - 1.0 if ctx else wait_s)
    while time.time() < deadline:
        try:
            r = bridge("has_message", {"message_id": mid}, timeout=5.0)
            if r.get("found"):
                out.update(client_seen=True, seen_at=time.time(), seen_after_ms=round((time.time() - t0) * 1000))
                break
        except core.OpError:
            pass
        time.sleep(0.25)
    try:
        with open(os.path.join(cfg["mail_root"], sd.DELIVERED_FILE), "a") as f:
            f.write(json.dumps({k: out.get(k) for k in ("popup", "message_id", "folder", "delivered_at",
                                                        "client_seen", "seen_at")}) + "\n")
    except (IOError, OSError):
        pass
    out["summary"] = "Delivered%s." % (" and shown in Thunderbird" if out["client_seen"] else
                                        ", not yet shown in Thunderbird")
    return out


def _account(cfg):
    try:
        with open(os.path.join(cfg["mail_root"], "accounts.json")) as f:
            return json.load(f).get("account")
    except (IOError, OSError, ValueError):
        return None


def _thunderbird_running():
    return mail("tbproc").running()


@core.op("thunderbird.load_seed", "mutating", optional=["bundle", "bundle_path", "stop_thunderbird"],
         internal=True)
def load_seed(a, ctx):
    """Write a scenario's mail (a cuw-mail-bundle/1) into a fresh mailbox and Thunderbird profile, and make sure
 the mail server runs. Thunderbird must be closed (or stop_thunderbird: true). The same as the command
 ``python3 -m cuw_mail.seed <bundle>`` that the setup executor runs."""
    bundle = a.get("bundle")
    if bundle is None and a.get("bundle_path"):
        try:
            with open(a["bundle_path"]) as f:
                bundle = json.load(f)
        except (IOError, OSError, ValueError) as e:
            raise _bad("cannot read bundle_path: %s" % e)
    if not isinstance(bundle, dict):
        raise _bad("give bundle (an object) or bundle_path")
    if _thunderbird_running() and not a.get("stop_thunderbird"):
        raise core.OpError("unavailable", "Thunderbird is running; close it first or pass stop_thunderbird")
    sd = mail("seed")
    cfg_path = CONFIG_PATH if os.path.isfile(CONFIG_PATH) else None
    try:
        rep = sd.apply_and_start(bundle, home=HOME, config_path=cfg_path, stop_thunderbird=True)
    except (sd.SeedError, ValueError, KeyError) as e:
        raise core.OpError("bad_argument", "the seed cannot be applied: %s" % e)
    except RuntimeError as e:
        raise core.OpError("unavailable", str(e))
    return {"summary": "Seeded %d server and %d local messages, %d filters." % (
        rep["server_messages"], rep["local_messages"], rep["filters"]), "report": rep, "server": rep["server"]}


@core.op("thunderbird.install_bridge", "mutating", optional=["profile"], internal=True)
def install_bridge(a, ctx):
    """Put the bridge add-on into an existing profile (one an OSWorld config step unpacked) and let it load at the
 next start. Thunderbird must be closed. The seeder does the same for the profiles it writes."""
    if _thunderbird_running():
        raise core.OpError("unavailable", "Thunderbird is running; close it first")
    pr = mail("profile")
    prof = a.get("profile") or pr.default_profile_dir(HOME)
    if not os.path.isdir(prof):
        raise core.OpError("not_found", "no Thunderbird profile at %s" % prof)
    res = pr.install_bridge(prof)
    pr.set_prefs(os.path.join(prof, "prefs.js"), pr.SIDELOAD_PREFS)
    return {"summary": "Installed the bridge add-on.", "profile": prof, "addon": res}


@core.op("thunderbird.status", "read", optional=["wait_s"], internal=True)
def status(a, ctx):
    """The mail server's ports, whether Thunderbird runs, and the bridge's ping (waiting up to wait_s for it)."""
    cfg = config()
    out = {"server": mail("mailserver").status(cfg), "thunderbird_running": _thunderbird_running()}
    wait_s = float(a.get("wait_s") or 0)
    b = mail("bridge")
    try:
        if _BRIDGE is not None:
            out["bridge"] = _BRIDGE("ping", {}, 3.0)
        elif wait_s > 0:
            out["bridge"] = b.wait_ready(timeout=min(wait_s, ctx.budget_s() - 1.0 if ctx else wait_s))
        else:
            out["bridge"] = b.call("ping", timeout=3.0)
    except b.BridgeError as e:
        out["bridge"] = {"error": e.message}
    ok = out["server"]["smtp"] and out["server"]["imap"] and "error" not in out["bridge"]
    out["summary"] = "Mail ready." if ok else "Mail not ready."
    out["ready"] = bool(ok)
    return out


@core.op("thunderbird.wait_ready", "mutating", optional=["wait_s"], internal=True)
def wait_ready(a, ctx):
    """After setup starts Thunderbird: wait for the bridge and for every server folder to list what the server
 holds, then turn the new-mail alert on, so seeded mail never pops up and mail delivered later does."""
    cfg = config()
    wait_s = float(a.get("wait_s") or 20.0)
    deadline = time.time() + min(wait_s, (ctx.budget_s() - 1.0) if ctx else wait_s)
    md = mail("maildir")
    root = os.path.join(cfg["mail_root"], "Maildir")
    want = {}
    for f in md.list_folders(root):
        disp = "Inbox" if f == "INBOX" else ("Inbox/" + f[6:] if f.startswith("INBOX/") else f)
        want[disp] = len(md.read_folder(root, f))
    last, synced = None, False
    while time.time() < deadline:
        try:
            last = bridge("folder_counts", {"sync": True}, timeout=8.0)
            if all(last.get(k) == v for k, v in want.items()):
                synced = True
                break
        except core.OpError as e:
            last = {"error": e.message}
        time.sleep(0.5)
    if not synced:
        raise core.OpError("timeout", "Thunderbird did not list the seeded mail in time: %s vs %s" % (last, want),
                           effect="none")
    time.sleep(1.0)  # let the first-sync biff settle before alerts come on
    bridge("set_alerts", {"on": True}, mutating=True)
    return {"summary": "Thunderbird synced %d folders; new-mail alerts on." % len(want), "counts": last}


@core.op("thunderbird.discard_compose", "mutating", internal=True)
def discard_compose(a, ctx):
    """Close every open message window without saving (setup resets only)."""
    r = bridge("discard_compose", {}, mutating=True)
    return {"summary": "Closed %d message windows." % r.get("closed", 0), "closed": r.get("closed", 0)}
