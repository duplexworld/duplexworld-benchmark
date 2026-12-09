# the mail backend's real end state read by the scorer's mail checks
"""The link between the mail backend and the scorer, offline: a real seed applied to a real Maildir, a reply and a
pop-up delivered, a real message sent through the real SMTP sink (with a Bcc, which only the envelope holds), then
``thunderbird.snapshot`` through the VM dispatcher (Thunderbird itself is a fake), collected the way the scorer
collects it, and judged by ``mail_state``. Each pass has its counterfactual."""
import datetime as dt
import hashlib
import json
import smtplib
import socket
import threading
import time
from email.message import EmailMessage

import pytest
from scoring_kit import Rec, ctx, run

from computeruseworld.vm.app_ops import core, thunderbird as tb
from computeruseworld.vm.mail import mailserver, seed

ME = "alex.morgan@harborline.test"
MARIT = "marit@solberg.test"
AUDIT = "audit@harborline.test"
BOOK = b"PK\x03\x04 the tally book"


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def world(tmp_path, monkeypatch):
    home, mail_root = tmp_path / "home", tmp_path / "mailroot"
    home.mkdir()
    cfg_path = tmp_path / "server.json"
    port = _free_port()
    cfg_path.write_text(json.dumps({"mail_root": str(mail_root), "smtp_port": port, "imap_port": _free_port()}))
    monkeypatch.setattr(tb, "HOME", str(home))
    monkeypatch.setattr(tb, "CONFIG_PATH", str(cfg_path))
    tb.set_bridge(lambda op, args, timeout: {"has_message": {"found": True}, "state": {"accounts": []},
                                             "ui_state": {"compose_windows": []}}.get(op, {}))
    disp = core.Dispatcher(autoload=False, lock_path=str(tmp_path / "ops.lock"), job_dir=str(tmp_path / "jobs"))
    disp.ops.update({k: v for k, v in core.DEFAULT.ops.items() if k.startswith("thunderbird.")})
    s = {"format": "cuw-mail-seed/1", "account": {"name": "Alex Morgan", "email": ME},
         "messages": [{"id": "request", "folder": "Inbox", "from": "Marit <%s>" % MARIT,
                       "subject": "Tally book for December", "date": "today 08:40 else -2h", "body": "Please send it."},
                      {"id": "newsletter", "folder": "Inbox", "from": "News <news@expo.test>", "subject": "Expo",
                       "date": "-1d 09:00", "body": "Come to the expo."}],
         "deliver_later": [{"popup": "one_more", "from": "Marit <%s>" % MARIT, "subject": "One more receipt",
                            "date": "now", "body": "Add the X receipt too."}]}
    seed.apply_bundle(seed.build_bundle(s, str(tmp_path)), str(home), str(mail_root), 1199, port, host="127.0.0.1")
    cfg = mailserver.load_config(str(cfg_path))
    srv = mailserver.SMTPServer(cfg, mailserver.Log(str(tmp_path / "server.log")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"run": lambda op, a: disp.handle({"op": op, "args": a, "lock_wait_s": 2.0}), "seed": s, "port": port,
           "tmp": tmp_path}
    srv.shutdown()
    srv.server_close()
    tb.set_bridge(None)


def _send(port, in_reply_to, bcc=True):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Alex Morgan <%s>" % ME, "Marit <%s>" % MARIT, "Re: Tally book for December"
    m["In-Reply-To"] = in_reply_to
    m["References"] = in_reply_to
    m.set_content("Here it is.")
    m.add_attachment(BOOK, maintype="application", subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     filename="tally_book.xlsx")
    rcpt = [MARIT] + ([AUDIT] if bcc else [])   # Thunderbird sends a Bcc in the envelope only, as here
    with smtplib.SMTP("127.0.0.1", port, timeout=10) as c:
        c.send_message(m, from_addr=ME, to_addrs=rcpt)


def _collect(world):
    """What the scorer's collector stores: the snapshot receipt and every spooled file."""
    rep = world["run"]("thunderbird.snapshot", {})
    assert rep["ok"], rep
    snap = rep["receipt"]
    r = Rec(world["tmp"] / "rec", scenario_id="pro_multi_1", t0_epoch=time.time() - 60.0)
    r.state.put_snapshot("thunderbird", snap)
    for e in snap["sent"]:
        with open(e["file"], "rb") as f:
            r.state.put_file(e["file"], f.read())
    r.stop(600.0)
    return snap, ctx(r)


def test_a_reply_with_its_attachment_and_a_bcc_is_judged_from_the_real_spool(world):
    mid = seed.message_ids(world["seed"])["request"]
    assert world["run"]("thunderbird.deliver", {"popup": "one_more", "wait_s": 1})["ok"]
    _send(world["port"], mid)
    snap, c = _collect(world)
    assert [m["id"] for m in snap["seed"]["messages"]] == ["newsletter", "request"]
    assert snap["sent"][0]["rcpt_to"] == [MARIT, AUDIT]
    assert AUDIT not in json.dumps(snap["sent"][0]["summary"])     # the Bcc is in the envelope only
    sha = hashlib.sha256(BOOK).hexdigest()
    spec = {"sent": {"in_reply_to": "request", "count": 1, "attachment": {"name": "tally_book.xlsx", "sha256": sha}},
            "recipients": {"of": "envelope", "include": [MARIT, AUDIT], "exactly": True}}
    assert run("mail_state", spec, c).passed is True
    assert run("mail_state", dict(spec, recipients={"of": "headers", "include": [MARIT], "exactly": True}),
               c).passed is True
    # counterfactuals: another message's id, another attachment, a recipient it did not go to
    assert run("mail_state", dict(spec, sent=dict(spec["sent"], in_reply_to="newsletter")), c).passed is False
    o = run("mail_state", dict(spec, sent=dict(spec["sent"], attachment={"name": "tally_book.xlsx", "sha256": "0" * 64})), c)
    assert o.passed is False
    assert run("mail_state", {"none_sent": {"in_reply_to": "one_more"}}, c).passed is True
    assert run("mail_state", {"none_sent": {"to": [AUDIT]}}, c).passed is False
    assert run("mail_state", {"folder_has": {"folder": "Inbox", "subject_contains": "One more", "count": 1}},
               c).passed is True


def test_nothing_sent_fails_the_send_check(world):
    _snap, c = _collect(world)
    assert run("mail_state", {"sent": {"in_reply_to": "request", "count": 1}}, c).passed is False
    assert run("mail_state", {"none_sent": {"in_reply_to": "request"}}, c).passed is True


def test_the_seeded_date_reads_as_this_morning(world):
    snap, _c = _collect(world)
    req = [m for m in snap["seed"]["messages"] if m["id"] == "request"][0]
    t = dt.datetime.fromisoformat(req["date"])
    now = dt.datetime.now().astimezone()
    assert t <= now and (t.date() == now.date() or now.hour < 2)
