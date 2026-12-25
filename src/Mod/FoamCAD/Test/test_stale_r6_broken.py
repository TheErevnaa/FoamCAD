# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fix round 6, STALE-TOOLS 11.A rows 6, 13, 14, 15, 49, 51, 53 (plain CPython, FoamCAD faked)."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})

for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)
with _STUBS:
    sys.modules["FoamApp"].ActiveDocument = getattr(sys.modules["FoamApp"], "ActiveDocument", None)

    from Gui import commands as curated  # noqa: E402
    from Gui import commands_direct  # noqa: E402
    from Gui import commands_display as display  # noqa: E402
    from Gui import commands_param, panel, ribbon, ribbon_spec  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class SelectionHintTests(unittest.TestCase):
    """Row 53: a wrong count says what to select, in order, and how many are selected."""

    CASES = (
        (curated.Pocket, "solid", "sketch"),
        (commands_direct.SplitFace, "body to split", "tool body"),
        (commands_direct.SplitBody, "body to split", "tool body"),
        (commands_direct.Imprint, "body", "tool body"),
        (commands_direct.CombineMerge, "base", "tool"),
    )

    def _run(self, command_type, selection):
        errors = []
        gui = types.SimpleNamespace(
            Selection=types.SimpleNamespace(getSelection=lambda *_: list(selection)))
        with patch.object(curated, "FoamGui", gui), \
                patch.object(curated, "user_error", errors.append), \
                patch.object(curated, "_arm_tool", lambda _c: False):
            result = command_type()._selected()
        return result, errors

    def test_one_object_names_the_two_things_to_select(self):
        for command_type, first, second in self.CASES:
            with self.subTest(command=command_type.__name__):
                result, errors = self._run(command_type, [types.SimpleNamespace(Name="A")])
                self.assertIsNone(result)
                self.assertEqual(len(errors), 1)
                text = errors[0]
                self.assertIn(first, text)
                self.assertIn(second, text)
                self.assertIn("1 selected", text)
                self.assertLess(text.index(first), text.index(second))

    def test_command_without_a_hint_keeps_the_count_message(self):
        result, errors = self._run(curated.Mirror, [types.SimpleNamespace(Name="A"),
                                                    types.SimpleNamespace(Name="B")])
        self.assertIsNone(result)
        self.assertIn("select exactly", errors[0])

    def test_right_count_passes(self):
        sel = [types.SimpleNamespace(Name="A"), types.SimpleNamespace(Name="B")]
        result, errors = self._run(curated.Pocket, sel)
        self.assertEqual(result, sel)
        self.assertEqual(errors, [])


class _Obj:
    def __init__(self, name):
        self.Name = self.Label = name


class _Env:
    """Fake FoamApp/FoamGui for the display commands, with a message log."""

    def __init__(self, *selected, everything=(), has_doc=True, params=None):
        self.selected = list(selected)
        self.everything = list(everything)
        self.ran = []
        self.messages, self.warnings = [], []
        self.params = params or {}
        env = self
        doc = types.SimpleNamespace(Name="Doc", Objects=self.everything)
        self.app = types.SimpleNamespace(
            ActiveDocument=doc if has_doc else None,
            ParamGet=lambda _path: types.SimpleNamespace(
                GetString=lambda key, default="": env.params.get(key, default),
                GetBool=lambda key, default=False: env.params.get(key, default)))
        selection = types.SimpleNamespace(
            getSelectionEx=lambda *_: [types.SimpleNamespace(Object=o) for o in env.selected],
            getSelection=lambda *_: list(env.selected),
            hasSelection=lambda *_: bool(env.selected))
        self.in_edit = None
        gui_doc = types.SimpleNamespace(getInEdit=lambda: env.in_edit)
        self.gui = types.SimpleNamespace(Selection=selection, runCommand=self._run,
                                         activeDocument=lambda: gui_doc if has_doc else None,
                                         # M7 D-B088-5: Dependency Graph looks for its open tab (no MDI area here)
                                         getMainWindow=lambda: types.SimpleNamespace(findChild=lambda *_: None))

    def _run(self, name, item=0):
        self.ran.append((name, item))
        if name == "Std_SelectAll":
            self.selected[:] = self.everything

    def __enter__(self):
        self._patches = [patch.object(display, "FoamApp", self.app),
                         patch.object(display, "FoamGui", self.gui),
                         patch.object(display, "user_message", self.messages.append),
                         patch.object(display, "user_warning", self.warnings.append),
                         # M7 D-B068-2/-3: a toggle that turned nothing on releases its ribbon button (Qt), and the
                         # overlay reads the GUI document's Modified flag through the module view_tools imports
                         patch.object(display, "_show_unpressed", lambda _name: None),
                         patch.object(sys.modules["FoamGui"], "getDocument", lambda _name: None, create=True)]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


def _spec_actions():
    return {b.action: b for tab in ribbon_spec.RIBBON_SPEC for g in tab.groups for b in g.buttons}


class CopySelectAllTests(unittest.TestCase):
    """Row 6: Copy and Select All say what they did."""

    def test_copy_reports_the_count(self):
        with _Env(_Obj("A"), _Obj("B")) as env:
            display.Copy().Activated()
        self.assertEqual(env.ran, [("Std_Copy", 0)])
        self.assertTrue(any("Copied 2 object(s)" in m for m in env.messages), env.messages)

    def test_copy_with_nothing_selected_warns_and_does_not_copy(self):
        with _Env() as env:
            display.Copy().Activated()
        self.assertEqual(env.ran, [])
        self.assertTrue(any("select what to copy first" in m for m in env.warnings), env.warnings)

    def test_select_all_reports_the_count(self):
        objs = [_Obj("A"), _Obj("B"), _Obj("C")]
        dropped = []
        with _Env(everything=objs) as env,                 patch("Gui.selection_tools.drop_datums_from_selection", lambda: dropped.append("datums")), \
                patch("Gui.selection_tools.drop_unmodelled_from_selection", lambda: dropped.append("scene")):
            display.SelectAll().Activated()
        self.assertEqual(env.ran, [("Std_SelectAll", 0)])
        self.assertTrue(any("Selected 3 object(s)" in m for m in env.messages), env.messages)
        self.assertEqual(dropped, ["datums", "scene"])  # BUG-2892, BUG-5039: they leave the select-all

    def test_select_all_in_sketch_edit_keeps_the_sketcher_selection(self):
        dropped = []
        with _Env(everything=[_Obj("A")]) as env,                 patch("Gui.selection_tools.drop_datums_from_selection", lambda: dropped.append("datums")), \
                patch("Gui.selection_tools.drop_unmodelled_from_selection", lambda: dropped.append("scene")):
            env.in_edit = object()
            display.SelectAll().Activated()
        self.assertEqual(env.ran, [("Std_SelectAll", 0)])
        self.assertEqual(dropped, [])

    def test_registered_and_ribbon_uses_them(self):
        self.assertIs(display.COMMANDS["FoamCAD_Copy"], display.Copy)
        self.assertIs(display.COMMANDS["FoamCAD_SelectAll"], display.SelectAll)
        actions = _spec_actions()
        self.assertIn("FoamCAD_Copy", actions)
        self.assertIn("FoamCAD_SelectAll", actions)
        self.assertNotIn("Std_Copy", actions)
        self.assertNotIn("Std_SelectAll", actions)


class DependencyGraphTests(unittest.TestCase):
    """Row 14: no Graphviz means a disabled button and a message, not a blank view."""

    def setUp(self):
        display._graphviz_cache.clear()

    def test_missing_dot_blocks_the_stock_command_with_a_message(self):
        with _Env() as env, patch.object(display.shutil, "which", return_value=None):
            command = display.DependencyGraph()
            command.Activated()
            self.assertFalse(command.IsActive())
            self.assertIn("Graphviz", command.unavailable_reason())
        self.assertEqual(env.ran, [])
        self.assertTrue(any("Graphviz 'dot' was not found" in m for m in env.warnings), env.warnings)

    def test_present_dot_runs_the_stock_command_once(self):
        with _Env() as env, patch.object(display.shutil, "which", return_value="C:/gv/dot.exe"):
            command = display.DependencyGraph()
            self.assertTrue(command.IsActive())
            command.Activated()
        self.assertEqual(env.ran, [("Std_DependencyGraph", 0)])
        self.assertEqual(env.warnings, [])

    def test_the_preference_directory_counts(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            for name in ("dot.exe", "dot"):
                (Path(folder) / name).write_bytes(b"")
            with _Env(params={"Graphviz": folder}), \
                    patch.object(display.shutil, "which", return_value=None):
                self.assertTrue(display.graphviz_available())

    def test_the_answer_is_cached_for_the_refresh_timer(self):
        with _Env(), patch.object(display.shutil, "which", return_value=None) as which:
            for _ in range(5):
                display.graphviz_available()
        self.assertEqual(which.call_count, 1)

    def test_a_stale_answer_is_rechecked_off_the_calling_thread(self):
        """BUG-850/392: the PATH search (1-7 s with slow PATH folders) never runs again on the GUI thread."""
        import threading
        threads = []

        def which(_name):
            threads.append(threading.current_thread())
            return "C:/gv/dot.exe"

        with _Env(), patch.object(display.shutil, "which", side_effect=which):
            self.assertTrue(display.graphviz_available())  # first answer: looked up here
            display._graphviz_cache[""] = (0.0, False)  # stale and different
            self.assertFalse(display.graphviz_available())  # the cached answer comes back at once
            for worker in [t for t in threading.enumerate() if t.name == "foamcad-graphviz-check"]:
                worker.join(5)
            self.assertTrue(display.graphviz_available())  # the worker refreshed it
        self.assertEqual(threads[0], threading.main_thread())
        self.assertEqual(len(threads), 2)
        self.assertNotEqual(threads[1], threading.main_thread())

    def test_no_document_is_not_active(self):
        with _Env(has_doc=False), patch.object(display.shutil, "which", return_value="x"):
            self.assertFalse(display.DependencyGraph().IsActive())

    def test_ribbon_uses_the_wrapper_and_shows_its_reason(self):
        self.assertIn("FoamCAD_DependencyGraph", _spec_actions())
        self.assertNotIn("Std_DependencyGraph", _spec_actions())
        with _Env(), patch.object(display.shutil, "which", return_value=None):
            self.assertIn("Graphviz", ribbon._unavailable_reason("FoamCAD_DependencyGraph"))


def _boxable(name, on=False):
    obj = _Obj(name)
    obj.ViewObject = types.SimpleNamespace(PropertiesList=["BoundingBox"], BoundingBox=on)
    return obj


class BoundingBoxTests(unittest.TestCase):
    """Row 13: a real toggle. BUG-3471: it sets ViewObject.BoundingBox of the selection, as MCP view_overlay does
    (the selection-box preference Std_SelBoundingBox is only switched off if it was left on)."""

    def _env(self, *selected, everything=None, params=None):
        env = _Env(*selected, everything=list(everything if everything is not None else selected),
                   params=params or {"ShowSelectionBoundingBox": False})
        env.app.ActiveDocument.getObject = lambda n: next((o for o in env.everything if o.Name == n), None)
        return env

    def test_first_click_switches_it_on(self):
        box = _boxable("Box")
        with self._env(box) as env:
            command = display.BoundingBox()
            self.assertFalse(command.is_checked())
            command.Activated()
            self.assertTrue(command.is_checked())
        self.assertIs(box.ViewObject.BoundingBox, True)
        self.assertEqual(env.ran, [])
        self.assertTrue(any("on" in m for m in env.messages), env.messages)

    def test_second_click_switches_it_off(self):
        box, other = _boxable("Box", on=True), _boxable("Other", on=True)
        with self._env(box, everything=[box, other], params={"ShowSelectionBoundingBox": True}) as env:
            command = display.BoundingBox()
            self.assertTrue(command.is_checked())
            command.Activated()
        self.assertEqual((box.ViewObject.BoundingBox, other.ViewObject.BoundingBox), (False, False))
        self.assertEqual(env.ran, [("Std_SelBoundingBox", 0)])

    def test_on_with_nothing_selected_says_what_to_do(self):
        with self._env(everything=[_boxable("Box")]) as env:
            display.BoundingBox().Activated()
        self.assertTrue(any("select an object to see its box" in m for m in env.messages),
                        env.messages)

    def test_ribbon_asks_the_command_for_its_state(self):
        self.assertIn("FoamCAD_BoundingBox", _spec_actions())
        with self._env(everything=[_boxable("Box", on=True)]):
            self.assertTrue(ribbon._command_checked("FoamCAD_BoundingBox"))
        self.assertIsNone(ribbon._command_checked("Std_Save"))
        self.assertIn("box around each selected object", display.BoundingBox.tool_tip)


class ReportViewTests(unittest.TestCase):
    """Row 15: the Report tab, or the stock Report dock when the tab is missing."""

    class _Dock:
        def __init__(self):
            self.shown = self.raised = 0

        def show(self):
            self.shown += 1

        def raise_(self):
            self.raised += 1

    def test_missing_tab_falls_back_to_the_stock_dock(self):
        regions, stock, warnings = self._Dock(), self._Dock(), []
        with patch.object(panel, "show_named_regions_panel", return_value=regions), \
                patch.object(ribbon, "find_dock", return_value=stock), \
                patch.object(panel, "user_warning", warnings.append):
            result = panel.show_report_tab()
        self.assertIs(result, stock)
        self.assertEqual((stock.shown, stock.raised), (1, 1))
        self.assertTrue(warnings, "the fallback must be said out loud")

    def test_missing_tab_and_dock_warns(self):
        warnings = []
        with patch.object(panel, "show_named_regions_panel", return_value=self._Dock()), \
                patch.object(ribbon, "find_dock", return_value=None), \
                patch.object(panel, "user_warning", warnings.append):
            self.assertIsNone(panel.show_report_tab())
        self.assertTrue(warnings)

    def test_f1_text_names_the_named_regions_panel(self):
        """PLAN-034 D16 a: the hover tip is the purpose line and points to F1; the F1 box keeps the text that
        says where the Report is."""
        from Gui import command_help

        tip = ribbon._rich_tip("ui:report-view", "Report View")
        self.assertIn("Report", tip)
        self.assertIn("F1", tip)
        entry = command_help.help_for("ui:report-view", command_help.own_text("ui:report-view"))
        self.assertIsNotNone(entry, "Report View is on the ribbon, so F1 over it opens its help")
        self.assertIn("Report tab in the Named Regions panel", command_help.format_text(entry))


class WorkflowButtonTests(unittest.TestCase):
    """Row 51, revised by A2-31 (PLAN-021 3E): the face is the Feature Browser (the feature history a
    history-CAD user expects); Model Workflow is the arrow's first entry; the tooltip says what the arrow holds."""

    def test_label_matches_the_command_and_tooltip_describes_the_arrow(self):
        button = _spec_actions()["FoamCAD_FeatureBrowser"]
        self.assertEqual(button.label, curated.FeatureBrowser.menu_text)
        self.assertEqual(button.label, "Feature Browser")
        self.assertEqual(button.menu[0].action, "FoamCAD_WorkflowHistory")
        self.assertEqual(button.menu[0].label, curated.WorkflowHistory.menu_text)
        for word in ("Model Workflow", "Edit Stack", "Suppress", "arrow"):
            self.assertIn(word, curated.FeatureBrowser.tool_tip)
        self.assertNotIn("FoamCAD_WorkflowHistory", _spec_actions())


class ParameterStateTests(unittest.TestCase):
    """Row 49: Generate Variant and Set Parameter need a registered parameter."""

    def setUp(self):
        class Registry:
            def __contains__(self, _id):
                return True

            def get(self, _id):
                return types.SimpleNamespace(is_available_in_gui=True, is_certified=True)

        self.registry = Registry()

    def _patched(self, count, doc=True):
        app = sys.modules["FoamApp"]
        return (patch.object(app, "ActiveDocument", object() if doc else None, create=True),
                patch.object(app, "__foamcad_capabilities__", self.registry, create=True),
                patch.object(commands_param, "registered_parameter_count", lambda poll=False: count))

    def test_disabled_without_parameters_enabled_with(self):
        for command_type in (commands_param.Regenerate, commands_param.SetParameter):
            for count, expected in ((0, False), (2, True)):
                with self.subTest(command=command_type.__name__, count=count):
                    a, b, c = self._patched(count)
                    with a, b, c:
                        self.assertEqual(command_type().IsActive(), expected)

    def test_reason_points_at_register(self):
        a, b, c = self._patched(0)
        with a, b, c:
            for name in ("FoamCAD_ParamRegenerate", "FoamCAD_ParamSet"):
                self.assertIn("Register a parameter first", ribbon._unavailable_reason(name))
        a, b, c = self._patched(0, doc=False)
        with a, b, c:
            self.assertIn("open a document", ribbon._unavailable_reason("FoamCAD_ParamSet"))

    def test_reached_anyway_warns_and_does_not_open_the_dock(self):
        warnings, opened = [], []
        a, b, c = self._patched(0)
        with a, b, c, patch.object(commands_param, "user_warning", warnings.append), \
                patch("Gui.panel_param.entry_points",
                      lambda: {"regenerate": lambda: opened.append(1),
                               "set_value": lambda: opened.append(2)}):
            commands_param.Regenerate().Activated()
            commands_param.SetParameter().Activated()
        self.assertEqual(opened, [])
        self.assertEqual(len(warnings), 2)
        self.assertTrue(all("Register a parameter first" in w for w in warnings))

    def test_with_parameters_it_still_opens_the_panel(self):
        opened = []
        a, b, c = self._patched(1)
        with a, b, c, patch("Gui.panel_param.entry_points",
                            lambda: {"regenerate": lambda: opened.append(1)}):
            commands_param.Regenerate().Activated()
        self.assertEqual(opened, [1])


if __name__ == "__main__":
    unittest.main()
