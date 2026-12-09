import json
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import upgrade_records as U  # noqa: E402

TABLE = {
    "shared.json": {"world": "shared", "tokens": {"silence_policy_2026-11-09": "silence_policy"}},
    "demo.json": {"world": "demo",
                  "task_ids": {"demo_v4_e01_x": "demo_e01_x", "demo_v4_e01_x_b": "demo_e01_xb"},
                  "files": {"record/v3.json": "record/task_cues.json"},
                  "tokens": {"v3_cue": "cue", "demo-v3": "demo"}},
}
EVENTS = ('{"kind": "v3_cue", "task": "demo_v4_e01_x", "policy": "silence_policy_2026-11-09", "x": "v3_cue_said"}\n'
          '{"format": "demo-v3", "other": "task demo_v4_e01_x_b and xv3_cue and demo_v4_e01_xy"}\n')


def make(tmp: Path, name="demo_v4_e01_x_1", tar=False) -> Path:
    rd = tmp / "renames"; rd.mkdir(exist_ok=True)
    for f, d in TABLE.items():
        (rd / f).write_text(json.dumps(d))
    call = tmp / "calls" / "demo_v4_e01_x" / name
    rec = call / "record"; rec.mkdir(parents=True)
    (rec / "events.jsonl").write_text(EVENTS)
    (rec / "v3.json").write_text('{"format": "demo-v3"}')
    (rec / "audio.bin").write_bytes(b"v3_cue")
    if tar:
        with tarfile.open(call / "record.tar", "w") as t:
            for n in ("record/events.jsonl", "record/audio.bin", "record/v3.json"):
                p = call / n
                t.add(p, arcname=n)
        for p in list(rec.iterdir()):
            p.unlink()
        rec.rmdir()
    return call


def run(tmp, *extra):
    return U.main(["demo", str(tmp / "calls"), "--renames-dir", str(tmp / "renames"), *extra])


def test_converts_folder_files_and_tokens(tmp_path):
    make(tmp_path)
    assert run(tmp_path) == 0
    new = tmp_path / "calls" / "demo_v4_e01_x" / "demo_e01_x_1"
    assert not (tmp_path / "calls" / "demo_v4_e01_x" / "demo_v4_e01_x_1").exists()
    rec = new / "record"
    assert not (rec / "v3.json").exists() and (rec / "task_cues.json").read_text() == '{"format": "demo"}'
    ev = (rec / "events.jsonl").read_text()
    assert '"kind": "cue"' in ev and "silence_policy_2026-11-09" not in ev and '"policy": "silence_policy"' in ev
    # whole tokens only: longer words untouched, longest id first, binary file untouched
    assert "xv3_cue" in ev and "demo_v4_e01_xy" in ev and "demo_e01_xb" in ev and '"x": "v3_cue_said"' in ev
    assert (rec / "audio.bin").read_bytes() == b"v3_cue"


def test_dry_run_changes_nothing(tmp_path, capsys):
    call = make(tmp_path)
    before = (call / "record" / "events.jsonl").read_text()
    assert run(tmp_path, "--dry-run") == 0
    assert (call / "record" / "events.jsonl").read_text() == before and (call / "record" / "v3.json").exists()
    assert "would change" in capsys.readouterr().out


def test_idempotent(tmp_path):
    make(tmp_path)
    run(tmp_path)
    snap = {p.relative_to(tmp_path): p.read_bytes() for p in (tmp_path / "calls").rglob("*") if p.is_file()}
    run(tmp_path)
    again = {p.relative_to(tmp_path): p.read_bytes() for p in (tmp_path / "calls").rglob("*") if p.is_file()}
    assert snap == again


def test_record_tar_keeps_member_order(tmp_path):
    call = make(tmp_path, tar=True)
    with tarfile.open(call / "record.tar") as t:
        order = [m.name for m in t.getmembers()]
    run(tmp_path)
    new = tmp_path / "calls" / "demo_v4_e01_x" / "demo_e01_x_1"
    with tarfile.open(new / "record.tar") as t:
        names = [m.name for m in t.getmembers()]
        ev = t.extractfile("record/events.jsonl").read().decode()
        assert t.extractfile("record/audio.bin").read() == b"v3_cue"
    assert names == [n.replace("v3.json", "task_cues.json") for n in order]
    assert '"kind": "cue"' in ev and "demo_v4_e01_x\"" not in ev
    run(tmp_path)  # second run: nothing changes
    with tarfile.open(new / "record.tar") as t:
        assert t.extractfile("record/events.jsonl").read().decode() == ev


def test_table_that_would_chain_is_refused(tmp_path):
    import pytest
    (tmp_path / "shared.json").write_text(json.dumps({"tokens": {"a_v1": "a_v1 again"}}))
    with pytest.raises(SystemExit):
        U.load_table("none", tmp_path)
