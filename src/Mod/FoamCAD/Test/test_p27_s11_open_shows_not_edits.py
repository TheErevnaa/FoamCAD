# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3566: an older file (Mavic3_trials) opened modified on 2 of 4 fresh copies. The deferred open pass
(`_JointViewRepair.repair`: joint view rebinding, stored colours shown with their shown-colour marks) writes view
properties, and the document read modified whenever that pass ran before the title was read. Showing what the file
holds is not an edit: a document clean before the pass stays clean; one already modified stays modified.
Stubbed; no Qt or FoamCAD process is launched.
"""

from __future__ import annotations

try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class OpenPassKeepsCleanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gui_docs = {}
        fake_fc = types.ModuleType("FoamApp")
        fake_fc.listDocuments = lambda: {}
        fake_fc.Console = types.SimpleNamespace(PrintWarning=lambda _t: None, PrintLog=lambda _t: None)
        fake_gui = types.ModuleType("FoamGui")
        fake_gui.getDocument = cls.gui_docs.get
        fake_gui.getMainWindow = lambda: None
        fake_commands = types.ModuleType("Gui.commands")
        fake_commands._FoamCADCommand = object
        fake_commands.invoke = lambda *_a, **_k: None
        fake_status = types.ModuleType("Gui.statusbar")
        fake_status.user_warning = fake_status.user_message = fake_status.user_error = lambda *_a: None
        cls.module_patch = patch_modules({"FoamApp": fake_fc, "FoamGui": fake_gui, "Gui.commands": fake_commands,
                                          "Gui.statusbar": fake_status})
        cls.module_patch.start()
        cls.ui = importlib.import_module("Gui.assembly_ui")

    @classmethod
    def tearDownClass(cls):
        cls.module_patch.stop()
        for name in ("Gui.commands_assembly", "Gui.assembly_ui", "Gui.assembly_context", "Gui.assembly_tree",
                     "Gui.feature_edit"):
            sys.modules.pop(name, None)

    def _open(self, name, modified):
        gui_doc = types.SimpleNamespace(Modified=modified)
        self.gui_docs[name] = gui_doc
        document = types.SimpleNamespace(Name=name, Restoring=False, Objects=[object()])

        def shows(_objects):
            gui_doc.Modified = True  # what the view property writes do to the GUI document
            return []

        with patch.object(self.ui, "repair_joint_views", shows), patch.object(self.ui, "apply_appearance", shows):
            self.ui._JointViewRepair.repair(document)
        return gui_doc

    def test_a_clean_open_stays_clean(self):
        self.assertFalse(self._open("Mavic3_trials", False).Modified)

    def test_a_modified_document_stays_modified(self):
        self.assertTrue(self._open("Edited", True).Modified)


if __name__ == "__main__":
    unittest.main()
