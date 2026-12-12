# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4696: an object whose ``Group`` property is a number (an imported DXF entity) broke every scene update.

``_see_through`` walked ``obj.Group`` as a list of children; a number raised TypeError in the AO mirror pass, and
the rig logged "scene effects: view update failed: 'int' object is not iterable" on each view update.
Live: sketch_dxf_a1_gui_check (no scene error after the DXF import).
"""

import sys
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.scene_fx import nodes  # noqa: E402


def _obj(group, transparency=0):
    return SimpleNamespace(ViewObject=SimpleNamespace(Visibility=True, Transparency=transparency), Group=group)


class SeeThroughGroupNumber(unittest.TestCase):
    def test_a_number_group_is_not_walked(self):
        self.assertFalse(nodes._see_through(_obj(7)))

    def test_a_list_group_is_still_walked(self):
        child = _obj(None, transparency=50)
        with unittest.mock.patch.object(nodes, "_shows_faces", return_value=True):
            self.assertTrue(nodes._see_through(_obj([child])))


if __name__ == "__main__":
    unittest.main()
