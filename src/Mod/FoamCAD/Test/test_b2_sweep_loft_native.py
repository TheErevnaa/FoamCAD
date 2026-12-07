# SPDX-License-Identifier: LGPL-2.1-or-later
"""B2 FT-3 / FT-4: guide, thin, cut, merge-faces, normal-to-path sweeps and centreline,
thin, cut, seam and interior-tangent lofts (native FoamCAD, run under FoamCADCmd).

Every number is checked against a closed form (frustum, tube, prism), never read back from the kernel.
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
class SweepLoft(unittest.TestCase):
    def setUp(self):
        self.env = Env("B2SweepLoft%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))

    # -- fixtures
    def feat(self, name, shape):
        obj = self.env.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        return obj.Name

    def square(self, name, half, z=0.0, centre=(0.0, 0.0), start=0):
        corners = [V(centre[0] + x, centre[1] + y, z) for x, y in
                   ((-half, -half), (half, -half), (half, half), (-half, half))]
        corners = corners[start:] + corners[:start]
        return self.feat(name, Part.makePolygon(corners + [corners[0]]))

    def circle(self, name, r, z=0.0, centre=(0.0, 0.0)):
        return self.feat(name, Part.Wire(Part.makeCircle(r, V(centre[0], centre[1], z), V(0, 0, 1))))

    def line(self, name, a, b):
        return self.feat(name, Part.makePolygon([V(*a), V(*b)]))

    def ok(self, result):
        self.assertTrue(result.succeeded, result.message)
        out = self.env.last(result)
        self.assertTrue(out.Shape.isValid(), "invalid shape")
        return out

    # ---------------------------------------------------------------- sweep
    def test_guide_scales_the_profile_along_the_path(self):
        self.square("P", 5)
        self.line("Path", (0, 0, 0), (0, 0, 100))
        self.line("Guide", (5, 0, 0), (10, 0, 100))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", guide="Guide")
        out = self.ok(r)
        expected = frustum(100, 100.0, 400.0)
        self.assertAlmostEqual(out.Shape.Volume, expected, delta=expected * 2e-3)
        rep = artifact(r, "sweep_ext")["guide"]
        self.assertLess(rep["guide_deviation_mm"], 0.01)
        self.assertAlmostEqual(rep["end_scale"], 2.0, places=3)

    def test_guide_that_misses_the_profile_is_refused_with_the_distance(self):
        self.square("P", 5)
        self.line("Path", (0, 0, 0), (0, 0, 100))
        self.line("Guide", (30, 0, 0), (30, 0, 100))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", guide="Guide", quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("start on the profile", r.message)
        self.assertIn("mm off", r.message)

    def test_guide_with_a_scale_law_is_refused(self):
        self.square("P", 5)
        self.line("Path", (0, 0, 0), (0, 0, 100))
        self.line("Guide", (5, 0, 0), (10, 0, 100))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", guide="Guide", scale=[(0, 1), (1, 2)],
                         quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("guide or a scale law", r.message)

    def test_thin_closed_profile_is_a_tube_wall(self):
        self.circle("P", 3)
        self.line("Path", (0, 0, 0), (0, 0, 50))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", thin=mm(1))
        out = self.ok(r)
        expected = math.pi * (3.5 ** 2 - 2.5 ** 2) * 50
        self.assertAlmostEqual(out.Shape.Volume, expected, delta=expected * 2e-3)
        self.assertEqual(len(out.Shape.Solids), 1)

    def test_thin_outside_keeps_the_profile_as_the_bore(self):
        self.circle("P", 3)
        self.line("Path", (0, 0, 0), (0, 0, 50))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", thin=mm(1), thin_side="outside")
        out = self.ok(r)
        expected = math.pi * (16 - 9) * 50
        self.assertAlmostEqual(out.Shape.Volume, expected, delta=expected * 2e-3)

    def test_thin_open_profile_is_an_outline_with_round_ends(self):
        arc = Part.Wire(Part.makeCircle(10, V(0, 0, 0), V(0, 0, 1), 0, 90))
        self.feat("P", arc)
        self.line("Path", (0, 0, 0), (0, 0, 30))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", thin=mm(2))
        out = self.ok(r)
        # a 2 mm band round a quarter arc of radius 10: area = 2*(pi/2*10) + pi*1^2
        area = 2.0 * (math.pi / 2.0 * 10.0) + math.pi
        self.assertAlmostEqual(out.Shape.Volume, area * 30, delta=area * 30 * 5e-3)

    def test_thin_open_one_sided_is_refused_not_silently_both(self):
        arc = Part.Wire(Part.makeCircle(10, V(0, 0, 0), V(0, 0, 1), 0, 90))
        self.feat("P", arc)
        self.line("Path", (0, 0, 0), (0, 0, 30))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", thin=mm(2), thin_side="inside", quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("closed section", r.message)

    def test_thin_must_be_positive(self):
        self.circle("P", 3)
        self.line("Path", (0, 0, 0), (0, 0, 50))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", thin=mm(0), quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("greater than zero", r.message)

    def test_sweep_cut_removes_the_swept_volume_from_the_body(self):
        self.env.box("Block", 40, 40, 40)
        self.square("P", 5, centre=(20, 20))
        self.line("Path", (20, 20, 0), (20, 20, 100))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", cut="Block")
        out = self.ok(r)
        self.assertAlmostEqual(out.Shape.Volume, 64000 - 10 * 10 * 40, delta=1.0)

    def test_sweep_cut_that_misses_the_body_is_refused(self):
        self.env.box("Block", 40, 40, 40)
        self.square("P", 5, centre=(200, 200))
        self.line("Path", (200, 200, 0), (200, 200, 100))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", cut="Block", quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("nothing was removed", r.message)

    def test_merge_faces_joins_the_split_side_faces(self):
        self.square("P", 5)
        self.feat("Path", Part.makePolygon([V(0, 0, 0), V(0, 0, 40), V(0, 0, 100)]))
        plain = self.ok(self.env.run("CAD.SWEEP", profile="P", path="Path", name="Plain"))
        self.assertEqual(len(plain.Shape.Faces), 10)
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", merge_faces=True, name="Merged")
        out = self.ok(r)
        self.assertEqual(len(out.Shape.Faces), 6)
        rep = artifact(r, "merge_faces")
        self.assertEqual((rep["faces_before"], rep["faces_after"]), (10, 6))
        self.assertAlmostEqual(out.Shape.Volume, 10 * 10 * 100, delta=0.5)

    def test_normal_to_path_turns_a_tilted_profile_square_to_the_path(self):
        t = math.radians(30)
        pts = [V(x, y * math.cos(t), y * math.sin(t)) for x, y in ((-5, -5), (5, -5), (5, 5), (-5, 5))]
        self.feat("P", Part.makePolygon(pts + [pts[0]]))
        self.line("Path", (0, 0, 0), (0, 0, 60))
        r = self.env.run("CAD.SWEEP", profile="P", path="Path", profile_orientation="normal_to_path")
        out = self.ok(r)
        self.assertAlmostEqual(out.Shape.Volume, 100 * 60, delta=0.6)
        caps = [f for f in out.Shape.Faces if abs(f.normalAt(0, 0).z) > 0.999999 - 1e-4]
        self.assertEqual(len(caps), 2, "both end caps are normal to the path")
        self.assertAlmostEqual(artifact(r, "sweep_ext")["orientation"] == "normal_to_path", True)

    def test_as_drawn_keeps_the_tilt(self):
        t = math.radians(30)
        pts = [V(x, y * math.cos(t), y * math.sin(t)) for x, y in ((-5, -5), (5, -5), (5, 5), (-5, 5))]
        self.feat("P", Part.makePolygon(pts + [pts[0]]))
        self.line("Path", (0, 0, 0), (0, 0, 60))
        out = self.ok(self.env.run("CAD.SWEEP", profile="P", path="Path"))
        # the tilted profile projects to 10 x 8.66 across the path
        self.assertAlmostEqual(out.Shape.Volume, 10 * 10 * math.cos(t) * 60, delta=2.0)

    # ----------------------------------------------------------------- loft
    def test_centreline_loft_follows_the_spine_through_all_sections(self):
        self.circle("S1", 5, 0)
        self.circle("S2", 8, 50)
        self.circle("S3", 11, 100)
        self.line("Spine", (0, 0, 0), (0, 0, 100))
        r = self.env.run("CAD.LOFT", sections=["S1", "S2", "S3"], centerline="Spine")
        out = self.ok(r)
        self.assertEqual(len(out.Shape.Solids), 1)
        self.assertTrue(out.Shape.isInside(V(7.9, 0, 50), 1e-6, True))
        self.assertFalse(out.Shape.isInside(V(8.2, 0, 50), 1e-6, True))

    def test_loft_cut_removes_the_lofted_volume(self):
        self.env.box("Block", 40, 40, 40)
        self.square("A", 5, -5, (20, 20))
        self.square("B", 10, 45, (20, 20))
        r = self.env.run("CAD.LOFT", sections=["A", "B"], cut="Block")
        out = self.ok(r)
        removed = frustum(40, 11.0 ** 2, 19.0 ** 2)
        self.assertAlmostEqual(out.Shape.Volume, 64000 - removed, delta=removed * 2e-3)

    def test_thin_loft_is_a_conical_wall(self):
        self.circle("A", 5, 0)
        self.circle("B", 10, 40)
        r = self.env.run("CAD.LOFT", sections=["A", "B"], thin=mm(1))
        out = self.ok(r)
        h = 40
        outer = math.pi * h / 3 * (5.5 ** 2 + 5.5 * 10.5 + 10.5 ** 2)
        inner = math.pi * h / 3 * (4.5 ** 2 + 4.5 * 9.5 + 9.5 ** 2)
        self.assertAlmostEqual(out.Shape.Volume, outer - inner, delta=(outer - inner) * 5e-3)

    def seam_edge(self, shape, p, q, tol=1e-6):
        """An edge of `shape` running from p to q (either way round)."""
        for e in shape.Edges:
            ends = [v.Point for v in e.Vertexes]
            if len(ends) == 2 and ((ends[0] - p).Length < tol and (ends[1] - q).Length < tol
                                   or (ends[0] - q).Length < tol and (ends[1] - p).Length < tol):
                return e
        return None

    def test_seam_vertices_set_the_loft_correspondence(self):
        self.square("A", 5, 0)
        self.square("B", 5, 20)
        a = self.env.doc.A.Shape.Vertexes[0].Point            # (-5, -5, 0)
        b = self.env.doc.B.Shape
        pick = next(i for i, v in enumerate(b.Vertexes, 1)    # the corner a quarter turn round
                    if abs(v.Point.x - 5) < 1e-9 and abs(v.Point.y + 5) < 1e-9)
        q = b.Vertexes[pick - 1].Point
        plain = self.ok(self.env.run("CAD.LOFT", sections=["A", "B"], name="Plain"))
        self.assertIsNone(self.seam_edge(plain.Shape, a, q), "the plain loft joins the aligned corners")
        r = self.env.run("CAD.LOFT", sections=["A", "B"], seams=["A.Vertex1", "B.Vertex%d" % pick],
                         tolerance=mm(0.5), name="Seamed")
        out = self.ok(r)
        self.assertIsNotNone(self.seam_edge(out.Shape, a, q),
                             "the seam edge joins the two picked vertices")
        self.assertLessEqual(artifact(r, "loft_conditions")["section_fit_mm"], 0.5)

    def test_seam_vertex_not_on_its_section_is_refused(self):
        self.square("A", 5, 0)
        self.square("B", 5, 20)
        self.env.box("Other", 3, 3, 3)
        r = self.env.run("CAD.LOFT", sections=["A", "B"], seams=["A.Vertex1", "Other.Vertex1"], quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("seam", r.message)

    def test_interior_section_can_be_made_tangent_to_its_plane(self):
        self.circle("S1", 5, 0)
        self.circle("S2", 10, 50)
        self.circle("S3", 5, 100)
        r = self.env.run("CAD.LOFT", sections=["S1", "S2", "S3"], interior=[{"section": 2, "weight": 1.0}])
        out = self.ok(r)
        rep = artifact(r, "loft_conditions")["interior"][0]
        self.assertEqual(rep["section"], 2)
        self.assertLessEqual(rep["max_angle_deg"], 0.5)
        side = max(out.Shape.Faces, key=lambda f: f.Area)
        u, v = side.Surface.parameter(V(10, 0, 50))
        self.assertLess(abs(side.normalAt(u, v).z), 0.01, "the surface is vertical (tangent to the "
                                                         "plane normal) at the middle section")

    def test_interior_on_an_end_section_is_refused(self):
        self.circle("S1", 5, 0)
        self.circle("S2", 10, 50)
        self.circle("S3", 5, 100)
        r = self.env.run("CAD.LOFT", sections=["S1", "S2", "S3"], interior=[{"section": 1}], quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("interior", r.message)

    def test_extras_reject_what_they_cannot_combine_with(self):
        self.circle("A", 5, 0)
        self.circle("B", 10, 40)
        # E4: thin + start/end/seams/interior is now a surface offset; normalize still clashes
        r = self.env.run("CAD.LOFT", sections=["A", "B"], thin=mm(1), normalize={"tolerance": mm(0.01)},
                         quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("thin", r.message)


if __name__ == "__main__":
    unittest.main()
