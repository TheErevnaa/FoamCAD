# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4151: `FoamCADCmd -t TDTest.DrawViewPartTest` never finished.

The TechDraw tests waited for the hidden-line thread with a QEventLoop ended by a QTimer. FoamCADCmd has no Qt
application: the timer never starts and `QEventLoop.exec` never returns (native stack: the main thread in
QEventLoop::exec for the whole run). The views compute in the calling thread there, so the shared
`wait_for_threads` returns at once without an application. Measured with the worktree tests on the audit build:
the four modules (6 tests) pass in FoamCADCmd in 0.3 s (lane C run 4, `_lane/h9/td/tdtest_wt.txt`).
"""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import patch_modules  # noqa: E402

TDTEST = Path(__file__).resolve().parents[2] / "TechDraw" / "TDTest"


class ConsoleWait(unittest.TestCase):

    def _utilities(self):
        try:
            from PySide6 import QtCore
        except ImportError:
            self.skipTest("PySide6 is not available")
        pyside = types.ModuleType("PySide")
        pyside.QtCore = QtCore
        with patch_modules({"FoamApp": types.ModuleType("FoamApp"), "PySide": pyside, "PySide.QtCore": QtCore}):
            spec = importlib.util.spec_from_file_location("td_utilities", TDTEST / "TechDrawTestUtilities.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        return module, QtCore

    def test_no_application_no_loop(self):
        module, QtCore = self._utilities()
        with patch.object(QtCore.QCoreApplication, "instance", staticmethod(lambda: None)), \
                patch.object(QtCore, "QEventLoop", side_effect=AssertionError("a loop with no application")):
            module.wait_for_threads(2000)   # returns at once

    def test_every_test_waits_through_the_helper(self):
        for name in ("DrawViewPartTest.py", "DrawViewDetailTest.py", "DrawViewDimensionTest.py",
                     "DrawViewSectionTest.py"):
            source = (TDTEST / name).read_text(encoding="utf-8")
            self.assertNotIn("QEventLoop", source, name)
            self.assertIn("wait_for_threads(", source, name)


if __name__ == "__main__":
    unittest.main()
