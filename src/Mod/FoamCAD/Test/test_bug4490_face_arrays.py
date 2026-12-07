# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2226 / BUG-4471 / BUG-4490 (lane H, PLAN-027 step 13).

BUG-2226/4471: SoBrepFaceSet drew the plain (whole-shape) faces with two GL calls per triangle corner; Plate900's
522k triangles cost 38-71 ms of GUI CPU per frame (Coin does not cache a shape that large). `renderArrays` sends the
same corners, normals and materials in the same order as vertex arrays, one glDrawElements per face. The C++ needs a
build and the GUI gate (async_display_gui_check G1e: 0 pixels differ against the per-corner draw); here the source
rules and a model of both draws (same material sends, same corners) are checked.

BUG-4490: async_display's windows printed "longest GUI turn 0.0 ms" while render passes of 3.8-22 ms ran, because a
stall event only exists past interval + threshold. The longest render pass is now a floor for the longest turn.
Plain CPython."""
import ast
import pathlib
import random
import re
import time
import types
import unittest

SRC = pathlib.Path(__file__).resolve().parents[3]
FACESET = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.cpp"
HEADER = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.h"
APP = SRC / "Mod" / "Part" / "Gui" / "AppPartGui.cpp"
GATE = pathlib.Path(__file__).resolve().parent / "async_display_gui_check.py"

OVERALL, PER_PART, PER_PART_INDEXED = 0, 1, 2


def text(path):
    if not path.is_file():
        raise unittest.SkipTest("C++ source not found at %s (build tree)" % path)
    return path.read_text(encoding="utf-8")


def body(source, signature):
    start = source.index(signature)
    end = re.compile(r"\n}\n").search(source, start)
    return source[start:end.end()]


def per_corner(cindex, parts, numverts, mbind):
    """The per-corner loop of SoBrepFaceSet::renderShape (material part of it): [('mat', slot) | ('tri', v1, v2, v3)]."""
    out, vi, pi_list, matnr, trinr = [], 0, list(parts), 0, 0

    def next_part():
        return pi_list.pop(0) if pi_list else -1
    pi = next_part()
    while pi == 0:
        pi = next_part()
        matnr += 1
    while vi + 2 < len(cindex):
        v1, v2, v3 = cindex[vi:vi + 3]
        vi += 3
        if min(v1, v2, v3) < 0 or max(v1, v2, v3) >= numverts:
            break
        if vi < len(cindex):
            vi += 1
        if mbind != OVERALL and trinr == 0:
            out.append(("mat", matnr))
            matnr += 1
        out.append(("tri", v1, v2, v3))
        trinr += 1
        if pi == trinr:
            pi = next_part()
            while pi == 0:
                pi = next_part()
                matnr += 1
            trinr = 0
    return out


def arrays(cindex, parts, numverts, mbind):
    """Model of renderArrays: the runs it builds, replayed as the same events."""
    corners, p = [], 0
    while p + 2 < len(cindex):
        v1, v2, v3 = cindex[p:p + 3]
        if min(v1, v2, v3) < 0 or max(v1, v2, v3) >= numverts:
            break
        corners += [v1, v2, v3]
        p += 3
        if p < len(cindex):
            p += 1
    ntri, runs, tri, part = len(corners) // 3, [], 0, 0
    while part < len(parts) and tri < ntri:
        count = parts[part]
        if count == 0:
            part += 1
            continue
        tris = ntri - tri if count < 0 else min(count, ntri - tri)
        base = min(corners[3 * tri:3 * (tri + tris)])
        runs.append((part, base, [c - base for c in corners[3 * tri:3 * (tri + tris)]]))
        tri += tris
        part += 1
        if count < 0:
            break
    if tri < ntri and (not parts or part >= len(parts)):
        base = min(corners[3 * tri:])
        runs.append((part, base, [c - base for c in corners[3 * tri:]]))
    out = []
    for slot, base, rebased in runs:
        if mbind != OVERALL:
            out.append(("mat", slot))
        out += [("tri",) + tuple(c + base for c in rebased[i:i + 3]) for i in range(0, len(rebased), 3)]
    return out


class ArraysDrawWhatThePerCornerLoopDraws(unittest.TestCase):
    def _mesh(self, parts, nverts=40, seed=0):
        rng = random.Random(seed)
        cindex = []
        for _ in range(sum(c for c in parts if c > 0)):
            cindex += [rng.randrange(nverts) for _ in range(3)] + [-1]
        return cindex

    def test_same_material_sends_and_corners(self):
        cases = [[3, 2, 4], [0, 3, 0, 0, 2, 0], [], [2, 2], [5, -1, 2]]
        for parts in cases:
            for mbind in (OVERALL, PER_PART):
                cindex = self._mesh([abs(c) for c in parts] or [4], seed=len(parts))
                if parts == [2, 2]:
                    cindex += [1, 2, 3, -1, 4, 5, 6, -1]  # corners after the last face
                with self.subTest(parts=parts, mbind=mbind):
                    self.assertEqual(arrays(cindex, parts, 40, mbind), per_corner(cindex, parts, 40, mbind))

    def test_stops_at_the_first_invalid_triangle_like_the_loop(self):
        cindex = [0, 1, 2, -1, 3, 4, 99, -1, 5, 6, 7, -1]
        for mbind in (OVERALL, PER_PART):
            self.assertEqual(arrays(cindex, [1, 2], 10, mbind), per_corner(cindex, [1, 2], 10, mbind))

    def test_random_meshes(self):
        rng = random.Random(4490)
        for seed in range(40):
            parts = [rng.choice([0, 0, 1, 3, 7]) for _ in range(rng.randrange(0, 8))]
            cindex = self._mesh(parts or [3], nverts=30, seed=seed)
            if rng.random() < 0.3 and cindex:
                cindex[rng.randrange(len(cindex))] = 31  # an out-of-range vertex
            for mbind in (OVERALL, PER_PART):
                with self.subTest(seed=seed, mbind=mbind):
                    self.assertEqual(arrays(cindex, parts, 30, mbind), per_corner(cindex, parts, 30, mbind))


class FaceSetSourceRules(unittest.TestCase):
    def setUp(self):
        self.src = text(FACESET)
        self.arrays = body(self.src, "bool SoBrepFaceSet::renderArrays(")
        self.shape = body(self.src, "void SoBrepFaceSet::renderShape(")

    def test_tried_after_the_vbo_path_and_before_the_per_corner_loop(self):
        s = self.shape
        self.assertLess(s.index("if (hasVBO) {"), s.index("renderArrays("))
        self.assertLess(s.index("renderArrays("), s.index("glBegin(GL_TRIANGLES);"))
        self.assertIn("if (!texture\n        && renderArrays(", s)

    def test_only_the_whole_shape_with_plain_bindings(self):
        a = self.arrays
        self.assertIn("!faceArraysOn || vertexindices != this->coordIndex.getValues(0)", a)
        self.assertIn("partindices != this->partIndex.getValues(0)", a)
        self.assertIn("mbind != OVERALL && mbind != PER_PART && mbind != PER_PART_INDEXED", a)
        self.assertIn("nbind != PER_VERTEX_INDEXED || normalindices != vertexindices", a)
        self.assertIn("element->getArrayPtr() != normals || element->getNum() <= arrayMaxVertex", a)
        self.assertIn("GL_ARRAY_BUFFER_BINDING", a)
        self.assertIn("GL_ELEMENT_ARRAY_BUFFER_BINDING", a)

    def test_each_face_reads_only_its_own_vertices_and_state_is_restored(self):
        a = self.arrays
        self.assertIn("glVertexPointer(3, GL_FLOAT, 0, coords3d + run.base);", a)
        self.assertIn("glNormalPointer(GL_FLOAT, 0, normals + run.base);", a)
        self.assertLess(a.index("glPushClientAttrib(GL_CLIENT_VERTEX_ARRAY_BIT);"), a.index("glDrawElements("))
        self.assertLess(a.index("glDrawElements("), a.index("glPopClientAttrib();"))
        self.assertLess(a.index("glPopClientAttrib();"), a.index("glNormal3fv("))
        self.assertIn("arrayKey != this->getNodeId() || arrayVertexCount != numverts", a)

    def test_switch_and_statistics(self):
        header, app = text(HEADER), text(APP)
        self.assertIn("static void setFaceArrays(bool on);", header)
        self.assertIn("static unsigned long long arrayDraws();", header)
        self.assertIn('"setFaceArrays"', app)
        self.assertIn('d.setItem("array_draws", number(SoBrepFaceSet::arrayDraws()));', app)
        self.assertIn("bool faceArraysOn = true;", self.src)


def _window_class(monitor, passes):
    tree = ast.parse(GATE.read_text(encoding="utf-8"))
    keep = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Window"]

    class Stamp:
        def __init__(self):
            self.passes = list(passes)

        def attach(self):
            return self

        def detach(self):
            pass
    namespace = {"time": time, "RenderStamp": Stamp, "stall_monitor": types.SimpleNamespace(active=lambda: monitor),
                 "PartGui": types.SimpleNamespace(displayStats=lambda *a: {})}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(GATE), "exec"), namespace)  # noqa: S102
    return namespace["Window"]


class LongestTurnHasARenderFloor(unittest.TestCase):
    def test_no_stall_events_but_render_passes(self):
        monitor = types.SimpleNamespace(events=[], ticks=0, threshold_ms=16.0, interval_ms=20, _last=None)
        window = _window_class(monitor, [3.8, 22.3, 9.0])
        with window() as w:
            monitor.ticks = 150
            monitor._last = time.perf_counter()
        self.assertEqual(w.max_cpu, 22.3)
        self.assertEqual(w.max_block, 22.3)
        self.assertEqual(w.longest_pass, 22.3)
        self.assertEqual(w.ratio, 0.0)  # the stall share is unchanged: still events over ticks

    def test_stall_events_still_lead_and_an_open_gap_counts_for_wall(self):
        monitor = types.SimpleNamespace(events=[], ticks=0, threshold_ms=16.0, interval_ms=20, _last=None)
        window = _window_class(monitor, [5.0])
        with window() as w:
            monitor.events.append({"at_s": time.perf_counter(), "blocked_ms": 40.0, "cpu_ms": 38.0})
            monitor.ticks = 10
            monitor._last = time.perf_counter() - 0.08  # a turn of about 60 ms whose tick has not run yet
        self.assertEqual(w.max_cpu, 38.0)
        self.assertGreater(w.max_block, 55.0)

    def test_gate_prints_the_floor_and_checks_the_heartbeat(self):
        source = GATE.read_text(encoding="utf-8")
        self.assertIn("longest render pass %.1f ms, %d ticks", source)
        self.assertIn("the heartbeat ran (%d ticks of about %.0f)", source)
        self.assertIn("        gate_g1e(name, obj)\n", source)
        self.assertIn("vertex arrays and the per-corner draw give the same frame (%d pixels differ)", source)


if __name__ == "__main__":
    unittest.main()
