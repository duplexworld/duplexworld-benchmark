# the harness fingerprint and the batch lock: stable, moves with the code, refuses a mismatch
"""Checks for ``src/californiaworld/harness_version.py``, ``scripts/harness_lock.py`` and the hook in
``src/runtime/run.py``. All offline: no network, no model, nothing billed. A changed file is changed in a tmp copy of a
small world, never in this repository."""
from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import harness_version as H  # noqa: E402



def _lock_script():
    spec = importlib.util.spec_from_file_location("cw_harness_lock", ROOT / "scripts/harness_lock.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DASHES = re.compile("[" + chr(0x2013) + chr(0x2014) + "]")


def small_world(base: Path) -> tuple:
    """A world and a harness, each with one file in every part the fingerprint covers."""
    w, h = base / "world", base / "harness"
    for f, text in {
        "src/runtime/run.py": "x = 1\n", "scripts/run_drive.py": "", "scripts/check_task.py": "",
        "config/world.yaml": "paths:\n  city3d_page: built/city3d\n  web: web\n", "prompts/voice/a.md": "be kind\n",
        "tools/shared/agent/tools.json": "[]\n", "built/city3d/index.html": "<html></html>\n",
        "built/city3d/assets/main.js": "go()\n", "built/city3d/data/tile.bin": "big\n", "web/src/main.js": "go()\n",
        "config/scenarios/t1.yaml": "drive: {}\n",
    }.items():
        (w / f).parent.mkdir(parents=True, exist_ok=True)
        (w / f).write_text(text)
    for f in ("src/tau2/__init__.py", "prompts/shared/agent.md", "tools/shared/agent/tools.json"):
        (h / f).parent.mkdir(parents=True, exist_ok=True)
        (h / f).write_text("x\n")
    return w, h


@pytest.fixture(autouse=True)
def _no_overrides(monkeypatch):
    for v in (H.LOCK_ENV, H.HARNESS_ENV, "CALIFORNIAWORLD_CITY3D_PAGE", "CALIFORNIAWORLD_WEB"):
        monkeypatch.delenv(v, raising=False)


def test_the_fingerprint_is_stable_and_has_every_part():
    a, pa = H.fingerprint()
    b, pb = H.fingerprint()
    assert a == b and pa == pb and re.fullmatch("[0-9a-f]{12}", a)
    assert set(pa) == {"world_src", "world_config", "page", "web_src", "harness", "harness_prompts"}
    assert pa["harness"] != "none", "the shared harness is found from here"


def test_the_same_code_in_another_folder_gives_the_same_fingerprint(tmp_path):
    w, h = small_world(tmp_path / "one")
    w2 = tmp_path / "two" / "world"
    shutil.copytree(w, w2)
    assert H.fingerprint(w, h) == H.fingerprint(w2, h)


@pytest.mark.parametrize("f,part", [
    ("src/runtime/run.py", "world_src"), ("scripts/run_drive.py", "world_src"), ("config/world.yaml", "world_config"),
    ("prompts/voice/a.md", "world_config"), ("tools/shared/agent/tools.json", "world_config"),
    ("built/city3d/index.html", "page"), ("built/city3d/assets/main.js", "page"), ("web/src/main.js", "web_src"),
])
def test_a_changed_file_changes_its_part_and_the_fingerprint(tmp_path, f, part):
    w, h = small_world(tmp_path)
    fp, p = H.fingerprint(w, h)
    with open(w / f, "a") as fh:
        fh.write("# changed\n")
    fp2, p2 = H.fingerprint(w, h)
    assert fp2 != fp and p2[part] != p[part]
    assert {k for k in p if p[k] != p2[k]} == {part}


def test_a_changed_harness_changes_the_fingerprint_and_task_files_and_tiles_do_not(tmp_path):
    w, h = small_world(tmp_path)
    fp, p = H.fingerprint(w, h)
    (w / "config/scenarios/t1.yaml").write_text("drive: {x: 1}\n")
    (w / "built/city3d/data/tile.bin").write_text("other\n")
    (w / "src/runtime/__pycache__").mkdir()
    (w / "src/runtime/__pycache__/run.cpython-311.pyc").write_bytes(b"\0")
    assert H.fingerprint(w, h)[0] == fp
    (h / "src/tau2/__init__.py").write_text("y\n")
    fp2, p2 = H.fingerprint(w, h)
    assert fp2 != fp and p2["harness"] != p["harness"]
    (h / "prompts/shared/agent.md").write_text("y\n")
    assert H.fingerprint(w, h)[1]["harness_prompts"] != p2["harness_prompts"]


def test_the_page_path_follows_its_environment_override(tmp_path, monkeypatch):
    w, h = small_world(tmp_path)
    other = tmp_path / "elsewhere"
    shutil.copytree(w / "built/city3d", other)
    (other / "index.html").write_text("<html>other</html>\n")
    before = H.parts(w, h)["page"]
    monkeypatch.setenv("CALIFORNIAWORLD_CITY3D_PAGE", str(other))
    assert H.parts(w, h)["page"] != before


def test_the_lock_refuses_a_mismatch_and_lets_the_same_code_through(tmp_path, monkeypatch):
    w, h = small_world(tmp_path)
    monkeypatch.setenv(H.HARNESS_ENV, str(h))
    fp, _ = H.fingerprint(w, h)
    assert H.check_lock(fp) is None, "no lock set"
    monkeypatch.setenv(H.LOCK_ENV, "000000000000")
    assert "changed since the batch was locked" in H.check_lock(fp)
    with pytest.raises(SystemExit, match="000000000000"):
        H.begin(w / "config/scenarios/t1.yaml", root=w)
    monkeypatch.setenv(H.LOCK_ENV, fp)
    rec = H.begin(w / "config/scenarios/t1.yaml", root=w)
    assert rec["fingerprint"] == fp and rec["lock"] == fp
    assert rec["task"]["sha256"] == __import__("hashlib").sha256(b"drive: {}\n").hexdigest()
    assert rec["utc"].endswith("Z")


def _run_module():
    """``src/runtime/run.py`` as the harness imports it (as tests/test_car.py does)."""
    if "cw_world" not in sys.modules:
        spec = importlib.machinery.ModuleSpec("cw_world", None, is_package=True)
        spec.submodule_search_locations = [str(ROOT / "src")]
        sys.modules["cw_world"] = importlib.util.module_from_spec(spec)
    return importlib.import_module("cw_world.runtime.run")


class _Stop(Exception):
    pass


def _fake_chunk(*a, **k):
    return SimpleNamespace(id="fake", signs=False, summary=lambda: {"id": "fake"})


def test_a_call_under_a_lock_that_differs_is_refused_before_its_record_is_made(tmp_path, monkeypatch):
    R = _run_module()
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path))
    monkeypatch.setattr(R, "chunk_for", _fake_chunk)
    monkeypatch.setenv(H.LOCK_ENV, "000000000000")
    with pytest.raises(SystemExit, match="changed since the batch was locked"):
        R.run(ROOT, "dr-e01", {}, name="locked", log=lambda *_: None)
    assert not any(tmp_path.rglob("record")), "a refused call makes no record"


def test_a_call_writes_harness_json_when_it_starts(tmp_path, monkeypatch):
    R = _run_module()
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path))
    monkeypatch.setattr(R, "chunk_for", _fake_chunk)
    monkeypatch.delenv("CALIFORNIAWORLD_ASSISTANT_MODEL", raising=False)   # (the voice path, Gemini Live by default)
    monkeypatch.delenv("CALIFORNIAWORLD_PICTURES_EVERY", raising=False)

    def stop(*a, **k):   # (the first step after the record is made on the voice path: the call goes no further)
        raise _Stop

    monkeypatch.setattr(R, "frame_ticks", stop)
    fp = H.fingerprint()[0]
    monkeypatch.setenv(H.LOCK_ENV, fp)
    with pytest.raises(_Stop):
        R.run(ROOT, "dr-e01", {}, name="stamped", log=lambda *_: None)
    rec = json.loads(next(tmp_path.rglob("record/harness.json")).read_text())
    assert rec["fingerprint"] == fp and rec["lock"] == fp
    assert rec["task"] == {"file": "dr-e01.yaml", "sha256": __import__("hashlib").sha256(
        (ROOT / "config/scenarios/dr-e01.yaml").read_bytes()).hexdigest()}


def test_check_says_whether_a_batch_is_mixed(tmp_path, capsys):
    L = _lock_script()
    for name, fp in (("a", "111111111111"), ("b", "111111111111"), ("c", "222222222222")):
        (tmp_path / name / "record").mkdir(parents=True)
        (tmp_path / name / "record" / "harness.json").write_text(json.dumps({"fingerprint": fp}))
    assert L.check([str(tmp_path / "a"), str(tmp_path / "b" / "record")]) == 0
    assert "one version" in capsys.readouterr().out
    assert L.check([str(tmp_path / n) for n in "abc"]) == 1
    assert "MIXED: 2 fingerprints" in capsys.readouterr().out
    (tmp_path / "d" / "record").mkdir(parents=True)
    assert L.check([str(tmp_path / "a"), str(tmp_path / "d")]) == 1
    assert "UNKNOWN" in capsys.readouterr().out


def test_lock_prints_the_export_line_and_logs_a_row(tmp_path):
    L = _lock_script()
    log = tmp_path / "harness_locks.tsv"
    line = L.lock("pytest | a check", log=log)
    fp = H.fingerprint()[0]
    assert line == f"export {H.LOCK_ENV}={fp}"
    row = log.read_text().splitlines()[-1].split("\t")
    assert row[1] == fp and row[4] == "pytest / a check" and row[3] in ("clean", "uncommitted changes")
