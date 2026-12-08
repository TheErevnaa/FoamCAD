# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4583: a right click on a selected face of a filleted or fused body dropped the selection to that face.

The live selection keeps the new-style sub-name of such a face (``";#7:1;FIL;:H1:4,F.Face26"``, Selection.cpp
checkSelection), while the 3D view pick names it ``"Face26"``; `contained` compared the two strings, so the hit
never lay inside the selection. A box has no element map, which is why the control case kept both faces.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE.parent / "Gui"))

from viewport_menu import Pick, contained, context_target  # noqa: E402

D = "Pusher_Drone"
FIN = Pick(D, "FilletFinBoom", ";#7:1;FIL;:H1:4,F.Face15", "Part::Fillet", "Airframe (filleted)")
BODY = Pick(D, "FilletFinBoom", ";#9:2;FIL;:H1:4,F.Face26", "Part::Fillet", "Airframe (filleted)")
PROP = Pick(D, "Propeller", ";#3:1;FUS;:H2:3,F.Face2", "Part::MultiFuse", "Propeller")


def hit(obj, sub, typeid="Part::Fillet"):
    return Pick(D, obj, sub, typeid, obj)


class MappedSelection(unittest.TestCase):
    def test_right_click_on_a_selected_face_of_two_bodies_keeps_both(self):
        for target in (hit("Propeller", "Face2", "Part::MultiFuse"), hit("FilletFinBoom", "Face15")):
            new, scope, _prompt = context_target((PROP, FIN), target)
            self.assertEqual(new, (PROP, FIN))
            self.assertEqual(scope, "Face")

    def test_two_faces_of_one_filleted_body_stay_selected(self):
        new, _scope, _prompt = context_target((FIN, BODY), hit("FilletFinBoom", "Face26"))
        self.assertEqual(new, (FIN, BODY))

    def test_another_face_still_replaces_the_selection(self):
        new, _scope, _prompt = context_target((PROP, FIN), hit("FilletFinBoom", "Face3"))
        self.assertEqual([p.subname for p in new], ["Face3"])

    def test_mapped_names_inside_a_link_path_compare_by_occurrence(self):
        selected = Pick(D, "Asm", "Lnk001.;#7:1;FIL.Face4", "App::Part", "Asm")
        self.assertTrue(contained(Pick(D, "Asm", "Lnk001.Face4"), selected))
        self.assertFalse(contained(Pick(D, "Asm", "Lnk002.Face4"), selected))


if __name__ == "__main__":
    unittest.main()
