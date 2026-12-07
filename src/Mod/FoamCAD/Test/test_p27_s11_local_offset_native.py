# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4417 (PLAN-027 step 11 lane A): a Pull on the hinge leaf's end face took 77 s.

`follow_neighbours` handed OCCT's offsetFaces the whole solid, every face at zero offset but the picked one. Three
overlapping countersunk holes 7 mm from the end face (the W1d-2 hinge leaf, a Hole with a 5 mm Linear Pattern)
made each call run about 38 s and then fail, twice per Pull, before the round-resize path's slab took over. The
solid is now offset without the features away from the picked faces (`stack._local_offset`) and the material
change carried onto it; the whole solid only when the change reaches a feature taken off. Run under FoamCADCmd.
"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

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


SECTION = 4.0 * 60.0  # the leaf's cross-section: an end face pulled by d changes the volume by SECTION x d


def _leaf(round_end=True, hole_x=(25.0, 30.0, 35.0)):
    """The hinge leaf: 42 x 4 x 60, a 1.5 mm round on one vertical edge of the x = 42 end, and countersunk holes
    along y at z = 50 (counterbore r 4 x 1, 45 deg cone, bore r 2.25), 5 mm apart so they overlap."""
    V = FoamApp.Vector
    body = Part.makeBox(42, 4, 60, V(0, -2, 0))
    if round_end:
        edge = next(e for e in body.Edges if abs(e.CenterOfMass.x - 42) < 1e-9 and abs(e.CenterOfMass.y + 2) < 1e-9)
        body = body.makeFillet(1.5, [edge])
    for x in hole_x:
        axis = V(0, 1, 0)
        tool = Part.makeCylinder(4, 1, V(x, -2, 50), axis)
        tool = tool.fuse(Part.makeCone(4, 1, 3, V(x, -1, 50), axis))
        tool = tool.fuse(Part.makeCylinder(2.25, 4.2, V(x, -2.1, 50), axis))
        body = body.cut(tool)
    return body.removeSplitter().Solids[0]


def _end(shape, x=42.0):
    return next(f for f in shape.Faces if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.x - x) < 1e-6)


def _kinds(shape):
    return sorted(type(f.Surface).__name__ for f in shape.Faces)


class LocalOffsetTests(unittest.TestCase):
    def _pull(self, distance):
        body = _leaf()
        seen = []
        real = stack._offset_call

        def offset(solid, faces, d):
            seen.append(len(solid.Faces))
            return real(solid, faces, d)

        name = "Face%d" % next(n for n, f in enumerate(body.Faces, 1) if f.isSame(_end(body)))
        started = time.monotonic()
        with mock.patch.object(stack, "_offset_call", side_effect=offset):
            result = stack.compute_pull_planar(body, [name], distance)
        took = time.monotonic() - started
        return body, result, seen, took

    def test_the_end_face_pull_moves_the_end_with_its_round_without_offsetting_the_holes(self):
        for distance in (1.0, -1.0):
            with self.subTest(distance=distance):
                body, result, seen, took = self._pull(distance)
                self.assertTrue(result.isValid())
                self.assertEqual(len(result.Solids), 1)
                self.assertAlmostEqual(result.Volume - body.Volume, SECTION * distance, delta=1e-4)
                self.assertEqual(_kinds(result), _kinds(body))  # the round and every hole face kept
                self.assertTrue(any(abs(f.CenterOfMass.x - 42 - distance) < 1e-6 and abs(f.Area - 2.5 * 60) < 1e-6
                                    for f in result.Faces if type(f.Surface).__name__ == "Plane"))
                holes = sum(type(f.Surface).__name__ in ("Cylinder", "Cone") for f in body.Faces) - 1  # not the round
                self.assertTrue(seen)
                self.assertTrue(all(n <= len(body.Faces) - holes for n in seen), (seen, len(body.Faces), holes))
                self.assertLess(took, 30.0)  # 77 s before (two offsetFaces of ~38 s each)

    def test_the_lighter_offset_carries_its_change_and_keeps_the_far_holes(self):
        body = _leaf(round_end=False)
        for distance in (1.0, -1.0):
            with self.subTest(distance=distance):
                result = stack._local_offset(body, [_end(body)], distance)
                self.assertIsNotNone(result)
                self.assertIsNot(result, False)
                self.assertTrue(result.isValid())
                self.assertAlmostEqual(result.Volume - body.Volume, SECTION * distance, delta=1e-4)
                self.assertEqual(_kinds(result), _kinds(body))

    def test_a_change_that_reaches_a_feature_taken_off_is_left_to_the_whole_solid(self):
        # a 0.3 mm bore at x = 41.4: inside the 1 mm the end face moves in, touching no edge of the end face
        V = FoamApp.Vector
        body = Part.makeBox(42, 4, 60, V(0, -2, 0)).cut(Part.makeCylinder(0.3, 4.2, V(41.4, -2.1, 30), V(0, 1, 0)))
        body = body.Solids[0]
        self.assertIsNone(stack._local_offset(body, [_end(body)], -1.0))
        far = stack._local_offset(body, [_end(body)], -0.25)  # 0.25 mm in stops 0.05 mm short of it: carried over
        self.assertAlmostEqual(far.Volume - body.Volume, -SECTION * 0.25, delta=1e-4)

    def test_a_body_with_nothing_far_is_offset_whole(self):
        body = Part.makeBox(10, 10, 10).Solids[0]
        self.assertIsNone(stack._local_offset(body, [body.Faces[0]], 1.0))


if __name__ == "__main__":
    unittest.main()
