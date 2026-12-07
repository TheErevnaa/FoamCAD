# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4419 (Step 12 R21 replay P2): Esc during a handle drag closed the whole tool.

K01_box Face3 Draft (or Face6 Pull): press on the angle ring / arrow, move, Esc, release: the form's Esc
(`options_host.escape`, which every Esc route reaches through ``dock._foamcad_escape``) dropped the drag and closed
the tool in the same press. Lead decision: an Esc mid-drag puts the value back and keeps the tool open; the next
Esc closes it. Offscreen Coin and Qt (the real options form), callbacks driven directly.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_manipulator_offscreen as base  # noqa: E402
setUpModule, tearDownModule = base.fixture.start, base.fixture.stop  # BUG-2453


class EscapeMidDragTests(base.HandleTests):
    def drag(self, handle, travel):
        handle.start(handle, handle.dragger)
        handle.dragger.translation = (travel, 0, 0)
        handle.motion(handle, handle.dragger)

    def test_esc_mid_drag_restores_the_value_and_keeps_the_tool_open(self):
        handle = self.form()
        widget = self.dock._foamcad_fields['distance'][0]
        self.drag(handle, 2)
        self.assertNotAlmostEqual(widget.value(), 5)
        self.assertEqual(self.dock._foamcad_escape(), "drag")
        self.assertAlmostEqual(widget.value(), 5)
        self.assertIs(self.dock._foamcad_handle, handle)  # the tool and its handle are still there
        self.assertFalse(handle.closed)
        handle.finish(handle, handle.dragger)  # the release ends the cancelled gesture
        self.assertAlmostEqual(widget.value(), 5)
        self.assertEqual(self.applied, [])
        self.drag(handle, 1)  # the tool still drags
        self.assertNotAlmostEqual(widget.value(), 5)
        handle.finish(handle, handle.dragger)

    def test_the_next_esc_closes_the_tool(self):
        handle = self.form()
        self.drag(handle, 2)
        self.assertEqual(self.dock._foamcad_escape(), "drag")
        self.assertEqual(self.dock._foamcad_escape(), "tool")  # a second Esc, mouse still down: the tool closes
        self.assertTrue(handle.closed)
        self.assertEqual(self.applied, [])

    def test_esc_without_a_drag_closes_the_tool_in_one_press(self):  # D9 unchanged
        handle = self.form()
        self.assertEqual(self.dock._foamcad_escape(), "tool")
        self.assertTrue(handle.closed)
        self.assertEqual(self.applied, [])


class GestureEscapeKeepsTheHandleDragTests(unittest.TestCase):
    """BUG-4419 (R21/R22, live): the gesture filter's BUG-2264 Esc sent a release for the held left button before
    the form saw the key. That release finished the handle drag at the dragged value, so the form's Esc found no
    drag and closed the tool. A running, not yet cancelled handle drag keeps its button, like a sketch edit."""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from Gui import gestures
        self.g = gestures

    def test_a_running_handle_drag_keeps_the_left_button(self):
        nav = self.g.NavigationButtons()
        nav.pressed(self.g.LEFT_BUTTON)
        self.assertEqual(nav.escape(self.g.escape_keeps(False, True)), 0)  # no release sent: the form cancels
        self.assertEqual(nav.escape(self.g.escape_keeps(False, False)), self.g.LEFT_BUTTON)  # navigation as before
        self.assertEqual(self.g.escape_keeps(True, False), self.g.LEFT_BUTTON)  # BUG-2241 unchanged

    def test_end_drag_asks_whether_a_handle_drag_runs(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "gestures.py").read_text(encoding="utf-8")
        body = source.split("def _end_drag(self):", 1)[1].split("def _send_release", 1)[0]
        self.assertIn("escape_keeps(_sketch_in_edit(), handle_drag_running())", body)

    def test_handle_drag_running_reads_the_open_form_handle(self):
        from unittest import mock
        handle = mock.Mock(closed=False, moving=True, drag_cancelled=False)
        dock = mock.Mock(_foamcad_handle=handle)
        with mock.patch("Gui.options_host._find", return_value=dock):
            self.assertTrue(self.g.handle_drag_running())
            handle.drag_cancelled = True  # the first Esc cancelled it: a second Esc releases and closes
            self.assertFalse(self.g.handle_drag_running())
            handle.drag_cancelled, handle.moving = False, False
            self.assertFalse(self.g.handle_drag_running())
        with mock.patch("Gui.options_host._find", return_value=None):
            self.assertFalse(self.g.handle_drag_running())


if __name__ == '__main__':
    unittest.main()
