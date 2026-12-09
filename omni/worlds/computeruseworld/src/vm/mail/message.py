# build RFC 5322 mail messages from seed entries and summarize raw messages (stdlib only)
"""Messages: seed entry in, raw bytes out; raw bytes in, a compact summary out.

A seed entry (the ``messages`` items of a mail seed, see ``seed.py``)::

 {"id": "price_list", "from": "Dana Whitfield <dana.whitfield@larkfield.test>",
 "to": ["Alex Morgan <alex.morgan@harborline.test>"], "cc": [], "reply_to": null,
 "subject": "Q3 price list", "date": "-2d 09:14", "body": "Hi Alex,...", "html": null,
 "attachments": [{"name": "price_list.pdf", "content_type": "application/pdf", "b64": "..."}],
 "in_reply_to": null, "headers": {"X-Priority": "1"}}

``date`` is an RFC 2822 date, an ISO 8601 date-time, ``now``, or a time relative to now: ``-2d 09:14`` (two days
ago at 09:14 local time), ``-3h``, ``-45m``, ``-1d`` (same clock time yesterday), or ``today 08:40 else -2h`` (today
at 08:40, or two hours ago when 08:40 has not come yet; ``else -1h`` when the ``else`` part is left out), for a
message that must look like this morning's whatever the hour of the call. Relative dates are resolved when the seed
is applied in the VM, so the inbox always looks recent.
"""

import base64
import datetime as _dt
import email
import email.policy
import email.utils
import hashlib
import mimetypes
import re
from email.message import EmailMessage

_REL = re.compile(r"^\s*-\s*(?P<n>\d+)\s*(?P<u>[dhm])(?:\s+(?P<hh>\d{1,2}):(?P<mm>\d{2}))?\s*$")
_TODAY = re.compile(r"^\s*today\s+(?P<hh>\d{1,2}):(?P<mm>\d{2})(?:\s+else\s+(?P<fb>-\s*\d+\s*[hm]))?\s*$", re.I)
ADDRESS_RE = re.compile(r"^[^@\s<>\"]+@[^@\s<>\"]+\.[A-Za-z0-9-]+$")


class MessageError(ValueError):
    """A seed entry or an address that cannot become a valid message."""


def resolve_date(value, now=None):
    """A seed ``date`` to an aware datetime (local time zone)."""
    now = now or _dt.datetime.now().astimezone()
    if value is None or value == "" or value == "now":
        return now
    if isinstance(value, (int, float)):
        return _dt.datetime.fromtimestamp(float(value)).astimezone()
    s = str(value).strip()
    m = _TODAY.match(s)
    if m:
        hh, mm = int(m.group("hh")), int(m.group("mm"))
        if hh > 23 or mm > 59:
            raise MessageError("not a clock time: %r" % s)
        t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        return t if t <= now else resolve_date(m.group("fb") or "-1h", now=now)
    m = _REL.match(s)
    if m:
        n, unit = int(m.group("n")), m.group("u")
        delta = {"d": _dt.timedelta(days=n), "h": _dt.timedelta(hours=n), "m": _dt.timedelta(minutes=n)}[unit]
        t = now - delta
        if m.group("hh") is not None:
            if unit != "d":
                raise MessageError("a clock time goes only with days, as in -2d 09:14: %r" % s)
            t = t.replace(hour=int(m.group("hh")), minute=int(m.group("mm")), second=0, microsecond=0)
        return t
    try:
        t = _dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return t if t.tzinfo else t.astimezone()
    except ValueError:
        pass
    try:
        t = email.utils.parsedate_to_datetime(s)
        return t if t.tzinfo else t.astimezone()
    except (TypeError, ValueError, IndexError):
        raise MessageError("unreadable date %r (ISO, RFC 2822, now, -2d 09:14, or today 08:40 else -2h)" % s)


def addr_list(value):
    """A string or a list of strings to a list of 'Name <addr>' strings (validated addresses)."""
    if value is None or value == "":
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    out = []
    for item in items:
        for name, addr in email.utils.getaddresses([str(item)]):
            if not addr:
                continue
            if not ADDRESS_RE.match(addr):
                raise MessageError("not an email address: %r" % item)
            out.append(email.utils.formataddr((name, addr)) if name else addr)
    return out


def domain_of(addr):
    return email.utils.parseaddr(addr)[1].rpartition("@")[2] or "localhost"


def make_message_id(seed_key, sender):
    h = hashlib.sha256(str(seed_key).encode("utf-8")).hexdigest()[:16]
    return "<%s.cuw@%s>" % (h, domain_of(sender))


def build(entry, now=None, seed_key=None):
    """One seed entry to raw message bytes (LF line ends, as Maildir and mbox store them)."""
    if not isinstance(entry, dict):
        raise MessageError("a message is an object")
    sender = addr_list(entry.get("from"))
    if len(sender) != 1:
        raise MessageError("a message has exactly one from address: %r" % entry.get("from"))
    msg = EmailMessage(policy=email.policy.default)
    msg["From"] = sender[0]
    for key, header in (("to", "To"), ("cc", "Cc"), ("bcc", "Bcc"), ("reply_to", "Reply-To")):
        vals = addr_list(entry.get(key))
        if vals:
            msg[header] = ", ".join(vals)
    msg["Subject"] = str(entry.get("subject", ""))
    when = resolve_date(entry.get("date"), now=now)
    msg["Date"] = email.utils.format_datetime(when)
    mid = entry.get("message_id") or make_message_id(seed_key or entry.get("id") or entry.get("subject"), sender[0])
    if not (mid.startswith("<") and mid.endswith(">")):
        mid = "<%s>" % mid.strip("<>")
    msg["Message-ID"] = mid
    if entry.get("in_reply_to"):
        irt = str(entry["in_reply_to"])
        irt = irt if irt.startswith("<") else "<%s>" % irt
        msg["In-Reply-To"] = irt
        msg["References"] = str(entry.get("references") or irt)
    msg["MIME-Version"] = "1.0"
    for k, v in sorted((entry.get("headers") or {}).items()):
        if k.lower() in ("from", "to", "cc", "bcc", "subject", "date", "message-id", "mime-version"):
            raise MessageError("header %s is set by its own field" % k)
        msg[k] = str(v)
    body = str(entry.get("body") or "")
    if not body.endswith("\n"):
        body += "\n"
    msg.set_content(body)
    if entry.get("html"):
        msg.add_alternative(str(entry["html"]), subtype="html")
    for att in entry.get("attachments") or []:
        data, name, ctype = attachment_bytes(att)
        maintype, _, subtype = ctype.partition("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=name)
    raw = msg.as_bytes(policy=email.policy.default.clone(linesep="\n"))
    return raw, when, mid


def attachment_bytes(att):
    """An attachment spec ({name, b64} or {name, text}) to (bytes, file name, content type)."""
    if not isinstance(att, dict) or not att.get("name"):
        raise MessageError("an attachment needs a name: %r" % (att,))
    name = str(att["name"])
    if "/" in name or "\\" in name:
        raise MessageError("an attachment name is a file name, not a path: %r" % name)
    if "b64" in att:
        data = base64.b64decode(att["b64"])
    elif "text" in att:
        data = str(att["text"]).encode("utf-8")
    else:
        raise MessageError("attachment %s has no content (b64 or text)" % name)
    ctype = att.get("content_type") or mimetypes.guess_type(name)[0] or "application/octet-stream"
    return data, name, ctype


def _decode(v):
    return " ".join(str(v).split()) if v is not None else ""


def summarize(raw, text_chars=2000):
    """Raw bytes to {message_id, from, to, cc, subject, date, in_reply_to, attachments, text}: for the checker."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    atts = []
    text = None
    for part in msg.walk():
        if part.is_multipart():
            continue
        fname = part.get_filename()
        disp = (part.get_content_disposition() or "").lower()
        if fname or disp == "attachment":
            try:
                data = part.get_payload(decode=True) or b""
                size, digest = len(data), hashlib.sha256(data).hexdigest()
            except Exception:
                size, digest = None, None
            atts.append({"name": _decode(fname), "content_type": part.get_content_type(), "size": size,
                         "sha256": digest})
        elif text is None and part.get_content_type() == "text/plain":
            try:
                text = part.get_content()
            except Exception:
                text = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        elif text is None and part.get_content_type() == "text/html":
            try:
                html = part.get_content()
            except Exception:
                html = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
            text = re.sub(r"<[^>]+>", " ", html)
    date = None
    try:
        if msg["Date"]:
            date = email.utils.parsedate_to_datetime(str(msg["Date"])).isoformat()
    except (TypeError, ValueError, IndexError):
        date = str(msg["Date"])
    return {
        "message_id": _decode(msg["Message-ID"]),
        "from": _decode(msg["From"]),
        "to": _decode(msg["To"]),
        "cc": _decode(msg["Cc"]),
        "subject": _decode(msg["Subject"]),
        "date": date,
        "in_reply_to": _decode(msg["In-Reply-To"]),
        "attachments": atts,
        "text": (text or "")[:text_chars],
    }


def attachments(raw):
    """Every attachment of a raw message as (file name, bytes): for checks that compare an attachment's content
 (a spooled ``smtp/<n>.eml`` fetched from the VM, for example)."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    out = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        fname = part.get_filename()
        if fname or (part.get_content_disposition() or "").lower() == "attachment":
            out.append((_decode(fname), part.get_payload(decode=True) or b""))
    return out


def prepare_raw(raw, seed_key, now=None):
    """A raw message from a scenario's ``.eml`` file, as stored: LF line ends, Thunderbird's own X-Mozilla headers
 dropped, and a Message-ID keyed by ``seed_key`` added when the file has none (so checks can name it).
 Returns (raw bytes, arrival datetime from its Date header or now, Message-ID)."""
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    raw = raw.replace(b"\r\n", b"\n")
    head, sep, body = raw.partition(b"\n\n")
    if not sep:
        raise MessageError("a raw message needs headers, a blank line and a body")
    lines = head.split(b"\n")
    kept, skip = [], False
    for line in lines:
        if line[:1] in (b" ", b"\t"):
            if not skip:
                kept.append(line)
            continue
        skip = line.lower().startswith(b"x-mozilla-")
        if not skip:
            kept.append(line)
    if kept and kept[0].startswith(b"From ") and b":" not in kept[0].split(b" ", 1)[0]:
        kept = kept[1:]                                   # an mbox separator line left at the top
    msg = email.message_from_bytes(b"\n".join(kept) + b"\n\n", policy=email.policy.compat32)
    mid = (msg.get("Message-ID") or "").strip()
    if not mid:
        sender = email.utils.parseaddr(str(msg.get("From") or ""))[1] or "seed@localhost.test"
        mid = make_message_id(seed_key, sender)
        kept.insert(0, ("Message-ID: %s" % mid).encode("ascii"))
    when = None
    if msg.get("Date"):
        try:
            when = email.utils.parsedate_to_datetime(str(msg["Date"]))
            when = when if when.tzinfo else when.astimezone()
        except (TypeError, ValueError, IndexError):
            when = None
    if when is None:
        when = now or _dt.datetime.now().astimezone()
    return b"\n".join(kept) + b"\n\n" + body, when, mid
