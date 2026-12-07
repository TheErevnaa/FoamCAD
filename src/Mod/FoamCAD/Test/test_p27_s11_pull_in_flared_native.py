# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3764 (PLAN-027 step 11 lane A): a pull in on a face whose lofted walls flare out below it.

The slab fallback cut only the face's own outline, so the drone's blade tip pulled -10 mm kept slivers up to the
old height (the tip stayed at z 150). The region beyond the moved plane is cut instead, when it is bounded by
that plane, the face and its direct neighbours. Run under FoamCADCmd.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.direct import stack


def _tip_loft():
    """A lofted spike: circles r 5, 3 and 1.5 at z 0, 5 and 10 (B-spline wall), flat caps."""
    V = FoamApp.Vector
    wires = [Part.Wire(Part.makeCircle(r, V(0, 0, z))) for r, z in ((5, 0), (3, 5), (1.5, 10))]
    return Part.makeLoft(wires, True, False)


def _top(shape):
    return next(i for i, f in enumerate(shape.Faces, 1)
                if type(f.Surface).__name__ == "Plane" and f.CenterOfMass.z > 9.9)


class PullInFlaredTests(unittest.TestCase):
    def test_pull_in_leaves_nothing_above_the_moved_plane(self):
        body = _tip_loft()
        result = stack.compute_pull_planar(body, ["Face%d" % _top(body)], -3.0)
        self.assertTrue(result.isValid())
        self.assertAlmostEqual(result.optimalBoundingBox().ZMax, 7.0, places=4)
        self.assertEqual(len(result.slice(FoamApp.Vector(0, 0, 1), 8.0)), 0)
        removed = body.cut(result).Volume
        self.assertAlmostEqual(removed, body.common(Part.makeBox(20, 20, 3, FoamApp.Vector(-10, -10, 7))).Volume,
                               delta=1e-3 * removed)

    def test_trim_region_is_the_flared_tip(self):
        body = _tip_loft()
        top = body.Faces[_top(body) - 1]
        pieces = stack._trimmed_pieces(body, [top], -3.0)
        self.assertIsNotNone(pieces)
        self.assertEqual(len(pieces), 1)
        self.assertGreater(pieces[0].Volume, 3.0 * top.Area)   # more than the face's own outline holds

    def test_region_past_the_neighbours_keeps_the_slab(self):
        V = FoamApp.Vector
        body = Part.makeBox(30, 30, 4, V(-15, -15, -4)).fuse(_tip_loft()).removeSplitter()
        body = Part.Solid(body.Shells[0]) if body.ShapeType != "Solid" else body
        top = body.Faces[_top(body) - 1]
        self.assertIsNone(stack._trimmed_pieces(body, [top], -12.0))   # reaches into the plate: a pocket instead


if __name__ == "__main__":
    unittest.main()
