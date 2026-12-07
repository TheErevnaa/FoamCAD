# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4347 (b): while FoamCAD's autosave is on, the stock Gui::AutoSaver does not write.

The stock AutoSaver (Document preferences "Auto save", every 15 min) wrote the whole document on the GUI thread
(BP6 160933: QTimer -> ZipWriter::writeFiles -> exportBinary), beside FoamCAD's off-thread recovery checkpoints.
Owner decision 2026-12-02: with FoamCAD's autosave on, only FoamCAD's autosave writes; the user's stock preference
is kept and applies again when FoamCAD's autosave is off. `Gui/autosave.gate_stock_autosaver` drops the stock
saver's timer ticks with an event filter and never writes a preference.
"""
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import autosave  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Params:
    """Read-only preference group: any write would raise AttributeError."""

    def __init__(self, enabled):
        self.enabled = enabled
        self.reads = []

    def GetBool(self, name, default):  # noqa: N802 - FoamCAD API
        self.reads.append(name)
        return self.enabled if name == "AutosaveEnabled" else default


class StockAutoSaverGate(unittest.TestCase):

    def setUp(self):
        try:
            import PySide6
            from PySide6 import QtCore, QtWidgets
        except ImportError:
            self.skipTest('PySide6 is not available')
        if 'PySide' not in sys.modules:
            sys.modules['PySide'] = PySide6
            self.addCleanup(sys.modules.pop, 'PySide', None)
        self.QtCore = QtCore
        self.app = QtWidgets.QApplication.instance()
        if self.app is None:
            with patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):
                self.app = QtWidgets.QApplication([])
        self.params = _Params(True)
        foam_app = sys.modules['FoamApp']
        for name, value in (
            ('ParamGet', lambda _group: self.params),
            ('Console', types.SimpleNamespace(PrintLog=lambda _text: None)),
        ):
            patcher = patch.object(foam_app, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (('_STOCK_GATE', [None]), ('_TIMER', [object()])):
            patcher = patch.object(autosave, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        # A stand-in for Gui::AutoSaver: a child of the application whose meta-object is named like it and
        # whose own repeating timer "saves" (AutoSaver::timerEvent -> saveDocument).
        saver_type = type("Gui::AutoSaver", (QtCore.QObject,), {
            "timerEvent": lambda obj, event: obj.saves.append(event.timerId()),
        })
        self.saver = saver_type(self.app)
        self.saver.saves = []
        self.addCleanup(self.saver.setParent, None)  # leave the application's children (one AutoSaver)
        self.timer_id = self.saver.startTimer(5)
        self.addCleanup(self.saver.killTimer, self.timer_id)

    def _run(self, ms=80):
        loop = self.QtCore.QEventLoop()
        self.QtCore.QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def test_finds_the_stock_saver_among_the_application_children(self):
        self.assertIs(autosave.stock_autosaver(self.app), self.saver)

    def test_ungated_stock_saver_writes(self):
        self._run()
        self.assertTrue(self.saver.saves, "control: the stand-in's timer must fire")

    def test_no_stock_write_while_foamcad_autosave_is_on(self):
        gate = autosave.gate_stock_autosaver(self.app)
        self.assertIsNotNone(gate)
        # Under a loaded run the 5 ms timer may not fire inside one 80 ms loop: wait until it has (BUG-4539).
        for _ in range(25):
            self._run()
            if gate.dropped:
                break
        self.assertEqual(self.saver.saves, [])
        self.assertGreater(gate.dropped, 0)

    def test_stock_saver_writes_again_when_foamcad_autosave_is_off(self):
        autosave.gate_stock_autosaver(self.app)
        self._run()
        self.assertEqual(self.saver.saves, [])
        self.params.enabled = False  # "Save recovery copies" switched off: no restart, no preference written
        self._run()
        self.assertTrue(self.saver.saves)
        self.assertEqual(set(self.saver.saves), {self.timer_id})

    def test_stock_saver_writes_when_foamcad_autosave_never_started(self):
        autosave.gate_stock_autosaver(self.app)
        with patch.object(autosave, '_TIMER', [None]):
            self._run()
        self.assertTrue(self.saver.saves)

    def test_only_foamcad_preferences_are_read(self):
        autosave.gate_stock_autosaver(self.app)
        self._run()
        self.assertEqual(set(self.params.reads), {"AutosaveEnabled"})

    def test_installed_once(self):
        first = autosave.gate_stock_autosaver(self.app)
        self.assertIs(autosave.gate_stock_autosaver(self.app), first)

    def test_retries_until_the_stock_saver_exists(self):
        """InitGui runs before StartupPostProcess::setAutoSaving makes the AutoSaver."""
        later = []
        empty = types.SimpleNamespace(children=lambda: [])
        self.assertIsNone(autosave.gate_stock_autosaver(empty, schedule=lambda ms, fn: later.append(fn)))
        self.assertEqual(len(later), 1)
        self.assertIsNone(later.pop()())
        self.assertEqual(len(later), 1)
        with patch.object(autosave, 'stock_autosaver', lambda _app: self.saver):
            self.assertIsNotNone(later.pop()())
        self.assertEqual(later, [])
        self._run()
        self.assertEqual(self.saver.saves, [])

    def test_retries_stop(self):
        later = []
        empty = types.SimpleNamespace(children=lambda: [])
        autosave.gate_stock_autosaver(empty, schedule=lambda ms, fn: later.append(fn), tries=2)
        for _ in range(2):
            later.pop()()
        self.assertEqual(later, [])

    def test_install_autosave_gates_the_stock_saver(self):
        import inspect
        self.assertIn("gate_stock_autosaver()", inspect.getsource(autosave.install_autosave))


if __name__ == '__main__':
    unittest.main()
