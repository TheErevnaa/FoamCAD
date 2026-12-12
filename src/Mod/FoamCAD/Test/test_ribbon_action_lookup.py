"""Missing ribbon actions must not rescan the entire Qt tree per button."""
from pathlib import Path
import sys, types, unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})
with _STUBS:
    from Gui import ribbon
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class RibbonLookupTests(unittest.TestCase):
    def test_single_scan_per_sweep_and_fresh_workbench_replacement(self):
        first = types.SimpleNamespace(objectName=lambda: 'DrawStyle')
        replacement = types.SimpleNamespace(objectName=lambda: 'DrawStyle')
        actions = [first]
        scans = []
        window = types.SimpleNamespace(findChildren=lambda *_: scans.append(1) or actions[:])
        command = types.SimpleNamespace(get=lambda name: None)
        qt = (types.SimpleNamespace(QRegularExpression=str), types.SimpleNamespace(QAction=object), None)
        with patch.object(ribbon.FoamGui, 'Command', command, create=True), \
             patch.object(ribbon.FoamGui, 'getMainWindow', return_value=window, create=True), \
             patch.object(ribbon, '_qt', return_value=qt):
            sweep = {}
            for index in range(200):
                self.assertIsNone(ribbon._command_action('Missing'+str(index), sweep))
            self.assertIs(ribbon._command_action('DrawStyle', sweep), first)
            self.assertEqual(len(scans), 1)
            actions[:] = [replacement]
            self.assertIs(ribbon._command_action('DrawStyle', {}), replacement)
            self.assertEqual(len(scans), 2)

    def test_a_name_the_sweep_missed_is_not_swept_for_again(self):
        # BUG-4693: every refresh re-walked every QAction for a button without an action; the walk crashed
        scans = []
        window = types.SimpleNamespace(findChildren=lambda *_: scans.append(1) or [])
        command = types.SimpleNamespace(get=lambda name: None)
        qt = (types.SimpleNamespace(QRegularExpression=str), types.SimpleNamespace(QAction=object), None)
        ribbon._SWEPT_MISSING.discard('NeverThere')
        with patch.object(ribbon.FoamGui, 'Command', command, create=True), \
             patch.object(ribbon.FoamGui, 'getMainWindow', return_value=window, create=True), \
             patch.object(ribbon, '_qt', return_value=qt):
            for _refresh in range(5):
                self.assertIsNone(ribbon._command_action('NeverThere', {}))
        self.assertEqual(len(scans), 1)
        ribbon._SWEPT_MISSING.clear()

    def test_registered_action_wins_without_qobject_sweep(self):
        action = object()
        command = types.SimpleNamespace(get=lambda _: types.SimpleNamespace(getAction=lambda: [action]))
        with patch.object(ribbon.FoamGui, 'Command', command, create=True), \
             patch.object(ribbon.FoamGui, 'getMainWindow', side_effect=AssertionError('unexpected Qt sweep'), create=True):
            self.assertIs(ribbon._command_action('Registered', {}), action)


if __name__ == '__main__':
    unittest.main()
