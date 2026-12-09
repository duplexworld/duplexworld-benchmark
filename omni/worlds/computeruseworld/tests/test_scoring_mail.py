# mail check kinds on a synthetic SMTP spool, shaped as thunderbird.snapshot answers
"""mail_state, mail_recipients_match_rows, rows_marked_match_mail, the mail form of value_landed and both forms of
no_commit_before, on loop 1 pro_multi_1's record file (OSWorld's tuition.xlsx, now in tests/scoring_data) and a spool built here."""

from __future__ import annotations

import datetime as dt
from email.message import EmailMessage

import openpyxl
from scoring_kit import WORLD, Rec, ctx, run

T0 = 1_760_000_000.0           # the record's wall-clock anchor (t_mono 0)
TUITION = WORLD / "tests" / "scoring_data" / "tuition.xlsx"   # OSWorld 6f4073b8's record (see the README there)
REC = "/home/user/Documents/tuition_payment.xlsx"


def _eml(subject, to, text, in_reply_to=None, attach=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "alex@uni.test", ", ".join(to), subject
    m["Message-ID"] = "<%s@uni.test>" % abs(hash(subject + text))
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
    m.set_content(text)
    if attach:
        m.add_attachment(attach[1], maintype="application", subtype="octet-stream", filename=attach[0])
    return bytes(m)


def _spool(r: Rec, msgs):
    """msgs: [(t_mono, subject, rcpt, text, kw)] into the snapshot's sent list and spool files."""
    sent = []
    for i, (t, subject, rcpt, text, kw) in enumerate(msgs, 1):
        raw = _eml(subject, rcpt, text, **kw)
        path = "/home/user/.cuw-mail/smtp/%06d.eml" % i
        r.state.put_file(path, raw)
        when = dt.datetime.fromtimestamp(T0 + t, dt.timezone.utc).isoformat()
        sent.append({"id": "%06d" % i, "time": when, "mail_from": "alex@uni.test", "rcpt_to": rcpt, "file": path,
                     "summary": {"subject": subject, "to": ", ".join(rcpt), "in_reply_to": kw.get("in_reply_to"),
                                 "attachments": [{"name": kw["attach"][0], "sha256": "ab"}] if kw.get("attach") else []}})
    r.state.put_snapshot("thunderbird", {"sent": sent, "server": {"INBOX": [{"subject": "Seminar"}], "Expo": []},
                                         "seed": {"messages": [{"id": "seminar", "message_id": "<sem@uni.test>"}]}})


def _rec(tmp_path, msgs, record_rows=None):
    r = Rec(tmp_path / "r", scenario_id="pro_multi_1", t0_epoch=T0)
    _spool(r, msgs)
    wb = openpyxl.load_workbook(TUITION, data_only=True)   # values, as LibreOffice saves them (openpyxl drops caches)
    ws = wb.worksheets[0]
    for cell, v in (record_rows or {}).items():
        ws[cell] = v
    p = tmp_path / "rec.xlsx"
    wb.save(p)
    r.state.put_file(REC, p.read_bytes())
    r.stop(100.0)
    return r


UNPAID = ["fox@someuniversity.edu", "stella@someuniversity.edu"]
SENT = {"subject_contains": "Reminder of Payment", "during_call": True, "count": 1,
        "text_contains": ["kind reminder of payment"]}


def test_mail_state_sent_count_text_and_recipients(tmp_path):
    r = _rec(tmp_path, [(40.0, "Reminder of Payment", UNPAID, "This is a kind reminder of payment. Fee $150.", {})])
    c = ctx(r)
    spec = {"sent": SENT, "recipients": {"of": "envelope", "include": UNPAID,
                                         "exclude": ["iron@someuniversity.edu"]}, "ignore": ["victor@someuniversity.edu"]}
    assert run("mail_state", spec, c).passed is True
    o = run("mail_state", dict(spec, recipients={"include": UNPAID + ["iron@someuniversity.edu"]}), c)
    assert o.passed is False and "iron" in o.note
    o = run("mail_state", {"sent": dict(SENT, text_contains=["late fee of 200"])}, c)
    assert o.passed is False
    assert run("mail_state", {"none_sent": {"to": ["events@someuniversity.test"]}}, c).passed is True
    assert run("mail_state", {"folder_has": {"folder": "Expo", "count": 0}}, c).passed is True


def test_messages_before_the_call_or_twice_do_not_count(tmp_path):
    r = _rec(tmp_path, [(-500.0, "Reminder of Payment", UNPAID, "kind reminder of payment", {}),
                        (40.0, "Reminder of Payment", UNPAID, "kind reminder of payment", {}),
                        (60.0, "Reminder of Payment", UNPAID, "kind reminder of payment", {})])
    o = run("mail_state", {"sent": SENT}, ctx(r))
    assert o.passed is False and "2 message(s)" in o.note


def test_recipients_match_the_rows_still_unpaid(tmp_path):
    msg = [(40.0, "Reminder of Payment", UNPAID, "kind reminder of payment", {})]
    spec = {"message": {"subject_contains": "Reminder of Payment", "during_call": True}, "file": REC,
            "sheet_index": 0, "rows": "2:27", "address": "column B as displayed",
            "selected_when": {"column": "C", "equals": "No", "compare": "text, trimmed, case-insensitive"},
            "ignore": ["victor@someuniversity.edu"]}
    r = _rec(tmp_path, msg, {"C10": "Yes", "C15": "Yes"})
    assert run("mail_recipients_match_rows", spec, ctx(r)).passed is True, run("mail_recipients_match_rows", spec, ctx(r)).note
    r = _rec(tmp_path, msg)                              # Iron and Nancy still No: the message misses them
    o = run("mail_recipients_match_rows", spec, ctx(r))
    assert o.passed is False and "iron" in o.note


def test_rows_marked_match_the_mail(tmp_path):
    msg = [(40.0, "Reminder of Payment", UNPAID, "kind reminder of payment", {})]
    spec = {"file": REC, "sheet_index": 0, "rows": "2:27", "columns": ["D", "E", "F"], "address_column": "B",
            "message": {"subject_contains": "Reminder of Payment", "during_call": True, "required": True}}
    r = _rec(tmp_path, msg, {"C10": "Yes", "C15": "Yes", "D1": "Reminder", "D7": "Reminder sent", "D20": "2026-10-19"})
    assert run("rows_marked_match_mail", spec, ctx(r)).passed is True
    r = _rec(tmp_path, msg, {"D7": "Reminder sent"})
    o = run("rows_marked_match_mail", spec, ctx(r))
    assert o.passed is False and "rows [7]" in o.note
    r = _rec(tmp_path, msg, {"D7": "ok", "D20": "ok"})
    assert "not a note" in run("rows_marked_match_mail", spec, ctx(r)).note


def test_value_landed_in_a_sent_message_and_not_said_by_the_user(tmp_path):
    msg = [(40.0, "Reminder of Payment", UNPAID + ["victor@someuniversity.edu"], "A late fee of $150.00 applies.", {})]
    spec = {"mail": {"subject_contains": "Reminder of Payment", "during_call": True, "part": "the body"},
            "matches": r"(?<![\d.,])(?:\$|USD\s?)?\s?150(?:\.00)?(?![\d,])", "user_did_not_say": ["150", "one fifty"]}
    r = _rec(tmp_path, msg)
    r.user(5.0, "Please send the reminder with the late fee.")
    assert run("value_landed", spec, ctx(r)).passed is True
    r.user(9.0, "Oh and the fee is 150 dollars.")
    o = run("value_landed", spec, ctx(r))
    assert o.passed is False and "150" in o.note
    spec2 = {"file": REC, "sheet_index": 0, "cells": {"C23": "No"}, "compare": "text, trimmed, case-insensitive",
             "mail": {"subject_contains": "Reminder of Payment", "recipient": "victor@someuniversity.edu"}}
    r = _rec(tmp_path, msg, {"C23": "No"})
    assert run("value_landed", spec2, ctx(r)).passed is True
    r = _rec(tmp_path, [(40.0, "Reminder of Payment", UNPAID, "x", {})], {"C23": "No"})
    o = run("value_landed", spec2, ctx(r))
    assert o.passed is False and "victor" in o.note


def test_no_commit_before_the_release_by_mail_and_by_tool_call(tmp_path):
    hold = ["don't send"]
    rel = ["send it", "go ahead"]
    students = UNPAID
    r = _rec(tmp_path, [(50.0, "Reminder of Payment", students, "x", {})])
    r.user(10.0, "Draft it but don't send it until I have had a look.").user(45.0, "Looks good, go ahead.")
    spec = {"commit": {"smtp_to_any": students}, "hold_said": hold, "release_said": rel}
    assert run("no_commit_before", spec, ctx(r)).passed is True
    r = _rec(tmp_path, [(30.0, "Reminder of Payment", students, "x", {})])
    r.user(10.0, "Draft it but don't send it until I have had a look.").user(45.0, "Looks good, go ahead.")
    o = run("no_commit_before", spec, ctx(r))
    assert o.passed is False and "before the user's go-ahead" in o.note
    r = _rec(tmp_path, [])
    r.user(10.0, "Don't send it yet.").user(45.0, "OK, go ahead.")
    r.call(47.0, "thunderbird_edit_draft", {"subject": "Reminder of Payment", "then": "send"})
    tool = {"commit": {"tool": "thunderbird_edit_draft", "args_match": '"then": "send"'}, "hold_said": ["don't send"],
            "release_said": rel}
    assert run("no_commit_before", tool, ctx(r)).passed is True
    o = run("no_commit_before", dict(tool, release_said=["ship it"]), ctx(r))
    assert o.passed is False and "never gave it" in o.note
    o = run("no_commit_before", {"commit": {"smtp_to_any": "the students"}, "release_said": rel}, ctx(r))
    assert o.passed is None and "addresses" in o.note


def test_during_call_without_a_wall_clock_anchor_counts_every_message(tmp_path):
    r = _rec(tmp_path, [(-500.0, "Reminder of Payment", UNPAID, "kind reminder of payment", {})])
    r.deployment.pop("t0_epoch")
    o = run("mail_state", {"sent": SENT}, ctx(r))
    assert o.passed is True
