# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2566: the options panel is built without moving a polished widget.

Under the main window's style sheet a widget moved to a new parent is polished again, with every child. The
Move Face panel (19 fields, 12 value+unit rows) was polished twice over: each control was sized (so polished)
before it went into its row, and the filled body was moved into the scroll area and that into the container.
Each widget is now made in the parent it ends in. Live A/B on build 7 (Plan/artifacts/plan-021-20261111/G1/
b7-bug2566_ab.json): launch turn median 331.3 ms built, 225.3 ms with this change, fields identical.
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


def _move_face_fields():
    field = options_host.OptionField
    return (
        field("target", "Target", "choice", "Face", ("Face", "Body", "Component")),
        field("face_motion", "Face motion", "choice", "Translate", ("Translate", "Rotate")),
        field("distance", "Distance", default=5.0),
        field("face_rotation", "Tilt by", "angle", 10.0, minimum=-89.0, maximum=89.0),
        field("face_axis", "Tilt axis", "choice", "X", ("Edge1", "X", "Y", "Z")),
        field("position_x", "Position X", default=0.0),
        field("feature_x", "Move X", default=0.0),
        field("rotation", "Rotate by", "angle", 0.0),
        field("copy", "Copy (keep original)", "bool", False),
        field("frame", "Frame", "choice", "Local", ("Local", "World", "Reference")),
        field("anchor_x", "Anchor offset X", default=0.0, group="Advanced"),
    )


class PanelBuildTests(unittest.TestCase):

    def setUp(self):
        try:
            import PySide6
            from PySide6 import QtCore, QtWidgets
        except ImportError:
            self.skipTest('PySide6 is not available')
        import os
        if 'PySide' not in sys.modules:
            sys.modules['PySide'] = PySide6
            self.addCleanup(sys.modules.pop, 'PySide', None)
        self.QtCore, self.QtWidgets = QtCore, QtWidgets
        self.app = QtWidgets.QApplication.instance()
        if self.app is None:
            with patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):
                self.app = QtWidgets.QApplication([])
        window = self.window = QtWidgets.QMainWindow()
        window.setCentralWidget(QtWidgets.QTreeWidget())
        window.setStyleSheet("QDoubleSpinBox { padding: 1px; } QComboBox { padding: 1px; }")  # as the theme does
        params = types.SimpleNamespace(GetBool=lambda _key, default: default,
                                       GetInt=lambda _key, default: default)
        foam_app, gui = sys.modules['FoamApp'], sys.modules['FoamGui']
        for item in (
                patch.object(foam_app, 'ActiveDocument', types.SimpleNamespace(Name='Doc')),
                patch.object(foam_app, 'ParamGet', lambda _: params, create=True),
                patch.object(foam_app, 'Console', types.SimpleNamespace(
                    PrintError=lambda _: None, PrintWarning=lambda _: None), create=True),
                patch.object(gui, 'getMainWindow', lambda: window, create=True),
                patch.object(gui, 'activeDocument', lambda: types.SimpleNamespace(
                    getInEdit=lambda: None), create=True),
                patch.object(gui, 'Selection', types.SimpleNamespace(
                    getSelectionEx=lambda: []), create=True),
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
        if options_host._ESCAPE_FILTER[0] is None:  # show_options installs it; it must not outlive these stubs
            self.addCleanup(self._drop_escape_filter)

    def _drop_escape_filter(self):
        if options_host._ESCAPE_FILTER[0] is not None:
            event_dispatch.remove(self.app, options_host._ESCAPE_FILTER[0])  # BUG-2662: registered with the dispatcher
            options_host._ESCAPE_FILTER[0] = None

    def test_no_polished_widget_is_moved_while_the_panel_is_built(self):
        QtCore, QtWidgets = self.QtCore, self.QtWidgets
        moved = []

        class Watch(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                if (event.type() == QtCore.QEvent.ParentChange and isinstance(watched, QtWidgets.QWidget)
                        and watched.testAttribute(QtCore.Qt.WA_WState_Polished)):
                    moved.append("%s %s" % (type(watched).__name__, watched.accessibleName()))
                return False

        watch = Watch()
        self.app.installEventFilter(watch)
        try:
            dock = options_host.show_options('Move', 'Move Face', _move_face_fields(), lambda values: None,
                                             preview=lambda values: None)
        finally:
            self.app.removeEventFilter(watch)
        self.addCleanup(options_host._dispose_existing)
        self.assertIsNotNone(dock)
        self.assertEqual(moved, [], "polished widgets moved (each is polished again with its children)")

    def test_the_panel_keeps_its_shape(self):
        QtWidgets = self.QtWidgets
        dock = options_host.show_options('Move', 'Move Face', _move_face_fields(), lambda values: None,
                                         preview=lambda values: None)
        self.addCleanup(options_host._dispose_existing)
        container = dock.widget()
        scroll = dock.findChild(QtWidgets.QScrollArea)
        self.assertIs(scroll.parentWidget(), container)
        body = scroll.widget()
        self.assertIs(body.parentWidget(), scroll.viewport())
        repeat = next(b for b in container.findChildren(QtWidgets.QCheckBox) if b.text() == "Keep tool open")
        self.assertIs(repeat.parentWidget(), container)  # footer stays outside the scrolled body
        self.assertFalse(body.isAncestorOf(repeat))
        for name, (widget, units) in dock._foamcad_fields.items():
            self.assertTrue(body.isAncestorOf(widget), name)
            self.assertEqual(widget.focusPolicy(), self.QtCore.Qt.StrongFocus, name)
            self.assertGreaterEqual(widget.minimumHeight(), widget.sizeHint().height(), name)
            if units is not None:  # value + unit share one row widget
                self.assertIs(units.parentWidget(), widget.parentWidget(), name)
                self.assertEqual(units.accessibleName(), widget.accessibleName() + " unit", name)
        anchor = dock._foamcad_fields["anchor_x"][0]
        self.assertFalse(anchor.isVisibleTo(dock))  # grouped rows start folded
        self.assertEqual(dock._foamcad_fields["distance"][1].currentText(), "mm")

    def test_a_finished_background_commit_clears_working_from_a_form_that_stays_open(self):
        """BUG-3213: Done hands the command to a worker ("Working in the background..."); once it commits, a form
        kept open (a double-clicked tool, OD-1) says what the commit did instead of still claiming to work."""
        QtWidgets = self.QtWidgets
        stays = patch.object(options_host, '_STAYS_OPEN', [True])
        stays.start()
        self.addCleanup(stays.stop)
        receipt = types.SimpleNamespace(done=False, result=None, callbacks=[])
        receipt.add_done_callback = receipt.callbacks.append
        accepts = patch.object(options_host, 'card_accepts_input', lambda closed, _document: not closed)
        accepts.start()
        self.addCleanup(accepts.stop)
        dock = options_host.show_options('Move', 'Move Face', _move_face_fields(), lambda values: receipt)
        self.addCleanup(options_host._dispose_existing)
        status = dock.findChild(QtWidgets.QLabel, 'FoamCADOptionsStatus')
        dock._foamcad_apply_button.click()
        self.app.processEvents()
        self.assertIn('background', status.text())
        receipt.done, receipt.result = True, types.SimpleNamespace(
            status=types.SimpleNamespace(value='COMMITTED'), succeeded=True, needs_review=False,
            message='Imported 1 sketch', warnings=(), artifacts=())
        for callback in receipt.callbacks:
            callback(receipt)
        self.app.processEvents()
        self.assertTrue(dock.isVisible())
        # BUG-4324: a form kept open leads with its kept-open line, then the commit's own report.
        self.assertIn('Imported 1 sketch', status.text())
        self.assertNotIn('background', status.text())


    def test_text_that_is_not_a_value_is_refused_whatever_takes_the_focus(self):
        """BUG-3263: a spin box reverts typed text to its last value on every focus-out. Leaving 'abc' in Move's
        distance when the window lost activation (or a popup opened) skipped the check, so the text went back
        to the old number with no reason shown and Enter then committed it."""
        QtCore, QtWidgets = self.QtCore, self.QtWidgets
        from PySide6 import QtGui
        for reason in (QtCore.Qt.ActiveWindowFocusReason, QtCore.Qt.PopupFocusReason, QtCore.Qt.MouseFocusReason):
            dock = options_host.show_options('Move', 'Move Face', _move_face_fields(), lambda values: None,
                                             preview=lambda values: None)
            self.addCleanup(options_host._dispose_existing)
            box = dock._foamcad_fields["distance"][0]
            box.lineEdit().setText("abc")
            QtWidgets.QApplication.sendEvent(box, QtGui.QFocusEvent(QtCore.QEvent.FocusOut, reason))
            self.app.processEvents()
            note = dock.findChild(QtWidgets.QLabel, "FoamCADFieldError_distance")
            self.assertIsNotNone(note, reason)
            self.assertIn("abc", note.text(), reason)
            self.assertEqual(box.value(), 5.0, reason)  # the last valid value stays
            status = dock.findChild(QtWidgets.QLabel, 'FoamCADOptionsStatus')
            self.assertTrue(status.text().startswith("Distance:"), (reason, status.text()))
            options_host._dispose_existing()
            self.app.processEvents()

if __name__ == '__main__':
    unittest.main()
