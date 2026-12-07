# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3937 (PLAN-027 step 11 lane A): Pull up to a target behind the face, past the far side of the body.

A target behind the face is reached by cutting. K08_shell_tilt's rim up to K07's top 34.6 mm below cut the shell
through and left only its floor, with no message. A target past the far side is now refused in words; one inside
the body still cuts. Run under FoamCADCmd.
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



def _top(shape):
    return next(i for i, f in enumerate(shape.Faces, 1) if f.CenterOfMass.z > shape.BoundBox.ZMax - 1e-6)


class UpToBehindTests(unittest.TestCase):
    def setUp(self):
        self.body = Part.makeBox(40, 30, 20)
        self.top = "Face%d" % _top(self.body)

    def test_a_target_inside_the_body_cuts_down_to_it(self):
        target = Part.makeBox(10, 10, 10, FoamApp.Vector(100, 0, 0))   # top at z 10
        result = stack.compute_pull_up_to(self.body, [self.top], 0.0, target_shape=target,
                                          target_face="Face%d" % _top(target))
        self.assertAlmostEqual(result.Volume, 40 * 30 * 10, places=3)

    def test_a_target_past_the_far_side_is_refused_in_words(self):
        target = Part.makeBox(10, 10, 10, FoamApp.Vector(100, 0, -25))  # top at z -15, below the body
        with self.assertRaisesRegex(stack.DirectEditError, "past the far side of the body"):
            stack.compute_pull_up_to(self.body, [self.top], 0.0, target_shape=target,
                                     target_face="Face%d" % _top(target))

    def test_the_parallel_plane_path_refuses_the_same_target(self):
        # DIRECT.PULL.UP_TO turns parallel planes into a planar pull of the gap; it checks through this helper
        top = self.body.Faces[_top(self.body) - 1]
        with self.assertRaisesRegex(stack.DirectEditError, "past the far side of the body"):
            stack.through_far_side(self.body, [top], -35.0, "Face6", self.top)
        stack.through_far_side(self.body, [top], -10.0, "Face6", self.top)  # inside: no refusal


if __name__ == "__main__":
    unittest.main()
