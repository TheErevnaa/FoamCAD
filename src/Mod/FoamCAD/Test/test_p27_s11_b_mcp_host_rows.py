# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane B, R16-A harness rows in Gui/input_tools.py, on real Qt widgets offscreen.

BUG-4403: input_keys text="4.7" with the focus on a combo of an Options form left only "4" in Diameter: the first
key moves the focus to the value field (BUG-4319), but the whole text run was typed into the widget that had the
focus when the run started, so "." and "7" went to the combo. BUG-4404: ui_state messages and input_probe text
were clipped at 500 / 200 characters with no mark, hiding the end of long refusals. BUG-4405: the ui_state
screenshot painted a widget embedded in a QGraphicsScene (Spreadsheet's grid in its ZoomableView) over the window
as if it were a top-level window: Qt makes such a widget a hidden-from-screen top-level (WA_DontShowOnScreen).
"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.input_tools import TEXT_LIMIT, clip_text  # noqa: E402

try:
    import PySide6  # noqa: F401
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


class ClipTextTests(unittest.TestCase):
    def test_short_text_is_whole_and_long_text_names_its_length(self):
        refusal = "Refused: " + "the exact preview needs more than the 60 s time budget; " * 12
        self.assertGreater(len(refusal), 500)
        self.assertEqual(clip_text(refusal), refusal)  # a realistic refusal is never clipped
        long = "x" * (TEXT_LIMIT + 10)
        clipped = clip_text(long)
        self.assertTrue(clipped.startswith("x" * TEXT_LIMIT))
        self.assertIn(f"{TEXT_LIMIT + 10} characters", clipped)


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class HostRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        self.windows = []
        self.fallback = QtWidgets.QWidget()
        self.addCleanup(self.fallback.deleteLater)
        patcher = mock.patch.object(self.tools, "_window", return_value=self.fallback)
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
        QtWidgets.QApplication.setActiveWindow(widget)
        self.app.processEvents()
        return widget

    def run_sequence(self, sequence, seconds=5.0):
        end = time.monotonic() + seconds
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the events were not all delivered")
        return sequence.report()

    # BUG-4403 ------------------------------------------------------------------------------------------------
    def test_text_follows_the_focus_a_key_moved(self):
        """As toolmode's application key filter does for a digit typed on a combo of the form (BUG-4319): the key
        moves the focus to the value field and is delivered there; the rest of the text must follow it."""
        form = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(form)
        combo = QtWidgets.QComboBox(form)
        combo.addItems(["Picked point", "Edge midpoint"])
        diameter = QtWidgets.QLineEdit("6", form)
        layout.addWidget(combo)
        layout.addWidget(diameter)
        self.window(form)
        combo.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), combo)

        class ValueKeys(QtCore.QObject):
            def eventFilter(self, watched, event):
                if (event.type() == QtCore.QEvent.Type.KeyPress and watched is combo and event.text()
                        and event.text() in "0123456789."):
                    diameter.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
                    diameter.selectAll()
                    QtWidgets.QApplication.sendEvent(diameter, QtGui.QKeyEvent(
                        QtCore.QEvent.Type.KeyPress, event.key(), event.modifiers(), event.text()))
                    return True
                return False

        keys = ValueKeys()
        self.app.installEventFilter(keys)
        self.addCleanup(self.app.removeEventFilter, keys)
        report = self.run_sequence(self.tools._keys(None, {"text": "4.7"}))
        self.assertTrue(report["completed"], report)
        self.assertEqual(diameter.text(), "4.7")
        self.assertEqual(combo.currentText(), "Picked point")

    def test_text_to_one_widget_is_still_one_run(self):
        line = QtWidgets.QLineEdit()
        line.setObjectName("P27B_line")
        self.window(line)
        sequence = self.tools._keys(None, {"text": "abc def", "widget": "P27B_line"})
        report = self.run_sequence(sequence)
        self.assertTrue(report["completed"], report)
        self.assertEqual(line.text(), "abc def")
        self.assertEqual(report["events_sent"], 3)  # prepare, the text, settle: not one step per character

    # BUG-4404 ------------------------------------------------------------------------------------------------
    def test_messages_and_probe_return_a_long_refusal_whole(self):
        refusal = ("Refused: the exact preview of this offset needs more than the 60 s time budget for a body of "
                   "this size; " * 6) + "THE END"
        panel = QtWidgets.QWidget()
        status = QtWidgets.QLabel(refusal, panel)
        status.setObjectName("FoamCADOptionsStatus")
        QtWidgets.QVBoxLayout(panel).addWidget(status)
        self.window(panel)
        messages = self.tools._messages(panel)
        self.assertEqual(messages[0]["text"], refusal)
        with mock.patch.object(self.tools, "_selection", return_value=(None, [])):
            probed = self.tools._probe(None, {"widget": "FoamCADOptionsStatus"})
        self.assertEqual(probed["widget"]["text"], refusal)
        self.assertEqual(self.tools._describe(status)["text"], refusal)

    # BUG-4405 ------------------------------------------------------------------------------------------------
    def test_a_widget_embedded_in_a_scene_is_not_painted_over_the_window(self):
        main = QtWidgets.QWidget()
        main.resize(400, 300)
        view = QtWidgets.QGraphicsView(main)
        scene = QtWidgets.QGraphicsScene(view)
        view.setScene(scene)
        grid = QtWidgets.QTableWidget(6, 3)
        proxy = scene.addWidget(grid)
        self.assertIsNotNone(proxy)
        self.window(main)
        dialog = QtWidgets.QDialog(main)
        self.windows.append(dialog)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(grid.isWindow() and grid.isVisible(), "Qt keeps the embedded widget a visible top level")
        overlays = self.tools._overlays(main)
        self.assertNotIn(grid, overlays)
        self.assertIn(dialog, overlays)


class DocumentsStateTests(unittest.TestCase):
    def test_bug4408_ui_state_lists_every_documents_modified_mark(self):
        """BUG-4408: the modified mark (the tab's '*') was only visible in a screenshot."""
        from types import SimpleNamespace

        from Gui.input_tools import documents_state

        app = SimpleNamespace(listDocuments=lambda: {"sk5": SimpleNamespace(Label="sk5", UndoCount=3),
                                                     "shdoc2": SimpleNamespace(Label="Sheets"),
                                                     "Hidden": SimpleNamespace(Label="Hidden")})
        gui_docs = {"sk5": SimpleNamespace(Modified=True), "shdoc2": SimpleNamespace(Modified=False)}
        gui = SimpleNamespace(getDocument=gui_docs.get)
        self.assertEqual(documents_state(app, gui), [
            {"name": "sk5", "label": "sk5", "modified": True, "undo": 3},
            {"name": "shdoc2", "label": "Sheets", "modified": False, "undo": None},
            {"name": "Hidden", "label": "Hidden", "modified": None, "undo": None}])


if __name__ == "__main__":
    unittest.main()
