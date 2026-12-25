# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2669: a curvature capture's reads build the view mesh's vertices a slice per event-loop turn.

`agent_session.prepare_capture` ran on the GUI thread: `curvature_map.reads` built every face's vertex list
(`face_vertices`, 40-200 ms on the pavilion) and `MapRequest` then built and sent the 59027 rows in the same call:
186-258 ms GUI turns (CXX r13 m1-m3). Now `site` builds nothing, `MapRequest` runs the build as bounded steps over
deferred turns, and the faces are kept per mesh for the capture's draw. Plain CPython, no FoamApp or Coin.
"""
import os
import random
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from Gui import curvature_map as cm  # noqa: E402
from _module_stubs import patch_modules  # noqa: E402


def _reference_face_vertices(index, parts):
    """The pre-BUG-2669 `face_vertices`, verbatim, over plain lists."""
    owners = {}
    triangle = 0
    for face, count in enumerate(parts, 1):
        start, triangle = triangle, triangle + count
        for t in range(start, triangle):
            for k in index[4 * t:4 * t + 3]:
                owners[k] = face
    by_face = {}
    for k, face in owners.items():
        by_face.setdefault(face, []).append(k)
    return {face: sorted(ks) for face, ks in by_face.items()}


class _Field:
    def __init__(self, values):
        self.values = list(values)

    def getValues(self):  # noqa: N802 - Coin API
        return list(self.values)

    def getNum(self):  # noqa: N802
        return len(self.values)


def _mesh(faces=300, seed=2669):
    """A face set whose faces share their border vertices (last face wins, as Coin's index does)."""
    rnd = random.Random(seed)
    index, parts, k = [], [], 0
    for _face in range(faces):
        n = rnd.randint(1, 60)
        parts.append(n)
        for _t in range(n):
            index += [max(0, k - rnd.randint(0, 5)), k + 1, k + 2, -1]
            k += rnd.randint(0, 2)
    return types.SimpleNamespace(coordIndex=_Field(index), partIndex=_Field(parts)), k + 3


class _Vec:
    def __init__(self, xyz):
        self.xyz = xyz

    def getValue(self):  # noqa: N802
        return self.xyz


class _Face:
    def getUVNodes(self):  # noqa: N802
        raise RuntimeError("no triangulation")   # rows without (u, v): the worker projects


class _Obj:
    def __init__(self, name, face_set, n_points, n_faces):
        self.Name, self.Document = name, types.SimpleNamespace(Name="Doc2669")
        coords = types.SimpleNamespace(point=_Field(_Vec((float(i), 0.0, 1.0)) for i in range(n_points)),
                                       this=0x2669, getNodeId=lambda: 1)   # the mesh's identity (BUG-5024)
        self.parts = (object(), face_set, coords)
        self.Shape = types.SimpleNamespace(isNull=lambda: False, countSubElements=lambda _kind: n_faces,
                                           hashCode=lambda: 42, Faces=[_Face() for _ in range(n_faces)])
        self.ViewObject = types.SimpleNamespace(RootNode=object())


class SlicedSiteTests(unittest.TestCase):
    def setUp(self):
        self.face_set, self.n_points = _mesh()
        self.obj = _Obj("Body", self.face_set, self.n_points, 300)
        coin = types.SimpleNamespace(SbVec3f=types.SimpleNamespace(getValue=_Vec.getValue))
        patches = [mock.patch.object(cm, "_face_site", lambda _root: self.obj.parts),
                   mock.patch.object(cm, "_coin", lambda: coin),
                   # the open document's object, which each turn looks up again (BUG-5024)
                   mock.patch.object(cm, "_object", lambda document, name:
                                     self.obj if (document, name) == ("Doc2669", "Body") else None),
                   mock.patch.object(cm, "SLICE", 64)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(lambda: [cm._FACES.pop(k) for k in cm._FACES.keys()])
        self.addCleanup(lambda: [cm._PRINCIPAL.pop(k) for k in cm._PRINCIPAL.keys()])

    def test_sliced_face_vertices_equal_the_old_ones(self):
        expected = _reference_face_vertices(self.face_set.coordIndex.values, self.face_set.partIndex.values)
        self.assertEqual(cm.face_vertices(self.face_set), expected)
        steps = cm._face_vertex_steps(self.face_set)
        turns = 0
        while True:
            try:
                next(steps)
                turns += 1
            except StopIteration as stop:
                self.assertEqual(stop.value, expected)
                break
        triangles = sum(self.face_set.partIndex.values)
        self.assertGreaterEqual(turns, triangles // 64, "a step per SLICE triangles")

    def test_site_builds_nothing_and_the_faces_are_built_once_per_mesh(self):
        with mock.patch.object(cm, "_face_vertex_steps", wraps=cm._face_vertex_steps) as built:
            where = cm.site(self.obj)
            self.assertEqual(built.call_count, 0, "reads() lists sites without building their vertices")
            self.assertEqual(where.faces, cm.face_vertices(self.face_set))
            self.assertEqual(built.call_count, 2)       # the site's own build, and the reference above
            again = cm.site(self.obj)                   # the capture's draw, after the read
            self.assertEqual(again.faces, where.faces)
            self.assertEqual(built.call_count, 2, "kept for this mesh")

    def test_a_deferred_request_sends_the_same_vertices_over_bounded_turns(self):
        sync_calls, sliced_calls, turns = [], [], []

        def invoke_into(calls):
            def invoke(command_id, then=None, **params):
                calls.append((command_id, params))
                return types.SimpleNamespace(cancel=lambda: None)
            return invoke

        cm.MapRequest([cm.site(self.obj)], lambda _r: None, invoke_into(sync_calls))
        cm._FACES.pop(("Doc2669", "Body"))
        with mock.patch.object(cm, "STEP_BUDGET_S", 0.0):   # one step per turn
            request = cm.MapRequest([cm.site(self.obj)], lambda _r: None, invoke_into(sliced_calls),
                                    defer=turns.append)
            self.assertEqual(sliced_calls, [], "nothing is built or sent in the call")
            count = 0
            while turns:
                turns.pop(0)()
                count += 1
        self.assertEqual(sliced_calls, sync_calls)
        self.assertEqual(sum(len(rows) for rows in sliced_calls[0][1]["vertices"].values()),
                         sum(len(ks) for ks in cm.face_vertices(self.face_set).values()))
        self.assertGreater(count, 20, "the build spans many turns")
        self.assertFalse(request.done)   # waits for the worker

    def test_a_request_cancelled_between_turns_sends_nothing(self):
        calls, turns = [], []
        request = cm.MapRequest([cm.site(self.obj)], lambda _r: None,
                                lambda command_id, then=None, **params: calls.append(params), defer=turns.append)
        request.cancel()
        while turns:
            turns.pop(0)()
        self.assertEqual((calls, request.outcome), ([], "cancelled"))

    def test_a_step_that_fails_finishes_the_request_failed(self):
        turns, done = [], []
        where = cm.site(self.obj)
        where._points = lambda: iter_fail()

        def iter_fail():
            yield
            raise RuntimeError("the document was closed")

        request = cm.MapRequest([where], lambda _r: None, lambda *a, **k: None, defer=turns.append)
        request.add_done_callback(done.append)
        while turns:
            turns.pop(0)()
        self.assertEqual((request.done, request.outcome, request.detail, done),
                         (True, "failed", "the document was closed", [request]))

    def test_the_gui_invoke_is_sliced_when_an_event_loop_runs(self):
        calls, turns = [], []
        commands = types.ModuleType("Gui.commands")
        commands.invoke = lambda command_id, then=None, **params: calls.append(params)
        with patch_modules({"Gui.commands": commands}), \
                mock.patch.object(cm, "_event_loop_defer", lambda: turns.append):
            cm.MapRequest([cm.site(self.obj)], lambda _r: None)       # agent_session.prepare_capture's call
            self.assertEqual((calls, len(turns)), ([], 1), "deferred, not read in the call")
            while turns:
                turns.pop(0)()
        self.assertEqual(len(calls), 1)

    def test_no_event_loop_reads_in_the_call(self):
        self.assertIsNone(cm._event_loop_defer())   # plain CPython: no Qt application
        calls = []
        cm.MapRequest([cm.site(self.obj)], lambda _r: None, lambda command_id, then=None, **params: calls.append(1))
        self.assertEqual(calls, [1])


if __name__ == "__main__":
    unittest.main()
