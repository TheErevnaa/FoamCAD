# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3539 (Mavic 3 demo): a hub cylinder fused with a twisted two-blade loft whose root crossed the hub wall was
refused "the fuse result is 7989.41 mm3, more than the 7866.71 mm3 it can hold". The fuse was sound: `Shape.Volume`
integrates the blade's B-spline faces at fixed points and read each blade ~5 % low (3619 for 3801 mm3), while the
fuse result's trimmed faces read closer. The volume guard now measures again adaptively before it refuses.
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
    from foamcad.cad import handlers


def _blade():
    """A twisted, cambered 5-section blade loft along +X (root at x 3), like the Mavic prop blade."""
    wires = []
    for x, a, b, twist in ((3, 4.5, 3.0, 0), (35, 11.3, 5.0, 25), (75, 10, 2.7, 40), (110, 6.1, 1.3, 55),
                           (119, 2.5, 0.63, 60)):
        t = math.radians(twist)
        points = []
        for k in range(12):
            u = 2 * math.pi * k / 12
            y, z = a * math.cos(u), b * math.sin(u) + 0.3 * b * math.cos(u) ** 2
            points.append(FoamApp.Vector(x, y * math.cos(t) - z * math.sin(t), y * math.sin(t) + z * math.cos(t)))
        curve = Part.BSplineCurve()
        curve.interpolate(points, PeriodicFlag=True)
        wires.append(Part.Wire(curve.toShape()))
    return Part.makeLoft(wires, True, False)


class _Obj:
    def __init__(self, shape):
        self.Shape = shape


class _Ctx:
    precomputed = None


class FreeformFuseVolumeTests(unittest.TestCase):
    def test_sound_hub_and_blade_fuse_is_not_refused(self):
        blade = _blade()
        pair = Part.makeCompound([blade, blade.rotated(FoamApp.Vector(), FoamApp.Vector(0, 0, 1), 180)])
        tripped = 0
        for radius in (3.0, 5.0, 6.0):
            hub = Part.makeCylinder(radius, 8, FoamApp.Vector(0, 0, -4))
            fused = _Obj(hub.fuse(pair))
            operands = [_Obj(hub), _Obj(pair)]
            plain = handlers._boolean_volume_problem(
                "Part::MultiFuse", float(fused.Shape.Volume), [handlers._solid_volumes(o.Shape) for o in operands])
            tripped += plain is not None
            self.assertIsNone(handlers._volume_lost(_Ctx(), fused, "Part::MultiFuse", operands, 0.0), radius)
        self.assertGreater(tripped, 0)  # the plain read alone refuses at least one of them (the old fault)

    def test_a_real_loss_is_still_refused(self):
        hub = Part.makeCylinder(5, 8, FoamApp.Vector(0, 0, -4))
        blade = _blade()
        lost = handlers._volume_lost(_Ctx(), _Obj(hub), "Part::MultiFuse", [_Obj(hub), _Obj(blade)], 0.0)
        self.assertIn("less than", lost)


if __name__ == "__main__":
    unittest.main()
