"""CAD.SURFACE.THICKEN of a box corner on the outward side given as a single negative offset (BUG-330).

Three mutually perpendicular faces of a 10 mm cube meet at one vertex.  Thickened away from the box by s, the
solid is three slabs (a x a x s), three quarter cylinders (r = s, along the three edges of length a) and one
eighth sphere (r = s) at the corner:  V = 3 a^2 s + 3 (pi/4) s^2 a + (pi/6) s^3.

The geometry was never the defect: that solid builds at s = 5 ... 1000 with a positive first offset.  A
single *negative* offset (First offset -s, Second 0, or First 0, Second -s) was read as a band between the skin
and the zero skin and built a one-sided solid at an offset of 0 mm, which OCCT cannot make:
"offsetting a face by -0 mm failed" on any surface, a plane included.
"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_thicken_native import FoamApp, ThickenBase, native_reason  # noqa: E402

A = 10.0
TOL = 0.01
SIZES = (5.0, 50.0, 500.0, 1000.0)


def corner_volume(s, a=A):
    return 3 * a * a * s + 3 * math.pi / 4 * s * s * a + math.pi / 6 * s ** 3


def corner_faces():
    """The three faces of a box that meet at the origin, sewn, with their own (outward) normals."""
    import Part
    from foamcad.cad import surface_utils as su
    box = Part.makeBox(A, A, A)
    faces = [f for f in box.Faces if f.BoundBox.XMax < 1e-9 or f.BoundBox.YMax < 1e-9 or f.BoundBox.ZMax < 1e-9]
    comp = Part.Compound([f.copy() for f in faces])
    comp.sewShape()
    return su.unify_orientation(comp.Faces)[0]


@unittest.skipIf(FoamApp is None, native_reason())
class OutwardCornerTests(ThickenBase):
    def check_outward(self, solid, report, s):
        """The analytic oracle: volume, the far skin at distance s from the source, and the inner side."""
        V = corner_volume(s)
        self.assertTrue(solid.isValid())
        self.assertEqual(len(solid.Solids), 1)
        self.assertLessEqual(abs(report["volume_mm3"] - V) / V, 1e-6, "volume %.9g vs %.9g" % (report["volume_mm3"], V))
        self.assertLessEqual(report["far_skin_error_mm"], TOL)
        # independent far-skin probes: just inside / just outside the exact offset skin, on the three slabs'
        # centres, on the three cylinders (the middle of each edge) and on the sphere (along the diagonal)
        e = 0.5 * TOL
        r2 = math.sqrt(2.0)
        r3 = math.sqrt(3.0)
        probes = [(FoamApp.Vector(-s, A / 2, A / 2), FoamApp.Vector(-1, 0, 0)),
                  (FoamApp.Vector(A / 2, -s, A / 2), FoamApp.Vector(0, -1, 0)),
                  (FoamApp.Vector(A / 2, A / 2, -s), FoamApp.Vector(0, 0, -1)),
                  (FoamApp.Vector(-s / r2, -s / r2, A / 2), FoamApp.Vector(-1, -1, 0)),
                  (FoamApp.Vector(-s / r2, A / 2, -s / r2), FoamApp.Vector(-1, 0, -1)),
                  (FoamApp.Vector(A / 2, -s / r2, -s / r2), FoamApp.Vector(0, -1, -1)),
                  (FoamApp.Vector(-s / r3, -s / r3, -s / r3), FoamApp.Vector(-1, -1, -1))]
        for p, d in probes:
            d.normalize()
            self.assertTrue(solid.isInside(p - d * e, 1e-9, True), "%s: %.3g mm inside the skin is not material" % (p, e))
            self.assertFalse(solid.isInside(p + d * e, 1e-9, True), "%s: %.3g mm outside the skin is material" % (p, e))
        # the slabs end flush with the box: the far edge of the z slab is the plane x = A
        mid = FoamApp.Vector(A, A / 2, -s / 2)
        self.assertTrue(solid.isInside(mid - FoamApp.Vector(e, 0, 0), 1e-9, True))
        self.assertFalse(solid.isInside(mid + FoamApp.Vector(e, 0, 0), 1e-9, True))

    def test_first_offset_negative_on_reversed_normals(self):
        """The q12 form of BUG-330: Reverse Direction and a negative First offset, away from the box."""
        from foamcad.cad import surface_utils as su
        for s in SIZES:
            with self.subTest(s=s):
                solid, rep = su.thicken(corner_faces(), -s, 0.0, TOL, True)
                self.check_outward(solid, rep, s)

    def test_second_offset_negative(self):
        """First 0, Second -s: the skin at +s along the outward normals."""
        from foamcad.cad import surface_utils as su
        for s in SIZES:
            with self.subTest(s=s):
                solid, rep = su.thicken(corner_faces(), 0.0, -s, TOL, False)
                self.check_outward(solid, rep, s)

    def test_positive_first_offset_is_unchanged(self):
        from foamcad.cad import surface_utils as su
        for s in (5.0, 1000.0):
            with self.subTest(s=s):
                solid, rep = su.thicken(corner_faces(), s, 0.0, TOL, False)
                self.check_outward(solid, rep, s)

    def test_a_negative_offset_on_a_plane(self):
        """Not corner specific: one plane face, First -5, Second 0 is the slab on the other side."""
        import Part
        from foamcad.cad import surface_utils as su
        solid, rep = su.thicken([Part.makePlane(10, 10)], -5.0, 0.0, TOL, False)
        self.assertAlmostEqual(rep["volume_mm3"], 500.0, delta=1e-6)
        self.assertAlmostEqual(solid.BoundBox.ZMin, -5.0, delta=1e-6)
        self.assertAlmostEqual(solid.BoundBox.ZMax, 0.0, delta=1e-6)
        solid, rep = su.thicken([Part.makePlane(10, 10)], 0.0, -5.0, TOL, False)
        self.assertAlmostEqual(solid.BoundBox.ZMin, 0.0, delta=1e-6)
        self.assertAlmostEqual(solid.BoundBox.ZMax, 5.0, delta=1e-6)

    def test_inward_corner_still_ill_posed_beyond_the_face_size(self):
        """BUG-279 stays: into the box the corner builds at 5 mm (875 mm3) and is refused at 1000 mm."""
        from foamcad.cad import surface_utils as su
        solid, rep = su.thicken(corner_faces(), -5.0, 0.0, TOL, False)
        self.assertAlmostEqual(rep["volume_mm3"], 875.0, delta=1e-6)
        with self.assertRaises(su.SurfaceUtilityError) as cm:
            su.thicken(corner_faces(), -1000.0, 0.0, TOL, False)
        self.assertIn("far skin", str(cm.exception))
        self.assertNotIn("-0 mm", str(cm.exception))

    def test_facade_outward_corner(self):
        """The same through CAD.SURFACE.THICKEN (the GUI's payload), on a box whose face normals point
        out and on one whose normals point in (Reverse Direction is then the way out); s = 5 and 1000 mm."""
        import Part
        for inward in (False, True):
            for s in (5.0, 1000.0):
                with self.subTest(inward_normals=inward, s=s):
                    self.setUp_fresh()
                    box = Part.makeBox(A, A, A)
                    src = self.add_source(box.reversed() if inward else box)
                    idx = [i + 1 for i, f in enumerate(src.Shape.Faces)
                           if f.BoundBox.XMax < 1e-9 or f.BoundBox.YMax < 1e-9 or f.BoundBox.ZMax < 1e-9]
                    self.assertEqual(len(idx), 3)
                    r = self.thicken_offsets(["Src.Face%d" % i for i in idx], s, 0.0, inward)
                    self.assertTrue(r.succeeded, r.message)
                    shape = self.doc.getObject(r.created[0].identifier).Shape
                    report = [a.payload for a in r.artifacts if a.kind == "thicken_report"][0]
                    self.check_outward(shape.Solids[0], report, s)


if __name__ == "__main__":
    unittest.main()
