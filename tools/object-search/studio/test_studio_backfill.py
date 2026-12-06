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


class StudioBackfillTests(unittest.TestCase):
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

    def set_catalogue(self, *entries):
        (self.search / "catalogue.json").write_text(json.dumps({"items": list(entries)}))

    def test_uses_corrected_full_path_and_keeps_class_for_fallback(self):
        model = "dz/structures/furniture/bathroom/sink.p3d"
        self.poster["model"] = model
        self.set_catalogue(self.poster)
        (self.studio / "nested_model_paths.txt").write_text(model + "\n")
        self.record(spawn_failed=True)
        self.assertEqual(self.plan("--missing-set", "studio"), [self.poster["class"]])
        line = (self.profile / "pa_studio_list.txt").read_text().strip()
        self.assertEqual(line, r"0|dz\structures\furniture\bathroom\sink\sink.p3d|StaticObj_MorsePoster")
        self.record(spawn_failed=True, studioBackfill=True, fullModelPath=True)
        self.assertEqual(self.plan("--missing-set", "studio"), [])

    def test_failed_class_gets_one_path_retry(self):
        self.poster["model"] = "DZ/structures/posters/morse.p3d"
        self.set_catalogue(self.poster)
        (self.studio / "nested_model_paths.txt").touch()
        self.assertEqual(self.plan("--missing-set", "studio"), [self.poster["class"]])
        self.assertEqual((self.profile / "pa_studio_list.txt").read_text().strip(), "0|StaticObj_MorsePoster")
        self.record(spawn_failed=True, studioBackfill=True)
        self.assertEqual(self.plan("--missing-set", "studio"), [self.poster["class"]])
        self.assertIn(r"dz\structures\posters\morse.p3d", (self.profile / "pa_studio_list.txt").read_text())
        self.record(spawn_failed=True, studioBackfill=True, fullModelPath=True)
        self.assertEqual(self.plan("--missing-set", "studio"), [])

    def test_leaves_tagged_and_unplaced_entries_alone(self):
        self.poster.update(model="dz/structures/posters/morse.p3d", studioImg=self.second)
        self.other["model"] = "other.p3d"
        self.set_catalogue(self.poster, self.other)
        (self.studio / "nested_model_paths.txt").touch()
        self.assertEqual(self.plan("--missing-set", "studio"), [])

    def test_reuses_existing_second_angle(self):
        self.poster["model"] = "dz/structures/posters/morse.p3d"
        self.set_catalogue(self.poster)
        (self.studio / "nested_model_paths.txt").touch()
        self.repeated_pair()
        self.assertEqual(self.plan("--missing-set", "studio"), [])


    def test_focused_queue_retries_old_blank_once(self):
        self.poster.update(model="dz/structures/furniture/posters/morse.p3d", sub="Props & furniture")
        self.set_catalogue(self.poster)
        (self.studio / "nested_model_paths.txt").touch()
        self.record(empty=True, studioBackfill=True, view=0)
        self.assertEqual(self.plan("--missing-set", "studio"), [])
        flags = ("--missing-set", "studio", "--vehicles-props")
        self.assertEqual(self.plan(*flags), [self.poster["class"]])
        self.record(empty=True, studioBackfill=True, studioFocus=True, view=0)
        self.assertEqual(self.plan(*flags), [])

    def test_focused_trial_mixes_cars_boats_bikes_and_props(self):
        def fixture(name, category, group):
            return {"name": name, "class": "PA_" + name, "img": name + ".jpg",
                    "model": "dz/example/" + name + ".p3d", "category": category, "sub": group}
        self.set_catalogue(fixture("wall", "Structures", "Walls & fences"),
                           fixture("car", "Vehicles", "Cars & trucks"),
                           fixture("car2", "Vehicles", "Cars & trucks"),
                           fixture("boat", "Vehicles", "Boats"),
                           fixture("bike", "Vehicles", "Bikes"),
                           fixture("bath", "Structures", "Props & furniture"))
        (self.studio / "nested_model_paths.txt").touch()
        plan = self.plan("--missing-set", "studio", "--vehicles-props", "--limit", "4")
        self.assertEqual([x.split(chr(92))[-1] for x in plan],
                         ["car.p3d", "boat.p3d", "bike.p3d", "bath.p3d"])


if __name__ == "__main__":
    unittest.main()
