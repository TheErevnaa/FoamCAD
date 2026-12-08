# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4610: a 3MF import applies the model's declared unit (Mesh/App/Core/IO/Reader3MF.cpp).

A gauge written in metres imported as 0.04 x 0.03 x 0.02 mm and one in inches as raw inch numbers in mm. The
reader now scales coordinates and build/component translations into millimetres. The C++ is covered by the gtest
ImporterTest.Test3MFModelUnit (data/tests/mesh-unit-inch.3mf); under plain CPython this file checks the fixture
and the reader source, and with the Mesh module importable (FoamCAD's Python) it reads the fixture.
"""

import importlib.util
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
READER = ROOT / "src" / "Mod" / "Mesh" / "App" / "Core" / "IO" / "Reader3MF.cpp"
FIXTURE = ROOT / "data" / "tests" / "mesh-unit-inch.3mf"


@unittest.skipUnless(READER.is_file() and FIXTURE.is_file(), "needs the source tree")
class ModelUnitIsApplied(unittest.TestCase):
    def test_the_fixture_declares_inches(self):
        model = zipfile.ZipFile(FIXTURE).read("3D/3dmodel.model").decode("utf-8")
        self.assertIn('unit="inch"', model)
        self.assertIn('transform="1 0 0 0 1 0 0 0 1 1 0 0"', model)

    def test_the_reader_scales_vertices_and_translations(self):
        source = READER.read_text("utf-8")
        for unit, scale in (("micron", "0.001"), ("millimeter", "1.0"), ("centimeter", "10.0"),
                            ("inch", "25.4"), ("foot", "304.8"), ("meter", "1000.0")):
            self.assertIn('{"%s", %s}' % (unit, scale), source)
        self.assertIn("unitScale = unitToMillimetre(model);", source)
        self.assertIn("mat[r][3] *= unitScale;", source)
        self.assertEqual(source.count("* unitScale;"), 3)  # x, y, z of every vertex

    @unittest.skipUnless(importlib.util.find_spec("Mesh"), "needs FoamCAD's Mesh module")
    def test_the_inch_box_reads_in_millimetres(self):
        import Mesh
        box = Mesh.Mesh(str(FIXTURE)).BoundBox
        self.assertAlmostEqual(box.XMin, 25.4, places=3)
        self.assertAlmostEqual(box.XLength, 25.4, places=3)
        self.assertAlmostEqual(box.YLength, 50.8, places=3)
        self.assertAlmostEqual(box.ZLength, 76.2, places=3)


if __name__ == "__main__":
    unittest.main()
