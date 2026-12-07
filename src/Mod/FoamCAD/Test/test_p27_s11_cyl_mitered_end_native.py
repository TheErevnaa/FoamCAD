# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4169 (PLAN-027 step 11 lane A): Pull Cylindrical on a wall with a mitered end depended on orientation.

K06_sweep (an L-shaped swept tube, R6): its upright leg's wall, +3 mm, gave dV 4707.74 when aligned and the closed
form 4241.15 when turned 90 degrees. The part of the added ring past the miter lay over the other leg's material, so
it was kept as if it stood over an opening. A part past the wall's end is now dropped. Run under FoamCADCmd.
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


def _elbow(turn_deg):
    """Two R6 legs mitered at 45 degrees: up z 0..36 at the origin, then along +x at z 30, turned about Z."""
    V = FoamApp.Vector
    up = Part.makeCylinder(6, 50)
    cutter = Part.makeBox(100, 100, 100, V(-50, -50, 30))
    cutter.rotate(V(0, 0, 30), V(0, 1, 0), 45)  # the miter plane through (0, 0, 30), sloping up towards +x
    leg = Part.makeCylinder(6, 40, V(-10, 0, 30), V(1, 0, 0))
    upper = Part.makeBox(100, 100, 100, V(-50, -50, 30))
    upper.rotate(V(0, 0, 30), V(0, 1, 0), 45)
    body = up.cut(cutter).fuse(leg.common(upper)).removeSplitter()
    body.rotate(V(), V(0, 0, 1), turn_deg)
    return body


class MiteredEndTests(unittest.TestCase):
    def test_growth_is_the_wall_skin_in_every_orientation(self):
        for turn in (0, 90, 37):
            body = _elbow(turn)
            index = next(i for i, f in enumerate(body.Faces, 1) if type(f.Surface).__name__ == "Cylinder"
                         and abs(abs(f.Surface.Axis.z) - 1) < 1e-9)
            wall = body.Faces[index - 1]
            skin = wall.Area * 3 * (1 + 3 / 12.0)  # area x d x (1 + d / 2r)
            grown = stack.compute_pull_cylindrical(body, ["Face%d" % index], 3.0)
            self.assertAlmostEqual(grown.Volume - body.Volume, skin, delta=1e-3 * skin, msg=turn)


if __name__ == "__main__":
    unittest.main()
