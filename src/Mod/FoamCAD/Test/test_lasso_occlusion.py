# SPDX-License-Identifier: LGPL-2.1-or-later
"""Lasso occlusion candidates and Qt-to-Coin points (D-01 residue) without a GUI."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import sys
import types
import unittest
from pathlib import Path

_GUI = Path(__file__).resolve().parents[1] / 'Gui'


def _load(name):
    stubs = {'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')}
    stubs['i18n'] = types.SimpleNamespace(tr=lambda text, context='FoamCAD': text, kernel_words=str)  # BUG-2459
    with patch_modules(stubs):
        spec = importlib.util.spec_from_file_location('_under_test_' + name, _GUI / (name + '.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class TestHiddenCandidates(unittest.TestCase):
    def setUp(self):
        self.sb = _load('statusbar')

    def test_a_nearer_box_over_the_centre_needs_a_pick(self):
        boxes = {'plate': (0, 0, 500, 500, -0.5, -0.4), 'cube': (100, 100, 106, 106, 0.1, 0.2)}
        self.assertEqual(self.sb.hidden_candidates(['cube'], boxes), ['cube'])

    def test_a_box_behind_or_beside_does_not(self):
        behind = {'plate': (0, 0, 500, 500, 0.5, 0.6), 'cube': (100, 100, 106, 106, 0.1, 0.2)}
        beside = {'plate': (200, 0, 500, 500, -0.5, -0.4), 'cube': (100, 100, 106, 106, 0.1, 0.2)}
        self.assertEqual(self.sb.hidden_candidates(['cube'], behind), [])
        self.assertEqual(self.sb.hidden_candidates(['cube'], beside), [])

    def test_an_offscreen_box_is_clamped_to_the_candidates(self):
        boxes = {'huge': (-1e7, -1e7, 1e7, 1e7, -0.9, -0.8), 'cube': (10, 10, 12, 12, 0.0, 0.1)}
        self.assertEqual(self.sb.hidden_candidates(['cube'], boxes), ['cube'])

    def test_an_unprojectable_object_could_hide_anything(self):
        boxes = {'mesh': None, 'cube': (100, 100, 106, 106, 0.1, 0.2)}
        self.assertEqual(self.sb.hidden_candidates(['cube'], boxes), ['cube'])

    def test_plan_lasso_accepts_boxes_with_depth(self):
        square = [(0, 0), (200, 0), (200, 200), (0, 200)]
        boxes = {'big': (0, 0, 150, 150, 0.0, 0.1), 'tiny': (50, 50, 54, 54, 0.2, 0.3)}
        samples, small = self.sb.plan_lasso(square, boxes, pick_budget=10_000)
        self.assertTrue(samples)
        self.assertEqual(small, ['tiny'])


class _Vec(tuple):
    def dot(self, other):
        return sum(a * b for a, b in zip(self, other))

    def __sub__(self, other):
        return _Vec(a - b for a, b in zip(self, other))


class _Turn:
    """A placement that is identity, or a half turn about X (y, z negated)."""

    def __init__(self, flip=False):
        self.flip = flip
        self.Rotation = self

    def multVec(self, v):
        return _Vec((v[0], -v[1], -v[2])) if self.flip else _Vec(v)


class TestFrontFaces(unittest.TestCase):
    """The Face-filter lasso takes an object's camera-facing faces (D-01)."""

    def setUp(self):
        self.sb = _load('statusbar')
        normals = [(0, 0, -1), (0, 0, 1), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0)]
        self.faces = [types.SimpleNamespace(ParameterRange=(0, 1, 0, 1), valueAt=lambda u, v, n=n: _Vec(n),
                                            normalAt=lambda u, v, n=n: _Vec(n)) for n in normals]
        self.down = _Vec((0, 0, -1))

    def _obj(self, parent=None):
        shape = types.SimpleNamespace(Faces=self.faces, hashCode=lambda: id(self),
                                      Vertexes=[], BoundBox=types.SimpleNamespace(DiagonalLength=1.0))
        return types.SimpleNamespace(Shape=shape, Name='Box', Document=types.SimpleNamespace(Name='D'),
                                     getParentGeoFeatureGroup=lambda: parent)

    def test_top_view_selects_only_the_top_face(self):
        self.assertEqual(self.sb._front_faces(self._obj(), self.down), ['Face2'])

    def test_a_turned_parent_turns_the_normals(self):
        parent = types.SimpleNamespace(getGlobalPlacement=lambda: _Turn(flip=True))
        self.assertEqual(self.sb._front_faces(self._obj(parent), self.down), ['Face1'])


def _prism(profile, faces, name='L', code=1):
    """A stub solid: ``profile`` (x, z) points extruded over y 0..1, with
    ``faces`` given as (centre, normal) pairs."""
    stubs = [types.SimpleNamespace(ParameterRange=(0, 1, 0, 1),
                                   valueAt=lambda u, v, c=c: _Vec(c),
                                   normalAt=lambda u, v, n=n: _Vec(n)) for c, n in faces]
    shape = types.SimpleNamespace(
        Faces=stubs, hashCode=lambda: code,
        Vertexes=[types.SimpleNamespace(Point=_Vec((x, y, z))) for x, z in profile for y in (0, 1)],
        BoundBox=types.SimpleNamespace(DiagonalLength=3.0))
    return types.SimpleNamespace(Shape=shape, Name=name, Document=types.SimpleNamespace(Name='D'),
                                 getParentGeoFeatureGroup=lambda: None)


# An L: a 2 x 1 foot with a 1 x 1 upright on its left, extruded along y.
_L_PROFILE = [(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)]
_L_FACES = [((1, .5, 0), (0, 0, -1)), ((2, .5, .5), (1, 0, 0)),
            ((1.5, .5, 1), (0, 0, 1)),   # Face3: the foot's top, under the upright's reach
            ((1, .5, 1.5), (1, 0, 0)),   # Face4: the upright's inner side, facing the foot
            ((.5, .5, 2), (0, 0, 1)), ((0, .5, 1), (-1, 0, 0)),
            ((.8, 0, .8), (0, -1, 0)), ((.8, 1, .8), (0, 1, 0))]
_BOX_PROFILE = [(0, 0), (1, 0), (1, 1), (0, 1)]
_BOX_FACES = [((.5, .5, 0), (0, 0, -1)), ((.5, .5, 1), (0, 0, 1)), ((1, .5, .5), (1, 0, 0)),
              ((0, .5, .5), (-1, 0, 0)), ((.5, 0, .5), (0, -1, 0)), ((.5, 1, .5), (0, 1, 0))]


class _CountingShape:
    """A unit box that counts how often its faces are read."""

    def __init__(self, code):
        self.code, self.reads = code, 0
        self.Vertexes = [types.SimpleNamespace(Point=_Vec((x, y, z)))
                         for x in (0, 1) for y in (0, 1) for z in (0, 1)]
        self.BoundBox = types.SimpleNamespace(DiagonalLength=1.7)

    def hashCode(self):
        return self.code

    def isNull(self):
        return False

    @property
    def Faces(self):
        self.reads += 1
        return [types.SimpleNamespace(
            ParameterRange=(0, 1, 0, 1),
            valueAt=lambda u, v, c=c: _Vec(c),
            normalAt=lambda u, v, n=n: _Vec(n)) for c, n in _BOX_FACES]


class TestFaceCache(unittest.TestCase):
    """A Face lasso reads an unchanged object's faces once (ISSUE-25 D-01).

    Reading ``shape.Faces`` and each face's centre normal took ~230 ms a
    lasso at 2,000 parts; only the dot with the view direction changes."""

    def setUp(self):
        self.sb = _load('statusbar')

    def _box(self, shape):
        return types.SimpleNamespace(Shape=shape, Name='Box', Document=types.SimpleNamespace(Name='D'),
                                     getParentGeoFeatureGroup=lambda: None)

    def test_a_second_lasso_does_not_read_the_faces_again(self):
        shape = _CountingShape(code=1)
        self.assertEqual(self.sb._front_faces(self._box(shape), _Vec((0, 0, -1)), None, []), ['Face2'])
        reads = shape.reads
        self.assertEqual(self.sb._front_faces(self._box(shape), _Vec((1, 0, 0)), None, []), ['Face4'])
        self.assertEqual(shape.reads, reads)

    def test_a_changed_shape_is_read_again(self):
        self.sb._front_faces(self._box(_CountingShape(code=1)), _Vec((0, 0, -1)), None, [])
        changed = _CountingShape(code=2)
        self.assertEqual(self.sb._front_faces(self._box(changed), _Vec((0, 0, -1)), None, []), ['Face2'])
        self.assertEqual(changed.reads, 1)

    def test_a_moved_shape_reuses_its_faces(self):
        # ISSUE-25 D-01: a Move gives every part a new hash but the same
        # geometry; the cached frames follow the placement, nothing is re-read.
        first = _MovableShape(code=1, shift=(0, 0, 0))
        self.sb._front_faces(self._box(first), _Vec((0, 0, -1)), None, [])
        moved = _MovableShape(code=2, shift=(5, 0, 0), partner=first)
        self.assertEqual(self.sb._front_faces(self._box(moved), _Vec((0, 0, -1)), None, []), ['Face2'])
        self.assertEqual(moved.reads, 0)
        planes, hiding = self.sb._face_frames(self._box(moved), moved)
        self.assertEqual(planes[1][1], _Vec((5.5, .5, 1)))
        self.assertEqual(hiding, frozenset())
        other = _MovableShape(code=3, shift=(5, 0, 0))  # same placement, new geometry
        self.sb._front_faces(self._box(other), _Vec((0, 0, -1)), None, [])
        self.assertEqual(other.reads, 1)

    def test_a_rebuilt_part_keeps_its_self_hiding_answer(self):
        # ISSUE-25: a recompute rebuilds a moved parametric box as a new,
        # non-partner shape. Its faces are read, its vertices are not.
        hiding = frozenset({'Face3'})  # a stand-in answer to see it carried
        first = _RebuiltShape(code=1, shift=(0, 0, 0))
        self.sb._front_faces(self._box(first), _Vec((0, 0, -1)), None, [])
        key = ('D', 'Box')
        self.sb._SELF_HIDING[key] = (1, hiding) + self.sb._SELF_HIDING[key][2:]
        rebuilt = _RebuiltShape(code=2, shift=(5, 0, 0))
        planes, kept = self.sb._face_frames(self._box(rebuilt), rebuilt)
        self.assertEqual((rebuilt.reads, rebuilt.vertex_reads, kept), (1, 0, hiding))
        self.assertEqual(planes[1][1], _Vec((5.5, .5, 1)))

    def test_a_rebuilt_part_with_other_faces_is_judged_again(self):
        first = _RebuiltShape(code=1, shift=(0, 0, 0))
        self.sb._front_faces(self._box(first), _Vec((0, 0, -1)), None, [])
        grown = _RebuiltShape(code=2, shift=(5, 0, 0), stretch=2.0)
        _planes, hiding = self.sb._face_frames(self._box(grown), grown)
        self.assertEqual((grown.vertex_reads, hiding), (1, frozenset()))


class _Shift:
    """A translation-only placement."""

    def __init__(self, t):
        self.t = _Vec(t)
        self.Rotation = _Turn()

    def multiply(self, other):
        return _Shift(a + b for a, b in zip(self.t, other.t))

    def inverse(self):
        return _Shift(-a for a in self.t)

    def multVec(self, v):
        return _Vec(a + b for a, b in zip(v, self.t))


class _MovableShape(_CountingShape):
    """The unit box at ``shift``; ``partner`` shares its geometry."""

    def __init__(self, code, shift, partner=None):
        super().__init__(code)
        self.Placement, self.Orientation = _Shift(shift), 'Forward'
        self.geometry = partner.geometry if partner is not None else object()

    def isPartner(self, other):
        return self.geometry is other.geometry


class _RebuiltShape(_MovableShape):
    """A box rebuilt at ``shift`` (never a partner), its faces in place;
    ``stretch`` scales it along z. Counts vertex reads too."""

    def __init__(self, code, shift, stretch=1.0):
        super().__init__(code, shift)
        self.stretch, self.vertex_reads = stretch, 0
        self._points = [_Vec((x + shift[0], y + shift[1], z * stretch + shift[2]))
                        for x in (0, 1) for y in (0, 1) for z in (0, 1)]

    @property
    def Vertexes(self):
        self.vertex_reads += 1
        return [types.SimpleNamespace(Point=p) for p in self._points]

    @Vertexes.setter
    def Vertexes(self, _value):
        pass

    @property
    def Faces(self):
        self.reads += 1
        t, s = self.Placement.t, self.stretch
        return [types.SimpleNamespace(
            ParameterRange=(0, 1, 0, 1),
            valueAt=lambda u, v, c=c: _Vec((c[0] + t[0], c[1] + t[1], c[2] * s + t[2])),
            normalAt=lambda u, v, n=n: _Vec(n)) for c, n in _BOX_FACES]


class TestFrameWarmer(unittest.TestCase):
    """Frames are read as documents open and shapes change, not on the first lasso (D-01)."""

    def setUp(self):
        self.sb = _load('statusbar')
        self.shape = _CountingShape(code=1)
        self.obj = types.SimpleNamespace(Name='Box', Visibility=True, Shape=self.shape,
                                         Document=types.SimpleNamespace(Name='D'),
                                         getParentGeoFeatureGroup=lambda: None)
        self.doc = types.SimpleNamespace(Name='D', Objects=[self.obj], Restoring=False,
                                         Recomputing=False, getObject={'Box': self.obj}.get)
        self.sb.FoamApp.getDocument = lambda name: self.doc
        self.timer = types.SimpleNamespace(active=False, setInterval=lambda _ms: None,
                                           timeout=types.SimpleNamespace(connect=lambda _f: None))
        self.timer.isActive = lambda: self.timer.active
        self.timer.start = lambda: setattr(self.timer, 'active', True)
        self.timer.stop = lambda: setattr(self.timer, 'active', False)
        self.warmer = self.sb._FrameWarmer(self.timer)

    def test_open_reads_each_shape_once_in_idle_slices(self):
        self.warmer.queue_document(self.doc)
        self.assertTrue(self.timer.active)
        self.warmer.step()
        self.assertFalse(self.timer.active)
        self.assertEqual(self.shape.reads, 1)
        self.sb._front_faces(self.obj, _Vec((0, 0, -1)), None, [])  # the lasso
        self.assertEqual(self.shape.reads, 1)

    def test_an_opened_document_is_queued_whole_once_restored(self):
        # NEW-1: Python observers never get slotFinishRestoreDocument; an open
        # arrives as slotCreatedDocument while the document is still empty.
        self.assertFalse(hasattr(self.sb._FrameWarmer, 'slotFinishRestoreDocument'))
        self.doc.Restoring = True
        self.warmer.slotCreatedDocument(self.doc)
        self.assertTrue(self.timer.active)
        self.warmer.step()
        self.assertEqual(self.shape.reads, 0)
        self.assertTrue(self.timer.active)
        self.doc.Restoring = False
        self.warmer.step()
        self.assertEqual(self.shape.reads, 1)
        self.assertFalse(self.timer.active)

    def test_a_new_empty_document_stops_the_timer(self):
        self.doc.Objects = []
        self.warmer.slotCreatedDocument(self.doc)
        self.warmer.step()
        self.assertFalse(self.timer.active)
        self.assertEqual(self.warmer.opening, {})

    def test_closing_a_document_while_it_opens_drops_it(self):
        self.doc.Restoring = True
        self.warmer.slotCreatedDocument(self.doc)
        self.warmer.slotDeletedDocument(self.doc)
        self.warmer.step()
        self.assertFalse(self.timer.active)

    def test_a_shape_change_is_queued_and_a_recompute_waits(self):
        self.warmer.slotChangedObject(self.obj, 'Label')
        self.assertFalse(self.timer.active)
        self.warmer.slotChangedObject(self.obj, 'Shape')
        self.doc.Recomputing = True
        self.warmer.step()
        self.assertEqual(self.shape.reads, 0)
        self.doc.Recomputing = False
        self.warmer.step()
        self.assertEqual(self.shape.reads, 1)

    def test_closing_a_document_drops_its_frames(self):
        self.warmer.queue_document(self.doc)
        self.warmer.step()
        self.assertIn(('D', 'Box'), self.sb._SELF_HIDING)
        self.warmer.slotDeletedDocument(self.doc)
        self.assertNotIn(('D', 'Box'), self.sb._SELF_HIDING)


class TestSelfHiding(unittest.TestCase):
    """A non-convex object's own faces may hide one another (ISSUE-25 D-01)."""

    def setUp(self):
        self.sb = _load('statusbar')

    def test_a_convex_box_hides_none_of_its_faces(self):
        box = _prism(_BOX_PROFILE, _BOX_FACES, 'Box')
        self.assertEqual(self.sb._self_hiding(box, box.Shape, box.Shape.Faces), frozenset())

    def test_an_l_suspects_only_its_inner_faces(self):
        l_shape = _prism(_L_PROFILE, _L_FACES)
        self.assertEqual(self.sb._self_hiding(l_shape, l_shape.Shape, l_shape.Shape.Faces),
                         frozenset({'Face3', 'Face4'}))

    def test_front_faces_reports_the_suspect_front_faces(self):
        l_shape = _prism(_L_PROFILE, _L_FACES)
        ambiguous = []
        front = self.sb._front_faces(l_shape, _Vec((0, 0, -1)), None, ambiguous)
        self.assertEqual(front, ['Face3', 'Face5'])
        self.assertEqual(ambiguous, ['Face3'])

    def test_the_answer_is_kept_until_the_shape_changes(self):
        l_shape = _prism(_L_PROFILE, _L_FACES, code=7)
        self.sb._self_hiding(l_shape, l_shape.Shape, l_shape.Shape.Faces)
        box = _prism(_BOX_PROFILE, _BOX_FACES, 'L', code=7)   # same name and stamp: cached
        self.assertEqual(self.sb._self_hiding(box, box.Shape, _L_FACES), frozenset({'Face3', 'Face4'}))
        box = _prism(_BOX_PROFILE, _BOX_FACES, 'L', code=8)   # recomputed shape
        self.assertEqual(self.sb._self_hiding(box, box.Shape, box.Shape.Faces), frozenset())


class TestCoinPoint(unittest.TestCase):
    def test_qt_points_flip_to_coin_device_pixels(self):
        sb = _load('statusbar')
        view = types.SimpleNamespace(getSize=lambda: (1000, 800))
        widget = types.SimpleNamespace(devicePixelRatioF=lambda: 2.0)
        self.assertEqual(sb._to_coin(view, widget, 10, 0), (20.0, 799))
        self.assertEqual(sb._to_coin(view, widget, 10, 399), (20.0, 1))


class TestBatchedAdd(unittest.TestCase):
    """A lasso adds its refs with one core call per document, not one per ref (ISSUE-25)."""

    def setUp(self):
        self.sb = _load('statusbar')
        self.calls = []

    def test_refs_go_in_one_call_per_document(self):
        selection = types.SimpleNamespace(addSelections=lambda doc, pairs: self.calls.append((doc, pairs)))
        refs = [('A', 'Box', 'Face1'), ('A', 'Cyl', ''), ('B', 'Box', None), ('A', 'Box', 'Face2')]
        self.assertTrue(self.sb._add_refs_batched(selection, refs))
        self.assertEqual(self.calls, [('A', [('Box', 'Face1'), ('Cyl', ''), ('Box', 'Face2')]),
                                      ('B', [('Box', '')])])

    def test_without_the_core_call_nothing_is_added(self):
        selection = types.SimpleNamespace(addSelection=lambda *a: self.calls.append(a))
        self.assertFalse(self.sb._add_refs_batched(selection, [('A', 'Box', 'Face1')]))
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
