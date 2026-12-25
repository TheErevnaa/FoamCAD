"""BUG-3626: Interference and Clearance showed their answer only in the Inspect dock; after Done nothing was said where
the user looks. The status bar now has the answer in one line."""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "Test"))
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_GUI = types.ModuleType("FoamGui")
_GUI.addCommand = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from Gui import commands_gp7  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def row(volume):
    return {"left": "Cylinder", "right": "Fillet001", "common_volume_mm3": volume}


def result(kind, payload, ok=True):
    return types.SimpleNamespace(succeeded=ok, artifacts=[types.SimpleNamespace(kind=kind, payload=payload)])


def interference(rows, count, contacts=0):
    return result("interference_report", {"pairs": rows, "interference_count": count, "contact_count": contacts})


class PairSummary(unittest.TestCase):
    def test_an_overlap_names_the_bodies_and_the_volume(self):
        text = commands_gp7.pair_summary("Interference", interference([row(390.25)], 1))
        self.assertIn("Cylinder / Fillet001", text)
        self.assertIn("390.25", text)

    def test_no_overlap_is_said(self):
        self.assertIn("no contact", commands_gp7.pair_summary("Interference", interference([row(0.0)], 0)))
        self.assertIn("touch", commands_gp7.pair_summary("Interference", interference([row(0.0)], 0, 1)))

    def test_several_pairs_are_counted(self):
        text = commands_gp7.pair_summary("Interference", interference([row(1.0), row(5.0), row(0.0)], 2))
        self.assertIn("2 of 3", text)
        self.assertIn("5.00", text)

    def test_a_failed_comparison_is_not_no_interference(self):  # BUG-4909
        failed = {**row(None), "interferes": None, "comparison_failed": "the kernel gave up"}
        text = commands_gp7.pair_summary("Interference", interference([failed], 0))
        self.assertIn("comparison failed", text)
        self.assertNotIn("no interference", text)
        unknown = {**row(None), "interferes": True, "comparison_failed": ""}
        text = commands_gp7.pair_summary("Interference", interference([row(0.0), unknown], 1))
        self.assertIn("could not be measured", text)
        self.assertIn("share 5.00", commands_gp7.pair_summary("Interference", interference([unknown, row(5.0)], 2)))

    def test_clearance_and_failure(self):
        done = result("clearance_report", {"pairs": [], "minimum_clearance_mm": 0.5})
        self.assertEqual(commands_gp7.pair_summary("Clearance", done), "Clearance: minimum 0.5 mm")
        self.assertEqual(commands_gp7.pair_summary("Clearance", result("x", {}, ok=False)), "")

    def test_both_tools_use_it(self):
        source = Path(commands_gp7.__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count("then=lambda result: _report_pair(self, result, doc"), 2)


class ClearanceLines(unittest.TestCase):
    """BUG-3837: Clearance draws its witness line and value in the canvas, as Measure draws a pair."""

    @staticmethod
    def pair(left, right, gap, p, q):
        return {"left": left, "right": right, "clearance_mm": gap, "witness_points_mm": [p, q]}

    def test_one_pair_is_a_witness_line_with_its_value(self):
        done = result("clearance_report", {"pairs": [self.pair("Housing", "Shaft", 5.0, [0, 0, 0], [5, 0, 0])],
                                           "minimum_clearance_mm": 5.0})
        self.assertEqual(commands_gp7.clearance_lines(done, lambda v: "%g mm" % v),
                         ((((0, 0, 0), (5, 0, 0)), "5 mm"),))

    def test_several_pairs_name_their_bodies_and_nothing_without_a_report(self):
        done = result("clearance_report", {"pairs": [self.pair("A", "B", 1.0, [0, 0, 0], [1, 0, 0]),
                                                     self.pair("A", "C", 0.0, [2, 0, 0], [2, 0, 0]),
                                                     {"left": "B", "right": "C", "clearance_mm": 3.0,
                                                      "witness_points_mm": []}],
                                           "minimum_clearance_mm": 0.0})
        lines = commands_gp7.clearance_lines(done, lambda v: "%g mm" % v)
        self.assertEqual([text for _seg, text in lines], ["A / B 1 mm", "A / C 0 mm"])
        self.assertEqual(commands_gp7.clearance_lines(interference([row(1.0)], 1), str), ())
        self.assertEqual(commands_gp7.clearance_lines(result("x", {}, ok=False), str), ())

    def test_the_report_draws_them(self):
        source = Path(commands_gp7.__file__).read_text(encoding="utf-8")
        report = source[source.index("def _report_pair"):source.index("class _PairDiagnostic")]
        self.assertIn("measure_overlay.show(", report)
        self.assertIn("clearance_lines(result", report)


if __name__ == "__main__":
    unittest.main()
