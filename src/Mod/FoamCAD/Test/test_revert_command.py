# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-355: File > Revert is unavailable until the document has a file.

Runs without FoamCAD (empty stubs).  Live GUI: Test/select_intent_gui_check.py.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


_stub("FoamApp").ActiveDocument = None
_stub("FoamGui")

with _STUBS:
    from Gui import commands_export  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class RevertAvailabilityTests(unittest.TestCase):
    def test_unsaved_document_cannot_revert(self):
        reason = commands_export.revert_unavailable_reason(SimpleNamespace(FileName=""))
        self.assertIn("never been saved", reason)

    def test_saved_document_can_revert(self):
        self.assertEqual(commands_export.revert_unavailable_reason(SimpleNamespace(FileName="a.FCStd")), "")

    def test_no_document_cannot_revert(self):
        self.assertTrue(commands_export.revert_unavailable_reason(None))

    def test_command_registered_and_hinted(self):
        cls = commands_export.COMMANDS["FoamCAD_Revert"]
        self.assertIn("saved", cls().GetResources()["ToolTip"])
        commands_export.FoamApp.ActiveDocument = SimpleNamespace(FileName="")
        try:
            self.assertFalse(cls().IsActive())
            commands_export.FoamApp.ActiveDocument = SimpleNamespace(FileName="a.FCStd")
            self.assertTrue(cls().IsActive())
        finally:
            commands_export.FoamApp.ActiveDocument = None


if __name__ == "__main__":
    unittest.main()
