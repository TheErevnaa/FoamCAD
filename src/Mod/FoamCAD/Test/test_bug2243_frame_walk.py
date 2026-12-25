"""BUG-2243: the frame warmer reads a big shape with no whole-shape map build.

`shape.countElement` and the first `shape.getElement` each built an index map of the whole shape in one GUI turn
(17 ms for the faces, 43 ms for the vertices of the 2,353-face pavilion); the idle GUI stalled every 0.9 s while the
warmer ran. `statusbar._shape_faces` walks ``childShapes`` instead and must number the faces exactly as OCCT's face map
(TopExp::MapShapes) does, since the lasso matches ``FaceN`` names against it."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import random
import types
import unittest
from pathlib import Path

import numpy  # noqa: F401 - loaded before any patch_modules: one first imported inside is half dropped after it

_GUI = Path(__file__).resolve().parents[1] / 'Gui'


def _load():
    stubs = {'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')}
    stubs['i18n'] = types.SimpleNamespace(tr=lambda text, context='FoamCAD': text, kernel_words=str)
    with patch_modules(stubs):
        spec = importlib.util.spec_from_file_location('_under_test_statusbar_walk', _GUI / 'statusbar.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class V(tuple):
    def dot(self, o):
        return sum(a * b for a, b in zip(self, o))

    def __sub__(self, o):
        return V(a - b for a, b in zip(self, o))

    def __getitem__(self, i):
        return tuple.__getitem__(self, i)


class TShape:
    """The shared part of a sub-shape; a `Node` is one use of it (orientation), like TopoDS_Shape over TShape.
    A child is a TShape, or ``(TShape, True)`` for a reversed use."""
    def __init__(self, kind, children=(), point=None, frame=None):
        self.kind, self.point, self.frame = kind, point, frame
        self.children = [c if isinstance(c, tuple) else (c, False) for c in children]


class Node:
    calls = 0

    def __init__(self, tshape, reversed_=False):
        self.t, self.reversed = tshape, reversed_

    @property
    def ShapeType(self):  # noqa: N802 - TopoShape API
        return self.t.kind

    def childShapes(self):  # noqa: N802 - TopoShape API: orientation carried down
        Node.calls += 1
        return [Node(child, flip != self.reversed) for child, flip in self.t.children]

    def hashCode(self):  # noqa: N802 - ShapeMapHasher: orientation ignored, collisions allowed
        return id(self.t) % 7

    def isSame(self, other):  # noqa: N802
        return self.t is other.t

    def isNull(self):  # noqa: N802
        return False

    @property
    def Point(self):  # noqa: N802
        return self.t.point

    @property
    def ParameterRange(self):  # noqa: N802
        return (0.0, 1.0, 0.0, 1.0)

    def valueAt(self, u, v):  # noqa: N802
        return self.t.frame[0]

    def normalAt(self, u, v):  # noqa: N802
        n = self.t.frame[1]
        return V(-c for c in n) if self.reversed else n

    @property
    def BoundBox(self):  # noqa: N802
        c = self.t.frame[0]
        return types.SimpleNamespace(XMin=c[0], YMin=c[1], ZMin=c[2], XMax=c[0], YMax=c[1], ZMax=c[2])

    def countElement(self, *_a):  # noqa: N802
        raise AssertionError('countElement builds a whole-shape map in one call (BUG-2243)')

    def getElement(self, *_a):  # noqa: N802
        raise AssertionError('getElement builds a whole-shape map in one call (BUG-2243)')


def _map_shapes(top, kind):
    """TopExp::MapShapes: TopExp_Explorer order (depth first, no descent below the kind sought, no descent into
    shapes simpler than it), added to an indexed map that keeps the first of every isSame group."""
    order = []

    def explore(node):
        if node.ShapeType == kind:
            if not any(node.isSame(other) for other in order):
                order.append(node)
            return
        if node.ShapeType in ('Compound', 'CompSolid', 'Solid', 'Shell') or (kind == 'Vertex' and node.ShapeType in ('Face', 'Wire', 'Edge')):
            for child in node.childShapes():
                explore(child)
    explore(top)
    return order


def _random_model(seed):
    rnd = random.Random(seed)
    points = [TShape('Vertex', point=V(rnd.uniform(-10, 10) for _ in range(3))) for _ in range(40)]
    edges = [TShape('Edge', [rnd.choice(points), rnd.choice(points)]) for _ in range(60)]

    def face():
        wire = TShape('Wire', rnd.sample(edges, 3))
        axis = rnd.randrange(3)
        normal = V((rnd.choice([-1.0, 1.0]) if k == axis else 0.0) for k in range(3))
        return TShape('Face', [wire], frame=(V(rnd.uniform(-10, 10) for _ in range(3)), normal))

    faces = [face() for _ in range(30)]
    shells = []
    for _ in range(4):  # shells share faces, in either orientation
        shells.append(TShape('Shell', [(f, rnd.random() < 0.3) for f in rnd.sample(faces, 12)]))
    solid = TShape('Solid', [shells[0], (shells[1], True)])
    loose = TShape('Edge', [rnd.choice(points), TShape('Vertex', point=V((99.0, 0.0, 0.0)))])
    return Node(TShape('Compound', [solid, shells[2], TShape('Compound', [(shells[3], True), faces[0]]), loose]))


class FrameWalkTests(unittest.TestCase):
    def setUp(self):
        self.sb = _load()
        self.obj = types.SimpleNamespace(Name='O', Document=types.SimpleNamespace(Name='D'))

    def test_faces_come_in_the_face_map_order(self):
        for seed in range(25):
            tree = _random_model(seed)
            found, loose = [], []
            walked = list(self.sb._shape_faces(tree, found, loose))
            expected = _map_shapes(tree, 'Face')
            self.assertEqual([n.t for n in walked], [n.t for n in expected], seed)
            self.assertEqual([n.t for n in found], [n.t for n in expected])
            self.assertEqual([n.t.kind for n in loose], ['Edge'])

    def test_a_reversed_second_use_keeps_the_first_place_and_orientation(self):
        a = TShape('Face', frame=(V((0.0, 0.0, 0.0)), V((0.0, 0.0, 1.0))))
        b = TShape('Face', frame=(V((1.0, 0.0, 0.0)), V((0.0, 0.0, 1.0))))
        inner = TShape('Shell', [(b, True), a])
        outer = Node(TShape('Compound', [inner, (inner, True), a]))
        walked = list(self.sb._shape_faces(outer, [], []))
        self.assertEqual([n.t for n in walked], [b, a])
        self.assertEqual([n.reversed for n in walked], [True, False])

    def test_a_face_or_an_edge_as_the_whole_shape(self):
        f = Node(TShape('Face', frame=(V((0.0, 0.0, 0.0)), V((0.0, 0.0, 1.0)))))
        found, loose = [], []
        self.assertEqual(list(self.sb._shape_faces(f, found, loose)), [f])
        e = Node(TShape('Edge', [TShape('Vertex', point=V((1.0, 2.0, 3.0)))]))
        found, loose = [], []
        self.assertEqual(list(self.sb._shape_faces(e, found, loose)), [])
        self.assertEqual(loose, [e])
        self.assertEqual(list(self.sb._shape_points(loose)), [V((1.0, 2.0, 3.0))])

    def test_points_cover_every_vertex_of_the_shape(self):
        tree = _random_model(5)
        found, loose = [], []
        list(self.sb._shape_faces(tree, found, loose))
        got = {tuple(p) for p in self.sb._shape_points(found + loose)}
        self.assertEqual(got, {tuple(n.Point) for n in _map_shapes(tree, 'Vertex')})

    def test_hiding_equals_the_one_by_one_test_on_the_face_map(self):
        """The frames read by the walk give the hiding set the whole-shape reads gave, with no map build."""
        for seed in range(6):
            tree = _random_model(seed)
            self.sb._SELF_HIDING.clear()
            planes, hiding = self.sb._face_frames(self.obj, tree)
            faces = _map_shapes(tree, 'Face')
            self.assertEqual([name for name, _, _ in planes], ['Face%d' % i for i in range(1, len(faces) + 1)])
            pts = [f.valueAt(0, 0) for f in faces] + [v.Point for v in _map_shapes(tree, 'Vertex')]
            lo = [min(f.valueAt(0, 0)[k] for f in faces) for k in range(3)]
            hi = [max(f.valueAt(0, 0)[k] for f in faces) for k in range(3)]
            tol = 1.0e-6 * max(1.0, sum((h - l) ** 2 for l, h in zip(lo, hi)) ** 0.5)
            expected = frozenset('Face%d' % i for i, f in enumerate(faces, 1)
                                 if any(f.normalAt(0, 0).dot(p - f.valueAt(0, 0)) > tol for p in pts))
            self.assertEqual(hiding, expected, seed)

    def test_every_step_is_small(self):
        """Each resume of the generator does a bounded number of childShapes calls (no whole-shape read)."""
        tree = _random_model(1)
        self.sb._FRAME_CHUNK = 4
        self.sb._SELF_HIDING.clear()
        steps = self.sb._frames_compute(('D', 'O'), 1, tree)
        worst = 0
        while True:
            before = Node.calls
            try:
                next(steps)
            except StopIteration:
                break
            worst = max(worst, Node.calls - before)
        self.assertLessEqual(worst, 4 * 4)

    def _fake_part_gui(self, calls, tree):
        faces = _map_shapes(tree, 'Face')
        points = [tuple(v.Point) for v in _map_shapes(tree, 'Vertex')]

        def face_frames(shape, first, last):
            calls.append(('faces', first, last))
            rows = []
            for face in faces[first - 1:last]:
                c, n = face.valueAt(0, 0), face.normalAt(0, 0)
                rows.append((tuple(c), tuple(n), tuple(c) + tuple(c)))
            return len(faces), rows

        def vertex_points(shape, first, last):
            calls.append(('points', first, last))
            return len(points), points[first - 1:last]

        return types.SimpleNamespace(faceFrames=face_frames, vertexPoints=vertex_points)

    def test_partgui_reader_gives_the_walk_result_in_short_calls(self):
        """A build with PartGui.faceFrames reads the faces in `_FRAME_CHUNK` ranges, no childShapes at all; same
        names, frames and hiding as the walk."""
        self.sb.FoamApp.Vector = lambda x, y, z: V((x, y, z))
        self.sb._FRAME_CHUNK = 5
        for seed in range(6):
            tree = _random_model(seed)
            self.sb._SELF_HIDING.clear()
            walked = self.sb._face_frames(self.obj, tree)
            calls = []
            self.sb._SELF_HIDING.clear()
            fake = self._fake_part_gui(calls, tree)
            before = Node.calls
            with patch_modules({'PartGui': fake}):
                steps = self.sb._frames_compute(('D', 'O'), 1, tree)
                per_step = []
                while True:
                    start = len(calls)
                    try:
                        next(steps)
                    except StopIteration as done:
                        read = done.value
                        break
                    per_step.append(len(calls) - start)
            self.assertEqual(Node.calls, before, 'no childShapes on the reader path')
            self.assertLessEqual(max(per_step), 1)
            self.assertEqual([(n, tuple(c), tuple(d)) for n, c, d in read[0]],
                             [(n, tuple(c), tuple(d)) for n, c, d in walked[0]], seed)
            self.assertEqual(read[1], walked[1], seed)
            self.assertTrue(all(last - first + 1 == 5 for kind, first, last in calls if kind == 'faces'))

    def _budgeted_part_gui(self, calls, tree, heavy=(), grow=7):
        """A build with ``faceBoxes``: the maps grow by ``grow`` entries a call (count -1 until complete), a call stops
        before a face in ``heavy`` unless it is its first, and after 3 faces (the budget). Run 6: a heavy face first
        in a frames call only gets its adaptor built, so that call returns no rows; the next call reads it."""
        faces = _map_shapes(tree, 'Face')
        points = [tuple(v.Point) for v in _map_shapes(tree, 'Vertex')]
        mapped = {'faces': 0, 'points': 0}
        adaptor = {'for': 0}

        def reach(kind, total, last):
            target = min(total, max(last, 0))
            if mapped[kind] < target:
                mapped[kind] = min(target, mapped[kind] + grow)
            done = mapped[kind] >= total or (mapped[kind] >= target and target == total)
            return (total if mapped[kind] == total else -1), done

        def read(kind, first, last, budget, make):
            self.assertEqual(budget, self.sb._FRAME_MS)
            calls.append((kind, first, last))
            count, _ = reach('faces', len(faces), last)
            out = []
            for index in range(first, min(last, mapped['faces']) + 1):
                if out and (index in heavy or len(out) == 3):
                    break
                if kind == 'faces' and not out and index in heavy and adaptor['for'] != index:
                    adaptor['for'] = index
                    break
                if kind == 'faces' and adaptor['for'] == index:
                    adaptor['for'] = 0
                out.append(make(faces[index - 1]))
            return count, out

        def face_frames(shape, first, last, budget):
            return read('faces', first, last, budget, lambda f: (tuple(f.valueAt(0, 0)), tuple(f.normalAt(0, 0))))

        def face_boxes(shape, first, last, budget):
            return read('boxes', first, last, budget, lambda f: tuple(f.valueAt(0, 0)) * 2)

        def vertex_points(shape, first, last, budget):
            calls.append(('points', first, last))
            count, _ = reach('points', len(points), last)
            return count, points[first - 1:min(last, mapped['points'])]

        return types.SimpleNamespace(faceFrames=face_frames, faceBoxes=face_boxes, vertexPoints=vertex_points)

    def test_budgeted_reader_gives_the_walk_result_one_call_a_step(self):
        """R31: with ``faceBoxes`` every PartGui call is a step of its own, short reads and an unfinished map (count
        -1) are followed to the end, a heavy face starts its own call; names, frames and hiding as the walk."""
        self.sb.FoamApp.Vector = lambda x, y, z: V((x, y, z))
        self.sb._FRAME_CHUNK = 5
        self.sb._POINT_CHUNK = 6
        for seed in range(6):
            tree = _random_model(seed)
            self.sb._SELF_HIDING.clear()
            walked = self.sb._face_frames(self.obj, tree)
            calls = []
            self.sb._SELF_HIDING.clear()
            fake = self._budgeted_part_gui(calls, tree, heavy={2, 9, 10}, grow=4 + seed)
            with patch_modules({'PartGui': fake}):
                steps = self.sb._frames_compute(('D', 'O'), 1, tree)
                per_step = []
                while True:
                    start = len(calls)
                    try:
                        next(steps)
                    except StopIteration as done:
                        read = done.value
                        break
                    per_step.append(len(calls) - start)
            self.assertLessEqual(max(per_step), 1, seed)
            # run 6: every heavy face got an adaptor-only call (no rows) before the call that read it
            empty = [first for (kind, first, _), nxt in zip(calls, calls[1:]) if kind == 'faces' and nxt == ('faces', first, _)]
            self.assertTrue(set(empty) & {2, 9, 10}, seed)
            self.assertEqual([(n, tuple(c), tuple(d)) for n, c, d in read[0]],
                             [(n, tuple(c), tuple(d)) for n, c, d in walked[0]], seed)
            self.assertEqual(read[1], walked[1], seed)
            kinds = {kind for kind, _, _ in calls}
            self.assertEqual(kinds, {'faces', 'boxes', 'points'})
            # each face's box is read once, right after its frame
            boxes = [i for kind, first, last in calls if kind == 'boxes' for i in range(first, last + 1)]
            self.assertEqual(sorted(set(boxes)), list(range(1, len(_map_shapes(tree, 'Face')) + 1)))

    def test_old_build_without_face_boxes_keeps_the_three_argument_calls(self):
        calls = []
        fake = self._fake_part_gui(calls, _random_model(2))
        self.sb.FoamApp.Vector = lambda x, y, z: V((x, y, z))
        rows = list(self.sb._read_faces(fake, None))
        self.assertNotIn(self.sb._STEP, rows)
        self.assertTrue(all(kind in ('faces', 'points') for kind, _, _ in calls))

    def test_partgui_entry_points_in_the_cpp(self):
        text = (Path(__file__).resolve().parents[2] / 'Part' / 'Gui' / 'AppPartGui.cpp').read_text(encoding='utf-8')
        self.assertIn('"faceFrames"', text)
        self.assertIn('"faceBoxes"', text)
        self.assertIn('"vertexPoints"', text)
        # R31: the maps are TopExp::MapShapes' numbering (explorer order into an indexed map), kept across calls
        self.assertIn('walk.emplace(of, type);', text)
        self.assertIn('map.Add(walk->Current());', text)
        # one adaptor per face: the point as Face.valueAt, the normal as Face.normalAt (Part::Tools::getNormal)
        self.assertIn('BRepLProp_SLProps prop(adapt, u, v, 0, Precision::Confusion());', text)
        self.assertIn('Part::Tools::getNormal(adapt, face, u, v, Precision::Confusion(), dir, done)', text)
        # run 6: a heavy face first in a budgeted call only builds its adaptor; the next call evaluates it and makes
        # its box as BRepBndLib::Add does for a curved face without a triangulation; faceBoxes then uses that box
        reader = text[text.index('static Py::Object readFaces('):text.index('Py::Object faceFrames(')]
        split = reader.index('if (budgeted && rows.size() == 0 && faces.adaptorFor != index && heavyFace(face)) {')
        self.assertLess(split, reader.index('faces.adaptor = std::make_unique<BRepAdaptor_Surface>(face);'))
        self.assertIn('built->GetType() != GeomAbs_Plane && BRep_Tool::Triangulation(face, where).IsNull()', reader)
        self.assertIn('BndLib_AddSurface::Add(*built, BRep_Tool::Tolerance(face), faces.box);', reader)
        self.assertIn('if (faces.boxFor == index) {', reader)
        self.assertRegex(text, r'void release\(\)\s*\{\s*dropFace\(\);\s*shape\.Nullify\(\);')
        # run 6 (h24d): release drops the explorer (Clear() kept its shape), and a shape the reader holds last on a
        # switch is freed by a worker thread after the map and the explorer let go of its parts
        self.assertNotIn('walk.Clear()', text)
        self.assertRegex(text, r'void release\(\)\s*\{[^}]*walk\.reset\(\);')
        switch = text[text.index('if (shape.IsNull() || !shape.IsEqual(of)) {'):text.index('walk.emplace(of, type);')]
        self.assertLess(switch.index('map.Clear();'), switch.index('freeLater(shape);'))
        self.assertLess(switch.index('walk.reset();'), switch.index('freeLater(shape);'))
        self.assertIn('std::thread([last = std::move(held)]() mutable { last.Nullify(); }).detach();', text)
        tools = (Path(__file__).resolve().parents[2] / 'Part' / 'App' / 'Tools.cpp').read_text(encoding='utf-8')
        body = ' '.join(tools[tools.index('void Part::Tools::getNormal(\n    const TopoDS_Face& face'):].split())
        self.assertIn('BRepAdaptor_Surface adapt(face); getNormal(adapt, face, u, v, tol, dir, done);', body)

    def test_source_reads_no_index_map(self):
        text = (_GUI / 'statusbar.py').read_text(encoding='utf-8')
        body = text[text.index('def _frames_compute'):text.index('def _shape_faces')]
        self.assertNotIn('countElement(', body)
        self.assertNotIn('getElement(', body)
        self.assertIn('_shape_faces(shape', body)


if __name__ == '__main__':
    unittest.main()
