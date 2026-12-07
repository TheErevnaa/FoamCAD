# SPDX-License-Identifier: LGPL-2.1-or-later
"""D4 solid-feature residuals, pure-Python parts (the geometry is in solid_d4_check.py)."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands, commands_direct  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Sketch:
    TypeId = "Sketcher::SketchObject"

    def __init__(self, construction):
        self.Geometry = [type("LineSegment", (), {})() for _ in construction]
        self._construction = construction

    def getConstruction(self, index):
        return self._construction[index]


class RevolveAxisDefault(unittest.TestCase):
    def test_a_sketch_with_a_centre_line_defaults_to_auto(self):
        self.assertEqual(commands.revolve_default_axis(_Sketch([False, True])), "auto")

    def test_a_sketch_without_one_keeps_its_vertical_axis(self):
        self.assertEqual(commands.revolve_default_axis(_Sketch([False, False])), "V_Axis")


class CombineRegions(unittest.TestCase):
    BASE = {"operation": "Intersect", "refine": True, "merge_gap": 0.0, "swap": False, "body_merge": False}

    def request(self, **values):
        return commands_direct.combine_request(dict(self.BASE, **values), "A", "B")

    def test_the_default_is_the_overlap_alone_and_sends_no_regions(self):
        self.assertNotIn("regions", self.request()[1])
        self.assertNotIn("regions", self.request(keep_overlap=True, keep_first=False, keep_second=False)[1])

    def test_ticked_regions_are_sent_in_order(self):
        params = self.request(keep_overlap=True, keep_first=True, keep_second=False)[1]
        self.assertEqual(params["regions"], ["overlap", "first_only"])

    def test_swap_exchanges_the_first_and_second_region(self):
        params = self.request(keep_overlap=False, keep_first=True, swap=True)[1]
        self.assertEqual((params["base"], params["regions"]), ("B", ["second_only"]))

    def test_other_operations_never_send_regions(self):
        self.assertNotIn("regions", self.request(operation="Merge", keep_first=True)[1])

    def test_the_panel_offers_the_three_switches(self):
        names = [f.name for f in commands_direct.combine_fields("Intersect", True, False)]
        self.assertTrue({"keep_overlap", "keep_first", "keep_second"} <= set(names))


if __name__ == "__main__":
    unittest.main()
