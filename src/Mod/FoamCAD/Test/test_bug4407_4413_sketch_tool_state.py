# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4407 (R18 reopen) and BUG-4413, plain CPython.

BUG-4407: in a clean saved document, arming the sketcher's Dimension tool and pressing Esc with nothing placed marked
the document modified (tab '*'); Esc with no tool armed stayed clean. `DrawSketchHandlerDimension::deactivated`
aborted the tool's empty transaction and then always ran `Obj->solve()`, which writes FullyConstrained (and Geometry),
and every such write sets the GUI document's modified mark. The solve now runs only when something was recorded
(a pending change) or an in-place value box still owns the transaction. C++: checked here at the source; the lead
replays it on a build.

BUG-4413: ui_state active_tool.armed was null with Dimension armed in a sketch (only FoamCAD's own toolmode was
read). `SketcherGui.activeTool()` (C++) names the sketch's active handler; ui_state reports it.
"""
import os
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

try:
    from _module_stubs import patch_modules
except ImportError:  # run as the Test package
    from Test._module_stubs import patch_modules
_SKETCHER = _MODULE.parent / "Sketcher" / "Gui"


def _source(name):
    return (_SKETCHER / name).read_text(encoding="utf-8")


def _body(source, signature, start=0):
    """The brace-balanced body after the first *signature* at or after *start*."""
    at = source.index(signature, start)
    open_at = source.index("{", at)
    depth = 0
    for index in range(open_at, len(source)):
        depth += {"{": 1, "}": -1}.get(source[index], 0)
        if depth == 0:
            return source[open_at:index + 1]
    raise AssertionError(f"unbalanced body after {signature!r}")


@unittest.skipUnless(_SKETCHER.is_dir(), "the Sketcher sources are not beside FoamCAD")
class DimensionEscSourceTests(unittest.TestCase):
    def test_bug4407_esc_of_an_empty_dimension_tool_does_not_solve(self):
        source = _source("CommandConstraints.cpp")
        handler = source.index("class DrawSketchHandlerDimension")
        body = _body(source, "void deactivated() override", handler)
        self.assertIn("hasPendingTransaction()", body)
        # the solve is conditional on something recorded (or the in-place box owning the transaction)
        self.assertRegex(body, r"if \(changed\)\s*\{\s*Obj->solve\(\);")
        self.assertIsNone(re.search(r"\n\s*Obj->solve\(\);\s*\n\s*sketchgui->draw", body.replace(
            "if (changed) {", "")), "an unconditional solve is still there")
        changed = re.search(r"const bool changed = ([^;]+);", body)
        self.assertIsNotNone(changed)
        self.assertIn("keepTransactionOnExit", changed.group(1))
        # measured before the abort drops the pending change
        self.assertLess(body.index("const bool changed"), body.index("abortCommand()"))


@unittest.skipUnless(_SKETCHER.is_dir(), "the Sketcher sources are not beside FoamCAD")
class ActiveToolSourceTests(unittest.TestCase):
    def test_bug4413_sketchergui_names_the_active_handler(self):
        module = _source("AppSketcherGui.cpp")
        self.assertIn('"activeTool"', module)
        self.assertIn("toolManager.getToolName()", _body(module, "Py::Object activeTool("))
        self.assertIn("std::string getToolName() const;", _source("ViewProviderSketch.h"))
        self.assertIn("sketchHandler->getToolName()", _source("ViewProviderSketch.cpp"))
        source = _source("CommandConstraints.cpp")
        dimension = source[source.index("class DrawSketchHandlerDimension"):]
        self.assertIn('return "DSH_Dimension";', _body(dimension, "std::string getToolName() const override"))
        constraint = source[source.index("class DrawSketchHandlerGenConstraint"):]
        self.assertIn("cmd->getName()", _body(constraint, "std::string getToolName() const override"))


class SketchToolStateTests(unittest.TestCase):
    def state(self, active, editing=object()):
        from Gui.input_tools import sketch_tool

        sketcher = types.ModuleType("SketcherGui")
        if active is not None:
            sketcher.activeTool = lambda: active
        with patch_modules({"SketcherGui": sketcher}):
            return sketch_tool(editing)

    def test_bug4413_dimension_armed_in_a_sketch_is_reported(self):
        self.assertEqual(self.state("DSH_Dimension"),
                         {"tool_id": "DSH_Dimension", "command": "Sketcher_Dimension", "operation": None})

    def test_a_constraint_tool_and_a_drawing_tool(self):
        self.assertEqual(self.state("DSH_Sketcher_ConstrainDistance")["command"], "Sketcher_ConstrainDistance")
        self.assertEqual(self.state("DSH_Line"), {"tool_id": "DSH_Line", "command": None, "operation": None})

    def test_nothing_armed_outside_an_edit_or_on_an_older_build(self):
        self.assertIsNone(self.state(""))
        self.assertIsNone(self.state("DSH_Dimension", editing=None))
        self.assertIsNone(self.state(None))     # SketcherGui without activeTool


class EditingStateTests(unittest.TestCase):
    """BUG-5103: ui_state said "editing": None while an assembly was active (its view provider has no .Object)."""

    def editing(self, in_edit, *assemblies):
        import Gui

        document = types.SimpleNamespace(Name="Doc", findObjects=lambda kind: list(assemblies))
        gui = types.ModuleType("FoamGui")
        gui.getDocument = lambda name: types.SimpleNamespace(getInEdit=lambda: in_edit)
        gui.Control = types.SimpleNamespace(activeDialog=lambda: False)
        toolmode = types.ModuleType("Gui.toolmode")
        toolmode.armed = lambda: None
        options_host = types.ModuleType("Gui.options_host")
        options_host._find = lambda: None
        panel = types.ModuleType("Gui.panel")
        panel.open_tool_dock = lambda: None
        with patch_modules({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": gui, "Gui.toolmode": toolmode,
                            "Gui.options_host": options_host, "Gui.panel": panel}), \
                mock.patch.object(Gui, "toolmode", toolmode, create=True):
            from Gui.input_tools import _tool_state

            return _tool_state(document)["editing"]

    @staticmethod
    def assembly(name, in_edit):
        return types.SimpleNamespace(Name=name, ViewObject=types.SimpleNamespace(isInEditMode=lambda: in_edit))

    def test_bug5103_the_active_assembly_is_named(self):
        self.assertEqual(self.editing(object(), self.assembly("Idle", False), self.assembly("Active", True)), "Active")

    def test_a_sketch_in_edit_and_nothing_in_edit(self):
        sketch = types.SimpleNamespace(Object=types.SimpleNamespace(Name="Sketch"))
        self.assertEqual(self.editing(sketch, self.assembly("Idle", False)), "Sketch")
        self.assertIsNone(self.editing(None, self.assembly("Idle", False)))


if __name__ == "__main__":
    unittest.main()
