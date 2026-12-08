# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4418: the Hole handle follows the preview hole when Centre switches to Face centre (or From edges).

R21: after typing Hole centre X/Y and switching Centre to Face centre the preview hole moved to the face centre
while the cyan Diameter arrow stayed at the typed point. Offscreen Coin and Qt (test_manipulator_offscreen).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_manipulator_offscreen as base  # noqa: E402

setUpModule, tearDownModule = base.fixture.start, base.fixture.stop  # BUG-2453
manipulator, OptionField, show_options = base.manipulator, base.OptionField, base.show_options


class P:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z

    def normalize(self):
        return self

    def __mul__(self, k):
        return P(self.x * k, self.y * k, self.z * k)


class Plane:
    """A flat face's surface z = 10 (named Plane: centre_from_edges needs a flat face)."""
    def parameter(self, point):
        return point.x, point.y


class Line:
    pass


class FlatFace:
    """The 100 x 60 top face at z = 10 of a box from (0, 0)."""
    CenterOfMass = P(50.0, 30.0, 10.0)
    Surface = Plane()

    def __init__(self, inside=True):
        self.inside = inside

    def valueAt(self, u, v):
        return P(u, v, 10.0)

    def isInside(self, point, tolerance, on_face):
        return self.inside

    def normalAt(self, u, v):
        return P(0.0, 0.0, 1.0)


class Edge:
    Curve = Line()

    def __init__(self, a, b):
        self.Vertexes = [type("V", (), {"Point": P(*a)}), type("V", (), {"Point": P(*b)})]


def xyz(point):
    return tuple(round(float(c), 6) for c in (point.x, point.y, point.z))


class HoleCentrePointTests(unittest.TestCase):
    def setUp(self):  # the shared fixture's FoamApp stub has no Vector until a HandleTests setUp
        self.app = base.fixture.sys.modules['FoamApp']
        self.vector = getattr(self.app, 'Vector', None)
        self.app.Vector = P

    def tearDown(self):
        self.app.Vector = self.vector

    def test_picked_point_is_the_typed_point(self):
        typed = P(1.0, 2.0, 10.0)
        self.assertIs(manipulator.hole_centre_point("Picked point", typed, FlatFace()), typed)
        self.assertIs(manipulator.hole_centre_point("", typed), typed)

    def test_face_centre_is_the_facade_face_middle(self):
        self.assertEqual(xyz(manipulator.hole_centre_point("Face centre", P(), FlatFace())), (50.0, 30.0, 10.0))

    def test_nothing_to_place_leaves_the_handle(self):
        self.assertIsNone(manipulator.hole_centre_point("Face centre", P(), None))
        self.assertIsNone(manipulator.hole_centre_point("Face centre", P(), FlatFace(inside=False)))
        self.assertIsNone(manipulator.hole_centre_point("From edges", P(), FlatFace(), (None, None), (10, 20)))

    def test_from_edges_is_at_the_two_distances(self):
        edges = (Edge((0, 0, 10), (100, 0, 10)), Edge((0, 0, 10), (0, 60, 10)))
        point = manipulator.hole_centre_point("From edges", P(), FlatFace(), edges, (10.0, 20.0))
        self.assertEqual(xyz(point), (20.0, 10.0, 10.0))

    def test_hole_inputs_cover_the_form(self):
        self.assertEqual(set(manipulator.HOLE_CENTRE_INPUTS),
                         {"centre", "face", "edge1", "edge2", "edge1_distance", "edge2_distance"})


class HoleHandleChoiceTests(base.HandleTests):
    def setUp(self):
        super().setUp()
        self._element = manipulator.hole_element
        manipulator.hole_element = lambda ref: ((FlatFace(), None) if ref == "Box.Face6" else (None, None))

    def tearDown(self):
        manipulator.hole_element = self._element
        super().tearDown()

    def hole_form(self):
        fields = (OptionField("face", "Face", "pick", "Box.Face6", kinds=("Face",), limit=1),
                  OptionField("centre", "Centre", "choice", "Picked point", ("Picked point", "Face centre")),
                  OptionField("position", "Hole centre", "pick", (20.0, 30.0, 10.0), kinds=("Point",)),
                  OptionField("diameter", "Diameter", default=6.0, minimum=0.0001))
        self.dock = show_options("Hole", "Hole", fields, lambda values: self.applied.append(values),
                                 preview=lambda values: self.previews.append(values))
        return self.dock._foamcad_handle

    def at(self, handle):  # the drawn arrow's anchor: BUG-4631 lifts the arrow off it by arrow_gap
        lift = handle.direction * (handle.arrow_gap * handle.scale)
        return tuple(round(v - d, 4) for v, d in zip(handle.axis_transform.translation.getValue(), (lift.x, lift.y, lift.z)))

    def choose(self, text):
        combo = self.dock._foamcad_fields["centre"][0]
        combo.setCurrentIndex(combo.findText(text))

    def test_switching_to_face_centre_moves_the_handle_and_back(self):
        handle = self.hole_form()
        for spin, value in zip(self.dock._foamcad_fields["position"][0]._foamcad_parts, (70.0, 40.0, 10.0)):
            spin.setValue(value)
        self.assertEqual(self.at(handle), (70.0, 40.0, 10.0))
        self.choose("Face centre")
        self.assertEqual(self.at(handle), (50.0, 30.0, 10.0), "the arrow stays at the typed point (R21)")
        self.choose("Picked point")
        self.assertEqual(self.at(handle), (70.0, 40.0, 10.0))
        self.assertEqual(self.applied, [])


if __name__ == "__main__":
    unittest.main()
