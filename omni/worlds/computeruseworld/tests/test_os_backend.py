# offline tests of the os backend (src/vm/app_ops/os_desktop.py): files, trash, archives, permissions, gsettings, the terminal hook
import json
import os
import pty
import shlex
import stat
import subprocess
import sys
import tarfile
import time
import zipfile

import pytest

APP_OPS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vm", "app_ops")
if APP_OPS not in sys.path:
    sys.path.insert(0, APP_OPS)
import os_desktop as osd  # noqa: E402

CORE_CODES = {"bad_request", "unknown_op", "bad_argument", "busy", "not_found", "ambiguous", "too_large",
              "unavailable", "app_error", "timeout", "internal"}


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home" / "user"
    for d in ("Desktop", "Documents", "Downloads"):
        (h / d).mkdir(parents=True)
    old = osd.HOME
    osd.configure(str(h))
    yield h
    osd.configure(old)


def call(op, **args):
    out = json.loads(osd.run({"op": op, "args": args}))
    return out


def ok(op, **args):
    out = call(op, **args)
    assert out["status"] in ("ok", "running"), out
    assert out["receipt"]["summary"]
    return out["receipt"]


def err(op, **args):
    out = call(op, **args)
    assert out["status"] == "error", out
    assert out["error"]["code"] in CORE_CODES, out  # what the dispatcher accepts
    return out["error"]["reason"]


# ------------------------------------------------------------------ paths
def test_resolve_path_forms(home):
    assert osd.resolve_path("~/Desktop/a.txt") == str(home / "Desktop" / "a.txt")
    assert osd.resolve_path("Desktop/a.txt") == str(home / "Desktop" / "a.txt")
    assert osd.resolve_path("/tmp/x/../y") == "/tmp/y"
    assert osd.resolve_path("file:///tmp/a%20b") == "/tmp/a b"
    with pytest.raises(osd.AppOpError):
        osd.resolve_path("  ")


def test_expand_sources_glob_recursive(home):
    p = home / "Desktop" / "photos"
    (p / "a" / "b").mkdir(parents=True)
    for rel in ("x.jpg", "a/y.jpg", "a/b/z.jpg", "a/b/n.png"):
        (p / rel).write_text("1")
    got = osd.expand_sources(["~/Desktop/photos/**/*.jpg"])
    assert sorted(os.path.basename(g) for g in got) == ["x.jpg", "y.jpg", "z.jpg"]
    with pytest.raises(osd.AppOpError) as e:
        osd.expand_sources(["~/Desktop/photos/**/*.gif"])
    assert e.value.code == "not_found"


# ------------------------------------------------------------------ copy, move, folders
def test_copy_jpgs_into_folder_like_osworld_23393935(home):
    p = home / "Desktop" / "photos"
    (p / "vacation" / "hk").mkdir(parents=True)
    (p / "events").mkdir()
    (p / "vacation" / "hk" / "hk.jpg").write_bytes(b"j1")
    (p / "events" / "e.jpg").write_bytes(b"j2")
    (p / "events" / "keep.png").write_bytes(b"p")
    out = call("os.copy", sources=["~/Desktop/photos/**/*.jpg"], destination="~/Desktop/cpjpg")
    r = out["receipt"]
    assert out["detail"]["count"] == 2 and "count" not in r
    assert r["summary"] == "Copied the matching items into ~/Desktop/cpjpg."  # a pattern: no count
    assert sorted(os.listdir(home / "Desktop" / "cpjpg")) == ["e.jpg", "hk.jpg"]
    assert (p / "events" / "e.jpg").exists()  # copy keeps the source
    assert "e.jpg" not in r["summary"]  # receipts carry no names found on disk


def test_copy_single_to_new_name_and_exists(home):
    f = home / "file1"
    f.write_text("hello")
    for d in ("dir1", "dir2"):
        (home / d).mkdir()
    ok("os.copy", sources=["~/file1"], destination="~/dir1")
    ok("os.copy", sources=["file1"], destination="dir2/")
    assert (home / "dir1" / "file1").read_text() == "hello"
    assert (home / "dir2" / "file1").exists()
    assert err("os.copy", sources=["~/file1"], destination="~/dir1") == "exists"
    ok("os.copy", sources=["~/file1"], destination="~/dir1", overwrite=True)
    ok("os.copy", sources=["~/file1"], destination="~/Documents/renamed.txt")
    assert (home / "Documents" / "renamed.txt").read_text() == "hello"


def test_copy_folder_recursive_and_into_itself(home):
    src = home / "proj"
    (src / "sub").mkdir(parents=True)
    (src / "sub" / "a.txt").write_text("a")
    ok("os.copy", sources=["~/proj"], destination="~/backup")
    assert (home / "backup" / "sub" / "a.txt").read_text() == "a"
    assert err("os.copy", sources=["~/proj"], destination="~/proj/inner/") == "bad_argument"


def test_copy_name_collision_between_sources(home):
    (home / "a").mkdir()
    (home / "b").mkdir()
    (home / "a" / "x.txt").write_text("1")
    (home / "b" / "x.txt").write_text("2")
    assert err("os.copy", sources=["~/a/x.txt", "~/b/x.txt"], destination="~/out") == "exists"
    assert not (home / "out").exists()


def test_move_rename_and_into_folder(home):
    d = home / "Desktop" / "todo_list_Jan_1"
    d.mkdir()
    r = ok("os.move", sources=["~/Desktop/todo_list_Jan_1"], destination="~/Desktop/todo_list_Jan_2")
    assert r["summary"].startswith("Renamed todo_list_Jan_1 to todo_list_Jan_2")
    assert (home / "Desktop" / "todo_list_Jan_2").is_dir() and not d.exists()
    (home / "a.txt").write_text("a")
    (home / "b.txt").write_text("b")
    ok("os.move", sources=["~/a.txt", "~/b.txt"], destination="~/Documents/old")
    assert sorted(os.listdir(home / "Documents" / "old")) == ["a.txt", "b.txt"]


def test_destructive_guards(home):
    assert err("os.move", sources=["~"], destination="/tmp/elsewhere") == "permission_denied"
    assert err("os.trash", action="move_to_trash", paths=["/"]) == "permission_denied"
    assert err("os.set_permissions", paths=["~"], mode="777") == "permission_denied"


def test_create_folder(home):
    r = ok("os.create_folder", path="~/Documents/a/b/c")
    assert r["created"] is True and (home / "Documents" / "a" / "b" / "c").is_dir()
    assert ok("os.create_folder", path="~/Documents/a")["created"] is False
    (home / "f").write_text("x")
    assert err("os.create_folder", path="~/f") == "exists"


# ------------------------------------------------------------------ trash
def test_trash_and_restore_like_osworld_5ea617a3(home):
    f = home / "Desktop" / "poster party night.webp"
    f.write_bytes(b"img")
    ok("os.trash", action="move_to_trash", paths=["~/Desktop/poster party night.webp"])
    assert not f.exists()
    info = (home / ".local" / "share" / "Trash" / "info" / "poster party night.webp.trashinfo").read_text()
    assert "Path=%s/Desktop/poster%%20party%%20night.webp" % home in info
    assert "DeletionDate=" in info
    entries = osd.trash_entries()
    assert entries[0]["original_path"] == str(f)
    ok("os.trash", action="restore", paths=["poster party night.webp"])
    assert f.read_bytes() == b"img"
    assert osd.trash_entries() == []


def test_trash_collision_restore_by_path_and_exists(home):
    a = home / "Desktop" / "x.txt"
    b = home / "Documents" / "x.txt"
    a.write_text("desk")
    b.write_text("docs")
    ok("os.trash", action="move_to_trash", paths=["~/Desktop/x.txt", "~/Documents/x.txt"])
    names = sorted(e["name"] for e in osd.trash_entries())
    assert names == ["x.2.txt", "x.txt"]
    ok("os.trash", action="restore", paths=["~/Documents/x.txt"])
    assert b.read_text() == "docs" and not a.exists()
    a.write_text("new")
    assert err("os.trash", action="restore", paths=["~/Desktop/x.txt"]) == "exists"
    assert err("os.trash", action="restore", paths=["nothing.txt"]) == "not_found"
    out = call("os.trash", action="empty_trash", paths=[])
    assert out["detail"]["count"] == 1 and out["receipt"]["summary"] == "Emptied the trash."
    assert osd.trash_entries() == []


def test_delete_permanently(home):
    d = home / "Downloads" / "junk"
    d.mkdir()
    (d / "a").write_text("a")
    ok("os.trash", action="delete_permanently", paths=["~/Downloads/junk"])
    assert not d.exists() and osd.trash_entries() == []


# ------------------------------------------------------------------ archives
def test_zip_compress_and_extract(home):
    src = home / "Documents" / "report"
    (src / "img").mkdir(parents=True)
    (src / "a.txt").write_text("A")
    (src / "img" / "b.png").write_bytes(b"B")
    (home / "Documents" / "notes.txt").write_text("N")
    ok("os.archive", action="compress", paths=["~/Documents/report", "~/Documents/notes.txt"],
       archive="~/Desktop/bundle.zip")
    with zipfile.ZipFile(home / "Desktop" / "bundle.zip") as z:
        names = set(z.namelist())
    assert {"report/a.txt", "report/img/b.png", "notes.txt"} <= names
    mode = stat.S_IMODE(os.stat(home / "Desktop" / "bundle.zip").st_mode)
    assert mode & 0o044, oct(mode)  # not left at the temp file's 0600
    ok("os.archive", action="extract", archive="~/Desktop/bundle.zip", destination="~/Downloads/out")
    assert (home / "Downloads" / "out" / "report" / "img" / "b.png").read_bytes() == b"B"
    assert err("os.archive", action="extract", archive="~/Desktop/bundle.zip",
               destination="~/Downloads/out") == "exists"
    assert err("os.archive", action="compress", paths=["~/Documents/notes.txt"],
               archive="~/Desktop/bundle.zip") == "exists"


def test_targz_inside_source_folder_like_osworld_37887e8c(home):
    base = home / "test_files" / "old_files"
    base.mkdir(parents=True)
    for n in ("old_file1.txt", "old_file2.txt"):
        (base / n).write_text(n)
    ok("os.archive", action="compress", paths=["~/test_files/old_files/*"],
       archive="~/test_files/old_files/old_files.tar.gz")
    ok("os.trash", action="delete_permanently", paths=["~/test_files/old_files/old_file*.txt"])
    assert os.listdir(base) == ["old_files.tar.gz"]
    with tarfile.open(base / "old_files.tar.gz") as t:
        assert sorted(t.getnames()) == ["old_file1.txt", "old_file2.txt"]


def test_extract_refuses_unsafe_member(home):
    bad = home / "evil.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../escape.txt", "x")
    assert err("os.archive", action="extract", archive="~/evil.zip", destination="~/Downloads") == "bad_argument"
    assert not (home / "escape.txt").exists()


def test_archive_bad_extension(home):
    (home / "a").write_text("a")
    assert err("os.archive", action="compress", paths=["~/a"], archive="~/a.rar") == "bad_argument"


# ------------------------------------------------------------------ permissions
@pytest.mark.parametrize("mode,old,is_dir,new", [
    ("644", 0o755, False, 0o644),
    ("0755", 0o600, True, 0o755),
    ("u+x", 0o644, False, 0o744),
    ("go-w", 0o777, False, 0o755),
    ("a=rX", 0o700, True, 0o555),
    ("a=rX", 0o600, False, 0o444),
    ("u=rw,go=r", 0o777, False, 0o644),
])
def test_parse_mode(mode, old, is_dir, new):
    assert osd.parse_mode(mode)(old, is_dir) == new


def test_parse_mode_rejects_junk():
    with pytest.raises(osd.AppOpError):
        osd.parse_mode("rwx")


def test_set_permissions_files_only_like_osworld_4d117223(home):
    t = home / "testDir"
    (t / "subDir1").mkdir(parents=True)
    (t / "subDir2").mkdir()
    files = [t / "file1.txt", t / "subDir1" / "file2.txt", t / "subDir2" / "file3.txt"]
    for f, m in zip(files, (0o755, 0o644, 0o777)):
        f.write_text("x")
        os.chmod(f, m)
    out = call("os.set_permissions", paths=["~/testDir"], mode="644", recursive=True, apply_to="files")
    assert out["detail"]["count"] == 3
    assert out["receipt"]["summary"] == "Set the permissions 644 on the files in ~/testDir."
    assert all(stat.S_IMODE(os.stat(f).st_mode) == 0o644 for f in files)
    assert stat.S_IMODE(os.stat(t / "subDir1").st_mode) & 0o100  # folders untouched


# ------------------------------------------------------------------ gsettings (a fake gsettings on PATH)
FAKE_GSETTINGS = r'''#!/usr/bin/env python3
import json, os, sys
db = os.environ["FAKE_GS_DB"]
store = json.load(open(db)) if os.path.exists(db) else {}
schema = {"org.gnome.desktop.session idle-delay": ("type u", "uint32 300"),
          "org.gnome.desktop.notifications show-banners": ("type b", "true"),
          "org.gnome.desktop.interface color-scheme": ("enum", "'default'"),
          "org.gnome.shell favorite-apps": ("type as", "['a.desktop']"),
          "org.gnome.desktop.interface text-scaling-factor": ("range d 0.5 3.0", "1.0"),
          "org.gnome.desktop.interface clock-format": ("enum", "'24h'"),
          "org.gnome.desktop.background picture-uri": ("type s", "''"),
          "org.gnome.desktop.background picture-uri-dark": ("type s", "''"),
          "org.gnome.settings-daemon.plugins.power idle-dim": ("type b", "true")}
cmd, a = sys.argv[1], sys.argv[2:]
k = "%s %s" % (a[0], a[1])
if k not in schema:
    print("No such key", file=sys.stderr); sys.exit(1)
kind, default = schema[k]
if cmd == "range":
    print(kind); sys.exit(0)
if cmd == "get":
    print(store.get(k, default)); sys.exit(0)
if cmd == "reset":
    store.pop(k, None); json.dump(store, open(db, "w")); sys.exit(0)
if cmd == "set":
    v = a[2]
    if kind in ("type s", "enum") and not v.startswith("'"):
        v = "'%s'" % v  # as the real gsettings (measured on cuw): an unquoted word is taken as a string
    if kind == "type u":
        v = "uint32 " + v
    if kind == "type b" and v not in ("true", "false"):
        print("bad bool", file=sys.stderr); sys.exit(1)
    store[k] = v
    json.dump(store, open(db, "w")); sys.exit(0)
sys.exit(2)
'''


@pytest.fixture()
def fake_gsettings(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    g = bindir / "gsettings"
    g.write_text(FAKE_GSETTINGS.replace("/usr/bin/env python3", sys.executable))
    g.chmod(0o755)
    monkeypatch.setenv("PATH", "%s:%s" % (bindir, os.environ.get("PATH", "")))
    monkeypatch.setenv("FAKE_GS_DB", str(tmp_path / "gs.json"))
    return tmp_path / "gs.json"


def test_set_setting_values(home, fake_gsettings):
    ok("os.set_setting", schema="org.gnome.desktop.notifications", key="show-banners", value="false")
    ok("os.set_setting", schema="org.gnome.desktop.session", key="idle-delay", value="0")
    ok("os.set_setting", schema="org.gnome.desktop.interface", key="color-scheme", value="prefer-dark")
    ok("os.set_setting", schema="org.gnome.shell", key="favorite-apps",
       value="['thunderbird.desktop', 'google-chrome.desktop']")
    store = json.loads(fake_gsettings.read_text())
    assert store["org.gnome.desktop.notifications show-banners"] == "false"
    assert store["org.gnome.desktop.session idle-delay"] == "uint32 0"
    assert store["org.gnome.desktop.interface color-scheme"] == "'prefer-dark'"
    ok("os.set_setting", schema="org.gnome.desktop.session", key="idle-delay", value="", reset=True)
    assert "org.gnome.desktop.session idle-delay" not in json.loads(fake_gsettings.read_text())
    assert err("os.set_setting", schema="org.gnome.nope", key="x", value="1") == "not_found"
    assert err("os.set_setting", schema="org.gnome.desktop.notifications", key="show-banners",
               value="maybe") == "bad_argument"


def test_gvariant_same_reads_back_like_gsettings():
    # measured on cuw: set color-scheme prefer-dark reads back 'prefer-dark'; idle-delay 0 reads uint32 0
    assert osd.gvariant_same("'prefer-dark'", "prefer-dark", "enum")
    assert osd.gvariant_same("'prefer-dark'", "'prefer-dark'", "enum")
    assert osd.gvariant_same("uint32 0", "0", "type u")
    assert osd.gvariant_same("1.0", "1", "range d 0.5 3.0")
    assert osd.gvariant_same("['a.desktop', 'b.desktop']", '["a.desktop", "b.desktop"]', "type as")
    assert not osd.gvariant_same("'default'", "prefer-dark", "enum")
    assert not osd.gvariant_same("1.25", "1.5", "range d 0.5 3.0")


# ------------------------------------------------------------------ the terminal hook, on a real pty
def _spawn_shell(home):
    osd.install_hook()
    master, slave = pty.openpty()
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TERM": "dumb", "PS1": "$ "}
    p = subprocess.Popen(["bash", "--rcfile", str(home / ".bashrc"), "-i"], stdin=slave, stdout=slave,
                         stderr=slave, env=env, start_new_session=True, close_fds=True)
    os.close(slave)
    return p, master, None


def _drain(master):
    import select
    while True:
        r, _, _ = select.select([master], [], [], 0.05)
        if not r:
            return
        try:
            os.read(master, 65536)
        except OSError:
            return


@pytest.mark.skipif(not os.path.exists("/bin/bash"), reason="needs bash")
def test_bash_hook_records_exit_status_per_prompt(home):
    p, master, _ = _spawn_shell(home)
    try:
        status_dir = home / ".cache" / "cuw" / "term"
        deadline = time.time() + 10
        files = []
        while time.time() < deadline and not files:
            _drain(master)
            files = list(status_dir.glob("*.status")) if status_dir.exists() else []
            time.sleep(0.05)
        assert files, "the hook wrote no status file"
        tty = "/dev/" + files[0].name[:-len(".status")].replace("_", "/")
        st0 = osd.read_status(tty)
        assert st0["pid"] == p.pid and st0["exit"] == 0
        os.write(master, b"false\n")
        st = osd.wait_prompt(tty, p.pid, st0["count"], 5, time.time())
        _drain(master)
        assert st and st["exit"] == 1 and st["count"] == st0["count"] + 1
        os.write(master, b"(exit 7)\n")
        st2 = osd.wait_prompt(tty, p.pid, st["count"], 5, time.time())
        assert st2["exit"] == 7
        os.write(master, b"sleep 1.5\n")
        time.sleep(0.4)
        _drain(master)
        assert osd.shell_busy(p.pid) is True
        st3 = osd.wait_prompt(tty, p.pid, st2["count"], 5, time.time())
        assert st3["exit"] == 0 and osd.shell_busy(p.pid) is False
        cid = osd.command_id(tty, st3["count"])
        assert cid.endswith("@%d" % st3["count"])
    finally:
        p.kill()
        os.close(master)


@pytest.mark.skipif(not os.path.exists("/bin/bash"), reason="needs bash")
def test_command_status_answers_at_once_and_gives_up_on_a_command_that_never_ends(home):
    """A poll holds core's VM lock: it must not wait unless asked. A command still running GIVE_UP_S after it was
 typed (a server, a game window) gets a final receipt that says so, so the bridge's poll ends."""
    p, master, _ = _spawn_shell(home)
    try:
        status_dir = home / ".cache" / "cuw" / "term"
        deadline = time.time() + 10
        files = []
        while time.time() < deadline and not files:
            _drain(master)
            files = list(status_dir.glob("*.status")) if status_dir.exists() else []
            time.sleep(0.05)
        tty = "/dev/" + files[0].name[:-len(".status")].replace("_", "/")
        st0 = osd.read_status(tty)
        cid = osd.command_id(tty, st0["count"])
        started = time.time()
        os.write(master, b"sleep 30\n")
        time.sleep(0.4)
        _drain(master)
        spec = osd.poll_spec("os.command_status", cid, started)
        assert spec == {"op": "os.command_status", "args": {"command_id": cid, "since": round(started, 3)}}
        t0 = time.time()
        r = ok("os.command_status", **spec["args"])
        assert r["state"] == "running" and time.time() - t0 < 1.0  # no wait by default
        r = ok("os.command_status", command_id=cid, since=started - osd.GIVE_UP_S - 1)
        assert r["state"] == "completed" and r["command_state"] == "running" and "exit_status" not in r
        assert r["summary"].startswith("Still running after") and "terminal" in r["summary"]
        out = call("os.command_status", command_id=cid, since=started - osd.GIVE_UP_S - 1)
        assert out["status"] == "ok"  # the stand-alone runner, as core: not "running", so a poll stops
        os.write(master, b"\x03")  # Ctrl+C ends sleep; the next prompt carries its status
        st = osd.wait_prompt(tty, p.pid, st0["count"], 5, time.time())
        assert st and st["exit"] == 130
        out = call("os.command_status", command_id=cid, since=started - osd.GIVE_UP_S - 1)
        r = out["receipt"]
        # one bit for the agent, the exit status for the records
        assert r["state"] == "completed" and r["command_state"] == "failed" and "exit_status" not in r
        assert r["summary"] == "It finished and failed." and "130" not in json.dumps(r)
        assert out["detail"]["exit_status"] == 130
    finally:
        p.kill()
        os.close(master)


def test_poll_wait_caps_by_what_is_left_before_giving_up(monkeypatch):
    monkeypatch.setattr(osd, "GIVE_UP_S", 60.0)
    now = time.time()
    assert osd.poll_wait({}) == (0.0, False)
    assert osd.poll_wait({"wait_s": 99}) == (osd.MAX_WAIT_S, False)
    w, last = osd.poll_wait({"wait_s": 10, "since": now - 55})
    assert last is True and 4.0 < w <= 5.0
    assert osd.poll_wait({"wait_s": 10, "since": now - 30}) == (10.0, False)
    assert osd.poll_wait({"since": now - 61}) == (0.0, True)


def test_install_hook_is_idempotent(home):
    assert osd.install_hook() is True
    assert osd.install_hook() is False
    text = (home / ".bashrc").read_text()
    assert text.count("cuw terminal hook") == 1
    assert "set -g status off" in (home / ".config" / "cuw" / "tmux.conf").read_text()


def test_run_command_argument_checks(home):
    assert err("os.run_command", command="echo a\necho b") == "bad_argument"
    assert err("os.run_command", command="   ") == "bad_argument"
    assert err("os.run_command", command="x" * 3000) == "bad_argument"


# ------------------------------------------------------------------ small helpers, registry, runner
def test_find_text_spans():
    t = "54\nfoo 54 bar\n54"
    assert osd.find_text_spans(t, "54", "first") == [(0, 2)]
    assert osd.find_text_spans(t, "54", "last") == [(14, 16)]
    assert osd.find_text_spans(t, "54", "2") == [(7, 9)]
    assert len(osd.find_text_spans(t, "54", "all")) == 3
    assert osd.find_text_spans(t, "zz") == []


def test_rect_reply_clip_in_core_corner_form():
    r = osd.rect_reply([10, 10, 100, 20], "t", "x", clip=[0, 0, 50, 100])
    assert r["visible"] and r["rect"] == [10, 10, 110, 30] and r["visible_rect"] == [10, 10, 50, 30]
    assert r["center"] == [30, 20] and r["aim"] == [30, 20]
    r2 = osd.rect_reply([10, 200, 100, 20], "t", "x", clip=[0, 0, 50, 100])
    assert r2["visible"] is False and r2["reason"] == "off_screen"


def test_registry_and_runner():
    table = osd.register({})
    assert set(table) == set(osd.OPS)
    assert all(k.startswith("os.") for k in table)
    assert set(osd.AGENT_TOOLS.values()) <= set(osd.OPS)
    assert osd.MUTATING.isdisjoint(osd.READ_ONLY)
    assert set(osd.MUTATING) | set(osd.READ_ONLY) == set(osd.OPS)
    out = json.loads(osd.run('{"op": "os.nope"}'))
    assert out["status"] == "error" and out["error"]["code"] == "bad_argument"
    assert set(osd.SPECS) == set(osd.OPS)
    for name, (cls, args, optional, internal, long_running) in osd.SPECS.items():
        assert cls in ("mutating", "read", "view") and not set(args) & set(optional)
        assert internal == (name not in osd.AGENT_TOOLS.values())
    out = json.loads(osd.run("not json"))
    assert out["status"] == "error"


def test_snapshot_offline(home):
    (home / "Desktop" / "a.txt").write_text("hello")
    r = ok("os.snapshot", paths=["~/Desktop"], gsettings=[])
    entry = r["files"][str(home / "Desktop" / "a.txt")]
    assert entry["type"] == "file" and entry["size"] == 5 and len(entry["sha256"]) == 64
    assert r["trash"] == []


def test_registers_with_b01_core_when_present():
    """The VM loads every module through core.py: our ops must be in its table with the right shape."""
    core = osd.core_module()
    if core is None or not hasattr(core, "Dispatcher"):
        pytest.skip("core.py is not there yet")
    d = core.Dispatcher(autoload=False)
    assert osd.register_with_core(osd.SPECS, osd.OPS, core=type("C", (), {"op": staticmethod(d.op)})) == len(osd.SPECS)
    rows = {r["name"]: r for r in d.table()}
    assert rows["os.run_command"]["long_running"] is True and rows["os.locate"]["internal"] is True
    assert not d.missing_required().get("os")
    r = d.handle({"op": "os.trash", "args": {"action": "move_to_trash", "paths": ["/"]}})
    assert r["status"] == "failed" and r["error"]["code"] == "app_error" and r["effect"] == "unknown"
    r = d.handle({"op": "os.copy", "args": {"sources": ["/nonexistent/zz"], "destination": "/tmp/x"}})
    assert r["error"]["code"] == "not_found" and r["effect"] == "none"
    r = d.handle({"op": "os.copy", "args": {"sources": ["/x"], "destination": "/y", "bogus": 1}})
    assert r["error"]["code"] == "bad_argument"


def test_window_rect_takes_off_the_gtk_shadow_and_adds_the_wm_frame(monkeypatch):
    # measured on cuw: GNOME Terminal (client-side decorations) and a window with a native title bar
    info = {"0x1": ("  Absolute upper-left X:  234\n  Absolute upper-left Y:  33\n  Width: 786\n  Height: 533\n",
                    "_GTK_FRAME_EXTENTS(CARDINAL) = 26, 26, 23, 29\n_NET_FRAME_EXTENTS:  not found.\n"),
            "0x2": ("  Absolute upper-left X:  70\n  Absolute upper-left Y:  64\n  Width: 1850\n  Height: 1016\n",
                    "_GTK_FRAME_EXTENTS:  not found.\n_NET_FRAME_EXTENTS(CARDINAL) = 0, 0, 37, 0\n"),
            "0x3": ("  Absolute upper-left X:  0\n  Absolute upper-left Y:  0\n  Width: 10\n  Height: 10\n", "")}

    def fake_sh(argv, timeout=10.0, check=False, input_text=None, env=None):
        wid = argv[2]
        return 0, info[wid][0 if argv[0] == "xwininfo" else 1], ""
    monkeypatch.setattr(osd, "sh", fake_sh)
    assert osd.window_rect("0x1") == [260, 56, 734, 481]
    assert osd.window_rect("0x2") == [70, 27, 1850, 1053]
    assert osd.window_rect("0x3") == [0, 0, 10, 10]


def test_cover_check_reports_a_target_under_another_window(monkeypatch):
    wins = [{"id": "0x02000003", "pid": 10, "wm_class": "gjs.Gjs", "title": "@!0,0;BDHF"},
            {"id": "0x0220000a", "pid": 20, "wm_class": "gnome-terminal-server.Gnome-terminal", "title": "user@vm: ~"},
            {"id": "0x00600003", "pid": 30, "wm_class": "code.Code", "title": "a.py - Visual Studio Code"}]
    rects = {"0x02000003": [0, 0, 1920, 1080], "0x0220000a": [260, 56, 734, 481], "0x00600003": [70, 27, 900, 500]}
    monkeypatch.setattr(osd, "x11_windows", lambda: wins)
    monkeypatch.setattr(osd, "stacking_order", lambda: [0x02000003, 0x0220000a, 0x00600003])  # bottom to top
    monkeypatch.setattr(osd, "window_rect", lambda wid, viewable_only=False: rects[wid])
    term_text = osd.rect_reply([300, 100, 80, 18], "atspi", "terminal text 'x'")  # under VS Code
    r = osd.cover_check(term_text, owner_pids=[20])
    assert r["visible"] is False and r["reason"] == "covered" and r["covered_by"] == "a.py - Visual Studio Code"
    lower = osd.rect_reply([300, 520, 80, 18], "atspi", "terminal text 'y'")  # below VS Code's bottom edge
    assert osd.cover_check(lower, owner_pids=[20])["visible"] is True
    icon = osd.rect_reply([1833, 1037, 40, 17], "atspi", "'Home' in gjs")  # nothing above the desktop there
    assert osd.cover_check(icon, owner_pids=[10])["visible"] is True
    line = osd.rect_reply([451, 300, 800, 19], "bridge+atspi:cursor", "line 4 of a.py")
    assert osd.cover_check(line, owner_class="code.Code")["visible"] is True
    win = osd.rect_reply([260, 56, 734, 481], "xwininfo", "window 'user@vm: ~'")  # its centre is under VS Code
    assert osd.cover_check(win, owner_wid="0x0220000a")["reason"] == "covered"
    edge = osd.rect_reply([260, 56, 734, 481], "xwininfo", "window 'user@vm: ~'", aim=(0.99, 0.5))
    assert osd.cover_check(edge, owner_wid="0x0220000a")["visible"] is True


# ------------------------------------------------------------------ the terminal comes to the front (VM: no tmux)
def _fake_x11(monkeypatch, active="0x111"):
    calls = []

    def sh(argv, timeout=10.0, check=False, input_text=None, env=None):
        calls.append(list(argv))
        if argv[:2] == ["xdotool", "getactivewindow"]:
            return 0, str(int(active, 16)) + "\n", ""
        return 0, "", ""
    monkeypatch.setattr(osd, "sh", sh)
    monkeypatch.setattr(osd, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(osd.time, "sleep", lambda s: None)
    return calls


def test_typing_leaves_the_terminal_in_front_unless_asked_to_restore(monkeypatch):
    calls = _fake_x11(monkeypatch, active="0x111")
    fixed = []
    monkeypatch.setattr(osd, "fix_focus", lambda wid: fixed.append(wid))
    osd._type_x11("0x222", "ls", True)
    acts = [c for c in calls if c[:2] == ["xdotool", "windowactivate"]]
    assert acts == [["xdotool", "windowactivate", "--sync", str(0x222)]]  # the terminal only: it stays in front
    assert ["xdotool", "type", "--clearmodifiers", "--delay", "6", "--", "ls"] in calls and fixed == []
    calls.clear()
    osd._type_x11("0x222", "ls", True, restore=True)  # setup and tests: the window in front before gets it back
    acts = [c for c in calls if c[:2] == ["xdotool", "windowactivate"]]
    assert acts[-1] == ["xdotool", "windowactivate", "--sync", str(0x111)] and fixed == [str(0x111)]


def test_fix_focus_runs_the_fixer_of_the_windows_app(monkeypatch):
    monkeypatch.setattr(osd, "x11_windows", lambda: [
        {"id": "0x0300000a", "wm_class": "gnome-terminal-server.Gnome-terminal", "pid": 5, "desktop": 0},
        {"id": "0x00800003", "wm_class": "code.Code", "pid": 7, "desktop": 0}])
    seen = []
    monkeypatch.setattr(osd, "FOCUS_FIXERS", {"code.Code": lambda wid: seen.append(wid) or {"focused": True}})
    assert osd.fix_focus(str(0x00800003)) == {"focused": True} and seen == [0x00800003]
    assert osd.fix_focus("0x0300000a") is None and seen == [0x00800003]  # no fixer for the terminal
    monkeypatch.setattr(osd, "FOCUS_FIXERS", {"code.Code": lambda wid: 1 / 0})
    assert "error" in osd.fix_focus("0x00800003")  # never raises: the action itself is done



# ------------------------------------------------------------------ loop 2: labels, ids, D0, programs that never end
def test_set_setting_by_settings_label(home, fake_gsettings):
    """a setting named as the Settings app shows it; schema and key stay the expert form."""
    store = lambda: json.loads(fake_gsettings.read_text())  # noqa: E731
    r = ok("os.set_setting", setting="Large Text", value="on")
    assert store()["org.gnome.desktop.interface text-scaling-factor"] == "1.25" and r["summary"] == "Set Large Text."
    ok("os.set_setting", setting="large text", value="off")
    assert store()["org.gnome.desktop.interface text-scaling-factor"] == "1.0"
    ok("os.set_setting", setting="Screen Blank", value="5 minutes")
    assert store()["org.gnome.desktop.session idle-delay"] == "uint32 300"
    ok("os.set_setting", setting="Screen Blank", value="Never")
    assert store()["org.gnome.desktop.session idle-delay"] == "uint32 0"
    ok("os.set_setting", setting="Style", value="Dark")
    assert store()["org.gnome.desktop.interface color-scheme"] == "'prefer-dark'"
    ok("os.set_setting", setting="Do Not Disturb", value="on")
    assert store()["org.gnome.desktop.notifications show-banners"] == "false"
    ok("os.set_setting", setting="Time Format", value="AM / PM")
    assert store()["org.gnome.desktop.interface clock-format"] == "'12h'"
    ok("os.set_setting", setting="Dim Screen", value=False)
    assert store()["org.gnome.settings-daemon.plugins.power idle-dim"] == "false"
    pic = home / "Pictures" / "my wall.jpg"
    pic.parent.mkdir()
    pic.write_bytes(b"x")
    ok("os.set_setting", setting="Background", value="~/Pictures/my wall.jpg")
    uri = "'file://%s'" % str(pic).replace(" ", "%20")
    assert store()["org.gnome.desktop.background picture-uri"] == uri
    assert store()["org.gnome.desktop.background picture-uri-dark"] == uri
    ok("os.set_setting", setting="Screen Blank", value="", reset=True)
    assert "org.gnome.desktop.session idle-delay" not in store()
    assert err("os.set_setting", setting="Warp Drive", value="on") == "not_found"
    assert err("os.set_setting", setting="Large Text", value="maybe") == "bad_argument"
    assert err("os.set_setting", setting="Style", value="Purple") == "bad_argument"
    assert err("os.set_setting", setting="Screen Blank", value="soon") == "bad_argument"
    assert err("os.set_setting", setting="Background", value="~/Pictures/none.jpg") == "not_found"
    assert err("os.set_setting", setting="Large Text", schema="org.gnome.desktop.interface", value="on") == \
        "bad_argument"
    assert err("os.set_setting", value="1") == "bad_argument"  # neither setting nor schema


def test_every_settings_label_names_a_watched_or_known_key():
    for label, row in osd.SETTINGS_LABELS.items():
        assert label == osd._label_key(label) and row["kind"] in ("switch", "choice", "duration", "number", "uri")
        assert row["schema"].startswith("org.gnome.") and row["keys"] and row["panel"]


def test_command_ids_are_unique_without_the_hook():
    """without the status hook every command was 'pts_0@x'."""
    a = osd.command_id("/dev/pts/0", None, 1000.0)
    b = osd.command_id("/dev/pts/0", None, 1000.5)
    assert a != b and a.startswith("pts_0@x") and osd._CID.match(a) and osd._CID.match("pts_0@x")
    assert osd.command_id("/dev/pts/3", 7) == "pts_3@7"


def test_command_status_reads_a_timestamped_id(home, monkeypatch):
    monkeypatch.setattr(osd, "shell_on_tty", lambda tty: None)
    r = ok("os.command_status", command_id="pts_77@x1729350000123")
    assert r["state"] == "completed" and r["command_state"] == "finished" and "exit_status" not in r
    assert err("os.command_status", command_id="pts_77@y1") == "bad_argument"


@pytest.mark.parametrize("line", [
    "xdotool mousemove 900 500 click 1",
    "cd ~/Desktop && /usr/bin/xdotool key ctrl+s",
    "python3 -c 'import pyautogui; pyautogui.click(10, 10)'",
    "wmctrl -a Calc",
    "ydotool click 0xC0",
    "XTE 'mouseclick 1'",
    "sleep 1; xvkbd -text hi",
])
def test_gui_input_lines_are_refused(home, line):
    """(D0): the terminal is not a back door to mouse and keyboard input."""
    out = call("os.run_command", command=line)
    assert out["status"] == "error" and out["error"]["code"] == "bad_argument"
    assert out["error"]["message"].startswith(osd.GUI_INPUT_MARK)
    assert out.get("effect") == "none"


@pytest.mark.parametrize("line", ["cat xdotool-notes.txt", "ls ~/my_wmctrl_dir", "echo pyautogui.txt", "make test",
                                  "cat xdotool.txt", "git log --oneline", "grep -c WARN logs/build.log",
                                  "python3 -m pytest tests", "ls ~/xinputs", "pip show xlibs"])
def test_gui_input_guard_leaves_ordinary_lines_alone(line):
    assert osd.gui_input_program(line) is None


def _shell_tty(home, master):
    status_dir = home / ".cache" / "cuw" / "term"
    deadline = time.time() + 10
    files = []
    while time.time() < deadline and not files:
        _drain(master)
        files = list(status_dir.glob("*.status")) if status_dir.exists() else []
        time.sleep(0.05)
    assert files, "the hook wrote no status file"
    return "/dev/" + files[0].name[:-len(".status")].replace("_", "/")


@pytest.mark.skipif(not os.path.exists("/bin/bash"), reason="needs bash")
def test_program_state_tells_waiting_for_input_from_working(home, monkeypatch):
    """a program that waits for keys, or runs in a window it opened, will not end by itself, so the
 poll ends at once instead of holding the lane for GIVE_UP_S. A working program is left to the poll."""
    p, master, _ = _spawn_shell(home)
    try:
        tty = _shell_tty(home, master)
        st0 = osd.read_status(tty)
        os.write(master, b"sleep 30\n")
        time.sleep(0.6)
        _drain(master)
        assert osd.shell_busy(p.pid) and osd.program_state(p.pid, tty) is None
        fg = osd.foreground_pids(p.pid)
        assert fg
        monkeypatch.setattr(osd, "x11_windows", lambda: [{"id": "0x1", "pid": fg[0], "title": "Snake",
                                                          "wm_class": "pygame.pygame"}])
        assert osd.program_state(p.pid, tty) == {"state": "window", "title": "Snake"}
        monkeypatch.setattr(osd, "x11_windows", lambda: [])
        os.write(master, b"\x03")
        st1 = osd.wait_prompt(tty, p.pid, st0["count"], 5, time.time())
        assert st1
        os.write(master, b"cat\n")
        time.sleep(0.6)
        _drain(master)
        ps = osd.program_state(p.pid, tty)
        assert ps and ps["state"] == "waiting_for_input", ps
        cid = osd.command_id(tty, st1["count"])
        r = ok("os.command_status", command_id=cid, since=time.time() - 2)
        assert r["state"] == "completed" and r["command_state"] == "waiting_for_input" and "exit_status" not in r
        assert r["summary"] == "It is still running and waiting for input in the terminal."
        os.write(master, b"\x04")  # Ctrl+D ends cat
        st2 = osd.wait_prompt(tty, p.pid, st1["count"], 5, time.time())
        assert st2 and st2["exit"] == 0
        os.write(master, b"bash -c 'read -s x'\n")  # a password prompt: echo off
        time.sleep(0.6)
        _drain(master)
        ps = osd.program_state(p.pid, tty)
        assert ps and ps["state"] == "waiting_for_input" and ps["why"] == "echo off", ps
        os.write(master, b"secret\n")
        st3 = osd.wait_prompt(tty, p.pid, st2["count"], 5, time.time())
        assert st3 and st3["exit"] == 0 and osd.program_state(p.pid, tty) is None
    finally:
        p.kill()
        os.close(master)


# ------------------------------------------------------------------ loop 3: D0 routes, one bit, no side channels, budget
@pytest.mark.parametrize("line", [
    "python3 -c 'from Xlib.ext.xtest import fake_input'",  # python-xlib is in the VM image
    "python3 -c 'import Xlib.display'",
    "xdo''tool key ctrl+s",
    'x\\dotool click 1',
    '"xdo"tool mousemove 1 1',
    "xinput set-prop 9 'Device Enabled' 0",
    "echo -n x > /dev/uinput",
    "python3 -c 'import evdev'",
    "LD_PRELOAD=libXtst.so.6 ./a.out",
    "python3 -c 'import ctypes; ctypes.CDLL(\"libxdo.so.3\")'",
])
def test_gui_input_routes_found_in_loop_2_are_refused(home, line):
    """the Python route (Xlib.ext.xtest), quoting tricks and the uinput, evdev, XTest library routes."""
    assert osd.gui_input_program(line), line
    out = call("os.run_command", command=line)
    assert out["status"] == "error" and out["error"]["message"].startswith(osd.GUI_INPUT_MARK)


def test_finished_receipt_is_one_bit():
    """exit $(grep -c ...) must not read a number off the screen; the status is for the records."""
    for ec, state, words in ((0, "succeeded", "it finished and succeeded"), (14, "failed", "it finished and failed"),
                             (1, "failed", "it finished and failed"), (None, "finished", "it finished")):
        r = osd.finished_receipt("pts_1@3", ec, "Ran the command in the terminal")
        assert r["state"] == "completed" and r["command_state"] == state and r["_detail"] == {"exit_status": ec}
        assert r["summary"] == "Ran the command in the terminal; %s." % words
        assert "exit_status" not in r and (ec is None or str(ec) not in r["summary"])
    assert osd.finished_receipt("pts_1@3", 2)["summary"] == "It finished and failed."


def test_receipts_and_errors_carry_no_counts_or_places(home):
    """what a pattern matched and where trashed files came from are for the screen."""
    (home / "Desktop" / "a.txt").write_text("a")
    (home / "Documents" / "b.txt").write_text("b")
    r = ok("os.trash", action="move_to_trash", paths=["~/Desktop/*.txt", "~/Documents/b.txt"])
    assert r["summary"] == "Moved the matching items to the trash." and "count" not in r
    out = call("os.trash", action="restore", paths=["*.txt"])
    assert out["receipt"]["summary"] == "Restored the matching items from the trash."
    assert "Desktop" not in out["receipt"]["summary"] and out["detail"]["count"] == 2
    assert sorted(out["detail"]["to"]) == ["~/Desktop", "~/Documents"]
    r = ok("os.trash", action="move_to_trash", paths=["~/Desktop/a.txt"])
    assert r["summary"] == "Moved 1 item to the trash."  # named by the agent: the count tells it nothing new
    with pytest.raises(osd.AppOpError) as e:
        osd.sh(["sh", "-c", "echo secret-output >&2; exit 3"], check=True)
    assert e.value.message == "sh failed" and "secret" not in e.value.message
    assert e.value.extra["detail"]["output"] == "secret-output"
    out = call("os.archive", action="compress", archive="~/Desktop/x.zip", paths=["~/Documents/*.txt"])
    assert out["receipt"]["summary"] == "Compressed the matching items into ~/Desktop/x.zip."


def test_gsettings_errors_say_the_kind_of_value_not_gsettings_words(home, monkeypatch):
    calls = []

    def fake(args, timeout=8.0):
        calls.append(args)
        if args[0] == "range":
            return 0, "type b\n", ""
        if args[0] == "set":
            return 1, "", "0-4:expected value  The secret words of gsettings"
        return 0, "", ""
    monkeypatch.setattr(osd, "_gsettings", fake)
    out = call("os.set_setting", schema="org.gnome.desktop.a11y.applications", key="screen-reader-enabled",
               value="maybe")
    assert out["status"] == "error" and out["error"]["message"] == \
        "the setting does not take that value; it takes true or false"
    assert "secret" in out["error_detail"]  # the records keep gsettings' words


class _Ctx(object):
    def __init__(self, left):
        self.left = left

    def budget_s(self):
        return self.left


def test_an_op_under_core_keeps_inside_its_budget(home, monkeypatch):
    """a line that cannot be typed before OSWorld's 30 s kill is not started at all (busy, nothing
 typed), and sh never waits past the budget."""
    monkeypatch.setattr(osd, "find_desktop_terminal",
                        lambda: (_ for _ in ()).throw(AssertionError("no terminal is touched")))
    run = osd.with_budget(osd.op_run_command)
    with pytest.raises(osd.AppOpError) as e:
        run({"command": "echo " + "x" * 1500}, _Ctx(8.0))
    assert e.value.code == "busy" and e.value.effect == "none" and "nothing was typed" in e.value.message
    assert osd._DEADLINE[0] is None  # cleared after the op
    seen = {}

    def op(a):
        seen["left"] = osd.budget_left()
        t0 = time.time()
        rc, out, err = osd.sh(["sleep", "5"], timeout=30)
        seen["took"] = time.time() - t0
        seen["rc"] = rc
        return {"summary": "ok"}
    osd.with_budget(op)({}, _Ctx(2.5))
    assert seen["left"] <= 2.5 and seen["took"] < 2.5 and seen["rc"] == 124
    assert osd.with_budget(osd.op_copy).__doc__ == osd.op_copy.__doc__
    assert osd.with_budget(osd.op_copy).__module__ == osd.op_copy.__module__


def test_with_several_terminals_the_line_is_followed_where_it_landed(monkeypatch):
    """Loop 2 risk: GNOME Terminal's windows share one process, so the shell that gets a typed line is found after
 typing: its prompt count grew (it ended) or it turned busy (it runs); else the guess stands."""
    status = {"/dev/pts/1": {"count": 4, "exit": 0, "pid": 11}, "/dev/pts/2": {"count": 9, "exit": 0, "pid": 12}}
    busy = {11: False, 12: False}
    monkeypatch.setattr(osd, "read_status", lambda tty: dict(status[tty]))
    monkeypatch.setattr(osd, "shell_busy", lambda pid: busy[pid])
    before = osd.terminal_baseline([{"tty": "/dev/pts/1", "pid": 11}, {"tty": "/dev/pts/2", "pid": 12}])
    status["/dev/pts/2"]["count"] = 10  # the line ran and ended in the older terminal
    assert osd.which_terminal_got_it(before, "/dev/pts/1", settle_s=0.1) == "/dev/pts/2"
    status["/dev/pts/2"]["count"] = 9
    busy[11] = True  # the line is running in the guessed one
    assert osd.which_terminal_got_it(before, "/dev/pts/2", settle_s=0.1) == "/dev/pts/1"
    busy[11] = False
    t0 = time.time()
    assert osd.which_terminal_got_it(before, "/dev/pts/1", settle_s=0.2) == "/dev/pts/1"  # no sign: the guess
    assert time.time() - t0 < 1.0


def test_the_front_terminal_window_is_the_top_of_the_stack(monkeypatch):
    monkeypatch.setattr(osd, "terminal_windows", lambda: [{"id": "0x10"}, {"id": "0x20"}, {"id": "0x30"}])
    monkeypatch.setattr(osd, "stacking_order", lambda: [0x30, 0x99, 0x10, 0x20 + 0x1000])
    assert osd.front_terminal_window() == "0x10"
    monkeypatch.setattr(osd, "stacking_order", lambda: [])
    assert osd.front_terminal_window() == "0x30"


@pytest.mark.skipif(not os.path.exists("/bin/bash"), reason="needs bash")
def test_run_time_guard_stops_names_built_at_run_time_and_logs_them(home):
    """x$(echo do)tool and __import__('X' + 'lib') pass the line guard; in the desktop's shells the
 hook's stand-ins and import guard stop them and log a D0 event that os.snapshot reports."""
    osd.install_hook()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "TERM": "dumb"}
    line = "x$(echo do)tool key ctrl+s"
    assert osd.gui_input_program(line) is None  # the typed line does not name it
    p = subprocess.run(["bash", "--norc", "-c", ". %s; %s" % (osd.HOOK_PATH, line)], env=env, capture_output=True,
                       text=True, timeout=20)
    assert p.returncode == 126 and p.stderr.startswith("not allowed: GUI input: xdotool")
    py = "import json; __import__('X' + 'lib')"
    p = subprocess.run(["bash", "--norc", "-c", ". %s; python3 -c %s" % (osd.HOOK_PATH, shlex.quote(py))], env=env,
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 1 and "not allowed: GUI input: Xlib" in p.stderr
    p = subprocess.run(["bash", "--norc", "-c", ". %s; python3 -c 'import json; print(1)'" % osd.HOOK_PATH], env=env,
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 0 and p.stdout.strip() == "1"  # ordinary Python is untouched
    ev = osd.d0_events()
    assert [(e["kind"], e["name"]) for e in ev] == [("program", "xdotool"), ("module", "Xlib")]
    assert ok("os.snapshot", paths=["~/Desktop"])["d0_events"] == ev


# ------------------------------------------------------------------ fix a line typed into a running program
def test_a_line_typed_while_a_program_runs_gets_its_own_id_and_an_honest_receipt(home, monkeypatch):
    """ide_multi_2: a line typed during a build waited for the build's prompt and was told 'it finished and
 succeeded' under the build's id. Now it ends at once with its own id and says where the line went."""
    typed = []
    monkeypatch.setattr(osd, "find_desktop_terminal",
                        lambda: {"kind": "tmux", "tty": "/dev/pts/5", "pid": 99, "pane": "%1"})
    monkeypatch.setattr(osd, "deliver_line", lambda term, text, ctrl_c=False, restore=False: typed.append(text))
    monkeypatch.setattr(osd, "read_status", lambda tty: {"count": 7, "exit": 0, "pid": 99, "epoch": 0})
    monkeypatch.setattr(osd, "shell_busy", lambda pid: True)
    monkeypatch.setattr(osd, "wait_prompt", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no wait")))
    out = call("os.run_command", command="make build")
    r = out["receipt"]
    assert typed == ["make build"] and out["status"] == "ok"
    assert r["state"] == "completed" and r["command_state"] == "typed_into_program"
    assert r["summary"] == ("Typed the line into the program still running in the terminal; the program reads it, "
                            "or it runs as a new command when the program ends.")
    assert r["id"].startswith("pts_5@t") and r["id"] != osd.command_id("/dev/pts/5", 7)
    st = ok("os.command_status", command_id=r["id"])
    assert st == {"state": "completed", "command_state": "typed_into_program", "id": r["id"],
                  "summary": "The line went to the program that was running in the terminal; the program reads it, "
                             "or it runs as a new command when the program ends."}


def test_typed_ids_are_their_own_form():
    a, b = osd.typed_id("/dev/pts/2", 1000.0), osd.typed_id("/dev/pts/2", 1000.5)
    assert a != b and a.startswith("pts_2@t") and osd._CID.match(a)
    assert not osd._CID.match("pts_2@t")


def test_os_tools_take_a_relative_path_from_home_as_their_text_says(home):
    (home / "Documents" / "a.txt").write_text("a")
    ok("os.copy", sources=["Documents/a.txt"], destination="Desktop")
    assert (home / "Desktop" / "a.txt").read_text() == "a"
