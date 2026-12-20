# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4416: arming a tool must not resize the 3D view.

Arming Pull narrowed the view (1425 x 490 -> 1323 x 525 in a gui_evidence window), so the model moved under the
pointer between the hover and the click. Two docks did it: `toolmode.arm` showed the Tool Guides column in the
right dock area although "Show tool guides" is off by default (only `show_options` asked the preference), and the
Options dock's fixed 350 px minimum, split under Structure, made the left column taller than the window's middle
band, so Qt took the height from the bottom dock area. Probe: Plan lane-c run 4 (`_lane/h9/dock_layout_probe.py`).
"""
import inspect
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
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import event_dispatch, options_host, toolguides, toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class OptionsMinHeight(unittest.TestCase):

    def test_room_enough_keeps_the_wish(self):
        self.assertEqual(options_host.options_min_height(900, 90, 6), options_host.OPTIONS_MIN_HEIGHT)

    def test_a_short_slot_caps_it(self):
        self.assertEqual(options_host.options_min_height(370, 86, 6), 278)

    def test_never_negative(self):
        self.assertEqual(options_host.options_min_height(50, 86, 6), 0)

    def test_no_structure_column(self):
        self.assertEqual(options_host.options_min_height(0, 0, 0), options_host.OPTIONS_MIN_HEIGHT)


class GuidesFollowThePreference(unittest.TestCase):

    def _enabled(self, value):
        params = types.SimpleNamespace(GetBool=lambda key, default: value if key == "ShowToolGuides" else default)
        with patch.object(sys.modules['FoamApp'], 'ParamGet', lambda _group: params, create=True):
            return toolguides.guides_enabled()

    def test_reads_show_tool_guides(self):
        self.assertFalse(self._enabled(False))
        self.assertTrue(self._enabled(True))

    def test_arm_shows_the_column_only_when_it_is_on(self):
        source = inspect.getsource(toolmode.arm)
        self.assertIn("if mode.tool_id in guides.GUIDES and guides.guides_enabled():", source)
        self.assertIn("guides.show_tool_guides(mode.tool_id)\n        else:\n            guides.hide_tool_guides()",
                      source)


class OptionsDockKeepsTheView(unittest.TestCase):
    """The real Options dock, split under a Structure dock in a short main window with a bottom dock."""

    def setUp(self):
        try:
            import PySide6
            from PySide6 import QtCore, QtWidgets
        except ImportError:
            self.skipTest('PySide6 is not available')
        if 'PySide' not in sys.modules:
            sys.modules['PySide'] = PySide6
            self.addCleanup(sys.modules.pop, 'PySide', None)
        self.QtCore, self.QtWidgets = QtCore, QtWidgets
        self.app = QtWidgets.QApplication.instance()
        if self.app is None:
            with patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):
                self.app = QtWidgets.QApplication([])
        window = self.window = QtWidgets.QMainWindow()
        self.central = QtWidgets.QWidget()
        window.setCentralWidget(self.central)

        def dock(name, area, body):
            item = QtWidgets.QDockWidget(name, window)
            item.setObjectName(name)
            item.setWidget(body)
            window.addDockWidget(area, item)
            item.show()
            return item

        dock("Ribbon", QtCore.Qt.TopDockWidgetArea, QtWidgets.QLabel("ribbon")).setFixedHeight(150)
        self.structure = dock("FoamCADStructure", QtCore.Qt.LeftDockWidgetArea, QtWidgets.QTreeWidget())
        self.structure.setMinimumWidth(275)
        dock("Bottom", QtCore.Qt.BottomDockWidgetArea, QtWidgets.QLabel("bottom"))
        window.resize(1760, 560)
        params = types.SimpleNamespace(GetBool=lambda _key, default: default, GetInt=lambda _key, default: default)
        foam_app, gui = sys.modules['FoamApp'], sys.modules['FoamGui']
        for item in (
                patch.object(foam_app, 'ActiveDocument', object()),
                patch.object(foam_app, 'ParamGet', lambda _: params, create=True),
                patch.object(foam_app, 'Console', types.SimpleNamespace(
                    PrintError=lambda _: None, PrintWarning=lambda _: None), create=True),
                patch.object(gui, 'getMainWindow', lambda: window, create=True),
                patch.object(gui, 'activeDocument', lambda: types.SimpleNamespace(getInEdit=lambda: None),
                             create=True),
                patch.object(gui, 'Selection', types.SimpleNamespace(getSelectionEx=lambda: []), create=True),
                patch.object(options_host, 'model_stamp', lambda _doc: 'stamp')):
            item.start()
            self.addCleanup(item.stop)
        from Gui import preview_jobs
        for name in ('prime', 'cancel'):
            item = patch.object(preview_jobs, name, lambda *a, **k: None)
            item.start()
            self.addCleanup(item.stop)
        window.show()
        self.addCleanup(window.close)
        if options_host._ESCAPE_FILTER[0] is None:
            self.addCleanup(self._drop_escape_filter)

    def _drop_escape_filter(self):
        if options_host._ESCAPE_FILTER[0] is not None:
            event_dispatch.remove(self.app, options_host._ESCAPE_FILTER[0])
            options_host._ESCAPE_FILTER[0] = None

    def size(self):
        for _ in range(5):
            self.app.processEvents()
        return self.central.width(), self.central.height()

    def test_arming_pull_keeps_the_view_size(self):
        before = self.size()
        dock = options_host.show_context_summary("Pull")
        self.addCleanup(options_host._dispose_existing, "cancel")
        self.assertEqual(dock.objectName(), options_host.DOCK_NAME)
        self.assertEqual(self.size(), before)
        self.assertGreater(dock.height(), 200)   # the form still has its room

    def test_a_long_form_keeps_the_view_size(self):
        field = options_host.OptionField
        fields = tuple(field("d%d" % i, "Distance %d" % i, default=1.0) for i in range(12))
        before = self.size()
        options_host.show_options('Move', 'Move Face', fields, lambda values: None, preview=lambda values: None)
        self.addCleanup(options_host._dispose_existing, "cancel")
        self.assertEqual(self.size(), before)



class OptionsUnderStructure(unittest.TestCase):
    """M7 D-R02-1/D-R09-3: with Tasks a tab of Structure, a split made Options another tab over the tree."""

    def place(self, structure):
        from unittest.mock import MagicMock  # noqa: PLC0415
        window, qt = MagicMock(), types.SimpleNamespace(Qt=types.SimpleNamespace(
            LeftDockWidgetArea="left", Vertical="vertical"))
        with patch.object(options_host, "_qt", return_value=(qt, None, None)):
            placed = options_host._dock_under_structure(window, structure, "options")
        window.addDockWidget.assert_called_once_with("left", "options", "vertical")
        window.splitDockWidget.assert_not_called()  # a split beside a tabbed Structure makes another tab
        return placed

    def test_options_go_under_structure_never_into_its_tabs(self):
        self.assertTrue(self.place("structure"))
        self.assertFalse(self.place(None))


if __name__ == '__main__':
    unittest.main()
