"""Run with python -m unittest discover -s omni/tools/paper_runs."""
import json
import tempfile
import unittest
from pathlib import Path

from paper_runs import ped_clock_fair


class RecordedStopTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.script = {"places": [{"id": k, "stand": {"xz": [x, 0]}}
                                  for k, x in (("near", 10), ("far", 20))],
                       "stages": [{"id": key, "stop": "near"} for key in ("ST1", "ST2", "ST3")]}
        self.stages = [dict(id=s["id"], stop="near", requested_t=i, passed=(i < 2))
                       for i, s in enumerate(self.script["stages"])]
        self.stages[-1]["stop"] = "far"
        # From x=0 to x=5 is exactly half of the way to near, a quarter to far.
        track = [{"t": 2, "x": 0, "z": 0}, {"t": 3, "x": 5, "z": 0}]
        (self.root / "track.jsonl").write_text("".join(json.dumps(p) + "\n" for p in track))

    def grade(self, *, change=None, **kwargs):
        (self.root / "task.yaml").write_text(json.dumps(self.script))
        (self.root / "stages.json").write_text(json.dumps({"stages": self.stages}))
        metrics = {"stages": [dict(s) for s in self.stages],
                   "summary": {"pass_task": False, "stages_passed": sum(s["passed"] for s in self.stages)}}
        if change is not None:
            change(metrics)
        return ped_clock_fair(self.root, metrics, **kwargs)

    def test_preserve_published_default(self):
        before, after = self.grade(), self.grade(recorded_stop=True)
        self.assertTrue(before["summary"]["pass_task"])
        self.assertNotIn("stop_source", before["grading_rule"])
        self.assertFalse(after["summary"]["pass_task"])
        self.assertEqual(after["grading_rule"]["stop_source"], "stages.json")
        self.assertEqual(after["stages"][2]["progress"], .25)
        with self.assertRaises(ValueError):
            ped_clock_fair(self.root, before, recorded_stop=True)

    def test_changed_second_stop_and_inactive_third(self):
        self.script["stages"][1]["stop"] = "far"
        self.stages[1]["passed"] = False
        self.stages[2].update(requested_t=None, stop=None)
        self.assertFalse(self.grade()["summary"]["pass_task"])
        changed = self.grade(recorded_stop=True)
        self.assertTrue(changed["summary"]["pass_task"])
        self.assertEqual(changed["stages"][2]["credit"], "excused")
        self.assertFalse(changed["summary"]["pass_task_strict"])

    def test_no_change(self):
        self.stages[-1]["stop"] = "near"
        self.assertEqual(self.grade()["stages"], self.grade(recorded_stop=True)["stages"])

    def test_bad_record(self):
        for field, value in (("stop", "missing"), ("id", "ST9")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.stages[-1].update(stop="far", id="ST3")
                self.stages[-1][field] = value
                self.grade(recorded_stop=True)


    def test_misaligned_metrics(self):
        for change in (
            lambda m: m["stages"].reverse(),
            lambda m: m["stages"].pop(),
            lambda m: m["stages"][0].update(passed=False),
            lambda m: m["summary"].update(pass_task=True),
            lambda m: m.update(grading="lenient"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.grade(recorded_stop=True, change=change)

    def test_missing_input(self):
        for name in ("task.yaml", "stages.json", "track.jsonl"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.grade(recorded_stop=True, change=lambda m: (self.root / name).unlink())
