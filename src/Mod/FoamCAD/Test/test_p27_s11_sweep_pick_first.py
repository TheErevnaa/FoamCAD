# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3607 (reopened, R12-A3) and BUG-4327: Sweep armed with nothing picked.

3607: the Options panel scrolled both ways (about 1150 px of content in a 400 px viewport) and opened scrolled down
to End scale, so the Profiles and Path lists were out of sight. Six pick lists were each 120 px (34 for one-row
lists) with a row of Up / Down / Remove buttons, empty or not, and the style sheet's 80 px button minimum made each
button row wider than the dock. Now an empty list shows only its radio (its box only while it takes the next pick),
the buttons only while it holds rows, the Auxiliary spine and Helix axis edge lists only when they apply, and a
pick-first form whose list still waits for its pick opens at the top.

4327: a "Helix pitch" box and handle stood in the view while the Helix group was collapsed: the handle offered
every dimension whose row was shown, open group or not. It now drags only a dimension on screen and parks when
there is none.

Real offscreen Qt and Coin: Sweep.Activated builds the form, the pick panel and the handle as the ribbon does.
"""
import sys
import types
import unittest
from pathlib import Path
from pivy import coin
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
from PySide6 import QtWidgets
with fixture._STUBS:
    from Gui.options_host import OptionField, show_options, _dispose_existing
    from Gui import commands_surface as cs
    from Gui import surface_params as sp
setUpModule, tearDownModule = fixture.start, fixture.stop

#: FreeCAD.qss gives every QPushButton this padding and minimum (BUG-3607's horizontal scroll)
APP_SHEET = "QPushButton { padding: 3px 12px; min-width: 80px; }"


class Vector:
    def __init__(self, x=0, y=0, z=0):
        if isinstance(x, Vector):
            x, y, z = x.x, x.y, x.z
        self.x, self.y, self.z = x, y, z
        self.Length = (x * x + y * y + z * z) ** .5

    def normalize(self):
        self.x, self.y, self.z = self.x / self.Length, self.y / self.Length, self.z / self.Length

    def __add__(self, other):
        return Vector(self.x + other.x, self.y + other.y, self.z + other.z)

    def __sub__(self, other):
        return Vector(self.x - other.x, self.y - other.y, self.z - other.z)

    def __mul__(self, k):
        return Vector(self.x * k, self.y * k, self.z * k)


class _Base(unittest.TestCase):
    def setUp(self):
        app_module = fixture.sys.modules['FoamApp']
        app_module.Vector = Vector
        app_module.Rotation = lambda: types.SimpleNamespace(multVec=lambda v: v)
        self.root, self.camera = coin.SoSeparator(), coin.SoOrthographicCamera()
        self.camera.height = 100
        view = types.SimpleNamespace(getSceneGraph=lambda: self.root, getCameraNode=lambda: self.camera)
        gui = fixture.sys.modules['FoamGui']
        self.observers = []
        gui.Selection = types.SimpleNamespace(getSelectionEx=lambda *_a: [], addObserver=self.observers.append,
                                              removeObserver=lambda _o: None, clearSelection=lambda: None,
                                              addSelection=lambda *_a: None)
        gui.activeDocument = lambda: types.SimpleNamespace(getInEdit=lambda: None, activeView=lambda: view)
        fixture.document.getObject = lambda _name: None  # PickSession.sync highlights what the lists hold
        self.sheet = fixture.app.styleSheet()
        fixture.app.setStyleSheet(APP_SHEET)
        fixture.window.resize(1280, 720)
        fixture.window.show()
        fixture.app.processEvents()

    def tearDown(self):
        _dispose_existing()
        fixture.app.setStyleSheet(self.sheet)
        del fixture.document.getObject
        fixture.app.processEvents()

    def pick(self, obj, sub):
        """A canvas pick as the selection observer hears it (PickSession), then the panel's queued refresh."""
        self.observers[-1].addSelection(fixture.document.Name, obj, sub, (0.0, 0.0, 0.0))
        for _ in range(3):
            fixture.app.processEvents()

    def sweep(self):
        dock = cs.Sweep().Activated()
        fixture.app.processEvents()
        self.assertIsNotNone(dock)
        return dock


class SweepPanelOpensOnItsPicks(_Base):
    def test_opens_at_the_top_with_the_profiles_list_in_view(self):
        dock = self.sweep()
        scroll = dock.findChild(QtWidgets.QScrollArea)
        self.assertEqual(scroll.verticalScrollBar().value(), 0)  # was scrolled to End scale
        profiles = dock.findChild(QtWidgets.QListWidget, "FoamCADPickList_profiles")
        top = profiles.mapTo(scroll.viewport(), profiles.rect().topLeft()).y()
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(top + profiles.height(), scroll.viewport().height())

    def test_empty_lists_take_no_room(self):
        dock = self.sweep()
        lists = {w.objectName()[len("FoamCADPickList_"):]: w
                 for w in dock.findChildren(QtWidgets.QListWidget) if w.objectName().startswith("FoamCADPickList_")}
        shown = {key for key, w in lists.items() if not w.isHidden()}
        self.assertEqual(shown, {"profiles"})  # only the list that takes the next pick
        self.assertLessEqual(lists["profiles"].height(), 40)  # one row, not 120 px
        buttons = [w for w in dock.findChildren(QtWidgets.QWidget)
                   if w.objectName().startswith("FoamCADPickButtons_") and not w.isHidden()]
        self.assertEqual(buttons, [])  # nothing to move or remove yet
        radios = {w.objectName()[len("FoamCADPickTarget_"):] for w in dock.findChildren(QtWidgets.QRadioButton)
                  if w.objectName().startswith("FoamCADPickTarget_") and not w.isHidden()}
        self.assertEqual(radios, {"profiles", "path", "guide", "cut_from"})  # no Auxiliary spine, no Helix axis

    def test_buttons_do_not_force_a_horizontal_scroll(self):
        dock = self.sweep()
        self.pick("Sketch", "Edge1")
        for name in ("Up", "Down", "Remove"):
            button = dock.findChild(QtWidgets.QPushButton, "FoamCADPick%s_profiles" % name)
            text = button.fontMetrics().horizontalAdvance(button.text())
            # its text and a little padding; with the sheet's 80 px minimum each was 106 px (a 330 px row)
            self.assertLess(button.minimumSizeHint().width(), text + 16, name)

    def test_a_list_with_picks_shows_its_box_and_buttons(self):
        dock = self.sweep()
        self.pick("Sketch", "")  # a whole profile: Profiles hands on to Path
        self.assertFalse(_child(dock, "FoamCADPickList_profiles").isHidden())
        self.assertFalse(_child(dock, "FoamCADPickButtons_profiles").isHidden())
        self.assertFalse(_child(dock, "FoamCADPickList_path").isHidden())  # takes the next pick
        self.assertTrue(_child(dock, "FoamCADPickButtons_path").isHidden())
        self.assertIsNone(dock.findChild(QtWidgets.QPushButton, "FoamCADPickUp_cut_from"))  # one row: Remove only

    def test_auxiliary_and_helix_axis_lists_follow_their_options(self):
        dock = self.sweep()
        mode = dock._foamcad_fields["mode"][0]
        mode.setCurrentText("Auxiliary")
        fixture.app.processEvents()
        self.assertFalse(_child(dock, "FoamCADPickTarget_auxiliary").isHidden())
        dock._foamcad_fields["helix_pitch"][0].setValue(5.0)
        fixture.app.processEvents()
        self.assertFalse(_child(dock, "FoamCADPickTarget_helix_axis_edge").isHidden())
        mode.setCurrentText("Corrected")
        fixture.app.processEvents()
        self.assertTrue(_child(dock, "FoamCADPickTarget_auxiliary").isHidden())


def _child(dock, name):
    found = dock.findChild(QtWidgets.QWidget, name)
    assert found is not None, name
    return found


class SweepHandleOnlyOnScreen(_Base):
    def test_no_helix_pitch_box_while_helix_is_collapsed(self):
        dock = self.sweep()
        handle = dock._foamcad_handle
        self.assertTrue(handle.parked)
        self.assertIsNone(handle.dragger)
        self.assertTrue(handle.pill.widget.isHidden())
        self.assertTrue(handle.chooser.isHidden())

    def test_opening_helix_brings_the_handle(self):
        dock = self.sweep()
        handle = dock._foamcad_handle
        dock._foamcad_groups["Helix"][0].setChecked(True)
        fixture.app.processEvents()
        self.assertFalse(handle.parked)
        self.assertEqual(handle.name, "helix_pitch")
        self.assertIsNotNone(handle.dragger)
        dock._foamcad_groups["Helix"][0].setChecked(False)
        fixture.app.processEvents()
        self.assertTrue(handle.parked)
        self.assertIsNone(handle.dragger)

    def test_thin_wall_moves_the_handle_to_wall_thickness(self):
        dock = self.sweep()
        handle = dock._foamcad_handle
        dock._foamcad_fields["thin"][0].setChecked(True)
        fixture.app.processEvents()
        self.assertFalse(handle.parked)
        self.assertEqual(handle.name, "thin_wall")
        index = handle.chooser.findData("helix_pitch")
        self.assertFalse(handle.chooser.model().item(index).isEnabled())  # not offered from the chooser either

    def test_thin_wall_with_helix_open_takes_the_handle(self):
        # BUG-4353 (R13-A): with Helix open the handle stayed on Helix pitch when Thin wall was ticked
        dock = self.sweep()
        handle = dock._foamcad_handle
        dock._foamcad_groups["Helix"][0].setChecked(True)
        fixture.app.processEvents()
        self.assertEqual(handle.name, "helix_pitch")
        dock._foamcad_fields["thin"][0].setChecked(True)
        fixture.app.processEvents()
        self.assertEqual(handle.name, "thin_wall")                         # was: helix_pitch
        self.assertEqual(handle.chooser.currentData(), "thin_wall")
        index = handle.chooser.findData("helix_pitch")
        self.assertTrue(handle.chooser.model().item(index).isEnabled())    # still offered: Helix is open
        dock._foamcad_fields["thin"][0].setChecked(False)
        fixture.app.processEvents()
        self.assertEqual(handle.name, "helix_pitch")                       # back to the one still shown

    def test_opening_helix_with_thin_wall_on_takes_the_handle(self):
        dock = self.sweep()
        handle = dock._foamcad_handle
        dock._foamcad_fields["thin"][0].setChecked(True)
        fixture.app.processEvents()
        self.assertEqual(handle.name, "thin_wall")
        dock._foamcad_groups["Helix"][0].setChecked(True)
        fixture.app.processEvents()
        self.assertEqual(handle.name, "helix_pitch")                       # the group just opened is the user's

    def test_an_option_change_that_shows_nothing_new_keeps_the_handle(self):
        dock = self.sweep()
        handle = dock._foamcad_handle
        dock._foamcad_fields["thin"][0].setChecked(True)
        fixture.app.processEvents()
        dock._foamcad_show_field("thin_wall", True)                        # shown again: not a new dimension
        fixture.app.processEvents()
        self.assertEqual(handle.name, "thin_wall")


class PickFirstScroll(_Base):
    """The arming scroll rule alone, on a form long enough to scroll."""

    def form(self, picking):
        def header(body):
            widget = QtWidgets.QLabel("pick lists", body)
            widget._foamcad_picking = lambda: picking
            return widget
        fields = (OptionField("solid", "Solid", "bool", True),) + tuple(
            OptionField("c%d" % i, "Choice %d" % i, "choice", "A", ("A", "B")) for i in range(14)) + (
            OptionField("size", "Size", "length", 1.0),)
        dock = show_options("Probe", "Probe", fields, lambda _v: None, header=header)
        fixture.app.processEvents()
        return dock.findChild(QtWidgets.QScrollArea)

    def test_waiting_for_a_pick_opens_at_the_top(self):
        scroll = self.form(True)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(scroll.verticalScrollBar().value(), 0)

    def test_picks_made_scrolls_to_the_value_box(self):
        scroll = self.form(False)  # BUG-3336 kept: the value box below the fold comes into view
        self.assertGreater(scroll.verticalScrollBar().value(), 0)


class SweepSlotsShown(unittest.TestCase):
    def test_pure_rule(self):
        base = {"mode": "Corrected", "helix_pitch": 0.0}
        self.assertEqual(sp.sweep_slots_shown(base), {"profiles", "path", "guide", "cut_from"})
        self.assertIn("auxiliary", sp.sweep_slots_shown(dict(base, mode="Auxiliary")))
        self.assertIn("helix_axis_edge", sp.sweep_slots_shown(dict(base, helix_pitch=4.0)))


if __name__ == '__main__':
    unittest.main()
