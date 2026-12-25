"""BUG-4505: the frame warmer waited only while ``displayStats()["pending"]`` (meshes building or queued) was non-zero.
The adopt queue that hands built meshes to the scene in GUI-thread slices is not in that count, so the warmer's OCCT
reads ran between adoption slices. It now waits for ``whenDisplayIdle`` (adopt queue included) once after work is
queued, and the count is enough only after that answer."""
try:  # BUG-2590
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util

import types
import unittest
from pathlib import Path

import numpy  # noqa: F401 - loaded before any patch_modules: one first imported inside is half dropped after it

_GUI = Path(__file__).resolve().parents[1] / 'Gui'


def _load():
    stubs = {'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')}
    stubs['i18n'] = types.SimpleNamespace(tr=lambda text, context='FoamCAD': text, kernel_words=str)
    with patch_modules(stubs):
        spec = importlib.util.spec_from_file_location('_under_test_statusbar_4505', _GUI / 'statusbar.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class Shape:
    Faces = [types.SimpleNamespace(ParameterRange=(0, 1, 0, 1), valueAt=lambda u, v: (0.0, 0.0, 0.0),
                                   normalAt=lambda u, v: (0.0, 0.0, 1.0))]
    Vertexes = []
    BoundBox = types.SimpleNamespace(DiagonalLength=1.0)

    def isNull(self):
        return False

    def hashCode(self):
        return 1


class AdoptWaitTests(unittest.TestCase):
    def setUp(self):
        self.sb = _load()
        obj = types.SimpleNamespace(Name='O', Visibility=True, Shape=Shape(), Document=types.SimpleNamespace(Name='D'))
        self.doc = types.SimpleNamespace(Name='D', Objects=[obj], Restoring=False, Recomputing=False,
                                         getObject={'O': obj}.get)
        self.sb.FoamApp.getDocument = lambda name: self.doc
        timer = types.SimpleNamespace(active=False, setInterval=lambda _ms: None,
                                      timeout=types.SimpleNamespace(connect=lambda _f: None))
        timer.isActive = lambda: timer.active
        timer.start = lambda: setattr(timer, 'active', True)
        timer.stop = lambda: setattr(timer, 'active', False)
        self.timer = timer
        self.idle = []
        self.part_gui = types.SimpleNamespace(displayStats=lambda: {'pending': 0}, whenDisplayIdle=self.idle.append)

    def test_nothing_pending_still_waits_for_the_idle_answer_once(self):
        warmer = self.sb._FrameWarmer(self.timer)
        warmer.SLICE_S = 5.0
        with patch_modules({'PartGui': self.part_gui}):
            warmer.queue_document(self.doc)
            warmer.step()  # building + queued is 0, but the adopt queue may still run: wait for whenDisplayIdle
            self.assertNotIn(('D', 'O'), self.sb._SELF_HIDING)
            self.assertEqual(len(self.idle), 1)
            self.assertFalse(self.timer.active)
            self.idle.pop()()
            self.assertTrue(self.timer.active)
            warmer.step()
            self.assertIn(('D', 'O'), self.sb._SELF_HIDING)
            self.assertEqual(self.idle, [])

    def test_a_new_show_waits_again(self):
        warmer = self.sb._FrameWarmer(self.timer)
        warmer.SLICE_S = 5.0
        with patch_modules({'PartGui': self.part_gui}):
            warmer.queue_document(self.doc)
            warmer.step()
            self.idle.pop()()
            warmer.step()
            warmer.slotChangedObject(self.doc.Objects[0], 'Visibility')
            self.sb._SELF_HIDING.clear()
            warmer.step()
            self.assertEqual(len(self.idle), 1)
            self.assertNotIn(('D', 'O'), self.sb._SELF_HIDING)

    def test_no_display_queue_never_waits(self):
        self.assertFalse(self.sb._defer_to_display(lambda: None, False))


if __name__ == '__main__':
    unittest.main()
