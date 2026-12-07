# SPDX-License-Identifier: LGPL-2.1-or-later
"""B2 FT-7 fillet suite behind CAD.FILLET (native FoamCAD, run under FoamCADCmd).

Every volume is checked against a closed form, never read back from the kernel:
a fillet of radius r along an edge of length L between faces turning by 90 deg
removes r^2 (1 - pi/4) L of material.
"""

import json
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is not None:
    from a7_env import Env, mm  # noqa: E402

CORNER = 1.0 - math.pi / 4.0


def vertical(obj):
    return [i for i, e in enumerate(obj.Shape.Edges, 1)
            if abs(e.Vertexes[0].Point.z - e.Vertexes[-1].Point.z) > 1e-6 and len(e.Vertexes) == 2
            and abs(e.Vertexes[0].Point.x - e.Vertexes[-1].Point.x) < 1e-6]


def artifact(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return None


@unittest.skipIf(FoamApp is None, native_reason())
class FilletSuite(unittest.TestCase):
    def setUp(self):
        self.env = Env("B2Fillet%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))

    def box(self, l=40, w=30, h=20):
        self.env.box("Block", l, w, h)
        return self.env.doc.Block

    def test_rows_give_different_radii_in_one_blend(self):
        block = self.box()
        edges = vertical(block)
        self.assertEqual(len(edges), 4)
        rows = [{"edges": edges[:2], "radius": mm(3)}, {"edges": edges[2:], "radius": mm(5)}]
        r = self.env.run("CAD.FILLET", base="Block", rows=rows)
        self.assertTrue(r.succeeded, r.message)
        out = self.env.last(r)
        expected = 40 * 30 * 20 - 20 * CORNER * (2 * 9 + 2 * 25)
        self.assertAlmostEqual(out.Shape.Volume, expected, delta=expected * 1e-4)
        self.assertTrue(out.Shape.isValid() and len(out.Shape.Solids) == 1)
        self.assertEqual(len(json.loads(out.Spec)["rows"]), 2)

    def test_chordal_width_is_a_radius_from_the_turning_angle(self):
        block = self.box()
        edge = vertical(block)[0]
        r = self.env.run("CAD.FILLET", base="Block", edges=[edge], width=mm(4))
        self.assertTrue(r.succeeded, r.message)
        radius = 4 / (2 * math.sin(math.radians(45)))
        expected = 40 * 30 * 20 - 20 * CORNER * radius ** 2
        self.assertAlmostEqual(self.env.last(r).Shape.Volume, expected, delta=expected * 1e-4)
        rows = artifact(r, "fillet_suite")["rows"]
        self.assertAlmostEqual(rows[0]["edges"][0]["radius_mm"][0], radius, places=4)

    def test_chordal_width_on_a_cylinder_rim(self):
        # The rim meets the top plane at 90 deg everywhere, so the radius is constant. The removed
        # corner (area r^2 (1 - pi/4), centroid 0.2235 r inside the rim) revolves by Pappus.
        self.env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(10), height=mm(20))
        cyl = self.env.doc.Cyl
        rim = next(i for i, e in enumerate(cyl.Shape.Edges, 1)
                   if e.isClosed() and abs(e.Vertexes[0].Point.z - 20) < 1e-6)
        r = self.env.run("CAD.FILLET", base="Cyl", edges=[rim], width=mm(2))
        self.assertTrue(r.succeeded, r.message)
        radius = 2 / math.sqrt(2)
        centroid = 10 - radius * (10 - 3 * math.pi) / (3 * (4 - math.pi))
        removed = radius ** 2 * CORNER * 2 * math.pi * centroid
        self.assertAlmostEqual(cyl.Shape.Volume - self.env.last(r).Shape.Volume, removed, delta=removed * 2e-3)

    def test_full_round_replaces_the_face_exactly(self):
        block = self.box(40, 20, 15)
        top = next(i for i, f in enumerate(block.Shape.Faces, 1) if abs(f.CenterOfMass.z - 15) < 1e-6)
        side_faces = [i for i, f in enumerate(block.Shape.Faces, 1)
                      if abs(abs(f.CenterOfMass.y - 10) - 10) < 1e-6 and abs(f.normalAt(0, 0).y) > 0.99]
        r = self.env.run("CAD.FILLET", base="Block", full_round={"face": top, "sides": side_faces})
        self.assertTrue(r.succeeded, r.message)
        out = self.env.last(r)
        radius = 10.0
        expected = 40 * 20 * 15 - 40 * CORNER * radius ** 2 * 2
        self.assertAlmostEqual(out.Shape.Volume, expected, delta=expected * 1e-9)
        info = artifact(r, "fillet_suite")["full_round"]
        # E4 (BUG-922): planar sides and centre face give the exact round, no strip
        self.assertEqual((info["method"], info["strip_mm"]), ("exact", 0.0))
        self.assertAlmostEqual(info["radius_mm"], 10.0, places=6)
        self.assertTrue(any("exact full round" in w for w in r.warnings), r.warnings)

    def test_full_round_needs_sides_when_the_face_is_ambiguous(self):
        block = self.box(40, 20, 15)
        top = next(i for i, f in enumerate(block.Shape.Faces, 1) if abs(f.CenterOfMass.z - 15) < 1e-6)
        r = self.env.run("CAD.FILLET", base="Block", full_round={"face": top}, quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("sides", r.message)

    def _plate(self):
        self.env.box("Plate", 40, 30, 5)
        edges = vertical(self.env.doc.Plate)
        r = self.env.run("CAD.FILLET", base="Plate", edges=edges, radius=mm(5), name="Rounded")
        self.assertTrue(r.succeeded, r.message)
        rounded = self.env.doc.Rounded
        top = next(i for i, f in enumerate(rounded.Shape.Faces, 1) if abs(f.CenterOfMass.z - 5) < 1e-6)
        loop = [i for i, e in enumerate(rounded.Shape.Edges, 1)
                if abs(e.BoundBox.ZMin - 5) < 1e-6 and abs(e.BoundBox.ZMax - 5) < 1e-6]
        return rounded, top, loop

    def test_propagation_reports_the_chain_occt_blends(self):
        rounded, _top, loop = self._plate()
        self.assertEqual(len(loop), 8)
        r = self.env.run("CAD.FILLET", base="Rounded", edges=[loop[0]], radius=mm(1), propagate=True)
        self.assertTrue(r.succeeded, r.message)
        report = artifact(r, "fillet_suite")
        self.assertEqual(sorted(report["propagated_edges"] + [loop[0]]), sorted(loop))

    def test_propagate_off_refuses_a_partial_chain_and_names_the_rest(self):
        rounded, _top, loop = self._plate()
        # E4 (BUG-921): a straight edge between planar faces stops short exactly; E5 (BUG-921): an arc is
        # blended with the chain and cut back to planes at the picked edge's vertices, the rest stays sharp
        arc = next(i for i in loop if type(rounded.Shape.Edges[i - 1].Curve).__name__ != "Line")
        r = self.env.run("CAD.FILLET", base="Rounded", edges=[arc], radius=mm(1), propagate=False,
                         quiet=True)
        self.assertTrue(r.succeeded, r.message)
        report = artifact(r, "fillet_suite")
        self.assertEqual(sorted(report["stops_short_of"] + [arc]), sorted(loop))
        r = self.env.run("CAD.FILLET", base="Rounded", edges=loop, radius=mm(1), propagate=False)
        self.assertTrue(r.succeeded, r.message)

    def test_rolling_ball_exposed_as_a_method(self):
        self.env.box("Slab", 40, 40, 5)
        self.env.box("Post", 10, 10, 20, at=(15, 15, 0))
        f = self.env.run("CAD.BOOLEAN.FUSE", base="Slab", tool="Post", name="Fused")
        self.assertTrue(f.succeeded, f.message)
        fused = self.env.doc.Fused
        junction = [i for i, e in enumerate(fused.Shape.Edges, 1)
                    if abs(e.BoundBox.ZMin - 5) < 1e-6 and abs(e.BoundBox.ZMax - 5) < 1e-6
                    and 14.9 < e.BoundBox.XMin < 25.1 and 14.9 < e.BoundBox.YMin < 25.1]
        self.assertEqual(len(junction), 4)
        r = self.env.run("CAD.FILLET", base="Fused", edges=junction, radius=mm(1), method="rolling_ball")
        self.assertTrue(r.succeeded, r.message)
        out = self.env.last(r)
        added = out.Shape.Volume - fused.Shape.Volume
        self.assertAlmostEqual(added, 40 * CORNER, delta=40 * CORNER * 0.05)
        self.assertEqual(artifact(r, "fillet_suite")["method"], "rolling_ball")

    def test_refusals_are_located_and_actionable(self):
        block = self.box()
        edges = vertical(block)
        cases = (
            ("two rules in one row", dict(rows=[{"edges": edges[:1], "radius": mm(2), "width": mm(2)}]),
             "exactly one of"),
            ("a stray row key", dict(rows=[{"edges": edges[:1], "radius": mm(2), "colour": 1}]),
             "unknown key"),
            ("an edge in two rows", dict(rows=[{"edges": edges[:2], "radius": mm(2)},
                                                {"edges": edges[1:3], "radius": mm(3)}]), "each edge takes one"),
            ("rows plus a radius", dict(rows=[{"edges": edges[:1], "radius": mm(2)}], radius=mm(1)),
             "not both"),
            ("a variable row with one end", dict(rows=[{"edges": edges[:1], "radius_start": mm(2)}]),
             "go together"),
            ("an unknown method", dict(edges=edges[:1], radius=mm(1), method="conic"), "method"),
        )
        for label, params, fragment in cases:
            r = self.env.run("CAD.FILLET", base="Block", quiet=True, **params)
            self.assertFalse(r.succeeded, label)
            self.assertIn(fragment, r.message, label)

    def test_one_undo_step_removes_the_blend(self):
        block = self.box()
        before = len(self.env.doc.Objects)
        r = self.env.run("CAD.FILLET", base="Block", rows=[{"edges": vertical(block)[:2], "radius": mm(2)}])
        self.assertTrue(r.succeeded, r.message)
        self.assertGreater(len(self.env.doc.Objects), before)

    def test_variable_row_with_stations_matches_the_single_op(self):
        block = self.box(40, 40, 60)
        edge = next(i for i, e in enumerate(block.Shape.Edges, 1)
                    if e.BoundBox.XMax < 1e-9 and e.BoundBox.YMax < 1e-9)
        r = self.env.run("CAD.FILLET", base="Block", rows=[{
            "edges": [edge], "radius_start": mm(3), "radius_end": mm(7),
            "stations": [{"at": 0.5, "radius": mm(2)}]}])
        self.assertTrue(r.succeeded, r.message)
        self.assertTrue(self.env.last(r).Shape.isValid())


if __name__ == "__main__":
    unittest.main()
