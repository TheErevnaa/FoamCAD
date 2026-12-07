# SPDX-License-Identifier: LGPL-2.1-or-later
"""E4 (wave E): exact section blends behind CAD.FILLET (native FoamCAD, run under FoamCADCmd).

BUG-920 conic / asymmetric rounds and hold lines, BUG-921 propagate=False on part of a tangent
chain and face fillets between non-adjacent faces, BUG-922 the exact full round, BUG-1051 the
fillet suite on a PartDesign Body. Volumes are checked against closed forms.
"""

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is not None:
    from a7_env import Env, mm  # noqa: E402
    from foamcad.facade import Quantity  # noqa: E402

CORNER = 1.0 - math.pi / 4.0


def artifact(result, kind):
    return next((item.payload for item in result.artifacts if item.kind == kind), None)


def edge_between(shape, a, b):
    for i, e in enumerate(shape.Edges, 1):
        ps = [v.Point for v in e.Vertexes]
        if len(ps) == 2 and {tuple(round(c, 6) for c in p) for p in ps} == {a, b}:
            return i
    raise AssertionError(f"no edge {a} - {b}")


def face_where(shape, test):
    return next(i for i, f in enumerate(shape.Faces, 1) if test(f.CenterOfMass, f.normalAt(0, 0)))


@unittest.skipIf(FoamApp is None, native_reason())
class SectionBlends(unittest.TestCase):
    def setUp(self):
        self.env = Env("E4Blend%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))

    def block(self, name="Block", l=40, w=30, h=20):
        self.env.box(name, l, w, h)
        return self.env.doc.getObject(name)

    def test_asymmetric_round_removes_the_conic_area(self):
        block = self.block()
        edge = edge_between(block.Shape, (0.0, 0.0, 20.0), (40.0, 0.0, 20.0))
        r = self.env.run("CAD.FILLET", base="Block", edges=[edge], distances=[mm(3), mm(5)])
        self.assertTrue(r.succeeded, r.message)
        out = self.env.last(r)
        info = artifact(r, "fillet_suite")["section"]["edges"][0]
        self.assertEqual(info["distances_mm"], [3.0, 5.0])
        # quarter-ellipse-like conic with circular weight: area from the section face itself
        self.assertAlmostEqual(block.Shape.Volume - out.Shape.Volume, info["section_area_mm2"] * 40, places=4)
        self.assertTrue(out.Shape.isValid() and len(out.Shape.Solids) == 1)
        # the blend reaches 3 mm along one face and 5 mm along the other
        bb = [f for f in out.Shape.Faces if type(f.Surface).__name__ != "Plane"][0].BoundBox
        self.assertEqual(sorted([round(bb.YLength, 6), round(bb.ZLength, 6)]), [3.0, 5.0])

    def test_rho_point_five_is_a_parabola(self):
        block = self.block()
        edge = edge_between(block.Shape, (0.0, 0.0, 20.0), (40.0, 0.0, 20.0))
        r = self.env.run("CAD.FILLET", base="Block", edges=[edge], radius=mm(4), rho=Quantity(0.5, "ratio"))
        self.assertTrue(r.succeeded, r.message)
        # parabola over a right corner with legs d: the corner-to-curve area is a third of the d^2 / 2 triangle
        removed = block.Shape.Volume - self.env.last(r).Shape.Volume
        self.assertAlmostEqual(removed, 16.0 / 6.0 * 40, places=4)

    def test_circular_section_matches_the_occt_fillet(self):
        block = self.block()
        edge = edge_between(block.Shape, (0.0, 0.0, 20.0), (40.0, 0.0, 20.0))
        r = self.env.run("CAD.FILLET", base="Block", edges=[edge], rows=[{"edges": [edge], "radius": mm(4),
                                                                          "rho": 0.5 ** 0.5 / (1 + 0.5 ** 0.5)}])
        self.assertTrue(r.succeeded, r.message)
        removed = block.Shape.Volume - self.env.last(r).Shape.Volume
        self.assertAlmostEqual(removed, 16 * CORNER * 40, delta=1e-6 * 40 * 16)

    def test_concave_conic_adds_material(self):
        self.env.box("Floor", 40, 30, 10)
        self.env.box("Wall", 40, 10, 30)
        r = self.env.run("CAD.BOOLEAN.FUSE", base="Floor", tool="Wall", name="L")
        self.assertTrue(r.succeeded, r.message)
        lshape = self.env.last(r)
        edge = edge_between(lshape.Shape, (0.0, 10.0, 10.0), (40.0, 10.0, 10.0))
        r = self.env.run("CAD.FILLET", base=lshape.Name, edges=[edge], distances=[mm(3), mm(3)], rho=Quantity(0.5, "ratio"))
        self.assertTrue(r.succeeded, r.message)
        self.assertAlmostEqual(self.env.last(r).Shape.Volume - lshape.Shape.Volume, 9.0 / 6.0 * 40, places=4)

    def test_hold_line_sets_the_contact_line(self):
        block = self.block()
        edge = edge_between(block.Shape, (0.0, 0.0, 20.0), (40.0, 0.0, 20.0))
        import Part
        hold = self.env.doc.addObject("Part::Feature", "Hold")
        hold.Shape = Part.LineSegment(FoamApp.Vector(0, 2, 20), FoamApp.Vector(40, 6, 20)).toShape()
        r = self.env.run("CAD.FILLET", base="Block", edges=[edge], hold_line="Hold")
        self.assertTrue(r.succeeded, r.message)
        info = artifact(r, "fillet_suite")["hold_lines"][0]
        self.assertAlmostEqual(info["radius_mm"][0], 2.0, places=6)
        self.assertAlmostEqual(info["radius_mm"][-1], 6.0, places=6)
        self.assertLess(info["deviation_mm"], 1e-3)

    def test_hold_line_off_the_faces_is_refused(self):
        self.block()
        import Part
        hold = self.env.doc.addObject("Part::Feature", "Hold")
        hold.Shape = Part.LineSegment(FoamApp.Vector(0, 2, 25), FoamApp.Vector(40, 6, 25)).toShape()
        edge = edge_between(self.env.doc.Block.Shape, (0.0, 0.0, 20.0), (40.0, 0.0, 20.0))
        r = self.env.run("CAD.FILLET", base="Block", edges=[edge], hold_line="Hold", quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("does not lie on either face", r.message)

    def _plate(self):
        self.env.box("Plate", 40, 30, 5)
        plate = self.env.doc.Plate
        vertical = [i for i, e in enumerate(plate.Shape.Edges, 1)
                    if abs(e.BoundBox.ZLength - 5) < 1e-6 and e.BoundBox.XLength < 1e-6]
        r = self.env.run("CAD.FILLET", base="Plate", edges=vertical, radius=mm(5), name="Rounded")
        self.assertTrue(r.succeeded, r.message)
        rounded = self.env.doc.Rounded
        loop = [i for i, e in enumerate(rounded.Shape.Edges, 1)
                if abs(e.BoundBox.ZMin - 5) < 1e-6 and abs(e.BoundBox.ZMax - 5) < 1e-6]
        straight = [i for i in loop if type(rounded.Shape.Edges[i - 1].Curve).__name__ == "Line"]
        return rounded, loop, straight

    def test_propagate_off_rounds_only_the_picked_straight_edge(self):
        rounded, loop, straight = self._plate()
        self.assertEqual((len(loop), len(straight)), (8, 4))
        pick = straight[0]
        length = rounded.Shape.Edges[pick - 1].Length
        r = self.env.run("CAD.FILLET", base="Rounded", edges=[pick], radius=mm(1), propagate=False)
        self.assertTrue(r.succeeded, r.message)
        report = artifact(r, "fillet_suite")
        self.assertEqual(report["propagated_edges"], [])
        self.assertEqual(sorted(report["stops_short_of"] + [pick]), sorted(loop))
        removed = rounded.Shape.Volume - self.env.last(r).Shape.Volume
        self.assertAlmostEqual(removed, CORNER * length, delta=1e-6 * length)

    def test_propagate_off_on_an_arc_stops_at_the_planes(self):
        # E5 (BUG-921): no longer refused; OCCT blends the chain and the blend is cut back to planes
        rounded, loop, straight = self._plate()
        arc = next(i for i in loop if i not in straight)
        r = self.env.run("CAD.FILLET", base="Rounded", edges=[arc], radius=mm(1), propagate=False, quiet=True)
        self.assertTrue(r.succeeded, r.message)
        report = artifact(r, "fillet_suite")
        self.assertEqual(sorted(report["stops_short_of"] + [arc]), sorted(loop))

    def test_face_fillet_across_a_chamfer(self):
        block = self.block()
        edge = edge_between(block.Shape, (0.0, 0.0, 20.0), (40.0, 0.0, 20.0))
        r = self.env.run("CAD.CHAMFER", base="Block", edges=[edge], distance=mm(2), name="Ch")
        self.assertTrue(r.succeeded, r.message)
        ch = self.env.doc.Ch
        top = face_where(ch.Shape, lambda c, n: abs(n.z - 1) < 1e-9)
        front = face_where(ch.Shape, lambda c, n: abs(n.y + 1) < 1e-9)
        r = self.env.run("CAD.FILLET", base="Ch", face_fillet={"faces": [top, front], "radius": mm(4)})
        self.assertTrue(r.succeeded, r.message)
        removed = ch.Shape.Volume - self.env.last(r).Shape.Volume
        # the round of r 4 removes 16 (1 - pi/4) per mm; the 2 mm chamfer had removed 2 already
        self.assertAlmostEqual(removed, (16 * CORNER - 2) * 40, delta=1e-5)
        self.assertEqual(artifact(r, "fillet_suite")["face_fillet"]["faces"], sorted([top, front]))

    def test_face_fillet_on_parallel_faces_is_refused(self):
        block = self.block()
        top = face_where(block.Shape, lambda c, n: abs(n.z - 1) < 1e-9)
        bottom = face_where(block.Shape, lambda c, n: abs(n.z + 1) < 1e-9)
        r = self.env.run("CAD.FILLET", base="Block", face_fillet={"faces": [top, bottom], "radius": mm(2)},
                         quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("parallel", r.message)

    def test_full_round_is_exact(self):
        block = self.block("Rib", 40, 6, 20)
        top = face_where(block.Shape, lambda c, n: abs(n.z - 1) < 1e-9)
        sides = [face_where(block.Shape, lambda c, n: abs(n.y + 1) < 1e-9),
                 face_where(block.Shape, lambda c, n: abs(n.y - 1) < 1e-9)]
        r = self.env.run("CAD.FILLET", base="Rib", full_round={"face": top, "sides": sides})
        self.assertTrue(r.succeeded, r.message)
        out = self.env.last(r)
        info = artifact(r, "fillet_suite")["full_round"]
        self.assertEqual((info["method"], info["strip_mm"]), ("exact", 0.0))
        self.assertAlmostEqual(block.Shape.Volume - out.Shape.Volume, 2 * 9 * CORNER * 40, places=6)
        self.assertEqual(sorted(type(f.Surface).__name__ for f in out.Shape.Faces).count("Cylinder"), 1)
        self.assertAlmostEqual(out.FullRoundStrip.Value, 0.0)

    def test_suite_on_a_body(self):
        doc = self.env.doc
        body = doc.addObject("PartDesign::Body", "Body")
        box = doc.addObject("PartDesign::AdditiveBox", "Box")
        body.addObject(box)
        box.Length, box.Width, box.Height = 40, 30, 20
        doc.recompute()
        edge = edge_between(body.Shape, (0.0, 0.0, 20.0), (40.0, 0.0, 20.0))
        r = self.env.run("CAD.FILLET", base="Body", edges=[edge], distances=[mm(3), mm(5)], name="Conic")
        self.assertTrue(r.succeeded, r.message)
        conic = doc.Conic
        self.assertEqual(conic.TypeId, "PartDesign::FeaturePython")
        self.assertEqual(body.Tip.Name, "Conic")
        self.assertLess(body.Shape.Volume, 24000 - 100)
        # a chordal width on the Body tip (the B2 suite, no longer Part-only)
        top = [i for i, e in enumerate(body.Shape.Edges, 1)
               if abs(e.BoundBox.ZMin) < 1e-6 and abs(e.BoundBox.ZMax) < 1e-6 and e.BoundBox.XLength > 39]
        r = self.env.run("CAD.FILLET", base="Body", edges=top[:1], width=mm(2), name="Chord")
        self.assertTrue(r.succeeded, r.message)
        self.assertEqual(body.Tip.Name, "Chord")
        # editing the Body's first feature flows through both blends
        box.Length = 50
        doc.recompute()
        self.assertTrue(body.Shape.isValid())
        self.assertGreater(body.Shape.BoundBox.XLength, 49.9)


if __name__ == "__main__":
    unittest.main()
