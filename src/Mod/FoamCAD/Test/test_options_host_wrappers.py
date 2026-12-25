# SPDX-License-Identifier: LGPL-2.1-or-later
"""Closing a tool or a preview must not leave Python objects behind (BUG-200).

The §17 edit/preview/cancel soak retained 8 QLineEdit wrappers per Edit Surface
cycle: ``_track_user_edits`` connected ``textEdited`` on each spin box's
internal QLineEdit, and PySide keeps the wrapper of a Qt-created child whose
signal was connected alive after the C++ widget is deleted. It also kept one
ChangeEpoch entry per temporary preview document.
"""

import gc
import os
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import options_host, preview_jobs  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _qt(test):
    try:
        import PySide6
        import shiboken6
        from PySide6 import QtCore, QtWidgets
    except ImportError:
        test.skipTest('PySide6 is not available')
    if 'PySide' not in sys.modules:  # BUG-2453: the alias is this test's, not every later module's
        sys.modules['PySide'] = PySide6
        test.addCleanup(sys.modules.pop, 'PySide', None)
    app = QtWidgets.QApplication.instance()
    if app is None:
        with patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):  # BUG-2452: only while it is created
            app = QtWidgets.QApplication([])
    return QtCore, QtWidgets, shiboken6, app


class SpinBoxTrackingTests(unittest.TestCase):

    def setUp(self):
        self.QtCore, self.QtWidgets, self.shiboken, self.app = _qt(self)

    def dead_line_edits(self):
        gc.collect()
        return sum(1 for o in gc.get_objects()
                   if isinstance(o, self.QtWidgets.QLineEdit) and not self.shiboken.isValid(o))

    def flush_deletes(self):
        self.QtCore.QCoreApplication.sendPostedEvents(None, self.QtCore.QEvent.DeferredDelete)
        self.app.processEvents()

    def test_closing_a_form_leaves_no_line_edit_wrapper(self):
        # Widgets earlier tests left for deleteLater must die before the
        # baseline, or their wrappers count against this form.
        self.flush_deletes()
        before = self.dead_line_edits()
        for _ in range(3):
            host = self.QtWidgets.QWidget()
            edited = set()
            for index, kind in enumerate((self.QtWidgets.QDoubleSpinBox, self.QtWidgets.QSpinBox) * 4):
                options_host._track_user_edits(kind(host), 'f%d' % index, edited)
            host.setParent(None)
            host.deleteLater()
            self.QtCore.QCoreApplication.sendPostedEvents(None, self.QtCore.QEvent.DeferredDelete)
            self.app.processEvents()
        self.assertEqual(self.dead_line_edits() - before, 0)

    def test_typed_text_is_an_edit_and_a_command_sync_is_not(self):
        window = self.QtWidgets.QWidget()
        layout = self.QtWidgets.QVBoxLayout(window)
        spin = self.QtWidgets.QDoubleSpinBox(window)
        other = self.QtWidgets.QLineEdit(window)
        layout.addWidget(spin)
        layout.addWidget(other)
        window.show()
        self.addCleanup(window.close)
        edited = set()
        options_host._track_user_edits(spin, 'distance', edited)
        other.setFocus()
        self.app.processEvents()
        spin.setValue(3.0)  # a command's own sync: no focus
        self.assertEqual(edited, set())
        spin.setFocus()
        self.app.processEvents()
        if not spin.hasFocus():
            self.skipTest('the offscreen platform gave the spin box no focus')
        spin.lineEdit().selectAll()
        from PySide6.QtTest import QTest
        QTest.keyClicks(spin, '7')  # typed, not yet interpreted
        self.assertEqual(edited, {'distance'})

    def test_typed_text_is_an_edit_while_no_window_is_active(self):
        """BUG-4927: Qt names no focus widget then; the window's own one has the keyboard."""
        window = self.QtWidgets.QWidget()  # never shown, so never active
        spin, other = self.QtWidgets.QDoubleSpinBox(window), self.QtWidgets.QDoubleSpinBox(window)
        self.addCleanup(window.close)
        edited = set()
        options_host._track_user_edits(spin, 'distance', edited)
        options_host._track_user_edits(other, 'angle', edited)
        with patch.object(self.QtWidgets.QApplication, 'focusWidget', staticmethod(lambda: None)):
            spin.setFocus()
            other.setValue(3.0)  # a command's own sync
            self.assertEqual(edited, set())
            spin.lineEdit().setText('7')
        self.assertEqual(edited, {'distance'})


class ChangeEpochTests(unittest.TestCase):

    def test_closed_documents_are_dropped(self):
        epoch = preview_jobs.ChangeEpoch()
        for index in range(5):
            document = types.SimpleNamespace(Name='preview%d' % index)
            epoch.slotCreatedDocument(document)
            epoch.slotChangedObject(types.SimpleNamespace(Document=document, Name='Body'), 'Shape')
            epoch.slotDeletedDocument(document)
        self.assertEqual((epoch.epochs, epoch.reasons), ({}, {}))

    def test_every_change_moves_the_epoch_and_a_new_document_never_reuses_one(self):
        epoch = preview_jobs.ChangeEpoch()
        model = types.SimpleNamespace(Name='model')
        seen = [epoch.value(model)]
        for event in (epoch.slotRecomputedDocument, epoch.slotUndoDocument, epoch.slotRedoDocument):
            event(model)
            seen.append(epoch.value(model))
        self.assertEqual(len(set(seen)), len(seen))
        epoch.slotDeletedDocument(model)
        epoch.slotCreatedDocument(model)  # a new document at the closed one's id()
        self.assertNotIn(epoch.value(model), seen)



class SharedFilterClassTests(unittest.TestCase):
    """BUG-215: an event filter must not define a Qt subclass per call.

    PySide 6.8 never drops a deleted Python subclass of a Qt class from the
    base's subclass registry, so each per-call class left one entry for the
    session (BUG-204). Every filter now shares options_host's class.
    """

    FILES = ('commands.py', 'commands_gp7.py', 'commands_surface.py', 'pick_list.py',
             'sketch_fillet.py', 'toolguides.py')

    def setUp(self):
        self.QtCore, self.QtWidgets, _, self.app = _qt(self)
        from Gui import pick_list
        self.pick_list = pick_list

    def make_filters(self, host):
        chip = types.SimpleNamespace(frame=self.QtWidgets.QWidget(host), drag=None)
        spin = self.QtWidgets.QDoubleSpinBox(host)
        return [self.pick_list._grip_filter(chip),
                self.pick_list._scrub_filter(self.QtWidgets.QLabel(host), spin),
                self.pick_list._enter_filter(lambda: None)]

    def test_calls_add_no_qobject_subclass(self):
        host = self.QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        alive = self.make_filters(host)  # the shared class exists from here
        before = len(self.QtCore.QObject.__subclasses__())
        for _ in range(20):
            alive += self.make_filters(host)  # kept alive: a per-call class would stay listed
        self.assertEqual(len(self.QtCore.QObject.__subclasses__()), before)
        self.assertEqual({type(item) for item in alive}, {options_host._FILTER_CLASS[0]})

    def test_filters_keep_their_behaviour(self):
        QtCore, QtWidgets = self.QtCore, self.QtWidgets
        from PySide6 import QtGui
        host = QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        applied = []
        enter = self.pick_list._enter_filter(lambda: applied.append(True))
        target = QtWidgets.QWidget(host)
        target.installEventFilter(enter)
        press = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Return, QtCore.Qt.NoModifier)
        other = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_A, QtCore.Qt.NoModifier)
        self.assertTrue(enter.eventFilter(target, press))
        self.assertFalse(enter.eventFilter(target, other))
        self.app.processEvents()
        self.assertEqual(applied, [True])

        def mouse(kind, x, button=QtCore.Qt.LeftButton):
            point = QtCore.QPointF(x, 0)
            return QtGui.QMouseEvent(kind, point, point, button, button, QtCore.Qt.NoModifier)

        spin = QtWidgets.QDoubleSpinBox(host)
        spin.setRange(-100, 100)
        spin.setSingleStep(0.5)
        handle = QtWidgets.QLabel(host)
        scrub = self.pick_list._scrub_filter(handle, spin)
        self.assertIs(scrub.parent(), handle)
        self.assertFalse(scrub.eventFilter(handle, mouse(QtCore.QEvent.MouseMove, 10)))
        self.assertTrue(scrub.eventFilter(handle, mouse(QtCore.QEvent.MouseButtonPress, 10)))
        self.assertTrue(scrub.eventFilter(handle, mouse(QtCore.QEvent.MouseMove, 14)))
        self.assertAlmostEqual(spin.value(), 2.0)
        self.assertTrue(scrub.eventFilter(handle, mouse(QtCore.QEvent.MouseButtonRelease, 14)))
        self.assertFalse(scrub.eventFilter(handle, mouse(QtCore.QEvent.MouseMove, 30)))

        chip = types.SimpleNamespace(frame=QtWidgets.QWidget(host), drag=None, offset=None)
        chip.frame.move(5, 5)
        grip = self.pick_list._grip_filter(chip)
        self.assertIs(grip.parent(), chip.frame)
        self.assertTrue(grip.eventFilter(chip.frame, mouse(QtCore.QEvent.MouseButtonPress, 0)))
        self.assertTrue(grip.eventFilter(chip.frame, mouse(QtCore.QEvent.MouseMove, 7)))
        self.assertEqual((chip.frame.x(), chip.frame.y()), (12, 5))
        self.assertTrue(grip.eventFilter(chip.frame, mouse(QtCore.QEvent.MouseButtonRelease, 7)))
        self.assertIsNone(chip.drag)
        self.assertFalse(grip.eventFilter(chip.frame, mouse(QtCore.QEvent.MouseMove, 20)))

    def test_no_qt_subclass_is_defined_inside_a_function(self):
        import ast
        gui = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'Gui')
        found = []
        for name in self.FILES:
            with open(os.path.join(gui, name), encoding='utf-8') as handle:
                tree = ast.parse(handle.read())
            for function in ast.walk(tree):
                if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for node in ast.walk(function):
                    if isinstance(node, ast.ClassDef) and any(
                            ast.unparse(base).startswith(('QtCore.', 'QtWidgets.', 'QtGui.'))
                            for base in node.bases):
                        found.append('%s:%d %s' % (name, node.lineno, node.name))
        self.assertEqual(found, [])


class FileDialogNativePreferenceTests(unittest.TestCase):
    """BUG-3002: file_dialog follows Preferences > General > Dialog "DontUseNativeDialog", as the core file dialog
    does; the static QFileDialog calls ignored it, so the harness (and a user who turned it on) got a native dialog."""

    def run_dialog(self, mode, preference, input_enabled=False):
        """The options a static call got (None without any), or "qt" when FoamCAD's own Qt dialog was used."""
        calls = []

        class Dialog:
            class Option:
                DontUseNativeDialog = 0x10
                ShowDirsOnly = 0x1

            @staticmethod
            def _record(name, *args, **kwargs):
                calls.append((name, args, kwargs))
                return ("", "") if name != "getExistingDirectory" else ""

            getSaveFileName = staticmethod(lambda *a, **k: Dialog._record("getSaveFileName", *a, **k))
            getOpenFileName = staticmethod(lambda *a, **k: Dialog._record("getOpenFileName", *a, **k))
            getOpenFileNames = staticmethod(lambda *a, **k: (([], "") if calls.append(("getOpenFileNames", a, k))
                                                             is None else None))
            getExistingDirectory = staticmethod(lambda *a, **k: Dialog._record("getExistingDirectory", *a, **k))

        widgets = types.SimpleNamespace(QFileDialog=Dialog)

        class Group:
            def GetBool(self, key, default=False):
                return preference if key == "DontUseNativeDialog" else default

            def GetString(self, key, default=""):
                return ""

        def qt_dialog(_widgets, mode_, *_args):
            calls.append(("qt", mode_, {}))
            return ([] if mode_ == "open_many" else ""), ""

        with patch.object(options_host, "_qt", lambda: (None, None, widgets)),                 patch.object(options_host.FoamApp, "ParamGet", lambda group: Group(), create=True),                 patch.object(options_host, "_input_enabled", lambda: input_enabled),                 patch.object(options_host, "_qt_file_dialog", qt_dialog),                 patch.object(options_host, "default_dialog_folder", lambda: ""):  # BUG-4440: Qt + profile
            options_host.file_dialog(mode, None, "Caption", "STEP (*.step)")
        self.assertEqual(len(calls), 1)
        return "qt" if calls[0][0] == "qt" else calls[0][2].get("options")

    def test_the_preference_turns_the_native_dialog_off_in_every_mode(self):
        for mode in ("open", "open_many", "save", "folder"):
            self.assertEqual(self.run_dialog(mode, True), "qt", mode)

    def test_without_the_preference_the_platform_dialog_is_kept(self):
        for mode in ("open", "save", "folder"):
            self.assertIsNone(self.run_dialog(mode, False), mode)

    def test_a_window_driven_by_the_input_tools_gets_the_qt_dialog_in_every_mode(self):
        """BUG-3348/3370/3385/3403: with FOAMCAD_MCP_INPUT=1 the native dialog held every input call until the
        session watchdog; the Qt dialog is one the input tools can type into and press."""
        for mode in ("open", "open_many", "save", "folder"):
            self.assertEqual(self.run_dialog(mode, False, input_enabled=True), "qt", mode)

    def test_the_choice(self):
        self.assertFalse(options_host.qt_file_dialog_wanted(False, False))
        self.assertTrue(options_host.qt_file_dialog_wanted(True, False))
        self.assertTrue(options_host.qt_file_dialog_wanted(False, True))

    def test_input_enabled_reads_the_opt_in(self):
        with patch.dict(os.environ, {"FOAMCAD_MCP_INPUT": "1"}):
            self.assertTrue(options_host._input_enabled())
        with patch.dict(os.environ, {"FOAMCAD_MCP_INPUT": ""}):
            self.assertFalse(options_host._input_enabled())


class DocumentLeftTests(unittest.TestCase):
    """BUG-5047: what a dialog was asked for is not done in another document, or in none."""

    def ask(self, mode, after, **more):
        """The answer of file_dialog when *after* is the active document once the dialog closed, and the messages."""
        said, app = [], types.SimpleNamespace(ActiveDocument="before")

        def dialog(mode_, *_args, with_filter=False, **_more):
            app.ActiveDocument = after
            chosen = ["a.step"] if mode_ == "open_many" else "a.step"
            return (chosen, "STEP") if with_filter else chosen

        with patch.object(options_host, "FoamApp", app), patch.object(options_host, "_file_dialog", dialog), \
                patch("Gui.statusbar.say", lambda text, ms=0: said.append(text)):
            return options_host.file_dialog(mode, None, "Caption", **more), said

    def test_the_same_document_keeps_the_answer(self):
        self.assertEqual(self.ask("open", "before"), ("a.step", []))

    def test_a_document_gone_or_another_one_is_a_cancel_that_is_said(self):
        for after in (None, "other"):
            for mode, nothing in (("open", ""), ("save", ""), ("folder", ""), ("open_many", [])):
                chosen, said = self.ask(mode, after)
                self.assertEqual((chosen, len(said)), (nothing, 1), (mode, after))
            self.assertEqual(self.ask("open", after, with_filter=True)[0], ("", ""))

    def test_a_file_that_is_not_for_the_document_is_kept(self):
        self.assertEqual(self.ask("save", None, any_document=True), ("a.step", []))


class QtFileDialogTests(unittest.TestCase):
    """BUG-3348/3370/3385/3403: FoamCAD's Qt file dialog is named, modal, never native, in the mode asked for."""

    def setUp(self):
        self.QtCore, self.QtWidgets, _shiboken, self.app = _qt(self)

    def run_mode(self, mode, accept=True, pick=("C:/tmp/a.step",)):
        QtWidgets, seen = self.QtWidgets, {}

        class Dialog(QtWidgets.QFileDialog):
            def exec(self):  # noqa: A003 - Qt override: answer instead of waiting for a person
                seen.update(name=self.objectName(), native=not self.testOption(self.Option.DontUseNativeDialog),
                            file_mode=self.fileMode(), accept_mode=self.acceptMode(), title=self.windowTitle(),
                            dirs_only=self.testOption(self.Option.ShowDirsOnly))
                return QtWidgets.QDialog.DialogCode.Accepted if accept else QtWidgets.QDialog.DialogCode.Rejected

            def selectedFiles(self):  # noqa: N802 - Qt override
                return list(pick)

        widgets = types.SimpleNamespace(QFileDialog=Dialog, QDialog=QtWidgets.QDialog)
        chosen = options_host._qt_file_dialog(widgets, mode, None, "Caption", "", "STEP (*.step)")
        return chosen, seen

    def test_every_mode(self):
        Q = self.QtWidgets.QFileDialog
        (path, selected), seen = self.run_mode("open")
        self.assertEqual((path, seen["name"], seen["native"], seen["file_mode"], seen["title"]),
                         ("C:/tmp/a.step", options_host.FILE_DIALOG_NAME, False, Q.FileMode.ExistingFile, "Caption"))
        self.assertEqual(selected, "STEP (*.step)")
        (paths, _), seen = self.run_mode("open_many", pick=("C:/a.step", "C:/b.step"))
        self.assertEqual((paths, seen["file_mode"]), (["C:/a.step", "C:/b.step"], Q.FileMode.ExistingFiles))
        (path, _), seen = self.run_mode("save")
        self.assertEqual((seen["file_mode"], seen["accept_mode"]), (Q.FileMode.AnyFile, Q.AcceptMode.AcceptSave))
        (path, selected), seen = self.run_mode("folder", pick=("C:/tmp",))
        self.assertEqual((path, selected, seen["file_mode"], seen["dirs_only"]),
                         ("C:/tmp", "", Q.FileMode.Directory, True))

    def test_cancel(self):
        self.assertEqual(self.run_mode("open", accept=False)[0], ("", ""))
        self.assertEqual(self.run_mode("open_many", accept=False)[0], ([], ""))


if __name__ == '__main__':
    unittest.main()


class PreviewWordsTests(unittest.TestCase):
    """D-B048-13: opening a tool whose preview would change nothing does not say "Not applied"."""

    def test_an_unchanged_preview_says_the_preview_shows_no_change(self):
        text = options_host.preview_words("Not applied: Nothing to change -- the result would be identical to Plate")
        self.assertEqual(text, "The preview shows no change: Nothing to change -- the result would be identical "
                               "to Plate")

    def test_other_refusals_keep_their_words(self):
        self.assertEqual(options_host.preview_words("Not applied: the face is not planar"),
                         "Not applied: the face is not planar")


class ToolmodeTitleTests(unittest.TestCase):
    """D-B048-11: the targeting panel of an armed tool carries the tool's own name, not its family."""

    def test_the_title_is_the_prompt_head(self):
        mode = types.SimpleNamespace(tool_id="Repair", prompt="Fix All — pick the body to repair")
        self.assertEqual(options_host.toolmode_title(mode), "Fix All")
