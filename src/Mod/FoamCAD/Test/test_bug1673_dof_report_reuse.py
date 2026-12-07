# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673: the assembly panel re-ran the joint diagnostics after every selection change.

The tree follows the 3D selection, so every click and every clear on the 2,000-occurrence
assembly paid 40-100 ms of `analyze_assembly` before the view could draw its next frame.
`refresh_dof` now reuses the report until the App side reports a change in any document.
"""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

GUI = Path(__file__).resolve().parent.parent / "Gui"


class _Label:
    def setText(self, text):
        self.text = text

    def setToolTip(self, tip):
        self.tip = tip

    def setProperty(self, name, value):
        pass


class DofReportReuse(unittest.TestCase):

    def _run(self, observers=True):
        app = types.ModuleType("FoamApp")
        added = []
        if observers:
            app.addDocumentObserver = added.append
        stubs = {"FoamApp": app, "FoamGui": types.ModuleType("FoamGui")}
        sys.path.insert(0, str(GUI.parent))
        try:
            with patch_modules(stubs):
                import Gui.assembly_tree as tree  # noqa: PLC0415
                from foamcad.cad import assembly_diagnostics  # noqa: PLC0415
                calls = []

                def analyze(assembly, detail=False):
                    calls.append(assembly.Name)
                    return {"classification": "well_constrained"}

                assembly = types.SimpleNamespace(Name="Assembly", Label="Assembly",
                                                 Document=types.SimpleNamespace(Name="Doc"))
                with mock.patch.object(assembly_diagnostics, "analyze_assembly", analyze), \
                        mock.patch.object(tree, "dof_summary", lambda report: ("ok", "", [])), \
                        mock.patch.object(tree, "_CHANGES", []), mock.patch.object(tree, "_REPORTS", {}), \
                        mock.patch.object(tree, "_LAST_COST", {}), \
                        mock.patch.object(tree, "_PANELS", [(object(), _Label())]):
                    yield tree, assembly, calls, added
        finally:
            sys.path.remove(str(GUI.parent))

    def test_selection_changes_reuse_the_report_until_a_document_changes(self):
        for tree, assembly, calls, added in self._run():
            report = tree.refresh_dof(assembly)
            self.assertIs(tree.refresh_dof(assembly), report)
            self.assertIs(tree.refresh_dof(assembly), report)
            self.assertEqual(len(calls), 1, "a selection change re-ran the diagnostics")
            self.assertEqual(len(added), 1)
            added[0].slotChangedObject(object(), "Placement")
            tree.refresh_dof(assembly)
            self.assertEqual(len(calls), 2, "a changed property kept the old report")
            for slot in ("slotCreatedObject", "slotDeletedObject", "slotRecomputedDocument", "slotUndoDocument",
                         "slotRedoDocument", "slotAbortTransaction", "slotDeletedDocument", "slotCreatedDocument"):
                getattr(added[0], slot)(object())
                tree.refresh_dof(assembly)
            self.assertEqual(len(calls), 10, "a document change kept the old report")

    def test_force_always_analyses(self):
        for tree, assembly, calls, _added in self._run():
            tree.refresh_dof(assembly)
            tree.refresh_dof(assembly, force=True)
            self.assertEqual(len(calls), 2)

    def test_without_app_notifications_every_refresh_analyses(self):
        for tree, assembly, calls, _added in self._run(observers=False):
            tree.refresh_dof(assembly)
            tree.refresh_dof(assembly)
            self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
