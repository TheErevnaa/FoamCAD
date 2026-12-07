# SPDX-License-Identifier: LGPL-2.1-or-later
"""E5 closure rows BUG-921/922/923/925/927 (native FoamCAD, run under FoamCADCmd).

Written under the build freeze: not yet run. Exact numbers come from closed forms in each test."""

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is not None:
    import Part  # noqa: E402
    from a7_env import Env, mm  # noqa: E402

    V = FoamApp.Vector


def artifact(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return None


def square(h, z=0.0):
    return Part.makePolygon([V(-h, -h, z), V(h, -h, z), V(h, h, z), V(-h, h, z), V(-h, -h, z)])


@unittest.skipIf(FoamApp is None, native_reason())
class E5Rows(unittest.TestCase):
    def setUp(self):
        self.env = Env("E5Rows%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))

    def feat(self, name, shape):
        obj = self.env.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        return obj.Name

    def ok(self, result):
        self.assertTrue(result.succeeded, result.message)
        out = self.env.last(result)
        self.assertTrue(out.Shape.isValid(), "invalid shape")
        return out

    # ------------------------------------------------------------ BUG-922
    def test_full_round_of_tapered_sides_is_exact_cone(self):
        # plan: trapezoid 40 wide at y=0 narrowing to 30 wide at y=60; 25 tall (the ball at the wide end has radius 20: a
        # thinner part cannot hold it). The top face blends into both slanted sides: a cone, no strip left.
        pts = [V(0, 0, 0), V(40, 0, 0), V(35, 60, 0), V(5, 60, 0)]
        face = Part.Face(Part.Wire(Part.makePolygon(pts + [pts[0]])))
        block = self.feat("Taper", face.extrude(V(0, 0, 25)))
        shp = self.env.doc.getObject(block).Shape
        top = next(i for i, f in enumerate(shp.Faces, 1) if abs(f.CenterOfMass.z - 25) < 1e-6)
        sides = [i for i, f in enumerate(shp.Faces, 1)
                 if abs(f.normalAt(0, 0).z) < 1e-6 and abs(f.normalAt(0, 0).x) > 0.5]
        r = self.env.run("CAD.FILLET", base=block, full_round={"face": top, "sides": sides})
        out = self.ok(r)
        info = artifact(r, "fillet_suite")["full_round"]
        self.assertEqual((info["method"], info["strip_mm"]), ("exact_cone", 0.0))
        self.assertLess(info["radius_end_mm"], info["radius_start_mm"])
        self.assertFalse([f for f in out.Shape.Faces if type(f.Surface).__name__ == "Plane" and f.normalAt(0, 0).z > 0.999 and f.Area > 1.0],
                         "a flat strip is left on top")

    # ------------------------------------------------------------ BUG-921
    def test_partial_curved_tangent_chain_stops_at_the_planes(self):
        # a 40x40x20 plate with a 10 mm vertical round on one corner; fillet only the straight top edge
        # next to it: the chain would continue round the arc, so the blend must stop at the stop planes.
        r0 = self.env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=mm(40), width=mm(40),
                          height=mm(20))
        self.assertTrue(r0.succeeded, r0.message)
        plate = self.env.doc.Plate
        vert = next(i for i, e in enumerate(plate.Shape.Edges, 1)
                    if abs(e.Vertexes[0].Point.x) < 1e-6 and abs(e.Vertexes[0].Point.y) < 1e-6
                    and abs(e.Vertexes[-1].Point.z - e.Vertexes[0].Point.z) > 1)
        r1 = self.env.run("CAD.FILLET", base="Plate", edges=[vert], radius=mm(10))
        self.assertTrue(r1.succeeded, r1.message)
        rounded = self.env.last(r1)
        top = [i for i, e in enumerate(rounded.Shape.Edges, 1)
               if abs(e.Vertexes[0].Point.z - 20) < 1e-6 and abs(e.Vertexes[-1].Point.z - 20) < 1e-6
               and abs(e.Vertexes[0].Point.y) < 1e-6 and abs(e.Vertexes[-1].Point.y) < 1e-6
               and e.Curve.__class__.__name__ == "Line"]
        self.assertTrue(top)
        r2 = self.env.run("CAD.FILLET", base=rounded.Name, edges=[top[0]], radius=mm(3), propagate=False,
                           quiet=True)
        out = self.ok(r2)
        self.assertLess(out.Shape.Volume, rounded.Shape.Volume)
        self.assertTrue(any("stop" in w.lower() for w in r2.warnings), r2.warnings)

    # ------------------------------------------------------------ BUG-923
    def test_two_rail_sweep_across_keeps_the_profile_height(self):
        self.feat("P", square(5))
        self.feat("Path", Part.makePolygon([V(0, 0, 0), V(0, 0, 100)]))
        self.feat("G1", Part.makePolygon([V(5, 0, 0), V(5, 0, 100)]))
        self.feat("G2", Part.makePolygon([V(-5, 0, 0), V(-15, 0, 100)]))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", guide=["G1", "G2"], guide_scale="across")
        out = self.ok(r)
        bb = out.Shape.BoundBox
        self.assertAlmostEqual(bb.YMin, -5.0, delta=0.05)   # the height is not scaled
        self.assertAlmostEqual(bb.YMax, 5.0, delta=0.05)
        self.assertAlmostEqual(bb.XMin, -15.0, delta=0.05)
        self.assertAlmostEqual(out.Shape.Volume, 10.0 * 100 * 15.0, delta=15000 * 3e-3)

    def test_guides_beside_the_profile_are_accepted(self):
        self.feat("P", square(5))
        self.feat("Path", Part.makePolygon([V(0, 0, 0), V(0, 0, 100)]))
        self.feat("G1", Part.makePolygon([V(8, 0, 0), V(8, 0, 100)]))      # 3 mm outside the profile
        self.feat("G2", Part.makePolygon([V(-8, 0, 0), V(-8, 0, 100)]))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", guide=["G1", "G2"], guide_scale="across")
        out = self.ok(r)
        self.assertAlmostEqual(out.Shape.BoundBox.XMax, 8.0, delta=0.05)

    def test_guide_scale_alone_is_refused(self):
        self.feat("P", square(5))
        self.feat("Path", Part.makePolygon([V(0, 0, 0), V(0, 0, 100)]))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", guide_scale="across", quiet=True)
        self.assertFalse(r.succeeded)

    # ------------------------------------------------------------ BUG-925
    def test_exact_loft_between_sections_of_unequal_edge_counts(self):
        self.feat("S1", square(10, 0))
        self.feat("S2", Part.Wire(Part.makeCircle(8, V(0, 0, 20), V(0, 0, 1))))   # one edge
        self.feat("S3", square(6, 40))
        r = self.env.run("CAD.LOFT", sections=["S1", "S2", "S3"], interior=[{"section": 2}])
        self.ok(r)
        rep = artifact(r, "loft_conditions")
        self.assertEqual(rep["attempts"][0]["poles"], "exact")

    # ------------------------------------------------------------ BUG-927
    def test_normal_to_path_non_planar_profile_away_from_the_path_start(self):
        pts = [V(5 * math.cos(t), 5 * math.sin(t), 40 + 1.5 * math.sin(2 * t))
               for t in (2 * math.pi * i / 48 for i in range(48))]
        curve = Part.BSplineCurve()
        curve.interpolate(pts, PeriodicFlag=True)
        self.feat("W", Part.Wire(curve.toShape()))
        self.feat("Path", Part.makePolygon([V(0, 0, 0), V(0, 0, 100)]))
        r = self.env.run("CAD.SWEEP", profile="W", path="Path", profile_orientation="normal_to_path")
        out = self.ok(r)
        self.assertGreater(out.Shape.Volume, 0.0)


if __name__ == "__main__":
    unittest.main()
