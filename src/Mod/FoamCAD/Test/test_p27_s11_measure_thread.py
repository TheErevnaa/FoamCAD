# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4476 (QRUN-20261203-ERE3-B): Select by Size took 0.88 s from armed to panel on the pavilion, 0.79 s of it
in `MeasureCache.gather`: one big face's Area outlasted every 20 ms slice. Area and Length are now measured on a
thread and a slice only waits for it. Fillet took 0.55 s, 0.31 s of it in `face_edges`, which listed the shape's
6508 edges again for every edge of the picked face; the edges are now looked up in the shape's own map."""
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import commands  # noqa: E402
    from Gui import commands_selecttools as cst  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _SlowFace:
    def __init__(self, area, gate=None):
        self._area, self._gate = area, gate

    @property
    def Area(self):
        if self._gate is not None:
            self._gate.wait(5)
        return self._area


def _body(faces, name="Pavilion"):
    return types.SimpleNamespace(Name=name, Document=types.SimpleNamespace(Name="Doc"),
                                 Shape=types.SimpleNamespace(Faces=faces))


class MeasuringOffTheGuiThread(unittest.TestCase):
    def test_a_slow_face_does_not_hold_the_slice(self):
        gate = threading.Event()
        body = _body([_SlowFace(1.0), _SlowFace(9.0, gate), _SlowFace(2.0)])
        cache = cst.MeasureCache()
        started = time.perf_counter()
        self.assertFalse(cache.gather([body], "Area", 0.02))
        self.assertLess(time.perf_counter() - started, 0.5)  # the slice came back while the face was measured
        self.assertIsNone(cache.measure(body, "Area"))
        gate.set()
        self.assertTrue(cache.gather([body], "Area"))  # Done waits for the rest
        self.assertEqual(cache.measure(body, "Area"), {1: 1.0, 2: 9.0, 3: 2.0})
        self.assertEqual(cache.progress(), 3)

    def test_a_body_without_topology_has_no_matches(self):
        broken = types.SimpleNamespace(Name="Broken", Document=types.SimpleNamespace(Name="Doc"))
        cache = cst.MeasureCache()
        self.assertTrue(cache.gather([broken], "Area"))
        self.assertIsNone(cache.measure(broken, "Area"))
        class Broken:
            @property
            def Length(self):
                raise RuntimeError("no curve")

        failing = _body([])
        failing.Shape.Edges = [Broken()]
        self.assertTrue(cache.gather([failing], "Length"))
        self.assertIsNone(cache.measure(failing, "Length"))


class FilletFaceEdgesLookedUp(unittest.TestCase):
    def test_the_shapes_edges_are_never_listed(self):
        edges = [object() for _ in range(6)]
        face = types.SimpleNamespace(Edges=[edges[1], edges[4]])

        class Shape:
            Faces = [face]

            @property
            def Edges(self):
                raise AssertionError("listed every edge of the shape")

            @staticmethod
            def findSubShape(some):
                return [("Edge", edges.index(x) + 1 if x in edges else 0) for x in some]

        self.assertEqual(commands.face_edges(Shape(), [1]), [2, 5])


if __name__ == "__main__":
    unittest.main()
