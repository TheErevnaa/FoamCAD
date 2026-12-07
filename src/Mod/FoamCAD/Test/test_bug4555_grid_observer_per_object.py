# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4555: the grid view's document observer runs for every changed property of every object on the GUI thread
(a transaction commit, a restore of thousands of objects); it must not read each object's PropertiesList."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from foamcad.scene import model as m  # noqa: E402


class _Body:
    """An ordinary object: reading its property list is the cost the observer must not pay."""

    Name = "Occ00033"

    @property
    def PropertiesList(self):  # noqa: N802 - FoamCAD API
        raise AssertionError("PropertiesList read for a non-scene object")


class _Grid:
    Name = "FoamCADGrid001"
    PropertiesList = [m.TYPE_PROPERTY]


setattr(_Grid, m.TYPE_PROPERTY, m.TYPE_GRID)


class GridObserverPerObjectTests(unittest.TestCase):
    def test_the_touch_tests_the_grid_set_and_the_name_before_the_property_list(self):
        text = (MODULE / "Gui" / "scene_fx" / "grid_view.py").read_text(encoding="utf-8")
        body = text[text.index("    def _touch(self, obj):"):]
        body = body[:body.index("    def slotCreatedObject")]
        self.assertIn("if _has_grid(doc) or (m.is_scene_object(obj) and m.scene_type(obj) == m.TYPE_GRID):", body)
        self.assertIn("schedule(doc)", body)

    def test_the_name_test_never_reads_an_ordinary_objects_properties(self):
        self.assertFalse(m.is_scene_object(_Body()))

    def test_a_grid_is_still_found(self):
        obj = _Grid()
        self.assertTrue(m.is_scene_object(obj) and m.scene_type(obj) == m.TYPE_GRID)


if __name__ == "__main__":
    unittest.main()
