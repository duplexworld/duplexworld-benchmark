# sitekit outgoing mail: the sites' own emails (order confirmations, quotes) sent to the VM's local mail server
"""The email a real site sends after an action, delivered through the VM's local mail server.

Plain words: when you place an order on a real supplier portal, a confirmation lands in your inbox a moment later.
The sites do the same: with ``meta.mail`` set (a scenario's overlay sets it), each such email goes over SMTP to the
VM's post office, which keeps a copy for the checker and drops it into Thunderbird's inbox when the address is the
user's own. Without ``meta.mail`` nothing is sent, and the site behaves exactly as before.

One line: "the sites send the same emails real sites send, into the test machine's own post office."

``meta.mail`` (every key but ``smtp`` optional)::

 {"smtp": "127.0.0.1:2525", "from": "Tarnwick Supply <orders@tarnwicksupply.com>", "tz": "-07:00"}

Every attempt is logged as the event ``mail.sent`` (or ``mail.failed`` with the error) with to, cc, subject,
the attachment names and the Message-ID, so ``/__state/mail`` lists what the site sent. Standard library only.
"""
import datetime as _dt
import email.message
import email.utils
import smtplib

TIMEOUT_S = 5


def enabled(db):
    return bool((db.meta.get("mail") or {}).get("smtp"))


def _date(db):
    tz = (db.meta.get("mail") or {}).get("tz") or "-07:00"
    sign = -1 if tz.startswith("-") else 1
    hh, mm = tz.lstrip("+-").split(":")
    off = _dt.timezone(sign * _dt.timedelta(hours=int(hh), minutes=int(mm)))
    return email.utils.format_datetime(db.clock.now().replace(tzinfo=off))


def build(db, to, subject, body, sender=None, cc=(), reply_to=None, attachments=(), msg_id_key=None):
    """The message as the site would send it: the site clock's date, a stable Message-ID, a plain-text body."""
    cfg = db.meta.get("mail") or {}
    m = email.message.EmailMessage()
    m["From"] = sender or cfg.get("from") or "no-reply@%s.test" % db.meta.get("site", "site")
    m["To"] = ", ".join(to) if isinstance(to, (list, tuple)) else to
    if cc:
        m["Cc"] = ", ".join(cc)
    if reply_to:
        m["Reply-To"] = reply_to
    m["Subject"] = subject
    m["Date"] = _date(db)
    domain = email.utils.parseaddr(m["From"])[1].split("@")[-1] or "site.test"
    m["Message-ID"] = "<%s@%s>" % (msg_id_key or email.utils.make_msgid().strip("<>").split("@")[0], domain)
    m.set_content(body)
    for name, data, ctype in attachments:
        main, _, sub = (ctype or "application/octet-stream").partition("/")
        m.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return m


def send(db, actor, to, subject, body, sender=None, cc=(), reply_to=None, attachments=(), about=None, msg_id_key=None):
    """Send one email when ``meta.mail`` is set; log it either way it goes. ``about``: (table, key) of the record the
 email is about. Returns True when the mail server took it, False when it failed, None when mail is off."""
    if not enabled(db):
        return None
    to_list = [to] if isinstance(to, str) else list(to)
    m = build(db, to_list, subject, body, sender, cc, reply_to, attachments, msg_id_key)
    host, _, port = db.meta["mail"]["smtp"].rpartition(":")
    detail = {"to": to_list, "cc": list(cc), "subject": subject, "from": m["From"], "message_id": m["Message-ID"],
              "attachments": [a[0] for a in attachments]}
    table, key = about if about else (None, None)
    try:
        with smtplib.SMTP(host or "127.0.0.1", int(port), timeout=TIMEOUT_S) as s:
            s.send_message(m, from_addr=email.utils.parseaddr(m["From"])[1], to_addrs=to_list + list(cc))
    except (OSError, smtplib.SMTPException) as e:
        detail["error"] = "%s: %s" % (type(e).__name__, e)
        db.log(actor, "mail.failed", table, key, detail)
        return False
    db.log(actor, "mail.sent", table, key, detail)
    return True
