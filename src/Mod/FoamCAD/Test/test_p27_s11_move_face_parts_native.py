# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3782 (PLAN-027 step 11 lane A): Move Face / Pull on a compound of separate solids and on a surface body.

Both were refused with the kernel operand's "Pull requires exactly one solid base". Now the picked face's solid is
pulled and the others kept; a single-face surface is moved along its normal; other bases are refused in words.
Run under FoamCADCmd.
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



def _pattern():
    """K10_linpat as the old fixture stores it: a compound of three cylinders r 8 h 30, 20 mm apart."""
    return Part.makeCompound([Part.makeCylinder(8, 30, FoamApp.Vector(900 + 20 * k, 0, 0)) for k in range(3)])


class MoveFacePartsTests(unittest.TestCase):
    def test_move_face_on_one_solid_of_a_compound_keeps_the_others(self):
        shape = _pattern()
        top = next(i for i, f in enumerate(shape.Faces, 1)
                   if f.CenterOfMass.z > 29.9 and abs(f.CenterOfMass.x - 920) < 1e-6)
        result = stack.compute_move_face(shape, ["Face%d" % top], 3.0)
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Solids), 3)
        self.assertAlmostEqual(result.Volume - shape.Volume, 3.0 * math.pi * 64, places=3)
        heights = sorted(round(s.BoundBox.ZMax, 6) for s in result.Solids)
        self.assertEqual(heights, [30.0, 30.0, 33.0])

    def test_move_face_on_a_single_face_surface_moves_it(self):
        sheet = Part.Face(Part.makePolygon([FoamApp.Vector(*p) for p in
                                            ((0, 0, 5), (40, 0, 5), (40, 30, 5), (0, 30, 5), (0, 0, 5))]))
        result = stack.compute_move_face(sheet, ["Face1"], 3.0)
        normal = sheet.Faces[0].normalAt(0, 0)
        self.assertAlmostEqual(result.Faces[0].Area, 1200.0)
        self.assertAlmostEqual(result.BoundBox.ZMin, 5.0 + 3.0 * normal.z)

    def test_a_surface_of_several_faces_is_refused_in_words(self):
        shell = Part.Shell(Part.makeBox(10, 10, 10).Faces[:5])  # an open box
        with self.assertRaisesRegex(stack.DirectEditError, "surface body.*Move the whole body") as caught:
            stack.compute_move_face(shell, ["Face1"], 3.0)
        self.assertNotIn("exactly one solid", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
