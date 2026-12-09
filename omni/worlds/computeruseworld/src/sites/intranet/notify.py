# Fernlow Commons' notification emails (leave, expense claims, room bookings with a calendar invite)
"""The emails an intranet sends after an action, as a real one does.

Plain words: ask for leave and your manager gets an email; your manager decides and you get one back; book a room
and a calendar invitation lands in your inbox. They go out only when a scenario turns mail on (``meta.mail`` in its
overlay, see ``sitekit/mail.py``); otherwise nothing is sent and every page is unchanged.

One line: "the intranet emails people the way a real one does, into the test machine's own post office."

Who gets what:
- leave requested: the approver (the person's manager); leave approved or declined: the person, the note quoted;
- expense claim submitted: the approver; approved, returned or rejected: the claimant, the note quoted;
- room booked: the organiser, with ``invite.ics`` (a VEVENT in the office's time zone); room cancelled: the organiser,
 with a CANCEL invite.

Each message says what happened and links to the page; it carries no more than the page itself shows to that person.
Every send is logged by sitekit as ``mail.sent`` or ``mail.failed`` and listed by ``/__state/mail``.
"""
import datetime as _dt

from sitekit import mail

SENDER = "Fernlow Commons <commons@fernlow.test>"
FOOT = ("\n\nFernlow Commons, the Fernlow Workspace Co. intranet\nhttp://intranet.test\n"
        "This is an automatic message. Questions: People & Culture, people@fernlow.test\n")


def _send(db, actor, to, subject, body, about, attachments=(), key=None):
    to = [a for i, a in enumerate(to) if a and a.lower() not in [b.lower() for b in to[:i] if b]]
    if to:
        mail.send(db, actor, to, subject, body + FOOT, sender=SENDER, attachments=attachments, about=about,
                  msg_id_key=key)


def leave_requested(db, actor, ref, who, approver, kind, dates, days):
    """``who`` and ``approver``: (full name, email)."""
    if not mail.enabled(db) or not approver:
        return
    _send(db, actor, [approver[1]], "Leave request %s from %s: %s, %s" % (ref, who[0], kind, dates),
          "Hi %s,\n\n%s asked for %s: %s (%s).\n\nApprove or decline it on your Approvals page:\n"
          "http://intranet.test/approvals\n" % (approver[0].split()[0], who[0], kind.lower(), dates, days),
          ("leave_requests", ref), key="leave-%s-requested" % ref)


def leave_decided(db, actor, ref, who, approver_name, status, kind, dates, note):
    if not mail.enabled(db):
        return
    word = "approved" if status == "approved" else "declined"
    body = "Hi %s,\n\n%s %s your %s request %s (%s)." % (who[0].split()[0], approver_name, word, kind.lower(), ref, dates)
    if note:
        body += "\n\nTheir note: \"%s\"" % note
    body += "\n\nSee it on your Leave page: http://intranet.test/leave/%s\n" % ref
    _send(db, actor, [who[1]], "Your leave request %s was %s" % (ref, word), body, ("leave_requests", ref),
          key="leave-%s-%s" % (ref, word))


def claim_submitted(db, actor, ref, title, who, approver, total):
    if not mail.enabled(db) or not approver:
        return
    _send(db, actor, [approver[1]], "Expense claim %s from %s: %s" % (ref, who[0], total),
          "Hi %s,\n\n%s sent expense claim %s, \"%s\", for %s.\n\nReview it on your Approvals page:\n"
          "http://intranet.test/approvals\n" % (approver[0].split()[0], who[0], ref, title, total),
          ("expense_claims", ref), key="claim-%s-submitted-%s" % (ref, db.clock.iso().replace(":", "")))


def claim_decided(db, actor, ref, title, who, approver_name, status_label, total, note):
    if not mail.enabled(db):
        return
    body = "Hi %s,\n\n%s decided your expense claim %s, \"%s\" (%s): %s." % (
        who[0].split()[0], approver_name, ref, title, total, status_label.lower())
    if note:
        body += "\n\nTheir note: \"%s\"" % note
    body += "\n\nOpen the claim: http://intranet.test/expenses/%s\n" % ref
    _send(db, actor, [who[1]], "Expense claim %s: %s" % (ref, status_label.lower()), body, ("expense_claims", ref),
          key="claim-%s-%s-%s" % (ref, status_label.lower().replace(" ", "-"), db.clock.iso().replace(":", "")))


def _ics(db, ref, method, status, room, office, tz, date, start, end, title, organizer, seq):
    """One VEVENT as calendar apps import it (RFC 5545), in the office's time zone, CRLF line ends. DTSTAMP is the
 site clock (Pacific daylight time in October, UTC minus 7) written in UTC, as the standard asks."""
    d = date.replace("-", "")
    stamp = (db.clock.now() + _dt.timedelta(hours=7)).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Fernlow Workspace Co.//Fernlow Commons//EN", "METHOD:%s" % method,
             "BEGIN:VEVENT", "UID:%s@intranet.fernlow.test" % ref, "SEQUENCE:%d" % seq, "STATUS:%s" % status,
             "DTSTAMP:%s" % stamp, "DTSTART;TZID=%s:%sT%s00" % (tz, d, start.replace(":", "")),
             "DTEND;TZID=%s:%sT%s00" % (tz, d, end.replace(":", "")), "SUMMARY:%s" % title.replace(",", "\\,"),
             "LOCATION:%s\\, %s" % (room, office), "ORGANIZER;CN=%s:mailto:%s" % organizer, "END:VEVENT", "END:VCALENDAR"]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def room_booked(db, actor, ref, organizer, room, office, tz, date_text, date, start, end, times, title):
    if not mail.enabled(db):
        return
    ics = _ics(db, ref, "REQUEST", "CONFIRMED", room, office, tz, date, start, end, title, organizer, 0)
    _send(db, actor, [organizer[1]], "Room booked: %s, %s, %s" % (room, date_text, times),
          "Hi %s,\n\n%s (%s) is booked for \"%s\" on %s, %s. Booking %s.\n\nThe invitation is attached; add it to your "
          "calendar. Change or cancel it here: http://intranet.test/rooms/bookings/%s\n"
          % (organizer[0].split()[0], room, office, title, date_text, times, ref, ref),
          ("room_bookings", ref), attachments=[("invite.ics", ics, "text/calendar")], key="room-%s-booked" % ref)


def room_cancelled(db, actor, ref, organizer, room, office, tz, date_text, date, start, end, times, title):
    if not mail.enabled(db):
        return
    ics = _ics(db, ref, "CANCEL", "CANCELLED", room, office, tz, date, start, end, title, organizer, 1)
    _send(db, actor, [organizer[1]], "Room booking cancelled: %s, %s, %s" % (room, date_text, times),
          "Hi %s,\n\nBooking %s, %s (%s) for \"%s\" on %s, %s, is cancelled. The room is free again.\n"
          % (organizer[0].split()[0], ref, room, office, title, date_text, times),
          ("room_bookings", ref), attachments=[("cancel.ics", ics, "text/calendar")], key="room-%s-cancelled" % ref)
