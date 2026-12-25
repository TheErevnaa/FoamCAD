# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 0-D: the GUI-versus-MCP object comparison (Test/harness/route_diff.py), without FoamCAD."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import route_diff as rd  # noqa: E402


def box(volume=8000.0, bbox=(0, 0, 0, 20, 20, 20), faces=6):
    return {"volume": volume, "area": 2400.0, "solids": 1, "shells": 1, "faces": faces, "edges": 12, "vertices": 8,
            "valid": True, "bbox": list(bbox)}


def capture(**objects):
    return {"objects": objects, "undo_steps": 1, "history_steps": 1}


def obj(type_="Part::Box", visible=True, shape=None, placement=None, properties=None, gui_visible=None):
    return {"type": type_, "label": "x", "visible": visible, "gui_visible": gui_visible,
            "placement": placement, "properties": properties, "shape": shape if shape is not None else box()}


class CompareTest(unittest.TestCase):
    def test_equal_captures_pass(self):
        a = capture(Box=obj(placement=[0, 0, 0, 0, 0, 0, 1], properties={"Length": 20.0}))
        result = rd.compare(a, copy.deepcopy(a))
        self.assertEqual(result["verdict"], "PASS", result)
        self.assertEqual(result["not_compared"], [])

    def test_volume_difference_fails_geometry(self):
        result = rd.compare(capture(Box=obj()), capture(Box=obj(shape=box(volume=7000.0))))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["failed"], ["geometry"])
        self.assertEqual(result["geometry"][0]["differs"]["volume"], [8000.0, 7000.0])

    def test_tessellation_bbox_within_tolerance_is_equal(self):
        result = rd.compare(capture(S=obj(shape=box(bbox=(35.002326, -4.999419, -5, 45, 4.999419, 5)))),
                            capture(S=obj(shape=box(bbox=(35.0, -5.0, -5, 45, 5.0, 5)))))
        self.assertEqual(result["verdict"], "PASS", result)
        self.assertEqual(result["bbox_only"], [])

    def test_large_bbox_difference_with_equal_measures_is_bbox_only(self):
        result = rd.compare(capture(S=obj(shape=box(bbox=(0, 0, 0, 20, 20, 20)))),
                            capture(S=obj(shape=box(bbox=(0, 0, 0, 21, 20, 20)))))
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual([d["object"] for d in result["bbox_only"]], ["S"])

    def test_visibility_difference_fails(self):
        result = rd.compare(capture(Box=obj(visible=False), Cut=obj("Part::Cut")),
                            capture(Box=obj(visible=True), Cut=obj("Part::Cut")))
        self.assertEqual(result["failed"], ["visibility"])
        self.assertEqual(result["visibility"], [{"object": "Box", "flag": "visible", "gui": False, "mcp": True}])

    def test_view_visibility_compared_when_both_sides_have_it(self):
        result = rd.compare(capture(Box=obj(gui_visible=True)), capture(Box=obj(gui_visible=False)))
        self.assertEqual(result["visibility"][0]["flag"], "gui_visible")

    def test_type_and_missing_objects_fail_objects(self):
        result = rd.compare(capture(Hole=obj("PartDesign::Hole"), Body=obj("PartDesign::Body")),
                            capture(Hole=obj("Part::Cut"), HoleTool=obj("Part::FeaturePython")))
        self.assertIn("objects", result["failed"])
        self.assertEqual(result["only_in_gui"], [{"object": "Body", "type": "PartDesign::Body"}])
        self.assertEqual(result["only_in_mcp"], [{"object": "HoleTool", "type": "Part::FeaturePython"}])
        self.assertEqual(result["type"][0]["mcp"], "Part::Cut")

    def test_placement_and_property_differences(self):
        result = rd.compare(capture(Box=obj(placement=[0, 0, 0, 0, 0, 0, 1], properties={"Length": 20.0})),
                            capture(Box=obj(placement=[0, 0, 5, 0, 0, 0, 1], properties={"Length": 21.0})))
        self.assertEqual(sorted(result["failed"]), ["placement", "properties"])

    def test_opposite_quaternion_is_the_same_rotation(self):
        result = rd.compare(capture(Box=obj(placement=[0, 0, 0, 0, 0, 0, 1])),
                            capture(Box=obj(placement=[0, 0, 0, 0, 0, 0, -1])))
        self.assertTrue(result["checks"]["placement"])

    def test_step_count_must_be_one_each(self):
        a, b = capture(Box=obj()), capture(Box=obj())
        b["history_steps"] = 2
        self.assertEqual(rd.compare(a, b)["failed"], ["steps"])

    def test_unrecorded_kinds_are_not_compared_not_passed(self):
        result = rd.compare({"Box": {"type": "Part::Box", "volume": 1.0}}, {"Box": {"type": "Part::Box", "volume": 1.0}})
        self.assertEqual(result["verdict"], "PASS")
        self.assertIn("visibility", result["not_compared"])
        self.assertIn("steps", result["not_compared"])

    def test_housekeeping_objects_skipped_unless_asked(self):
        a = capture(Box=obj(), X_Axis=obj("App::Line", shape={}))
        b = capture(Box=obj())
        self.assertEqual(rd.compare(a, b)["verdict"], "PASS")
        self.assertEqual(rd.compare(a, b, housekeeping=True)["only_in_gui"][0]["object"], "X_Axis")

    def test_the_scene_of_a_new_gui_document_is_housekeeping(self):
        a, b = capture(), capture()
        a["objects"]["FoamCADGrid"] = {"type": "App::FeaturePython", "scene": True}
        self.assertTrue(rd.compare(a, b)["only_in_gui"] == [])
        self.assertEqual(rd.compare(a, b, housekeeping=True)["only_in_gui"][0]["object"], "FoamCADGrid")

    def test_ignore_names(self):
        self.assertEqual(rd.compare(capture(Box=obj(), Sk=obj()), capture(Box=obj()), ignore=("Sk",))["verdict"],
                         "PASS")


class LegacyAndRoundTripTest(unittest.TestCase):
    def test_flat_fingerprint_is_normalised(self):
        flat = {"Box": {"volume": 8000.0, "area": 2400.0, "solids": 1, "faces": 6, "edges": 12, "vertices": 8,
                        "bbox": [0, 0, 0, 20, 20, 20], "visible": True, "type": "Part::Box", "label": "Box"},
                "Sk": {"type": "Sketcher::SketchObject", "visible": False, "label": "Sk", "noshape": True}}
        norm = rd.normalise(flat)
        self.assertEqual(norm["objects"]["Box"]["shape"]["volume"], 8000.0)
        self.assertIsNone(norm["objects"]["Sk"]["shape"])
        self.assertEqual(rd.compare(flat, flat)["verdict"], "PASS")

    def test_round_trip_ignores_steps(self):
        a = capture(Box=obj())
        self.assertEqual(rd.round_trip(a, copy.deepcopy(a))["verdict"], "PASS")
        b = copy.deepcopy(a)
        b["objects"]["Box"]["visible"] = False
        self.assertEqual(rd.round_trip(a, b)["failed"], ["visibility"])

    def test_summary_names_objects(self):
        result = rd.compare(capture(Box=obj(visible=False)), capture(Box=obj(visible=True)))
        self.assertEqual(rd.summary(result), "FAIL visibility=Box")


class CloseTest(unittest.TestCase):
    def test_close_relative_and_types(self):
        self.assertTrue(rd.close(10000.0, 10000.5))
        self.assertFalse(rd.close(10000.0, 10002.0))
        self.assertFalse(rd.close(True, 1))
        self.assertTrue(rd.close("a", "a"))


if __name__ == "__main__":
    unittest.main()
