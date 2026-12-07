# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2551: an Esc delivered to the Options dock while a field in it has the focus cancels one layer.

The app Esc filter claims the ShortcutOverride on the focused field (so the dock's own Esc shortcut stays
quiet), then took the key press only on the focused widget itself. A key press delivered to the dock, as
QTest.keyClick(form, Esc) does, was dropped by both: stale_r6_broken_gui_check's four Escs left the Split form
open, and its unarmed-pick rule then put the selection back to the tool's target after Copy and Select All.
Live: Plan/artifacts/plan-021-20261111/G1/b7-sel_wrap_g1_2.json (24 of 24 Escs left the form open).
"""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import event_dispatch, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class EscapeToDockTests(unittest.TestCase):
    def setUp(self):
        try:
            import PySide6
            from PySide6 import QtCore, QtWidgets
            from PySide6.QtTest import QTest
        except ImportError:
            self.skipTest('PySide6 is not available')
        if 'PySide' not in sys.modules:
            sys.modules['PySide'] = PySide6
            self.addCleanup(sys.modules.pop, 'PySide', None)
        import os
        self.QtCore, self.QTest = QtCore, QTest
        self.app = QtWidgets.QApplication.instance()
        if self.app is None:
            with patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):
                self.app = QtWidgets.QApplication([])
        self.window = QtWidgets.QMainWindow()
        self.line = QtWidgets.QLineEdit()
        self.window.setCentralWidget(self.line)
        self.dock = QtWidgets.QDockWidget('Options', self.window)
        body = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(body)
        self.pick = QtWidgets.QLineEdit()
        self.pick.setObjectName('FoamCADPickBox_base')
        layout.addWidget(self.pick)
        self.dock.setWidget(body)
        self.window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, self.dock)
        self.layers = []
        self.dock._foamcad_close = lambda: self.layers.append('close')
        self.dock._foamcad_escape = lambda: self.layers.append('layer')
        gui = sys.modules['FoamGui']
        for item in (patch.object(options_host, '_find', lambda: self.dock),
                     patch.object(gui, 'activeDocument', lambda: None, create=True)):
            item.start()
            self.addCleanup(item.stop)
        self.window.show()
        self.app.processEvents()
        options_host._install_escape_filter()
        self.addCleanup(self._remove_filter)

    def _remove_filter(self):
        event_dispatch.remove(self.app, options_host._ESCAPE_FILTER[0])  # BUG-2662: registered with the dispatcher
        options_host._ESCAPE_FILTER[0] = None
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def esc(self, receiver, focus):
        focus.setFocus()
        self.app.processEvents()
        self.QTest.keyClick(receiver, self.QtCore.Qt.Key_Escape)
        self.app.processEvents()

    def test_esc_to_the_dock_with_the_focus_in_its_pick_box_takes_one_layer(self):
        self.esc(self.dock, self.pick)
        self.assertEqual(self.layers, ['layer'])

    def test_esc_on_the_focused_pick_box_still_takes_one_layer(self):
        self.esc(self.pick, self.pick)
        self.assertEqual(self.layers, ['layer'])

    def test_esc_in_a_text_field_outside_the_dock_is_still_left_to_it(self):
        self.esc(self.window, self.line)
        self.esc(self.line, self.line)
        self.assertEqual(self.layers, [])


if __name__ == '__main__':
    unittest.main()
