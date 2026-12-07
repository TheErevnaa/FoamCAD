# SPDX-License-Identifier: LGPL-2.1-or-later
"""REV-G (BUG-3989): ``draw_session.begin`` marks (document, sketch) in ``_DRAWING`` so the observer's native-exit
sync leaves it to begin's own cleanup (BUG-3730). Every way that cleanup ends must take the mark away; a mark left
by a closed document or a failed cleanup made a later document with the same names (Unnamed / Sketch) skip its
region sync on every Edit Sketch exit. Stubbed FoamApp/FoamGui/PySide; ``begin`` runs on mocks.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import draw_session  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

KEY = ("Unnamed", "Sketch")


class DrawingMarkTests(unittest.TestCase):
    def setUp(self):
        draw_session._DRAWING.discard(KEY)
        self.addCleanup(draw_session._DRAWING.discard, KEY)
        self.document = mock.MagicMock(Name="Unnamed")

    def begin(self):
        qt = types.ModuleType("PySide")
        qt.QtCore = mock.MagicMock()
        ribbon = types.ModuleType("Gui.ribbon")
        ribbon._face_the_sketch = lambda gui: None
        with patch_modules({"PySide": qt, "Gui.ribbon": ribbon}):
            draw_session.FoamGui.getDocument.return_value.getInEdit.return_value = None
            draw_session.begin(self.document, "Sketch")
        self.assertIn(KEY, draw_session._DRAWING)
        (finished,), _ = qt.QtCore.QTimer.return_value.timeout.connect.call_args
        return finished

    def test_document_closed_while_drawing_drops_the_mark(self):
        finished = self.begin()
        with mock.patch.object(draw_session.FoamApp, "getDocument", return_value=None):
            finished()
        self.assertNotIn(KEY, draw_session._DRAWING)

    def test_document_gone_mid_cleanup_drops_the_mark(self):
        finished = self.begin()
        with mock.patch.object(draw_session.FoamApp, "getDocument", side_effect=ReferenceError):
            finished()
        self.assertNotIn(KEY, draw_session._DRAWING)

    def test_failed_cleanup_drops_the_mark(self):
        finished = self.begin()
        with mock.patch.object(draw_session.FoamApp, "getDocument", side_effect=RuntimeError("boom")):
            finished()
        self.assertNotIn(KEY, draw_session._DRAWING)

    def test_still_editing_keeps_the_mark(self):
        finished = self.begin()
        with mock.patch.object(draw_session.FoamApp, "getDocument", return_value=self.document):
            draw_session.FoamGui.getDocument.return_value.getInEdit.return_value = object()
            finished()
        self.assertIn(KEY, draw_session._DRAWING)


if __name__ == "__main__":
    unittest.main()
