# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4317 (step 12 R12-C1b): "pressing Pick beside Up to closes the Pull tool" in assembly A1.

The audit pressed the Pick button by ui_state's rect, with input_pointer widget=FoamCADOptions at the rect's middle.
ui_state reports every field with ``visible`` and a rect in panel pixels, but a field below the fold of the panel's
scroll area is still ``visible``: the Pull form's Up to row (about 372 px down) sits under a short Options dock's
button row, and a click there lands on what shows at that point. At the Pick button's x that is Cancel, which closes
the tool silently, clears the selection and drops the typed Distance, as the row describes. The Pick button itself
arms the pick (it is not reached). ui_state now says ``in_view`` per field: false when a click at its rect would not
land on it.
"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

try:
    from PySide6 import QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class FieldInViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        """A short Options dock: a scroll area 100 px high, the button row under it, Up to's Pick below the fold."""
        self.tools._HELD.update(receiver=None, button=None, down=False)
        self.panel = QtWidgets.QWidget()
        self.panel.setObjectName("S11InViewPanel")
        self.panel.resize(220, 150)
        scroll = QtWidgets.QScrollArea(self.panel)
        scroll.setGeometry(0, 0, 220, 100)
        body = QtWidgets.QWidget()
        body.setFixedSize(200, 400)
        self.distance = QtWidgets.QLineEdit(body)
        self.distance.setGeometry(10, 10, 120, 24)
        self.pick = QtWidgets.QToolButton(body)
        self.pick.setObjectName("FoamCADPickButton_up_to")
        self.pick.setText("Pick")
        self.pick.setCheckable(True)
        self.pick.setGeometry(150, 110, 40, 24)  # below the 100 px fold
        scroll.setWidget(body)
        self.cancel = QtWidgets.QPushButton("Cancel", self.panel)
        self.cancel.setGeometry(110, 105, 106, 40)
        self.cancelled, self.picked = [], []
        self.cancel.clicked.connect(lambda *_: self.cancelled.append(True))
        self.pick.clicked.connect(lambda checked: self.picked.append(checked))
        patcher = mock.patch.object(self.tools, "_window", return_value=self.panel)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.panel.show()
        self.app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    def rows(self):
        return {(row["objectName"] or row["label"]): row for row in self.tools._fields(self.panel)}

    def click(self, args):
        sequence = self.tools._pointer(None, dict(args, action="click"))
        end = time.monotonic() + 6.0
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the input was not delivered")
        return sequence.report()

    def test_a_field_below_the_fold_is_not_in_view(self):
        rows = self.rows()
        pick = rows["FoamCADPickButton_up_to"]
        self.assertTrue(pick["visible"])  # what the audit read: visible, with a rect in panel pixels
        self.assertFalse(pick["in_view"])
        self.assertTrue(rows["Cancel"]["in_view"])
        distance = next(row for row in rows.values() if row["kind"] == "text")
        self.assertTrue(distance["in_view"])

    def test_a_click_at_the_rect_of_a_field_out_of_view_lands_on_what_shows_there(self):
        x, y, w, h = self.rows()["FoamCADPickButton_up_to"]["rect"]
        self.click({"widget": "S11InViewPanel", "point": [x + w // 2, y + h // 2]})
        self.assertEqual((self.cancelled, self.picked), ([True], []))  # R12-C1b: Cancel, not Pick

    def test_the_field_in_view_takes_the_click(self):
        self.pick.parentWidget().parentWidget().parentWidget().ensureWidgetVisible(self.pick)
        self.app.processEvents()
        row = self.rows()["FoamCADPickButton_up_to"]
        self.assertTrue(row["in_view"])
        x, y, w, h = row["rect"]
        self.click({"widget": "S11InViewPanel", "point": [x + w // 2, y + h // 2]})
        self.assertEqual((self.cancelled, self.picked), ([], [True]))

    def test_the_field_named_by_its_object_name_takes_the_click(self):
        self.click({"widget": "FoamCADPickButton_up_to"})
        self.assertEqual((self.cancelled, self.picked), ([], [True]))


if __name__ == "__main__":
    unittest.main()
