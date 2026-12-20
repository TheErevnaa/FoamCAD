# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3290: a combo box list the input tools opened and another application closed is reported.

Windows closes an application's popups when another application comes to the front. For a QMenu the input tools
said so (``menus_closed_by_activation``, BUG-3071/3097) and the caller opened it again; a combo box's list was not
tracked, so the next ``item=`` click found no list (live: Pad End, item='Symmetric', with other sessions running).
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class ComboListLostTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        self.main = QtWidgets.QWidget()
        self.combo = QtWidgets.QComboBox(self.main)
        self.combo.addItems(["Dimension", "Two Sides", "Symmetric"])
        self.main.show()
        self.app.processEvents()
        self.tools._menus_lost()

    def tearDown(self):
        self.combo.hidePopup()
        self.main.close()
        self.main.deleteLater()
        self.app.processEvents()
        self.tools._SENDING["on"] = False
        self.tools._menus_lost()

    def open_list(self):
        self.tools._guard_menus()
        self.tools._SENDING["on"] = True  # opened by a tool's event, as `_send_step` does
        self.combo.showPopup()
        self.tools._SENDING["on"] = False
        self.app.processEvents()
        container = self.combo.view().window()
        self.assertTrue(container.isVisible())
        self.assertIn(container, self.tools._GUARD[0].driven, "the list the tools opened is tracked")
        return container

    def test_a_list_another_application_closed_is_reported_once(self):
        self.open_list()

        class Inactive:
            def __getattr__(self, name):
                return getattr(QtWidgets.QApplication.instance(), name)

            def applicationState(self):  # noqa: N802
                return QtCore.Qt.ApplicationState.ApplicationInactive
        with mock.patch.object(self.tools, "_app", return_value=Inactive()):
            self.combo.hidePopup()
            self.app.processEvents()
        lost = self.tools._menus_lost()
        self.assertEqual(len(lost), 1, lost)
        self.assertEqual(self.tools._menus_lost(), [], "reported once")

    def test_a_list_closed_by_a_pick_is_not_reported(self):
        self.open_list()
        self.combo.hidePopup()
        self.app.processEvents()
        self.assertEqual(self.tools._menus_lost(), [])


def _w2b():
    """p24_w2b_labels_gui_check without its module-level live run."""
    import types
    path = Path(__file__).resolve().parent / "p24_w2b_labels_gui_check.py"
    src = path.read_text(encoding="utf-8")
    mod = types.ModuleType("w2b_choose")
    mod.__file__ = str(path)
    with patch_modules({"p24_live": mock.Mock()}):  # the live client needs FoamCAD
        exec(compile(src[:src.rindex("L.run(")], str(path), "exec"), mod.__dict__)
    return mod


class ChooseTest(unittest.TestCase):
    """choose() clicks the entry only once the list is open and shows it, and closes a stray list first."""

    def live(self, lists):
        W = _w2b()
        W.time = mock.Mock(monotonic=mock.Mock(side_effect=range(0, 100000, 10)))  # wait_list gives up at once
        live = mock.Mock()
        live.__dict__["retries"] = []
        value = {"v": "Two Sides"}
        live.scroll_to.side_effect = lambda key: ("Combo", {"value": value["v"], "rect": [0, 0, 300, 24]})
        live.geometry.return_value = {"width": 300}
        live.inside.return_value = [40, 12]
        live.field.side_effect = lambda key: {"value": value["v"]}
        live.gui.side_effect = lambda fn: lists.pop(0)
        clicks = []

        def ptr(**kw):
            clicks.append(kw)
            if kw.get("item"):
                value["v"] = kw["item"]
            return ({}, False)
        live.ptr.side_effect = ptr
        return W, live, clicks

    def test_a_list_closed_before_the_pick_is_opened_again(self):
        # try 0: no stray list; the list closed by another window; try 1: no stray list; open with the row
        W, live, clicks = self.live([None, None, None, {"row": True}])
        self.assertTrue(W.choose(live, "end_condition", "Symmetric"))
        self.assertEqual([("item" in c) for c in clicks], [False, False, True])
        self.assertEqual(len(live.retries), 1)
        self.assertIn("pick not tried", live.retries[0])
        live.keys.assert_not_called()

    def test_a_list_left_open_is_closed_before_the_box_is_clicked(self):
        W, live, clicks = self.live([{"row": False, "class": "QComboBoxPrivateContainer"}, {"row": True}])
        self.assertTrue(W.choose(live, "end_condition", "Symmetric"))
        live.keys.assert_called_once_with("Escape", wait_ms=300)
        self.assertEqual([("item" in c) for c in clicks], [False, True])


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class FileDialogNameTest(unittest.TestCase):
    """M7 D-B024-6: the core's Save dialog (named QFileDialog by Qt) is reached as FoamCADFileDialog."""

    def test_pure_rule(self):
        from Gui.input_tools import file_dialog_name
        self.assertEqual(file_dialog_name("QFileDialog", True), "FoamCADFileDialog")
        self.assertEqual(file_dialog_name("FoamCADFileDialog", True), "FoamCADFileDialog")
        self.assertEqual(file_dialog_name("QFileDialog", False), "QFileDialog")

    def test_an_open_qt_file_dialog_is_found_by_the_one_name(self):
        app = QtWidgets.QApplication.instance()
        if app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                app = QtWidgets.QApplication([])
        from Gui import input_tools
        dialog = QtWidgets.QFileDialog()
        dialog.setOption(QtWidgets.QFileDialog.Option.DontUseNativeDialog, True)
        dialog.show()
        app.processEvents()
        try:
            self.assertEqual(dialog.objectName(), "QFileDialog")
            self.assertIs(input_tools._find_widget("FoamCADFileDialog"), dialog)
        finally:
            dialog.close()
            dialog.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
