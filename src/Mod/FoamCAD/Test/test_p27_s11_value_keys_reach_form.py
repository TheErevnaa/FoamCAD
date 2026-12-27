# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4266 (reopened by R12-C1b) and BUG-4319, through the application key filter and real key clicks.

4266: Pull armed with nothing picked shows its targeting form (no value field). Digits typed in the view were held
back from the 0-6 view accelerators, but the filter took that form for one whose value field takes them, so the key
was dropped and the status line never said "then type the value". The hint is now given when the open form has no
value field.

4319: with the focus on a combo of an Options form (Hole's Centre), digits reached the window's view accelerators
(the camera turned). They now go to the form's first value field.

Real offscreen Qt: a window with a 3D-view stand-in (class name View3DInventor..., as the GUI's), the form built by
show_options, toolmode's ToolKeyFilter installed on the application, and QTest key clicks that go through Qt's
shortcut map, so an accelerator that is not held back fires as it does in the GUI.
"""
import sys
import types
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
from options_offscreen_check import QtCore, QtGui, QtWidgets, QtTest
with fixture._STUBS:
    from Gui import event_dispatch, toolmode
    from Gui.options_host import OptionField, show_options, show_context_summary, _dispose_existing
setUpModule, tearDownModule = fixture.start, fixture.stop

PULL_PROMPT = "Pull — pick faces to offset along their normal, or edges to round or pull into a surface"


class View3DInventorViewer(QtWidgets.QGraphicsView):
    """Stands for the GUI's 3D view: toolmode._in_viewport reads 'View3DInventor' in the class name."""


class ValueKeysWhileAToolIsOpen(unittest.TestCase):
    def setUp(self):
        self.window = QtWidgets.QMainWindow()
        self.view = View3DInventorViewer(self.window)
        self.window.setCentralWidget(self.view)
        self.turned = []
        top = QtGui.QAction("Top", self.window)  # the stock single-key view accelerator (2 = Top)
        top.setShortcut(QtGui.QKeySequence("2"))
        top.triggered.connect(lambda: self.turned.append("2"))
        self.window.addAction(top)
        fixture._stub('FoamGui', getMainWindow=lambda: self.window)
        self.window.resize(900, 600)
        self.window.show()
        QtWidgets.QApplication.setActiveWindow(self.window)
        fixture.app.processEvents()
        self.hints = []
        self._statusbar = toolmode._statusbar
        toolmode._statusbar = lambda: types.SimpleNamespace(
            set_tool_context=lambda tool, text, hint=False: self.hints.append((tool, text, hint)))
        self._armed = toolmode._ARMED[0]
        toolmode._FILTER[0] = None
        self.key_filter = toolmode._install_filter()

    def tearDown(self):
        app = QtWidgets.QApplication.instance()
        event_dispatch.remove(app, self.key_filter)
        if toolmode._KEEPER[0] is not None:
            event_dispatch.remove(app, toolmode._KEEPER[0])
        toolmode._FILTER[0] = toolmode._KEEPER[0] = None
        toolmode._ARMED[0] = self._armed
        toolmode._statusbar = self._statusbar
        _dispose_existing()
        self.window.hide()
        self.window.deleteLater()
        fixture._stub('FoamGui', getMainWindow=lambda: fixture.window)
        fixture.app.processEvents()

    def arm_pull(self):
        toolmode._ARMED[0] = types.SimpleNamespace(tool_id="Pull", prompt=PULL_PROMPT, command="FoamCAD_Pull")
        dock = show_context_summary("Pull")  # what arming Pull shows before its pick
        fixture.app.processEvents()
        self.assertTrue(dock.isVisible())
        self.view.viewport().setFocus()
        fixture.app.processEvents()
        return dock

    def test_digits_before_the_pick_say_pick_first_and_leave_the_camera(self):
        self.arm_pull()
        QtTest.QTest.keyClicks(self.view.viewport(), "2.53")
        self.assertEqual(self.turned, [])
        self.assertTrue(self.hints, "no status hint for the digits typed before the pick")
        tool, text, hint = self.hints[-1]
        self.assertEqual((tool, hint), ("Pull", True))
        self.assertEqual(text, "Pull: pick faces to offset along their normal, or edges to round or pull into a surface, then type the value")

    def test_a_form_with_a_value_field_still_takes_the_digits(self):
        toolmode._ARMED[0] = types.SimpleNamespace(tool_id="Box", prompt="Box — pick", command="FoamCAD_Box")
        dock = show_options("Box", "Box", (OptionField("size", "Size", default=10.0),), lambda _v: None)
        fixture.app.processEvents()
        self.view.viewport().setFocus()
        fixture.app.processEvents()
        QtTest.QTest.keyClicks(self.view.viewport(), "25")  # input_keys target "view": every key to the view
        self.assertEqual(self.turned, [])
        self.assertEqual(self.hints, [])  # no "pick first": the field took them (BUG-3788)
        box = dock._foamcad_fields["size"][0]
        self.assertIn("25", box.text())

    def test_digits_on_a_combo_of_the_form_go_to_its_value_field(self):
        dock = show_options("Hole", "Hole", (
            OptionField("centre", "Centre", "choice", "Face centre", ("Face centre", "Picked point")),
            OptionField("diameter", "Diameter", default=6.0)), lambda _v: None)
        fixture.app.processEvents()
        combo = dock._foamcad_fields["centre"][0]
        combo.setFocus()
        fixture.app.processEvents()
        self.assertIs(QtWidgets.QApplication.focusWidget(), combo)
        for char in "2.7":  # a keyboard: each key goes to the focus, as input_keys without a target sends it
            QtTest.QTest.keyClick(QtWidgets.QApplication.focusWidget(), char)
        self.assertEqual(self.turned, [])  # the 2 turned the camera from the combo
        box = dock._foamcad_fields["diameter"][0]
        self.assertIn("2.7", box.text())
        self.assertEqual(combo.currentText(), "Face centre")

    def test_digits_on_the_combo_with_the_pill_on_screen_go_to_the_value_field(self):
        """R14-A (BUG-4319 reopened): Hole on a face shows the Diameter pill. The rule gave the key to the pill
        before it asked whether the focus was on the form's combo, so "4" reached the view accelerator (Rear) and
        Diameter stayed 6. The pill hears only the view; a key typed on the combo is the form's."""
        dock = show_options("Hole", "Hole", (
            OptionField("centre", "Centre", "choice", "Picked point", ("Face centre", "Picked point")),
            OptionField("diameter", "Diameter", default=6.0)), lambda _v: None)
        pill = QtWidgets.QLineEdit(self.view)
        pill.setObjectName("FoamCADFloatingPill")
        pill.show()
        rear = QtGui.QAction("Rear", self.window)  # 4 = Rear, the camera R14-A saw turn
        rear.setShortcut(QtGui.QKeySequence("4"))
        rear.triggered.connect(lambda: self.turned.append("4"))
        self.window.addAction(rear)
        fixture.app.processEvents()
        combo = dock._foamcad_fields["centre"][0]
        combo.setFocus()
        fixture.app.processEvents()
        self.assertIs(QtWidgets.QApplication.focusWidget(), combo)
        for char in "4.7":
            QtTest.QTest.keyClick(QtWidgets.QApplication.focusWidget(), char)
        self.assertEqual(self.turned, [])
        self.assertIn("4.7", dock._foamcad_fields["diameter"][0].text())
        self.assertEqual(combo.currentText(), "Picked point")
        self.assertEqual(pill.text(), "")

    def test_digits_while_the_ribbon_still_holds_the_keyboard_go_to_the_value_field(self):
        """BUG-5167: the click on a ribbon button opened the tool and the ribbon kept the focus; 125 turned the view
        three times and the size stayed."""
        dock = show_options("Sphere", "Sphere", (OptionField("radius", "Radius", default=5.0),), lambda _v: None)
        ribbon = QtWidgets.QDockWidget(self.window)
        ribbon.setObjectName("FoamCADRibbon")
        button = QtWidgets.QToolButton(ribbon)
        ribbon.setWidget(button)
        self.window.addDockWidget(QtCore.Qt.TopDockWidgetArea, ribbon)
        pill = QtWidgets.QLineEdit(self.view)
        pill.setObjectName("FoamCADFloatingPill")
        pill.show()
        fixture.app.processEvents()
        button.setFocus()
        fixture.app.processEvents()
        self.assertIs(QtWidgets.QApplication.focusWidget(), button)
        for char in "125":
            QtTest.QTest.keyClick(QtWidgets.QApplication.focusWidget(), char)
        self.assertEqual(self.turned, [])
        self.assertEqual(dock._foamcad_fields["radius"][0].value(), 125.0)

    def test_digits_on_the_combo_accumulate_when_events_run_between_keys(self):
        """R15-A (BUG-4319 reopened again): the first key moved the focus to Diameter by ShortcutFocusReason, and
        the field's FocusIn filter queued a selectAll for the next event-loop turn; it ran after the "4" landed, so
        the "7" replaced it ("47" read 7). A real keyboard lets the event loop run between keys."""
        dock = show_options("Hole", "Hole", (
            OptionField("centre", "Centre", "choice", "Picked point", ("Face centre", "Picked point")),
            OptionField("diameter", "Diameter", default=6.0)), lambda _v: None)
        fixture.app.processEvents()
        combo = dock._foamcad_fields["centre"][0]
        box = dock._foamcad_fields["diameter"][0]
        for typed in ("4.7", "47"):
            combo.setFocus()
            fixture.app.processEvents()
            self.assertIs(QtWidgets.QApplication.focusWidget(), combo)
            for char in typed:
                QtTest.QTest.keyClick(QtWidgets.QApplication.focusWidget(), char)
                for _ in range(3):
                    fixture.app.processEvents()
            self.assertEqual(self.turned, [])
            self.assertEqual(box.text().split()[0], typed)
            self.assertFalse(box.lineEdit().hasSelectedText())

    def test_rule_puts_the_focused_control_before_the_pill(self):
        act = toolmode.view_value_key_action
        self.assertEqual(act("4", pill=True, tool_open=True, form=True, control=True), "hold")
        self.assertEqual(act("4", pill=True, canvas=True, tool_open=True, form=True), "")  # the view's pill has it
        self.assertEqual(act("4", held=True, pill=True, tool_open=True, control=True), "")

    def test_digits_with_no_tool_open_keep_the_view_key(self):
        self.view.viewport().setFocus()
        fixture.app.processEvents()
        QtTest.QTest.keyClick(self.view.viewport(), "2")
        self.assertEqual(self.turned, ["2"])


if __name__ == "__main__":
    unittest.main()
