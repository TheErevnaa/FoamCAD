# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-06 / A3-11 / A3-14: stock Sketcher tools and the named patterns on the Sketch tab.

A3-06: 3-point circle/arc, diameter, join curves, carbon copy, mirror (Sketcher_Symmetry) and the sketch
clipboard were stock tools no ribbon control reached.
A3-14: Linear/Circular Pattern start the live Move/Rotate tool with Copies raised, beside the modal Array.
A3-11: the auto-constraint switch, kept by the Sketcher in a collapsed task box's menu, is on the ribbon.

The live half (each entry runs its tool in a sketch) is `w2_family_sketch_gui_check.py`'s ribbon walk.

Runs without FoamCAD.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_MODULE = Path(__file__).resolve().parents[1]
_ROOT = _MODULE.parents[2]
sys.path.insert(0, str(_MODULE))

from Gui import icon_map, ribbon_spec  # noqa: E402

WANTED = {
    "Sketcher_Create3PointCircle": "Circle", "Sketcher_Create3PointArc": "Arc",
    "Sketcher_ConstrainDiameter": "Radius", "Sketcher_JoinCurves": "Split",
    "Sketcher_CarbonCopy": "External", "Sketcher_Cut": "Copy", "Sketcher_Paste": "Copy",
    "FoamCAD_SketchLinearPattern": "Move", "FoamCAD_SketchCircularPattern": "Move",
}
TOP = ("Sketcher_Symmetry", "Sketcher_CopyClipboard", "FoamCAD_SketchAutoConstraints")


def _sketch_buttons():
    tab = next(t for t in ribbon_spec.RIBBON_SPEC if t.label == "Sketch")
    for group in tab.groups:
        for button in group.buttons:
            yield group, button, None
            for entry in button.menu:
                yield group, entry, button


class TestTheSketchTabReachesTheStockTools(unittest.TestCase):
    def test_each_new_entry_sits_in_its_menu(self):
        parents = {b.action: (p.label if p else None) for _g, b, p in _sketch_buttons()}
        for action, parent in WANTED.items():
            self.assertEqual(parents.get(action, "missing"), parent, action)
        for action in TOP:
            self.assertIn(action, parents, action)
            self.assertIsNone(parents[action], action)

    def test_each_new_icon_is_a_stock_file(self):
        for _g, button, _p in _sketch_buttons():
            if button.action in WANTED or button.action in TOP:
                path = _ROOT / icon_map.icon_path(button.icon)
                self.assertTrue(path.is_file(), "%s -> %s" % (button.action, path))


def _commands_sketch():
    gui = types.ModuleType("FoamGui")
    gui.runCommand = mock.MagicMock()
    commands = types.ModuleType("Gui.commands")
    commands._FoamCADCommand = type("_FoamCADCommand", (), {})
    with patch_modules({"FoamGui": gui, "FoamApp": mock.MagicMock(), "Gui.commands": commands}):
        sys.modules.pop("Gui.commands_sketch", None)
        commands_sketch = importlib.import_module("Gui.commands_sketch")
        sys.modules.pop("Gui.commands_sketch", None)
    return commands_sketch, gui


class TestThePatternAndSwitchCommands(unittest.TestCase):
    def test_registered(self):
        module, _gui = _commands_sketch()
        for name in ("FoamCAD_SketchLinearPattern", "FoamCAD_SketchCircularPattern", "FoamCAD_SketchAutoConstraints"):
            self.assertIn(name, module.COMMANDS)

    def test_patterns_start_the_live_tool_and_raise_copies(self):
        module, gui = _commands_sketch()
        for name, native, copies in (("FoamCAD_SketchLinearPattern", "Sketcher_Translate", 2),
                                     ("FoamCAD_SketchCircularPattern", "Sketcher_Rotate", 3)):
            native_tasks = types.ModuleType("Gui.native_tasks")
            native_tasks.run_command = run = mock.MagicMock()
            with mock.patch.object(module, "preset_copies") as preset,                     patch_modules({"Gui.native_tasks": native_tasks}):
                module.COMMANDS[name]().Activated()
            run.assert_called_once_with(native)  # through native_tasks (ledger NF-038), not raw runCommand
            preset.assert_called_once_with(copies)

    def test_auto_constraints_flips_the_view_state(self):
        module, _gui = _commands_sketch()
        view = types.SimpleNamespace(Autoconstraints=True)
        self.assertFalse(module.toggle_auto_constraints(view))
        self.assertTrue(module.toggle_auto_constraints(view))
        self.assertTrue(view.Autoconstraints)

    def test_shift_suppresses_auto_constraints_while_drawing(self):
        """A3-11 option (b): one Shift read where SketcherGui seeks auto-constraints; the switch names it."""
        module, _gui = _commands_sketch()
        self.assertIn("Shift", module.SketchAutoConstraints.tool_tip)
        from pathlib import Path  # noqa: PLC0415

        source = (Path(__file__).resolve().parents[3] / "Mod" / "Sketcher" / "Gui" / "DrawSketchHandler.cpp")
        text = source.read_text(encoding="utf-8")
        seek = text[text.index("int DrawSketchHandler::seekAutoConstraint("):]
        seek = seek[:seek.index("\nvoid DrawSketchHandler::createAutoConstraints(")]
        self.assertIn("QGuiApplication::keyboardModifiers() & Qt::ShiftModifier", seek)
        self.assertEqual(text.count("Qt::ShiftModifier"), 1, "one Shift read, in seekAutoConstraint only")


class TestTheToolSettingsDock(unittest.TestCase):
    """A3-13: the stock Sketcher tool settings widget is borrowed into the Options dock, never deleted here."""

    def setUp(self):
        from Gui import sketch_tool_settings  # noqa: PLC0415

        self.module = sketch_tool_settings
        self.source = (_MODULE / "Gui" / "sketch_tool_settings.py").read_text(encoding="utf-8")

    def test_which_child_is_hosted(self):
        should_host = self.module.should_host
        self.assertTrue(should_host(True, True, False))
        self.assertFalse(should_host(False, True, False))  # a layout item, not a widget
        self.assertFalse(should_host(True, False, False))  # the Sketcher hid the box: the tool shows no widget
        self.assertFalse(should_host(True, True, True))  # the widget just given back to its box

    def test_borrowed_and_given_back_never_deleted(self):
        self.assertIn("host_widget(TOOL_ID,", self.source)
        self.assertIn("on_close=_give_back", self.source)
        give_back = self.source[self.source.index("def _give_back"):self.source.index("def _gone")]
        self.assertIn("home.layout().addWidget(widget)", give_back)
        self.assertIn("box.show()", give_back)
        gone = self.source[self.source.index("def _gone"):self.source.index("def host(")]
        self.assertIn('_HOST["generation"] != generation', gone)  # a newer widget keeps the dock
        self.assertIn("release_widget(TOOL_ID)", gone)
        for deleting in ("deleteLater", "delete(", "setParent(None)"):
            self.assertNotIn(deleting, self.source)  # the Sketcher's unique_ptr owns the widget

    def test_value_boxes_are_named_by_their_labels(self):  # BUG-2936
        names = ["label", "parameterOne", "label2", "parameterTwo", "label10", "comboLabel1", "comboBox1",
                 "comboBox3", "checkBoxTS1"]
        self.assertEqual(self.module.buddy_pairs(names), [("label", "parameterOne"), ("label2", "parameterTwo"),
                                                          ("comboLabel1", "comboBox1")])
        self.assertIn("_name_fields(widget, dock)", self.source)

    def test_unused_checkboxes_lose_their_placeholder(self):  # BUG-2936
        self.assertTrue(self.module.is_placeholder("Checkbox 3"))
        self.assertTrue(self.module.is_placeholder("Checkbox 1 toolTip"))
        self.assertTrue(self.module.is_placeholder("Parameter 10"))
        self.assertFalse(self.module.is_placeholder("Construction"))
        self.assertFalse(self.module.is_placeholder(""))

    def test_installed_by_the_ribbon_and_hints_shift(self):
        ribbon = (_MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        self.assertIn("from .sketch_tool_settings import install as install_sketch_tool_settings", ribbon)
        self.assertIn("set_tool_context(TOOL_ID,", self.source)
        self.assertIn("SUPPRESS_HINT", self.source)
        self.assertEqual(self.module.BOX_CLASS, "SketcherGui::TaskSketcherTool")
        header = (_ROOT / "src" / "Mod" / "Sketcher" / "Gui" / "TaskSketcherTool.h").read_text(encoding="utf-8")
        self.assertIn("class TaskSketcherTool", header)
        self.assertIn("std::unique_ptr<QWidget> widget", header)


class TestTheAutoScaleJoinsTheDimension(unittest.TestCase):
    """A3-01 (seen live on build 2): the first dimension's auto-scale opened its own command, so placing and
    typing the value took two undo steps; the centerScale path now joins the open command."""

    def test_the_scale_joins_a_pending_command(self):
        text = (_ROOT / "src" / "Mod" / "Sketcher" / "Gui" / "DrawSketchHandlerScale.h").read_text(encoding="utf-8")
        body = text[text.index("void executeCommands() override"):text.index("std::list<Gui::InputHint> getToolHints()")]
        self.assertIn("const bool joined = isAllGeoIds && Gui::Command::hasPendingCommand();", body)
        self.assertIn("if (!joined) {\n                Gui::Command::openCommand(", body)
        self.assertIn("if (!joined) {\n                Gui::Command::commitCommand();", body)


if __name__ == "__main__":
    unittest.main()
