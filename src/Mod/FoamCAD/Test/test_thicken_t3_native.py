"""CAD.SURFACE.THICKEN T3: a solid across the source as the fuse of its two verified one-sided halves.

When the thick solid across the source (an offset to the lower skin, then a fill) or the slabs and wedges do
not verify, the two halves are built and verified alone and fused (`thicken_robust._halves_route`).
Real model: the 45-face airliner fuselage, symmetric 0.5 mm, was refused after 34 s
(Plan/artifacts/thicken-w2-20261013/fix-round-2/t3-robust).  Here the other routes of a two-sided thicken are
made to fail so that the halves route is the only way to a solid, on the 90-degree L of the base fixtures.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_thicken_native import FoamApp, ThickenBase, fx_L, native_reason  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class HalvesRouteTests(ThickenBase):
    def setUp(self):
        super().setUp()
        from foamcad.cad import thicken_robust as R
        self.R = R
        self._saved = {n: getattr(R, n) for n in ("_thick_route", "_slab_route", "_closed_route", "check_skin")}

    def tearDown(self):
        for n, f in self._saved.items():
            setattr(self.R, n, f)
        super().tearDown()

    def fail_two_sided(self, *names):
        """The named routes fail for a solid across the source and work for one side."""
        R = self.R
        for n in names:
            orig, at = self._saved[n], (2 if n == "_slab_route" else 3)   # position of `dists` in the signature

            def wrapper(*args, _orig=orig, _at=at):
                if len(args[_at]) == 2:
                    raise R.ThickenFailed("forced failure for the test")
                return _orig(*args)
            setattr(R, n, wrapper)

    def faces(self):
        from foamcad.cad import surface_utils as su
        fx = fx_L()
        import Part
        comp = Part.Compound([f.copy() for f in fx.shape.Faces])
        comp.sewShape()
        faces = comp.Faces
        su.check_faces(faces)
        faces, _ = su.unify_orientation(faces)
        return fx, faces

    def test_straddle_is_a_solid_across_the_source(self):
        R = self.R
        self.assertTrue(R._straddles([1.0, -1.0]))
        self.assertFalse(R._straddles([1.0]))
        self.assertFalse(R._straddles([2.0, 1.0]), "both skins on one side: the band cut, not the halves")

    def test_halves_route_builds_the_solid_when_the_others_fail(self):
        from foamcad.cad import surface_utils as su
        self.fail_two_sided("_thick_route", "_slab_route", "_closed_route")
        fx, faces = self.faces()
        solid, rep = su.thicken(faces, 1.0, 1.0, 0.01)
        self.assertEqual(rep["method"], "halves_fused")
        self.assertTrue(solid.isValid())
        self.assertEqual(len(solid.Solids), 1)
        self.assertEqual(len(solid.Shells), 1)
        want = fx.expected(1.0, 1.0)
        self.assertAlmostEqual(rep["volume_mm3"] / want, 1.0, delta=1e-3)
        self.assertLessEqual(rep["far_skin_error_mm"], 0.01)

    def test_halves_route_is_not_taken_when_the_direct_route_works(self):
        from foamcad.cad import surface_utils as su
        _, faces = self.faces()
        _, rep = su.thicken(faces, 1.0, 1.0, 0.01)
        self.assertNotEqual(rep["method"], "halves_fused")

    def test_a_bad_halves_result_is_refused(self):
        """No false acceptance: when the far-skin check of the fused solid finds an error it is refused."""
        from foamcad.cad import surface_utils as su
        R = self.R
        self.fail_two_sided("_thick_route", "_slab_route", "_closed_route")
        orig = self._saved["check_skin"]
        R.check_skin = lambda result, source, dists, tol: (orig(result, source, dists, tol)[0], 1.0) \
            if len(dists) == 2 else orig(result, source, dists, tol)
        _, faces = self.faces()
        with self.assertRaises(su.SurfaceUtilityError) as ctx:
            su.thicken(faces, 1.0, 1.0, 0.01)
        self.assertIn("far skin", str(ctx.exception))

    def test_a_far_skin_miss_of_the_thick_solid_is_found_before_the_reference_parts(self):
        """ISSUE-50 THICKEN (b): the thick solid's far skin is checked as soon as it is made.  The reference parts
        (the volume check's input, 1-5 s on the airliner) are not built for a solid that is refused anyway."""
        from foamcad.cad import surface_utils as su
        R = self.R
        self.fail_two_sided("_slab_route", "_closed_route")
        orig = self._saved["check_skin"]
        calls = []

        def miss_once(result, source, dists, tol):   # the first two-sided check is the thick solid's
            far, err = orig(result, source, dists, tol)
            if len(dists) == 2 and not calls:
                calls.append(1)
                return far, 1.0
            return far, err
        R.check_skin = miss_once
        import Part
        faces = [Part.makePlane(20, 20)]   # the L's thick solid does not build; a plane's does
        _, rep = su.thicken(faces, 1.0, 1.0, 0.01)
        self.assertEqual(calls, [1])
        self.assertEqual(rep["method"], "halves_fused")
        names = [n for n, _t in R._TIMINGS]
        first_skin = names.index("skin")
        self.assertNotIn("reference parts", names[:first_skin], names)

    def test_budget_scale_lifts_the_time_limit_for_a_caller_with_many_faces(self):
        """The per-face route (many faces, one thicken) runs its whole-skin thicken inside budget_scale(k)."""
        from foamcad.cad import surface_utils as su
        import Part
        R = self.R
        faces = [Part.makePlane(20, 20)]
        saved = R.TIME_BUDGET_S
        R.TIME_BUDGET_S = 1e-6
        try:
            with self.assertRaises(su.SurfaceUtilityError) as ctx:
                su.thicken(faces, 1.0, 0.0, 0.01)
            self.assertIn("time limit", str(ctx.exception))
            with R.budget_scale(1e9):
                solid, rep = su.thicken(faces, 1.0, 0.0, 0.01)
            self.assertTrue(solid.isValid())
            self.assertEqual(R._SCALE[0], 1.0, "the scale ends with the block")
        finally:
            R.TIME_BUDGET_S = saved


@unittest.skipIf(FoamApp is None, native_reason())
class BoxCornerIllPosedTests(ThickenBase):
    """BUG-279: a 10 mm box corner thickened 1000 mm into the box is ill-posed, not a defect.

    The slab of each face is a 10 x 10 x 1000 prism; the centre of its far end is 1000 mm from its own face
    but only 990.013 mm from the neighbouring faces' edges, so no solid bounded by the three far ends has its
    far skin at the offset distance (the deficit is the 10 mm face size, 1000 times the 0.01 mm tolerance)."""

    def corner(self):
        import Part
        box = Part.makeBox(10, 10, 10)
        faces = [f for f in box.Faces if f.BoundBox.XMax < 1e-9 or f.BoundBox.YMax < 1e-9 or f.BoundBox.ZMax < 1e-9]
        comp = Part.Compound([f.copy() for f in faces])
        comp.sewShape()
        return comp.Faces

    def test_far_end_is_nearer_to_the_source_than_the_offset(self):
        import Part
        faces = self.corner()
        self.assertEqual(len(faces), 3)
        src = Part.Compound(faces)
        for s, want in ((1000.0, 0.0), (500.0, 0.0)):
            for f in faces:
                u0, u1, v0, v1 = f.ParameterRange
                u, v = (u0 + u1) / 2, (v0 + v1) / 2
                nrm = f.normalAt(u, v)
                # into the box: against the outward normal of the corner's faces
                out = nrm if nrm.dot(f.valueAt(u, v) - FoamApp.Vector(5, 5, 5)) > 0 else nrm * -1
                q = f.valueAt(u, v) - out * s
                deficit = s - Part.Vertex(q).distToShape(src)[0]
                self.assertGreater(deficit, 9.9, "the far end of the slab is nearer to the neighbours by about the face size")
        # a 5 mm slab is within the faces' reach: no deficit
        f = faces[0]
        u0, u1, v0, v1 = f.ParameterRange
        u, v = (u0 + u1) / 2, (v0 + v1) / 2
        nrm = f.normalAt(u, v)
        out = nrm if nrm.dot(f.valueAt(u, v) - FoamApp.Vector(5, 5, 5)) > 0 else nrm * -1
        q = f.valueAt(u, v) - out * 5.0
        self.assertAlmostEqual(Part.Vertex(q).distToShape(src)[0], 5.0, places=6)

    def test_the_thicken_is_refused_with_a_typed_error(self):
        from foamcad.cad import surface_utils as su
        faces = self.corner()
        faces, _ = su.unify_orientation(faces)
        su.check_faces(faces)
        for s in (500.0, 1000.0):
            with self.assertRaises(su.SurfaceUtilityError) as ctx:
                su.thicken(faces, s, 0.0, 0.01, True)
            self.assertIn("far skin", str(ctx.exception))   # the oracle that no solid can meet; the facade types it INVALID_GEOMETRY


if __name__ == "__main__":
    unittest.main()
