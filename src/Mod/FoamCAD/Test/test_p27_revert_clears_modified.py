# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3749: after File > Revert the document stayed flagged modified."""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import commands_export  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class RevertClearsModified(unittest.TestCase):
    def _run(self, result, docs=("Part",)):
        gui_doc = types.SimpleNamespace(Modified=True)
        app = types.SimpleNamespace(listDocuments=lambda: {name: object() for name in docs})
        gui = types.SimpleNamespace(getDocument=lambda name: gui_doc)
        with mock.patch.object(commands_export, "FoamApp", app), mock.patch.object(commands_export, "FoamGui", gui):
            commands_export.clear_modified_after_revert("Part", result)
        return gui_doc.Modified

    def test_success_clears_the_mark(self):
        self.assertFalse(self._run(types.SimpleNamespace(succeeded=True)))

    def test_failure_or_closed_document_keeps_it(self):
        self.assertTrue(self._run(types.SimpleNamespace(succeeded=False)))
        self.assertTrue(self._run(None))
        self.assertTrue(self._run(types.SimpleNamespace(succeeded=True), docs=()))

    def test_revert_passes_the_callback(self):
        source = Path(commands_export.__file__).read_text(encoding="utf-8")
        self.assertIn('invoke("DOC.REVERT", discard_unsaved=True, then=lambda result: clear_modified_after_revert(',
                      source)


if __name__ == "__main__":
    unittest.main()
