# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4298 (PLAN-027 step 11 lane A, run-7 sweep on m8w Fillet005): Pull in on a tube end and on a face whose
pull cuts the body apart.

A tube end with a round on its outer edge: `follow_neighbours` took the bore (a cylinder along the pull) for a
round, so the round-resize path never ran and the end was trimmed flat (the round lost: -0.5 removed 217 mm3,
-2 and -5 the whole end cut off sharp). The bore is a wall along the pull and the torus is the round (its minor
radius); the sharp end OCCT will not offset is moved by its slab, and the round is put back: the end moves with
its round, dV = ring area x d. A pull in that leaves loose pieces (Face18 -5 stranded a post) is refused in words,
as the radius change does (BUG-3792). Run under FoamCADCmd.
"""
import math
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


RING = math.pi * (20.0 ** 2 - 15.0 ** 2)


def _tube():
    """A tube r 20 / bore r 15, 100 long on +x, with a 1.8 mm round on the outer edge of its x = 0 end."""
    axis = FoamApp.Vector(1, 0, 0)
    tube = Part.makeCylinder(20, 100, FoamApp.Vector(), axis).cut(Part.makeCylinder(15, 100, FoamApp.Vector(), axis))
    edge = next(e for e in tube.Edges if type(e.Curve).__name__ == "Circle"
                and abs(e.Curve.Radius - 20) < 1e-9 and abs(e.CenterOfMass.x) < 1e-9)
    return tube.makeFillet(1.8, [edge])


def _end(shape):
    return "Face%d" % next(n for n, f in enumerate(shape.Faces, 1)
                           if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.x) < 1e-6)


class RoundEndPullTests(unittest.TestCase):
    def _check(self, distance):
        body = _tube()
        result = stack.compute_pull_planar(body, [_end(body)], distance)
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Solids), 1)
        self.assertEqual(len(result.Faces), len(body.Faces))  # nothing split, nothing lost
        self.assertAlmostEqual(result.Volume - body.Volume, RING * distance, delta=1e-3 * abs(RING * distance))
        rounds = [f for f in result.Faces if type(f.Surface).__name__ == "Toroid"]
        self.assertEqual(len(rounds), 1)
        self.assertAlmostEqual(rounds[0].Surface.MinorRadius, 1.8, places=6)
        self.assertAlmostEqual(result.BoundBox.XMin, -distance, delta=1e-6)

    def test_in_inside_the_round(self):
        self._check(-0.5)

    def test_in_past_the_round(self):
        self._check(-5.0)

    def test_out(self):
        self._check(0.5)

    def test_pull_that_strands_material_is_refused(self):
        # a U: a 30 x 10 x 5 base with two uprights; the base face pulled in by its thickness frees the uprights
        base = Part.makeBox(30, 10, 5)
        body = base.fuse([Part.makeBox(5, 10, 15, FoamApp.Vector(0, 0, 5)),
                          Part.makeBox(5, 10, 15, FoamApp.Vector(25, 0, 5))]).removeSplitter()
        bottom = "Face%d" % next(n for n, f in enumerate(body.Faces, 1)
                                 if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.z) < 1e-6)
        with self.assertRaisesRegex(stack.DirectEditError, "2 pieces"):
            stack.compute_pull_planar(body, [bottom], -5.0)
        kept = stack.compute_pull_planar(body, [bottom], -2.0)   # a pull that keeps it whole still works
        self.assertEqual(len(kept.Solids), 1)
        self.assertAlmostEqual(body.Volume - kept.Volume, 30 * 10 * 2, delta=1e-6)


if __name__ == '__main__':
    unittest.main()
