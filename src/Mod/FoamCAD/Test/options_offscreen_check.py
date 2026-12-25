"""Real Qt widgets in an isolated offscreen process; never controls the desktop."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import os
import sys
import types
from pathlib import Path
import unittest
from unittest import mock
from unittest.mock import patch
from PySide6 import QtCore, QtGui, QtWidgets, QtTest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2452 / BUG-2453: importing this file (test_manipulator_offscreen does, so unit discovery does) changes
# nothing process-wide. start() makes the QApplication on the offscreen platform -- QT_QPA_PLATFORM is set only
# while it is created -- and puts the PySide / FoamApp / FoamGui stand-ins into sys.modules; stop() takes them
# out again. The stand-ins are also in place while this file imports the Gui modules under test.
_STUBS = ModuleStubs({'PySide': types.SimpleNamespace(QtCore=QtCore, QtGui=QtGui, QtWidgets=QtWidgets),
                      'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})
app = window = None
document = types.SimpleNamespace(Name='OffscreenDocument')  # named and listed: BUG-2456 drops input for a closed document
# GetInt: options_host reads the Units UserSchema for a length field's starting unit (wave D).
params = types.SimpleNamespace(GetBool=lambda _key, default: default, GetInt=lambda _key, default: default)


def _stub(name, **attributes):
    """Set stub attributes on `name` without replacing the module object.

    Rebinding `sys.modules[name]` to a fresh object is invisible to any module
    that has already done `import FoamApp`: that module's global still points at
    the old object, so nothing set here ever reaches it. Under `unittest
    discover` this file is imported (as a fixture, by
    `test_manipulator_offscreen`) after `test_document_commands` has installed
    its own stub and `Gui.commands_document` has bound it -- and three of that
    module's assertions then failed, because the test set
    `__foamcad_capabilities__` on the new module while the code under test read
    the old one. Each passed standalone, which is what made it look like a
    product fault. Mutate in place so module identity stays stable process-wide.
    """
    module = sys.modules[name]  # while _STUBS is installed: this file's stand-in, or the module already loaded
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


def _open_documents():
    """FoamApp.listDocuments: the active document is the open one (options_host.card_accepts_input, BUG-2456)."""
    active = getattr(sys.modules['FoamApp'], 'ActiveDocument', None)
    return {active.Name: active} if hasattr(active, 'Name') else {}


def _stub_foamcad():
    _stub('FoamApp', ActiveDocument=document, ParamGet=lambda _: params,
          Console=types.SimpleNamespace(PrintError=lambda _: None, PrintLog=lambda _: None,
                                        PrintWarning=lambda _: None),
          listDocuments=_open_documents)
    _stub('FoamGui', getMainWindow=lambda: window,
          activeDocument=lambda: types.SimpleNamespace(getInEdit=lambda: None),
          Selection=types.SimpleNamespace(getSelectionEx=lambda: []))


def start():
    """Before the cases run (setUpModule here and in the modules that use this file as their fixture)."""
    global app, window
    _STUBS.install()
    if window is None:
        app = QtWidgets.QApplication.instance()
        if app is None:
            with mock.patch.dict(os.environ, {'QT_QPA_PLATFORM': 'offscreen'}):
                app = QtWidgets.QApplication([])
        window = QtWidgets.QMainWindow()
    _stub_foamcad()


def _stop_job_host():
    """BUG-4004: a tool with a preview primes the scheduler's preview lane, which under FoamCADCmd starts the real
    JobHost pool (four worker processes and a 250 ms warmer). Nothing quits a QApplication here, so the GUI's
    aboutToQuit shutdown never runs: stop the pool this process started, as quitting the GUI does."""
    job_host = sys.modules.get('Gui.job_host')
    holder = getattr(job_host, '_HOST', None)
    if holder and holder[0] is not None and holder[0].pool is not None:
        try:
            holder[0].shutdown()
        finally:
            holder[0] = None


def stop():
    _stop_job_host()
    _STUBS.remove()


with _STUBS:
    _stub_foamcad()
    from Gui import options_host
    from Gui import preview
setUpModule, tearDownModule = start, stop


class OptionsWidgetTests(unittest.TestCase):
    def setUp(self):
        window.resize(900, 600)
        window.show()
        app.processEvents()

    def tearDown(self):
        options_host._dispose_existing()
        app.processEvents()

    def form(self, tool='Box', preview_callback=None):
        fields = tuple(options_host.OptionField('d' + str(i), 'Dimension ' + str(i), default=10)
                       for i in range(20))
        dock = options_host.show_options(tool, tool, fields, lambda _: None, preview=preview_callback)
        app.processEvents()
        return dock

    def test_footer_visible_when_long_form_scrolls(self):
        dock = self.form()
        dock.setFloating(True)
        dock.resize(300, 320)
        app.processEvents()
        button = dock._foamcad_apply_button
        before = button.mapTo(dock, QtCore.QPoint())
        scroll = dock.findChild(QtWidgets.QScrollArea)
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
        app.processEvents()
        self.assertTrue(button.isVisible())
        self.assertEqual(button.mapTo(dock, QtCore.QPoint()), before)
        self.assertTrue(dock.rect().contains(button.mapTo(dock, button.rect().bottomRight())))

    def test_long_move_form_keeps_style_height_and_scrolls(self):
        fields = tuple(options_host.OptionField('position_' + axis,
                      'Position ' + axis.upper(), default=0) for axis in 'xyz')
        fields += (options_host.OptionField('rotation', 'Rotate by', 'angle', 0),
                   options_host.OptionField('axis', 'About axis', 'choice', 'Z', ('X', 'Y', 'Z')),
                   options_host.OptionField('frame', 'Frame', 'choice', 'Local',
                                            ('Local', 'World', 'Reference')),
                   options_host.OptionField('reference', 'Reference object', 'choice', 'Box',
                                            ('Box', 'Cylinder')))
        fields += tuple(options_host.OptionField('anchor_' + axis,
                      'Anchor offset ' + axis.upper(), default=0) for axis in 'xyz')
        dock = options_host.show_options('Move', 'Move Component', fields, lambda _: None,
                                         instructions='Choose Local, World, or Reference frame.')
        dock.setFloating(True)
        dock.resize(300, 350)
        app.processEvents()
        scroll = dock.findChild(QtWidgets.QScrollArea)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        body = scroll.widget()
        row_rects = []
        for field in fields:
            labels = [label for label in body.findChildren(QtWidgets.QLabel)
                      if label.text() == field.label]
            self.assertEqual(len(labels), 1, field.label)
            label = labels[0]
            widget, units = dock._foamcad_fields[field.name]
            label_rect = QtCore.QRect(label.mapTo(body, QtCore.QPoint()), label.size())
            field_rect = QtCore.QRect(widget.mapTo(body, QtCore.QPoint()), widget.size())
            if units is not None:
                field_rect = field_rect.united(QtCore.QRect(
                    units.mapTo(body, QtCore.QPoint()), units.size()))
            self.assertFalse(label_rect.intersects(field_rect), field.label)
            row_rects.append((field.label, label_rect, field_rect))
        for (_name, _label, previous), (next_name, next_label, _field) in zip(
                row_rects, row_rects[1:]):
            self.assertFalse(previous.intersects(next_label), next_name)
        for widget, units in dock._foamcad_fields.values():
            for control in (widget, units):
                if control is not None:
                    self.assertGreaterEqual(control.height(), control.sizeHint().height())

    def test_unfocused_wheel_keeps_dimension_and_unit(self):
        dock = self.form()
        spin, units = dock._foamcad_fields['d0']
        dock._foamcad_apply_button.setFocus()
        app.processEvents()
        before = (spin.value(), units.currentText())
        for widget in (spin, units):
            event = QtGui.QWheelEvent(QtCore.QPointF(3, 3), QtCore.QPointF(3, 3),
                QtCore.QPoint(), QtCore.QPoint(0, 120), QtCore.Qt.NoButton,
                QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
            app.sendEvent(widget, event)
        self.assertEqual((spin.value(), units.currentText()), before)

    def test_tool_replacement_keeps_new_active_tool(self):
        self.form('Box')
        self.form('Pull')
        self.assertEqual(options_host.active_tool(), 'Pull')

    def test_preview_reentrant_document_switch_does_not_close_form(self):
        def staged(_):
            sys.modules['FoamApp'].ActiveDocument = object()
            QtTest.QTest.qWait(250)
            sys.modules['FoamApp'].ActiveDocument = document
            return None
        dock = self.form(preview_callback=staged)
        dock._foamcad_preview()
        self.assertTrue(dock.isVisible())
        self.assertEqual(options_host.active_tool(), 'Box')

    def test_save_callback_restores_overlay_before_persist(self):
        from Gui.history_observer import HistoryObserver
        events = []
        observer = HistoryObserver(lambda _: None, take_snapshot=lambda _: None,
            persist=lambda _: events.append('persist'), before_save=lambda: events.append('clear'))
        observer.reconcile = lambda *_: events.append('reconcile')
        observer.slotStartSaveDocument(document)
        self.assertEqual(events[0], 'clear')
        self.assertEqual(events[-1], 'persist')

    def test_drawing_cancel_discards_only_new_empty_draft_and_restores_camera(self):
        from Gui import draw_session
        editing = [None]
        changes = []
        draft = types.SimpleNamespace(GeometryCount=0, ConstraintCount=0, InList=[])
        doc = types.SimpleNamespace(Name='DraftDocument', getObject=lambda _: draft)
        view = types.SimpleNamespace(getCamera=lambda: 'original camera',
                                    setCamera=lambda value: changes.append(value))
        def enter(name):
            editing[0] = name
            return True
        gui = types.SimpleNamespace(getInEdit=lambda: editing[0], setEdit=enter, activeView=lambda: view)
        fake_ribbon = types.SimpleNamespace(_face_the_sketch=lambda _: None)
        # BUG-3256: _discard asks Gui.commands for the document's session (no facade here: the discard step runs)
        fake_commands = types.SimpleNamespace(invoke=lambda operation, **args: changes.append((operation, args)),
                                              session=lambda _document: None)
        with patch_modules({'Gui.ribbon': fake_ribbon, 'Gui.commands': fake_commands}), \
             patch.object(sys.modules['FoamGui'], 'getDocument', lambda _: gui, create=True), \
             patch.object(sys.modules['FoamApp'], 'getDocument', lambda _: doc, create=True), \
             patch.object(sys.modules['FoamApp'], 'ActiveDocument', doc):
            draw_session.begin(doc, 'Draft', created=True)
            editing[0] = None
            QtTest.QTest.qWait(200)
        self.assertEqual(changes, ['original camera', ('CAD.SKETCH.DISCARD_EMPTY', {'object': 'Draft'})])


def main():
    """Run the cases and report them the way the evidence runner reads results.

    ``unittest.main()`` under ``__main__`` never fired here: the release runner
    executes a check through an .FCMacro wrapper with ``run_name`` set to the
    module stem, so this file imported its widgets and then did nothing. The
    runner scored it 0 pass / 0 fail -- a check that looked present and proved
    nothing. Reporting [PASS]/[FAIL] per case is what makes that failure mode
    impossible to repeat: a case that does not run has no line.
    """
    start()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(OptionsWidgetTests)
    # Collect the ids before running: TextTestRunner drops each case from the
    # suite as it finishes, so iterating afterwards yields None.
    names = [case.id() for case in suite]
    try:
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=0).run(suite)
    finally:
        stop()  # BUG-4004: the worker pool the cases started
    bad = {case.id() for case, _ in result.failures + result.errors}
    for name in names:
        print('  %s %s' % ('[PASS]' if name not in bad else '[FAIL]',
                           name.split('.')[-1]), flush=True)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
