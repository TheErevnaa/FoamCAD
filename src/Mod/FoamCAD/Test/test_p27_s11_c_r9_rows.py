# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane C run 9: BUG-4429, the MCP input tools drive a modal dialog (Preferences) the way they drive docks.
Plain CPython, offscreen Qt.

R24: with Preferences open, a bare `point` was refused, a `widget` point in the dialog's pixels hit the row above,
and `input_keys` had no modal target. A Preferences-like modal here (page tree ``groupsTreeView``, a long form in a
scroll area, a full-width check box scrolled out of view, a labelled spin box, OK) is read by ``modal_state`` and
driven by ``item`` (page, check box text, field label), ``widget`` (objectName, no point) and ``target=modal``.
"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


def preferences_like():
    """A modal dialog laid out as stock Preferences: page tree, a stack of group stacks in a scroll area, OK."""
    dialog = QtWidgets.QDialog()
    dialog.setObjectName("Gui__Dialog__DlgPreferences")
    dialog.setWindowTitle("Preferences")
    dialog.resize(900, 420)
    layout = QtWidgets.QHBoxLayout(dialog)
    tree = QtWidgets.QTreeView(dialog)
    tree.setObjectName("groupsTreeView")
    tree.setHeaderHidden(True)
    model = QtGui.QStandardItemModel(tree)
    tree.setModel(model)
    right = QtWidgets.QVBoxLayout()
    scroll = QtWidgets.QScrollArea(dialog)
    scroll.setObjectName("scrollArea")
    scroll.setWidgetResizable(True)
    groups = QtWidgets.QStackedWidget()
    groups.setObjectName("groupWidgetStack")
    scroll.setWidget(groups)
    pages = []  # (stack, page) by the key a page row holds
    key = QtCore.Qt.ItemDataRole.UserRole + 2
    for group_name, page_names in (("General", ["General", "Document"]), ("FoamCAD", ["FoamCAD"])):
        group = QtGui.QStandardItem(group_name)
        group.setSelectable(False)
        stack = QtWidgets.QStackedWidget()
        groups.addWidget(stack)
        for page_name in page_names:
            page = QtWidgets.QWidget()
            page.setWindowTitle(page_name)
            form = QtWidgets.QFormLayout(page)
            if page_name == "FoamCAD":
                for row in range(30):  # the long page: the recovery rows far below the fold
                    box = QtWidgets.QCheckBox("Setting %d" % row, page)
                    box.setObjectName("FoamCADPref_Row%d" % row)
                    form.addRow(box)
                recovery = QtWidgets.QCheckBox("Save recovery copies", page)
                recovery.setObjectName("FoamCADPref_AutosaveEnabled")
                recovery.setChecked(True)
                form.addRow(recovery)
                interval = QtWidgets.QSpinBox(page)
                interval.setObjectName("FoamCADPref_AutosaveMinutes")
                interval.setValue(4)
                form.addRow("Recovery interval (minutes)", interval)
            else:
                box = QtWidgets.QCheckBox("Show the distance ruler" if page_name == "General" else "Other", page)
                box.setObjectName("Hidden_%s" % page_name)
                form.addRow(box)
            stack.addWidget(page)
            item = QtGui.QStandardItem(page_name)
            item.setData(len(pages), key)
            group.appendRow(item)
            pages.append((stack, page))
        model.appendRow(group)

    def selected(index):  # DlgPreferencesImp::onPageSelected: a group shows its first page
        item = model.itemFromIndex(index)
        if item.hasChildren():
            item = item.child(0)
            tree.selectionModel().select(item.index(), QtCore.QItemSelectionModel.SelectionFlag.ClearAndSelect)
        stack, page = pages[item.data(key)]
        groups.setCurrentWidget(stack)
        stack.setCurrentWidget(page)
    tree.clicked.connect(selected)
    tree.selectionModel().select(model.item(0).child(0).index(), QtCore.QItemSelectionModel.SelectionFlag.ClearAndSelect)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                         | QtWidgets.QDialogButtonBox.StandardButton.Cancel, dialog)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    right.addWidget(scroll)
    right.addWidget(buttons)
    layout.addWidget(tree, 1)
    layout.addLayout(right, 4)
    return dialog


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class ModalDialogIsDrivable(unittest.TestCase):  # BUG-4429
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        self.tools._HELD.update(receiver=None, button=None, down=False)
        self.main = QtWidgets.QWidget()  # FoamCAD's main window
        self.main.resize(1200, 800)
        self.main.show()
        self.addCleanup(self.main.deleteLater)
        self.addCleanup(self.main.close)
        patcher = mock.patch.object(self.tools, "_window", return_value=self.main)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dialog = preferences_like()
        self.dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        self.dialog.show()
        self.dialog.activateWindow()
        self.app.processEvents()
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.close)
        self.recovery = self.dialog.findChild(QtWidgets.QCheckBox, "FoamCADPref_AutosaveEnabled")

    def run_sequence(self, sequence, seconds=5.0):
        end = time.monotonic() + seconds
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the events were not all delivered")
        return sequence.report()

    def pointer(self, **args):
        return self.run_sequence(self.tools._pointer(None, args))

    def show_foamcad_page(self):
        report = self.pointer(action="click", item="FoamCAD")
        self.assertTrue(report["completed"], report)
        self.assertTrue(self.recovery.isVisible())

    def test_the_old_aim_missed_the_check_box(self):
        """Why R24's clicks did nothing: a form-row check box spans the row, and its middle is outside the part a
        click takes; `aim` is inside it."""
        self.show_foamcad_page()
        self.assertFalse(self.recovery.hitButton(self.recovery.rect().center()))
        self.assertTrue(self.recovery.hitButton(self.tools.aim(self.recovery).toPoint()))

    def test_modal_state_names_the_dialog_its_pages_and_fields(self):
        self.show_foamcad_page()
        state = self.tools.modal_state(self.main)
        self.assertEqual(state["objectName"], "Gui__Dialog__DlgPreferences")
        self.assertEqual(state["title"], "Preferences")
        self.assertIn("dialog's own pixels", state["frame"])
        self.assertEqual(state["pages"]["current"], ["FoamCAD", "FoamCAD"])
        self.assertEqual([g["group"] for g in state["pages"]["groups"]], ["General", "FoamCAD"])
        self.assertEqual(state["pages"]["groups"][0]["pages"], ["General", "Document"])
        rows = {row["objectName"]: row for row in state["fields"]}
        row = rows["FoamCADPref_AutosaveEnabled"]
        self.assertEqual((row["kind"], row["label"], row["value"]), ("checkbox", "Save recovery copies", True))
        self.assertFalse(row["in_view"])  # below the fold of the scroll area
        self.assertNotIn("Hidden_General", rows)  # the hidden pages are not listed
        corner = self.dialog.mapToGlobal(QtCore.QPoint(0, 0))
        self.assertEqual(state["global_rect"][:2], [corner.x(), corner.y()])
        inside = self.main.mapFromGlobal(corner)
        self.assertEqual(state["window_rect"], [inside.x(), inside.y(), self.dialog.width(), self.dialog.height()])
        self.assertIn("OK", [b["text"] for b in state["buttons"]])

    def test_no_modal_reads_null(self):
        self.dialog.close()
        self.app.processEvents()
        self.assertIsNone(self.tools.modal_state(self.main))

    def test_a_check_box_by_its_text_toggles_and_scrolls_into_view(self):
        self.show_foamcad_page()
        report = self.pointer(action="click", item="Save recovery copies")
        self.assertTrue(report["completed"], report)
        self.assertEqual(report["pressed"]["objectName"], "FoamCADPref_AutosaveEnabled")
        self.assertFalse(self.recovery.isChecked())
        row = next(r for r in self.tools.modal_state(self.main)["fields"]
                   if r["objectName"] == "FoamCADPref_AutosaveEnabled")
        self.assertTrue(row["in_view"])
        self.assertFalse(row["value"])

    def test_a_check_box_by_objectname_without_a_point_toggles(self):
        self.show_foamcad_page()
        report = self.pointer(action="click", widget="FoamCADPref_AutosaveEnabled")
        self.assertTrue(report["completed"], report)
        self.assertFalse(self.recovery.isChecked())
        self.pointer(action="click", widget="FoamCADPref_AutosaveEnabled")
        self.assertTrue(self.recovery.isChecked())

    def test_a_field_by_its_label_then_keys_to_the_modal(self):
        self.show_foamcad_page()
        report = self.pointer(action="click", item="Recovery interval (minutes)")
        self.assertTrue(report["completed"], report)
        spin = self.dialog.findChild(QtWidgets.QSpinBox, "FoamCADPref_AutosaveMinutes")
        self.assertTrue(spin.hasFocus() or spin.isAncestorOf(self.app.focusWidget()))
        keys = self.run_sequence(self.tools._keys(None, {"keys": ["Ctrl+A"], "target": "modal"}))
        self.assertTrue(keys["completed"], keys)
        self.run_sequence(self.tools._keys(None, {"text": "7", "target": "modal"}))
        self.assertEqual(spin.value(), 7)

    def test_ok_by_item_closes_the_dialog(self):
        self.pointer(action="click", item="OK")
        self.app.processEvents()
        self.assertEqual(self.dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        self.assertFalse(self.dialog.isVisible())

    def test_a_bare_point_is_refused_naming_the_dialog_without_raising_the_view(self):
        with mock.patch.object(self.tools, "_view_widgets", side_effect=AssertionError("view raised")):
            with self.assertRaises(Exception) as caught:
                self.tools._pointer(None, {"action": "click", "point": [40, 40]})
        error = caught.exception
        details = getattr(error, "details", None) or {}
        self.assertEqual(details.get("reason"), "outside_modal", error)
        self.assertEqual(details.get("dialog_objectName"), "Gui__Dialog__DlgPreferences")
        self.assertIn("target=modal", str(error))

    def test_keys_target_modal_without_a_modal_are_refused(self):
        self.dialog.close()
        self.app.processEvents()
        with self.assertRaises(Exception) as caught:
            self.tools._keys(None, {"keys": ["Enter"], "target": "modal"})
        self.assertEqual((getattr(caught.exception, "details", None) or {}).get("reason"), "no_modal")


class Schema(unittest.TestCase):  # BUG-4429: the server side accepts and describes the modal target
    def test_input_keys_takes_target_modal(self):
        from foamcad.agent import input_tools

        self.assertEqual(input_tools.validate("input_keys", {"keys": ["Enter"], "target": "modal"})["target"], "modal")
        row = next(r for r in input_tools.TOOLS if r[0] == "input_keys")
        self.assertIn("modal", row[2]["target"]["enum"])
        state = next(r for r in input_tools.TOOLS if r[0] == "ui_state")
        self.assertIn("`modal`", state[1])


if __name__ == "__main__":
    unittest.main()
