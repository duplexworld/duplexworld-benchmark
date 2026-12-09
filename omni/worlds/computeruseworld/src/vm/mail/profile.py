# write a Thunderbird profile for the seeded mail account, and read prefs.js and filter rules back
"""The Thunderbird profile for a scenario: one IMAP account on the company's ``.test`` domain plus Local Folders.

In plain words: before Thunderbird starts, this writes the settings file Thunderbird would have written after a
person set up their work account by hand (the account, its identity and signature, the outgoing server, and the
"no first-run wizards" switches). The profile folder keeps OSWorld's name (``t5q2a5hp.default-release``), so OSWorld
checkers that read ``~/.thunderbird/t5q2a5hp.default-release/prefs.js`` work unchanged.

Only ``prefs.js`` is written (never ``user.js``): Thunderbird rewrites prefs.js itself when settings change, and a
user.js would silently undo the agent's changes at the next start.
"""

import json
import os
import re
import shutil

PROFILE_NAME = "t5q2a5hp.default-release"     # OSWorld's profile folder name (its checkers read paths under it)
INSTALL_HASH = "FDC34C9F024745EB"             # Thunderbird's install hash for /usr/lib/thunderbird (OSWorld VM)
IMAP_KEY, LOCAL_KEY, SMTP_KEY, IDENTITY_KEY = "server1", "server2", "smtp1", "id1"

# Prefs every profile gets: no first-run wizard, no "know your rights" bar, no donation tab, no telemetry, no
# update checks, no default-client prompt, and no modal "you forgot an attachment" question on send.
QUIET_PREFS = {
    "mail.provider.suppress_dialog_on_startup": True,
    "mail.shell.checkDefaultClient": False,
    "mail.rights.version": 1,
    "mail.rights.override": True,
    "mailnews.start_page.enabled": False,
    "mail.startup.enabledMailCheckOnce": True,
    "mail.spotlight.firstRunDone": True,
    "mail.winsearch.firstRunDone": True,
    "app.donation.eoy.version.viewed": 999,
    "app.update.auto": False,
    "app.update.enabled": False,
    "app.update.checkInstallTime": False,
    "datareporting.policy.dataSubmissionEnabled": False,
    "datareporting.policy.dataSubmissionPolicyBypassNotification": True,
    "datareporting.healthreport.uploadEnabled": False,
    "toolkit.telemetry.enabled": False,
    "toolkit.telemetry.reportingpolicy.firstRun": False,
    "browser.shell.checkDefaultBrowser": False,
    "mail.compose.attachment_reminder_aggressive": False,
    "mailnews.message_display.disable_remote_image": True,
    "extensions.autoDisableScopes": 0,
    "extensions.enabledScopes": 15,
    "extensions.update.enabled": False,
    "extensions.getAddons.cache.enabled": False,
    "xpinstall.signatures.required": False,
    "mail.biff.show_alert": False,          # off until the first sync is done: thunderbird.wait_ready arms it
    "mail.biff.alert.show_preview": True,
    "calendar.timezone.useSystemTimezone": True,
    "mail.tabs.autoHide": True,
    "network.manage-offline-status": False,
    "offline.autoDetect": False,
}


def _js_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


def account_prefs(account, server):
    """The account, identity, IMAP server, Local Folders and SMTP prefs.

 account: {name, email, imap_user?, organization?, signature?, signature_html?, reply_to?, account_name?}
 server: {hostname, imap_port, smtp_port}
 """
    email = account["email"]
    user = account.get("imap_user") or email.split("@", 1)[0]
    host = server["hostname"]
    base = "imap://%s@%s" % (user, host)
    p = {
        "mail.accountmanager.accounts": "account1,account2",
        "mail.accountmanager.defaultaccount": "account1",
        "mail.accountmanager.localfoldersserver": LOCAL_KEY,
        "mail.account.account1.identities": IDENTITY_KEY,
        "mail.account.account1.server": IMAP_KEY,
        "mail.account.account2.server": LOCAL_KEY,
        "mail.account.lastKey": 2,
        # identity
        "mail.identity.%s.fullName" % IDENTITY_KEY: account.get("name", ""),
        "mail.identity.%s.useremail" % IDENTITY_KEY: email,
        "mail.identity.%s.valid" % IDENTITY_KEY: True,
        "mail.identity.%s.smtpServer" % IDENTITY_KEY: SMTP_KEY,
        "mail.identity.%s.draft_folder" % IDENTITY_KEY: base + "/Drafts",
        "mail.identity.%s.drafts_folder_picker_mode" % IDENTITY_KEY: "0",
        "mail.identity.%s.fcc_folder" % IDENTITY_KEY: base + "/Sent",
        "mail.identity.%s.fcc_folder_picker_mode" % IDENTITY_KEY: "0",
        "mail.identity.%s.archive_folder" % IDENTITY_KEY: base + "/Archives",
        "mail.identity.%s.archives_folder_picker_mode" % IDENTITY_KEY: "0",
        "mail.identity.%s.stationery_folder" % IDENTITY_KEY: base + "/Templates",
        "mail.identity.%s.tmpl_folder_picker_mode" % IDENTITY_KEY: "0",
        "mail.identity.%s.reply_on_top" % IDENTITY_KEY: 1,
        "mail.identity.%s.sig_bottom" % IDENTITY_KEY: True,
        "mail.identity.%s.attach_signature" % IDENTITY_KEY: False,
        "mail.identity.%s.htmlSigFormat" % IDENTITY_KEY: bool(account.get("signature_html")),
        "mail.identity.%s.htmlSigText" % IDENTITY_KEY: account.get("signature") or "",
        "mail.identity.%s.organization" % IDENTITY_KEY: account.get("organization") or "",
        # the IMAP server (pre-authenticated: no password is stored or asked for)
        "mail.server.%s.type" % IMAP_KEY: "imap",
        "mail.server.%s.hostname" % IMAP_KEY: host,
        "mail.server.%s.port" % IMAP_KEY: int(server["imap_port"]),
        "mail.server.%s.userName" % IMAP_KEY: user,
        "mail.server.%s.name" % IMAP_KEY: account.get("account_name") or email,
        "mail.server.%s.socketType" % IMAP_KEY: 0,
        "mail.server.%s.authMethod" % IMAP_KEY: 3,
        "mail.server.%s.login_at_startup" % IMAP_KEY: True,
        "mail.server.%s.check_new_mail" % IMAP_KEY: True,
        "mail.server.%s.check_time" % IMAP_KEY: 1,
        "mail.server.%s.use_idle" % IMAP_KEY: True,
        "mail.server.%s.using_subscription" % IMAP_KEY: False,
        "mail.server.%s.trash_folder_name" % IMAP_KEY: "Trash",
        "mail.server.%s.directory-rel" % IMAP_KEY: "[ProfD]ImapMail/%s" % host,
        "mail.server.%s.max_cached_connections" % IMAP_KEY: 5,
        "mail.server.%s.spamActionTargetAccount" % IMAP_KEY: base,
        # Local Folders
        "mail.server.%s.type" % LOCAL_KEY: "none",
        "mail.server.%s.hostname" % LOCAL_KEY: "Local Folders",
        "mail.server.%s.name" % LOCAL_KEY: "Local Folders",
        "mail.server.%s.userName" % LOCAL_KEY: "nobody",
        "mail.server.%s.directory-rel" % LOCAL_KEY: "[ProfD]Mail/Local Folders",
        # SMTP
        "mail.smtpservers": SMTP_KEY,
        "mail.smtp.defaultserver": SMTP_KEY,
        "mail.smtpserver.%s.hostname" % SMTP_KEY: host,
        "mail.smtpserver.%s.port" % SMTP_KEY: int(server["smtp_port"]),
        "mail.smtpserver.%s.authMethod" % SMTP_KEY: 1,
        "mail.smtpserver.%s.try_ssl" % SMTP_KEY: 0,
        "mail.smtpserver.%s.username" % SMTP_KEY: "",
        "mail.smtpserver.%s.description" % SMTP_KEY: account.get("organization") or host,
    }
    if account.get("reply_to"):
        p["mail.identity.%s.reply_to" % IDENTITY_KEY] = account["reply_to"]
    return p


def write_prefs(path, prefs):
    lines = ["// Mozilla User Preferences", "", "// written by ComputerUseWorld's cuw_mail.profile", ""]
    for k in sorted(prefs):
        lines.append('user_pref(%s, %s);' % (json.dumps(k), _js_value(prefs[k])))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


_PREF_RE = re.compile(r'^\s*user_pref\("((?:[^"\\]|\\.)+)",\s*(.+)\);\s*$')


def read_prefs(path):
    """prefs.js to {key: value} (strings, ints, booleans), as OSWorld's check_thunderbird_prefs reads it."""
    out = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = _PREF_RE.match(line)
                if not m:
                    continue
                key = json.loads('"%s"' % m.group(1))
                raw = m.group(2).strip()
                try:
                    out[key] = json.loads(raw)
                except ValueError:
                    out[key] = raw
    except (IOError, OSError):
        pass
    return out


def write_profiles_ini(tb_root, profile_name=PROFILE_NAME):
    os.makedirs(tb_root, exist_ok=True)
    ini = ("[Profile0]\nName=default-release\nIsRelative=1\nPath=%s\nDefault=1\n\n"
           "[General]\nStartWithLastProfile=1\nVersion=2\n\n"
           "[Install%s]\nDefault=%s\nLocked=1\n" % (profile_name, INSTALL_HASH, profile_name))
    with open(os.path.join(tb_root, "profiles.ini"), "w") as f:
        f.write(ini)
    with open(os.path.join(tb_root, "installs.ini"), "w") as f:
        f.write("[%s]\nDefault=%s\nLocked=1\n" % (INSTALL_HASH, profile_name))


def create(home, account, server, extra_prefs=None, profile_name=PROFILE_NAME, wipe=True):
    """A fresh profile under ``<home>/.thunderbird``; returns the profile directory. Thunderbird must be closed."""
    tb_root = os.path.join(home, ".thunderbird")
    prof = os.path.join(tb_root, profile_name)
    if wipe and os.path.isdir(prof):
        shutil.rmtree(prof)
    os.makedirs(os.path.join(prof, "Mail", "Local Folders"), exist_ok=True)
    os.makedirs(os.path.join(prof, "ImapMail"), exist_ok=True)
    write_profiles_ini(tb_root, profile_name)
    prefs = dict(QUIET_PREFS)
    prefs.update(account_prefs(account, server))
    prefs.update(extra_prefs or {})
    write_prefs(os.path.join(prof, "prefs.js"), prefs)
    # an empty Local Folders account still needs its Trash and Outbox, as Thunderbird makes them
    for name in ("Trash", "Unsent Messages"):
        p = os.path.join(prof, "Mail", "Local Folders", name)
        if not os.path.exists(p):
            open(p, "w").close()
    return prof


ADDON_ID = "cuw-bridge@cuw.test"


def install_bridge(profile_dir):
    """Put the CUW Bridge add-on into the profile's extensions folder (built from ``addon/``), where Thunderbird
 installs it at start: no root and no enterprise policy needed. QUIET_PREFS enable sideloaded add-ons without a
 prompt (``extensions.autoDisableScopes`` 0). Returns {path, sha256}."""
    try:
        from . import build_xpi
    except ImportError:
        import build_xpi  # noqa: E402
    d = os.path.join(profile_dir, "extensions")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, ADDON_ID + ".xpi")
    return {"path": path, "sha256": build_xpi.build(path)}


SIDELOAD_PREFS = {"extensions.autoDisableScopes": 0, "extensions.enabledScopes": 15,
                  "xpinstall.signatures.required": False}


def set_prefs(path, updates):
    """Change or add some prefs in an existing prefs.js, keeping every other line as it is (Thunderbird closed)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except (IOError, OSError):
        lines = ["// Mozilla User Preferences", ""]
    left = dict(updates)
    out = []
    for line in lines:
        m = _PREF_RE.match(line)
        if m:
            key = json.loads('"%s"' % m.group(1))
            if key in left:
                out.append('user_pref(%s, %s);' % (json.dumps(key), _js_value(left.pop(key))))
                continue
        out.append(line)
    for k in sorted(left):
        out.append('user_pref(%s, %s);' % (json.dumps(k), _js_value(left[k])))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def default_profile_dir(home):
    """The profile Thunderbird starts with: the install's Default in profiles.ini, else the Default=1 profile."""
    tb_root = os.path.join(home, ".thunderbird")
    ini = os.path.join(tb_root, "profiles.ini")
    sections, cur = {}, None
    try:
        with open(ini) as f:
            for line in f:
                line = line.strip()
                if line.startswith("[") and line.endswith("]"):
                    cur = sections.setdefault(line[1:-1], {})
                elif cur is not None and "=" in line:
                    k, _, v = line.partition("=")
                    cur[k.strip()] = v.strip()
    except (IOError, OSError):
        return os.path.join(tb_root, PROFILE_NAME)
    for name, sec in sections.items():
        if name.startswith("Install") and sec.get("Default"):
            return os.path.join(tb_root, sec["Default"])
    for name, sec in sections.items():
        if name.startswith("Profile") and sec.get("Default") == "1" and sec.get("Path"):
            p = sec["Path"]
            return p if sec.get("IsRelative") == "0" else os.path.join(tb_root, p)
    return os.path.join(tb_root, PROFILE_NAME)


def imap_dir(profile_dir, host):
    return os.path.join(profile_dir, "ImapMail", host)


# == filter rules
FILTER_ACTIONS = ("Move to folder", "Copy to folder", "Change priority", "Delete", "Mark read", "Mark unread",
                  "Mark flagged", "Ignore thread", "Watch thread", "Forward", "Reply", "AddTag", "Stop execution",
                  "JunkScore", "Mark as starred")


def _q(s):
    return '"%s"' % str(s).replace("\\", "\\\\").replace('"', '\\"')


def write_filter_rules(path, filters):
    """filters: [{name, enabled, type, actions: [{action, value?}], condition}] in msgFilterRules.dat's text form,
 where condition is Thunderbird's own string, for example 'AND (subject,contains,discount)' or 'ALL'."""
    out = ['version="9"', 'logging="no"']
    for f in filters:
        out.append("name=%s" % _q(f["name"]))
        out.append('enabled="%s"' % ("yes" if f.get("enabled", True) else "no"))
        out.append('type="%d"' % int(f.get("type", 17)))
        for act in f["actions"]:
            out.append("action=%s" % _q(act["action"]))
            if act.get("value") not in (None, ""):
                out.append("actionValue=%s" % _q(act["value"]))
        out.append("condition=%s" % _q(f["condition"]))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")


def read_filter_rules(path):
    """msgFilterRules.dat to [{name, enabled, type, actions: [{action, value}], condition}]."""
    filters, cur = [], None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except (IOError, OSError):
        return []
    for line in lines:
        key, sep, val = line.partition("=")
        if not sep:
            continue
        val = val.strip()
        if val.startswith('"') and val.endswith('"'):
            val = val[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        if key == "name":
            cur = {"name": val, "enabled": True, "type": 17, "actions": [], "condition": ""}
            filters.append(cur)
        elif cur is None:
            continue
        elif key == "enabled":
            cur["enabled"] = val == "yes"
        elif key == "type":
            cur["type"] = int(val) if val.isdigit() else val
        elif key == "action":
            cur["actions"].append({"action": val, "value": None})
        elif key == "actionValue" and cur["actions"]:
            cur["actions"][-1]["value"] = val
        elif key == "condition":
            cur["condition"] = val
    return filters
