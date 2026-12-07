# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4410: Part::estimateDisplayMeshNodes counted a freeform face as 0 nodes, so a shape under the 20-face
BackgroundMeshFaces threshold with B-spline faces (drone Blade1: 4 faces, 62k nodes, 1.7 s of BRepMesh) was meshed
on the GUI thread inside one open slice. Freeform faces now count as their area over the deflection squared.
Source guard on the core patch (plain CPython); the behaviour is the gtest
DisplayMeshEstimate.bsplineBladeSkinGoesToTheBackground (Part_tests_run) and a live open of the drone."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "src" / "Mod" / "Part" / "App" / "DisplayMesh.cpp"
GTEST = ROOT / "tests" / "src" / "Mod" / "Part" / "App" / "DisplayMesh.cpp"
FREEFORM = ("GeomAbs_BezierSurface", "GeomAbs_BSplineSurface", "GeomAbs_SurfaceOfRevolution",
            "GeomAbs_SurfaceOfExtrusion", "GeomAbs_OffsetSurface", "GeomAbs_OtherSurface")


class FreeformFacesCount(unittest.TestCase):
    def setUp(self):
        self.text = SOURCE.read_text(encoding="utf-8")

    def body(self, signature):
        start = self.text.index(signature)
        return self.text[start:self.text.index("\n}\n", start)]

    def test_every_freeform_kind_counts_its_area(self):
        estimate = self.body("double Part::estimateDisplayMeshNodes(")
        for kind in FREEFORM:
            self.assertIn("case %s:" % kind, estimate)
        self.assertIn("sampledFaceArea(face, surface, fallback) / (deflection * deflection)", estimate)
        # the freeform cases come before the radius formula, which counted them as 0 under the angular limit
        self.assertLess(estimate.index("case GeomAbs_BSplineSurface:"), estimate.index("std::sqrt(8.0 * radius"))

    def test_the_area_is_a_cheap_sample(self):
        area = self.body("double sampledFaceArea(")
        self.assertIn("BRepTools::UVBounds(face, u0, u1, v0, v1);", area)
        self.assertIn("Precision::IsInfinite", area)
        self.assertIn("surface.D1(", area)
        self.assertNotIn("BRepGProp", area)
        self.assertRegex(self.text, r"constexpr int kAreaSamples = 8;")

    def test_the_gtest_reproduces_the_blade(self):
        gtest = GTEST.read_text(encoding="utf-8")
        self.assertIn("TEST(DisplayMeshEstimate, bsplineBladeSkinGoesToTheBackground)", gtest)
        self.assertIn("EXPECT_GE(mesh->coords.size() / 3.0, kBackgroundMeshNodes);", gtest)


if __name__ == "__main__":
    unittest.main()
