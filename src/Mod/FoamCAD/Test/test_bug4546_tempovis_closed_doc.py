# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4546: TempoVis.restore skips, quietly, the saved details of a document that is already closed.

B392 run4 logged "TempoVis.restore: failed to restore detail ('SDVProperty', 'B392Sk11', 'Sketch.Visibility'):
Unknown document" 14 times: a sketch's TempoVis restored after its document (or its view document) was gone.
"""
import importlib
import os
import sys
import types
import unittest

from _module_stubs import patch_modules

_MOD = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # .../Mod


class _Detail:
    def __init__(self, doc_name):
        self.full_key = ("SDVProperty", doc_name, "Sketch.Visibility")


class TempoVisClosedDocTest(unittest.TestCase):
    def setUp(self):
        self.errors = []
        self.open_app = {"Live": object()}
        self.open_gui = {"Live"}
        app = types.ModuleType("FoamApp")
        app.GuiUp = True
        app.listDocuments = lambda: dict(self.open_app)
        app.Console = types.SimpleNamespace(PrintError=self.errors.append, PrintWarning=lambda m: None,
                                            PrintLog=lambda m: None)
        gui = types.ModuleType("FoamGui")

        def get_document(name):
            if name not in self.open_gui:
                raise NameError("Unknown document '%s'" % name)
            return object()

        gui.getDocument = get_document
        self._patch = patch_modules({"FoamApp": app, "FoamGui": gui})
        self._patch.start()
        self._path = list(sys.path)
        sys.path.insert(0, _MOD)
        for name in [n for n in sys.modules if n == "Show" or n.startswith("Show.")]:
            del sys.modules[name]
        self.mtv = importlib.import_module("Show.mTempoVis")

    def tearDown(self):
        for name in [n for n in sys.modules if n == "Show" or n.startswith("Show.")]:
            del sys.modules[name]
        sys.path[:] = self._path
        self._patch.stop()

    def _tv(self, *doc_names):
        tv = self.mtv.TempoVis(None, stack=None)
        restored = []
        tv._restoreDetail = lambda detail: restored.append(detail.full_key[1])
        for name in doc_names:
            detail = _Detail(name)
            tv.data[detail.full_key] = detail
        tv.state = self.mtv.S_ACTIVE
        return tv, restored

    def test_closed_document_is_skipped_quietly(self):
        tv, restored = self._tv("Live", "B392Sk11")
        tv.restore()
        self.assertEqual(restored, ["Live"])
        self.assertEqual(self.errors, [])
        self.assertEqual(tv.data, {})

    def test_view_document_gone_is_skipped(self):
        self.open_app["Closing"] = object()  # App document still listed, its view document already deleted
        tv, restored = self._tv("Closing", "Live")
        tv.restore()
        self.assertEqual(restored, ["Live"])
        self.assertEqual(self.errors, [])

    def test_open_document_failure_still_reported(self):
        tv, _ = self._tv("Live")

        def boom(detail):
            raise RuntimeError("real failure")

        tv._restoreDetail = boom
        tv.restore()
        self.assertEqual(len(self.errors), 1)
        self.assertIn("real failure", self.errors[0])


if __name__ == "__main__":
    unittest.main()
