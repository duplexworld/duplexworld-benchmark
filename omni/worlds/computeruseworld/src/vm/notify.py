#!/usr/bin/env python3
# ComputerUseWorld pop-ups in the VM: desktop banners, LibreOffice infobars, new emails, app toasts
"""notify.py: how a ComputerUseWorld pop-up appears on the VM's screen. Generalized from SheetsWorld's
``worlds/sheetsworld/src/vm/notify.py`` (the B3 notification apparatus), whose gdbus and infobar code it keeps.

In plain words: a pop-up is a colleague's message or a reminder that shows up while the assistant works. This script
makes one appear, the way the scenario says: a desktop banner (GNOME's notification), a new email arriving in
Thunderbird, or the app's own message bar. The harness runs it inside the VM; it prints one JSON line.

The scenario's ``via`` and what runs:

================== =====================================================================================
``notification`` ``show`` (gdbus Notify on the session bus, a persistent critical banner), later ``close``
``email`` ``email --popup ID``: ``thunderbird.deliver {popup}`` through the dispatcher (the mail
 seed's ``deliver_later`` message arrives in its folder and the op waits until Thunderbird lists it)
``app`` LibreOffice (Calc, Writer, Impress): ``show --backend infobar --doc NAME`` on that document,
 primed with a neutral bar at setup so the layout never moves; any other app: ``toast --app-id APP``,
 the app's own ``<app>.toast {title, body}`` op (none is registered yet: it fails ``unavailable``)
================== =====================================================================================

VM commands (Ubuntu 22.04 ``/usr/bin/python3``, stdlib only; exit 0 iff ok; one ASCII JSON line out)::

 python3 notify.py show --title T --body B [--urgency 2] [--app A] [--icon I] [--expire-ms 0] [--replace-id 0]
 python3 notify.py close --id N
 python3 notify.py check # GetServerInformation + GetCapabilities
 python3 notify.py prime --backend infobar --doc NAME # neutral infobar at setup
 python3 notify.py show --backend infobar --doc NAME --title T --body B
 python3 notify.py close --backend infobar --doc NAME [--remove]
 python3 notify.py email --popup ID [--wait-s 10] [--alert-wait-s 3] [--ops-root /home/user/.cuw]
 python3 notify.py toast --app-id APP --title T --body B [--ops-root /home/user/.cuw]
 python3 notify.py nudge # retire a shown non-critical banner (1 px move)

Options: --bus ADDR (default $DBUS_SESSION_BUS_ADDRESS, else unix:path=/run/user/<uid>/bus), --display D (default
$DISPLAY, else:0), --port 2002 (UNO). ``--doc`` is the document's file name as its window title shows it
(``BoomerangSales.xlsx``); empty means the document in front.

The look of a banner (SheetsWorld review): GNOME draws a critical notification that names no icon with a
red error sign, so every banner names one. A calendar reminder (title Calendar or Reminder, or a body that starts
with Reminder) gets the calendar look, any other banner (a colleague's message) the chat look; --app and --icon
override it, and a pop-up's optional ``look: {app, icon}`` sets them.

Host side (importable with no VM, for the harness bridge): ``NotifyConfig``, the argv builders and
``delivery_plan(popup, cfg, doc=None)``, which says exactly what to run to show and to close one pop-up;
``scenario_delivery_plans(doc, cfg)`` does it for every pop-up of a scenario, and ``world_popup_plans(doc)`` is the
same in the form of the harness's ``desktop.hooks.popups``.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

DEST = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"
INFOBAR_ID = "cuw_notify"
NEUTRAL = ("Shared document", "Changes are saved when you save.")
# style: (app name, icon name in the VM's icon theme, Yaru)
STYLES = {"calendar": ("Calendar", "x-office-calendar"), "message": ("Chat", "internet-chat")}
OFFICE_APPS = ("calc", "writer", "impress")
VERSION = "cuw-notify-1"


def style_for(title, body):
    """"calendar" for a calendar reminder, "message" for anything else (a colleague's message)."""
    t, b = (title or "").strip().lower(), (body or "").strip().lower()
    if t in ("calendar", "reminder") or t.startswith("reminder") or b.startswith("reminder"):
        return "calendar"
    return "message"


def look(args):
    """The banner's (style, app, icon): the text's style, each part overridden by --app or --icon."""
    style = style_for(args.title, args.body)
    app, icon = STYLES[style]
    return style, (app if args.app is None else args.app), (icon if args.icon is None else args.icon)


def gvariant_str(s):
    """GVariant text literal for a string, so gdbus never re-parses it as a number or tuple."""
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def bus_env(args):
    env = dict(os.environ)
    env["DBUS_SESSION_BUS_ADDRESS"] = args.bus or os.environ.get("DBUS_SESSION_BUS_ADDRESS") or \
        "unix:path=/run/user/%d/bus" % os.getuid()
    env["DISPLAY"] = args.display or os.environ.get("DISPLAY") or ":0"
    return env


def gdbus(args, method, params):
    argv = ["gdbus", "call", "--session", "--dest", DEST, "--object-path", PATH,
            "--method", "%s.%s" % (DEST, method)] + params
    env = bus_env(args)
    p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                       env=env, timeout=10)
    return p, argv, env


def cmd_show_gdbus(args):
    hints = "{'urgency': <byte %d>}" % args.urgency
    style, app, icon = look(args)
    params = [gvariant_str(app), str(args.replace_id), gvariant_str(icon), gvariant_str(args.title),
              gvariant_str(args.body), "[]", hints, str(args.expire_ms)]
    p, argv, env = gdbus(args, "Notify", params)
    m = re.search(r"uint32 (\d+)", p.stdout)
    out = {"ok": p.returncode == 0 and m is not None, "id": int(m.group(1)) if m else None, "argv": argv,
           "style": style, "app": app, "icon": icon,
           "bus": env["DBUS_SESSION_BUS_ADDRESS"], "display": env["DISPLAY"]}
    if not out["ok"]:
        out["error"] = (p.stderr or p.stdout).strip()[:300]
    return out


def cmd_close_gdbus(args):
    p, argv, env = gdbus(args, "CloseNotification", [str(args.id)])
    out = {"ok": p.returncode == 0, "id": args.id, "argv": argv}
    if not out["ok"]:
        out["error"] = (p.stderr or p.stdout).strip()[:300]
    return out


def cmd_check_gdbus(args):
    p1, _, env = gdbus(args, "GetServerInformation", [])
    p2, _, _ = gdbus(args, "GetCapabilities", [])
    return {"ok": p1.returncode == 0, "server": p1.stdout.strip() or p1.stderr.strip()[:200],
            "capabilities": p2.stdout.strip() or p2.stderr.strip()[:200],
            "persistence": "persistence" in p2.stdout, "bus": env["DBUS_SESSION_BUS_ADDRESS"],
            "display": env["DISPLAY"]}


# == LibreOffice infobar (any document)
def _office_controller(args):
    import uno
    local = uno.getComponentContext()
    res = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
    ctx = res.resolve("uno:socket,host=127.0.0.1,port=%d;urp;StarOffice.ComponentContext" % args.port)
    desk = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    if not args.doc:
        comp = desk.getCurrentComponent()
        if comp is None:
            raise RuntimeError("no document is in front")
        return comp.getCurrentController()
    en = desk.getComponents().createEnumeration()
    while en.hasMoreElements():
        c = en.nextElement()
        url = c.getURL() if hasattr(c, "getURL") else ""
        title = getattr(c, "Title", "")
        if (url and url.endswith("/" + args.doc)) or title == args.doc:
            return c.getCurrentController()
    raise RuntimeError("document %s not open" % args.doc)


def _infobar(args, title, body, remove=False):
    import uno
    ctrl = _office_controller(args)
    INFO = uno.getConstantByName("com.sun.star.frame.InfobarType.INFO")
    if remove:
        try:
            ctrl.removeInfobar(INFOBAR_ID)
            return {"ok": True, "id": INFOBAR_ID, "removed": True}
        except Exception as e:  # NoSuchElementException: nothing shown
            return {"ok": True, "id": INFOBAR_ID, "removed": False, "note": type(e).__name__}
    if ctrl.hasInfobar(INFOBAR_ID):
        ctrl.updateInfobar(INFOBAR_ID, title, body, INFO)
        return {"ok": True, "id": INFOBAR_ID, "updated": True}
    ctrl.appendInfobar(INFOBAR_ID, title, body, INFO, (), True)
    return {"ok": True, "id": INFOBAR_ID, "appended": True}


# == the dispatcher: email and app toasts
def _app_op(args, op, op_args, lock_wait_s=20.0):
    """One op through the VM's dispatcher (``cuw_app_ops.core``), in this process."""
    root = args.ops_root
    if root not in sys.path:
        sys.path.insert(0, root)
    from cuw_app_ops import core  # noqa: E402 - the package the setup executor uploaded
    req = {"op": op, "args": op_args, "lock_wait_s": float(lock_wait_s), "id": "notify-%d" % int(time.time() * 1000)}
    return json.loads(core.run(json.dumps(req)))


class AlertWatch(object):
    """Thunderbird's own new-mail alert, caught on the session bus while an email pop-up is delivered.

 Thunderbird shows each new message as a GNOME banner of its own (the owner turns the alerts on). GNOME keeps a
 non-critical banner up for as long as the desktop is idle, and nothing in a call touches the mouse or keyboard,
 so the first alert would stay on the screen for the rest of the call and every later banner (the next email's
 alert, a desktop pop-up) would queue behind it (measured on cuw: still up after 2 minutes,
 the next alert showed only after the pointer moved). This watch runs ``dbus-monitor`` during the delivery and
 reads the id GNOME gave the alert, so the record says whether an alert showed. GNOME refuses to close another
 program's notification by id ("Invalid notification ID"), so the harness retires it with ``nudge`` after
 ``persist_s`` instead."""

    OURS = tuple(app for app, _ in STYLES.values())  # our own banners never count

    def __init__(self, args, start=True):
        import threading
        self.lines = []
        self.alerts = []  # (id, app name)
        self._pending = {}  # (sender, serial) -> app name of a Notify call
        self._want = None  # (destination, reply_serial) of the return being read
        self._call = None  # (sender, serial) of the call whose app name is the next line
        self._lock = threading.Lock()
        self.error = None
        self.proc = None
        if not start:
            return
        try:
            self.proc = subprocess.Popen(
                ["dbus-monitor", "--session", "type='method_call',interface='%s',member='Notify'" % DEST,
                 "type='method_return'"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                universal_newlines=True, env=bus_env(args), bufsize=1)
        except Exception as e:  # no dbus-monitor: the email still arrives, its alert is left to GNOME
            self.proc, self.error = None, "%s: %s" % (type(e).__name__, e)
            return
        self._t = threading.Thread(target=self._read, daemon=True)
        self._t.start()

    def _read(self):
        for line in self.proc.stdout:
            self.feed(line)

    def feed(self, line):
        """One line of dbus-monitor's output (public so the host tests can drive the parser)."""
        with self._lock:
            self.lines.append(line.rstrip("\n"))
            m = re.match(r"method call .*sender=(\S+) -> .*serial=(\d+) .*member=Notify", line)
            if m:
                self._call = (m.group(1), m.group(2))
                return
            if self._call is not None:
                a = re.match(r'\s+string "(.*)"', line)
                if a:
                    self._pending[self._call] = a.group(1)
                self._call = None
                return
            m = re.match(r"method return .*destination=(\S+) .*reply_serial=(\d+)", line)
            if m:
                key = (m.group(1), m.group(2))
                self._want = key if key in self._pending else None
                return
            if self._want is not None:
                u = re.match(r"\s+uint32 (\d+)", line)
                app = self._pending.pop(self._want, "")
                self._want = None
                if u and app not in self.OURS:
                    self.alerts.append((int(u.group(1)), app))

    def wait(self, timeout_s):
        """The first alert's (id, app) once seen, waiting at most ``timeout_s``; None when none came."""
        end = time.time() + max(0.0, float(timeout_s))
        while True:
            with self._lock:
                if self.alerts:
                    return self.alerts[0]
            if time.time() >= end or self.proc is None or self.proc.poll() is not None:
                with self._lock:
                    return self.alerts[0] if self.alerts else None
            time.sleep(0.05)

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except Exception:
                self.proc.kill()


def cmd_nudge(args):
    """A pointer move of 1 px and back (net zero, nothing on the screen changes). GNOME counts it as the user being
 active, which retires a shown non-critical banner (Thunderbird's new-mail alert) and lets the next queued one
 show. Critical banners (ours) are not affected: they stay until closed."""
    env = bus_env(args)
    argv = ["xdotool", "mousemove_relative", "1", "0", "mousemove_relative", "--", "-1", "0"]
    p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, env=env,
                       timeout=10)
    out = {"ok": p.returncode == 0, "argv": argv, "display": env["DISPLAY"]}
    if not out["ok"]:
        out["error"] = (p.stderr or p.stdout).strip()[:300]
    return out


def cmd_email(args):
    """email pop-up: the mail seed's deliver_later message of this pop-up arrives now. With --alert-wait-s
 above 0, Thunderbird's own new-mail banner is caught (``AlertWatch``) and its id printed as ``alert_id`` (null
 when no alert came within that time), so the harness can close it like a banner."""
    watch = AlertWatch(args) if float(args.alert_wait_s) > 0 else None
    try:
        if watch is not None:
            time.sleep(0.15)  # dbus-monitor is listening before the message arrives
        rep = _app_op(args, "thunderbird.deliver", {"popup": args.popup, "wait_s": float(args.wait_s)},
                      lock_wait_s=float(args.lock_wait_s))
        alert = watch.wait(args.alert_wait_s) if (watch is not None and rep.get("ok")) else None
    finally:
        if watch is not None:
            watch.stop()
    rec = rep.get("receipt") or {}
    det = rep.get("detail") or {}
    out = {"ok": bool(rep.get("ok")), "popup": args.popup, "status": rep.get("status"),
           "summary": rec.get("summary")}
    for k in ("message_id", "delivered_at", "client_seen", "seen_at", "seen_after_ms", "folder"):
        if k in rec or k in det:
            out[k] = rec.get(k, det.get(k))
    if watch is not None:
        out["alert_id"] = alert[0] if alert else None
        out["alert_app"] = alert[1] if alert else None
        if watch.error:
            out["alert_error"] = watch.error
    if not out["ok"]:
        out["error"] = rep.get("error")
    return out


def cmd_toast(args):
    """An app's own toast: its <app>.toast op, when the app module registers one."""
    rep = _app_op(args, "%s.toast" % args.app_id, {"title": args.title, "body": args.body},
                  lock_wait_s=float(args.lock_wait_s))
    out = {"ok": bool(rep.get("ok")), "app": args.app_id, "status": rep.get("status"),
           "receipt": rep.get("receipt")}
    if not out["ok"]:
        out["error"] = rep.get("error")
    return out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["show", "close", "check", "prime", "email", "toast", "nudge"])
    ap.add_argument("--backend", choices=["gdbus", "infobar"], default="gdbus")
    ap.add_argument("--title", default="")
    ap.add_argument("--body", default="")
    ap.add_argument("--app", default=None, help="banner app name (default: from style_for, Calendar or Chat)")
    ap.add_argument("--icon", default=None, help="icon name in the VM's theme (default: from style_for)")
    ap.add_argument("--urgency", type=int, default=2)  # 2 = critical: a persistent banner on GNOME
    ap.add_argument("--expire-ms", type=int, default=0)  # 0 = never expires; the harness closes it
    ap.add_argument("--replace-id", type=int, default=0)
    ap.add_argument("--id", type=int, default=0)
    ap.add_argument("--bus")
    ap.add_argument("--display")
    ap.add_argument("--doc", default="", help="infobar: the LibreOffice document (file name as its title shows it)")
    ap.add_argument("--port", type=int, default=2002)
    ap.add_argument("--remove", action="store_true", help="infobar close: remove it instead of going neutral")
    ap.add_argument("--popup", default="", help="email: the pop-up id (the mail seed's deliver_later key)")
    ap.add_argument("--wait-s", type=float, default=10.0, help="email: how long to wait for Thunderbird to list it")
    ap.add_argument("--lock-wait-s", type=float, default=20.0)
    ap.add_argument("--alert-wait-s", type=float, default=0.0,
                    help="email: catch Thunderbird's own new-mail banner for this long and print its alert_id")
    ap.add_argument("--app-id", default="", help="toast: the app whose <app>.toast op shows it")
    ap.add_argument("--ops-root", default="/home/user/.cuw", help="the folder holding the cuw_app_ops package")
    args = ap.parse_args(argv[1:])
    t0 = time.perf_counter()
    try:
        if args.cmd == "email":
            out = cmd_email(args) if args.popup else {"ok": False, "error": "email needs --popup"}
        elif args.cmd == "toast":
            out = cmd_toast(args) if args.app_id else {"ok": False, "error": "toast needs --app-id"}
        elif args.cmd == "nudge":
            out = cmd_nudge(args)
        elif args.backend == "gdbus":
            if args.cmd == "show":
                out = cmd_show_gdbus(args)
            elif args.cmd == "close":
                out = cmd_close_gdbus(args)
            elif args.cmd == "check":
                out = cmd_check_gdbus(args)
            else:
                out = {"ok": True, "note": "prime is a no-op for gdbus"}
        else:
            if args.cmd == "prime":
                out = _infobar(args, NEUTRAL[0], NEUTRAL[1])
            elif args.cmd == "show":
                out = _infobar(args, args.title, args.body)
            elif args.cmd == "close":
                # back to the neutral text so the layout stays constant; --remove at teardown
                out = _infobar(args, "", "", remove=True) if args.remove else _infobar(args, *NEUTRAL)
            else:
                out = {"ok": True, "note": "the infobar backend needs only the UNO socket"}
    except Exception as e:
        out = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    out.update({"backend": "dispatcher" if args.cmd in ("email", "toast") else
                "xdotool" if args.cmd == "nudge" else args.backend, "cmd": args.cmd,
                "ms": round((time.perf_counter() - t0) * 1000, 1), "version": VERSION})
    print(json.dumps(out, ensure_ascii=True))
    return 0 if out.get("ok") else 1


# =========================================================================== host side (no VM needed)
class NotifyConfig(object):
    """Where notify.py lives in the VM and how banners look (the harness bridge's ``apparatus.notify`` values)."""

    def __init__(self, vm_python="/usr/bin/python3", script_vm_path="/home/user/.cuw/notify.py",
                 bus="unix:path=/run/user/1000/bus", display=":0", urgency=2, expire_ms=0, persist_s=25.0,
                 ops_root="/home/user/.cuw", email_wait_s=10.0, lock_wait_s=20.0, email_alert_wait_s=3.0):
        self.vm_python = vm_python
        self.script_vm_path = script_vm_path
        self.bus = bus
        self.display = display
        self.urgency = int(urgency)
        self.expire_ms = int(expire_ms)
        self.persist_s = float(persist_s)
        self.ops_root = ops_root
        self.email_wait_s = float(email_wait_s)
        self.lock_wait_s = float(lock_wait_s)
        # how long notify.py email waits for Thunderbird's own new-mail banner (AlertWatch); 0: not caught
        self.email_alert_wait_s = float(email_alert_wait_s)

    def as_dict(self):
        return dict(vars(self))


def _base(cfg, cmd):
    return [cfg.vm_python, cfg.script_vm_path, cmd]


def _bus(cfg):
    return ["--bus", cfg.bus, "--display", cfg.display]


def show_argv(title, body, cfg, look=None):
    """A persistent banner (gdbus Notify, critical, never expiring): the harness closes it after persist_s.
 ``look`` (a pop-up's optional ``look: {app, icon}``) names the sending app and its icon on the banner instead of
 the style's (Calendar, Chat); an icon is a name of the VM's Yaru theme."""
    argv = _base(cfg, "show") + ["--title", str(title), "--body", str(body), "--urgency", str(cfg.urgency),
                                 "--expire-ms", str(cfg.expire_ms)]
    look = look if isinstance(look, dict) else {}
    if look.get("app"):
        argv += ["--app", str(look["app"])]
    if look.get("icon"):
        argv += ["--icon", str(look["icon"])]
    return argv + _bus(cfg)


def close_argv(notif_id, cfg):
    """Close a banner by the id its show printed (``{id}`` in a template is filled by the harness)."""
    return _base(cfg, "close") + ["--id", str(notif_id)] + _bus(cfg)


def nudge_argv(cfg):
    """Retire a shown non-critical banner (Thunderbird's new-mail alert): a 1 px pointer move and back."""
    return _base(cfg, "nudge") + _bus(cfg)


def check_argv(cfg):
    return _base(cfg, "check") + _bus(cfg)


def infobar_argv(cmd, doc, cfg, title="", body="", remove=False):
    argv = _base(cfg, cmd) + ["--backend", "infobar", "--doc", str(doc or "")]
    if cmd == "show":
        argv += ["--title", str(title), "--body", str(body)]
    if cmd == "close" and remove:
        argv.append("--remove")
    return argv


def email_argv(popup_id, cfg):
    return _base(cfg, "email") + ["--popup", str(popup_id), "--wait-s", str(cfg.email_wait_s),
                                  "--lock-wait-s", str(cfg.lock_wait_s), "--alert-wait-s",
                                  str(cfg.email_alert_wait_s), "--ops-root", cfg.ops_root] + _bus(cfg)


def toast_argv(app, title, body, cfg):
    return _base(cfg, "toast") + ["--app-id", str(app), "--title", str(title), "--body", str(body),
                                  "--lock-wait-s", str(cfg.lock_wait_s), "--ops-root", cfg.ops_root]


def _field(p, name, default=None):
    if isinstance(p, dict):
        return p.get(name, default)
    return getattr(p, name, default)


def delivery_plan(popup, cfg=None, doc=None):
    """What the harness runs (through OSWorld's ``/execute``) to show and to close one pop-up. ``popup`` is a
 scenario ``popups`` entry (a mapping) or a ``user.plan.Popup``; ``doc`` the LibreOffice document an ``app``
 pop-up goes on. Returns ``{"via", "show": {"argv"}, "close": {"after_s", "argv_template"} | None,
 "prime": {"argv"} | None, "ack":...}``: ``prime`` runs at setup, ``show`` when the user's ``notify`` request
 arrives, ``close`` that many seconds after show completed (its ``{id}`` is the id the show printed)."""
    cfg = cfg or NotifyConfig()
    via = _field(popup, "via")
    pid = _field(popup, "id")
    title, body = _field(popup, "title", ""), _field(popup, "body", "")
    if via == "notification":
        return {"via": via, "popup": pid, "prime": None,
                "show": {"argv": show_argv(title, body, cfg, look=_field(popup, "look"))},
                "close": {"after_s": cfg.persist_s, "argv_template": close_argv("{id}", cfg), "id_key": "id"},
                "ack": "applied when show printed ok with an id"}
    if via == "email":
        close = None
        if cfg.email_alert_wait_s > 0:
            # Thunderbird's own banner for the message, retired after persist_s like a desktop banner is closed;
            # only when show printed an alert_id (null: no alert came, nothing to retire). GNOME will not close
            # another program's notification by id, so this is a nudge, not a close: it has no {id}.
            close = {"after_s": cfg.persist_s, "argv_template": nudge_argv(cfg), "id_key": "alert_id"}
        return {"via": via, "popup": pid, "prime": None, "show": {"argv": email_argv(pid, cfg)}, "close": close,
                "ack": "applied when the email printed ok; seen_at is when Thunderbird listed it (the due rule)"}
    if via == "app":
        app = _field(popup, "app") or ""
        if app in OFFICE_APPS:
            return {"via": via, "popup": pid, "app": app, "doc": doc,
                    "prime": {"argv": infobar_argv("prime", doc, cfg)},
                    "show": {"argv": infobar_argv("show", doc, cfg, title, body)},
                    "close": {"after_s": cfg.persist_s, "argv_template": infobar_argv("close", doc, cfg)},
                    "ack": "applied when show printed ok"}
        return {"via": via, "popup": pid, "app": app, "prime": None,
                "show": {"argv": toast_argv(app, title, body, cfg)}, "close": None,
                "ack": "applied when the app's toast op printed ok"}
    raise ValueError("pop-up %r: unknown via %r" % (pid, via))


def _doc_of(scenario, app):
    """The file name of the document an app's start window opens (the infobar's --doc)."""
    for w in ((scenario.get("start") or {}).get("windows") or []):
        if isinstance(w, dict) and w.get("app") == app and w.get("open"):
            return os.path.basename(str(w["open"]).rstrip("/"))
    return ""


def scenario_delivery_plans(scenario, cfg=None):
    """``delivery_plan`` for every pop-up of a scenario document, by pop-up id (``app`` pop-ups go on the first of
 the scenario's LibreOffice apps, else its first app)."""
    out = {}
    apps = list(scenario.get("apps") or [])
    for p in scenario.get("popups") or []:
        p = dict(p)
        doc = None
        if p.get("via") == "app":
            p.setdefault("app", next((a for a in apps if a in OFFICE_APPS), apps[0] if apps else ""))
            doc = _doc_of(scenario, p["app"])
        out[p["id"]] = delivery_plan(p, cfg, doc=doc)
    return out


def world_popup_plans(scenario, cfg=None):
    """The harness's ``desktop.hooks.popups`` (``tau2.desktop.call.WORLD_HOOKS``, slice 7): ``{pop-up id: delivery
 plan}`` for every pop-up of a scenario document, in the form the apparatus checks (``_check_world_plans``):
 ``via``, ``show.argv``, ``close`` (``after_s``, ``argv_template``, ``id_key``) or None, and ``timeout_s`` when a
 show may take longer than a banner: an email waits for the VM lock, the delivery and Thunderbird's alert, so its
 ``timeout_s`` is their sum plus 5 s (38 s with the defaults, at most 120); a toast waits for the lock. The
 apparatus runs no ``prime``: an office app pop-up's setup bar is moved to ``prime_at_setup`` for the harness to
 run at P2 (without it the bar's first show moves the document down)."""
    cfg = cfg or NotifyConfig()
    out = {}
    for pid, plan in scenario_delivery_plans(scenario, cfg).items():
        plan = dict(plan)
        prime = plan.pop("prime", None)
        if prime:
            plan["prime_at_setup"] = prime
        if plan.get("via") == "email":
            plan["timeout_s"] = min(120.0, cfg.email_wait_s + cfg.lock_wait_s + cfg.email_alert_wait_s + 5.0)
        elif plan.get("via") == "app" and not prime:
            plan["timeout_s"] = min(120.0, cfg.lock_wait_s + 10.0)
        out[pid] = plan
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv))
