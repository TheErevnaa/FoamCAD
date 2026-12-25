# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4478 (R29 part-B sweep s2): Select by Size's measuring slices (`tick`, chained by QTimer) kept running after
the seed's document was closed, and `MeasureCache.gather` read `obj.Document` of the deleted wrapper:
``ReferenceError: Cannot access attribute 'Document' of deleted object``. A deleted body is now skipped, and the
slices (and Done's `finish`) stop once the seed is gone or the panel closed."""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_PYSIDE = mock.MagicMock()
_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock(), "PySide": _PYSIDE})
with _STUBS:
    from Gui import commands_selecttools as cst  # noqa: E402
    from Gui import options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Body:
    """A document object whose wrapper raises ReferenceError once deleted, like FreeCAD's."""

    def __init__(self, name, areas):
        self._name, self.deleted = name, False
        self.Shape = types.SimpleNamespace(Faces=[types.SimpleNamespace(Area=a) for a in areas])

    @property
    def Document(self):
        if self.deleted:
            raise ReferenceError("Cannot access attribute 'Document' of deleted object")
        return types.SimpleNamespace(Name="Doc")

    @property
    def Name(self):
        if self.deleted:
            raise ReferenceError("Cannot access attribute 'Name' of deleted object")
        return self._name


class DeletedBodies(unittest.TestCase):
    def test_gather_skips_a_deleted_body_and_measure_has_none(self):
        live, gone = _Body("Live", [1.0, 2.0]), _Body("Gone", [3.0])
        gone.deleted = True
        cache = cst.MeasureCache()
        self.assertTrue(cache.gather([gone, live], "Area"))
        self.assertEqual(cache.measure(live, "Area"), {1: 1.0, 2: 2.0})
        self.assertIsNone(cache.measure(gone, "Area"))

    def test_a_deleted_body_an_undo_step_still_holds_is_skipped(self):
        """BUG-5119: its wrapper reads on, with no name."""
        gone = _Body(None, [3.0])
        self.assertTrue(cst._deleted(gone))
        cache = cst.MeasureCache()
        self.assertTrue(cache.gather([gone], "Area"))
        self.assertEqual(cache.done, {})

    def _open(self, body):
        captured = {}

        def show_options(*args, preview=None, header=None, **kwargs):
            captured["preview"], captured["apply"] = preview, args[3]
            header(None)  # the panel builds its count label

        _PYSIDE.reset_mock()
        timer = _PYSIDE.QtCore.QTimer.singleShot
        with mock.patch.object(cst, "_seeds", return_value=(body, "Face", [1])), \
                mock.patch.object(options_host, "show_options", side_effect=show_options), \
                mock.patch.object(cst.MeasureCache, "gather", side_effect=[False, False, True]) as gather:
            cst.SelectBySize().Activated()
            # the first preview (at open) did not finish its slice, so it chained a tick
            self.assertEqual(timer.call_count, 1)
            tick = timer.call_args[0][1]
            return tick, gather, timer

    def test_the_slices_stop_once_the_seed_document_is_closed(self):
        body = _Body("Pavilion", [1.0])
        tick, gather, timer = self._open(body)
        body.deleted = True  # the document closed between two slices (the sweep's next row)
        with mock.patch.object(cst.MeasureCache, "gather", side_effect=AssertionError("measured a deleted body")):
            tick()  # raised ReferenceError from gather before the fix
        self.assertEqual(timer.call_count, 1)  # no further tick was chained

    def test_the_slices_stop_once_the_panel_closed(self):
        body = _Body("Pavilion", [1.0])
        label = _PYSIDE.QtWidgets.QLabel.return_value
        tick, gather, timer = self._open(body)
        label.objectName.side_effect = RuntimeError("Internal C++ object already deleted.")
        try:
            with mock.patch.object(cst.MeasureCache, "gather", side_effect=AssertionError("measured after close")):
                tick()
        finally:
            label.objectName.side_effect = None
        self.assertEqual(timer.call_count, 1)


if __name__ == "__main__":
    unittest.main()
