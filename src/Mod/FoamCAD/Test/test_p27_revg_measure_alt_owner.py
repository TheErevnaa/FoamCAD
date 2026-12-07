# SPDX-License-Identifier: LGPL-2.1-or-later
"""REV-G (BUG-3988): Measure re-opened while the old Reading panel is still alive. The old panel's ``destroyed``
arrives after the new panel took Alt+click (Select behind); it must not take Alt+click away from the open panel,
nor wipe its Select-behind step. Stubbed FoamApp/FoamGui/PySide: ``panel()`` runs on mocks.
"""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import gestures  # noqa: E402
    from Gui import measure_live as ML  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _pyside():
    qt = types.ModuleType("PySide")
    qt.QtCore = mock.MagicMock()
    qt.QtGui = mock.MagicMock()
    qt.QtGui.QGroupBox = mock.MagicMock(side_effect=lambda *_a: mock.MagicMock())  # one box per panel
    return qt


def _closed_of(box):
    (slot,), _ = box.destroyed.connect.call_args
    return slot


class MeasureAltOwnerTests(unittest.TestCase):
    def setUp(self):
        gestures.ALT_PICK[0] = None
        self.addCleanup(gestures.ALT_PICK.__setitem__, 0, None)

    def open_panel(self):
        with patch_modules({"PySide": _pyside()}), \
                mock.patch.object(ML, "refresh", create=True), mock.patch.object(ML, "clear_behind"):
            try:
                return ML.panel(mock.MagicMock())
            except Exception:  # noqa: BLE001 - the first refresh on mocks; the wiring is done by then
                self.fail("panel() did not build on mocks")

    def test_old_panel_closing_late_keeps_the_new_panels_alt_click(self):
        old = self.open_panel()
        new = self.open_panel()
        handler = gestures.ALT_PICK[0]
        self.assertIsNotNone(handler)
        with mock.patch.object(ML, "clear_behind") as clear:
            _closed_of(old)()
            self.assertIs(gestures.ALT_PICK[0], handler, "the old panel took Alt+click from the open one")
            clear.assert_not_called()  # the open panel's Select-behind step stays
            _closed_of(new)()
        self.assertIsNone(gestures.ALT_PICK[0])
        clear.assert_called_once()

    def test_alt_click_steps_through_select_behind(self):
        self.open_panel()
        with mock.patch.object(ML, "select_behind", return_value=True) as behind:
            self.assertTrue(gestures.ALT_PICK[0]("view"))
        behind.assert_called_once_with("view", None)  # BUG-4134: the press point; None reads the cursor


if __name__ == "__main__":
    unittest.main()
