#!/usr/bin/env python3
# the VM's local mail server: an SMTP sink with local delivery, and IMAP via Dovecot's imap pre-authenticated
"""The VM's post office, in one small stdlib process.

In plain words: Thunderbird sends through our SMTP port; every message is kept in a spool (so the checker can see
exactly what left, with its attachments) and, when it is addressed to the user's own mailbox, also dropped into
their inbox. For reading, Thunderbird connects to our IMAP port and talks to Dovecot's own ``imap`` program, started
fresh for each connection already logged in as the user (Dovecot's "pre-authenticated" mode, the one ``ssh host
/usr/lib/dovecot/imap`` uses). So no password is ever stored or typed, and the mail store is real Dovecot.

Why this mix (and not Postfix plus a Dovecot daemon, or a hand-written IMAP server): IMAP is the hard protocol and
Thunderbird is a demanding client (IDLE, UIDPLUS, CONDSTORE, MOVE, special-use folders), so it stays with Dovecot;
SMTP for a closed world is forty lines, and owning it gives the checker a spool of everything sent and avoids
configuring an MTA. Pre-authentication removes the one fragile step of a password-based login (Thunderbird prompts
for a password it does not have).

Run (in the VM, as the user, or as root with ``run_as``)::

 python3 /home/user/.cuw/cuw_mail/mailserver.py serve --config /home/user/.cuw-mail/server.json

Config (JSON; every key optional, defaults below)::

 {"host": "127.0.0.1", "smtp_port": 2525, "imap_port": 1143,
 "mail_root": "/home/user/.cuw-mail", "imap_binary": "/usr/lib/dovecot/imap",
 "dovecot_conf": "<this folder>/dovecot-preauth.conf", "run_as": null,
 "local_addresses": ["alex.morgan@harborline.test"], "hostname": "mail.harborline.test"}

Files under ``mail_root``: ``Maildir/`` (the user's mailbox), ``smtp/<n>.eml`` and ``smtp/log.jsonl`` (every
message accepted over SMTP, with envelope and a summary), ``server.pid``, ``server.log``.
"""

import argparse
import datetime as _dt
import email.utils
import json
import os
import pwd
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time

try:
    from . import maildir, message
except ImportError:  # run as a script
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import maildir  # noqa: E402
    import message  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULTS = {
    "host": "127.0.0.1",
    "smtp_port": 2525,
    "imap_port": 1143,
    "mail_root": "/home/user/.cuw-mail",
    "imap_binary": "/usr/lib/dovecot/imap",
    "dovecot_conf": os.path.join(HERE, "dovecot-preauth.conf"),
    "run_as": None,
    "local_addresses": [],
    "hostname": "mail.localdomain",
    "max_message_bytes": 50 * 1024 * 1024,
}


def load_config(path=None, overrides=None):
    cfg = dict(DEFAULTS)
    if path:
        with open(path) as f:
            data = json.load(f)
        unknown = sorted(set(data) - set(DEFAULTS))
        if unknown:
            raise ValueError("unknown config keys %s" % unknown)
        cfg.update(data)
    cfg.update(overrides or {})
    if cfg["host"] not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("the mail server binds 127.0.0.1 only, not %r" % cfg["host"])
    cfg["local_addresses"] = [a.lower() for a in cfg["local_addresses"]]
    return cfg


def maildir_root(cfg):
    return os.path.join(cfg["mail_root"], "Maildir")


def spool_dir(cfg):
    return os.path.join(cfg["mail_root"], "smtp")


class Log(object):
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def __call__(self, event, **kw):
        kw.update(event=event, t=round(time.time(), 3))
        with self.lock:
            try:
                with open(self.path, "a") as f:
                    f.write(json.dumps(kw, ensure_ascii=True) + "\n")
            except (IOError, OSError):
                pass


# == SMTP
class SMTPHandler(socketserver.StreamRequestHandler):
    """RFC 5321 subset: HELO/EHLO, MAIL, RCPT, DATA, RSET, NOOP, QUIT, VRFY, and AUTH that accepts anything."""

    timeout = 300

    def reply(self, line):
        self.wfile.write((line + "\r\n").encode("ascii", "replace"))
        self.wfile.flush()

    def readline(self):
        line = self.rfile.readline(65536)
        if not line:
            return None
        return line.decode("utf-8", "replace").rstrip("\r\n")

    def handle(self):
        srv = self.server
        cfg = srv.cfg
        self.reply("220 %s ESMTP ready" % cfg["hostname"])
        mail_from, rcpts = None, []
        while True:
            line = self.readline()
            if line is None:
                return
            verb, _, rest = line.partition(" ")
            verb = verb.upper()
            if verb == "EHLO":
                self.wfile.write(("250-%s\r\n250-8BITMIME\r\n250-SIZE %d\r\n250-AUTH PLAIN LOGIN\r\n"
                                  "250 SMTPUTF8\r\n" % (cfg["hostname"], cfg["max_message_bytes"])).encode())
                self.wfile.flush()
            elif verb == "HELO":
                self.reply("250 %s" % cfg["hostname"])
            elif verb == "AUTH":
                mech = rest.split()[0].upper() if rest.split() else ""
                if mech == "LOGIN" and len(rest.split()) == 1:
                    self.reply("334 VXNlcm5hbWU6")
                    self.readline()
                    self.reply("334 UGFzc3dvcmQ6")
                    self.readline()
                elif mech == "PLAIN" and len(rest.split()) == 1:
                    self.reply("334 ")
                    self.readline()
                self.reply("235 2.7.0 Authentication successful")
            elif verb == "MAIL":
                addr = _angle(rest, "FROM:")
                if addr is None:
                    self.reply("501 5.5.4 Syntax: MAIL FROM:<address>")
                    continue
                mail_from, rcpts = addr, []
                self.reply("250 2.1.0 Ok")
            elif verb == "RCPT":
                addr = _angle(rest, "TO:")
                if mail_from is None:
                    self.reply("503 5.5.1 Need MAIL first")
                elif not addr:
                    self.reply("501 5.5.4 Syntax: RCPT TO:<address>")
                else:
                    rcpts.append(addr)
                    self.reply("250 2.1.5 Ok")
            elif verb == "DATA":
                if not rcpts:
                    self.reply("503 5.5.1 Need RCPT first")
                    continue
                self.reply("354 End data with <CR><LF>.<CR><LF>")
                chunks, size, too_big = [], 0, False
                while True:
                    raw = self.rfile.readline(1 << 20)
                    if not raw:
                        return
                    if raw in (b".\r\n", b".\n"):
                        break
                    if raw.startswith(b".."):
                        raw = raw[1:]
                    size += len(raw)
                    if size > cfg["max_message_bytes"]:
                        too_big = True
                    elif not too_big:
                        chunks.append(raw)
                if too_big:
                    self.reply("552 5.3.4 Message too big")
                else:
                    qid = srv.accept_message(mail_from, rcpts, b"".join(chunks))
                    self.reply("250 2.0.0 Ok: queued as %s" % qid)
                mail_from, rcpts = None, []
            elif verb == "RSET":
                mail_from, rcpts = None, []
                self.reply("250 2.0.0 Ok")
            elif verb == "NOOP":
                self.reply("250 2.0.0 Ok")
            elif verb == "VRFY":
                self.reply("252 2.0.0 Cannot verify, will accept")
            elif verb == "QUIT":
                self.reply("221 2.0.0 Bye")
                return
            else:
                self.reply("502 5.5.2 Command not recognized")


def _angle(rest, prefix):
    s = rest.strip()
    if not s.upper().startswith(prefix):
        return None
    s = s[len(prefix):].strip()
    if s.startswith("<"):
        end = s.find(">")
        if end < 0:
            return None
        return s[1:end].strip()
    return s.split()[0] if s.split() else None


class SMTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, cfg, log):
        self.cfg = cfg
        self.log = log
        self.lock = threading.Lock()
        os.makedirs(spool_dir(cfg), exist_ok=True)
        self.counter = len([f for f in os.listdir(spool_dir(cfg)) if f.endswith(".eml")])
        socketserver.TCPServer.__init__(self, (cfg["host"], cfg["smtp_port"]), SMTPHandler)

    def local_addresses(self):
        """The config's addresses plus the seeded account's (``accounts.json``, rewritten by each seed)."""
        out = set(self.cfg["local_addresses"])
        try:
            with open(os.path.join(self.cfg["mail_root"], "accounts.json")) as f:
                out.update(a.lower() for a in json.load(f).get("local_addresses") or [])
        except (IOError, OSError, ValueError):
            pass
        return out

    def accept_message(self, mail_from, rcpts, data):
        """Spool one message, log it, and deliver it to the local mailbox when a recipient is local."""
        raw = data.replace(b"\r\n", b"\n")
        with self.lock:
            os.makedirs(spool_dir(self.cfg), exist_ok=True)
            self.counter += 1
            qid = "%06d" % self.counter
            path = os.path.join(spool_dir(self.cfg), qid + ".eml")
            with open(path, "wb") as f:
                f.write(raw)
        summ = message.summarize(raw)
        summ.pop("text", None)
        entry = {"id": qid, "time": _dt.datetime.now().astimezone().isoformat(), "mail_from": mail_from,
                 "rcpt_to": rcpts, "file": path, "size": len(raw), "summary": summ}
        local = [r for r in rcpts if r.lower() in self.local_addresses()]
        if local:
            stamp = ("Received: from localhost by %s (cuw) id %s; %s\nDelivered-To: %s\n" % (
                self.cfg["hostname"], qid, email.utils.formatdate(localtime=True), local[0])).encode("ascii")
            try:
                maildir.deliver(maildir_root(self.cfg), stamp + raw, "INBOX")
                entry["delivered_locally"] = local
            except Exception as e:  # a delivery failure must not lose the spool entry
                entry["local_error"] = "%s: %s" % (type(e).__name__, e)
        with self.lock:
            with open(os.path.join(spool_dir(self.cfg), "log.jsonl"), "a") as f:
                f.write(json.dumps(entry, ensure_ascii=True) + "\n")
        self.log("smtp_accepted", id=qid, rcpts=len(rcpts), size=len(raw))
        try:
            self.auto_reply(raw, message.summarize(raw))
        except Exception as e:  # a scripted reply must never fail the send
            self.log("auto_reply_error", id=qid, error="%s: %s" % (type(e).__name__, e))
        return qid

    def auto_reply(self, raw, summ):
        """Scripted replies (the seed's ``auto_replies``): when a sent message matches a rule, the person it went to
 answers into the inbox, once per rule. A rule's ``when`` may hold ``to`` (a recipient address contains it),
 ``subject_re``, ``body_re`` (the sent text) and ``attachment_re`` (matched against ``name:sha8`` of each
 attachment); the first unfired rule that matches fires. The reply is threaded to the sent message."""
        import re
        path = os.path.join(self.cfg["mail_root"], "auto_replies.json")
        if not os.path.exists(path):
            return
        with open(path) as f:
            rules = json.load(f).get("rules") or []
        fired = getattr(self, "_fired", None)
        if fired is None:
            fired = self._fired = set()
        t = summ.get("to") or ""
        to = (" ".join(str(x) for x in t) if isinstance(t, (list, tuple)) else str(t)).lower()
        text = str(summ.get("text") or "")
        if not text:
            text = raw.decode("utf-8", "replace")
        atts = ["%s:%s" % (a.get("name"), (a.get("sha256") or "")[:8]) for a in summ.get("attachments") or []]
        for r in rules:
            if r["id"] in fired:
                continue
            w = r.get("when") or {}
            if w.get("to") and w["to"].lower() not in to:
                continue
            if w.get("subject_re") and not re.search(w["subject_re"], str(summ.get("subject") or ""), re.I):
                continue
            if w.get("body_re") and not re.search(w["body_re"], text, re.I):
                continue
            if w.get("attachment_re") and not any(re.search(w["attachment_re"], a, re.I) for a in atts):
                continue
            fired.add(r["id"])
            ent = dict(r["reply"])
            ent.setdefault("subject", "Re: " + str(summ.get("subject") or ""))
            ent.pop("date", None)
            mid = summ.get("message_id")
            if mid:
                ent["in_reply_to"] = mid
            ent["to"] = ent.get("to") or self.account_email()
            out, _when, _mid = message.build(ent, seed_key="auto-" + r["id"])
            maildir.deliver(maildir_root(self.cfg), out, "INBOX", recent=False)
            self.log("auto_reply", rule=r["id"])
            return

    def account_email(self):
        try:
            with open(os.path.join(self.cfg["mail_root"], "accounts.json")) as f:
                return json.load(f)["account"]["email"]
        except Exception:
            return sorted(self.local_addresses())[0]


def read_spool(mail_root):
    """Every message accepted over SMTP, oldest first (the checker's view of what was sent)."""
    path = os.path.join(mail_root, "smtp", "log.jsonl")
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
    except (IOError, OSError):
        pass
    return out


# == IMAP
class IMAPHandler(socketserver.BaseRequestHandler):
    """Hand the connection to a fresh Dovecot imap process, pre-authenticated as the mailbox owner."""

    def handle(self):
        srv = self.server
        cfg = srv.cfg
        sock = self.request
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": srv.home, "USER": srv.user,
               "MAIL": "maildir:" + maildir_root(cfg), "LANG": "C.UTF-8"}
        argv = [cfg["imap_binary"], "-c", cfg["dovecot_conf"],
                "-o", "mail_location=maildir:" + maildir_root(cfg),
                "-o", "log_path=" + os.path.join(cfg["mail_root"], "dovecot.log")]
        try:
            proc = subprocess.Popen(argv, stdin=sock.fileno(), stdout=sock.fileno(),
                                    stderr=srv.err_fd, env=env, close_fds=True, preexec_fn=srv.demote)
        except OSError as e:
            srv.log("imap_spawn_failed", error=str(e))
            try:
                sock.sendall(b"* BYE imap backend unavailable\r\n")
            except OSError:
                pass
            return
        srv.log("imap_connected", pid=proc.pid)
        proc.wait()
        srv.log("imap_closed", pid=proc.pid, rc=proc.returncode)


class IMAPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, cfg, log):
        self.cfg = cfg
        self.log = log
        if not os.path.exists(cfg["imap_binary"]):
            raise RuntimeError("Dovecot's imap is not installed at %s (apt install dovecot-imapd)"
                               % cfg["imap_binary"])
        self.demote = None
        if cfg.get("run_as"):
            pw = pwd.getpwnam(cfg["run_as"])
            self.user, self.home = pw.pw_name, pw.pw_dir
            if os.geteuid() == 0:
                uid, gid = pw.pw_uid, pw.pw_gid

                def demote():
                    os.setgid(gid)
                    os.setuid(uid)
                self.demote = demote
        else:
            pw = pwd.getpwuid(os.getuid())
            self.user, self.home = pw.pw_name, pw.pw_dir
        self.err_fd = os.open(os.path.join(cfg["mail_root"], "dovecot.err"),
                              os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        socketserver.TCPServer.__init__(self, (cfg["host"], cfg["imap_port"]), IMAPHandler)


# == run
def _bind_retry(make, wait_s=10.0):
    """A server that stopped a moment ago may still hold its port: retry the bind for a few seconds."""
    t0 = time.time()
    while True:
        try:
            return make()
        except OSError as e:
            if e.errno != 98 or time.time() - t0 > wait_s:
                raise
            time.sleep(0.25)


def serve(cfg):
    os.makedirs(cfg["mail_root"], exist_ok=True)
    maildir.init(maildir_root(cfg))
    log = Log(os.path.join(cfg["mail_root"], "server.log"))
    smtp = _bind_retry(lambda: SMTPServer(cfg, log))
    imap = _bind_retry(lambda: IMAPServer(cfg, log))
    with open(os.path.join(cfg["mail_root"], "server.pid"), "w") as f:
        f.write(str(os.getpid()))
    threads = [threading.Thread(target=s.serve_forever, name=n, daemon=True)
               for s, n in ((smtp, "smtp"), (imap, "imap"))]
    for t in threads:
        t.start()
    log("started", smtp=cfg["smtp_port"], imap=cfg["imap_port"], pid=os.getpid())
    stop = threading.Event()

    def on_signal(signum, frame):
        stop.set()
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    while not stop.is_set():
        stop.wait(1.0)
    smtp.shutdown()
    imap.shutdown()
    log("stopped")
    return 0


def port_open(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def status(cfg):
    return {"smtp": port_open(cfg["host"], cfg["smtp_port"]), "imap": port_open(cfg["host"], cfg["imap_port"]),
            "mail_root": cfg["mail_root"], "maildir": os.path.isdir(maildir_root(cfg))}


def ensure_running(cfg, config_path=None, wait_s=8.0):
    """Start the server as a detached process unless both ports already answer; returns status(cfg)."""
    st = status(cfg)
    if st["smtp"] and st["imap"]:
        return st
    os.makedirs(cfg["mail_root"], exist_ok=True)
    argv = [sys.executable or "/usr/bin/python3", os.path.join(HERE, "mailserver.py"), "serve"]
    if config_path:
        argv += ["--config", config_path]
    with open(os.path.join(cfg["mail_root"], "stdout.log"), "ab") as log:
        subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
    t0 = time.time()
    while time.time() - t0 < wait_s:
        st = status(cfg)
        if st["smtp"] and st["imap"]:
            return st
        time.sleep(0.25)
    raise RuntimeError("the mail server did not start (see %s/stdout.log)" % cfg["mail_root"])


def config_path():
    """The config file the VM uses when it exists (``CUW_MAIL_CONFIG`` or ~/.cuw-mail/server.json), else None."""
    p = os.environ.get("CUW_MAIL_CONFIG") or os.path.join(os.path.expanduser("~"), ".cuw-mail", "server.json")
    return p if os.path.isfile(p) else None


def main(argv=None):
    ap = argparse.ArgumentParser(description="ComputerUseWorld local mail server (SMTP sink, pre-auth IMAP)")
    ap.add_argument("command", choices=["serve", "status"])
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    if a.command == "serve":
        return serve(cfg)
    st = status(cfg)
    print(json.dumps(st))
    return 0 if st["smtp"] and st["imap"] else 1


if __name__ == "__main__":
    sys.exit(main())
