"""CAD.SURFACE.THICKEN T2: First / Second Offset (Plan/SURFACE-THICKEN-PARITY-PLAN-20261013, T2, section 6).

The oracles are those of test_surface_thicken_native (valid single closed solid, Steiner volume with
flat 0.1 % / curved 1 %, both far skins within the 0.01 mm tolerance, side by probes and centroid),
extended to a slab s in [-offset2, +offset1] along the first picked face's normal (negated by
`reverse`). Negative offsets give a slab that does not touch the source.

The refusal rules, the legacy equivalence and the save/reopen round trips are in
test_surface_thicken_legacy_native (split to keep each module under about 3 minutes).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_thicken_native import (FoamApp, TOL, ThickenBase, fx_L, fx_bspline,  # noqa: E402
                                         fx_cylinder, fx_plane, fx_strip_mixed, native_reason)

T = 1.0
#: (offset1, offset2) pairs of the plan: One side, Reverse-side, Symmetric, asymmetric, one negative each way.
PAIRS = ((T, 0.0), (0.0, T), (T / 2, T / 2), (2.0, 1.0), (1.0, -0.5), (-0.5, 1.0))


@unittest.skipIf(FoamApp is None, native_reason())
class ThickenOffsetsMatrix(ThickenBase):
    """(o1, o2) x reverse on each fixture."""

    def run_matrix(self, make, reverses=(False, True), pairs=PAIRS, **kw):
        for rev in reverses:
            for p1, p2 in pairs:
                with self.subTest(offset1=p1, offset2=p2, reverse=rev):
                    self.setUp_fresh()
                    self.check_case(make(), None, None, spec=(p1, p2, rev), undo=False, **kw)

    def test_plane(self):
        self.run_matrix(fx_plane)

    def test_cylinder_convex(self):
        self.run_matrix(lambda: fx_cylinder(False))

    def test_cylinder_concave(self):
        self.run_matrix(lambda: fx_cylinder(True))

    def test_bspline(self):
        self.run_matrix(fx_bspline, reverses=(False,))
        self.run_matrix(fx_bspline, reverses=(True,), pairs=((2.0, 1.0), (-0.5, 1.0)))

    def test_two_face_L(self):
        self.run_matrix(fx_L)

    def test_mixed_orientation_strip(self):
        self.run_matrix(fx_strip_mixed, flipped=2)

    def test_plane_undo_redo_one_step(self):
        self.check_case(fx_plane(), None, None, spec=(2.0, 1.0, False), undo=True)

    def test_default_offset2_and_reverse(self):
        """offset2 defaults to 0 mm and reverse to false."""
        src = self.add_source(fx_plane().shape)
        a = self.thicken_offsets(["Src.Face1"], 1.5, name="A")
        self.assertTrue(a.succeeded, a.message)
        b = self.thicken_offsets(["Src.Face1"], 1.5, 0.0, False, name="B")
        self.assertTrue(b.succeeded, b.message)
        va, vb = (self.doc.getObject(n).Shape for n in ("A", "B"))
        self.assertAlmostEqual(va.Volume, vb.Volume, delta=1e-9 * va.Volume)
        self.assertAlmostEqual(va.CenterOfMass.z, 0.75, delta=TOL)
        rep = [x.payload for x in a.artifacts if x.kind == "thicken_report"][0]
        self.assertEqual((rep["offset1_mm"], rep["offset2_mm"], bool(rep["reverse"])), (1.5, 0.0, False))
        self.assertIsNotNone(src)

    def test_reverse_mirrors_the_solid(self):
        """reverse flips the first face's normal: the solid lands on the other side of the plane."""
        self.add_source(fx_plane().shape)
        a = self.thicken_offsets(["Src.Face1"], 2.0, 1.0, False, name="A")
        b = self.thicken_offsets(["Src.Face1"], 2.0, 1.0, True, name="B")
        self.assertTrue(a.succeeded and b.succeeded, (a.message, b.message))
        za, zb = (self.doc.getObject(n).Shape.CenterOfMass.z for n in ("A", "B"))
        self.assertAlmostEqual(za, 0.5, delta=TOL)
        self.assertAlmostEqual(zb, -0.5, delta=TOL)
        self.assertAlmostEqual(za, -zb, delta=1e-9)


if __name__ == "__main__":
    unittest.main()
