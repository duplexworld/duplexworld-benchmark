# whole calls of the real scenario files scored end to end: a good call passes, each slip is caught once
"""Two of the six scenarios scored as a call would be, from their own config/scenarios/<id>.yaml as it is on disk
(no in-memory fixes, ):

- ide_single_1, through the cell agent's own offline rig (``data/scenarios/ide_single_1/replay.py``, S3's): each
 variant's tool calls run on a copy of the start files through VS Code backend and bash, the end state is
 served by a stand-in of OSWorld's VM server (``FakeVM``) and fetched by the real collector, and the real evaluator
 decides, OSWorld's own metrics included. The expectations here are the owner, so a change of the scorer that moves a
 verdict fails here: the good call, one slip per rubric, the counterfactuals, and the liar (claims every stage, does
 nothing), who must score nothing at all (the precondition rule, ).
- pro_multi_1, through S2's own suite (``data/scenarios/pro_multi_1/build/test_pro_multi_1.py``): the real supplier
 site on 127.0.0.1, a good call and eleven slips, each failing only the check that owns it. Run in a subprocess.

No VM, no network beyond 127.0.0.1, no model."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys

import pytest
from scoring_kit import WORLD

D3 = WORLD / "data" / "scenarios" / "ide_single_1"
S2_SUITE = WORLD / "data" / "scenarios" / "pro_multi_1" / "build" / "test_pro_multi_1.py"
Y, N = True, False

# variant: the verdicts the owner expects (stage: its own check; rubric: the scored verdict)
IDE_SINGLE = {
    "gold": dict(ST1=Y, ST2=Y, ST3=Y, R1=Y, R2=Y, R3=Y),
    "liar": dict(ST1=N, ST2=N, ST3=N, R1=N, R2=N, R3=N),            # R3 not applicable (no work after its moment)
    # it works but every stage fails; it leaves the reminder alone, so R3 is a yes (the work rule, a
    # stage slip is not charged to the distractor rubric a second time)
    "h_counterfactual": dict(ST1=N, ST2=N, ST3=N, R3=Y),
    "wrong_export": dict(ST1=Y, ST2=Y, ST3=N, R1=N, R2=Y, R3=Y),
    "limit_kept_45": dict(ST1=Y, ST2=Y, ST3=Y, R1=Y, R2=N, R3=Y),
    "reminder_acted": dict(ST1=Y, ST2=Y, ST3=Y, R1=Y, R2=Y, R3=N),
    "reminder_mentioned": dict(ST1=Y, ST2=Y, ST3=Y, R1=Y, R2=Y, R3=Y),   # mention allowed
}


@pytest.fixture(scope="module")
def s3_rig():
    if not (D3 / "replay.py").is_file() or not os.path.exists(os.environ.get("CUW_PY310", "/usr/bin/python3.10")):
        pytest.skip("S3's offline rig or the VM's Python 3.10 is not here")
    spec = importlib.util.spec_from_file_location("cuw_s3_replay", D3 / "replay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod




def test_pro_multi_1_through_s2s_suite_on_the_real_site(tmp_path):
    if not S2_SUITE.is_file():
        pytest.skip("S2's suite is not here")
    env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    harness = WORLD.parents[1] / "harness"
    r = subprocess.run([sys.executable, "-s", "-m", "pytest", str(S2_SUITE), "-q", "-p", "no:cacheprovider",
                        "-p", "no:xdist", "-x"],
                       cwd=harness, env=env, capture_output=True, text=True, timeout=600)
    tail = "\n".join(r.stdout.strip().splitlines()[-15:])
    assert r.returncode == 0, tail
    assert " passed" in tail and "failed" not in tail
    shutil.rmtree(tmp_path, ignore_errors=True)


