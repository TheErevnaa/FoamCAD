# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2372 (PLAN-027 step 11 lane A): an offset's result volume from the faces it changed.

`stack._checked_offset` measured the whole result (`result.Volume`, 2.2 s on the 2172-face VentSmall) although
only a few faces changed and the body's volume was known. `stack.volume_from` integrates the new faces and the lost
ones (reversed): the same number as the whole measurement. BUG-3762: a changed face with many holes is measured
by the wires that changed, and `_ring` is found once per body and face. Run under FoamCADCmd.
"""
import sys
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
    from foamcad.cad import shape_memo
    from foamcad.direct import stack


def _plate(placed=False):
    """A 40 x 30 x 5 plate with 12 round holes, so most faces stay when one face is edited."""
    V = FoamApp.Vector
    body = Part.makeBox(40, 30, 5)
    for i in range(4):
        for j in range(3):
            body = body.cut(Part.makeCylinder(1.0, 5, V(6 + 9 * i, 6 + 9 * j, 0)))
    body = body.Solids[0]
    if placed:
        body.Placement = FoamApp.Placement(V(120, -40, 7), FoamApp.Rotation(V(1, 2, 3), 33))
    return body


class VolumeFromTests(unittest.TestCase):
    def check(self, body, result, regions=None, curved=False):
        """``regions``: how many changed many-wired faces must be measured by their changed wires (BUG-3762).
        ``curved``: the regions are trimmed patches of a curved surface, which OCCT integrates to about 1e-5 of the
        change (the whole body's own measure is no closer there); the change is held to that."""
        shape_memo.remember_volume(body, body.Volume)
        real, seen = stack._wire_delta, []

        def record(*args):
            seen.append(real(*args))
            return seen[-1]

        with mock.patch.object(stack, "_wire_delta", record):
            got = stack.volume_from(body, result)
        self.assertIsNotNone(got)
        change = result.Volume - body.Volume
        self.assertAlmostEqual(got, result.Volume,
                               delta=1e-4 * abs(change) if curved else 1e-9 * abs(result.Volume))
        if regions is not None:
            self.assertEqual(sum(1 for value in seen if value is not None), regions, seen)
        return got

    def test_material_added_on_a_face(self):
        body = _plate()
        boss = Part.makeBox(4, 4, 2, FoamApp.Vector(2, 2, 5))
        made = body.fuse(boss).Solids[0]
        self.assertAlmostEqual(self.check(body, made) - body.Volume, 32.0, places=6)

    def test_material_removed_from_a_placed_body(self):
        """Faces carry the body's location: the changed faces still close up wherever the body stands."""
        body = _plate(placed=True)
        pocket = Part.makeBox(5, 5, 2, FoamApp.Vector(17, 12, 3))
        pocket.Placement = body.Placement.multiply(pocket.Placement)
        made = body.cut(pocket).Solids[0]
        self.assertAlmostEqual(body.Volume - self.check(body, made), 50.0, places=6)

    def test_a_wider_hole_is_measured_by_its_wires(self):
        """BUG-3762: the top and bottom faces (13 wires each) change in one hole wire; only that wire is measured."""
        body = _plate()
        made = body.cut(Part.makeCylinder(1.5, 5, FoamApp.Vector(15, 15, 0))).Solids[0]
        self.assertAlmostEqual(body.Volume - self.check(body, made, regions=2), 5 * 3.14159265358979 * 1.25, places=6)

    def test_a_new_hole_and_a_boss_on_a_placed_body(self):
        body = _plate(placed=True)
        boss = Part.makeBox(4, 4, 2, FoamApp.Vector(2, 2, 5))
        boss.Placement = body.Placement.multiply(boss.Placement)
        made = body.fuse(boss).Solids[0]
        self.assertAlmostEqual(self.check(body, made, regions=1) - body.Volume, 32.0, places=6)
        drill = Part.makeCylinder(0.5, 5, FoamApp.Vector(10.5, 10.5, 0))
        drill.Placement = body.Placement.multiply(drill.Placement)
        made = body.cut(drill).Solids[0]
        self.assertAlmostEqual(body.Volume - self.check(body, made, regions=2), 5 * 3.14159265358979 * 0.25, places=6)

    def test_a_notch_in_the_outline_changes_the_outer_wire(self):
        body = _plate()
        made = body.cut(Part.makeBox(4, 3, 5, FoamApp.Vector(18, -1, 0))).Solids[0]
        self.assertAlmostEqual(body.Volume - self.check(body, made, regions=2), 4 * 2 * 5, places=6)

    def test_a_curved_face_with_holes(self):
        """A cylinder wall with four round holes through it: the holes' regions lie on the cylinder."""
        V = FoamApp.Vector
        body = Part.makeCylinder(10, 30).cut(Part.makeCylinder(8, 30))
        for k, z in enumerate((6, 12, 18, 24)):
            axis = V(1, 0, 0) if k % 2 == 0 else V(0, 1, 0)
            body = body.cut(Part.makeCylinder(1.0, 30, V(0, 0, z) - axis * 15, axis))
        body = body.Solids[0]
        made = body.cut(Part.makeCylinder(1.5, 30, V(-15, 0, 12), V(1, 0, 0))).Solids[0]
        self.check(body, made, regions=1, curved=True)  # one wall by its new hole wires, the other integrated whole

    def test_the_ring_of_a_face_is_found_once_per_body(self):
        """BUG-3762: one Offset asked `_ring` of the same body and face three times (0.3 s each on VentSmall)."""

        class Counted:
            def __init__(self, shape):
                self.shape, self.reads = shape, 0

            @property
            def Faces(self):
                self.reads += 1
                return self.shape.Faces

        body = _plate()
        top = next(f for f in body.Faces if f.CenterOfMass.z > 4.9 and len(f.Wires) > 1)
        solid = Counted(body)
        first = stack._ring(solid, [top])
        self.assertEqual(len(first), 4 + 12)  # the four sides and the twelve hole walls
        self.assertEqual([f.hashCode() for f in stack._ring(solid, [top])], [f.hashCode() for f in first])
        self.assertEqual(solid.reads, 1)
        side = next(f for f in body.Faces if abs(f.CenterOfMass.x) < 1e-9)
        self.assertEqual(len(stack._ring(solid, [side])), 4)  # another face: found again
        self.assertEqual(solid.reads, 2)
        self.assertEqual(len(stack._ring(_plate(), [top])), 0)  # another body (its own faces): found again

    def test_nothing_changed_is_the_known_volume(self):
        body = _plate()
        shape_memo.remember_volume(body, body.Volume)
        self.assertAlmostEqual(stack.volume_from(body, body), body.Volume, places=9)

    def test_unknown_volume_or_most_faces_new_is_left_to_a_whole_measurement(self):
        body = _plate()
        shape_memo.clear()
        self.assertIsNone(stack.volume_from(body, body.copy()))            # no remembered volume
        shape_memo.remember_volume(body, body.Volume)
        self.assertIsNone(stack.volume_from(body, body.copy()))            # a copy: every face is new


if __name__ == "__main__":
    unittest.main()
