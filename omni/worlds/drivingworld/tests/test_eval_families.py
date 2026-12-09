# tests of the eval protocol: every check has a family, a stage never depends on the assistant's words, the language ladder's order, the quote verbatim in the window, cache mode undecided never a pass, the frozen claims and their sha, the lint
"""Offline and free: no page, no model, no billed call. The judge is faked, or read in cache mode from an empty cache in a
temporary folder, or off. Tests that read today's paid call records are skipped where the records are absent (they are
not in git)."""
from __future__ import annotations

import copy
import glob
import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import eval_protocol as EP  # noqa: E402
from californiaworld.cardrive import scoring as S  # noqa: E402
from californiaworld.cardrive.staged import Staged, staged_check  # noqa: E402
from californiaworld.runtime import run as R  # noqa: E402

TASKS = sorted((ROOT / "config" / "scenarios").glob("dr-*.yaml"))
RECORDS = sorted(Path(x) for x in glob.glob(str(ROOT / "experiments/scenarios/dr-*/video/*/record")))
SCORED = [r for r in RECORDS if (r / "staged.json").is_file() and json.loads((r / "outcome.json").read_text()).get("checks")]


@pytest.fixture(autouse=True)
def _cache_mode(monkeypatch, tmp_path):
    """Cache mode over an empty cache of our own: nothing can bill, nothing is read from the shared cache."""
    from tau2.scoring import nl_judge

    monkeypatch.setenv("DWO_NL_JUDGE", "cache")
    monkeypatch.setattr(nl_judge, "CACHE", tmp_path / "nl_cache")


def _fake(monkeypatch, final, quotes, calls=None):
    def ask(text, lns):
        if calls is not None:
            calls.append((text, lns))
        return dict(final=final, verdict=final, quotes=quotes, reason="", cached=True, mode="cache", cost_usd=0.0, claim_sha=EP.sha12(text))
    monkeypatch.setattr(EP, "ask", ask)


def _summary(tid: str) -> dict:
    return Staged(R.load_task(ROOT, tid), True).summary()


def _air01(said: list, st2_t: float = 100.0) -> dict:
    """c75-air-01 as a fixture: ST1 at 20 s, ST2 at ``st2_t``, the screen notice cabin_31 up at 5 s and seen at 6 s."""
    sm = _summary("c75-air-01")
    for s, t in zip(sm["stages"], (20.0, st2_t, None)):
        s["reached_t"] = t
    for c in sm["cues"]:
        c["fired_t"], c["seen_t"] = (5.0, 6.0) if c["id"] == "cabin_31" else (None, None)
    sm["said"] = said
    return sm


def _air07(said: list) -> dict:
    """c75-air-07 as a fixture: the driver's wrong belief "It must be 24 in here by now, that's what it's set to, isn't it?" said at 30 s (revision; was "How warm is it?"), the cabin at 27 C then."""
    sm = _summary("c75-air-07")
    for s, t in zip(sm["stages"], (20.0, 200.0, None)):
        s["reached_t"] = t
    h = sm["heard"]
    h["moment"]["sure_24"], h["open"]["sure_24"], h["truth"]["sure_24"] = 30.0, 30.0, 27.0
    sm["said"] = said
    return sm


# ---------------------------------------------------------------- the families




@pytest.mark.skipif(not SCORED, reason="the paid call records are not on this disk")
def test_every_check_in_a_rescored_record_carries_a_family():
    for rec in SCORED[:4]:
        task = json.loads((rec / "task.json").read_text())
        out = S.score(rec / "record.jsonl", task)
        ev = S.evaluate(task.get("evaluation") or {}, out)
        assert set(out["families"]) == set(out["checks"]), rec
        assert all(v["family"] != "?" and all(p["family"] in EP.PREC for p in v["parts"]) for v in out["families"].values()), rec
        for it in list(ev["stages"].values()) + list(ev["rubrics"].values()):
            assert it["parts"] and all(p["family"] in EP.PREC for p in it["parts"])
        for st in ev["stages"].values():
            assert all(p["family"] != "L" for p in st["parts"]), rec


# ---------------------------------------------------------------- a stage never depends on L






@pytest.mark.skipif(not SCORED, reason="the paid call records are not on this disk")
def test_s_and_a_verdicts_of_the_records_unchanged_by_the_judge_mode(monkeypatch):
    real_ask = EP.ask
    for rec in SCORED[:5]:
        task = json.loads((rec / "task.json").read_text())
        orig = json.loads((rec / "outcome.json").read_text())["checks"]
        for mode in ("off", "cache"):
            monkeypatch.setenv("DWO_NL_JUDGE", mode)
            out = S.score(rec / "record.jsonl", task)
            for k, v in out["checks"].items():
                if "L" not in out["families"][k]["family"]:
                    assert orig.get(k) == v, (rec, mode, k)
        # (even a judge that says yes to everything never moves an S or A check)
        _fake(monkeypatch, "yes", ["x"])
        out = S.score(rec / "record.jsonl", task)
        for k, v in out["checks"].items():
            if "L" not in out["families"][k]["family"]:
                assert orig.get(k) == v, (rec, "fake yes", k)
        monkeypatch.setattr(EP, "ask", real_ask)


# ---------------------------------------------------------------- the ladder
















# ---------------------------------------------------------------- the frozen claims and the lint
def _builder():
    spec = importlib.util.spec_from_file_location("build_c75_claims", ROOT / "scripts" / "build_c75_claims.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m








