# SPDX-License-Identifier: LGPL-2.1-or-later
"""E6 rows BUG-920 (conic on curved edges), BUG-922 (curved full round), BUG-926 (twist/guide loft).

Native FoamCAD, run under FoamCADCmd. Written under the build freeze: NOT yet run, expectations are closed
forms. Run: FoamCADCmd Test/test_e5_agent2_native.py (or run_checks.py --filter e5_agent2)."""

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is not None:
    import Part  # noqa: E402
    from a7_env import Env, deg, mm  # noqa: E402

    V = FoamApp.Vector


def rect(w, h, z):
    return Part.makePolygon([V(-w, -h, z), V(w, -h, z), V(w, h, z), V(-w, h, z), V(-w, -h, z)])


@unittest.skipIf(FoamApp is None, native_reason())
class E6Agent2(unittest.TestCase):
    def setUp(self):
        self.env = Env("E6A2%d" % id(self))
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

    def path(self, length, name="Path"):
        return self.feat(name, Part.makePolygon([V(0, 0, 0), V(0, 0, length)]))

    # ------------------------------------------------------------ BUG-926
    def test_three_section_twist_turns_follows_the_path(self):
        # 20 x 10 rectangles at z = 0, 25, 50 on a straight path; a quarter turn over the path: the mid
        # slice is turned 45 deg (bounding box (20 + 10) / sqrt 2 each way), the end 90 deg (10 x 20).
        names = [self.feat("S%d" % i, rect(10, 5, z)) for i, z in enumerate((0, 25, 50))]
        r = self.env.run("CAD.LOFT", sections=names, centerline=self.path(50), twist_turns=0.25)
        out = self.ok(r)
        mid = Part.Compound(out.Shape.slice(V(0, 0, 1), 25.0)).BoundBox
        self.assertAlmostEqual(mid.XLength, 30 / math.sqrt(2), delta=0.3)
        self.assertAlmostEqual(mid.YLength, 30 / math.sqrt(2), delta=0.3)
        end = Part.Compound(out.Shape.slice(V(0, 0, 1), 49.99)).BoundBox
        self.assertAlmostEqual(end.XLength, 10.0, delta=0.3)
        self.assertAlmostEqual(end.YLength, 20.0, delta=0.3)

    def test_interior_section_is_tangent_to_its_face(self):
        # circles r8 / r10 / r8 at z = 0 / 20 / 40; the middle one lies on a cylinder r10. With interior
        # {section: 2, face} the loft crosses it tangent to the cylinder: normal.z ~ 0 along that circle.
        cyl = self.feat("Cyl", Part.makeCylinder(10, 40))
        circles = [self.feat("C%d" % i, Part.makeCircle(rad, V(0, 0, z))) for i, (rad, z)
                   in enumerate(((8, 0), (10, 20), (8, 40)))]
        r = self.env.run("CAD.LOFT", sections=circles, interior=[{"section": 2, "face": cyl + ".Face1"}])
        out = self.ok(r)
        worst = 0.0
        for k in range(8):
            a = 2 * math.pi * k / 8
            p = V(10 * math.cos(a), 10 * math.sin(a), 20)
            face = next(f for f in out.Shape.Faces if f.distToShape(Part.Vertex(p))[0] < 1e-4
                        and type(f.Surface).__name__ != "Plane")
            u, v = face.Surface.parameter(p)
            worst = max(worst, abs(face.normalAt(u, v).z))
        self.assertLess(worst, 0.02, "the loft kinks across the interior section (normal.z %.4f)" % worst)

    def test_twist_on_two_section_centreline_loft(self):
        a, b = self.feat("A", Part.Face(Part.Wire(rect(10, 5, 0)))), self.feat("B", Part.Face(Part.Wire(rect(10, 5, 40))))
        r = self.env.run("CAD.LOFT", sections=[a, b], centerline=self.path(40), twist=deg(90))
        out = self.ok(r)
        top = [f for f in out.Shape.Faces if abs(f.CenterOfMass.z - 40) < 1e-6][0].BoundBox
        self.assertAlmostEqual(top.XLength, 10.0, delta=0.05)  # 20 x 10 rectangle turned 90 deg
        self.assertAlmostEqual(top.YLength, 20.0, delta=0.05)

    def test_guide_scales_a_centreline_loft(self):
        a, b = self.feat("A", Part.Face(Part.Wire(rect(10, 10, 0)))), self.feat("B", Part.Face(Part.Wire(rect(10, 10, 40))))
        r = self.env.run("CAD.LOFT", sections=[a, b], centerline=self.path(40), scale=[[0, 1.0], [1, 2.0]])
        out = self.ok(r)
        top = [f for f in out.Shape.Faces if abs(f.CenterOfMass.z - 40) < 1e-6][0].BoundBox
        self.assertAlmostEqual(top.XLength, 40.0, delta=0.1)

    # ------------------------------------------------------------ BUG-922
    def test_full_round_between_cylinders(self):
        # a 30 mm annulus 8 high: outer r=30, inner r=15 -> full round of the top face, radius 7.5
        ring = Part.makeCylinder(30, 8).cut(Part.makeCylinder(15, 8))
        base = self.feat("Ring", ring)
        top = next(i for i, f in enumerate(ring.Faces, 1) if abs(f.CenterOfMass.z - 8) < 1e-6)
        sides = [i for i, f in enumerate(ring.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]
        r = self.env.run("CAD.FILLET", base=base, full_round={"face": top, "sides": sides})
        out = self.ok(r)
        info = next(i.payload for i in r.artifacts if i.kind == "fillet_suite")["full_round"]
        self.assertEqual(info["method"], "exact_rolling")
        self.assertAlmostEqual(info["radius_mm"], 7.5, delta=0.05)
        self.assertFalse([f for f in out.Shape.Faces if f.normalAt(0, 0).z > 0.999 and f.Area > 1.0])

    # ------------------------------------------------------------ BUG-920
    def test_conic_on_circular_edge_between_plane_and_cylinder(self):
        cyl = Part.makeCylinder(20, 30)
        base = self.feat("Cyl", cyl)
        edge = next(i for i, e in enumerate(cyl.Edges, 1)
                    if type(e.Curve).__name__ == "Circle" and abs(e.Vertexes[0].Point.z - 30) < 1e-6)
        r = self.env.run("CAD.FILLET", base=base, edges=[edge], radius=mm(4), rho=0.6)
        out = self.ok(r)
        removed = cyl.Volume - out.Shape.Volume
        self.assertGreater(removed, 0.0)
        # circular round removes (1 - pi/4) r^2 * 2 pi R (R about 20 - 0.2 r); a conic with rho 0.6 is fuller
        self.assertLess(removed, 2 * math.pi * 20 * 16.0 * 0.5)
        self.assertEqual(len(out.Shape.Solids), 1)

    def test_setback_stops_the_rounds_short_of_the_corner(self):
        r0 = self.env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=mm(40), width=mm(40), height=mm(40))
        self.assertTrue(r0.succeeded, r0.message)
        shape = self.env.doc.Blk.Shape
        at_origin = [i for i, e in enumerate(shape.Edges, 1)
                     if any(v.Point.Length < 1e-6 for v in e.Vertexes)]
        self.assertEqual(len(at_origin), 3)
        r = self.env.run("CAD.FILLET", base="Blk", edges=at_origin, radius=mm(4), setback=mm(8))
        out = self.ok(r)
        self.assertEqual(len(out.Shape.Solids), 1)
        facets = [f for f in out.Shape.Faces if type(f.Surface).__name__ == "Plane"
                  and abs(f.normalAt(0, 0).dot(V(-1, -1, -1)) / math.sqrt(3) - 1.0) < 1e-6
                  and abs((f.CenterOfMass.x + f.CenterOfMass.y + f.CenterOfMass.z) - 8.0) < 1e-4]
        self.assertTrue(facets, "no corner facet on x + y + z = 8")
        self.assertLess(out.Shape.Volume, shape.Volume)


if __name__ == "__main__":
    unittest.main()
