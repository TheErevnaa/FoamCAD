"""CAD.SURFACE.THICKEN: geometry defects of the wave-2 campaign (Plan/artifacts/thicken-w2-20261013/tests/DEFECTS.md).

  NEW-W2-3   a symmetric offset past a radius of curvature that lives on the face boundary is committed
             (the fold check sampled the interior only; the reverse case with a one-sided offset was refused)
  NEW-W2-4   a source point outside the solid at a free end (the oracle probe, not the solid; BUG-301)
  NEW-W2-11  per-face offsets on a large skin took 8 times the uniform time
  NEW-W2-13  the reported volume of a thickened offset-surface skin is wrong

Judged on small fixtures with the oracles of test_surface_thicken_native; no tolerance is loosened. The real
models (airliner, Porsche) are judged by Plan/artifacts/thicken-w2-20261013/fix-round/geometry.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_surface_thicken_native as base  # noqa: E402
from test_surface_thicken_native import FoamApp, Fx, ThickenBase, native_reason  # noqa: E402

if FoamApp is not None:
    import Part  # noqa: E402

    V = FoamApp.Vector


def fx_hook(end=1.0, rise=0.2):
    """A 10 mm wide strip whose profile tightens at its last parameter: the radius of curvature is about
    0.45 mm at the boundary and 4 mm or more an eighth of a percent of the range away from it."""
    curve = Part.BSplineCurve()
    curve.buildFromPoles([V(0, 0, 0), V(10, 0, 0), V(19, 0, rise * 3), V(19 + end * 0.9, 0, rise * 3 + end * 0.44)],
                         False, 3)
    return Fx("hook_boundary_radius", curve.toShape().extrude(V(0, 10, 0)).Faces[0], None, False)


def profile_radius(face, n=400):
    """Smallest radius of curvature along the profile, boundary included."""
    u0, u1, v0, v1 = face.ParameterRange
    best = None
    for i in range(n + 1):
        try:
            k = max(abs(c) for c in face.curvatureAt(u0 + (u1 - u0) * i / n, 0.5 * (v0 + v1)))
        except Exception:  # noqa: BLE001
            continue
        if k > 1e-9 and (best is None or 1 / k < best):
            best = 1 / k
    return best


@unittest.skipIf(FoamApp is None, native_reason())
class GeometryW2Tests(ThickenBase):
    def test_new_w2_3_fold_at_the_face_boundary_is_found_on_each_side(self):
        """The fixture's smallest radius (0.41 mm) sits on the boundary; every interior sample sees 4 mm or more.
        0.5 mm to each side passes it on the concave side: refused."""
        from foamcad.cad import surface_utils as su
        fx = fx_hook()
        radius = profile_radius(fx.shape)
        self.assertLess(radius, 0.5)
        self.assertGreater(su._min_radius([fx.shape]), 2.0, "the fixture must hide its tight radius from interior samples")
        self.add_source(fx.shape)
        for label, call in (
                ("symmetric 1 (0.5 each side)", lambda: self.thicken(["Src.Face1"], 1.0, "symmetric")),
                ("offsets (0.5, 0.5)", lambda: self.thicken_offsets(["Src.Face1"], 0.5, 0.5, False))):
            with self.subTest(case=label):
                r = self.assert_clean_refusal(call)
                self.assertRegex(r.message, r"(?i)radius|fold|curvature")
        # control: well inside the radius it commits
        ok = self.thicken(["Src.Face1"], 0.4, "symmetric")
        self.assertTrue(ok.succeeded, ok.message)


class _Shape:
    """A stand-in solid for the fuse bookkeeping: a volume, a flag per `common` call, no geometry."""

    def __init__(self, volume, fused=None, lose=()):
        self.Volume = volume
        self.Solids = [self]
        self._fused, self._lose = fused, set(lose)
        self.common_calls = 0

    def isNull(self):
        return False

    def isValid(self):
        return True

    def removeSplitter(self):
        return self

    def multiFuse(self, others, fuzzy=0.0):
        parts = [self] + list(others)
        kept = [p for k, p in enumerate(parts) if k not in self._lose]
        return _Shape(sum(p.Volume for p in kept), fused=parts, lose=self._lose)

    def common(self, other):
        self.common_calls += 1
        return _Shape(0.0 if other in self._fused and self._fused.index(other) in self._lose else other.Volume)


@unittest.skipIf(FoamApp is None, native_reason())
class FuseBookkeepingTests(unittest.TestCase):
    """NEW-W2-11: the per-part boolean of the fuse check took 10 s on 200 slabs; a volume that shows a part
    present spares it, and a lost part still fails the check."""

    def parts(self, n, lose=()):
        first = _Shape(100.0, lose=lose)
        return [first] + [_Shape(100.0) for _ in range(n - 1)]

    def test_new_w2_11_large_parts_are_checked_by_volume(self):
        from foamcad.cad import thicken_faces as tf
        parts = self.parts(60)
        result, lost = tf._fuse(parts, 0.0, float("inf"))
        self.assertEqual(lost, 0.0)
        self.assertEqual(result.common_calls, 0, "the volume proves every part present: no boolean per part")

    def test_new_w2_11_a_lost_part_is_still_found(self):
        from foamcad.cad import thicken_faces as tf
        from foamcad.cad.surface_utils import SurfaceUtilityError
        parts = self.parts(60, lose=(17,))
        with self.assertRaises(SurfaceUtilityError) as ctx:
            tf._fuse(parts, 0.0, float("inf"))
        self.assertIn("lost", str(ctx.exception))

    def test_new_w2_11_a_small_part_keeps_its_boolean(self):
        """A part smaller than the volume tolerance could vanish without the bracket noticing: it gets a boolean."""
        from foamcad.cad import thicken_faces as tf
        parts = self.parts(60)
        parts.append(_Shape(1e-6))
        result, _ = tf._fuse(parts, 0.0, float("inf"))
        self.assertGreaterEqual(result.common_calls, 1)


@unittest.skipIf(FoamApp is None, native_reason())
class ReportedVolumeTests(unittest.TestCase):
    """NEW-W2-13: Part's Shape.Volume is wrong on GeomOffsetSurface faces (3 % on the Porsche roof). THICKEN keeps
    the offset surfaces (an approximation to B-spline deviated by far more than the tolerance, see
    fix-round/geometry/STATUS.md) and reports the adaptive volume, which agrees with the mesh volume."""

    def test_new_w2_13_reported_volume_is_the_adaptive_volume(self):
        from foamcad.cad import surface_utils as su
        from foamcad.cad.volume import volume as adaptive
        fx = base.fx_bspline()
        solid, report = su.thicken([fx.shape], 1.0, 0.0, 0.01, False)
        self.assertAlmostEqual(report["volume_mm3"], adaptive(solid), delta=1e-4 * adaptive(solid))


if __name__ == "__main__":
    unittest.main()
