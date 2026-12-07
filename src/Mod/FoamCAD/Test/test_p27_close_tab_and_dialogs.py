"""BUG-3861 (and BUG-3753's dialog): Ctrl+W closes a document tab with Ctrl+F4 kept, and a window serving the GUI
input tools uses Qt's file dialog for Ctrl+O and Save too. Core C++, so these are source guards; the behaviour needs
a build and a GUI replay (plain CPython)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_GUI = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "Gui"))


def _read(name):
    with open(os.path.join(_GUI, name), encoding="utf-8") as handle:
        return handle.read()


class CloseTabAndDialogs(unittest.TestCase):
    def test_close_active_window_is_ctrl_w(self):
        source = _read("CommandWindow.cpp")
        body = source[source.index("StdCmdCloseActiveWindow::StdCmdCloseActiveWindow()"):]
        body = body[:body.index("}")]
        self.assertIn('sAccel = "Ctrl+W";', body)

    def test_sub_window_keeps_ctrl_f4(self):
        source = _read("MainWindow.cpp")
        body = source[source.index("void MainWindow::addWindow(MDIView* view)"):]
        body = body[:body.index("closeAllSubWindows")]
        self.assertNotIn("act->setShortcuts(QList<QKeySequence>())", body)

    def test_input_window_uses_qt_file_dialog(self):
        source = _read("FileDialog.cpp")
        body = source[source.index("bool DialogOptions::dontUseNativeFileDialog()"):]
        body = body[:body.index("\n}\n")]
        self.assertIn('qgetenv("FOAMCAD_MCP_INPUT") == "1"', body)
        from foamcad.agent.input_tools import ENV
        self.assertEqual(ENV, "FOAMCAD_MCP_INPUT")   # the same opt-in as FoamCAD's own dialogs


if __name__ == "__main__":
    unittest.main()
