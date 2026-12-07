# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure checks for the Datum tool handle frame and hinge ring (no FoamCAD, no Coin)."""

import types
import unittest

from Gui.manipulator import (
    datum_handle_frame, fallback_hinge, is_datum_like, mute_picks, nearest_point_on_line,
    restore_picks,
)


class _Rotation:
    """Rotation by a 3x3 row matrix on tuples."""

    def __init__(self, rows):
        self.rows = rows

    def multVec(self, v):  # noqa: N802 - FoamCAD's name
        return tuple(sum(r[i] * v[i] for i in range(3)) for r in self.rows)


def _placement(base, rows):
    return types.SimpleNamespace(Base=base, Rotation=_Rotation(rows))


#: FoamCAD's XZ origin plane: local Z -> world -Y, local Y -> world Z.
XZ_ROWS = ((1, 0, 0), (0, 0, -1), (0, 1, 0))


class TestDatumHandleFrame(unittest.TestCase):
    def test_identity_is_world_axes_at_origin(self):
        ident = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
        origin, x, y, z = datum_handle_frame(_placement((1, 2, 3), ident))
        self.assertEqual((origin, x, y, z), ((1, 2, 3), (1, 0, 0), (0, 1, 0), (0, 0, 1)))

    def test_normal_is_local_z_in_world(self):
        origin, x, y, z = datum_handle_frame(_placement((0, 5, 0), XZ_ROWS))
        self.assertEqual(origin, (0, 5, 0))
        self.assertEqual(x, (1, 0, 0))
        self.assertEqual(y, (0, 0, 1))
        self.assertEqual(z, (0, -1, 0))

    def test_vector_type_builds_the_unit_vectors(self):
        seen = []

        def make(*v):
            seen.append(v)
            return v
        datum_handle_frame(_placement((0, 0, 0), XZ_ROWS), make)
        self.assertEqual(seen, [(1, 0, 0), (0, 1, 0), (0, 0, 1)])


class TestIsDatumLike(unittest.TestCase):
    def test_whole_datum_types(self):
        for type_id in ('App::Plane', 'App::Line', 'Part::DatumPlane', 'Part::DatumLine',
                        'Part::DatumPoint', 'PartDesign::Plane', 'PartDesign::Line'):
            self.assertTrue(is_datum_like(types.SimpleNamespace(TypeId=type_id)), type_id)

    def test_legacy_part_plane_only_when_named_datum(self):
        self.assertTrue(is_datum_like(types.SimpleNamespace(
            TypeId='Part::Plane', Name='DatumPlane001', Label='x')))
        self.assertFalse(is_datum_like(types.SimpleNamespace(
            TypeId='Part::Plane', Name='Plane', Label='Wing')))

    def test_bodies_are_not_datums(self):
        self.assertFalse(is_datum_like(types.SimpleNamespace(TypeId='Part::Box')))


class TestHingeCentre(unittest.TestCase):
    def test_nearest_point_on_axis_line(self):
        # hinge along Y through (5, 0, 2); datum origin (0, 7, 0) -> foot (5, 7, 2)
        self.assertEqual(nearest_point_on_line((0, 7, 0), (5, 0, 2), (0, 1, 0)), (5, 7, 2))

    def test_direction_is_normalised(self):
        self.assertEqual(nearest_point_on_line((3, 3, 3), (0, 0, 0), (0, 0, 10)), (0, 0, 3))

    def test_oblique_line(self):
        x, y, z = nearest_point_on_line((0, 0, 0), (1, 0, 0), (1, 1, 0))
        self.assertAlmostEqual(x, .5)
        self.assertAlmostEqual(y, -.5)
        self.assertAlmostEqual(z, 0)

    def test_zero_direction_is_refused(self):
        with self.assertRaises(ValueError):
            nearest_point_on_line((0, 0, 0), (0, 0, 0), (0, 0, 0))


class TestFallbackHinge(unittest.TestCase):
    FRAME = ((1, 2, 3), (1, 0, 0), (0, 0, 1), (0, -1, 0))

    def test_local_axes_through_origin(self):
        self.assertEqual(fallback_hinge(self.FRAME, 'X'), ((1, 2, 3), (1, 0, 0)))
        self.assertEqual(fallback_hinge(self.FRAME, 'Y (datum)'), ((1, 2, 3), (0, 0, 1)))

    def test_world_axes_through_origin(self):
        self.assertEqual(fallback_hinge(self.FRAME, 'World Y'), ((1, 2, 3), (0, 1, 0)))

    def test_objects_and_edges_are_not_local(self):
        for text in ('Box.Edge3', 'X_Axis', ''):
            self.assertIsNone(fallback_hinge(self.FRAME, text), text)


class _Root:
    def __init__(self):
        self.children = ['shape']

    def insertChild(self, node, index):  # noqa: N802 - Coin's name
        self.children.insert(index, node)

    def findChild(self, node):  # noqa: N802
        return self.children.index(node) if node in self.children else -1

    def removeChild(self, index):  # noqa: N802
        del self.children[index]


class TestMutePicks(unittest.TestCase):
    """The datum under its own handle is unpickable while the handle is up (it swallowed the press)."""

    coin = types.SimpleNamespace(SoPickStyle=type('SoPickStyle', (), {
        'UNPICKABLE': 'unpickable', 'style': None, 'override': False,
        'setOverride': lambda self, on: setattr(self, 'override', on)}))

    def test_mute_then_restore(self):
        root = _Root()
        datum = types.SimpleNamespace(ViewObject=types.SimpleNamespace(RootNode=root))
        muted = mute_picks(self.coin, [datum, types.SimpleNamespace()])
        self.assertEqual(len(muted), 1)
        self.assertEqual(root.children[0].style, 'unpickable')
        # It must override: a datum plane sets SHAPE_ON_TOP further down its own graph.
        self.assertTrue(root.children[0].override)
        self.assertEqual(root.children[1], 'shape')
        restore_picks(muted)
        self.assertEqual(root.children, ['shape'])


if __name__ == '__main__':
    unittest.main()
