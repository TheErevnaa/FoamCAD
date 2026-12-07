# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4187 (step 12 R12-A): Pull on an edge with Action = Chamfer, 1 typed into the in-canvas box (equal to the
1 mm default), then a click on empty canvas committed nothing; 2 typed did. The box took its text only when it
differed from the value, so the form never heard of the typing and D5 took the value for an untouched default.
Typing counts as a touch even when the value equals the default (D5, uniform response): the box notes the field
as edited on every way out (a press outside, focus out, Tab, the form's flush before a commit). Real offscreen Qt
and Coin, driven through the box's line edit as the replay did.
"""
import sys
import types
import unittest
from pathlib import Path
from pivy import coin
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
with fixture._STUBS:
    from Gui.options_host import OptionField, show_options, _dispose_existing
setUpModule, tearDownModule = fixture.start, fixture.stop

PULL_EDGE = (OptionField("distance", "Pull size", "length", 1.0),
             OptionField("mode", "Action", "choice", "Chamfer", ("Edge round", "Chamfer")))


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

    def __mul__(self, k):
        return Vector(self.x * k, self.y * k, self.z * k)


class TypedDefaultCommitsOnClickOutside(unittest.TestCase):
    def setUp(self):
        fixture.sys.modules['FoamApp'].Vector = Vector
        fixture.sys.modules['FoamApp'].Rotation = lambda: types.SimpleNamespace(multVec=lambda v: v)
        self.root, self.camera = coin.SoSeparator(), coin.SoOrthographicCamera()
        self.camera.height = 100
        gui = fixture.sys.modules['FoamGui']
        gui.Selection = types.SimpleNamespace(getSelectionEx=lambda: [])
        gui.activeDocument = lambda: types.SimpleNamespace(getInEdit=lambda: None,
            activeView=lambda: types.SimpleNamespace(getSceneGraph=lambda: self.root,
                                                     getCameraNode=lambda: self.camera))
        # no window.show(): a shown and hidden fixture window leaves test_w7x24_typed_picks without key focus
        self.applied = []
        self.dock = show_options('Pull', 'Pull', PULL_EDGE, lambda values: self.applied.append(values),
                                 preview=lambda values: None)
        self.pill = self.dock._foamcad_handle.pill

    def tearDown(self):
        _dispose_existing()
        fixture.app.processEvents()

    def type_into_box(self, text):
        line = self.pill.line_edit
        line.setText('1')  # the box shows the field's value (setText: not typed)
        line.selectAll()
        fixture.QtTest.QTest.keyClicks(line, text)  # typed, as the replay's input_keys

    def test_untouched_click_outside_commits_nothing(self):
        self.dock._foamcad_leave('empty_click')
        self.assertEqual(self.applied, [])  # D5: an untouched default is not applied by a click outside

    def test_value_typed_equal_to_the_default_commits_on_click_outside(self):
        self.type_into_box('1')
        self.assertEqual(self.dock._foamcad_leave('empty_click'), 'commit')
        self.assertEqual(len(self.applied), 1)
        self.assertAlmostEqual(float(self.applied[0]['distance']), 1.0)

    def test_focus_out_of_the_box_keeps_the_typed_default_as_an_edit(self):
        # the click on the canvas takes the focus first; the box must not lose the typing on the way
        self.type_into_box('1')
        self.assertTrue(self.pill.take_typed_text(refocus=False))
        self.assertFalse(self.pill.line_edit.isModified())
        self.assertEqual(self.dock._foamcad_leave('empty_click'), 'commit')
        self.assertEqual(len(self.applied), 1)

    def test_a_different_value_still_commits(self):
        self.type_into_box('2')
        self.assertEqual(self.dock._foamcad_leave('empty_click'), 'commit')
        self.assertAlmostEqual(float(self.applied[0]['distance']), 2.0)

    def test_stitch_close_gaps_typed_equal_commits(self):
        # the row's Stitch case: its value field (Close gaps up to, 0.01) has the same in-canvas box
        _dispose_existing()
        self.applied.clear()
        self.dock = show_options('Stitch', 'Stitch', (
            OptionField("close_gaps", "Close gaps up to", default=0.01, minimum=0.0),
            OptionField("solid", "Require a closed solid", "bool", False)),
            lambda values: self.applied.append(values), preview=lambda values: None)
        self.pill = self.dock._foamcad_handle.pill
        self.pill.line_edit.selectAll()
        fixture.QtTest.QTest.keyClicks(self.pill.line_edit, '0.01')
        self.assertEqual(self.dock._foamcad_leave('empty_click'), 'commit')
        self.assertEqual(len(self.applied), 1)


if __name__ == '__main__':
    unittest.main()
