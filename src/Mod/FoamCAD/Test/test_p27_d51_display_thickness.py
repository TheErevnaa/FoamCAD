# SPDX-License-Identifier: LGPL-2.1-or-later
"""D51 (owner 2026-11-24; BUG-3547): the display-mesh deflection is capped by each thin solid's thickness (about
2 V / A), so 0.8-3 mm blades stop speckling. Source guard on the core patch (plain CPython; the render is a live
replay on Mavic3 after a build)."""
import re
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3] / "Mod" / "Part" / "App" / "DisplayMesh.cpp"


class DisplayThicknessCap(unittest.TestCase):
    def setUp(self):
        self.text = SOURCE.read_text(encoding="utf-8")

    def body(self, signature):
        start = self.text.index(signature)
        return self.text[start:self.text.index("\n}\n", start)]

    def test_the_cap_is_two_volume_over_area(self):
        cap = self.body("double thicknessCappedDeflection(")
        self.assertIn("2.0 * std::abs(volume.Mass()) / area.Mass()", cap)
        self.assertIn("kThicknessShare * thickness", cap)
        self.assertIn("TopAbs_SOLID", cap)
        self.assertRegex(self.text, r"constexpr double kThicknessShare = 0\.1;")
        self.assertIn("#include <BRepGProp.hxx>", self.text)

    def test_large_bodies_skip_the_integration(self):
        cap = self.body("double thicknessCappedDeflection(")
        gate = cap.index("kThinBoxFactor * deflection")
        self.assertLess(gate, cap.index("BRepGProp::VolumeProperties"))

    def test_the_build_and_the_estimate_both_cap(self):
        build = self.body("std::shared_ptr<DisplayMesh> Part::buildDisplayMesh(")
        estimate = self.body("double Part::estimateDisplayMeshNodes(")
        for text in (build, estimate):
            self.assertEqual(len(re.findall(r"deflection = thicknessCappedDeflection\(shape, deflection\);", text)), 1)
        self.assertLess(build.index("thicknessCappedDeflection"), build.index("result->deflection = deflection;"))


if __name__ == "__main__":
    unittest.main()
