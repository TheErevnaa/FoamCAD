# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3068: the input tools answer a QMessageBox.question made in C++ (Assembly "Delete occurrence").

Live W1 H: with the question open ``input_keys`` was refused as outside_modal, a bare ``input_pointer item="OK"``
left it open with INTERNAL_FAILURE "already deleted", and a second click hung the session. The static
``QMessageBox.question`` builds the box in C++, so Python holds its wrapper (and those of its buttons) only while
the tools keep one (P24-W1G-001). Acceptance: each key and bare item click answers the box, and a click with no
box open is refused at once.
"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.errors import CadApiError  # noqa: E402
import test_input_tools_activation as _activation  # noqa: E402

QtCore, QtWidgets = (_activation.QtCore, _activation.QtWidgets) if _activation.QtWidgets else (None, None)



@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class MessageBoxQuestion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _activation.ActivationTests.setUpClass.__func__(cls)

    def setUp(self):
        self.tools._HELD.update(receiver=None, button=None)
        self.main = QtWidgets.QMainWindow()
        self.main.setCentralWidget(QtWidgets.QTextEdit())
        self.main.show()
        QtWidgets.QApplication.setActiveWindow(self.main)
        self.app.processEvents()
        patcher = mock.patch.object(self.tools, "_window", return_value=self.main)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.main.close()
        self.main.deleteLater()
        self.app.processEvents()

    def answer_with(self, steps):
        """Ask as Delete occurrence asks; *steps* [(tool, args)] are sent from a timer. The answer."""
        box = QtWidgets.QMessageBox
        outcome = {"sequences": []}

        def drive(remaining):
            tool, args = remaining[0]
            try:
                sequence = tool(None, args)
            except Exception as exc:  # noqa: BLE001 - the verdict
                outcome["error"] = exc
                QtWidgets.QApplication.activeModalWidget().reject()
                return
            outcome["sequences"].append(sequence)
            if remaining[1:]:
                QtCore.QTimer.singleShot(300, lambda: drive(remaining[1:]))
        QtCore.QTimer.singleShot(100, lambda: drive(steps))
        guard = QtCore.QTimer()
        guard.setSingleShot(True)
        guard.timeout.connect(lambda: (QtWidgets.QApplication.activeModalWidget() or self.main).close())
        guard.start(5000)  # never left open if the tools cannot answer it
        start = time.monotonic()
        answer = box.question(self.main, "Delete occurrence", "Delete Part from Assembly? The sources stay.",
                              box.Ok | box.Cancel, box.Cancel)
        guard.stop()
        self.assertNotIn("error", outcome, outcome.get("error"))
        self.assertLess(time.monotonic() - start, 4.0, "the question stayed open until the guard closed it")
        for sequence in outcome["sequences"]:
            end = time.monotonic() + 3
            while not sequence._done.is_set() and time.monotonic() < end:
                self.app.processEvents()
            report = sequence.report()
            self.assertTrue(report["completed"], report)
            self.assertNotIn("already deleted", str(report))
        return answer

    def test_keys_and_bare_item_clicks_answer_the_question(self):
        box = QtWidgets.QMessageBox
        keys, pointer = self.tools._keys, self.tools._pointer
        cases = [
            ([(keys, {"keys": ["Return"]})], box.Cancel),  # the default button
            ([(keys, {"keys": ["Escape"]})], box.Cancel),
            ([(keys, {"keys": ["Tab"]}), (keys, {"keys": ["Return"]})], box.Ok),
            ([(pointer, {"action": "click", "item": "OK"})], box.Ok),
            ([(pointer, {"action": "click", "item": "Cancel"})], box.Cancel),
        ]
        for _round in range(2):  # a second box: nothing stale from the first
            for steps, want in cases:
                self.main.centralWidget().setFocus()
                self.assertEqual(self.answer_with(steps), want, steps)

    def test_a_click_with_no_question_open_is_refused_at_once(self):
        self.answer_with([(self.tools._pointer, {"action": "click", "item": "OK"})])
        start = time.monotonic()
        with self.assertRaises(CadApiError) as caught:
            self.tools._pointer(None, {"action": "click", "item": "OK"})
        self.assertLess(time.monotonic() - start, 2.0)
        self.assertNotIn("already deleted", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
