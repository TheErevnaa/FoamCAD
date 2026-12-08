# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4263: the Hole handle (the cyan arrow, seen end-on as a dot) follows the centre typed in X/Y/Z.

Before, the handle stayed on the first pick while the preview and the commit used the typed centre.
Offscreen Coin and Qt (the shared fixture of test_manipulator_offscreen).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_manipulator_offscreen as base  # noqa: E402

setUpModule, tearDownModule = base.fixture.start, base.fixture.stop  # BUG-2453
manipulator, OptionField, show_options = base.manipulator, base.OptionField, base.show_options


class FollowsTypedCentreTests(unittest.TestCase):
    def test_only_the_picked_point_choice_follows(self):
        self.assertTrue(manipulator.follows_typed_centre("Picked point"))
        self.assertTrue(manipulator.follows_typed_centre(""))
        self.assertFalse(manipulator.follows_typed_centre("Face centre"))
        self.assertFalse(manipulator.follows_typed_centre("From edges"))
        self.assertEqual(manipulator.CENTRE_FIELDS.get("Hole"), "position")


class HoleHandleTests(base.HandleTests):
    def hole_form(self, centre=None):
        fields = [OptionField("position", "Hole centre", "pick", (20.0, 30.0, 20.0), kinds=("Point",))]
        if centre is not None:
            fields.append(OptionField("centre", "Centre", "choice", centre, ("Picked point", "Face centre")))
        fields.append(OptionField("diameter", "Diameter", default=6.0, minimum=0.0001))
        self.dock = show_options("Hole", "Hole", tuple(fields), lambda values: self.applied.append(values),
                                 preview=lambda values: self.previews.append(values))
        return self.dock._foamcad_handle

    def type_centre(self, x, y, z):
        for spin, value in zip(self.dock._foamcad_fields["position"][0]._foamcad_parts, (x, y, z)):
            spin.setValue(value)

    def at(self, handle):  # the drawn arrow's anchor: BUG-4631 lifts the arrow off it by arrow_gap
        lift = handle.direction * (handle.arrow_gap * handle.scale)
        return tuple(round(v - d, 4) for v, d in zip(handle.axis_transform.translation.getValue(), (lift.x, lift.y, lift.z)))

    def test_typed_centre_moves_the_handle(self):
        handle = self.hole_form()
        self.type_centre(60.0, 70.0, 20.0)
        self.assertEqual((handle.position.x, handle.position.y, handle.position.z), (60.0, 70.0, 20.0))
        self.assertEqual(self.at(handle), (60.0, 70.0, 20.0), "the drawn arrow stays on the first pick")
        self.assertEqual(self.applied, [])

    def test_face_centre_choice_leaves_the_handle(self):
        handle = self.hole_form(centre="Face centre")
        before = self.at(handle)
        self.type_centre(60.0, 70.0, 20.0)
        self.assertEqual(self.at(handle), before)


if __name__ == "__main__":
    unittest.main()
