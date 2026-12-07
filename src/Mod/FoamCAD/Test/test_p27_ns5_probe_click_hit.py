# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3905: input_probe names what a click at the pixel selects.

The probe took the front hit of a 4 px ray pick; a click (SoFCUnifiedSelection::getPickedList) picks at the
viewer's radius and lets a later edge or vertex hit of the same object, within 0.2 (squared distance) of the
front point, win over the face. On small faces (blade tips, sweep end caps) the probe said Face and the click
selected an edge. `click_hit` applies the click's rule to every hit at the viewer's radius."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

try:
    from PySide6 import QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


def hit(obj, component, x, y=0.0, z=0.0, doc="D"):
    return {"Document": doc, "Object": obj, "Component": component, "x": x, "y": y, "z": z}


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class ClickHitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QtWidgets.QApplication.instance() is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.click_hit = staticmethod(input_tools.click_hit)

    def test_edge_beside_the_face_point_wins_as_in_a_click(self):
        self.assertEqual(self.click_hit([hit("Prop", "Face7", 0.0), hit("Prop", "Edge17", 0.3)])["Component"],
                         "Edge17")

    def test_vertex_beats_edge(self):
        picks = [hit("Box", "Face1", 0.0), hit("Box", "Edge2", 0.1), hit("Box", "Vertex3", 0.2)]
        self.assertEqual(self.click_hit(picks)["Component"], "Vertex3")

    def test_far_edge_or_another_object_does_not_take_the_click(self):
        self.assertEqual(self.click_hit([hit("Box", "Face1", 0.0), hit("Box", "Edge2", 0.5)])["Component"], "Face1")
        self.assertEqual(self.click_hit([hit("Box", "Face1", 0.0), hit("Cyl", "Edge2", 0.0)])["Component"], "Face1")

    def test_nothing_hit(self):
        self.assertIsNone(self.click_hit(None))
        self.assertIsNone(self.click_hit([]))


if __name__ == "__main__":
    unittest.main()
