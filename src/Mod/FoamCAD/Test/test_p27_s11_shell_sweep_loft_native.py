# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4173 / BUG-4174 (PLAN-027 step 11 lane A): Shell on the bodies fixture's loft and sweep.

4173: K05_loft (rectangle to circle) end Face7, 3 mm: OCCT's thickness with intersection joins never returned on
its B-spline walls (700+ s, no result). A body with a free-form face now uses arc joins, and the offset method
answers in well under a second.
4174: K06_sweep (a 6 mm tube along an L with a right-corner miter), end cap, 3 mm: hollowed aligned but refused
turned 90 deg ("Null shape") and tilted: the face-by-face wall's tube on the miter's concave edge touched the
offset walls tangentially. The tube is 1e-5 thinner there; every orientation gives the same body.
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
    import FoamApp
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.direct import stack

_ORIENTATIONS = ((0, 0, 0), (90, 0, 0), (0, 30, 30))


def _placed(shape, ypr):
    moved = shape.copy()
    moved.Placement = FoamApp.Placement(FoamApp.Vector(8, 38, 17), FoamApp.Rotation(*ypr))
    return moved


def _cap(shape, area):
    return next("Face%d" % i for i, f in enumerate(shape.Faces, 1)
                if type(f.Surface).__name__ == "Plane" and abs(f.Area - area) < 1e-3)


class ShellSweepLoftTests(unittest.TestCase):
    def test_mitered_tube_hollows_the_same_in_every_orientation(self):
        path = Part.Wire([Part.makeLine((500, 0, 0), (500, 0, 30)), Part.makeLine((500, 0, 30), (530, 0, 30))])
        ring = Part.Wire(Part.makeCircle(6, FoamApp.Vector(500, 0, 0), FoamApp.Vector(0, 0, 1)))
        tube = path.makePipeShell([ring], True, False, 1)  # Solid, no Frenet, right corner (K06_sweep)
        self.assertAlmostEqual(tube.Volume, 6785.84, places=1)
        volumes = []
        for ypr in _ORIENTATIONS:
            body = _placed(tube, ypr)
            result = stack.compute_shell(body, [_cap(body, 113.097)], 3.0)
            self.assertTrue(result.isValid())
            volumes.append(result.Volume)
        for volume in volumes:
            self.assertAlmostEqual(volume, volumes[0], delta=0.05)
        self.assertAlmostEqual(tube.Volume - volumes[0], 1618.5, delta=1.0)

    def test_loft_end_is_hollowed_in_seconds(self):
        square = Part.makePolygon([(380, -15, 0), (420, -15, 0), (420, 15, 0), (380, 15, 0), (380, -15, 0)])
        circle = Part.Wire(Part.makeCircle(10, FoamApp.Vector(420, 15, 40), FoamApp.Vector(0, 0, 1)))
        loft = Part.makeLoft([square, circle], True, False, False, 5)  # K05_loft
        for ypr in _ORIENTATIONS:
            body = _placed(loft, ypr)
            started = time.monotonic()
            result = stack.compute_shell(body, [_cap(body, 314.159)], 3.0)
            self.assertLess(time.monotonic() - started, 30.0)
            self.assertTrue(result.isValid())
            self.assertLess(result.Volume, body.Volume - 1000.0)


if __name__ == "__main__":
    unittest.main()
