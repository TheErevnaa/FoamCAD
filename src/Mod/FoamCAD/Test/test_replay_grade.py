# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6: the model replay grader (Test/_replay_grade.py) and the corpus it reads.

Plain CPython: the grader imports nothing from FoamCAD, and the corpus files are JSON.
"""

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
sys.path.insert(0, str(HERE))

import _replay_grade as g  # noqa: E402

CORPUS = MODULE / "Documentation" / "tutorials"
BOX = {"volume": 1000.0, "area": 600.0, "extents": [10.0, 10.0, 10.0], "solids": 1, "shells": 1, "faces": 6,
       "valid": True}


def oks(rows):
    return [ok for ok, _text in rows]


class CloseTest(unittest.TestCase):
    def test_relative_and_absolute(self):
        self.assertTrue(g.close(1.0 + 5e-7, 1.0))
        self.assertFalse(g.close(1.0 + 2e-6, 1.0))
        self.assertTrue(g.close(10.05, 10.0, tol=0.06))
        self.assertFalse(g.close(10.07, 10.0, tol=0.06))
        self.assertTrue(g.close(100.5, 100.0, rel=1e-2))

    def test_missing_values_never_pass(self):
        self.assertFalse(g.close(None, 1.0))
        self.assertFalse(g.close(1.0, None))


class GradeTargetTest(unittest.TestCase):
    def test_all_keys_pass_on_a_matching_body(self):
        entry = {"object": "Box", "volume": 1000.0, "area": 600.0, "extents": [10, 10, 10], "solids": 1, "shells": 1,
                 "faces": 6, "valid": True}
        rows = g.grade_target(entry, {"Box": BOX})
        self.assertEqual(len(rows), 7)
        self.assertTrue(all(oks(rows)))

    def test_a_wrong_number_fails_and_names_the_bug(self):
        entry = {"object": "Box", "volume": 999.0, "faces": 7, "bug": "BUG-1234"}
        rows = g.grade_target(entry, {"Box": BOX})
        self.assertEqual(oks(rows), [False, False])
        self.assertTrue(all("BUG-1234" in text for _ok, text in rows))

    def test_a_pass_does_not_name_the_bug(self):
        rows = g.grade_target({"object": "Box", "volume": 1000.0, "bug": "BUG-1234"}, {"Box": BOX})
        self.assertEqual(oks(rows), [True])
        self.assertNotIn("BUG-1234", rows[0][1])

    def test_not_built(self):
        rows = g.grade_target({"object": "Gone", "volume": 1.0, "bug": "BUG-9"}, {"Gone": None})
        self.assertEqual(oks(rows), [False])
        self.assertIn("not built", rows[0][1])
        self.assertIn("BUG-9", rows[0][1])

    def test_bounding_box_tolerance(self):
        moved = dict(BOX, extents=[10.0, 10.0, 10.002])
        self.assertEqual(oks(g.grade_target({"object": "B", "extents": [10, 10, 10]}, {"B": moved})), [False])
        self.assertEqual(oks(g.grade_target({"object": "B", "extents": [10, 10, 10], "bbox_tol": 0.01},
                                            {"B": moved})), [True])

    def test_same_as_and_delta(self):
        other = dict(BOX, volume=1000.0000001)
        measured = {"A": BOX, "B": other, "C": dict(BOX, volume=960.0)}
        self.assertTrue(all(oks(g.grade_target({"object": "B", "same_as": "A"}, measured))))
        self.assertTrue(all(oks(g.grade_target({"object": "C", "delta": {"from": "A", "volume": -40.0}}, measured))))
        self.assertFalse(any(oks(g.grade_target({"object": "C", "delta": {"from": "A", "volume": -39.0}}, measured))))
        self.assertFalse(any(oks(g.grade_target({"object": "C", "same_as": "Missing"}, measured))))

    def test_distance_and_common_pairs(self):
        spec = {"targets": [{"object": "Pin", "distance_to": {"object": "Leaf", "distance": 0.1}},
                            {"object": "Leaf", "common_with": {"object": "Pin", "volume": 0.0}}]}
        self.assertEqual(g.pairs(spec), [("Pin", "Leaf", "distance"), ("Leaf", "Pin", "common")])
        measured = {"Pin": dict(BOX, **{"distance:Leaf": 0.1}), "Leaf": dict(BOX, **{"common:Pin": 0.0})}
        self.assertTrue(all(oks(g.grade(spec, measured))))
        measured["Pin"]["distance:Leaf"] = 0.0
        measured["Leaf"]["common:Pin"] = 3.0
        self.assertFalse(any(oks(g.grade(spec, measured))))
        del measured["Pin"]["distance:Leaf"]  # the pair could not be measured
        self.assertFalse(any(oks(g.grade_target(spec["targets"][0], measured))))


    def test_absent_and_visible(self):
        self.assertEqual(oks(g.grade_target({"object": "Trip", "absent": True}, {"Trip": None})), [True])
        rows = g.grade_target({"object": "Trip", "absent": True, "bug": "BUG-4542"}, {"Trip": BOX})
        self.assertEqual(oks(rows), [False])
        self.assertIn("BUG-4542", rows[0][1])
        self.assertEqual(oks(g.grade_target({"object": "B", "visible": True}, {"B": dict(BOX, visible=False)})),
                         [False])


class GradeModelTest(unittest.TestCase):
    def test_refused_steps_fail_and_name_their_rows(self):
        spec = {"steps": {"move": "BUG-4223"}, "targets": [{"object": "Box", "volume": 1000.0}]}
        rows = g.grade(spec, {"Box": BOX}, {"move": "DIRECT.MOVE.BODY FAILED: broke 1 dependent", "other": "x"})
        self.assertEqual(oks(rows), [False, False, True])
        self.assertIn("BUG-4223", rows[0][1])
        self.assertNotIn("BUG-", rows[1][1])


class CompareOrientationsTest(unittest.TestCase):
    def test_matching_results_pass(self):
        rows = g.compare_orientations("pad", {"XY": BOX, "XZ": dict(BOX), "YZ": dict(BOX, volume=1000.0000005)})
        self.assertEqual(len(rows), 3 + 4)
        self.assertTrue(all(oks(rows)))

    def test_a_refusal_an_invalid_body_and_a_drift_fail(self):
        rows = g.compare_orientations("pad", {"XY": BOX, "XZ": None, "YZ": dict(BOX, area=601.0, valid=False)})
        self.assertEqual(oks(rows), [True, False, False, False, False, True, False])


class CorpusTest(unittest.TestCase):
    """Every corpus model has a recipe the workflow tools can read and a spec the grader can read."""

    def test_each_model_has_recipe_and_spec(self):
        slugs = sorted(p.name for p in CORPUS.iterdir() if p.is_dir())
        self.assertGreaterEqual(len(slugs), 11, slugs)
        cmake = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        for slug in slugs:
            with self.subTest(slug=slug):
                recipe = json.loads((CORPUS / slug / "recipe.json").read_text(encoding="utf-8"))
                spec = json.loads((CORPUS / slug / "spec.json").read_text(encoding="utf-8"))
                self.assertEqual(recipe["slug"], slug)
                ids = [s["step_id"] for s in recipe["steps"]]
                self.assertEqual(len(ids), len(set(ids)), "step ids must be unique")
                for step in recipe["steps"]:
                    self.assertEqual(step["schema_version"], 1)
                    self.assertIsInstance(step["command_id"], str)
                    self.assertIsInstance(step["params"], dict)
                if "upto" in spec:
                    self.assertIn(spec["upto"], ids)
                self.assertTrue(spec["targets"])
                for name in ("recipe.json", "spec.json"):
                    self.assertIn("Documentation/tutorials/%s/%s" % (slug, name), cmake)
                short = slug.split("-")[0]
                self.assertTrue((HERE / ("w6_replay_%s_check.py" % short)).exists())
                self.assertIn("Test/w6_replay_%s_check.py" % short, cmake)


if __name__ == "__main__":
    unittest.main()
