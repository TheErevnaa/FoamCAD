# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4342 (PLAN-027 step 11 lane A): an inward Offset Face deeper than the body behind the face.

DIRECT.OFFSET.FACE -10 mm on the W3b propeller's blade side (a B-spline face over a 1-3 mm blade) ran the kernel
route, then the band route, 296 s in all, before the correct "makes an invalid body". The moved face would lie
outside the body at every point: that is now measured first (one segment Boolean per probe) and refused at once.
Run under FoamCADCmd.
"""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.direct import stack


def _tube():
    """A tube r 10 / 8 (2 mm wall), 20 high; returns (shape, 'FaceN' of the outer cylinder)."""
    tube = Part.makeCylinder(10, 20).cut(Part.makeCylinder(8, 20))
    outer = next(n for n, f in enumerate(tube.Faces, 1)
                 if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 10) < 1e-9)
    return tube, "Face%d" % outer


class CutThroughTests(unittest.TestCase):
    def test_an_offset_past_the_far_wall_is_refused_at_once_with_the_depth(self):
        tube, face = _tube()
        started = time.monotonic()
        with self.assertRaises(stack.DirectEditError) as caught:
            stack.compute_offset_face(tube, [face], -5.0)
        self.assertLess(time.monotonic() - started, 5.0)
        text = str(caught.exception)
        self.assertIn("cuts through the body", text)
        self.assertIn("only 2 to 2 mm thick", text)
        self.assertIn("under 2 mm", text)

    def test_the_depth_check_leaves_offsets_within_the_wall_and_outward_ones(self):
        tube, face = _tube()
        picked = tube.getElement(face)
        self.assertIsNone(stack._cut_through(tube.Solids[0], picked, -1.0))
        self.assertIsNone(stack._cut_through(tube.Solids[0], picked, 5.0))
        self.assertEqual(tuple(round(d, 6) for d in stack._cut_through(tube.Solids[0], picked, -3.0)), (2.0, 2.0))
        made = stack.compute_offset_face(tube, [face], -1.0)   # the offset itself still works
        self.assertAlmostEqual(made.Volume, tube.Volume - 3.14159265358979 * (100 - 81) * 20, delta=1.0)

    def test_a_solid_body_behind_the_face_is_never_cut_through(self):
        cylinder = Part.makeCylinder(10, 20)
        side = next(f for f in cylinder.Faces if type(f.Surface).__name__ == "Cylinder")
        self.assertIsNone(stack._cut_through(cylinder.Solids[0], side, -5.0))


if __name__ == "__main__":
    unittest.main()
