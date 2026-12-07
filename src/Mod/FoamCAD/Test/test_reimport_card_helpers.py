# SPDX-License-Identifier: LGPL-2.1-or-later
"""H-2 (BUG-1884): the pure helpers of the Update from File card, no Qt and no FoamCAD document."""

import sys
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins exist while this module runs, not for every module discover runs after it
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove



def _load():
    # the module imports FoamCAD / FoamGui and the Gui command base at import time: stub what a plain CPython lacks
    try:
        from Gui import commands_reimport  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        raise unittest.SkipTest("Gui.commands_reimport needs the FoamCAD GUI modules: %s" % exc)
    return commands_reimport


class ReimportCardHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _load()

    def test_file_kind_must_match_the_object(self):
        op, why = self.m.operation_for("a.STEP", False)
        self.assertEqual((op, why), ("DOC.REIMPORT.STEP", ""))
        self.assertEqual(self.m.operation_for("a.dxf", True)[0], "DOC.REIMPORT.DXF")
        self.assertIsNone(self.m.operation_for("a.dxf", False)[0])
        self.assertIsNone(self.m.operation_for("a.step", True)[0])
        self.assertIn("Choose", self.m.operation_for("a.iges", False)[1])

    def test_rows_name_ambiguous_candidates_and_suspension(self):
        report = {"mates": [{"kind": "mate", "reference": "J.Face1", "status": "ambiguous", "connector": 2,
                             "candidates": [{"element": "Face4"}, {"element": "Face1"}]}],
                  "dimensions": [{"kind": "dimension", "reference": "d.Edge9", "status": "moved", "to": "Edge9"}]}
        rows = self.m.table_rows(report)
        self.assertEqual(rows[0][2], "Ambiguous")
        self.assertIn("Face4, Face1", rows[0][3])
        self.assertIn("suspended", rows[0][3])
        self.assertEqual(rows[1][:3], ("Dimension", "d.Edge9", "Moved"))

    def test_summary_says_when_nothing_is_changed(self):
        report = {"summary": {"kept": 1, "moved": 0, "ambiguous": 1, "lost": 0},
                  "old": {"volume_mm3": 1000.0, "faces": 6}, "new": {"volume_mm3": 1000.0, "faces": 10}}
        text = self.m.summary_text(report, True)
        self.assertIn("not changed", text)
        self.assertIn("never re-attached by guess", text)
        self.assertTrue(self.m.summary_text(report, False).startswith("Updated"))

    def test_params_by_operation(self):
        values = {"unmapped": "suspend", "tolerance": 0.01, "solid": 0, "units": "mm", "anchor": "origin",
                  "open_chains": "construction", "scale": 1.0, "origin": None, "layers": [], "sync_regions": True}
        step = self.m.reimport_params("DOC.REIMPORT.STEP", "p", "a.step", values)
        self.assertEqual(step["path"], "a.step")
        self.assertNotIn("solid", step)
        dxf = self.m.reimport_params("DOC.REIMPORT.DXF", "s", "a.dxf", dict(values, layers=["A"], scale=2.0))
        self.assertEqual((dxf["file"], dxf["layers"], dxf["scale"]), ("a.dxf", ["A"], 2.0))

    def test_no_region_artifact_is_said_plainly(self):
        self.assertEqual(self.m.region_lines([]), ["Regions: no named regions are affected."])


if __name__ == "__main__":
    unittest.main()
