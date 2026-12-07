# SPDX-License-Identifier: LGPL-2.1-or-later
"""E4 (wave E): two-guide sweeps, thin walls from non-planar / conditioned / seamed lofts,
exact seam lofts, interior face tangency, centreline lofts with sweep options and
normal-to-path non-planar profiles (BUG-923..927; native FoamCAD, run under FoamCADCmd).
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
    from a7_env import Env, mm  # noqa: E402

    V = FoamApp.Vector


def artifact(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return None


def frustum(h, a1, a2):
    return h / 3.0 * (a1 + a2 + math.sqrt(a1 * a2))


@unittest.skipIf(FoamApp is None, native_reason())
class E4SweepLoft(unittest.TestCase):
    def setUp(self):
        self.env = Env("E4SweepLoft%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))

    def feat(self, name, shape):
        obj = self.env.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        return obj.Name

    def square(self, name, half, z=0.0):
        c = [V(x, y, z) for x, y in ((-half, -half), (half, -half), (half, half), (-half, half))]
        return self.feat(name, Part.makePolygon(c + [c[0]]))

    def circle(self, name, r, z=0.0):
        return self.feat(name, Part.Wire(Part.makeCircle(r, V(0, 0, z), V(0, 0, 1))))

    def wavy(self, name, r, z, amp):
        """A closed non-planar ring: radius r at height z + amp * sin(2t)."""
        pts = [V(r * math.cos(t), r * math.sin(t), z + amp * math.sin(2 * t))
               for t in (2 * math.pi * i / 48 for i in range(48))]
        curve = Part.BSplineCurve()
        curve.interpolate(pts, PeriodicFlag=True)
        return self.feat(name, Part.Wire(curve.toShape()))

    def line(self, name, a, b):
        return self.feat(name, Part.makePolygon([V(*a), V(*b)]))

    def ok(self, result):
        self.assertTrue(result.succeeded, result.message)
        out = self.env.last(result)
        self.assertTrue(out.Shape.isValid(), "invalid shape")
        return out

    # ------------------------------------------------------------ BUG-923
    def test_two_guides_scale_and_shift_the_profile(self):
        self.square("P", 5)
        self.line("Path", (0, 0, 0), (0, 0, 100))
        self.line("G1", (5, 0, 0), (5, 0, 100))
        self.line("G2", (-5, 0, 0), (-15, 0, 100))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", guide=["G1", "G2"])
        out = self.ok(r)
        expected = frustum(100, 100.0, 400.0)
        self.assertAlmostEqual(out.Shape.Volume, expected, delta=expected * 2e-3)
        bb = out.Shape.BoundBox
        self.assertAlmostEqual(bb.XMin, -15.0, delta=0.05)
        self.assertAlmostEqual(bb.XMax, 5.0, delta=0.05)
        rep = artifact(r, "sweep_ext")["guides"]
        self.assertLess(rep["guide_deviation_mm"], 0.01)
        self.assertAlmostEqual(rep["scale_range"][1], 2.0, places=4)

    def test_two_guides_refuse_a_scale_law(self):
        self.square("P", 5)
        self.line("Path", (0, 0, 0), (0, 0, 100))
        self.line("G1", (5, 0, 0), (5, 0, 100))
        self.line("G2", (-5, 0, 0), (-15, 0, 100))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", guide=["G1", "G2"], scale=2.0, quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("scale", r.message)

    # ------------------------------------------------------------ BUG-924
    def test_thin_loft_through_non_planar_sections_is_a_wall(self):
        self.wavy("A", 10, 0, 2)
        self.wavy("B", 10, 40, 2)
        r = self.env.run("CAD.LOFT", sections=["A", "B"], thin=mm(1), thin_side="inside")
        out = self.ok(r)
        self.assertEqual(len(out.Shape.Solids), 1)
        surface = self.env.doc.getObject("LoftSurface")
        self.assertIsNotNone(surface)
        expected = surface.Shape.Area * 1.0
        self.assertAlmostEqual(out.Shape.Volume, expected, delta=expected * 0.05)
        self.assertTrue(out.Shape.isInside(V(9.5, 0, 20), 1e-6, True))
        self.assertFalse(out.Shape.isInside(V(10.5, 0, 20), 1e-6, True))

    def cap(self, shape, z):
        return [f for f in shape.Faces if abs(abs(f.normalAt(0, 0).z) - 1) < 1e-9
                and abs(f.CenterOfMass.z - z) < 1e-6]

    def test_thin_loft_with_a_normal_start_is_a_wall(self):
        self.circle("A", 5, 0)
        self.circle("B", 10, 40)
        r = self.env.run("CAD.LOFT", sections=["A", "B"], thin=mm(1), start="normal")
        out = self.ok(r)
        self.assertEqual(len(out.Shape.Solids), 1)
        caps = self.cap(out.Shape, 0) + self.cap(out.Shape, 40)
        self.assertEqual(len(caps), 2)
        self.assertAlmostEqual(caps[0].Area, math.pi * (5.5 ** 2 - 4.5 ** 2), delta=0.05)
        self.assertAlmostEqual(caps[1].Area, math.pi * (10.5 ** 2 - 9.5 ** 2), delta=0.05)
        # the normal start: the outer wall leaves the start cap straight up
        p = V(5.5, 0, 0.05)
        face = min(out.Shape.Faces, key=lambda f: f.distToShape(Part.Vertex(p))[0])
        u, v = face.Surface.parameter(p)
        self.assertLess(abs(face.normalAt(u, v).z), 0.05)

    def test_thin_seamed_loft_is_a_wall(self):
        self.square("A", 5, 0)
        self.square("B", 5, 20)
        pick = next(i for i, v in enumerate(self.env.doc.B.Shape.Vertexes, 1)
                    if abs(v.Point.x - 5) < 1e-9 and abs(v.Point.y + 5) < 1e-9)
        r = self.env.run("CAD.LOFT", sections=["A", "B"], seams=["A.Vertex1", "B.Vertex%d" % pick],
                         thin=mm(0.5))
        out = self.ok(r)
        self.assertEqual(len(out.Shape.Solids), 1)
        ring = 110 + math.pi * 0.25 ** 2 - 9.5 ** 2   # round-cornered outer loop minus the sharp inner one
        for z in (0, 20):
            caps = self.cap(out.Shape, z)
            self.assertEqual(len(caps), 1)
            self.assertAlmostEqual(caps[0].Area, ring, delta=1e-3)
        a = self.env.doc.A.Shape.Vertexes[0].Point * 0.95
        a.z = 0
        q = V(4.75, -4.75, 20)
        twisted = [e for e in out.Shape.Edges if len(e.Vertexes) == 2 and {
            tuple(round(c, 6) for c in v.Point) for v in e.Vertexes} == {
            tuple(round(c, 6) for c in a), tuple(round(c, 6) for c in q)}]
        self.assertEqual(len(twisted), 1, "the inner wall's seam runs between the picked corners")

    def test_thin_sweep_of_a_non_planar_profile_is_a_wall(self):
        self.wavy("P", 10, 0, 1)
        self.line("Path", (0, 0, 0), (0, 0, 50))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", thin=mm(1))
        out = self.ok(r)
        self.assertEqual(artifact(r, "sweep_ext")["thin"]["kind"], "surface offset")
        expected = self.env.doc.getObject("SweepSurface").Shape.Area * 1.0
        self.assertAlmostEqual(out.Shape.Volume, expected, delta=expected * 0.05)

    def test_thin_sweep_of_a_placed_sketch_keeps_both_loops_in_place(self):
        """BUG-2355 pattern: the unoffset loop of a thin wall was the sketch's own wire; the recompute dropped its
        Placement, so with thin_side inside/outside the wall missed its other loop ("does not touch")."""
        self.line("Path", (50, 20, 10), (90, 20, 10))
        self.assertTrue(self.env.run("CAD.SKETCH.CREATE", name="S", plane="YZ",
                                     position=(mm(50), mm(20), mm(10))).succeeded)
        self.assertTrue(self.env.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="S", geometry="circle",
                                     center=(mm(0), mm(0)), radius=mm(5)).succeeded)
        for side, (outer, inner) in (("inside", (5, 4)), ("outside", (6, 5))):
            out = self.ok(self.env.run("CAD.SWEEP", profile="S", path="Path", thin=mm(1), thin_side=side,
                                       name="T" + side))
            want = math.pi * (outer * outer - inner * inner) * 40
            self.assertAlmostEqual(out.Shape.Volume, want, delta=want * 0.01)
            box = out.Shape.BoundBox
            self.assertAlmostEqual(box.Center.y, 20.0, delta=0.01)
            self.assertAlmostEqual(box.Center.z, 10.0, delta=0.01)
            self.assertAlmostEqual(box.YLength, 2 * outer, delta=0.05)

    def arc(self, name, z=0.0):
        self.feat(name, Part.Wire(Part.makeCircle(10, V(0, 0, z), V(0, 0, 1), 0, 90)))

    def test_thin_sweep_of_an_open_profile_is_a_one_sided_wall(self):
        """BUG-924: thin_side left / right on an open section puts the whole wall on one side."""
        inner = math.pi / 4 * (100 - 81) * 30   # band 1 mm inside the quarter arc, 30 mm long
        outer = math.pi / 4 * (121 - 100) * 30  # band 1 mm outside it
        volumes = {}
        for side in ("left", "right"):
            self.arc("P" + side)
            self.line("Path" + side, (0, 0, 0), (0, 0, 30))
            r = self.env.run("CAD.SWEEP", profile="P" + side, path="Path" + side, thin=mm(1),
                             thin_side=side, name="Wall" + side)
            out = self.ok(r)
            self.assertEqual(len(out.Shape.Solids), 1)
            self.assertEqual(artifact(r, "sweep_ext")["thin"]["kind"], "outline")
            volumes[side] = out.Shape.Volume
        self.assertAlmostEqual(min(volumes.values()), inner, delta=inner * 5e-3)
        self.assertAlmostEqual(max(volumes.values()), outer, delta=outer * 5e-3)

    def test_thin_loft_of_open_sections_is_a_one_sided_wall(self):
        self.arc("A", 0)
        self.arc("B", 40)
        r = self.env.run("CAD.LOFT", sections=["A", "B"], thin=mm(1), thin_side="left")
        out = self.ok(r)
        inner = math.pi / 4 * (100 - 81) * 40
        outer = math.pi / 4 * (121 - 100) * 40
        v = out.Shape.Volume
        self.assertTrue(abs(v - inner) < inner * 5e-3 or abs(v - outer) < outer * 5e-3, v)

    def test_open_section_still_refuses_inside_and_a_closed_section_refuses_left(self):
        self.arc("P")
        self.line("Path", (0, 0, 0), (0, 0, 30))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", thin=mm(1), thin_side="inside", quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("left", r.message)
        self.square("Q", 5)
        r = self.env.run("CAD.SWEEP", profile="Q", path="Path", thin=mm(1), thin_side="left", quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("open section", r.message)

    # ------------------------------------------------------------ BUG-925
    def test_seam_loft_reproduces_the_sections_exactly(self):
        self.square("A", 5, 0)
        self.square("B", 5, 20)
        r = self.env.run("CAD.LOFT", sections=["A", "B"], seams=["A.Vertex1", "B.Vertex2"])
        out = self.ok(r)
        rep = artifact(r, "loft_conditions")
        self.assertTrue(rep["exact_sections"])
        self.assertLess(rep["section_fit_mm"], 1e-9)
        a = self.env.doc.A.Shape
        b = self.env.doc.B.Shape
        for wire in (a, b):
            for p in wire.discretize(64):
                self.assertLess(out.Shape.distToShape(Part.Vertex(p))[0], 1e-6)
        caps = [f for f in out.Shape.Faces if abs(abs(f.normalAt(0, 0).z) - 1) < 1e-9]
        self.assertEqual(len(caps), 2)
        for cap in caps:
            self.assertAlmostEqual(cap.Area, 100.0, places=6)

    def test_thin_wall_of_round_sections_with_a_normal_interior_is_hollow(self):
        """E4 GUI finding: one-edge sections keep the fitted ladder, so the wall cut is valid."""
        for name, r, z in (("S1", 5, 0), ("S2", 10, 50), ("S3", 5, 100)):
            self.circle(name, r, z)
        r = self.env.run("CAD.LOFT", sections=["S1", "S2", "S3"], interior=[{"section": 2}], thin=mm(1))
        out = self.ok(r)
        self.assertTrue(out.Shape.isValid())
        self.assertEqual(len(out.Shape.Solids), 1)
        self.assertFalse(out.Shape.isInside(V(0, 0, 50), 1e-6, True))
        self.assertTrue(out.Shape.isInside(V(10.0, 0, 50), 1e-6, True))

    # ------------------------------------------------------------ BUG-926
    def test_interior_section_tangent_to_a_face(self):
        self.circle("S1", 5, 0)
        self.circle("S2", 10, 50)
        self.circle("S3", 5, 100)
        self.feat("Cone", Part.makeCone(12, 8, 40, V(0, 0, 30)))
        side = next(i for i, f in enumerate(self.env.doc.Cone.Shape.Faces, 1) if "Cone" in f.Surface.TypeId)
        r = self.env.run("CAD.LOFT", sections=["S1", "S2", "S3"],
                         interior=[{"section": 2, "face": "Cone.Face%d" % side}])
        out = self.ok(r)
        rep = artifact(r, "loft_conditions")["interior"][0]
        self.assertEqual(rep["condition"], "tangent")
        self.assertLessEqual(rep["max_angle_deg"], 0.5)
        face = min(out.Shape.Faces, key=lambda f: f.distToShape(Part.Vertex(V(10, 0, 50)))[0])
        u, v = face.Surface.parameter(V(10, 0, 50))
        n = face.normalAt(u, v)
        want = V(1, 0, 0.1).normalize()
        self.assertGreater(abs(n.dot(want)), math.cos(math.radians(0.5)),
                           "the loft is tangent to the cone at the middle section")

    def test_centreline_loft_takes_sweep_orientation_and_transition(self):
        self.circle("S1", 5, 0)
        self.circle("S2", 8, 50)
        self.line("Spine", (0, 0, 0), (0, 0, 50))
        r = self.env.run("CAD.LOFT", sections=["S1", "S2"], centerline="Spine", mode="fixed",
                         transition="Round corner")
        out = self.ok(r)
        expected = math.pi * frustum(50, 25.0, 64.0)
        self.assertAlmostEqual(out.Shape.Volume, expected, delta=expected * 5e-3)

    def test_centreline_loft_still_refuses_the_one_guide_scaling(self):
        self.circle("S1", 5, 0)
        self.circle("S2", 8, 50)
        self.line("Spine", (0, 0, 0), (0, 0, 50))
        self.line("G", (5, 0, 0), (8, 0, 50))
        r = self.env.run("CAD.LOFT", sections=["S1", "S2"], centerline="Spine", guide="G", quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("guide", r.message)

    # ------------------------------------------------------------ BUG-927
    def test_normal_to_path_turns_a_non_planar_profile(self):
        t = math.radians(30)
        pts = []
        for i in range(48):
            a = 2 * math.pi * i / 48
            x, y, w = 5 * math.cos(a), 5 * math.sin(a), 0.5 * math.sin(2 * a)
            pts.append(V(x, y * math.cos(t) - w * math.sin(t), y * math.sin(t) + w * math.cos(t) + 20))
        curve = Part.BSplineCurve()
        curve.interpolate(pts, PeriodicFlag=True)
        self.feat("P", Part.Wire(curve.toShape()))
        self.line("Path", (0, 0, 0), (0, 0, 60))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", profile_orientation="normal_to_path",
                         solid=False)
        self.ok(r)
        turned = self.env.doc.getObject("PNormal")
        self.assertAlmostEqual(float(getattr(turned.Turned, 'Value', turned.Turned)), 30.0, delta=0.01)


if __name__ == "__main__":
    unittest.main()
