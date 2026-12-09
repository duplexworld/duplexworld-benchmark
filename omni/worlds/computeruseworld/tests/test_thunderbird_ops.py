# offline tests of the thunderbird ops through the VM dispatcher, with a fake bridge in place of Thunderbird
"""src/vm/app_ops/thunderbird.py without a VM or Thunderbird: the CUW Bridge add-on is a fake that records each
command and answers as the add-on does; the mail store, the seed and the SMTP spool are real files in tmp_path."""
import json
import os
import pathlib
import time

import pytest

from computeruseworld.vm.app_ops import core, thunderbird as tb
from computeruseworld.vm.mail import maildir, seed

ACCOUNT = {"name": "Alex Morgan", "email": "alex.morgan@harborline.test", "organization": "Harborline"}
SECRET_BODY = "The supplier's new price for SKU 114 is 12.40 per box"


class FakeBridge(object):
    """Answers like the add-on: a dict per op, or a BridgeError for the codes the add-on raises."""

    def __init__(self):
        self.calls = []
        self.answers = {}
        self.fail = {}

    def __call__(self, op, args, timeout):
        self.calls.append((op, json.loads(json.dumps(args))))
        if op in self.fail:
            code, msg = self.fail[op]
            raise tb.mail("bridge").BridgeError(code, msg)
        ans = self.answers.get(op)
        if callable(ans):
            return ans(args)
        if ans is not None:
            return ans
        return {"ping": {"bridge": "fake"}, "compose": {"action": "opened", "attachments": len(args.get(
            "attachments") or [])}, "state": {"accounts": [{"name": "alex.morgan@harborline.test", "default": True}]},
            "ui_state": {"compose_windows": []}, "has_message": {"found": True}}.get(op, {})

    def ops(self):
        return [c[0] for c in self.calls]


class FakeDesktop(object):
    """wmctrl and xprop as on the VM: Thunderbird's main window behind Calc, and the message windows opened."""

    def __init__(self):
        self.windows = [(0x00800039, "Mail.thunderbird", "Inbox - alex.morgan@harborline.test - Mozilla Thunderbird"),
                        (0x02e00098, "libreoffice.libreoffice-calc", "orders.xlsx - LibreOffice Calc")]
        self.active = 0x02e00098
        self.calls = []

    def __call__(self, argv, timeout=10.0, input_text=None):
        self.calls.append(list(argv))
        if argv[:2] == ["wmctrl", "-l"]:
            return 0, "".join("0x%08x  0 100  0 0 800 600 %s  vm %s\n" % (i, c, t) for i, c, t in self.windows), ""
        if argv[:2] == ["xprop", "-root"]:
            return 0, "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x%x\n" % self.active, ""
        if argv[:3] == ["wmctrl", "-i", "-a"]:
            self.active = int(argv[3], 16)
            return 0, "", ""
        if argv[:2] == ["xprop", "-id"]:   # the main window's role is 3pane, a message in its own window messageWindow
            title = next((t for i, _c, t in self.windows if i == int(argv[2], 16)), "")
            role = "3pane" if title.startswith("Inbox") else "messageWindow"
            return 0, 'WM_WINDOW_ROLE(STRING) = "%s"\n' % role, ""
        return 1, "", "unknown command"

    def raised(self):
        return [c[3] for c in self.calls if c[:3] == ["wmctrl", "-i", "-a"]]


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    mail_root = tmp_path / "mailroot"
    cfg = tmp_path / "server.json"
    cfg.write_text(json.dumps({"mail_root": str(mail_root), "smtp_port": 2599, "imap_port": 1199}))
    monkeypatch.setattr(tb, "HOME", str(home))
    monkeypatch.setattr(tb, "CONFIG_PATH", str(cfg))
    fake = FakeBridge()
    tb.set_bridge(fake)
    disp = core.Dispatcher(autoload=False, lock_path=str(tmp_path / "ops.lock"), job_dir=str(tmp_path / "jobs"))
    for name, spec in core.DEFAULT.ops.items():
        if name.startswith("thunderbird."):
            disp.ops[name] = spec
    desk = FakeDesktop()
    disp.sh = desk

    def run(op, args):
        return disp.handle({"op": op, "args": args, "lock_wait_s": 2.0})

    yield {"run": run, "bridge": fake, "home": home, "mail_root": mail_root, "tmp": tmp_path, "desktop": desk}
    tb.set_bridge(None)


def _seed_bundle(tmp_path):
    s = {"format": "cuw-mail-seed/1", "account": dict(ACCOUNT), "folders": ["Bills"],
         "messages": [{"id": "req", "folder": "Inbox", "from": "Marit <marit@solberg.test>", "subject": "Request",
                       "date": "-1d 10:00", "body": "Please send the book."}],
         "deliver_later": [{"popup": "followup", "from": "Marit <marit@solberg.test>", "subject": "One more",
                            "date": "now", "body": SECRET_BODY,
                            "attachments": [{"name": "note.txt", "text": "hello"}]}]}
    return s, seed.build_bundle(s, str(tmp_path))


# == compose
def test_reply_reaches_the_bridge_and_the_receipt_holds_no_content(env):
    rep = env["run"]("thunderbird.compose", {"kind": "reply", "message": {"folder": "Inbox", "subject": "Request"},
                                             "body": SECRET_BODY, "then": "keep_open"})
    assert rep["ok"] and rep["status"] == "completed"
    op, args = env["bridge"].calls[-1]
    assert op == "compose" and args["mode"] == "reply" and args["message"] == {
        "folder": "Inbox", "subject": "Request", "which": "only"}
    assert rep["receipt"]["summary"] == "Opened the reply in a message window."
    assert SECRET_BODY not in json.dumps(rep["receipt"])
    assert "_detail" not in rep["receipt"]


def test_missing_attachment_fails_before_anything_is_created(env):
    rep = env["run"]("thunderbird.compose", {"kind": "new", "to": ["dana@larkfield.test"], "subject": "x",
                                             "attachments": ["/no/such/file.pdf"], "then": "send"})
    assert not rep["ok"] and rep["error"]["code"] == "not_found" and rep["effect"] == "none"
    assert env["bridge"].calls == []


@pytest.mark.parametrize("args, frag", [
    ({"kind": "new", "subject": "Hi", "then": "send"}, "at least one address"),
    ({"kind": "new", "to": ["a@b.test"], "then": "send"}, "needs a subject"),
    ({"kind": "new", "to": ["not an address"]}, "not an email address"),
    ({"kind": "new", "to": ["a@b.test, c@d.test"]}, "its own list item"),
    ({"kind": "new", "attachments": ["report.pdf"]}, "full path"),
    ({"kind": "reply", "message": {"folder": "Inbox"}}, "sender or the subject"),
    ({"kind": "reply", "message": {"folder": "Inbox", "subject": "x", "which": "all"}}, "which is one of"),
    ({"kind": "reply", "message": {"folder": "Inbox", "subject": "x", "id": 4}}, "unknown keys"),
    ({"kind": "forward", "message": {"folder": "Inbox", "subject": "x"}}, "forward needs"),
    ({"kind": "new", "message": {"folder": "Inbox", "subject": "x"}}, "answers no message"),
    ({"kind": "reply", "message": {"folder": "Inbox", "subject": "x", "received": "14/10/2026"}}, "YYYY-MM-DD"),
])
def test_compose_refuses_bad_arguments(env, args, frag):
    rep = env["run"]("thunderbird.compose", args)
    assert not rep["ok"] and rep["error"]["code"] == "bad_argument" and frag in rep["error"]["message"]
    assert rep["effect"] == "none" and env["bridge"].calls == []


def test_bridge_errors_keep_their_codes_and_effects(env):
    env["bridge"].fail["compose"] = ("ambiguous", "2 messages in Inbox match")
    rep = env["run"]("thunderbird.compose", {"kind": "reply", "message": {"folder": "Inbox", "from": "Dana"}})
    assert rep["error"]["code"] == "ambiguous" and rep["effect"] == "none"
    env["bridge"].fail["compose"] = ("app_error", "the window closed")
    rep = env["run"]("thunderbird.compose", {"kind": "reply", "message": {"folder": "Inbox", "from": "Dana"}})
    assert rep["error"]["code"] == "app_error" and rep["effect"] == "unknown"
    env["bridge"].fail["compose"] = ("weird_code", "?")
    rep = env["run"]("thunderbird.compose", {"kind": "reply", "message": {"folder": "Inbox", "from": "Dana"}})
    assert rep["error"]["code"] == "app_error"


def test_edit_draft_needs_a_change_or_a_finish(env):
    rep = env["run"]("thunderbird.edit_draft", {"subject": "Re: Request"})
    assert rep["error"]["code"] == "bad_argument"
    env["bridge"].answers["edit_draft"] = {"action": "sent", "attachments": 1}
    path = env["tmp"] / "x.pdf"
    path.write_bytes(b"%PDF")
    rep = env["run"]("thunderbird.edit_draft", {"subject": "Re: Request", "attachments": [str(path)], "then": "send"})
    assert rep["ok"] and rep["receipt"]["summary"] == "Updated the message and sent it."
    assert rep["receipt"]["changed"] == ["attachments"]



def test_edit_draft_takes_out_and_replaces_what_it_added(env):
    """A change of mind is undone with the same tool: a recipient, a piece of text and an attachment come out."""
    env["bridge"].answers["edit_draft"] = {"action": "opened", "attachments": 0, "removed_attachments": 1,
                                           "text_matches": 1}
    rep = env["run"]("thunderbird.edit_draft", {
        "subject": "Reminder of Payment", "remove_recipients": ["victor@someuniversity.edu", "Stella"],
        "replace_text": {"find": "Regards,", "replace": "A late fee of $150 applies.\n\nRegards,"},
        "remove_attachments": ["X-receipt.pdf"]})
    assert rep["ok"], rep
    op, args = env["bridge"].calls[-1]
    assert op == "edit_draft"
    assert args["remove_recipients"] == ["victor@someuniversity.edu", "Stella"]
    assert args["replace_text"] == {"find": "Regards,", "replace": "A late fee of $150 applies.\n\nRegards,"}
    assert args["remove_attachments"] == ["X-receipt.pdf"] and args["then"] == "keep_open"
    r = rep["receipt"]
    assert r["changed"] == ["remove_recipients", "remove_attachments", "replace_text"]
    assert r["summary"] == "Updated the message." and "late fee" not in json.dumps(r)
    # an empty replacement removes the text; find alone is enough
    rep = env["run"]("thunderbird.edit_draft", {"subject": "Reminder", "replace_text": {"find": "Fee: $150"}})
    assert rep["ok"] and env["bridge"].calls[-1][1]["replace_text"] == {"find": "Fee: $150", "replace": ""}


@pytest.mark.parametrize("args,frag", [
    ({"replace_text": "Regards"}, "replace_text is {find, replace}"),
    ({"replace_text": {"find": "  "}}, "find must not be empty"),
    ({"replace_text": {"find": "a", "with": "b"}}, "replace_text is {find, replace}"),
    ({"remove_recipients": [3]}, "remove_recipients is a list"),
    ({"remove_attachments": ["a"] * 11}, "more than 10"),
    ({"add_to": ["fox@uni.test"], "remove_recipients": ["FOX@uni.test"]}, "both added and removed"),
])
def test_edit_draft_refuses_bad_changes(env, args, frag):
    rep = env["run"]("thunderbird.edit_draft", dict({"subject": "Reminder"}, **args))
    assert not rep["ok"] and frag in rep["error"]["message"], rep["error"]
    assert not [c for c in env["bridge"].calls if c[0] == "edit_draft"]


def test_edit_draft_not_found_changes_nothing(env):
    env["bridge"].fail["edit_draft"] = ("not_found", "the message has no recipient victor@someuniversity.edu")
    rep = env["run"]("thunderbird.edit_draft", {"subject": "Reminder", "remove_recipients": ["victor@someuniversity.edu"]})
    assert rep["error"]["code"] == "not_found" and rep["effect"] == "none"


# == show, update, folders
def test_show_with_an_attachment(env):
    rep = env["run"]("thunderbird.show", {"folder": "Bills", "attachment": "invoice.pdf"})
    assert rep["error"]["code"] == "bad_argument" and "name the message" in rep["error"]["message"]
    env["bridge"].answers["show"] = {"shown": "attachment"}
    rep = env["run"]("thunderbird.show", {"folder": "Bills", "message": {"subject": "AWS"}, "attachment": "invoice"})
    assert rep["ok"] and rep["receipt"]["summary"] == "Opened the attachment in a tab."
    op, args = env["bridge"].calls[-1]
    assert args == {"folder": "Bills", "how": "list", "message": {"subject": "AWS", "which": "only"},
                    "attachment": "invoice"}


def test_show_and_open_messages_come_to_the_front(env):
    """GNOME does not let Thunderbird raise itself, so the op asks the window manager, as a person clicks the window."""
    desk = env["desktop"]
    rep = env["run"]("thunderbird.show", {"folder": "Bills"})
    assert rep["ok"] and desk.raised() == ["0x00800039"] and desk.active == 0x00800039
    rep = env["run"]("thunderbird.show", {"folder": "Bills"})
    assert desk.raised() == ["0x00800039"]                    # already in front: nothing to do
    desk.windows.append((0x008000fd, "Msgcompose.thunderbird", "Write: Re: Request - Thunderbird"))
    desk.active = 0x02e00098
    env["bridge"].answers["compose"] = {"action": "opened", "subject": "Re: Request", "attachments": 0}
    rep = env["run"]("thunderbird.compose", {"kind": "reply", "message": {"folder": "Inbox", "subject": "Request"}})
    assert rep["ok"] and desk.raised()[-1] == "0x008000fd"
    env["bridge"].answers["compose"] = {"action": "sent", "attachments": 0}
    n = len(desk.raised())
    rep = env["run"]("thunderbird.compose", {"kind": "reply", "message": {"folder": "Inbox", "subject": "Request"},
                                             "then": "send"})
    assert rep["ok"] and len(desk.raised()) == n                # a sent message leaves no window to show
    desk.windows = []
    rep = env["run"]("thunderbird.show", {"folder": "Bills"})
    assert rep["ok"] and rep["receipt"]["summary"] == "Showing the folder."   # no window list: still done

def test_show_raises_the_main_window_not_a_message_window(env):
    """Measured on cuw: a message opened in its own window has the main window's WM_CLASS; show must still bring
 the main window forward (it reported "2 matching windows" and left it behind)."""
    desk = env["desktop"]
    desk.windows.append((0x02e000af, "Mail.thunderbird", "Re: Larkspur Gresham clinic - Mozilla Thunderbird"))
    desk.active = 0x02e000af
    rep = env["run"]("thunderbird.show", {"folder": "Inbox"})
    assert rep["ok"] and desk.raised() == ["0x00800039"] and desk.active == 0x00800039


def test_only_showing_ops_raise_a_window(env):
    """a mail change made in the background never covers the app the user is pointing at; only show and
 a message window left open come to the front."""
    desk = env["desktop"]
    env["bridge"].answers["update_messages"] = {"count": 1}
    env["bridge"].answers["set_identity"] = {"changed": ["signature"]}
    env["bridge"].answers["edit_draft"] = {"action": "sent", "attachments": 0}
    for op, args in (
            ("thunderbird.update_messages", {"messages": {"folder": "Inbox", "subject": "Request"}, "star": True}),
            ("thunderbird.create_folder", {"name": "Expo"}),
            ("thunderbird.create_filter", {"name": "f", "actions": [{"action": "star"}], "match": "every_message"}),
            ("thunderbird.set_identity", {"signature": "Alex"}),
            ("thunderbird.edit_draft", {"subject": "Request", "add_text": "Thanks", "then": "send"})):
        rep = env["run"](op, args)
        assert rep["ok"], (op, rep)
    assert desk.raised() == [] and desk.active == 0x02e00098


def test_update_messages_wording_and_conflicts(env):
    env["bridge"].answers["update_messages"] = {"count": 3}
    rep = env["run"]("thunderbird.update_messages", {"messages": {"folder": "Inbox", "from": "Dana", "which": "all"},
                                                     "star": True, "move_to": "Inbox/Suppliers"})
    assert rep["receipt"]["summary"] == "Starred and moved the messages."
    assert "count" not in rep["receipt"] and rep["detail"]["count"] == 3   # no counting channel
    env["bridge"].answers["update_messages"] = {"count": 1}
    rep = env["run"]("thunderbird.update_messages", {"messages": {"folder": "Inbox", "subject": "Request"},
                                                     "read": True})
    assert rep["receipt"]["summary"] == "Marked read the message."
    rep = env["run"]("thunderbird.update_messages", {"messages": {"folder": "Inbox", "which": "all"},
                                                     "move_to": "Trash", "delete": True})
    assert rep["error"]["code"] == "bad_argument"
    rep = env["run"]("thunderbird.update_messages", {"messages": {"folder": "Inbox", "which": "all"}})
    assert "say what to do" in rep["error"]["message"]


def test_a_move_waits_until_the_server_shows_it(env, monkeypatch):
    """Thunderbird queues IMAP moves and plays them back when a folder is next updated: the op asks the bridge to
 update the folders until the server's mailbox shows the move, then reports it under detail.server."""
    s, bundle = _seed_bundle(env["tmp"])
    seed.apply_bundle(bundle, str(env["home"]), str(env["mail_root"]), 1199, 2599, host="127.0.0.1")
    root = str(env["mail_root"] / "Maildir")
    mid = seed.message_ids(s)["req"]
    env["bridge"].answers["update_messages"] = {
        "count": 1, "message_ids": [mid.strip("<>")],
        "source": {"display": "alex/Inbox", "path": "/INBOX", "imap": True},
        "dest": {"display": "alex/Bills", "path": "/Bills", "imap": True}}
    syncs = []

    def sync(args):
        syncs.append(args)
        if len(syncs) == 2:     # the playback happens on the second update
            m = maildir.read_folder(root, "INBOX", with_raw=True)[0]
            os.remove(os.path.join(root, m["file"]))
            maildir.deliver(root, m["raw"], "Bills", recent=False)
        return []
    env["bridge"].answers["sync_folders"] = sync
    rep = env["run"]("thunderbird.update_messages", {"messages": {"folder": "Inbox", "subject": "Request"},
                                                     "move_to": "Bills"})
    assert rep["ok"] and rep["detail"]["server"]["in_sync"] and len(syncs) == 2
    assert syncs[0] == {"folders": ["alex/Inbox", "alex/Bills"]}
    assert list(maildir.message_ids(root, "Bills")) == [mid] and maildir.message_ids(root, "INBOX") == {}
    env["bridge"].answers["sync_folders"] = []
    monkeypatch.setattr(tb, "SERVER_WAIT_S", 0.5)
    env["bridge"].answers["update_messages"]["dest"] = {"display": "alex/Trash", "path": "/Trash", "imap": True}
    rep = env["run"]("thunderbird.update_messages", {"messages": {"folder": "Bills", "subject": "Request"},
                                                     "delete": True})
    assert rep["ok"] and rep["detail"]["server"]["in_sync"] is False   # reported, never a failure


def test_create_folder_defaults_to_the_main_account(env):
    rep = env["run"]("thunderbird.create_folder", {"name": "Expo"})
    assert rep["ok"] and rep["receipt"]["summary"] == "Created the folder Expo under alex.morgan@harborline.test."
    assert env["bridge"].calls[-1] == ("create_folder", {"parent": "alex.morgan@harborline.test", "name": "Expo"})
    rep = env["run"]("thunderbird.create_folder", {"name": "a/b"})
    assert rep["error"]["code"] == "bad_argument"


@pytest.mark.parametrize("args, frag", [
    ({"name": "f", "actions": [{"action": "forward", "value": "nobody"}], "match": "every_message"}, "email address"),
    ({"name": "f", "actions": [{"action": "star"}], "match": "every_message",
      "conditions": [{"field": "subject", "op": "contains", "value": "x"}]}, "takes no conditions"),
    ({"name": "f", "actions": [{"action": "star"}]}, "at least one condition"),
    ({"name": "f", "actions": [{"action": "star", "value": "x"}], "match": "every_message"}, "takes no value"),
    ({"name": "f", "actions": [{"action": "move_to_folder"}], "match": "every_message"}, "needs a value"),
    ({"name": "f", "actions": [{"action": "set_priority", "value": "urgent"}], "match": "every_message"}, "highest"),
    ({"name": "f", "actions": [{"action": "star"}], "match": "every_message", "when": ["new_mail"],
      "run_now_on": "Inbox"}, "manual"),
    ({"name": "f", "actions": [{"action": "star"}], "conditions": [{"field": "date", "op": "is", "value": "x"}]},
     "field is one of"),
])
def test_create_filter_refuses_bad_filters(env, args, frag):
    rep = env["run"]("thunderbird.create_filter", args)
    assert rep["error"]["code"] == "bad_argument" and frag in rep["error"]["message"], rep["error"]


def test_create_filter_passes_a_clean_filter(env):
    rep = env["run"]("thunderbird.create_filter", {
        "name": "Larkfield", "conditions": [{"field": "from", "op": "ends_with", "value": " @larkfield.test "}],
        "actions": [{"action": "move_to_folder", "value": "Inbox/Suppliers"}, {"action": "set_priority",
                                                                               "value": "High"}],
        "run_now_on": "Inbox"})
    assert rep["ok"] and rep["receipt"]["summary"] == "Created the filter Larkfield and ran it on Inbox."
    args = env["bridge"].calls[-1][1]
    assert args["conditions"][0]["value"] == "@larkfield.test" and args["actions"][1]["value"] == "high"


def test_set_identity(env):
    env["bridge"].answers["set_identity"] = {"changed": ["signature", "reply_position"]}
    rep = env["run"]("thunderbird.set_identity", {"signature": "Alex\nHarborline", "reply_position": "below"})
    assert rep["receipt"]["summary"] == "Updated the signature and reply position."
    assert env["bridge"].calls[-1][1] == {"signature": "Alex\nHarborline", "signature_html": False,
                                          "reply_position": "below"}
    for bad in ({}, {"email": "x"}, {"signature_html": True}, {"reply_position": "left"}):
        assert env["run"]("thunderbird.set_identity", bad)["error"]["code"] == "bad_argument"


def test_save_attachments_needs_a_full_folder_path(env):
    rep = env["run"]("thunderbird.save_attachments", {"message": {"folder": "Bills", "subject": "AWS"},
                                                      "to_folder": "Documents"})
    assert rep["error"]["code"] == "bad_argument"
    rep = env["run"]("thunderbird.save_attachments", {"message": {"folder": "Bills", "subject": "AWS"},
                                                      "to_folder": "/home/user/x", "save_as": "a/b.pdf"})
    assert rep["error"]["code"] == "bad_argument"


def test_save_attachments_receipt_does_not_count(env):
    """without names, a count would say how many attachments the message has."""
    env["bridge"].answers["save_attachments"] = {"count": 3}
    rep = env["run"]("thunderbird.save_attachments", {"message": {"folder": "Bills", "subject": "AWS"},
                                                      "to_folder": "/home/user/Documents"})
    assert rep["ok"] and rep["receipt"]["summary"] == "Saved the attachments to /home/user/Documents."
    assert "count" not in rep["receipt"] and rep["detail"]["count"] == 3
    assert "3" not in rep["receipt"]["summary"]


def test_ambiguity_errors_do_not_count():
    """The class of an ambiguity error names the clash, never how many matched."""
    import re
    root = pathlib.Path(__file__).resolve().parents[1] / "src"
    js = (root / "vm/mail/addon/api/implementation.js").read_text()
    py = (root / "vm/app_ops/thunderbird.py").read_text()
    assert not re.search(r'"ambiguous",\s*hits\.length', js)
    assert not re.search(r'"ambiguous",\s*"%d', py)


# == harness ops
def test_locate_resolves_a_message_then_asks_for_its_row(env):
    env["bridge"].answers["find_messages"] = {"messages": [{"message_id": "abc@x.test"}]}
    env["bridge"].answers["locate"] = {"rect": [300, 140, 590, 186], "visible": True}
    rep = env["run"]("thunderbird.locate", {"anchor": {"message": {"folder": "Inbox", "from": "Marit"}}})
    assert rep["ok"] and rep["receipt"]["rect"] == [300, 140, 590, 186] and rep["receipt"]["visible"]
    assert env["bridge"].calls[-1] == ("locate", {"anchor": {"folder": "Inbox", "message_id": "abc@x.test"}})
    env["bridge"].answers["find_messages"] = {"messages": [{"message_id": "a"}, {"message_id": "b"}]}
    rep = env["run"]("thunderbird.locate", {"anchor": {"message": {"folder": "Inbox", "which": "newest"}}})
    assert rep["error"]["code"] == "ambiguous"


def test_locate_the_message_count_for_the_user_mask(env):
    """request: the list header's count ("7 Messages") changes when an email pop-up arrives."""
    env["bridge"].answers["locate"] = {"rect": [338, 73, 425, 90], "visible": True}
    rep = env["run"]("thunderbird.locate", {"anchor": {"message_count": True}})
    assert rep["ok"] and rep["receipt"]["rect"] == [338, 73, 425, 90]
    assert env["bridge"].calls[-1] == ("locate", {"anchor": {"message_count": True}})
    env["bridge"].answers["locate"] = {"rect": None, "visible": False, "reason": "no_count_shown"}
    rep = env["run"]("thunderbird.locate", {"anchor": {"message_count": True}})
    assert rep["ok"] and not rep["receipt"]["visible"] and rep["receipt"]["reason"] == "no_count_shown"
    rep = env["run"]("thunderbird.locate", {"anchor": {"bogus": True}})
    assert rep["error"]["code"] == "bad_argument" and "message_count" in rep["error"]["message"]


def test_deliver_a_popup_message_from_the_seed(env):
    s, bundle = _seed_bundle(env["tmp"])
    seed.apply_bundle(bundle, str(env["home"]), str(env["mail_root"]), 1199, 2599, host="127.0.0.1")
    rep = env["run"]("thunderbird.deliver", {"popup": "followup", "wait_s": 1})
    assert rep["ok"], rep
    r = rep["receipt"]
    assert r["client_seen"] and r["popup"] == "followup" and "seen_at" in r
    assert r["message_id"] == seed.message_ids(s, str(env["tmp"]))["later:followup"]
    inbox = maildir.read_folder(str(env["mail_root"] / "Maildir"), "INBOX", with_raw=True)
    new = [m for m in inbox if m["recent"]]
    assert len(new) == 1 and SECRET_BODY.encode() in new[0]["raw"] and b"note.txt" in new[0]["raw"]
    assert b"To: Alex Morgan <alex.morgan@harborline.test>" not in new[0]["raw"]  # no To given: the account's address
    assert b"alex.morgan@harborline.test" in new[0]["raw"]
    assert [c[0] for c in env["bridge"].calls] == ["refresh", "has_message"]
    log = [json.loads(x) for x in (env["mail_root"] / seed.DELIVERED_FILE).read_text().splitlines()]
    assert log[0]["popup"] == "followup" and log[0]["client_seen"]
    rep = env["run"]("thunderbird.deliver", {"popup": "nope"})
    assert rep["error"]["code"] == "not_found" and "followup" in rep["error"]["message"]
    rep = env["run"]("thunderbird.deliver", {})
    assert rep["error"]["code"] == "bad_argument"


def test_deliver_reports_a_client_that_never_shows_it(env):
    s, bundle = _seed_bundle(env["tmp"])
    seed.apply_bundle(bundle, str(env["home"]), str(env["mail_root"]), 1199, 2599, host="127.0.0.1")
    env["bridge"].answers["has_message"] = {"found": False}
    rep = env["run"]("thunderbird.deliver", {"popup": "followup", "wait_s": 0.6})
    assert rep["ok"] and not rep["receipt"]["client_seen"]
    assert rep["receipt"]["summary"] == "Delivered, not yet shown in Thunderbird."


def test_snapshot_reads_server_spool_disk_and_client(env):
    s, bundle = _seed_bundle(env["tmp"])
    seed.apply_bundle(bundle, str(env["home"]), str(env["mail_root"]), 1199, 2599, host="127.0.0.1")
    spool = env["mail_root"] / "smtp"
    (spool / "log.jsonl").write_text(json.dumps({"id": "000001", "rcpt_to": ["marit@solberg.test"],
                                                 "summary": {"subject": "Re: Request"}}) + "\n")
    env["bridge"].answers["state"] = {"accounts": [], "tags": []}
    rep = env["run"]("thunderbird.snapshot", {})
    assert rep["ok"]
    r = rep["receipt"]
    assert set(r["server"]) >= {"INBOX", "Bills", "Sent", "Drafts", "Trash"}
    assert r["server"]["INBOX"][0]["subject"] == "Request" and r["sent"][0]["rcpt_to"] == ["marit@solberg.test"]
    assert r["client"]["available"] and "compose_windows" in r["client"]
    assert r["seed"]["report"]["messages"]["req"]["message_id"] == seed.message_ids(s)["req"]
    assert r["seed"]["messages"] == [dict(r["seed"]["report"]["messages"]["req"], id="req")]
    assert abs(r["clock"]["vm_epoch"] - time.time()) < 60 and r["clock"]["vm_iso"]
    assert r["seed"]["later"] == ["followup"]
    assert "mail.identity.id1.useremail" in r["disk"]["identity_prefs"]
    env["bridge"].fail["state"] = ("unavailable", "Thunderbird is not running")
    rep = env["run"]("thunderbird.snapshot", {})
    assert rep["ok"] and rep["receipt"]["client"] == {"available": False, "error": "Thunderbird is not running"}


def test_load_seed_refuses_while_thunderbird_runs(env, monkeypatch):
    s, bundle = _seed_bundle(env["tmp"])
    monkeypatch.setattr(tb, "_thunderbird_running", lambda: True)
    rep = env["run"]("thunderbird.load_seed", {"bundle": bundle})
    assert rep["error"]["code"] == "unavailable"
    rep = env["run"]("thunderbird.load_seed", {})
    assert rep["error"]["code"] == "bad_argument"


def test_install_bridge_into_an_existing_profile(env, monkeypatch):
    monkeypatch.setattr(tb, "_thunderbird_running", lambda: False)
    prof = env["home"] / ".thunderbird" / "abc.default-release"
    prof.mkdir(parents=True)
    (prof / "prefs.js").write_text('user_pref("mail.identity.id1.htmlSigText", "Anonym");\n'
                                   'user_pref("extensions.autoDisableScopes", 15);\n')
    (env["home"] / ".thunderbird" / "profiles.ini").write_text(
        "[Profile0]\nName=default-release\nIsRelative=1\nPath=abc.default-release\nDefault=1\n")
    rep = env["run"]("thunderbird.install_bridge", {})
    assert rep["ok"] and rep["receipt"]["profile"] == str(prof)
    assert (prof / "extensions" / "cuw-bridge@cuw.test.xpi").is_file()
    text = (prof / "prefs.js").read_text()
    assert 'user_pref("extensions.autoDisableScopes", 0);' in text and "Anonym" in text
    assert text.count("autoDisableScopes") == 1


def test_every_agent_op_is_registered_with_the_tool_arguments(env):
    names = {n for n in core.DEFAULT.ops if n.startswith("thunderbird.")}
    agent = {"thunderbird.%s" % v for v in ("compose", "edit_draft", "show", "update_messages", "save_attachments",
                                             "create_folder", "create_filter", "set_identity", "properties")}
    harness = {"thunderbird.%s" % v for v in ("locate", "snapshot", "deliver", "load_seed", "wait_ready", "status",
                                               "discard_compose", "install_bridge")}
    assert names == agent | harness
    for n in agent:
        assert not core.DEFAULT.ops[n].internal
    for n in harness:
        assert core.DEFAULT.ops[n].internal
