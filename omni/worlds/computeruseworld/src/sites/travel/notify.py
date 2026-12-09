# Halcyra's booking emails (confirmation with the itinerary PDF, approval request, approval decision)
"""The emails a corporate travel site sends after an action, as a real one does.

Plain words: book a trip and a confirmation with the itinerary PDF lands in the inbox of whoever booked it, copied
to the traveller; send a trip for approval and the approver is asked by email; the approver decides and the booker
hears back (with the ticketed itinerary when it is approved). They go out only when a scenario turns mail on
(``meta.mail`` in its overlay, see ``sitekit/mail.py``); otherwise nothing is sent and every page is unchanged.

One line: "the travel site emails the booking and the approval the way a real one does, into the test machine's own
post office."

Every send is logged by sitekit as ``mail.sent`` or ``mail.failed`` and listed by ``/__state/mail``.
"""
from sitekit import mail

SENDER = "Halcyra for Business <trips@halcyra.test>"
REPLY_TO = "Halcyra travel desk <desk@halcyra.test>"
FOOT = ("\n\nHalcyra for Business, for Fernlow Workspace Co.\n24-hour travel desk (800) 555-0167, desk@halcyra.test\n"
        "http://travel.test\n")


def _send(db, actor, to, cc, subject, body, about, attachments=(), key=None):
    to = [a for i, a in enumerate(to) if a and a.lower() not in [b.lower() for b in to[:i] if b]]
    cc = [a for a in cc if a and a.lower() not in [b.lower() for b in to]]
    if to:
        mail.send(db, actor, to, subject, body + FOOT, sender=SENDER, cc=cc, reply_to=REPLY_TO,
                  attachments=attachments, about=about, msg_id_key=key)


def booked(db, actor, booker_name, trip_ref, trip_name, traveller, pnr, legs, total, itinerary):
    """``traveller``: (full name, email); ``legs``: one plain line per flight booking; ``itinerary``: (bytes, name)."""
    if not mail.enabled(db):
        return
    body = ("Hello %s,\n\nYour booking is confirmed. Confirmation %s, trip %s, \"%s\", for %s.\n\n%s\n\nTotal: %s.\n\n"
            "The seats are held until the trip is approved; tickets are issued on approval. The itinerary is attached.\n"
            "Trip page: http://travel.test/trips/%s\n"
            % (booker_name, pnr, trip_ref, trip_name, traveller[0], "\n".join("  " + l for l in legs), total,
               trip_ref))
    _send(db, actor, [actor], [traveller[1]], "Booking confirmed: %s, %s (%s)" % (trip_name, traveller[0], pnr), body,
          ("trips", trip_ref), attachments=[(itinerary[1], itinerary[0], "application/pdf")],
          key="trip-%s-booked-%s" % (trip_ref, pnr))


def approval_requested(db, actor, aref, trip_ref, trip_name, traveller, approver, total, note):
    """``approver``: (full name, email)."""
    if not mail.enabled(db):
        return
    body = ("Hi %s,\n\n%s's trip %s, \"%s\", waits for your approval (%s, request %s)."
            % (approver[0].split()[0], traveller[0], trip_ref, trip_name, total, aref))
    if note:
        body += "\n\nNote from the booker: \"%s\"" % note
    body += "\n\nApprove or decline it: http://travel.test/approvals/%s\n" % aref
    _send(db, actor, [approver[1]], [], "Approval needed: %s, %s (%s)" % (trip_name, traveller[0], total), body,
          ("approvals", aref), key="approval-%s-requested" % aref)


def approval_decided(db, actor, aref, trip_ref, trip_name, traveller, requested_by, approver_name, status, note, itinerary):
    if not mail.enabled(db):
        return
    word = "approved" if status == "approved" else "declined"
    body = "%s %s trip %s, \"%s\", for %s (request %s)." % (approver_name, word, trip_ref, trip_name, traveller[0], aref)
    if note:
        body += "\n\nTheir note: \"%s\"" % note
    body += ("\n\nThe tickets are issued; the updated itinerary is attached." if word == "approved" else
             "\n\nThe seats stay held for now; change the trip and send it again, or cancel it.")
    body += "\nTrip page: http://travel.test/trips/%s\n" % trip_ref
    att = [(itinerary[1], itinerary[0], "application/pdf")] if word == "approved" and itinerary else []
    _send(db, actor, [requested_by], [traveller[1]], "Trip %s: %s, %s" % (word, trip_name, traveller[0]), body,
          ("approvals", aref), attachments=att, key="approval-%s-%s" % (aref, word))
