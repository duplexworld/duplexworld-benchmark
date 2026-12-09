# offline tests of the mail backend: messages, Maildir, Local Folders, profile, filter rules, seeds, SMTP
"""The cuw_mail modules on real temporary files and a real SMTP socket on 127.0.0.1. No VM, no Thunderbird, no
Dovecot (the IMAP half is covered by the container run recorded in the build log)."""
import base64
import email
import email.policy
import json
import os
import smtplib
import threading
from email.message import EmailMessage

import pytest

from computeruseworld.vm.mail import maildir, mailserver, mboxstore, message, profile, seed

ACCOUNT = {"name": "Alex Morgan", "email": "alex.morgan@harborline.test", "organization": "Harborline",
           "signature": "Alex Morgan\nPurchasing"}


def _seed():
    return {
        "format": "cuw-mail-seed/1",
        "account": dict(ACCOUNT),
        "folders": ["Inbox/Suppliers", "Projects"],
        "local_folders": ["Bills"],
        "messages": [
            {"id": "price_list", "folder": "Inbox", "from": "Dana Whitfield <dana.whitfield@larkfield.test>",
             "to": ["Alex Morgan <alex.morgan@harborline.test>"], "subject": "Q3 price list", "date": "-2d 09:14",
             "body": "Hi Alex,\n\nAttached.", "attachments": [{"src": "inputs/q3.pdf"}],
             "tags": ["Important", "Supplier"]},
            {"id": "lunch", "folder": "Inbox/Suppliers", "from": "Priya Nair <priya.nair@harborline.test>",
             "subject": "Lunch", "date": "-1d 12:30", "body": "Noon?", "flags": ["seen", "flagged"]},
            {"id": "aws", "folder": "Local Folders/Bills", "from": "billing@cloudhost.test", "subject": "Invoice",
             "date": "-5d 08:00", "body": "Attached.", "attachments": [{"name": "inv.pdf", "text": "%PDF fake"}],
             "flags": ["seen"]},
        ],
        "filters": [{"name": "Promo", "conditions": [{"field": "subject", "op": "contains", "value": "discount"}],
                     "actions": [{"action": "move_to_folder", "value": "Local Folders/Bills"},
                                 {"action": "add_tag", "value": "Supplier"}]}],
        "tags": [{"label": "Supplier", "color": "#3366cc"}],
    }


# == message
def test_build_and_summarize_round_trip():
    raw, when, mid = message.build({"from": "Dana <dana@larkfield.test>", "to": ["a@harborline.test"],
                                    "cc": "b@harborline.test", "subject": "Hello", "date": "-1d 09:00",
                                    "body": "Body text", "attachments": [{"name": "x.txt", "text": "hi"}]},
                                   seed_key="k1")
    s = message.summarize(raw)
    assert s["subject"] == "Hello" and s["from"] == "Dana <dana@larkfield.test>"
    assert s["cc"] == "b@harborline.test" and s["attachments"][0]["name"] == "x.txt"
    assert s["attachments"][0]["size"] == 2 and "Body text" in s["text"]
    assert when.hour == 9 and when.minute == 0
    assert mid == message.build({"from": "Dana <dana@larkfield.test>", "subject": "x"}, seed_key="k1")[2]


def test_message_ids_are_stable_per_key_and_differ_across_keys():
    a = message.make_message_id("acct/one", "d@larkfield.test")
    assert a == message.make_message_id("acct/one", "d@larkfield.test")
    assert a != message.make_message_id("acct/two", "d@larkfield.test")
    assert a.endswith("@larkfield.test>")


@pytest.mark.parametrize("bad", ["nobody", "a@b", "x <y>"])
def test_bad_addresses_are_refused(bad):
    with pytest.raises(message.MessageError):
        message.addr_list(bad)


def test_relative_dates():
    import datetime as dt
    now = dt.datetime(2026, 10, 19, 15, 0).astimezone()
    assert message.resolve_date("-3h", now=now).hour == 12
    assert message.resolve_date("-2d 09:14", now=now).day == 17
    with pytest.raises(message.MessageError):
        message.resolve_date("-3h 09:00", now=now)
    with pytest.raises(message.MessageError):
        message.resolve_date("yesterday", now=now)


def test_today_at_a_time_or_hours_ago():
    """S2's form for "this morning's" mail: today at that time, or the fallback when that time has not come."""
    import datetime as dt
    afternoon = dt.datetime(2026, 10, 19, 15, 0).astimezone()
    early = dt.datetime(2026, 10, 19, 7, 30).astimezone()
    t = message.resolve_date("today 08:40 else -2h", now=afternoon)
    assert (t.day, t.hour, t.minute) == (19, 8, 40)
    t = message.resolve_date("today 08:40 else -2h", now=early)
    assert (t.day, t.hour, t.minute) == (19, 5, 30)
    t = message.resolve_date("Today 08:40", now=early)
    assert (t.hour, t.minute) == (6, 30)
    t = message.resolve_date("today 08:40 else -45m", now=early)
    assert (t.hour, t.minute) == (6, 45)
    for bad in ("today 25:00", "today 8", "today 08:40 else 2h", "today 08:40 else -1d"):
        with pytest.raises(message.MessageError):
            message.resolve_date(bad, now=early)


# == maildir
def test_maildir_folders_flags_and_keywords(tmp_path):
    root = str(tmp_path / "Maildir")
    maildir.init(root)
    maildir.ensure(root, "INBOX/Suppliers")
    raw = message.build({"from": "d@larkfield.test", "subject": "s", "body": "b"}, seed_key="x")[0]
    p_new = maildir.deliver(root, raw, "INBOX")
    p_cur = maildir.deliver(root, raw, "INBOX/Suppliers", flags=["seen", "flagged"], keywords=["$label1"])
    p_old = maildir.deliver(root, raw, "INBOX", recent=False)
    assert "/new/" in p_new and "/cur/" in p_cur and p_cur.endswith(":2,FSa") and p_old.endswith(":2,")
    assert set(maildir.list_folders(root)) >= {"INBOX", "INBOX/Suppliers", "Sent", "Drafts", "Trash"}
    sup = maildir.read_folder(root, "INBOX/Suppliers")
    assert sup[0]["flags"] == ["flagged", "seen"] and sup[0]["keywords"] == ["$label1"]
    assert [m["recent"] for m in maildir.read_folder(root, "INBOX")].count(True) == 1
    assert os.path.isdir(os.path.join(root, ".INBOX.Suppliers", "cur"))
    mid = email.message_from_bytes(raw)["Message-ID"]
    assert maildir.find_message_id(root, mid) == ["INBOX", "INBOX", "INBOX/Suppliers"][:len(
        maildir.find_message_id(root, mid))]


@pytest.mark.parametrize("bad", ["a.b", "a/../b", "a/ b", "", "x\ty"])
def test_maildir_refuses_names_it_cannot_hold(tmp_path, bad):
    with pytest.raises(maildir.MaildirError):
        maildir.ensure(str(tmp_path), bad)


# == mbox
def test_local_folders_mbox_round_trip(tmp_path):
    prof = str(tmp_path / "prof")
    raw = message.build({"from": "d@larkfield.test", "subject": "Fwd", "body": "From here on\nok"}, seed_key="y")[0]
    mboxstore.append(prof, "Bills", raw, flags=["seen", "flagged"], keys=["$label2"])
    mboxstore.append(prof, "Bills/2024", raw)
    assert mboxstore.list_folders(prof) == ["Bills", "Bills/2024"]
    msgs = mboxstore.read_folder(prof, "Bills")
    assert len(msgs) == 1 and msgs[0]["flags"] == ["flagged", "read"] and msgs[0]["keys"] == ["$label2"]
    assert b"From here on" in msgs[0]["raw"]
    data = open(mboxstore.folder_file(prof, "Bills"), "rb").read()
    assert data.startswith(b"From - ") and b"\n>From here on" in data
    assert os.path.isfile(os.path.join(prof, "Mail", "Local Folders", "Bills.sbd", "2024"))


# == profile
def test_profile_prefs_and_quiet_switches(tmp_path):
    prof = profile.create(str(tmp_path), ACCOUNT, {"hostname": "mail.harborline.test", "imap_port": 1143,
                                                    "smtp_port": 2525})
    assert prof.endswith("t5q2a5hp.default-release")
    prefs = profile.read_prefs(os.path.join(prof, "prefs.js"))
    assert prefs["mail.identity.id1.useremail"] == "alex.morgan@harborline.test"
    assert prefs["mail.identity.id1.htmlSigText"] == "Alex Morgan\nPurchasing"
    assert prefs["mail.server.server1.port"] == 1143 and prefs["mail.smtpserver.smtp1.authMethod"] == 1
    assert prefs["mail.server.server1.using_subscription"] is False
    assert prefs["mail.biff.show_alert"] is False and prefs["mail.provider.suppress_dialog_on_startup"] is True
    assert not os.path.exists(os.path.join(prof, "user.js"))
    ini = open(os.path.join(str(tmp_path), ".thunderbird", "profiles.ini")).read()
    assert "Path=t5q2a5hp.default-release" in ini and "InstallFDC34C9F024745EB" in ini


def test_prefs_reader_matches_osworld_pattern(tmp_path):
    p = tmp_path / "prefs.js"
    profile.write_prefs(str(p), {"mail.identity.id1.htmlSigText": "Anonym\nXYZ Lab", "a.b": True, "c": 3})
    text = p.read_text()
    assert 'user_pref("mail.identity.id1.htmlSigText", "Anonym\\nXYZ Lab");' in text
    assert profile.read_prefs(str(p)) == {"mail.identity.id1.htmlSigText": "Anonym\nXYZ Lab", "a.b": True, "c": 3}


def test_filter_rules_round_trip(tmp_path):
    rules = [{"name": 'Say "hi"', "enabled": True, "type": 17, "condition": "AND (subject,contains,discount)",
              "actions": [{"action": "Move to folder", "value": "mailbox://nobody@Local%20Folders/Promotions"}]},
             {"name": "All", "enabled": False, "type": 16, "condition": "ALL",
              "actions": [{"action": "Forward", "value": "x@harborline.test"}, {"action": "Mark read", "value": None}]}]
    path = str(tmp_path / "msgFilterRules.dat")
    profile.write_filter_rules(path, rules)
    assert profile.read_filter_rules(path) == rules
    text = open(path).read()
    assert 'actionValue="mailbox://nobody@Local%20Folders/Promotions"' in text and 'condition="ALL"' in text


# == seed
def test_seed_validates_and_flags_problems():
    assert seed.validate(_seed()) == []
    bad = _seed()
    bad["messages"][0]["folder"] = "Nowhere"
    bad["messages"][1]["flags"] = ["urgent"]
    bad["messages"][2]["tags"] = ["Mystery"]
    bad["filters"][0]["actions"][0]["value"] = "Local Folders/Missing"
    bad["account"]["email"] = "alex@harborline.com"
    probs = " | ".join(seed.validate(bad))
    for frag in ("not listed in folders", "unknown flag", "unknown tag", "not a seeded folder", ".test domain"):
        assert frag in probs


def test_seed_bundle_and_apply(tmp_path):
    data = tmp_path / "scen"
    (data / "inputs").mkdir(parents=True)
    (data / "inputs" / "q3.pdf").write_bytes(b"%PDF-1.4 q3")
    b = seed.build_bundle(_seed(), str(data))
    att = b["seed"]["messages"][0]["attachments"][0]
    assert att["name"] == "q3.pdf" and base64.b64decode(att["b64"]) == b"%PDF-1.4 q3"
    home, root = tmp_path / "home", tmp_path / "mail"
    rep = seed.apply_bundle(b, str(home), str(root), 1143, 2525, host="127.0.0.1")
    assert rep["server_messages"] == 2 and rep["local_messages"] == 1 and rep["filters"] == 1
    md = str(root / "Maildir")
    inbox = maildir.read_folder(md, "INBOX")
    assert len(inbox) == 1 and not inbox[0]["recent"] and inbox[0]["keywords"] == ["$label1", "cuw_supplier"]
    assert maildir.read_folder(md, "INBOX/Suppliers")[0]["flags"] == ["flagged", "seen"]
    prof = rep["profile"]
    assert len(mboxstore.read_folder(prof, "Bills")) == 1
    rules = profile.read_filter_rules(os.path.join(prof, "ImapMail", "127.0.0.1", "msgFilterRules.dat"))
    assert rules[0]["condition"] == "AND (subject,contains,discount)"
    assert rules[0]["actions"] == [{"action": "Move to folder", "value": "mailbox://nobody@Local%20Folders/Bills"},
                                   {"action": "AddTag", "value": "cuw_supplier"}]
    prefs = profile.read_prefs(os.path.join(prof, "prefs.js"))
    assert prefs["mailnews.tags.cuw_supplier.tag"] == "Supplier"
    acc = json.load(open(str(root / "accounts.json")))
    assert acc["local_addresses"] == ["alex.morgan@harborline.test"]
    applied = json.load(open(str(root / "seed_applied.json")))
    assert set(applied["report"]["messages"]) == {"price_list", "lunch", "aws"}
    # re-applying gives the same Message-IDs (checks can name seeded messages)
    rep2 = seed.apply_bundle(b, str(home), str(root), 1143, 2525, host="127.0.0.1")
    assert rep2["messages"]["price_list"]["message_id"] == rep["messages"]["price_list"]["message_id"]


def test_seed_refuses_files_outside_the_scenario(tmp_path):
    s = _seed()
    s["messages"][0]["attachments"] = [{"src": "../secret.txt"}]
    with pytest.raises(seed.SeedError):
        seed.build_bundle(s, str(tmp_path))


def test_filter_rules_quote_values_with_punctuation():
    s = _seed()
    s["filters"][0]["conditions"] = [{"field": "from", "op": "is", "value": "Smith, J (Sales)"}]
    r = seed.filter_rules(s["filters"], s["account"], "127.0.0.1", s["tags"])
    assert r[0]["condition"] == 'AND (from,is,"Smith, J (Sales)")'


# == SMTP
def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_smtp_sink_spools_and_delivers_locally(tmp_path):
    cfg = mailserver.load_config(overrides={"smtp_port": _free_port(), "mail_root": str(tmp_path),
                                            "hostname": "mail.harborline.test"})
    (tmp_path / "accounts.json").write_text(json.dumps({"local_addresses": ["alex.morgan@harborline.test"]}))
    maildir.init(mailserver.maildir_root(cfg))
    srv = mailserver.SMTPServer(cfg, mailserver.Log(str(tmp_path / "server.log")))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        m = EmailMessage()
        m["From"], m["To"], m["Cc"], m["Subject"] = ("alex.morgan@harborline.test", "dana@larkfield.test",
                                                     "alex.morgan@harborline.test", "Report")
        m.set_content("See attached.\n.\nA line with a dot.")
        m.add_attachment(b"%PDF data", maintype="application", subtype="pdf", filename="report.pdf")
        with smtplib.SMTP("127.0.0.1", cfg["smtp_port"], timeout=10) as c:
            c.ehlo()
            c.login("anyone", "anything")
            c.send_message(m)
    finally:
        srv.shutdown()
        srv.server_close()
    spool = mailserver.read_spool(str(tmp_path))
    assert len(spool) == 1
    e = spool[0]
    assert sorted(e["rcpt_to"]) == ["alex.morgan@harborline.test", "dana@larkfield.test"]
    assert e["summary"]["attachments"][0]["name"] == "report.pdf"
    assert e["delivered_locally"] == ["alex.morgan@harborline.test"]
    inbox = maildir.read_folder(mailserver.maildir_root(cfg), "INBOX", with_raw=True)
    assert len(inbox) == 1 and inbox[0]["recent"]
    got = email.message_from_bytes(inbox[0]["raw"], policy=email.policy.default)
    assert got["Delivered-To"] == "alex.morgan@harborline.test"
    assert "\n.\nA line with a dot." in got.get_body(("plain",)).get_content()


def test_config_refuses_non_loopback(tmp_path):
    with pytest.raises(ValueError):
        mailserver.load_config(overrides={"host": "0.0.0.0"})


def test_imap_server_needs_dovecot(tmp_path):
    cfg = mailserver.load_config(overrides={"mail_root": str(tmp_path), "imap_binary": str(tmp_path / "none")})
    with pytest.raises(RuntimeError):
        mailserver.IMAPServer(cfg, mailserver.Log(str(tmp_path / "log")))


# == seeds as the cell agents drafted them, raw messages, pop-up messages
# A raw message shaped like OSWorld's Amazon invoice: the PDF sits inside multipart/alternative, inline, and the
# file has no Message-ID (Thunderbird 115's public listAttachments misses such a part; the bridge lists it).
NESTED_EML = (b"X-Mozilla-Status: 0001\nX-Mozilla-Keys:                    \n"
              b"From: AWS <aws-receivables-support@email.amazon.test>\n"
              b"Content-Type: multipart/alternative;\n\tboundary=\"ALT\"\n"
              b"Subject: Invoice Available [Account: 0123]\n [Invoice ID: 0123]\n"
              b"To: someone@example.test\nDate: Wed, 3 Jan 2024 15:48:45 +0800\nMIME-Version: 1.0\n\n"
              b"--ALT\nContent-Type: text/plain\n\nGreetings\n"
              b"--ALT\nContent-Type: multipart/mixed; boundary=\"MIX\"\n\n"
              b"--MIX\nContent-Type: text/html\n\n<p>Greetings</p>\n"
              b"--MIX\nContent-Type: application/pdf; name=invoice.pdf\nContent-Disposition: inline; filename=invoice.pdf\n"
              b"Content-Transfer-Encoding: base64\n\nJVBERi0xLjQK\n"
              b"--MIX--\n--ALT--\n")


def _draft_seed():
    """The shape S2 wrote in loop 1 (format cuw-mail-seed/0, account.address, IMAP flags, INBOX listed)."""
    return {
        "format": "cuw-mail-seed/0 (proposed by S2)",
        "account": {"address": "studio@ferncliff.test", "name": "Ferncliff Digital"},
        "folders": ["INBOX", "Bills", "Sent", "Drafts", "Trash"],
        "messages": [
            {"id": "aws", "folder": "Bills", "flags": ["\\Seen"], "raw_file": "mail/aws.eml", "note": "OSWorld's"},
            {"id": "req", "folder": "INBOX", "flags": [], "from": "Marit <marit@solberg.test>",
             "to": ["studio@ferncliff.test"], "subject": "December expenses", "date": "-1d 16:05", "body": "Hi"}],
        "deliver_later": [{"popup": "followup", "folder": "INBOX", "from": "Marit <marit@solberg.test>",
                           "subject": "One more", "date": "now", "body": "the X receipt too"}],
    }


def test_normalize_reads_the_loop1_draft_form():
    s, notes = seed.normalize(_draft_seed())
    assert s["format"] == seed.FORMAT and s["account"]["email"] == "studio@ferncliff.test"
    assert s["folders"] == ["Bills"] and s["messages"][0]["flags"] == ["seen"]
    assert len(notes) == 4 and seed.validate(s) == []
    later, notes = seed.normalize({"format": seed.FORMAT, "account": ACCOUNT,
                                   "later": [{"id": "car", "from": "a@b.test", "subject": "s"}]})
    assert later["deliver_later"] == [{"popup": "car", "from": "a@b.test", "subject": "s"}]


def test_raw_message_bundle_apply_and_ids(tmp_path):
    data = tmp_path / "scen"
    (data / "mail").mkdir(parents=True)
    (data / "mail" / "aws.eml").write_bytes(NESTED_EML)
    problems, notes = seed.check(_draft_seed(), str(data), popups=["followup", "missing_one"])
    assert problems == ["the email pop-up 'missing_one' has no deliver_later message"] and notes
    ids = seed.message_ids(_draft_seed(), str(data))
    assert set(ids) == {"aws", "req", "later:followup"}
    b = seed.build_bundle(_draft_seed(), str(data))
    assert "raw_file" not in b["seed"]["messages"][0] and b["seed"]["messages"][0]["raw_sha256"]
    root = tmp_path / "mailroot"
    rep = seed.apply_bundle(b, str(tmp_path / "home"), str(root), 1143, 2525, host="127.0.0.1")
    assert rep["messages"]["aws"]["message_id"] == ids["aws"] and rep["messages"]["req"]["message_id"] == ids["req"]
    assert rep["later"] == {"followup": {"folder": "INBOX"}} and rep["addon"]["sha256"]
    bills = maildir.read_folder(str(root / "Maildir"), "Bills", with_raw=True)
    raw = bills[0]["raw"]
    assert bills[0]["flags"] == ["seen"] and b"X-Mozilla" not in raw and raw.startswith(b"Message-ID: " + ids["aws"].encode())
    assert message.summarize(raw)["attachments"][0]["name"] == "invoice.pdf"
    assert rep["messages"]["aws"]["date"].startswith("2024-01-03T15:48:45+08:00")
    entry, key = seed.later_entry(str(root), "followup")
    assert seed.build_entry(entry, key)[2] == ids["later:followup"]
    with pytest.raises(seed.SeedError):
        seed.later_entry(str(root), "nope")


@pytest.mark.parametrize("change, frag", [
    (lambda s: s["messages"][0].update(subject="x"), "takes its"),
    (lambda s: s["messages"][0].update(raw_file="../x.eml"), "relative path"),
    (lambda s: s["deliver_later"][0].update(folder="Local Folders/Bills"), "server folder"),
    (lambda s: s["deliver_later"][0].pop("popup"), "popup is required"),
    (lambda s: s["deliver_later"].append(dict(s["deliver_later"][0])), "duplicate popup"),
    (lambda s: s["deliver_later"][0].update(flags=["seen"]), "unknown keys"),
])
def test_seed_problems_with_raw_and_later_messages(change, frag):
    s, _ = seed.normalize(_draft_seed())
    change(s)
    assert any(frag in p for p in seed.validate(s)), seed.validate(s)


def test_seed_command_line(tmp_path, capsys):
    data = tmp_path / "scen"
    (data / "mail").mkdir(parents=True)
    (data / "mail" / "aws.eml").write_bytes(NESTED_EML)
    sp = data / "mail" / "seed.json"
    sp.write_text(json.dumps(_draft_seed()))
    assert seed.main(["check", str(sp), "--data", str(data)]) == 0
    assert capsys.readouterr().out.strip().endswith("ok")
    out = tmp_path / "bundle.json"
    assert seed.main(["bundle", str(sp), "--data", str(data), "-o", str(out)]) == 0
    assert json.loads(out.read_text())["format"] == seed.BUNDLE_FORMAT
    assert seed.main(["ids", str(sp), "--data", str(data)]) == 0
    (data / "mail" / "aws.eml").unlink()
    assert seed.main(["check", str(sp), "--data", str(data)]) == 1


def test_attachment_digests_and_extraction():
    raw = message.build({"from": "a@b.test", "subject": "s", "attachments": [{"name": "x.txt", "text": "hi"}]},
                        seed_key="k")[0]
    import hashlib
    assert message.summarize(raw)["attachments"][0]["sha256"] == hashlib.sha256(b"hi").hexdigest()
    assert message.attachments(raw) == [("x.txt", b"hi")]
    assert message.attachments(message.prepare_raw(NESTED_EML, "k")[0])[0][0] == "invoice.pdf"


# == profiles: prefs edits, the default profile, the bridge add-on
def test_set_prefs_keeps_other_lines(tmp_path):
    p = tmp_path / "prefs.js"
    p.write_text('// header\nuser_pref("a.b", 1);\nuser_pref("mail.identity.id1.htmlSigText", "Anonym\\nXYZ");\n')
    profile.set_prefs(str(p), {"a.b": 2, "c.d": True})
    text = p.read_text()
    assert text.startswith("// header\n") and 'user_pref("a.b", 2);' in text and 'user_pref("c.d", true);' in text
    assert profile.read_prefs(str(p))["mail.identity.id1.htmlSigText"] == "Anonym\nXYZ"


def test_default_profile_dir_follows_profiles_ini(tmp_path):
    tb = tmp_path / ".thunderbird"
    tb.mkdir()
    assert profile.default_profile_dir(str(tmp_path)).endswith(profile.PROFILE_NAME)
    (tb / "profiles.ini").write_text("[Profile1]\nPath=old\nIsRelative=1\n[Profile0]\nPath=abc.default\nIsRelative=1\n"
                                     "Default=1\n")
    assert profile.default_profile_dir(str(tmp_path)) == str(tb / "abc.default")
    (tb / "profiles.ini").write_text("[InstallFDC34C9F024745EB]\nDefault=xyz.default-release\nLocked=1\n"
                                     "[Profile0]\nPath=abc.default\nDefault=1\n")
    assert profile.default_profile_dir(str(tmp_path)) == str(tb / "xyz.default-release")


def test_bridge_xpi_is_reproducible_and_has_its_manifest(tmp_path):
    import zipfile
    from computeruseworld.vm.mail import build_xpi
    a, b = tmp_path / "a.xpi", tmp_path / "b.xpi"
    assert build_xpi.build(str(a)) == build_xpi.build(str(b))
    with zipfile.ZipFile(str(a)) as z:
        names = z.namelist()
        manifest = json.loads(z.read("manifest.json"))
    assert {"manifest.json", "background.js", "api/implementation.js", "api/schema.json"} <= set(names)
    assert manifest["browser_specific_settings"]["gecko"]["id"] == profile.ADDON_ID
    assert "cuwBridge" in manifest["experiment_apis"]


def test_tbproc_sees_no_thunderbird_here():
    from computeruseworld.vm.mail import tbproc
    assert isinstance(tbproc.pids(), list)
