"""`statusbar._face_frames` in chunks: the vectorised suspect test equals the one-by-one test, and the
idle-slice warmer can stop between chunks of one big shape (a 2,353-face shell took seconds in one piece)."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import random
import sys
import types
import unittest
from pathlib import Path

_GUI = Path(__file__).resolve().parents[1] / 'Gui'


def _load():
    stubs = {'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')}
    stubs['i18n'] = types.SimpleNamespace(tr=lambda text, context='FoamCAD': text, kernel_words=str)  # BUG-2459
    with patch_modules(stubs):
        spec = importlib.util.spec_from_file_location('_under_test_statusbar_chunks', _GUI / 'statusbar.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class V(tuple):
    def dot(self, o):
        return sum(a * b for a, b in zip(self, o))

    def __sub__(self, o):
        return V(a - b for a, b in zip(self, o))


class Shape:
    def __init__(self, faces, vertices, code=1):
        self.Faces = [types.SimpleNamespace(ParameterRange=(0, 1, 0, 1), valueAt=lambda u, v, c=c: c,
                                            normalAt=lambda u, v, n=n: n) for c, n in faces]
        self.Vertexes = [types.SimpleNamespace(Point=p) for p in vertices]
        self.BoundBox = types.SimpleNamespace(DiagonalLength=100.0)
        self._code = code

    def isNull(self):
        return False

    def hashCode(self):
        return self._code


def _random_shape(count, seed=3):
    rnd = random.Random(seed)
    faces = []
    for _ in range(count):
        n = V(rnd.choice([-1.0, 1.0]) if i == k else 0.0 for k in range(3) for i in [rnd.randrange(3)])
        faces.append((V(rnd.uniform(-10, 10) for _ in range(3)), n))
    return Shape(faces, [V(rnd.uniform(-10, 10) for _ in range(3)) for _ in range(count * 2)])


class FrameChunkTests(unittest.TestCase):
    def setUp(self):
        self.sb = _load()
        self.sb._FRAME_CHUNK = 7
        self.obj = types.SimpleNamespace(Name='O', Document=types.SimpleNamespace(Name='D'))

    def test_vectorised_hiding_equals_the_one_by_one_test(self):
        shape = _random_shape(60)
        planes, hiding = self.sb._face_frames(self.obj, shape)
        points = [c for _, c, _ in planes] + [v.Point for v in shape.Vertexes]
        tol = 1.0e-6 * 100.0
        expected = frozenset(name for name, c, n in planes if any(n.dot(p - c) > tol for p in points))
        self.assertEqual(hiding, expected)
        self.assertTrue(expected and len(expected) < len(planes))

    def test_a_big_shape_needs_several_slices(self):
        shape = _random_shape(60)
        steps = self.sb._frames_compute(('D', 'O'), 1, shape)
        count = 0
        try:
            while True:
                next(steps)
                count += 1
        except StopIteration as done:
            planes, hiding = done.value
        self.assertGreater(count, 5)
        self.assertEqual(len(planes), 60)
        self.assertIs(self.sb._SELF_HIDING[('D', 'O')][2], planes)

    def test_warmer_resumes_a_shape_across_steps_and_drops_it_on_change(self):
        shape = _random_shape(60)
        obj = types.SimpleNamespace(Name='O', Visibility=True, Shape=shape, Document=types.SimpleNamespace(Name='D'))
        doc = types.SimpleNamespace(Name='D', Objects=[obj], Restoring=False, Recomputing=False,
                                    getObject={'O': obj}.get)
        self.sb.FoamApp.getDocument = lambda name: doc
        timer = types.SimpleNamespace(active=False, setInterval=lambda _ms: None,
                                      timeout=types.SimpleNamespace(connect=lambda _f: None))
        timer.isActive = lambda: timer.active
        timer.start = lambda: setattr(timer, 'active', True)
        timer.stop = lambda: setattr(timer, 'active', False)
        warmer = self.sb._FrameWarmer(timer)
        ticks = iter([0.0, 0.0, 0.0])  # end time, then two loop checks pass; every later check is past the end
        self.sb.time = types.SimpleNamespace(perf_counter=lambda: next(ticks, 9.0))
        warmer.queue_document(doc)
        warmer.step()
        self.assertIsNotNone(warmer.running)
        self.assertTrue(timer.active)
        warmer.slotChangedObject(obj, 'Shape')
        self.assertIsNone(warmer.running)
        self.sb.time = types.SimpleNamespace(perf_counter=lambda: 0.0)  # never past the end
        warmer.SLICE_S = 5.0
        warmer.step()
        self.assertIn(('D', 'O'), self.sb._SELF_HIDING)
        self.assertFalse(timer.active)

    def test_warmer_waits_while_display_meshes_are_pending(self):
        """BUG-2226 (W7-X24): no face reads while the background display draws; resumed once it is idle."""
        shape = _random_shape(60)
        obj = types.SimpleNamespace(Name='O', Visibility=True, Shape=shape, Document=types.SimpleNamespace(Name='D'))
        doc = types.SimpleNamespace(Name='D', Objects=[obj], Restoring=False, Recomputing=False,
                                    getObject={'O': obj}.get)
        self.sb.FoamApp.getDocument = lambda name: doc
        timer = types.SimpleNamespace(active=False, setInterval=lambda _ms: None,
                                      timeout=types.SimpleNamespace(connect=lambda _f: None))
        timer.isActive = lambda: timer.active
        timer.start = lambda: setattr(timer, 'active', True)
        timer.stop = lambda: setattr(timer, 'active', False)
        state = {'pending': 2}
        idle = []
        part_gui = types.SimpleNamespace(displayStats=lambda: {'pending': state['pending']},
                                         whenDisplayIdle=idle.append)
        warmer = self.sb._FrameWarmer(timer)
        warmer.SLICE_S = 5.0
        with patch_modules({'PartGui': part_gui}):
            warmer.queue_document(doc)
            warmer.step()
            self.assertIsNone(warmer.running)
            self.assertNotIn(('D', 'O'), self.sb._SELF_HIDING)
            self.assertFalse(timer.active)
            self.assertEqual(len(idle), 1)
            warmer.queue(doc.Name, ['O'])  # a change while deferred does not restart the timer
            self.assertFalse(timer.active)
            state['pending'] = 0
            idle.pop()()
            self.assertTrue(timer.active)
            warmer.step()
        self.assertIn(('D', 'O'), self.sb._SELF_HIDING)
        self.assertFalse(timer.active)


if __name__ == '__main__':
    unittest.main()
