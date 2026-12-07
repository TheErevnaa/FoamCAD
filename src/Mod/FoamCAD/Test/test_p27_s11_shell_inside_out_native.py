# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4172 (PLAN-027 step 11 lane A): Shell of a side of an already shelled box, at the wall's own thickness.

OCCT's thickness returned an inside-out solid (V -8064 on K08_shell) that passes isValid; `abs(Volume)` let it
through as a hollowed body. A result must have a positive volume. Run under FoamCADCmd.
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


class ShellInsideOutTests(unittest.TestCase):
    def test_a_side_as_thick_as_the_wall_is_never_an_inside_out_body(self):
        box = Part.makeBox(40, 30, 30, FoamApp.Vector(700, 0, 0))
        top = next(f for f in box.Faces if f.CenterOfMass.z > 29.9)
        shelled = box.makeThickness([top], -3.0, 1e-3)    # K08_shell: open top, 3 mm walls, V 13968
        self.assertAlmostEqual(shelled.Volume, 13968.0, places=3)
        side = next(i for i, f in enumerate(shelled.Faces, 1)
                    if abs(f.CenterOfMass.y) < 1e-6 and abs(f.Area - 1200.0) < 1e-6)
        try:
            result = stack.compute_shell(shelled, ["Face%d" % side], 3.0)
        except stack.DirectEditError:
            return  # a refusal in words is right
        self.assertGreater(result.Volume, 0.0)
        self.assertLess(result.Volume, shelled.Volume)


if __name__ == "__main__":
    unittest.main()
