# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 0 lane C: the GUI input tools' delivery (Gui/input_tools.py) on real Qt widgets, offscreen.

One case per row the PLAN-023A audit found in the tools (A4-tools recheck):
BUG-2917 a line break (or any non-ASCII character) in input_keys text= aborted FoamCAD in QTest.keyClicks;
BUG-2918 a click that opens a modal dialog left _HELD on the clicked button, so the next pointer call was refused
as outside the dialog; BUG-2919 the completer list of a file-name field hid the dialog's buttons from item=;
BUG-2920 deleted wrappers raised in _chain/_focus_target; BUG-2921 item= picked a same-named row of another
document; BUG-2922 the view tools left another document active; BUG-2923 a native dialog is reported, not
typed into; BUG-2924 a simulated press gives focus by Qt's own rule; BUG-2925 the startup splash is not painted
into a window screenshot. `Test/mcp_input_gui_check.py` runs the same rows in a live FoamCAD window.
"""
import os
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs

from _module_stubs import patch_modules  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.agent.input_tools import text_runs, validate  # noqa: E402

try:
    import PySide6  # noqa: F401
    from PySide6 import QtCore, QtTest, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


class TextRunsTests(unittest.TestCase):
    """BUG-2917, pure: line breaks and tabs in text are keys, other control characters are refused."""

    def test_line_breaks_and_tabs_are_keys(self):
        self.assertEqual(text_runs("x\ny"), [("text", "x"), ("key", "Return"), ("text", "y")])
        self.assertEqual(text_runs("a\r\nb\rc"), [("text", "a"), ("key", "Return"), ("text", "b"), ("key", "Return"),
                                                  ("text", "c")])
        self.assertEqual(text_runs("\tz\n"), [("key", "Tab"), ("text", "z"), ("key", "Return")])
        self.assertEqual(text_runs("12 °C é"), [("text", "12 °C é")])

    def test_other_control_characters_are_refused(self):
        validate("input_keys", {"text": "line 1\nline 2\ttab"})
        for bad in ("a\x1bb", "\x00", "x\x08"):
            with self.assertRaises(CadApiError) as caught:
                validate("input_keys", {"text": bad})
            self.assertIn("control characters", str(caught.exception))


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        self.tools._HELD.update(receiver=None, button=None)
        self.windows = []
        fallback = QtWidgets.QWidget()  # FoamCAD's main window, where a key goes when no window is active
        self.addCleanup(fallback.deleteLater)
        patcher = mock.patch.object(self.tools, "_window", return_value=fallback)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        for window in self.windows:
            try:
                window.close()
                window.deleteLater()
            except RuntimeError:
                pass
        self.app.processEvents()

    def window(self, widget):
        self.windows.append(widget)
        widget.show()
        widget.activateWindow()
        self.app.processEvents()
        return widget

    def run_sequence(self, sequence, seconds=5.0):
        end = time.monotonic() + seconds
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the events were not all delivered")
        return sequence.report()

    # BUG-2917 ------------------------------------------------------------------------------------------------
    def test_text_with_line_breaks_and_non_ascii_is_typed(self):
        """The 23A crash text, and characters FoamCAD fields take (°, é, µ), land in a QPlainTextEdit."""
        edit = QtWidgets.QPlainTextEdit()
        edit.setObjectName("P24C_plain")
        self.window(edit)
        report = self.run_sequence(self.tools._keys(None, {"text": "x\ny 12°C é µ\r\nend", "widget": "P24C_plain"}))
        self.assertTrue(report["completed"], report)
        self.assertEqual(edit.toPlainText(), "x\ny 12°C é µ\nend")

    def test_a_non_ascii_key_chord_is_pressed(self):
        line = QtWidgets.QLineEdit()
        line.setObjectName("P24C_line")
        self.window(line)
        report = self.run_sequence(self.tools._keys(None, {"keys": ["é", "°", "A"], "widget": "P24C_line"}))
        self.assertTrue(report["completed"], report)
        self.assertEqual(line.text(), "é°a")

    # BUG-2918 / BUG-2920 -------------------------------------------------------------------------------------
    def test_a_click_that_opens_a_modal_dialog_leaves_the_dialog_drivable(self):
        """The ribbon-button case of T7a: the release opens a QInputDialog-like dialog with exec()."""
        main = QtWidgets.QWidget()
        opener = QtWidgets.QPushButton("Open dialog", main)
        opener.setObjectName("P24C_opener")
        self.window(main)
        seen = {}

        def open_dialog():
            dialog = QtWidgets.QDialog(main)
            dialog.setWindowTitle("Add Configuration")
            layout = QtWidgets.QVBoxLayout(dialog)
            layout.addWidget(QtWidgets.QLineEdit(dialog))
            box = QtWidgets.QDialogButtonBox(
                QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
            box.accepted.connect(dialog.accept)
            box.rejected.connect(dialog.reject)
            layout.addWidget(box)

            def answer():
                try:
                    seen["held"] = self.tools._held()
                    seen["keys"] = self.tools._keys(None, {"text": "Cfg2"})
                    seen["sequence"] = self.tools._pointer(None, {"action": "click", "item": "OK"})
                except CadApiError as exc:
                    seen["error"] = exc
            QtCore.QTimer.singleShot(50, answer)
            QtCore.QTimer.singleShot(3000, dialog.reject)  # a refused answer must not hang the test
            seen["result"] = dialog.exec()
            seen["typed"] = dialog.findChild(QtWidgets.QLineEdit).text()
        opener.clicked.connect(open_dialog)

        report = self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "P24C_opener"}),
                                   seconds=8.0)
        self.assertNotIn("error", seen, "the dialog was refused: %s" % seen.get("error"))
        self.assertIsNone(seen["held"], "the clicked button still holds the mouse while its dialog is open")
        self.assertEqual(seen["result"], QtWidgets.QDialog.DialogCode.Accepted.value)
        self.assertEqual(seen["typed"], "Cfg2")
        self.assertIsNone(self.tools._HELD["receiver"])
        self.assertTrue(report["completed"], report)

    def test_text_for_a_dialog_whose_activation_arrives_after_the_call_reaches_its_field(self):
        """BUG-4012: on a loaded machine the dialog's activation (which gives its line edit the focus) arrived after
        the input_keys call; the call kept the dialog itself as the focus to hold, took the focus off the line edit
        and typed into the dialog, and the next call's OK accepted an empty field. The late activation is made
        explicitly here, so the case does not depend on timing."""
        main = QtWidgets.QWidget()
        self.window(main)
        dialog = QtWidgets.QDialog(main)
        line = QtWidgets.QLineEdit(dialog)
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(line)
        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        box.accepted.connect(dialog.accept)
        layout.addWidget(box)
        seen = {}

        def answer():
            line.clearFocus()
            self.tools._activate(main)  # the dialog is open, its activation not delivered yet
            seen["unfocused"] = dialog.focusWidget()
            seen["keys"] = self.tools._keys(None, {"text": "Cfg2"})
            self.tools._activate(dialog)  # now it arrives, before the keys are sent
            seen["pointer"] = self.tools._pointer(None, {"action": "click", "item": "OK"})
        QtCore.QTimer.singleShot(0, answer)
        QtCore.QTimer.singleShot(5000, dialog.reject)  # a lost click must not hang the test
        self.windows.append(dialog)
        result = dialog.exec()
        self.assertIsNone(seen["unfocused"])
        self.assertEqual(result, QtWidgets.QDialog.DialogCode.Accepted.value)
        self.assertEqual(line.text(), "Cfg2")
        self.assertTrue(self.run_sequence(seen["keys"])["completed"])

    # BUG-3131 ------------------------------------------------------------------------------------------------
    def test_a_named_widget_that_moved_before_delivery_is_still_pressed(self):
        """A ribbon re-laid out between the call and the delivery: the press follows the button, and the reply
        names the widget that took it, where, and how far it had moved."""
        main = QtWidgets.QWidget()
        main.resize(400, 200)
        button = QtWidgets.QPushButton("Move", main)
        button.setObjectName("P24A2_moving")
        button.setGeometry(10, 10, 80, 30)
        clicks = []
        button.clicked.connect(lambda: clicks.append(True))
        self.window(main)
        sequence = self.tools._pointer(None, {"action": "click", "widget": "P24A2_moving", "point": [70, 15]})
        button.move(200, 120)  # before the first event is sent
        report = self.run_sequence(sequence)
        self.assertTrue(report["completed"], report)
        self.assertEqual(clicks, [True], report)
        self.assertEqual(report["pressed"]["objectName"], "P24A2_moving")
        self.assertTrue(report["pressed"]["inside"], report)
        self.assertEqual(report["pressed"]["at"], [70, 15])
        self.assertEqual(report["moved"], [190, 110])

    def test_a_drag_in_a_named_widget_follows_it_too(self):  # BUG-3131 (a drag has many points)
        main = QtWidgets.QWidget()
        main.resize(400, 200)
        area = QtWidgets.QWidget(main)
        area.setObjectName("P24A2_drag")
        area.setGeometry(10, 10, 120, 60)
        seen = []
        original = area.mouseMoveEvent
        area.mouseMoveEvent = lambda event: (seen.append(event.position().toPoint().x()), original(event))
        self.window(main)
        sequence = self.tools._pointer(None, {"action": "drag", "widget": "P24A2_drag",
                                              "path": [[10, 30], [60, 30], [100, 30]], "steps": 4})
        area.move(150, 100)
        report = self.run_sequence(sequence)
        self.assertTrue(report["completed"], report)
        self.assertIsNone(report["error"], report)
        self.assertEqual(report["pressed"]["at"], [10, 30])
        self.assertTrue(report["pressed"]["inside"], report)
        self.assertTrue(seen and max(seen) <= 100, seen)  # the moves stayed in the widget's own pixels

    def test_a_drag_that_moves_its_own_widget_moves_it_by_the_drag(self):  # BUG-2810
        """A canvas label dragged aside by its frame moves itself: the moves stay where the widget was at the
        press, so a drag of +60,+50 moves it by +60,+50 (it ran away by 330,238 when each move chased it)."""
        main = QtWidgets.QWidget()
        main.resize(600, 400)
        label = QtWidgets.QFrame(main)
        label.setObjectName("P24E_label")
        label.setGeometry(20, 20, 100, 26)
        grab = {}

        def press(event):
            grab["at"] = (event.globalPosition().toPoint(), label.pos())

        def move(event):
            origin, start = grab["at"]
            label.move(start + event.globalPosition().toPoint() - origin)

        label.mousePressEvent, label.mouseMoveEvent = press, move
        self.window(main)
        sequence = self.tools._pointer(None, {"action": "drag", "widget": "P24E_label",
                                              "path": [[4, 13], [64, 63]], "steps": 10})
        report = self.run_sequence(sequence)
        self.assertTrue(report["completed"], report)
        self.assertEqual((label.x(), label.y()), (80, 70), report)

    def test_deleted_wrappers_end_chains_and_fall_back(self):
        from shiboken6 import delete
        parent = QtWidgets.QWidget()
        child = QtWidgets.QLineEdit(parent)
        child.setObjectName("P24C_gone")
        self.window(parent)
        gone = QtWidgets.QLabel()
        delete(gone)
        self.assertEqual(self.tools._chain(gone), [])
        self.assertFalse(self.tools._inside(gone, parent))
        self.assertFalse(self.tools._is_popup(gone))
        parent.focusWidget = lambda: gone  # what a just-opened dialog returned in T7c
        with mock.patch.object(self.tools, "_modal", return_value=parent):
            self.assertIs(self.tools._focus_target(), parent)
            self.tools._check_target(child)  # no "already deleted" raised

    # BUG-2919 ------------------------------------------------------------------------------------------------
    def test_item_finds_the_dialog_button_behind_a_completer_list(self):
        main = self.window(QtWidgets.QWidget())
        seen = {}

        def scenario(dialog, line):
            line.setFocus()
            QtTest.QTest.keyClicks(line, "al")
            self.app.processEvents()
            seen["popup"] = self.app.activePopupWidget() is not None
            try:
                ctrl_a = self.tools._keys(None, {"keys": ["Ctrl+A"]})
                self._drain(ctrl_a)
                typed = self.tools._keys(None, {"text": "alp"})
                self._drain(typed)
                seen["text"] = line.text()
                seen["popup_at_click"] = self.app.activePopupWidget() is not None
                seen["click"] = self.tools._pointer(None, {"action": "click", "item": "Open"})
            except CadApiError as exc:
                seen["error"] = exc
                dialog.reject()

        dialog = QtWidgets.QDialog(main)
        layout = QtWidgets.QVBoxLayout(dialog)
        line = QtWidgets.QLineEdit(dialog)
        line.setCompleter(QtWidgets.QCompleter(["alpha.csv", "alpine.csv"], line))
        layout.addWidget(line)
        button = QtWidgets.QPushButton("&Open", dialog)
        button.clicked.connect(dialog.accept)
        layout.addWidget(button)
        QtCore.QTimer.singleShot(50, lambda: scenario(dialog, line))
        QtCore.QTimer.singleShot(4000, dialog.reject)
        result = dialog.exec()
        self.assertTrue(seen.get("popup"), "the completer list did not open")
        self.assertNotIn("error", seen, "item=Open was not found: %s" % seen.get("error"))
        self.assertTrue(seen.get("popup_at_click"), "the completer list closed before the click")
        self.assertEqual(seen["text"], "alp")
        self.assertEqual(result, QtWidgets.QDialog.DialogCode.Accepted.value)

    def _drain(self, sequence, seconds=3.0):
        end = time.monotonic() + seconds
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)

    # BUG-3215 ------------------------------------------------------------------------------------------------
    def test_an_item_of_a_combo_popup_is_clicked_even_when_the_choice_rebuilds_the_form(self):
        """The list wrappers of a combo's popup died with the popup's wrapper: item= raised "Internal C++ object
        already deleted" (W4 DFU live, the BIM preset combo)."""
        main = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(main)
        chosen = []

        def build():
            combo = QtWidgets.QComboBox(main)
            combo.addItems(["Wall", "Column", "Beam"])
            layout.addWidget(combo)
            combo.activated.connect(lambda index: (chosen.append(combo.itemText(index)), combo.deleteLater(),
                                                   build()))  # the form is rebuilt on the choice
            return combo
        build().setObjectName("P24C_preset")
        self.window(main)
        QtWidgets.QApplication.setActiveWindow(main)
        self.addCleanup(lambda: self.app.activePopupWidget() and self.app.activePopupWidget().close())
        opened = self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "P24C_preset"}))
        end = time.monotonic() + 3.0
        while self.app.activePopupWidget() is None and time.monotonic() < end:  # the list can open a turn later
            self.app.processEvents()
            time.sleep(0.005)
        self.assertIsNotNone(self.app.activePopupWidget(), "the combo list did not open (%s)" % opened)
        import gc
        sequence = self.tools._pointer(None, {"action": "click", "item": "Column"})
        gc.collect()
        report = self.run_sequence(sequence)
        self.assertTrue(report["completed"], report)
        self.assertIsNone(report["error"], report)
        self.assertEqual(chosen, ["Column"])

    # BUG-2921 ------------------------------------------------------------------------------------------------
    def test_item_in_a_document_tree_is_the_session_documents_row(self):
        tree = QtWidgets.QTreeWidget()
        tree.setHeaderHidden(True)
        for doc in ("DocA", "DocB"):
            top = QtWidgets.QTreeWidgetItem(tree, [doc])
            QtWidgets.QTreeWidgetItem(top, ["Box"])
            QtWidgets.QTreeWidgetItem(top, ["Only" + doc])
        tree.resize(300, 300)
        self.window(tree)
        documents = ("DocB", {"DocA", "DocB"})
        widget, local, _ = self.tools._item(tree, "Box", documents)
        item = tree.itemAt(local.toPoint())
        self.assertEqual((item.text(0), item.parent().text(0)), ("Box", "DocB"))
        widget, local, _ = self.tools._item(tree, "DocA", documents)  # a document row itself stays reachable
        self.assertEqual(tree.itemAt(local.toPoint()).text(0), "DocA")
        with self.assertRaises(CadApiError) as caught:
            self.tools._item(tree, "OnlyDocA", documents)
        self.assertEqual(caught.exception.details["reason"], "other_document")
        self.tools._item(tree, "OnlyDocA", None)  # no document information: every row as before

    # BUG-2923 ------------------------------------------------------------------------------------------------
    def test_a_native_dialog_is_reported_not_driven(self):
        main = self.window(QtWidgets.QWidget())
        target = QtWidgets.QLineEdit(main)
        native = QtWidgets.QDialog(main)
        native.setWindowTitle("Save As")
        native.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen)  # what QDialog does for a native one
        seen = {}

        def probe():
            try:
                seen["listed"] = self.tools._dialog(native).get("native")
                seen["now"] = self.tools._now().get("native_dialog")
                self.tools._check_target(target)
            except CadApiError as exc:
                seen["error"] = exc
            finally:
                native.reject()
        QtCore.QTimer.singleShot(50, probe)
        native.exec()
        self.assertTrue(seen["listed"])
        self.assertEqual(seen["now"], "Save As")
        self.assertIn("error", seen, "a native dialog did not stop the input")
        self.assertEqual(seen["error"].details["reason"], "native_dialog")

    # BUG-2924 ------------------------------------------------------------------------------------------------
    def test_a_press_on_a_grid_in_a_graphics_scene_goes_through_its_view(self):
        # Spreadsheet's grid ('cells') is embedded in a QGraphicsScene shown by its ZoomableView (BUG-2924)
        main = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(main)
        line = QtWidgets.QLineEdit()
        scene = QtWidgets.QGraphicsScene(main)
        view = QtWidgets.QGraphicsView(scene)
        table = QtWidgets.QTableWidget(6, 3)
        table.setObjectName("cells")
        scene.addWidget(table)
        layout.addWidget(line)
        layout.addWidget(view)
        main.resize(500, 400)
        self.window(main)
        view.scale(1.25, 1.25)  # ZoomableView zooms: points go through the scene
        for _round in range(2):  # the second time the grid still holds the focus inside its scene
            line.setFocus()
            self.app.processEvents()
            row = table.rowViewportPosition(2) + 5 + table.horizontalHeader().height()
            column = table.columnViewportPosition(1) + 5 + table.verticalHeader().width()
            self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "cells",
                                                         "point": [column, row]}))
            self.assertTrue(view.hasFocus(), "the view showing the grid did not take the focus")
            self.assertIs(self.tools._focus_target(), table)
            self.assertEqual((table.currentRow(), table.currentColumn()), (2, 1))
            table.setCurrentCell(0, 0)
        # another application in front: the inactive scene has no focus item until the window is active
        # again (live, PLAN-024 0-C live-r2-w3-3), and the keys still belong to the grid. Offscreen Qt keeps
        # the item whatever is sent, so the live state is stated here.
        scene.focusItem = lambda: None
        scene.isActive = lambda: False
        self.assertIs(self.tools._focus_target(), table)

    def test_a_press_gives_focus_by_qts_rule(self):
        main = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(main)
        line = QtWidgets.QLineEdit()
        table = QtWidgets.QTableWidget(4, 3)
        layout.addWidget(line)
        layout.addWidget(table)
        self.window(main)
        line.setFocus()
        self.app.processEvents()
        self.tools._click_focus(table.viewport(), QtCore.QPointF(10, 10))
        self.assertTrue(table.hasFocus(), "the grid did not take the focus from the edited field")
        line.setFocus()
        self.tools._click_focus(table.viewport(), QtCore.QPointF(-50, -50))  # outside the widget: no focus
        self.assertTrue(line.hasFocus())

    # BUG-3194 ------------------------------------------------------------------------------------------------
    def test_a_button_without_text_is_labelled_by_its_accessible_name(self):
        """The recorder names a text-less button (a dock's Float/Close) by its accessibleName, then its tooltip."""
        main = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(main)
        named, tipped, texted = QtWidgets.QToolButton(), QtWidgets.QToolButton(), QtWidgets.QPushButton("Done")
        named.setObjectName("qt_dockwidget_closebutton")
        named.setAccessibleName("Close")
        tipped.setToolTip("Float the panel\nsecond line")
        texted.setAccessibleName("ignored")
        for button in (named, tipped, texted):
            layout.addWidget(button)
        self.window(main)
        self.assertEqual(self.tools._label(named), "Close")
        self.assertEqual(self.tools._label(tipped), "Float the panel")
        self.assertEqual(self.tools._label(texted), "Done")

    # BUG-3209 ------------------------------------------------------------------------------------------------
    def test_with_no_active_window_keys_go_to_the_open_card_not_the_main_window(self):
        """Another window took the activation and none came back: the open adopted card's focus takes the key."""
        card = QtWidgets.QDialog()
        line = QtWidgets.QLineEdit(card)
        QtWidgets.QVBoxLayout(card).addWidget(line)
        self.window(card)
        line.setFocus()
        self.app.processEvents()
        app = mock.Mock(activePopupWidget=lambda: None, activeWindow=lambda: None)
        with mock.patch.object(self.tools, "_app", return_value=app), \
                mock.patch.object(self.tools, "_modal", return_value=None), \
                mock.patch.object(self.tools, "_open_card", return_value=card, create=True):
            self.assertIs(self.tools._focus_target(), line)
        with mock.patch.object(self.tools, "_app", return_value=app), \
                mock.patch.object(self.tools, "_modal", return_value=None), \
                mock.patch.object(self.tools, "_open_card", return_value=None, create=True), \
                mock.patch.object(self.tools, "_last_window", return_value=None, create=True):  # BUG-3262
            self.assertIs(self.tools._focus_target(), self.tools._window())  # no card: the main window, as before

    # BUG-2925 ------------------------------------------------------------------------------------------------
    def test_the_splash_is_not_painted_into_a_window_screenshot(self):
        from PySide6 import QtGui
        main = self.window(QtWidgets.QMainWindow())
        pixmap = QtGui.QPixmap(40, 20)
        pixmap.fill()
        splash = self.window(QtWidgets.QSplashScreen(pixmap))
        dialog = self.window(QtWidgets.QDialog(main))
        overlays = self.tools._overlays(main)
        self.assertIn(dialog, overlays)
        self.assertNotIn(splash, overlays)


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class ActiveDocumentTests(unittest.TestCase):
    """BUG-2922: a view tool run for document A gives the GUI back document B and B's window."""

    def test_the_active_document_and_window_are_put_back(self):
        # BUG-3270: made the same way as the other classes (offscreen). This class sorts first, and a
        # QApplication made here on the desktop platform left test_input_tools_activation, run after it in the
        # same process, with real OS activation (its combo and Return tests failed).
        app = QtWidgets.QApplication.instance()
        if app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                app = QtWidgets.QApplication([])
        main = QtWidgets.QMainWindow()
        area = QtWidgets.QMdiArea()
        main.setCentralWidget(area)
        windows = {name: area.addSubWindow(QtWidgets.QWidget()) for name in ("A", "B")}
        main.show()
        area.setActiveSubWindow(windows["B"])
        app.processEvents()

        doc = {name: types.SimpleNamespace(Name=name) for name in ("A", "B")}
        foam_app = types.ModuleType("FoamApp")
        foam_app.ActiveDocument = doc["B"]
        foam_app.listDocuments = lambda: dict(doc)
        foam_app.setActiveDocument = lambda name: setattr(foam_app, "ActiveDocument", doc[name])
        foam_gui = types.ModuleType("FoamGui")
        foam_gui.ActiveDocument = types.SimpleNamespace(Document=doc["B"])
        foam_gui.getMainWindow = lambda: main
        foam_gui.setActiveDocument = lambda name: setattr(foam_gui, "ActiveDocument",
                                                          types.SimpleNamespace(Document=doc[name]))

        def capture_window_of_a():  # what view_capture target="window" did (agent_session 748-750)
            foam_gui.setActiveDocument("A")
            foam_app.setActiveDocument("A")
            area.setActiveSubWindow(windows["A"])
            return "shot"

        import PySide6
        from Gui import agent_session
        with patch_modules({"FoamApp": foam_app, "FoamGui": foam_gui, "PySide": PySide6}):
            self.assertEqual(agent_session._keeping_active_document(capture_window_of_a), "shot")
        self.assertEqual(foam_app.ActiveDocument.Name, "B")
        self.assertEqual(foam_gui.ActiveDocument.Document.Name, "B")
        self.assertIs(area.currentSubWindow(), windows["B"])
        main.close()
        main.deleteLater()


if __name__ == "__main__":
    unittest.main()
