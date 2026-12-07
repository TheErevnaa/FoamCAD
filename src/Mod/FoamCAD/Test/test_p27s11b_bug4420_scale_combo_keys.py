# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4420 (R22 GUI replay of w4_n923_draw_gui_check B2): the Base View panel refused Done with "give both X and Y
on the sheet". The check chose Scale 1:2 by typing "1:2" on the focused Scale combo (a combo's keyboard search); the
BUG-4319 rule handed every digit typed on a form's combo to the form's first value field, which on Base View is
Position X, so X read 12 and Y 0. A combo whose own entries start with a value key (or an editable one) keeps it;
the Hole case of BUG-4319 (Centre: Face centre / Picked point) still sends digits to Diameter.

Real offscreen Qt, as test_p27_s11_value_keys_reach_form: the form built by show_options, toolmode's key filter on
the application, QTest key clicks through Qt's shortcut map (a "1" view accelerator stands for the stock one).
"""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
from options_offscreen_check import QtGui, QtWidgets, QtTest
with fixture._STUBS:
    from Gui import event_dispatch, toolmode
    from Gui.options_host import OptionField, show_options, _dispose_existing
setUpModule, tearDownModule = fixture.start, fixture.stop

SCALES = ("auto", "1:1", "1:2", "1:5", "1:10", "2:1", "5:1")


class View3DInventorViewer(QtWidgets.QGraphicsView):
    """Stands for the GUI's 3D view: toolmode._in_viewport reads 'View3DInventor' in the class name."""


class ScaleComboKeepsItsKeys(unittest.TestCase):
    def setUp(self):
        self.window = QtWidgets.QMainWindow()
        self.view = View3DInventorViewer(self.window)
        self.window.setCentralWidget(self.view)
        self.turned = []
        front = QtGui.QAction("Front", self.window)  # the stock single-key view accelerator (1 = Front)
        front.setShortcut(QtGui.QKeySequence("1"))
        front.triggered.connect(lambda: self.turned.append("1"))
        self.window.addAction(front)
        fixture._stub('FoamGui', getMainWindow=lambda: self.window)
        self.window.resize(900, 600)
        self.window.show()
        QtWidgets.QApplication.setActiveWindow(self.window)
        fixture.app.processEvents()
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
        _dispose_existing()
        self.window.hide()
        self.window.deleteLater()
        fixture._stub('FoamGui', getMainWindow=lambda: fixture.window)
        fixture.app.processEvents()

    def base_view_form(self):
        dock = show_options("DrawingBaseView", "Base View", (
            OptionField("direction", "View", "choice", "front", ("front", "top", "right")),
            OptionField("scale", "Scale", "choice", "auto", SCALES),
            OptionField("x", "Position X on sheet (0 = automatic)", "length", 0.0, minimum=0.0, maximum=10000.0),
            OptionField("y", "Position Y on sheet (0 = automatic)", "length", 0.0, minimum=0.0, maximum=10000.0)),
            lambda _v: None)
        fixture.app.processEvents()
        return dock

    def test_typing_1_2_on_scale_picks_the_scale_and_leaves_x_alone(self):
        dock = self.base_view_form()
        combo = dock._foamcad_fields["scale"][0]
        combo.setFocus()
        fixture.app.processEvents()
        self.assertIs(QtWidgets.QApplication.focusWidget(), combo)
        QtTest.QTest.keyClicks(combo, "1:2")  # the check's pick_combo: keyboard search on the focused combo
        fixture.app.processEvents()
        self.assertEqual(combo.currentText(), "1:2")
        self.assertEqual(self.turned, [])  # the camera never turns while a tool is open (BUG-4266)
        values = dock._foamcad_values()
        self.assertEqual(float(getattr(values["x"], "value", values["x"])), 0.0)
        self.assertEqual(float(getattr(values["y"], "value", values["y"])), 0.0)
        self.assertIs(QtWidgets.QApplication.focusWidget(), combo)

    def test_digits_on_a_word_combo_still_go_to_the_value_field(self):
        """BUG-4319 unchanged: Hole's Centre has no entry a digit finds, so "4.7" goes to Diameter."""
        dock = show_options("Hole", "Hole", (
            OptionField("centre", "Centre", "choice", "Picked point", ("Face centre", "Picked point")),
            OptionField("diameter", "Diameter", default=6.0)), lambda _v: None)
        fixture.app.processEvents()
        combo = dock._foamcad_fields["centre"][0]
        combo.setFocus()
        fixture.app.processEvents()
        for char in "4.7":
            QtTest.QTest.keyClick(QtWidgets.QApplication.focusWidget(), char)
            fixture.app.processEvents()
        self.assertEqual(self.turned, [])
        self.assertIn("4.7", dock._foamcad_fields["diameter"][0].text())
        self.assertEqual(combo.currentText(), "Picked point")

    def test_rule(self):
        searches = toolmode.control_searches_values
        self.assertTrue(searches(SCALES))
        self.assertTrue(searches(("Simple",), editable=True))
        self.assertFalse(searches(("Face centre", "Picked point")))
        self.assertFalse(searches(()))
        act = toolmode.view_value_key_action
        self.assertEqual(act("1", tool_open=True, form=True, control=True, keeps=True), "keep")
        self.assertEqual(act("1", tool_open=True, form=True, control=True), "hold")
        self.assertEqual(act("1", held=True, tool_open=True, control=True, keeps=True), "")


if __name__ == "__main__":
    unittest.main()
