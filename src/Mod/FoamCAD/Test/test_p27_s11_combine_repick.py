# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3573 (step 12 R12-A): Combine's Base body / Tool body boxes, driven as the replay did.

1. With a box armed, picking the body the other box holds said "K02_cyl.Face1 is already listed": the pick list
   refused anything listed anywhere. A one-body box now takes a re-pick in place of its body, and a pick of the
   other box's body swaps the two.
2. After the boxes were re-picked, the view was left with the last picked face selected (K01_box.Face6), so Enter
   and Done answered "Still targeting K01_box.Face6 -> K02_cyl.Face1 ... reopen the tool" and nothing committed.
   A selection that only names bodies the boxes hold is the operands, not a new target: the form applies on the
   boxes. Pick model built from the real Combine fields; the Done path through show_options on offscreen Qt.
"""
import sys
import types
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
with fixture._STUBS:
    from Gui import commands_direct, options_host
    from Gui.options_host import show_options, _dispose_existing
setUpModule, tearDownModule = fixture.start, fixture.stop

DOC = ""  # no document name: _pick_record looks nothing up in the stub


def combine_fields():
    return commands_direct.combine_fields("Merge", True, False, (), "K01_box", "K02_cyl")


def entry(name, *subs):
    return types.SimpleNamespace(DocumentName=DOC, ObjectName=name, SubElementNames=subs)


class RepickModel(unittest.TestCase):
    def model(self, active):
        model = options_host.pick_model(combine_fields(), {"base": ("K01_box",), "tool": ("K02_cyl",)})
        model.active = active  # start_picking: the box the user armed
        return model

    def test_picking_the_tool_body_into_base_swaps(self):
        model = self.model("base")
        self.assertEqual(model.add("K02_cyl.Face1"), "base")
        self.assertEqual((model.refs("base"), model.refs("tool")), (["K02_cyl"], ["K01_box"]))

    def test_picking_the_base_body_into_tool_swaps(self):
        model = self.model("tool")
        self.assertEqual(model.add("K01_box.Face6"), "tool")
        self.assertEqual((model.refs("base"), model.refs("tool")), (["K02_cyl"], ["K01_box"]))

    def test_another_body_replaces_the_armed_box(self):
        model = self.model("tool")
        self.assertEqual(model.add("K03_cone.Face2"), "tool")
        self.assertEqual((model.refs("base"), model.refs("tool")), (["K01_box"], ["K03_cone"]))

    def test_the_same_body_again_changes_nothing(self):
        model = self.model("base")
        self.assertIsNone(model.add("K01_box.Face3"))
        self.assertEqual((model.refs("base"), model.refs("tool")), (["K01_box"], ["K02_cyl"]))

    def test_cleared_boxes_fill_in_order(self):
        model = options_host.pick_model(combine_fields(), {"base": (), "tool": ()})
        model.active = "base"
        self.assertEqual(model.add("K02_cyl.Face1"), "base")
        self.assertEqual(model.add("K01_box.Face6"), "tool")
        self.assertEqual((model.refs("base"), model.refs("tool")), (["K02_cyl"], ["K01_box"]))


class DoneAfterRepick(unittest.TestCase):
    def setUp(self):
        self.selection = [entry("K01_box", "Face6"), entry("K02_cyl", "Face1")]
        gui = fixture.sys.modules['FoamGui']
        self.saved = gui.Selection
        gui.Selection = types.SimpleNamespace(getSelectionEx=lambda *_: list(self.selection),
                                              clearSelection=lambda *_: None, addSelection=lambda *_: None)
        self.applied = []

        self.dock = show_options("Combine", "Combine", combine_fields(), self.applied.append)
        self.widgets = self.dock._foamcad_fields

    def tearDown(self):
        _dispose_existing()
        fixture.sys.modules['FoamGui'].Selection = self.saved
        fixture.app.processEvents()

    def test_done_applies_on_the_repicked_boxes(self):
        self.widgets["base"][0].setText("K02_cyl")
        self.widgets["tool"][0].setText("K01_box")
        self.widgets["operation"][0].setCurrentText("Subtract")
        self.selection[:] = [entry("K01_box", "Face6")]  # the last re-pick stays selected
        self.dock._foamcad_apply()
        self.assertEqual(len(self.applied), 1, self.dock._foamcad_status.text())
        _op, params = commands_direct.combine_request(self.applied[0], "K01_box", "K02_cyl")
        self.assertEqual((params["base"], params["tool"]), ("K02_cyl", "K01_box"))

    def test_a_pick_on_another_body_still_refuses(self):
        self.selection[:] = [entry("K03_cone", "Face2")]
        self.dock._foamcad_apply()
        self.assertEqual(self.applied, [])
        self.assertIn("Still targeting", self.dock._foamcad_status.text())


class HeldByPicks(unittest.TestCase):
    def test_rule(self):
        held = {"K01_box", "K02_cyl"}
        self.assertTrue(options_host.held_by_picks(((DOC, "K01_box", ("Face6",)),), held))
        self.assertFalse(options_host.held_by_picks(((DOC, "K03_cone", ("Face2",)),), held))
        self.assertFalse(options_host.held_by_picks((), held))
        self.assertFalse(options_host.held_by_picks(((DOC, "K01_box", ()),), set()))


if __name__ == '__main__':
    unittest.main()
