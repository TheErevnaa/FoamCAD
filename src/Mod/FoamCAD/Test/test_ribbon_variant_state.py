# SPDX-License-Identifier: LGPL-2.1-or-later
"""Focused checks for split-button variant state and routing."""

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
    foamcad.Console = types.SimpleNamespace(
        PrintLog=lambda *_: None,
        PrintWarning=lambda *_: None,
    )
    _STUBS.stubs["FoamApp"] = foamcad
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")

with _STUBS:
    from Gui import ribbon  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _MenuAction:
    def __init__(self, name="Native_Command", *, status="native"):
        self._foamcad_action_name = name
        self._foamcad_spec = types.SimpleNamespace(
            action=name,
            label="Variant",
            facade="CAD.VARIANT",
            status=status,
        )
        self._foamcad_action = None
        self.enabled = True
        self.tooltip = ""
        self.status_tip = ""

    def setStatusTip(self, tip):
        self.status_tip = tip

    def setEnabled(self, enabled):
        self.enabled = bool(enabled)

    def setToolTip(self, tooltip):
        self.tooltip = tooltip

    def toolTip(self):
        return self.tooltip


class _Menu:
    def __init__(self, *actions):
        self._actions = list(actions)

    def actions(self):
        return list(self._actions)


class _NativeAction:
    def __init__(self, enabled, tooltip="Native tooltip"):
        self.enabled = enabled
        self.tooltip = tooltip

    def isEnabled(self):
        return self.enabled

    def toolTip(self):
        return self.tooltip

    def statusTip(self):
        return ""


class _DeletedAction:
    def isEnabled(self):
        raise RuntimeError("wrapped C/C++ object has been deleted")


class RibbonVariantStateTests(unittest.TestCase):
    def test_disabled_native_variant_is_disabled_when_menu_refreshes(self):
        item = _MenuAction()
        native = _NativeAction(False)
        with patch.object(ribbon, "_command_action", return_value=native),                 patch.object(ribbon, "_has_active_document", return_value=True):
            ribbon._refresh_menu_actions(_Menu(item))
        self.assertFalse(item.enabled)
        self.assertIs(item._foamcad_action, native)
        # BUG-360: a disabled entry keeps its own tooltip and says what enables it.
        self.assertTrue(item.tooltip.startswith("Native tooltip: not available"), item.tooltip)
        # With no document open the one certain thing is said instead (N9-09).
        with patch.object(ribbon, "_command_action", return_value=native),                 patch.object(ribbon, "_has_active_document", return_value=False):
            ribbon._refresh_menu_actions(_Menu(item))
        self.assertTrue(item.tooltip.startswith("Native tooltip: open a document first"), item.tooltip)

    def test_missing_native_variant_is_disabled(self):
        item = _MenuAction()
        with patch.object(ribbon, "_command_action", return_value=None), patch.object(
            ribbon, "_registered_enabled", return_value=False
        ), patch.object(ribbon, "_has_active_document", return_value=True):
            ribbon._refresh_menu_actions(_Menu(item))
        self.assertFalse(item.enabled)
        self.assertIsNone(item._foamcad_action)
        self.assertIn("not available in the current context", item.tooltip)

    def test_recreated_native_variant_replaces_deleted_action(self):
        item = _MenuAction()
        replacement = _NativeAction(True, "Replacement tooltip")
        with patch.object(
            ribbon,
            "_command_action",
            side_effect=[_DeletedAction(), replacement],
        ):
            ribbon._refresh_menu_actions(_Menu(item))
        self.assertTrue(item.enabled)
        self.assertIs(item._foamcad_action, replacement)
        self.assertEqual(item.tooltip, "Replacement tooltip")

    def test_each_refresh_resolves_current_native_action(self):
        item = _MenuAction()
        old = _NativeAction(False, "Old")
        replacement = _NativeAction(True, "New")
        with patch.object(
            ribbon, "_command_action", side_effect=[old, replacement]
        ) as resolve:
            ribbon._refresh_menu_actions(_Menu(item))
            self.assertFalse(item.enabled)
            ribbon._refresh_menu_actions(_Menu(item))
        self.assertEqual(resolve.call_count, 2)
        self.assertTrue(item.enabled)
        self.assertIs(item._foamcad_action, replacement)

    def test_custom_and_workbench_variants_keep_normal_routing(self):
        calls = []
        with patch.object(ribbon, "_run", side_effect=lambda name: calls.append(("run", name))), patch.object(
            ribbon,
            "_trigger_current_action",
            side_effect=lambda name: calls.append(("native", name)),
        ), patch.object(ribbon, "_MenuDoubleClick"):
            ribbon._trigger_menu_action("ui:preferences")
            ribbon._trigger_menu_action("wb:PartDesignWorkbench")
            ribbon._trigger_menu_action("Native_Command")
        self.assertEqual(
            calls,
            [
                ("run", "ui:preferences"),
                ("run", "wb:PartDesignWorkbench"),
                ("native", "Native_Command"),
            ],
        )

    def test_custom_variant_does_not_require_native_resolution(self):
        item = _MenuAction("ui:preferences", status="native")
        with patch.object(
            ribbon, "_command_action", side_effect=AssertionError("must not resolve")
        ):
            ribbon._refresh_menu_actions(_Menu(item))
        self.assertTrue(item.enabled)
        self.assertIsNone(item._foamcad_action)


class _SyncedAction(_MenuAction):
    def isEnabled(self):
        return self.enabled


class RibbonMenuStateSyncTests(unittest.TestCase):
    """BUG-069: entries follow their command without the menu being opened."""

    def test_entry_built_disabled_enables_when_its_command_does(self):
        item = _SyncedAction()
        native = _NativeAction(False)
        with patch.object(ribbon, "_command_action", return_value=native):
            ribbon._refresh_menu_actions(_Menu(item))  # what the menu build runs
            self.assertFalse(item.enabled)
            native.enabled = True
            ribbon._sync_menu_action(item)  # the button timer, menu never shown
        self.assertTrue(item.enabled)

    def test_live_cached_action_is_not_resolved_again(self):
        item = _SyncedAction()
        item._foamcad_action = _NativeAction(True)
        item.enabled = False
        with patch.object(ribbon, "_command_action",
                          side_effect=AssertionError("must reuse the cached action")):
            ribbon._sync_menu_action(item)
        self.assertTrue(item.enabled)

    def test_deleted_action_is_resolved_again(self):
        item = _SyncedAction()
        item._foamcad_action = _DeletedAction()
        replacement = _NativeAction(False)
        with patch.object(ribbon, "_command_action", return_value=replacement):
            ribbon._sync_menu_action(item)
        self.assertFalse(item.enabled)
        self.assertIs(item._foamcad_action, replacement)

    def test_registered_command_without_qaction_follows_is_active(self):
        item = _SyncedAction()
        item.enabled = False
        with patch.object(ribbon, "_command_action", return_value=None), patch.object(
                ribbon, "_registered_enabled", return_value=True):
            ribbon._sync_menu_action(item)
        self.assertTrue(item.enabled)

    def test_custom_and_proposed_entries_are_left_alone(self):
        custom = _SyncedAction("ui:preferences")
        proposed = _SyncedAction(status="proposed")
        proposed.enabled = False
        with patch.object(ribbon, "_command_action",
                          side_effect=AssertionError("must not resolve")):
            ribbon._sync_menu_action(custom)
            ribbon._sync_menu_action(proposed)
        self.assertTrue(custom.enabled)
        self.assertFalse(proposed.enabled)


if __name__ == "__main__":
    unittest.main()
