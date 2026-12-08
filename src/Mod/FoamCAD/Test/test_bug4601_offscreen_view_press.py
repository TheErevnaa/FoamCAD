# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4601: input_pointer pressed the 3D view at a pixel outside it.

A model point off the camera projected to [4327, -2161]; a left click there selected Face6 and a right click opened
the viewport menu, both reporting `inside: false`. A person cannot press where the view does not show, so a press
(click, double click, press, drag start) outside the viewport is refused; a drag begun inside may still leave it,
and a move or release outside (a continuation) is still delivered."""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

try:
    from PySide6 import QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


class _Doc:
    Name = "Unnamed"


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class OffscreenViewPressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        from foamcad.agent.errors import CadApiError
        cls.tools, cls.error = input_tools, CadApiError

    def setUp(self):
        self.tools._HELD.update(receiver=None, button=None, down=False)
        self.viewport = QtWidgets.QWidget()
        self.viewport.resize(400, 300)
        self.presses = []
        self.viewport.mousePressEvent = lambda event: self.presses.append(event.position().toPoint())
        self.viewport.show()
        self.app.processEvents()
        self.addCleanup(self.viewport.deleteLater)
        self.addCleanup(self.viewport.close)
        for name, value in (("_window", self.viewport), ("front_page", None), ("_in_front", True),
                            ("_view_widgets", (object(), self.viewport))):
            patcher = mock.patch.object(self.tools, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_sequence(self, sequence):
        end = time.monotonic() + 5.0
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the events were not all delivered")
        return sequence.report()

    def pointer(self, **args):
        return self.tools._pointer(_Doc(), args)

    def test_a_click_off_the_view_is_refused(self):
        for action in ("click", "double_click", "press", "drag"):
            for button in ("left", "right"):
                with self.subTest(action=action, button=button):
                    path = {"path": [[4327, -2161], [100, 100]]} if action == "drag" else {"point": [4327, -2161]}
                    with self.assertRaises(self.error) as caught:
                        self.pointer(action=action, button=button, **path)
                    self.assertEqual(caught.exception.details["reason"], "outside_view")
        self.assertEqual(self.presses, [])

    def test_a_projected_model_point_off_the_camera_is_refused(self):
        with mock.patch.object(self.tools, "_view_pixel", return_value=(4327.0, -2161.0)):
            with self.assertRaises(self.error):
                self.pointer(action="click", point=[30.0, 20.0, 20.0])
        self.assertEqual(self.presses, [])

    def test_a_click_inside_the_view_is_delivered(self):
        report = self.run_sequence(self.pointer(action="click", point=[120, 90]))
        self.assertTrue(report["completed"], report)
        self.assertEqual([(p.x(), p.y()) for p in self.presses], [(120, 90)])

    def test_a_drag_begun_inside_may_leave_the_view(self):
        report = self.run_sequence(self.pointer(action="drag", path=[[120, 90], [900, -50]], steps=2))
        self.assertTrue(report["completed"], report)
        self.assertEqual(len(self.presses), 1)

    def test_a_move_or_release_off_the_view_continues_a_held_press(self):
        self.run_sequence(self.pointer(action="press", point=[120, 90]))
        self.assertTrue(self.run_sequence(self.pointer(action="move", point=[900, -50]))["completed"])
        self.assertTrue(self.run_sequence(self.pointer(action="release", point=[900, -50]))["completed"])


if __name__ == "__main__":
    unittest.main()
