# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fix round 5 ribbon bugs: BUG-358 icon, 359 labels, 360 hints, 361 refresh."""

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

if "FoamApp" not in sys.modules:
    foamcad = types.ModuleType("FoamApp")
    foamcad.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = foamcad
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")

with _STUBS:
    from Gui import ribbon, ribbon_spec  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Icons:
    """FoamGui's icon cache: addIcon refuses a name that is already there."""

    def __init__(self):
        self.added = {}

    def isIconCached(self, name):
        return name in self.added

    def addIcon(self, name, content, fmt="XPM"):
        self.added[name] = (bytes(content), fmt)

    def addPreferencePage(self, *_args):
        pass


class PreferencesIconTests(unittest.TestCase):
    """BUG-358: the Preferences dialog looks up 'preferences-<group>'."""

    def test_foamcad_group_icon_is_registered_from_a_stock_svg(self):
        from Gui import preferences_page

        gui = _Icons()
        with patch.object(preferences_page, "FoamGui", gui):
            preferences_page.install()
            preferences_page.install()  # idempotent: a second call must not raise
        self.assertIn("preferences-foamcad", gui.added)
        content, fmt = gui.added["preferences-foamcad"]
        self.assertEqual(fmt, "SVG")
        self.assertIn(b"<svg", content)


class _MenuAction:
    def __init__(self, name, label, enabled=True):
        self._foamcad_action_name = name
        self._foamcad_spec = ribbon_spec.B(label, name, "options", status="native")
        self._foamcad_action = None
        self.enabled = enabled
        self.tip = ""

    def isEnabled(self):
        return self.enabled

    def setEnabled(self, enabled):
        self.enabled = bool(enabled)

    def toolTip(self):
        return self.tip

    def setToolTip(self, tip):
        self.tip = tip


class _Native:
    def __init__(self, enabled, tip="Own text"):
        self._enabled, self._tip = enabled, tip

    def isEnabled(self):
        return self._enabled

    def toolTip(self):
        return self._tip

    def statusTip(self):
        return ""


class DisabledMenuEntryHintTests(unittest.TestCase):
    """BUG-360: a disabled dropdown entry says what enables it."""

    def setUp(self):
        saved = dict(ribbon._PURPOSE_TIPS)
        ribbon._PURPOSE_TIPS.clear()  # the tips other tests built
        self.addCleanup(lambda: (ribbon._PURPOSE_TIPS.clear(), ribbon._PURPOSE_TIPS.update(saved)))

    def _sync(self, action, native=None, registered=False):
        with patch.object(ribbon, "_command_action", return_value=native), \
                patch.object(ribbon, "_registered_enabled", return_value=registered), \
                patch.object(ribbon, "_has_active_document", return_value=True), \
                patch.object(ribbon, "_rich_tip", side_effect=lambda n, l: l):
            ribbon._sync_menu_action(action, {})

    def test_timer_sync_gives_a_disabled_native_entry_a_reason(self):
        action = _MenuAction("Sketcher_CreateEllipseByCenter", "Ellipse", enabled=True)
        self._sync(action, native=_Native(False))
        self.assertFalse(action.enabled)
        # PLAN-034 D16 a: an entry with a written purpose is named by its tip (here the stubbed one), not by the
        # native action's long text; the reason follows it
        self.assertTrue(action.tip.startswith("Ellipse"), action.tip)
        self.assertNotIn("Own text", action.tip)
        self.assertIn("enter sketch edit first", action.tip)  # R6: the prefix table's reason

    def test_timer_sync_gives_an_unregistered_entry_a_reason(self):
        action = _MenuAction("Spreadsheet_SetAlias", "Set Alias", enabled=True)
        self._sync(action, native=None, registered=False)
        self.assertFalse(action.enabled)
        self.assertIn("open a spreadsheet", action.tip)  # R6: the prefix table's reason

    def test_enabled_entry_loses_the_reason(self):
        action = _MenuAction("Sketcher_CreateEllipseByCenter", "Ellipse", enabled=False)
        action.tip = "Ellipse: not available"
        self._sync(action, native=_Native(True))
        self.assertTrue(action.enabled)
        self.assertEqual(action.tip, "Ellipse")  # D16 a: the purpose tip (stubbed), with no reason left

    def test_menu_tooltips_are_switched_on(self):
        calls = []

        class Menu:
            def setToolTipsVisible(self, flag):
                calls.append(flag)

        ribbon._show_menu_tooltips(Menu())
        self.assertEqual(calls, [True])


class _Scheduler:
    def __init__(self):
        self.pending = []

    def __call__(self, delay_ms, fn):
        self.pending.append((delay_ms, fn))

    def run_all(self):
        ran = 0
        while self.pending:
            _delay, fn = self.pending.pop(0)
            fn()
            ran += 1
        return ran


class RefreshOnSignalTests(unittest.TestCase):
    """BUG-361: document/selection signals refresh the ribbon at once."""

    def test_document_events_schedule_an_immediate_refresh_then_settle_passes(self):
        sched, refreshed = _Scheduler(), []
        trigger = ribbon.RefreshTrigger(lambda: refreshed.append(1), sched)
        trigger.slotCreatedDocument(object())
        self.assertEqual(sched.pending[0][0], 0)  # first pass is not on the 350 ms timer
        sched.run_all()
        self.assertGreaterEqual(len(refreshed), 2)  # + settle pass(es) for lazily updated actions

    def test_events_in_a_burst_coalesce(self):
        sched, refreshed = _Scheduler(), []
        trigger = ribbon.RefreshTrigger(lambda: refreshed.append(1), sched)
        for name in ("slotCreatedDocument", "slotActivateDocument"):
            getattr(trigger, name)(object())
        trigger.addSelection("Doc", "Box", "Face1", (0, 0, 0))
        trigger.clearSelection("Doc")
        scheduled = len(sched.pending)
        sched.run_all()
        self.assertEqual(scheduled, 1)  # one pending first pass, however many signals
        self.assertEqual(len(refreshed), len(ribbon.RefreshTrigger.SETTLE_MS) + 1)

    def test_every_signal_the_bug_names_is_handled(self):
        for name in ("slotCreatedDocument", "slotActivateDocument", "slotDeletedDocument",
                     "addSelection", "removeSelection", "setSelection", "clearSelection"):
            self.assertTrue(callable(getattr(ribbon.RefreshTrigger, name, None)), name)

    def test_a_failing_refresh_does_not_stop_later_passes(self):
        sched, refreshed = _Scheduler(), []

        def refresh():
            refreshed.append(1)
            if len(refreshed) == 1:
                raise RuntimeError("widget gone")

        trigger = ribbon.RefreshTrigger(refresh, sched)
        console = types.SimpleNamespace(PrintLog=lambda *_a: None)  # other tests stub FoamCAD without it
        with patch.object(ribbon, "FoamApp", types.SimpleNamespace(Console=console)):
            trigger.slotCreatedDocument(object())
            sched.run_all()
        self.assertEqual(len(refreshed), len(ribbon.RefreshTrigger.SETTLE_MS) + 1)


class RefreshAfterCommandTests(unittest.TestCase):
    """BUG-383: a facade command refreshes the ribbon, not only selection/document signals."""

    def test_after_command_retests_native_actions_and_requests_a_refresh(self):
        sched, refreshed, updates = _Scheduler(), [], []
        trigger = ribbon.RefreshTrigger(lambda: refreshed.append(1), sched)
        gui = types.SimpleNamespace(Command=types.SimpleNamespace(update=lambda: updates.append(1)))
        with patch.object(ribbon, "FoamGui", gui), \
                patch.object(ribbon, "_REFRESH_TRIGGER", [trigger]):
            ribbon.after_command()
        self.assertEqual(updates, [1])  # FoamCAD re-tests every command's IsActive
        sched.run_all()
        self.assertEqual(len(refreshed), len(ribbon.RefreshTrigger.SETTLE_MS) + 1)

    def test_after_command_before_the_ribbon_is_built_is_harmless(self):
        gui = types.SimpleNamespace(Command=types.SimpleNamespace(update=lambda: None))
        with patch.object(ribbon, "FoamGui", gui), \
                patch.object(ribbon, "_REFRESH_TRIGGER", [None]):
            ribbon.after_command()

    def test_report_runs_after_every_command(self):
        source = (MODULE / "Gui" / "commands.py").read_text(encoding="utf-8")
        body = source.split("def _report(result)", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("after_command()", body)  # the sync and offloaded paths both end in _report


class SpecCleanupTests(unittest.TestCase):
    """BUG-359 and the STALE-TOOLS spec cleanups."""

    def actions(self):
        return {b.action: b for _t, _g, b in ribbon_spec.iter_buttons()}

    def test_publish_button_says_what_it_does(self):
        buttons = self.actions()
        self.assertEqual(buttons["FoamCAD_PublishPackage"].label, "Validate & Export Package...")
        # Only the real hand-over button (spec F8, 2026-12-06) may name FoamMesh.
        self.assertNotIn("FoamMesh", " ".join(b.label for a, b in buttons.items()
                                              if a != "FoamCAD_PublishToFoamMesh"))

    def test_package_export_appears_once(self):
        count = sum(1 for _t, _g, b in ribbon_spec.iter_buttons()
                    if b.action == "FoamCAD_PublishPackage")
        self.assertEqual(count, 1)

    def test_ingest_and_handoff_are_gone(self):
        actions = self.actions()
        self.assertNotIn("FoamCAD_PublishFoamMesh", actions)
        self.assertNotIn("FoamCAD_IngestMapping", actions)
        self.assertNotIn("FoamCAD_GenerateHandoff", actions)
        self.assertNotIn("FoamCAD_QueryDownstreamUsage", actions)

    def test_dead_native_buttons_are_hidden(self):
        actions = self.actions()
        gone = [name for name in actions
                if name.startswith(("Assembly_CreateJoint", "Mesh_"))]
        gone += [n for n in ("Assembly_SolveAssembly", "Assembly_ToggleGrounded",
                             "Assembly_CreateAssembly", "Assembly_Insert", "Assembly_CreateView",
                             "Std_TreeViewActions") if n in actions]
        self.assertEqual(gone, [])
        # PLAN-035 A1: Activate left the ribbon for the tree "Assembly actions" menu (not hidden: moved).
        self.assertNotIn("Assembly_ActivateAssembly", actions)
        from Gui import assembly_tree
        self.assertIn("Assembly_ActivateAssembly", [name for _label, name in assembly_tree.ASSEMBLY_ACTIONS])

    def test_duplicates_are_removed(self):
        actions = self.actions()
        for name in ("ui:validate-geometry", "ui:validate-domain", "ui:validate-naming",
                     "ui:validate-interfaces", "ui:validate-units", "Std_ToggleVisibility",
                     "Std_SetAppearance", "Std_Measure", "ui:sketch-mode", "Std_Export"):
            self.assertNotIn(name, actions)
        self.assertIn("FoamCAD_Measure", actions)
        self.assertIn("FoamCAD_Export", actions)

    def test_assembly_tab_has_one_bom_and_one_move(self):  # PLAN-021 A5-12 / A5-15
        tab = ribbon_spec.TAB_BY_LABEL["Assembly"]
        on_tab = [b for _t, _g, b in ribbon_spec.iter_buttons() if _t is tab]
        self.assertNotIn("Assembly_CreateBom", [b.action for b in on_tab])
        self.assertEqual([b.label for b in on_tab if "Bill of Materials" in b.label or "BOM" in b.label],
                         ["Bill of Materials…", "Export STEP / BOM…"])
        move = next(b for b in on_tab if b.action == "FoamCAD_DirectMoveComponent")
        self.assertEqual(move.label, "Move")
        self.assertEqual([m.action for m in move.menu],  # PLAN-035 A1: Move to assembly joined Position
                         ["FoamCAD_AssemblyPlace", "FoamCAD_AssemblyDrag", "FoamCAD_AssemblyReparent"])
        self.assertEqual([b.action for b in on_tab].count("FoamCAD_AssemblyDrag"), 1)
        self.assertIn("mouse", ribbon.UI_TOOLTIPS["Assembly_ActivateAssembly"])

    def test_name_volume_option_is_not_called_publish_to_foammesh(self):
        self.assertNotIn("Publish to FoamMesh", ribbon_spec.TOOL_SCHEMAS["Name Volume"])


if __name__ == "__main__":
    unittest.main()
