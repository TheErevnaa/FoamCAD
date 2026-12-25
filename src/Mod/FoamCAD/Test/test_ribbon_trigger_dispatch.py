"""Regression check for ribbon command dispatch after workbench changes."""

from __future__ import annotations

import ast
import builtins
import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})

if "FoamApp" not in sys.modules:
    foamcad = types.ModuleType("FoamApp")
    foamcad.Console = types.SimpleNamespace(PrintLog=lambda *_: None,
                                             PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = foamcad
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")

with _STUBS:
    from Gui import ribbon  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class RibbonTriggerDispatchTests(unittest.TestCase):
    def test_agent_session_command_exposes_the_ribbon_icon(self):
        source = (MODULE / "Gui" / "commands.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        owner = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                     and node.name == "StartAgentSession")
        resources = next(node for node in owner.body if isinstance(node, ast.FunctionDef)
                         and node.name == "GetResources")
        isolated = ast.Module(body=[ast.ClassDef(
            name="StartAgentSession", bases=[], keywords=[], decorator_list=[],
            body=[ast.Assign(targets=[ast.Name(id="menu_text", ctx=ast.Store())],
                             value=ast.Constant(value="Start Agent Session")),
                  ast.Assign(targets=[ast.Name(id="tool_tip", ctx=ast.Store())],
                             value=ast.Constant(value="Allow a local MCP agent to work on this open document")),
                  resources],
        )], type_ignores=[])
        ast.fix_missing_locations(isolated)
        namespace = {"__package__": "Gui"}
        exec(compile(isolated, str(MODULE / "Gui" / "commands.py"), "exec"), namespace)
        pixmap = namespace["StartAgentSession"]().GetResources()["Pixmap"]
        self.assertTrue(pixmap.startswith(":/") or Path(pixmap).is_file())

    def test_all_draw_styles_trigger_current_qaction_across_workbench_change(self):
        styles = sorted(ribbon._ACTION_ONLY_DRAW_STYLES)
        current = {name: [] for name in styles}
        active = ["FoamCADModel"]

        class Action:
            def __init__(self, name, workbench):
                self.name, self.workbench = name, workbench

            def isEnabled(self):
                return True

            def trigger(self):
                current[self.name].append(self.workbench)

        def resolve(name):
            return object() if name == "Std_DrawStyle" else Action(name, active[0])

        with patch.object(ribbon, "_command_action", side_effect=resolve), \
                patch.object(ribbon.FoamGui, "runCommand", side_effect=AssertionError("style is QAction only"), create=True):
            for workbench in ("FoamCADModel", "PartWorkbench", "FoamCADModel"):
                active[0] = workbench
                for name in styles:
                    self.assertTrue(ribbon._trigger_current_action(name))
        for name in styles:
            self.assertEqual(current[name], ["FoamCADModel", "PartWorkbench", "FoamCADModel"])

    def test_grid_initialization_loads_draft_command_and_snapper(self):
        state = {"registered": False}

        def enabled(name):
            self.assertEqual(name, "Draft_ToggleGrid")
            return state["registered"]

        real_import = builtins.__import__

        def import_draft(name, *args, **kwargs):
            if name == "DraftTools":
                state["registered"] = True
                ribbon.FoamGui.Snapper = object()
                return types.ModuleType("DraftTools")
            return real_import(name, *args, **kwargs)

        # Importing DraftTools is the same initialization path used by Draft's
        # workbench; the next availability query must see its registration.
        with patch.object(ribbon, "_registered_enabled", side_effect=enabled), \
                patch.object(builtins, "__import__", side_effect=import_draft), \
                patch.object(ribbon.FoamGui, "Snapper", None, create=True), \
                patch.object(ribbon.FoamApp, "ActiveDocument", object(), create=True), \
                patch("Gui.commands_drafting.install_draft_helpers"):  # test_draft_helpers_install has its own tests;
            # with the real Draft folder on sys.path it would load Draft against the stand-in FoamGui
            self.assertTrue(ribbon._ensure_grid_command())
        self.assertTrue(state["registered"])

    def test_native_assembly_provider_without_object_uses_view_owner(self):
        resets = []
        assembly = types.SimpleNamespace(
            TypeId="Assembly::AssemblyObject",
            isDerivedFrom=lambda name: name == "Assembly::AssemblyObject",
            ViewObject=types.SimpleNamespace(isInEditMode=lambda: True),
        )
        view = types.SimpleNamespace(getActiveObject=lambda key: assembly if key == "assembly" else None)
        document = types.SimpleNamespace(
            getInEdit=lambda: object(), activeView=lambda: view,
            resetEdit=lambda: resets.append(True),
        )
        with patch.object(ribbon.FoamGui, "activeDocument", lambda: document, create=True), \
                patch.object(ribbon.FoamGui, "Control", types.SimpleNamespace(activeDialog=lambda: None), create=True):
            self.assertTrue(ribbon._finish_assembly_edit_before_design())
        self.assertEqual(resets, [True])

    def test_active_joint_dialog_is_not_finished_by_design(self):
        document = types.SimpleNamespace(getInEdit=lambda: self.fail("must not touch active dialog"))
        with patch.object(ribbon.FoamGui, "activeDocument", lambda: document, create=True), \
                patch.object(ribbon.FoamGui, "Control", types.SimpleNamespace(activeDialog=lambda: object()), create=True):
            self.assertFalse(ribbon._finish_assembly_edit_before_design())

    def test_click_dispatches_through_command_manager(self):
        path = Path(__file__).resolve().parents[1] / "Gui" / "ribbon.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_trigger_current_action"
        )
        calls = [
            node for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_run"
        ]
        stale_trigger_calls = [
            node for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "trigger"
        ]
        self.assertEqual(len(calls), 1)
        self.assertEqual(stale_trigger_calls, [])

    def test_design_transition_inspects_native_edit_owner(self):
        path = Path(__file__).resolve().parents[1] / "Gui" / "ribbon.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_finish_assembly_edit_before_design"
        )
        source = ast.unparse(function)
        self.assertIn("getInEdit", source)
        self.assertIn("Assembly::AssemblyObject", source)
        self.assertIn("resetEdit", source)

    def test_design_transition_resets_native_assembly_edit(self):
        class Editing:
            Object = types.SimpleNamespace(TypeId="Assembly::AssemblyObject")

        document = types.SimpleNamespace(getInEdit=lambda: Editing())
        old_document = getattr(ribbon.FoamGui, "activeDocument", None)
        ribbon.FoamGui.activeDocument = lambda: document
        document.reset_calls = 0
        document.resetEdit = lambda: setattr(document, "reset_calls", document.reset_calls + 1)
        try:
            self.assertTrue(ribbon._finish_assembly_edit_before_design())
        finally:
            if old_document is None:
                del ribbon.FoamGui.activeDocument
            else:
                ribbon.FoamGui.activeDocument = old_document
        self.assertEqual(document.reset_calls, 1)

    def test_non_assembly_edit_uses_normal_dispatch(self):
        document = types.SimpleNamespace(
            getInEdit=lambda: types.SimpleNamespace(
                Object=types.SimpleNamespace(TypeId="Sketcher::SketchObject")
            )
        )
        old_document = getattr(ribbon.FoamGui, "activeDocument", None)
        old_run = ribbon._run
        fallback = []
        ribbon.FoamGui.activeDocument = lambda: document
        ribbon._run = lambda name: fallback.append(name)
        try:
            ribbon._trigger_current_action("FoamCAD_CreateBox")
        finally:
            ribbon._run = old_run
            if old_document is None:
                del ribbon.FoamGui.activeDocument
            else:
                ribbon.FoamGui.activeDocument = old_document
        self.assertEqual(fallback, ["FoamCAD_CreateBox"])

    def test_design_transition_leaves_sketch_edit_untouched(self):
        document = types.SimpleNamespace(
            getInEdit=lambda: types.SimpleNamespace(
                Object=types.SimpleNamespace(TypeId="Sketcher::SketchObject")
            )
        )
        old_document = getattr(ribbon.FoamGui, "activeDocument", None)
        ribbon.FoamGui.activeDocument = lambda: document
        document.resetEdit = lambda: self.fail("sketch edit was reset")
        try:
            self.assertFalse(ribbon._finish_assembly_edit_before_design())
        finally:
            if old_document is None:
                del ribbon.FoamGui.activeDocument
            else:
                ribbon.FoamGui.activeDocument = old_document


class UndoRedoSync(unittest.TestCase):
    """BUG-2874: after an undo the Redo button was still disabled (native timer) and a click on it did nothing."""

    class _Action:
        def __init__(self):
            self.enabled = False

        def setEnabled(self, value):  # noqa: N802 - Qt API
            self.enabled = value

    class _Command:
        def __init__(self, active, actions):
            self.active, self.actions = active, actions

        def isActive(self):  # noqa: N802
            return self.active

        def getAction(self):  # noqa: N802
            return self.actions

    def test_undo_and_redo_follow_the_stack_at_once(self):
        undo, redo = self._Action(), self._Action()
        undo.enabled = True
        done = ribbon.sync_undo_redo([("Std_Undo", self._Command(False, [undo])),
                                      ("Std_Redo", self._Command(True, [redo]))])
        self.assertEqual(done, ["Std_Undo", "Std_Redo"])
        self.assertFalse(undo.enabled)
        self.assertTrue(redo.enabled)

    def test_an_undo_and_a_redo_signal_schedule_the_sync(self):
        calls = []
        trigger = ribbon.RefreshTrigger(lambda: None, lambda delay, fn: calls.append((delay, fn)))
        trigger.slotUndoDocument(None)
        trigger.slotRedoDocument(None)
        self.assertEqual([fn for _d, fn in calls].count(ribbon.sync_undo_redo), 2)

    def test_a_missing_command_is_passed_over(self):
        self.assertEqual(ribbon.sync_undo_redo([("Std_Redo", None)]), [])


if __name__ == "__main__":
    unittest.main()
