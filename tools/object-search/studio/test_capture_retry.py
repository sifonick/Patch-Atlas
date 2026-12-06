"""Regression tests for the continuous capture queue, without starting DayZ."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import make_capture_list as planner
import run_batch
import build_catalogue


class CaptureRetryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.search = self.root / "tools" / "object-search"
        self.studio = self.search / "studio"
        self.studio.mkdir(parents=True)
        self.profile = self.root / "DayZ"
        self.profile.mkdir()
        self.log = self.studio / "studio_captures.jsonl"
        self.poster = {
            "name": "Morse poster", "class": "StaticObj_MorsePoster",
            "img": "original/poster.jpg", "category": "Structures",
        }
        self.other = {
            "name": "Another poster", "class": "StaticObj_OtherPoster",
            "img": "original/other.jpg", "category": "Structures",
        }
        self.entry = {"spawn": self.poster["class"],
                      "file": planner.out_name(self.poster["class"], "Structures")}
        self.first, self.second = planner.studio_angles(self.entry["file"])
        Path(self.root / self.first).parent.mkdir(parents=True)
        (self.search / "catalogue.json").write_text(json.dumps({"items": [self.poster, self.other]}))
        previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        for p in (patch.object(planner, "HERE", str(self.studio)),
                  patch.object(planner, "SEARCH", str(self.search)),
                  patch.object(planner, "read_share", return_value=(1, 1)),
                  patch.object(run_batch, "HERE", str(self.studio)),
                  patch.object(run_batch, "SEARCH", str(self.search)),
                  patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)})):
            p.start()
            self.addCleanup(p.stop)

    def record(self, **fields):
        with self.log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"spawn": self.entry["spawn"], "sens": 2,
                                 "imgs": [self.poster["img"]], **fields}) + "\n")

    def plan(self, *args):
        with patch.object(sys, "argv", ["make_capture_list.py", "--only", "Structures", *args]):
            with contextlib.redirect_stdout(io.StringIO()):
                planner.main()
        return [entry["spawn"] for entry in json.loads((self.studio / "capture_plan.json").read_text()).values()]

    def repeated_pair(self):
        self.record(empty=True, view=0)
        self.record(file=self.second, view=1)
        Path(self.second).write_bytes(b"second angle")

    def test_repeated_poster_skipped_and_finder_uses_second_angle(self):
        for _ in range(29):
            self.repeated_pair()
        self.assertEqual(self.plan("--limit", "1"), [self.other["class"]])
        self.assertEqual(planner.capture_history()[0][self.entry["spawn"].lower()], {0})
        with contextlib.redirect_stdout(io.StringIO()):
            build_catalogue.attach_studio([self.poster], str(self.search))
        self.assertEqual(self.poster["studioImg"], self.second)
        self.assertEqual(self.poster["studioImgs"], [self.second])

    def test_deleted_alternate_becomes_eligible_again(self):
        self.repeated_pair()
        Path(self.second).unlink()
        self.assertIn(self.entry["spawn"], self.plan())
        self.assertFalse(run_batch.queue_advanced([self.entry]))

    def test_explicit_retake_ignores_existing_either_angle(self):
        self.repeated_pair()
        self.assertIn(self.entry["spawn"], self.plan("--redo"))

    def test_primary_alone_is_also_enough(self):
        Path(self.first).touch()
        self.assertNotIn(self.entry["spawn"], self.plan())

    def test_both_angles_must_be_blank_before_skipping(self):
        self.record(empty=True, view=0)
        self.record(empty=True, view=1, sens=1)
        self.assertIn(self.entry["spawn"], self.plan())
        self.record(empty=True, view=1)
        self.assertNotIn(self.entry["spawn"], self.plan())

    def test_spawn_failure_is_still_retried_and_override_works(self):
        self.record(spawn_failed=True)
        self.assertIn(self.entry["spawn"], self.plan())
        self.record(spawn_failed=True)
        self.assertNotIn(self.entry["spawn"], self.plan())
        self.assertIn(self.entry["spawn"], self.plan("--retry-failed"))

    def test_two_pcs_keep_disjoint_queues(self):
        self.repeated_pair()
        with patch.object(planner, "read_share", return_value=(1, 2)):
            pc1 = set(self.plan())
        with patch.object(planner, "read_share", return_value=(2, 2)):
            pc2 = set(self.plan())
        self.assertFalse(pc1 & pc2)
        self.assertEqual(pc1 | pc2, {self.other["class"]})

    def test_runner_reports_stall_for_repeated_partial_results(self):
        def simulated_step(script, *args, **_):
            if script == "make_capture_list.py":
                with patch.object(sys, "argv", [script, *args]):
                    planner.main()
            elif script == "capture.py":
                self.record(empty=True, view=0)
                self.record(stuck=True, view=1)
            return 0

        args = ["run_batch.py", "1", "--only", "Structures", "--check-progress"]
        with patch.object(sys, "argv", args), patch.object(run_batch, "py", side_effect=simulated_step), \
                patch.object(run_batch, "close_game"), patch.object(run_batch, "install_mission"), \
                patch.object(run_batch, "start_studio"), patch.object(run_batch.subprocess, "run") as proc, \
                contextlib.redirect_stdout(io.StringIO()):
            proc.return_value.returncode = 0
            with self.assertRaises(SystemExit) as exit_status:
                run_batch.main()
        self.assertEqual(exit_status.exception.code, 13)
        self.assertFalse(run_batch.queue_advanced([self.entry]))
        self.repeated_pair()
        self.assertTrue(run_batch.queue_advanced([self.entry]))


if __name__ == "__main__":
    unittest.main()
