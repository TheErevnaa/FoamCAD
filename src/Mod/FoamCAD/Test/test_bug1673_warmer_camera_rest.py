"""BUG-1673 frame.large: the face-frame warmer waits while the camera moves.

Run 5 (ERE-3, r33): on the 2,000-link lightweight assembly the w3 orbit's frames were 28 ms, with a 56 ms spike,
for the first ~300 ms after the open, then 21 ms (p95 39-41 ms against the 33.3 ms bar). The same run with the
warmer's timer disconnected: every frame 16-17.5 ms (vsync), p95 17.5 ms. The warmer's slices ran inside the frames.
"""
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
        spec = importlib.util.spec_from_file_location('_under_test_statusbar_1673cam', _GUI / 'statusbar.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class _Field:
    def __init__(self, value):
        self.value = value

    def getValue(self):  # noqa: N802 - Coin API
        return self

    def __eq__(self, other):
        return isinstance(other, _Field) and other.value == self.value

    def __hash__(self):
        return hash(self.value)


class _Camera:
    def __init__(self):
        self.orientation = _Field((0.0, 0.0, 0.0, 1.0))
        self.position = _Field((0.0, 0.0, 10.0))
        self.height = _Field(5.0)


class Shape:
    Faces = [types.SimpleNamespace(ParameterRange=(0, 1, 0, 1), valueAt=lambda u, v: (0.0, 0.0, 0.0),
                                   normalAt=lambda u, v: (0.0, 0.0, 1.0))]
    Vertexes = []
    BoundBox = types.SimpleNamespace(DiagonalLength=1.0)

    def isNull(self):
        return False

    def hashCode(self):
        return 1


class CameraRestTests(unittest.TestCase):
    def setUp(self):
        self.sb = _load()
        obj = types.SimpleNamespace(Name='O', Visibility=True, Shape=Shape(), Document=types.SimpleNamespace(Name='D'))
        self.doc = types.SimpleNamespace(Name='D', Objects=[obj], Restoring=False, Recomputing=False,
                                         getObject={'O': obj}.get)
        self.sb.FoamApp.getDocument = lambda name: self.doc
        self.camera = _Camera()
        view = types.SimpleNamespace(getCameraNode=lambda: self.camera)
        self.sb.FoamGui.activeDocument = lambda: types.SimpleNamespace(activeView=lambda: view)
        self.now = [100.0]
        self.sb.time = types.SimpleNamespace(perf_counter=lambda: self.now[0])
        timer = types.SimpleNamespace(active=False, setInterval=lambda _ms: None,
                                      timeout=types.SimpleNamespace(connect=lambda _f: None))
        timer.isActive = lambda: timer.active
        timer.start = lambda: setattr(timer, 'active', True)
        timer.stop = lambda: setattr(timer, 'active', False)
        self.timer = timer
        self.part_gui = types.SimpleNamespace(displayStats=lambda: {'pending': 0}, whenDisplayIdle=lambda f: None)

    def _warmer(self):
        warmer = self.sb._FrameWarmer(self.timer)
        warmer.idle_seen = True
        return warmer

    def test_no_work_while_the_camera_moves_then_work_after_rest(self):
        warmer = self._warmer()
        with patch_modules({'PartGui': self.part_gui}):
            warmer.queue_document(self.doc)
            warmer.idle_seen = True
            for turn in range(10):  # an orbit: the camera changes every frame
                self.camera.orientation = _Field((0.0, 0.0, 0.1 * turn, 1.0))
                self.now[0] += 0.016
                warmer.step()
                self.assertIn(('D', 'O'), warmer.pending)
                self.assertTrue(self.timer.active)  # keeps ticking, to notice the rest
            self.now[0] += warmer.CAMERA_REST_S - 0.01
            warmer.step()
            self.assertIn(('D', 'O'), warmer.pending)  # not rested long enough
            self.now[0] += 0.02
            warmer.step()
            self.assertNotIn(('D', 'O'), warmer.pending)
            self.assertIn(('D', 'O'), self.sb._SELF_HIDING)

    def test_zoom_and_pan_count_as_moves(self):
        warmer = self._warmer()
        self.assertTrue(warmer._camera_moving())  # the first camera seen starts a rest window
        self.now[0] += 1.0
        self.assertFalse(warmer._camera_moving())
        self.camera.height = _Field(4.0)
        self.assertTrue(warmer._camera_moving())
        self.now[0] += 1.0
        self.camera.position = _Field((1.0, 0.0, 10.0))
        self.assertTrue(warmer._camera_moving())

    def test_a_selection_change_starts_a_rest_too(self):
        """BUG-1673 select: no slice in the event-queue drain right after a click (lane-K probe 18, run 7)."""
        warmer = self._warmer()
        warmer._camera_moving()
        self.now[0] += 1.0
        self.assertFalse(warmer._camera_moving())
        for notify, args in ((warmer.addSelection, ('D', 'O', 'Face1', (0.0, 0.0, 0.0))),
                             (warmer.clearSelection, ('D',)), (warmer.setPreselection, ('D', 'O', 'Edge2'))):
            notify(*args)
            self.assertTrue(warmer._camera_moving())
            self.now[0] += warmer.CAMERA_REST_S + 0.01
            self.assertFalse(warmer._camera_moving())

    def test_without_a_3d_view_the_warmer_never_waits(self):
        self.sb.FoamGui.activeDocument = lambda: None
        self.assertIsNone(self.sb._camera_key())
        self.assertFalse(self._warmer()._camera_moving())


if __name__ == '__main__':
    unittest.main()
