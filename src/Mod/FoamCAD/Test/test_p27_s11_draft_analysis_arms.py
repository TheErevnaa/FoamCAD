# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4235 (PLAN-027 audit-8 W4c): Draft Analysis started with nothing selected printed "select the body to
analyse" and ended, so the pick and Enter that followed reached plain Select: no panel, no colours. With an empty
selection it now arms (`_arm_tool`, a body or a planar face) and the pick + Enter opens its form. Compare Bodies
opens its form on any selection, so it does not arm. Fake modules stand in for FoamCAD and Qt.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
for _name in ("FoamApp", "FoamGui"):
    _STUBS.stubs.setdefault(_name, sys.modules.get(_name) or types.ModuleType(_name))
_STUBS.stubs["FoamApp"].ActiveDocument = None

with _STUBS:
    from Gui import commands_datum_analysis as analysis  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class DraftAnalysisArms(unittest.TestCase):
    def _activate(self, command, armed):
        calls = []
        with mock.patch.object(analysis, "_picks", return_value=[]), \
                mock.patch.object(analysis, "_arm_tool", side_effect=lambda c: calls.append(c) or armed), \
                mock.patch.object(analysis, "user_error") as error, \
                mock.patch.object(analysis, "show_options", return_value=None) as form:
            command.Activated()
        return calls, error, form

    def test_empty_selection_arms_draft_analysis(self):
        command = analysis.DraftAnalysis()
        calls, error, form = self._activate(command, True)
        self.assertEqual(calls, [command])
        self.assertEqual(command.pick_kinds, ("Face", "Body"))
        error.assert_not_called()
        form.assert_not_called()

    def test_no_mode_keeps_the_worded_error(self):
        calls, error, form = self._activate(analysis.DraftAnalysis(), False)
        self.assertEqual(len(calls), 1)
        self.assertIn("select the body to analyse", error.call_args[0][0])
        form.assert_not_called()

    def test_compare_bodies_opens_its_form_unarmed(self):
        calls, _error, form = self._activate(analysis.CompareBodies(), True)
        self.assertEqual(calls, [])
        form.assert_called_once()


if __name__ == "__main__":
    unittest.main()
