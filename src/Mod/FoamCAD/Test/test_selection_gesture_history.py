# SPDX-License-Identifier: LGPL-2.1-or-later
"""Selection Revert treats one paint/box gesture as one user action."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import sys
import types
import unittest
from pathlib import Path


_STATUSBAR = Path(__file__).resolve().parents[1] / 'Gui' / 'statusbar.py'
if str(_STATUSBAR.parents[1]) not in sys.path:  # loaded inside the Gui package: relative imports resolve
    sys.path.insert(0, str(_STATUSBAR.parents[1]))


class _Selection:
    def __init__(self):
        self.refs = []

    def getSelectionEx(self):
        rows = []
        for doc, name, subname in self.refs:
            obj = types.SimpleNamespace(Document=types.SimpleNamespace(Name=doc), Name=name)
            rows.append(types.SimpleNamespace(Object=obj,
                                              SubElementNames=(subname,) if subname else ()))
        return rows

    def clearSelection(self):
        self.refs.clear()

    def addSelection(self, doc, name, subname=''):
        self.refs.append((doc, name, subname))


class TestSelectionGestureHistory(unittest.TestCase):
    def test_twenty_native_add_notifications_revert_in_one_step(self):
        selection = _Selection()
        gui = types.ModuleType('FoamGui')
        gui.Selection = selection
        cad = types.ModuleType('FoamApp')
        with patch_modules({'FoamApp': cad, 'FoamGui': gui}):
            spec = importlib.util.spec_from_file_location('Gui._history_under_test', _STATUSBAR)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module._record_selection()
            module.begin_selection_gesture()
            for index in range(20):
                selection.addSelection('Doc', f'Part{index}')
                module._record_selection()  # one notification per selected part
            module.end_selection_gesture()
            self.assertEqual(len(module._SELECTION_HISTORY), 2)
            self.assertEqual(len(selection.refs), 20)
            module._revert_selection()
            self.assertEqual(selection.refs, [])
            self.assertEqual(module._SELECTION_HISTORY, [()])

    def test_no_change_gesture_adds_no_history_step(self):
        selection = _Selection()
        gui = types.ModuleType('FoamGui')
        gui.Selection = selection
        cad = types.ModuleType('FoamApp')
        with patch_modules({'FoamApp': cad, 'FoamGui': gui}):
            spec = importlib.util.spec_from_file_location('Gui._history_noop_under_test', _STATUSBAR)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module._record_selection()
            module.begin_selection_gesture()
            module.end_selection_gesture()
            self.assertEqual(module._SELECTION_HISTORY, [()])


if __name__ == '__main__':
    unittest.main()
