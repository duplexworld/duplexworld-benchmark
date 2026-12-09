# offline tests of the explore_files allowlist and runner (src/vm/app_ops/explore.py)
import os
import sys

import pytest

APP_OPS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vm", "app_ops")
if APP_OPS not in sys.path:
    sys.path.insert(0, APP_OPS)
import explore as ex  # noqa: E402

ALLOWED = [
    "pwd", "pwd -P", "cd", "cd ..", "cd Pictures", "cd 'My Pictures'", "ls", "ls -la", "ls -la Pictures",
    "ls -lhS --group-directories-first /home/user", "ls *.jpg", "find . -iname '*pita*'",
    "find /home/user -type f -name '*.jpg' -maxdepth 3", "find . ( -name a -o -name b ) -print",
    "find . -type d -empty", "stat a.jpg", "stat -c %s a.jpg", "file a.jpg",
    "file -b --mime-type a.jpg", "du -sh .", "du -d 1 -h", "wc -l a.txt", "basename /a/b.jpg .jpg",
    "basename -s .jpg /a/b.jpg", "dirname /a/b.jpg", "realpath ..", "realpath -m x/../y",
    "ls | grep -i pita", "ls -la | grep pita | wc -l", "ls | sort -r | head -5", "ls | tail -n 3", "ls | head -3",
    "ls | uniq -c", "find . | cut -d/ -f2 | sort -u", "ls | grep -e pita", "ls | grep -E 'a|b'", "ls | sort -k2 -n",
    "ls | wc -l", "ls | head -n5", "ls | grep -v '#x'",
]
REFUSED = [
    "", "   ", "cat a.txt", "less a.txt", "head a.txt", "tail -f a.txt", "grep pita a.txt", "ls | grep pita a.txt",
    "ls | head a.txt", "ls | sort a.txt", "ls | wc -l a.txt", "ls | sort -o out.txt", "rm x", "mv a b", "cp a b",
    "touch x", "mkdir x", "ls; rm x", "ls && rm x", "ls || rm x", "ls & rm x", "ls $(rm x)", "ls `rm x`",
    "ls ${HOME}", "ls $HOME", "ls > f", "ls >> f", "ls < f", "ls 2>&1", "ls 2> f", "echo hi", "bash -c ls",
    "/bin/ls", "./ls", "find . -delete", "find . -exec rm {} ;", "find . -exec rm {} +", "find . -fprint f",
    "find . -fls f", "find . -ok rm {} ;", "find . -name x -delete", "find . -newer a", "ls\nrm x", "ls | rm x",
    "ls | cd ..", "cd .. | ls", "cd a b", "pwd x", "ls |", "| ls", "ls || ", "ls -z", "ls --color=always --inc",
    "ls --recursiv", "ls (rm x)", "(rm x)", "ls <(rm x)", "grep -r x", "ls | grep -r x", "ls | grep -f patterns",
    "ls | grep --file=p x", "ls | grep -rn x", "tree", "tree -L 2 Pictures", "file -f list", "file -m magic a",
    "stat --file-system a", "du --files0-from=x", "wc --files0-from=x", "ls | sort --output=x",
    "ls | sort -T /tmp", "ls | head -c", "ls 'unclosed", "ls | xargs rm", "ls | tee f", "find . -name", "time ls",
    "FOO=1 ls", "ls #x ; rm y", "env ls", "sudo ls", "ls | awk 1", "ls | sed d", "ls | grep",
    "ls | grep a b", "cd -x", "du -X f", "ls | uniq in out",
]


@pytest.mark.parametrize("line", ALLOWED)
def test_allowed(line):
    ex.check_command(line)


@pytest.mark.parametrize("line", REFUSED)
def test_refused(line):
    with pytest.raises(ex.Refused) as e:
        ex.check_command(line)
    assert "pwd, cd, ls, find, stat" in str(e.value)


@pytest.fixture
def box(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Pictures" / "Brindlewick").mkdir(parents=True)
    (home / "Pictures" / "Brindlewick" / "pita_smallest.jpeg").write_bytes(b"x")
    (home / "Pictures" / "Brindlewick" / "other.png").write_bytes(b"y")
    monkeypatch.setattr(ex, "START_DIR", str(home))
    monkeypatch.setattr(ex, "STATE_DIR", str(tmp_path / "state"))
    return home


def out(r):
    return r["_detail"]["output"]


def test_ls_output_is_the_shell_text(box):
    r = ex.explore("ls Pictures/Brindlewick")
    assert out(r) == "other.png\npita_smallest.jpeg\n"
    assert r["summary"] == "Ran ls Pictures/Brindlewick in %s (2 lines)." % box


def test_cd_then_pwd(box):
    r = ex.explore("cd Pictures")
    assert out(r) == "" and r["summary"].endswith("now in %s." % (box / "Pictures"))
    assert out(ex.explore("pwd")) == "%s\n" % (box / "Pictures")
    ex.explore("cd ..")
    assert out(ex.explore("pwd")) == "%s\n" % box
    ex.explore("cd Pictures/Brindlewick")
    assert out(ex.explore("ls | grep -i PITA")) == "pita_smallest.jpeg\n"
    assert out(ex.explore("cd -")) == "%s\n" % box


def test_failed_cd_keeps_folder_and_prints_shell_error(box):
    r = ex.explore("cd nowhere")
    assert out(r) == "bash: cd: nowhere: No such file or directory\n"
    assert out(ex.explore("pwd")) == "%s\n" % box


def test_state_is_per_call_token(box, monkeypatch):
    class C:
        tok = "a" * 20
        current_auth = staticmethod(lambda: C.tok)
    monkeypatch.setattr(ex, "core", C)
    ex.explore("cd Pictures")
    C.tok = "b" * 20
    assert out(ex.explore("pwd")) == "%s\n" % box
    C.tok = "a" * 20
    assert out(ex.explore("pwd")) == "%s\n" % (box / "Pictures")


def test_cut_at_4000(box):
    (box / "big").mkdir()
    for i in range(400):
        (box / "big" / ("file_with_a_long_name_%04d.txt" % i)).write_text("")
    r = ex.explore("ls big")
    assert r["_detail"]["cut"] and out(r).endswith("[output cut at 4000 characters]")
    assert len(out(r)) < 4100


def test_timeout(box, monkeypatch):
    monkeypatch.setattr(ex, "TIMEOUT_S", 0.5)
    monkeypatch.setattr(ex, "check_command", lambda line: [["sleep"]])
    r = ex.explore("sleep 5")
    assert r["_detail"]["timed_out"] and "stopped after" in out(r)


def test_refusal_is_an_op_error(box):
    with pytest.raises(Exception) as e:
        ex.explore("rm x")
    assert "pwd, cd, ls" in str(e.value)


def test_the_harness_hands_the_output_to_the_agent_and_the_summary_cap_does_not_cut_it(world_root):
    """desktop is in output_passthrough: the agent's receipt carries _detail.output whole (4000 chars and more)."""
    import yaml
    from tau2.desktop.app_ops import load_world_ops

    spec = yaml.safe_load((world_root / "config" / "world.yaml").read_text())["desktop"]["app_ops"]
    wo = load_world_ops(world_root, spec)
    big = "x" * 4000
    payload = {"receipt": {"summary": "Ran ls in /home/user (1 line)."}, "detail": {"output": big, "returncode": 0}}
    got = wo.agent_receipt("explore_files", payload)
    assert got["output"] == big and "returncode" not in got


def test_the_harness_folder_is_not_the_users():
    """A line that names /home/user/.cuw is refused as not found, before it runs."""
    for line in ("ls -la /home/user/.cuw", "cd .cuw", "find / -path '*.cuw*'"):
        with pytest.raises(Exception) as e:
            ex.explore(line)
        assert "no such file or folder" in str(getattr(e.value, "message", e.value))
