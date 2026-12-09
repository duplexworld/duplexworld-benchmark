# tests of src/vm/notify.py: delivery plans per via, and the VM script run against fakes
"""The host side (what the harness runs for each pop-up) and the VM script itself, run as a process with a fake
``gdbus`` on PATH and a fake dispatcher package (no D-Bus session, no Thunderbird, no VM)."""

import json
import os
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

from computeruseworld.vm import notify
from computeruseworld.scenario.scenario_files import scenario_file

SCRIPT = Path(notify.__file__).resolve()


def _doc(world_root, sid):
    return yaml.safe_load(scenario_file(world_root, sid).read_text(encoding="utf-8"))


# == host side
def test_notification_plan_shows_a_persistent_banner_and_closes_it_later():
    cfg = notify.NotifyConfig(persist_s=25.0)
    p = notify.delivery_plan({"id": "x", "via": "notification", "title": "Ruth Calloway (bookkeeper)",
                              "body": "Hi! Dollars, please."}, cfg)
    argv = p["show"]["argv"]
    assert argv[:3] == ["/usr/bin/python3", "/home/user/.cuw/notify.py", "show"]
    assert argv[argv.index("--title") + 1] == "Ruth Calloway (bookkeeper)"
    assert argv[argv.index("--urgency") + 1] == "2" and argv[argv.index("--expire-ms") + 1] == "0"
    assert argv[argv.index("--bus") + 1] == "unix:path=/run/user/1000/bus"
    assert p["close"]["after_s"] == 25.0 and "{id}" in p["close"]["argv_template"]
    assert p["prime"] is None


def test_email_plan_runs_the_thunderbird_deliver_op():
    p = notify.delivery_plan({"id": "victor_returned", "via": "email", "title": "t", "body": "b"})
    argv = p["show"]["argv"]
    assert argv[2] == "email" and argv[argv.index("--popup") + 1] == "victor_returned"
    assert argv[argv.index("--alert-wait-s") + 1] == "3.0" and "--bus" in argv
    # Thunderbird's own banner for the message is retired after persist_s when show printed an alert_id: GNOME
    # refuses to close another program's notification by id (measured on cuw), so the step is a nudge
    assert p["close"]["id_key"] == "alert_id" and p["close"]["argv_template"][2] == "nudge"
    assert p["close"]["after_s"] == 25.0 and "seen_at" in p["ack"]
    off = notify.delivery_plan({"id": "v", "via": "email"}, notify.NotifyConfig(email_alert_wait_s=0))
    assert off["close"] is None


def test_app_plan_is_an_infobar_on_office_documents_and_a_toast_elsewhere():
    office = notify.delivery_plan({"id": "a", "via": "app", "app": "calc", "title": "T", "body": "B"},
                                  doc="BoomerangSales.xlsx")
    assert office["prime"]["argv"][2] == "prime"
    show = office["show"]["argv"]
    assert show[show.index("--backend") + 1] == "infobar" and show[show.index("--doc") + 1] == "BoomerangSales.xlsx"
    other = notify.delivery_plan({"id": "b", "via": "app", "app": "vscode", "title": "T", "body": "B"})
    assert other["show"]["argv"][2] == "toast" and "--app-id" in other["show"]["argv"]
    with pytest.raises(ValueError):
        notify.delivery_plan({"id": "c", "via": "fax"})






@pytest.mark.parametrize("title, body, style", [
    ("Calendar", "Tomorrow 10:00: re-export", "calendar"),
    ("Reminder: standup", "x", "calendar"),
    ("Tomas (Marrowind)", "Watched the draft again.", "message"),
    ("Spinifex Flight Works", "Reminder: prices go up", "calendar"),
])
def test_banner_style(title, body, style):
    assert notify.style_for(title, body) == style


# == the VM script against fakes
def _fake_gdbus(tmp_path):
    log = tmp_path / "gdbus.log"
    exe = tmp_path / "bin" / "gdbus"
    exe.parent.mkdir()
    exe.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        printf '%s\\n' "$*" >> {log}
        case "$*" in
          *Notifications.Notify*) echo "(uint32 7,)" ;;
          *CloseNotification*) echo "()" ;;
          *GetServerInformation*) echo "('gnome-shell', 'GNOME', '42.9', '1.2')" ;;
          *GetCapabilities*) echo "(['actions', 'body', 'persistence'],)" ;;
        esac
        """))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe.parent, log


def _run(args, tmp_path, path_dir=None):
    env = dict(os.environ)
    if path_dir is not None:
        env["PATH"] = f"{path_dir}{os.pathsep}{env.get('PATH', '')}"
    p = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=30)
    lines = [ln for ln in p.stdout.strip().splitlines() if ln.startswith("{")]
    return p.returncode, json.loads(lines[-1])


def test_show_close_check_through_gdbus(tmp_path):
    bindir, log = _fake_gdbus(tmp_path)
    rc, out = _run(["show", "--title", "Ruth's note", "--body", "Dollars, with cents?", "--bus", "unix:path=/x"],
                   tmp_path, bindir)
    assert rc == 0 and out["ok"] and out["id"] == 7 and out["style"] == "message" and out["app"] == "Chat"
    assert out["icon"] == "internet-chat" and out["version"] == "cuw-notify-1"
    called = log.read_text()
    assert "'Ruth\\'s note'" in called  # GVariant-quoted, the apostrophe escaped
    assert "{'urgency': <byte 2>}" in called
    rc, out = _run(["close", "--id", "7"], tmp_path, bindir)
    assert rc == 0 and out["ok"]
    rc, out = _run(["check"], tmp_path, bindir)
    assert rc == 0 and out["persistence"] is True


def test_show_fails_cleanly_without_a_notification_server(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "gdbus"
    exe.write_text("#!/bin/sh\necho 'Error: GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown' >&2\nexit 1\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    rc, out = _run(["show", "--title", "A", "--body", "B"], tmp_path, bindir)
    assert rc == 1 and out["ok"] is False and "ServiceUnknown" in out["error"]


def _fake_ops(tmp_path, reply):
    pkg = tmp_path / "ops" / "cuw_app_ops"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "core.py").write_text(textwrap.dedent(f"""\
        import json
        REQUESTS = []
        def run(req):
            r = json.loads(req)
            with open({str(tmp_path / 'ops.log')!r}, 'a') as f:
                f.write(json.dumps(r) + '\\n')
            reply = {reply!r}
            if r['op'] not in reply:
                return json.dumps({{'ok': False, 'status': 'failed', 'receipt': None, 'effect': 'none',
                                    'error': {{'code': 'unknown_op', 'message': 'no op ' + r['op']}}}})
            return json.dumps(reply[r['op']])
        """))
    return tmp_path / "ops"


def test_email_runs_thunderbird_deliver_through_the_dispatcher(tmp_path):
    rep = {"thunderbird.deliver": {"ok": True, "status": "completed", "effect": "applied",
                                   "receipt": {"summary": "Delivered to Inbox.", "message_id": "<v@x.test>",
                                               "seen_at": 12.5, "client_seen": True, "seen_after_ms": 260},
                                   "detail": {"folder": "Inbox"}}}
    root = _fake_ops(tmp_path, rep)
    rc, out = _run(["email", "--popup", "victor_returned", "--wait-s", "8", "--ops-root", str(root)], tmp_path)
    assert rc == 0 and out["ok"] and out["message_id"] == "<v@x.test>" and out["seen_at"] == 12.5
    assert out["folder"] == "Inbox" and out["backend"] == "dispatcher"
    req = json.loads((tmp_path / "ops.log").read_text().splitlines()[0])
    assert req["op"] == "thunderbird.deliver" and req["args"] == {"popup": "victor_returned", "wait_s": 8.0}


def test_toast_without_an_app_op_fails_unavailable_and_names_it(tmp_path):
    root = _fake_ops(tmp_path, {})
    rc, out = _run(["toast", "--app-id", "vscode", "--title", "T", "--body", "B", "--ops-root", str(root)], tmp_path)
    assert rc == 1 and out["ok"] is False and out["error"]["code"] == "unknown_op"


def test_email_needs_a_popup(tmp_path):
    rc, out = _run(["email"], tmp_path)
    assert rc == 1 and "--popup" in out["error"]


def test_the_vm_script_is_stdlib_only():
    import ast

    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    mods = {n.names[0].name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= {"argparse", "json", "os", "re", "subprocess", "sys", "threading", "time", "uno", "cuw_app_ops"}


# == Thunderbird's own new-mail banner (AlertWatch), from dbus-monitor's output as measured on cuw
MONITOR = """\
method call time=1792448897.05 sender=:1.130 -> destination=:1.49 serial=57 path=/org/freedesktop/Notifications; interface=org.freedesktop.Notifications; member=Notify
   string "Thunderbird"
   uint32 0
method return time=1792448897.06 sender=org.freedesktop.DBus -> destination=:1.49 serial=94 reply_serial=141
   uint32 2536
method call time=1792448897.06 sender=:1.49 -> destination=:1.40 serial=142 path=/org/freedesktop/Notifications; interface=org.freedesktop.Notifications; member=Notify
   string "Thunderbird"
   uint32 0
method return time=1792448897.07 sender=:1.40 -> destination=:1.49 serial=1281 reply_serial=142
   uint32 11
method return time=1792448897.07 sender=:1.49 -> destination=:1.130 serial=143 reply_serial=57
   uint32 11
"""


def test_alert_watch_reads_the_id_gnome_gave_thunderbirds_banner():
    w = notify.AlertWatch(None, start=False)
    for line in MONITOR.splitlines(True):
        w.feed(line)
    assert w.alerts[0] == (11, "Thunderbird") and w.wait(0) == (11, "Thunderbird")
    ours = notify.AlertWatch(None, start=False)  # our own banners (Chat, Calendar) are never taken for an alert
    for line in MONITOR.replace('"Thunderbird"', '"Chat"').splitlines(True):
        ours.feed(line)
    assert ours.alerts == [] and ours.wait(0) is None


def test_email_prints_the_alert_id_caught_during_delivery(tmp_path):
    rep = {"thunderbird.deliver": {"ok": True, "status": "completed", "effect": "applied",
                                   "receipt": {"summary": "Delivered.", "message_id": "<j@x.test>", "seen_at": 3.0}}}
    root = _fake_ops(tmp_path, rep)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    mon = bindir / "dbus-monitor"
    (tmp_path / "monitor.txt").write_text(MONITOR)
    mon.write_text(f"#!/bin/sh\ncat {tmp_path / 'monitor.txt'}\nsleep 5\n")
    mon.chmod(mon.stat().st_mode | stat.S_IEXEC)
    rc, out = _run(["email", "--popup", "jonah_suite_fix", "--alert-wait-s", "3", "--ops-root", str(root)],
                   tmp_path, bindir)
    assert rc == 0 and out["ok"] and out["alert_id"] == 11 and out["alert_app"] == "Thunderbird"
    assert out["ms"] < 2500  # it returns as soon as the alert is seen, not after the whole wait
    (tmp_path / "monitor.txt").write_text("")  # no alert came: null, after the wait
    rc, out = _run(["email", "--popup", "jonah_suite_fix", "--alert-wait-s", "0.5", "--ops-root", str(root)],
                   tmp_path, bindir)
    assert rc == 0 and out["ok"] and out["alert_id"] is None
    rc, out = _run(["email", "--popup", "jonah_suite_fix", "--ops-root", str(root)], tmp_path, bindir)
    assert "alert_id" not in out  # the watch is off by default on the command line


def test_nudge_moves_the_pointer_one_pixel_and_back(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "xdotool.log"
    exe = bindir / "xdotool"
    exe.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {log}\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    rc, out = _run(["nudge", "--display", ":0"], tmp_path, bindir)
    assert rc == 0 and out["ok"] and out["backend"] == "xdotool"
    assert log.read_text().split() == ["mousemove_relative", "1", "0", "mousemove_relative", "--", "-1", "0"]
