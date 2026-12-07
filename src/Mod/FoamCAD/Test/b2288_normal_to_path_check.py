# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2288 / BUG-2290 native repro: CAD.SWEEP profile_orientation='normal_to_path' on a mug-handle path.

The path starts 27 degrees off the profile's drawn normal (a line, then a quarter arc: two edges, so the
section centre lands on a vertex). Run under FoamCADCmd: FoamCADCmd.exe Test/b2288_normal_to_path_check.py
(or with unittest); the plain-CPython maths is in test_sweep_normal_to_path.py.
Expected: normal_to_path volume = section area x path length (Pappus), positive, bbox within the path's bbox
grown by the section radius; as_drawn keeps about cos(27 deg) of that.
"""

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is not None:
    import Part  # noqa: E402
    from a7_env import Env  # noqa: E402

    V = FoamApp.Vector

R, A, ARC_R, LINE = 2.0, math.radians(27), 15.0, 20.0


@unittest.skipIf(FoamApp is None, native_reason())
class NormalToPath(unittest.TestCase):
    def setUp(self):
        self.env = Env("B2288%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))
        d, nrm = V(math.sin(A), 0, math.cos(A)), V(math.cos(A), 0, -math.sin(A))
        p0 = V(38, 0, 0)
        p1 = p0 + d * LINE
        c = p1 + nrm * ARC_R
        at = lambda th: c + (nrm * -math.cos(th) + d * math.sin(th)) * ARC_R  # noqa: E731
        edges = [Part.LineSegment(p0, p1).toShape(),
                 Part.Arc(p1, at(math.pi / 4), at(math.pi / 2)).toShape()]
        self.path_len = LINE + ARC_R * math.pi / 2
        self.feat("Path", Part.Wire(edges))
        self.feat("P", Part.Wire(Part.makeCircle(R, p0, V(0, 0, 1))))  # drawn normal +Z: 27 deg off the path
        self.bbox = Part.Wire(edges).BoundBox

    def feat(self, name, shape):
        obj = self.env.doc.addObject("Part::Feature", name)
        obj.Shape = shape

    def sweep(self, orientation, name):
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", profile_orientation=orientation, name=name)
        self.assertTrue(r.succeeded, r.message)
        return self.env.last(r).Shape

    def test_normal_to_path_is_placed_and_signed_right(self):
        shape = self.sweep("normal_to_path", "Handle")
        expect = math.pi * R * R * self.path_len
        self.assertTrue(shape.isValid())
        self.assertGreater(shape.Volume, 0.0)
        self.assertAlmostEqual(shape.Volume, expect, delta=expect * 0.01)
        box, grow = shape.optimalBoundingBox(False, False), R + 0.5  # BoundBox is loose on B-spline surfaces (+0.004 mm here)
        self.assertGreaterEqual(box.XMin, self.bbox.XMin - grow)
        self.assertLessEqual(box.XMax, self.bbox.XMax + grow)
        self.assertGreaterEqual(box.ZMin, self.bbox.ZMin - grow)
        self.assertLessEqual(box.ZMax, self.bbox.ZMax + grow)
        turned = self.env.doc.getObject("PNormal")
        self.assertAlmostEqual(float(getattr(turned.Turned, "Value", turned.Turned)), 27.0, delta=0.01)

    def test_as_drawn_keeps_the_skew_that_normal_to_path_removes(self):
        drawn = self.sweep("as_drawn", "Drawn")
        straight = self.sweep("normal_to_path", "Straight")
        self.assertAlmostEqual(drawn.Volume / straight.Volume, math.cos(A), delta=0.04)

    def test_a_sketch_section_is_turned_where_it_was_drawn(self):
        # BUG-2355 (FoamScan caster wheel): a sketch on YZ at the path start, path 18 deg off +X. The sketch's
        # Placement was dropped, so the section was turned at the origin: 4875 mm3 near (0, 0, 0).
        from a7_env import mm  # noqa: PLC0415

        pts = [(103.557166, 280.005547, 26.06123), (92.180769, 283.701979, 26.06123),
               (80.804372, 287.39841, 26.06123)]
        r = 26.06123
        env = self.env
        self.assertTrue(env.run("CAD.CURVE.CREATE", kind="spline", name="Spine", closed=False,
                                points=[tuple(mm(c) for c in p) for p in pts]).succeeded)
        self.assertTrue(env.run("CAD.SKETCH.CREATE", name="Wheel", plane="YZ",
                                position=tuple(mm(c) for c in pts[0])).succeeded)
        self.assertTrue(env.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="Wheel", geometry="circle",
                                center=(mm(0), mm(0)), radius=mm(r)).succeeded)
        res = env.run("CAD.SWEEP", profile="Wheel", path="Spine", profile_orientation="normal_to_path",
                      name="Caster")
        self.assertTrue(res.succeeded, res.message)
        shape = env.doc.getObject("Caster").Shape
        length = env.doc.getObject("Spine").Shape.Length
        self.assertAlmostEqual(shape.Volume, math.pi * r * r * length, delta=0.01 * math.pi * r * r * length)
        box = shape.optimalBoundingBox(False, False)
        dy, dx = abs(pts[1][1] - pts[0][1]), abs(pts[1][0] - pts[0][0])
        s18, c18 = dy / math.hypot(dx, dy), dx / math.hypot(dx, dy)  # the path is 18 deg off -X
        for got, want in ((box.XMin, pts[2][0] - r * s18), (box.XMax, pts[0][0] + r * s18),
                          (box.YMin, pts[0][1] - r * c18), (box.YMax, pts[2][1] + r * c18),
                          (box.ZMin, 0.0), (box.ZMax, 2 * r)):
            self.assertAlmostEqual(got, want, delta=0.05)

    def test_the_turned_section_is_fusable_with_a_body(self):
        shape = self.sweep("normal_to_path", "Handle")
        mug = Part.makeCylinder(38, 40, V(0, 0, -20), V(0, 0, 1))
        mug.translate(V(0, 0, 0))
        fused = mug.fuse(shape)
        self.assertTrue(fused.isValid())
        self.assertGreater(fused.Volume, mug.Volume)


if __name__ == "__main__":
    unittest.main()
elif FoamApp is not None:  # run_checks.py runs a check as a module named after its file
    from _native import run_unittests_as_check
    raise SystemExit(run_unittests_as_check(__name__))
