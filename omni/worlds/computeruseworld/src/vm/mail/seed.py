# the scenario mail seed: validate, bundle on the host (files inlined), apply in the VM (Thunderbird closed)
"""A scenario's mailbox at t = 0, written by the cell agent as ``data/scenarios/<id>/mail/seed.json``.

In plain words: the seed says whose mailbox it is, which folders exist, which messages sit where (with their
attachments, read or starred state and tags), which messages arrive later during the call (email pop-ups), and any
filters already set up. The host turns it into a bundle with every file inlined; in the VM the bundle is written into
a fresh Maildir (the IMAP side), Local Folders (mbox files) and a fresh Thunderbird profile, before Thunderbird starts.

Format ``cuw-mail-seed/1`` (every key but ``format`` and ``account`` optional)::

 {"format": "cuw-mail-seed/1",
 "account": {"name": "Alex Morgan", "email": "alex.morgan@harborline.test",
 "organization": "Harborline", "signature": "Alex Morgan\\nPurchasing", "signature_html": false,
 "reply_to": null, "account_name": null},
 "folders": ["Inbox/Suppliers", "Projects", "Bills"], # extra server folders (Inbox, Drafts, Sent, Trash,
 # Junk, Archives, Templates always exist)
 "local_folders": ["Old bills"], # folders under Local Folders
 "messages": [
 {"id": "price_list", "folder": "Inbox", "from": "Dana Whitfield <dana.whitfield@larkfield.test>",
 "to": ["Alex Morgan <alex.morgan@harborline.test>"], "cc": [], "subject": "Q3 price list",
 "date": "-2d 09:14", "body": "Hi Alex,...", "html": null,
 "attachments": [{"src": "inputs/q3_prices.pdf"}, {"name": "notes.txt", "text": "..."}],
 "flags": ["seen", "flagged"], "tags": ["Important"]},
 {"id": "aws_invoice", "folder": "Bills", "raw_file": "mail/messages/aws.eml", "flags": ["seen"]}],
 "deliver_later": [ # email pop-ups: delivered when the pop-up fires
 {"popup": "accountant_followup", "folder": "Inbox", "from": "Marit <marit@solberg.test>",
 "subject": "One more for December", "date": "now", "body": "..."}],
 "mbox_imports": [{"src": "mail/osworld_bills.mbox", "folder": "Local Folders/Old bills"}],
 "filters": [{"name": "Promotions", "match": "all",
 "conditions": [{"field": "subject", "op": "contains", "value": "discount"}],
 "actions": [{"action": "move_to_folder", "value": "Local Folders/Promotions"}],
 "when": ["new_mail", "manual"], "enabled": true}],
 "tags": [{"label": "Supplier", "color": "#3366cc"}],
 "prefs": {"mail.identity.id1.auto_quote": true},
 "notes": "for reviewers, never read"}

Folder names are as the folder pane shows them: ``Inbox``, ``Inbox/Suppliers``, ``Bills`` (server side) and
``Local Folders/Old bills``. ``date`` forms are in ``message.py``. ``flags``: seen, flagged, replied, forwarded,
draft (IMAP's ``\\Seen``, ``\\Flagged``, ``\\Answered``, ``\\Draft``, ``$Forwarded`` are read the same).
``tags`` are tag labels (Important, Work, Personal, To Do, Later, or one declared under ``tags``). Filter fields,
ops and actions are the ``thunderbird_create_filter`` tool's.

A message is either built from its fields (``from`` and ``subject`` required) or taken as a raw ``.eml`` file
(``raw_file``; then only ``id``, ``folder``, ``flags``, ``tags``, ``message_id`` and ``note`` go with it). A raw
message keeps its bytes; only Thunderbird's own ``X-Mozilla-*`` headers are dropped and a Message-ID is added when it
has none. Every message's Message-ID is stable: its own, ``message_id``, or one keyed by the account and the seed id
(``message_ids`` gives them on the host, so checks can name seeded messages by id).

``deliver_later`` entries are messages keyed by the pop-up id of the scenario's ``popups`` (``via: email``); the op
``thunderbird.deliver {popup}`` delivers one into its server folder (default Inbox) when the pop-up fires. They
take the message fields (or ``raw_file``) and ``folder``; no flags (a new message is unread).

File paths (``src``, ``raw_file``) are relative to the scenario's data folder (``data/scenarios/<id>/``) or start
with ``library/`` (the shared Studio library, ``data/media/library``).

Commands::

 python3 seed.py check SEED --data DIR [--library DIR] # host: every problem, or "ok"
 python3 seed.py bundle SEED --data DIR [--library DIR] -o OUT # host: the bundle with every file inlined
 python3 seed.py ids SEED --data DIR # host: seed id -> Message-ID
 cd /home/user/.cuw && python3 -m cuw_mail.seed BUNDLE # VM: apply (closes Thunderbird if running),
 # start the mail server; prints the report
"""

import base64
import email
import email.policy
import email.utils
import hashlib
import json
import os
import shutil
import socket
import sys
import urllib.parse

try:
    from . import maildir, mboxstore, message, profile
except ImportError:  # loaded as a plain module (tests, scripts)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import maildir  # noqa: E402
    import mboxstore  # noqa: E402
    import message  # noqa: E402
    import profile  # noqa: E402

FORMAT = "cuw-mail-seed/1"
BUNDLE_FORMAT = "cuw-mail-bundle/1"
SEED_KEYS = {"format", "account", "folders", "local_folders", "messages", "deliver_later", "mbox_imports", "filters",
             "tags", "prefs", "notes", "auto_replies"}
AUTO_REPLY_FILE = "auto_replies.json"  # under mail_root: replies the SMTP sink delivers when a sent message matches
AUTO_REPLY_WHEN = {"to", "subject_re", "body_re", "attachment_re"}
ACCOUNT_KEYS = {"name", "email", "organization", "signature", "signature_html", "reply_to", "account_name"}
BUILT_KEYS = {"from", "to", "cc", "bcc", "reply_to", "subject", "date", "body", "html", "attachments",
              "in_reply_to", "references", "headers"}
COMMON_KEYS = {"id", "folder", "flags", "tags", "message_id", "note", "raw_file", "raw_b64", "raw_sha256"}
MESSAGE_KEYS = BUILT_KEYS | COMMON_KEYS
LATER_KEYS = (BUILT_KEYS | COMMON_KEYS | {"popup"}) - {"id", "flags", "tags"}
ATTACH_KEYS = {"src", "name", "content_type", "text", "b64", "sha256"}
FILTER_KEYS = {"name", "enabled", "match", "conditions", "actions", "when"}
FLAGS = {"seen", "flagged", "replied", "forwarded", "draft"}
FLAG_ALIASES = {"\\seen": "seen", "\\flagged": "flagged", "\\answered": "replied", "\\draft": "draft",
                "$forwarded": "forwarded", "answered": "replied", "read": "seen", "starred": "flagged"}
LOCAL_PREFIX = "Local Folders"
BUILTIN_TAGS = {"important": "$label1", "work": "$label2", "personal": "$label3", "to do": "$label4",
                "later": "$label5"}
FIELDS = {"subject": "subject", "from": "from", "to": "to", "cc": "cc", "to_or_cc": "to or cc",
          "any_address": "all addresses", "body": "body"}
OPS = {"contains": "contains", "does_not_contain": "doesn't contain", "is": "is", "is_not": "isn't",
       "begins_with": "begins with", "ends_with": "ends with"}
ACTIONS = {"move_to_folder": "Move to folder", "copy_to_folder": "Copy to folder", "forward": "Forward",
           "add_tag": "AddTag", "mark_read": "Mark read", "mark_unread": "Mark unread", "star": "Mark flagged",
           "delete": "Delete", "stop": "Stop execution", "set_priority": "Change priority"}
VALUE_ACTIONS = {"move_to_folder", "copy_to_folder", "forward", "add_tag", "set_priority"}
WHEN = {"new_mail": 1, "manual": 16, "after_sending": 64, "archiving": 128, "periodic": 256}
PRIORITY_NAMES = {"highest": "Highest", "high": "High", "normal": "Normal", "low": "Low", "lowest": "Lowest"}
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
LATER_FILE = "later.json"           # under mail_root: the bundle's deliver_later entries, by pop-up id
DELIVERED_FILE = "delivered.jsonl"  # under mail_root: one line per delivery during the call


class SeedError(ValueError):
    """A seed that cannot be applied."""


# == names
def is_local(folder):
    f = str(folder).strip().strip("/")
    return f == LOCAL_PREFIX or f.startswith(LOCAL_PREFIX + "/")


def local_path(folder):
    return str(folder).strip().strip("/")[len(LOCAL_PREFIX) + 1:]


def server_path(folder):
    """Folder pane name to the IMAP mailbox name: Inbox -> INBOX, Inbox/Suppliers -> INBOX/Suppliers."""
    parts = [p.strip() for p in str(folder).strip().strip("/").split("/")]
    if parts and parts[0].lower() == "inbox":
        parts[0] = "INBOX"
    return "/".join(parts)


def is_standard(folder):
    """Inbox and the special folders every mailbox has (they need no line under ``folders``)."""
    p = server_path(folder)
    return p == "INBOX" or p.lower() in [f.lower() for f in maildir.STANDARD_FOLDERS]


def tag_key(label, declared=()):
    n = " ".join(str(label).split()).lower()
    if n in BUILTIN_TAGS:
        return BUILTIN_TAGS[n]
    for t in declared:
        if " ".join(str(t.get("label", "")).split()).lower() == n:
            return "cuw_" + "".join(c if c.isalnum() else "_" for c in n).strip("_")
    raise SeedError("unknown tag %r: use Important, Work, Personal, To Do, Later or declare it under tags" % label)


def imap_user(account):
    return account["email"].split("@", 1)[0]


def folder_uri(folder, account, host):
    if is_local(folder):
        parts = [urllib.parse.quote(p) for p in local_path(folder).split("/")]
        return "mailbox://nobody@Local%20Folders/" + "/".join(parts)
    return "imap://%s@%s/%s" % (imap_user(account), host, server_path(folder))


def seed_key(account_email, message_id_key):
    """The key a seeded message's Message-ID is made from (stable across runs)."""
    return "%s/%s" % (str(account_email).lower(), message_id_key)


def later_key(account_email, popup):
    return seed_key(account_email, "later/%s" % popup)


# == normalize
def _flag(f):
    k = str(f).strip().lower()
    return FLAG_ALIASES.get(k, k)


def normalize(seed):
    """The forms the cell agents drafted in loop 1, read as cuw-mail-seed/1. Returns (seed, notes): a copy in the
 canonical form and one sentence per change, so a reviewer can ask for the seed file itself to be updated."""
    if not isinstance(seed, dict):
        return seed, []
    s = json.loads(json.dumps(seed))
    notes = []
    fmt = s.get("format")
    if isinstance(fmt, str) and fmt.startswith("cuw-mail-seed/0"):
        s["format"] = FORMAT
        notes.append("format: the loop 1 draft cuw-mail-seed/0 is read as %s" % FORMAT)
    acct = s.get("account")
    if isinstance(acct, dict) and "address" in acct and "email" not in acct:
        acct["email"] = acct.pop("address")
        notes.append("account.address is read as account.email")
    if isinstance(s.get("folders"), list):
        keep = [f for f in s["folders"] if not (isinstance(f, str) and is_standard(f))]
        if len(keep) != len(s["folders"]):
            notes.append("folders: Inbox and the standard folders always exist; they were dropped from the list")
        s["folders"] = keep
    if "later" in s and "deliver_later" not in s:
        later = []
        for x in s.pop("later") or []:
            if isinstance(x, dict):
                x = dict(x)
                x.setdefault("popup", x.pop("id", None))
                x.pop("id", None)
            later.append(x)
        s["deliver_later"] = later
        notes.append("later is read as deliver_later, each id as its pop-up id")
    changed = False
    for m in (s.get("messages") or []) + (s.get("deliver_later") or []):
        if isinstance(m, dict) and isinstance(m.get("flags"), list):
            new = [_flag(f) for f in m["flags"]]
            changed = changed or new != m["flags"]
            m["flags"] = new
    if changed:
        notes.append("flags: IMAP forms such as \\Seen are read as seen, flagged, replied, forwarded, draft")
    return s, notes


# == validate
def _rel_ok(p):
    return isinstance(p, str) and p and not os.path.isabs(p) and ".." not in p.replace("\\", "/").split("/")


def _problems_entry(where, m, folders, local_folders, tags, later=False):
    out = []
    if not isinstance(m, dict):
        return ["%s is not an object" % where]
    allowed = LATER_KEYS if later else MESSAGE_KEYS
    extra = sorted(set(m) - allowed)
    if extra:
        out.append("%s: unknown keys %s" % (where, extra))
    raw = "raw_file" in m or "raw_b64" in m
    need = (["popup"] if later else ["id", "folder"]) + ([] if raw else ["from", "subject"])
    for k in need:
        if not m.get(k):
            out.append("%s: %s is required" % (where, k))
    if raw:
        mixed = sorted(set(m) & BUILT_KEYS)
        if mixed:
            out.append("%s: a raw_file message takes its %s from the file; leave them out" % (where, mixed))
        if "raw_file" in m and not _rel_ok(m["raw_file"]):
            out.append("%s: raw_file %r must be a relative path without .." % (where, m["raw_file"]))
    f = m.get("folder") or ("Inbox" if later else None)
    if f:
        if is_local(f):
            if later:
                out.append("%s: a message delivered during the call goes to a server folder, not %r" % (where, f))
            elif local_path(f) not in local_folders:
                out.append("%s: folder %r is not listed in local_folders" % (where, f))
        elif not is_standard(f) and server_path(f) not in [server_path(x) for x in folders]:
            out.append("%s: folder %r is not listed in folders" % (where, f))
    for fl in m.get("flags") or []:
        if fl not in FLAGS:
            out.append("%s: unknown flag %r (%s)" % (where, fl, ", ".join(sorted(FLAGS))))
    for t in m.get("tags") or []:
        try:
            tag_key(t, tags)
        except SeedError as e:
            out.append("%s: %s" % (where, e))
    for j, a in enumerate(m.get("attachments") or []):
        if not isinstance(a, dict) or set(a) - ATTACH_KEYS:
            out.append("%s.attachments[%d]: an object with keys from %s" % (where, j, sorted(ATTACH_KEYS)))
            continue
        if sum(1 for k in ("src", "text", "b64") if k in a) != 1:
            out.append("%s.attachments[%d]: exactly one of src, text, b64" % (where, j))
        if "src" not in a and not a.get("name"):
            out.append("%s.attachments[%d]: an inline attachment needs a name" % (where, j))
        if "src" in a and not _rel_ok(a["src"]):
            out.append("%s.attachments[%d]: src %r must be a relative path without .." % (where, j, a["src"]))
    if not raw:
        try:
            message.addr_list(m.get("from"))
            for k in ("to", "cc", "bcc", "reply_to"):
                message.addr_list(m.get(k))
            message.resolve_date(m.get("date"))
        except message.MessageError as e:
            out.append("%s: %s" % (where, e))
    return out


def _problems_filter(i, f, folders, local_folders, tags):
    where = "filters[%d]" % i
    if not isinstance(f, dict):
        return ["%s is not an object" % where]
    out = []
    extra = sorted(set(f) - FILTER_KEYS)
    if extra:
        out.append("%s: unknown keys %s" % (where, extra))
    if not f.get("name"):
        out.append("%s: name is required" % where)
    match = f.get("match", "all")
    if match not in ("all", "any", "every_message"):
        out.append("%s: match is all, any or every_message" % where)
    if match != "every_message":
        conds = f.get("conditions") or []
        if not conds:
            out.append("%s: conditions are required unless match is every_message" % where)
        for c in conds:
            if c.get("field") not in FIELDS or c.get("op") not in OPS or not isinstance(c.get("value"), str):
                out.append("%s: a condition is {field: %s, op: %s, value: text}" % (
                    where, "|".join(FIELDS), "|".join(OPS)))
    acts = f.get("actions") or []
    if not acts:
        out.append("%s: at least one action" % where)
    for a in acts:
        act = a.get("action")
        if act not in ACTIONS:
            out.append("%s: unknown action %r" % (where, act))
        elif act in VALUE_ACTIONS and not a.get("value"):
            out.append("%s: action %s needs a value" % (where, act))
        elif act in ("move_to_folder", "copy_to_folder"):
            v = a["value"]
            known = (is_local(v) and local_path(v) in local_folders) or (not is_local(v) and (
                is_standard(v) or server_path(v) in [server_path(x) for x in folders]))
            if not known:
                out.append("%s: %s target %r is not a seeded folder" % (where, act, v))
        elif act == "add_tag":
            try:
                tag_key(a["value"], tags)
            except SeedError as e:
                out.append("%s: %s" % (where, e))
    for w in f.get("when") or []:
        if w not in WHEN:
            out.append("%s: when is a list of %s" % (where, ", ".join(WHEN)))
    return out


def validate(seed):
    """Every problem with a canonical seed, as sentences (empty when it is valid). Files are not opened here;
 ``check`` normalizes first and opens them."""
    if not isinstance(seed, dict):
        return ["the seed is not an object"]
    out = []
    if seed.get("format") != FORMAT:
        out.append("format must be %r" % FORMAT)
    extra = sorted(set(seed) - SEED_KEYS)
    if extra:
        out.append("unknown keys %s" % extra)
    for i, r in enumerate(seed.get("auto_replies") or []):
        if not isinstance(r, dict) or not r.get("id") or not isinstance(r.get("reply"), dict):
            out.append("auto_replies[%d]: needs an id and a reply object" % i)
            continue
        if set(r) - {"id", "when", "reply", "note"} or set(r.get("when") or {}) - AUTO_REPLY_WHEN:
            out.append("auto_replies[%d]: unknown keys" % i)
        if not (r["reply"].get("from") and r["reply"].get("body")):
            out.append("auto_replies[%d]: the reply needs from and body" % i)
    acct = seed.get("account")
    if not isinstance(acct, dict) or not acct.get("email"):
        out.append("account with an email is required")
        acct = {}
    else:
        if set(acct) - ACCOUNT_KEYS:
            out.append("account: unknown keys %s" % sorted(set(acct) - ACCOUNT_KEYS))
        if not message.ADDRESS_RE.match(acct["email"]) or not acct["email"].endswith(".test"):
            out.append("account.email must be an address on a .test domain")
    folders = seed.get("folders") or []
    local_folders = seed.get("local_folders") or []
    tags = seed.get("tags") or []
    for f in folders:
        try:
            maildir.check_folder_name(server_path(f))
        except maildir.MaildirError as e:
            out.append("folders: %s" % e)
        if is_local(f):
            out.append("folders: %r is a Local Folders folder; list it under local_folders" % f)
    ids = set()
    for i, m in enumerate(seed.get("messages") or []):
        out.extend(_problems_entry("messages[%d]" % i, m, folders, local_folders, tags))
        if isinstance(m, dict):
            if m.get("id") in ids:
                out.append("messages[%d]: duplicate id %r" % (i, m.get("id")))
            ids.add(m.get("id"))
    pops = set()
    for i, m in enumerate(seed.get("deliver_later") or []):
        out.extend(_problems_entry("deliver_later[%d]" % i, m, folders, local_folders, tags, later=True))
        if isinstance(m, dict):
            if m.get("popup") in pops:
                out.append("deliver_later[%d]: duplicate popup %r" % (i, m.get("popup")))
            pops.add(m.get("popup"))
    for i, f in enumerate(seed.get("filters") or []):
        out.extend(_problems_filter(i, f, folders, local_folders, tags))
    for i, imp in enumerate(seed.get("mbox_imports") or []):
        if not isinstance(imp, dict) or not imp.get("folder") or not ("src" in imp or "b64" in imp):
            out.append("mbox_imports[%d]: {src, folder}" % i)
        elif not is_local(imp["folder"]) or local_path(imp["folder"]) not in local_folders:
            out.append("mbox_imports[%d]: folder must be a listed Local Folders folder" % i)
    return out


# == bundle (host)
def _path_of(src, data_dir, library_dir):
    if not _rel_ok(src):
        raise SeedError("file %r must be a relative path, without .." % (src,))
    if src.startswith("library/"):
        if not library_dir:
            raise SeedError("file %r needs the media library folder" % src)
        return os.path.join(library_dir, src[len("library/"):])
    return os.path.join(data_dir, src)


def _read_src(src, data_dir, library_dir):
    path = _path_of(src, data_dir, library_dir)
    if not os.path.isfile(path):
        raise SeedError("missing file %s" % path)
    if os.path.getsize(path) > MAX_ATTACHMENT_BYTES:
        raise SeedError("%s is above %d MB" % (path, MAX_ATTACHMENT_BYTES // (1024 * 1024)))
    with open(path, "rb") as f:
        return f.read()


def load(seed):
    """A seed file path or a seed object, normalized: (seed, notes)."""
    if isinstance(seed, str):
        with open(seed) as f:
            seed = json.load(f)
    return normalize(seed)


def _inline(entry, data_dir, library_dir):
    if "raw_file" in entry:
        data = _read_src(entry.pop("raw_file"), data_dir, library_dir)
        entry["raw_b64"] = base64.b64encode(data).decode("ascii")
        entry["raw_sha256"] = hashlib.sha256(data).hexdigest()
    atts = []
    for a in entry.get("attachments") or []:
        if "src" in a:
            data = _read_src(a["src"], data_dir, library_dir)
            atts.append({"name": a.get("name") or os.path.basename(a["src"]),
                         "content_type": a.get("content_type"), "b64": base64.b64encode(data).decode("ascii"),
                         "sha256": hashlib.sha256(data).hexdigest()})
        else:
            atts.append(a)
    if "attachments" in entry:
        entry["attachments"] = atts


def build_bundle(seed, data_dir, library_dir=None):
    """A seed with every file inlined (base64), ready to upload to the VM as one JSON file."""
    seed, notes = load(seed)
    problems = validate(seed)
    if problems:
        raise SeedError("; ".join(problems))
    out = json.loads(json.dumps(seed))
    for m in (out.get("messages") or []) + (out.get("deliver_later") or []):
        _inline(m, data_dir, library_dir)
    for imp in out.get("mbox_imports") or []:
        if "src" in imp:
            imp["b64"] = base64.b64encode(_read_src(imp.pop("src"), data_dir, library_dir)).decode("ascii")
    body = json.dumps(out, sort_keys=True, ensure_ascii=True)
    return {"format": BUNDLE_FORMAT, "seed": out, "sha256": hashlib.sha256(body.encode("ascii")).hexdigest(),
            "normalized": notes}


def check(seed, data_dir, library_dir=None, popups=None):
    """Host-side check of a seed file: (problems, notes). Problems include missing files, raw files that do not
 parse, and email pop-ups (``popups``: the scenario's pop-up ids with ``via: email``) without a message."""
    try:
        s, notes = load(seed)
    except (IOError, OSError, ValueError) as e:
        return ["the seed cannot be read: %s" % e], []
    problems = validate(s)
    if problems:
        return problems, notes
    try:
        build_bundle(s, data_dir, library_dir)
    except SeedError as e:
        problems.append(str(e))
    for i, m in enumerate((s.get("messages") or []) + (s.get("deliver_later") or [])):
        if "raw_file" in m:
            try:
                message.prepare_raw(_read_src(m["raw_file"], data_dir, library_dir), "check")
            except (SeedError, message.MessageError) as e:
                problems.append("%s: %s" % (m.get("id") or m.get("popup"), e))
    have = {m.get("popup") for m in s.get("deliver_later") or []}
    for p in popups or []:
        if p not in have:
            problems.append("the email pop-up %r has no deliver_later message" % p)
    return problems, notes


def message_ids(seed, data_dir=None, library_dir=None):
    """Seed id -> Message-ID for every seeded message, and ``later:<popup>`` -> Message-ID for every deliver_later
 message, computed on the host exactly as the VM will write them (raw files are read from ``data_dir``)."""
    s, _ = load(seed)
    acct = (s.get("account") or {}).get("email", "")
    out = {}

    def one(m, key):
        if m.get("message_id"):
            mid = str(m["message_id"]).strip()
            return mid if mid.startswith("<") else "<%s>" % mid.strip("<>")
        if "raw_file" in m or "raw_b64" in m:
            raw = base64.b64decode(m["raw_b64"]) if "raw_b64" in m else _read_src(m["raw_file"], data_dir,
                                                                                 library_dir)
            return message.prepare_raw(raw, key)[2]
        sender = message.addr_list(m.get("from"))[0]
        return message.make_message_id(key, sender)

    for m in s.get("messages") or []:
        out[m["id"]] = one(m, seed_key(acct, m["id"]))
    for m in s.get("deliver_later") or []:
        out["later:%s" % m["popup"]] = one(m, later_key(acct, m["popup"]))
    return out


# == apply (VM)
def filter_rules(filters, account, host, tags=()):
    """Seed filters to msgFilterRules.dat entries (Thunderbird's own text forms)."""
    out = []
    for f in filters or []:
        match = f.get("match", "all")
        if match == "every_message":
            condition = "ALL"
        else:
            joiner = "OR" if match == "any" else "AND"
            parts = []
            for c in f["conditions"]:
                v = c["value"]
                if any(ch in v for ch in '(),"') or v != v.strip():
                    v = '"%s"' % v.replace('"', '\\"')
                parts.append("%s (%s,%s,%s)" % (joiner, FIELDS[c["field"]], OPS[c["op"]], v))
            condition = " ".join(parts)
        actions = []
        for a in f["actions"]:
            act = a["action"]
            value = None
            if act in ("move_to_folder", "copy_to_folder"):
                value = folder_uri(a["value"], account, host)
            elif act == "add_tag":
                value = tag_key(a["value"], tags)
            elif act == "set_priority":
                value = PRIORITY_NAMES.get(str(a["value"]).lower(), a["value"])
            elif act == "forward":
                value = a["value"]
            actions.append({"action": ACTIONS[act], "value": value})
        ftype = 0
        for w in f.get("when") or ["new_mail", "manual"]:
            ftype |= WHEN[w]
        out.append({"name": f["name"], "enabled": f.get("enabled", True), "type": ftype, "actions": actions,
                    "condition": condition})
    return out


def server_hostname(domain):
    """mail.<domain> when the VM's hosts file maps it to a loopback address, else 127.0.0.1."""
    host = "mail." + domain
    try:
        if socket.gethostbyname(host).startswith("127."):
            return host
    except OSError:
        pass
    return "127.0.0.1"


def build_entry(entry, key, now=None):
    """One seed or deliver_later entry of a bundle to (raw bytes, arrival time, Message-ID)."""
    if "raw_b64" in entry:
        raw, when, mid = message.prepare_raw(base64.b64decode(entry["raw_b64"]), key, now=now)
        if entry.get("message_id"):
            want = entry["message_id"] if entry["message_id"].startswith("<") else "<%s>" % entry["message_id"]
            if want != mid:
                raise SeedError("%s: the raw message's Message-ID is %s, the seed says %s" % (key, mid, want))
        return raw, when, mid
    return message.build(entry, now=now, seed_key=key)


def apply_bundle(bundle, home, mail_root, imap_port, smtp_port, host=None, now=None):
    """Write the mailbox, Local Folders, filters and a fresh Thunderbird profile. Thunderbird must be closed."""
    if bundle.get("format") != BUNDLE_FORMAT:
        raise SeedError("not a %s bundle" % BUNDLE_FORMAT)
    seed = bundle["seed"]
    acct = seed["account"]
    domain = acct["email"].rsplit("@", 1)[1]
    host = host or server_hostname(domain)
    tags = seed.get("tags") or []
    extra = {}
    for t in tags:
        key = tag_key(t["label"], tags)
        extra["mailnews.tags.%s.tag" % key] = t["label"]
        extra["mailnews.tags.%s.color" % key] = t.get("color", "#3366cc")
    extra.update(seed.get("prefs") or {})
    prof = profile.create(home, dict(acct, imap_user=imap_user(acct)),
                          {"hostname": host, "imap_port": imap_port, "smtp_port": smtp_port}, extra_prefs=extra)
    addon = profile.install_bridge(prof)
    root = os.path.join(mail_root, "Maildir")
    maildir.reset(root)
    maildir.init(root)
    for f in seed.get("folders") or []:
        maildir.ensure(root, server_path(f))
    for f in seed.get("local_folders") or []:
        mboxstore.ensure(prof, f)
    report = {"profile": prof, "host": host, "addon": addon, "server_messages": 0, "local_messages": 0,
              "messages": {}, "later": {}}
    for m in seed.get("messages") or []:
        raw, when, mid = build_entry(m, seed_key(acct["email"], m["id"]), now=now)
        keys = [tag_key(t, tags) for t in m.get("tags") or []]
        flags = list(m.get("flags") or [])
        if is_local(m["folder"]):
            mboxstore.append(prof, local_path(m["folder"]), raw, flags=flags, keys=keys, when=when)
            report["local_messages"] += 1
        else:
            mflags = ["passed" if f == "forwarded" else f for f in flags]
            maildir.deliver(root, raw, server_path(m["folder"]), flags=mflags, keywords=keys, when=when,
                            recent=False)
            report["server_messages"] += 1
        report["messages"][m["id"]] = {"message_id": mid, "folder": m["folder"], "date": when.isoformat()}
    for imp in seed.get("mbox_imports") or []:
        mboxstore.import_mbox(prof, local_path(imp["folder"]), base64.b64decode(imp["b64"]))
    rules = filter_rules(seed.get("filters"), acct, host, tags)
    if rules:
        profile.write_filter_rules(os.path.join(profile.imap_dir(prof, host), "msgFilterRules.dat"), rules)
    later = {}
    for m in seed.get("deliver_later") or []:
        later[m["popup"]] = m
        report["later"][m["popup"]] = {"folder": m.get("folder") or "Inbox"}
    for name in ("smtp",):
        p = os.path.join(mail_root, name)
        if os.path.isdir(p):
            shutil.rmtree(p)
    os.makedirs(os.path.join(mail_root, "smtp"), exist_ok=True)
    for name in (DELIVERED_FILE,):
        p = os.path.join(mail_root, name)
        if os.path.exists(p):
            os.remove(p)
    with open(os.path.join(mail_root, LATER_FILE), "w") as f:
        json.dump({"account": acct["email"], "entries": later}, f)
    ar_path = os.path.join(mail_root, AUTO_REPLY_FILE)
    if os.path.exists(ar_path):
        os.remove(ar_path)
    if seed.get("auto_replies"):
        with open(ar_path, "w") as f:
            json.dump({"account": acct["email"], "rules": seed["auto_replies"]}, f)
    with open(os.path.join(mail_root, "accounts.json"), "w") as f:
        json.dump({"local_addresses": [acct["email"].lower()], "account": acct, "host": host}, f)
    with open(os.path.join(mail_root, "seed_applied.json"), "w") as f:
        json.dump({"sha256": bundle.get("sha256"), "normalized": bundle.get("normalized") or [], "report": report},
                  f, indent=1)
    report["filters"] = len(rules)
    return report


def later_entry(mail_root, popup):
    """The deliver_later entry of a pop-up, from the applied bundle: (entry, Message-ID key)."""
    try:
        with open(os.path.join(mail_root, LATER_FILE)) as f:
            data = json.load(f)
    except (IOError, OSError, ValueError):
        raise SeedError("no mail seed with deliver_later messages has been applied")
    entry = (data.get("entries") or {}).get(popup)
    if entry is None:
        raise SeedError("the mail seed has no deliver_later message for the pop-up %r (it has %s)" % (
            popup, ", ".join(sorted(data.get("entries") or {})) or "none"))
    return entry, later_key(data.get("account", ""), popup)


def apply_and_start(bundle, home=None, config_path=None, stop_thunderbird=True):
    """The whole seeding step in the VM: close Thunderbird, apply the bundle, make sure the mail server runs."""
    try:
        from . import mailserver, tbproc
    except ImportError:
        import mailserver  # noqa: E402
        import tbproc  # noqa: E402
    home = home or os.environ.get("CUW_HOME") or os.path.expanduser("~")
    if tbproc.running():
        if not stop_thunderbird:
            raise SeedError("Thunderbird is running; close it first")
        tbproc.stop()
    cfg = mailserver.load_config(config_path)
    rep = apply_bundle(bundle, home, cfg["mail_root"], cfg["imap_port"], cfg["smtp_port"])
    rep["server"] = mailserver.ensure_running(cfg, config_path)
    return rep


# == command line
def main(argv=None):
    import argparse
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in ("check", "bundle", "ids", "apply", "-h", "--help"):
        argv = ["apply"] + argv
    ap = argparse.ArgumentParser(description="ComputerUseWorld mail seeds")
    sub = ap.add_subparsers(dest="cmd")
    for name in ("check", "bundle", "ids"):
        p = sub.add_parser(name)
        p.add_argument("seed")
        p.add_argument("--data", required=True, help="the scenario's data folder, data/scenarios/<id>")
        p.add_argument("--library", default=None, help="data/media/library")
        if name == "bundle":
            p.add_argument("-o", "--out", required=True)
    p = sub.add_parser("apply")
    p.add_argument("bundle", help="a cuw-mail-bundle/1 file, or a seed that names no files")
    p.add_argument("--config", default=None)
    p.add_argument("--keep-running", action="store_true", help="refuse instead of closing a running Thunderbird")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        problems, notes = check(a.seed, a.data, a.library)
        for n in notes:
            print("note: " + n)
        for pr in problems:
            print("problem: " + pr)
        print("ok" if not problems else "%d problem(s)" % len(problems))
        return 0 if not problems else 1
    if a.cmd == "bundle":
        b = build_bundle(a.seed, a.data, a.library)
        with open(a.out, "w") as f:
            json.dump(b, f)
        print("%s %s" % (a.out, b["sha256"]))
        return 0
    if a.cmd == "ids":
        print(json.dumps(message_ids(a.seed, a.data, a.library), indent=1))
        return 0
    if a.cmd == "apply":
        with open(a.bundle) as f:
            data = json.load(f)
        if data.get("format") != BUNDLE_FORMAT:
            data = build_bundle(data, os.path.dirname(os.path.abspath(a.bundle)))
        try:
            from . import mailserver
        except ImportError:
            import mailserver  # noqa: E402
        cfg_path = a.config or mailserver.config_path()
        rep = apply_and_start(data, config_path=cfg_path, stop_thunderbird=not a.keep_running)
        print(json.dumps({"ok": True, "server_messages": rep["server_messages"],
                          "local_messages": rep["local_messages"], "filters": rep["filters"],
                          "later": sorted(rep["later"]), "host": rep["host"], "addon": rep["addon"],
                          "server": rep["server"]}))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
