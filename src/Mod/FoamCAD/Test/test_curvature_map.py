# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-32: curvature map values, colours, grid and combs (`foamcad.cad.curvature_map`)."""

from __future__ import annotations

import ast
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import curvature_map as cm  # noqa: E402

_GUI = Path(__file__).resolve().parents[1] / "Gui" / "curvature_map.py"


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def __getitem__(self, i):
        return (self.x, self.y, self.z)[i]

    def __add__(self, o):
        return _Vec(self.x + o.x, self.y + o.y, self.z + o.z)

    def __mul__(self, k):
        return _Vec(self.x * k, self.y * k, self.z * k)


class _Face:
    """A sphere-like face: OCC's sign (negative for a forward convex face)."""

    def __init__(self, raw=(-0.1, -0.1), orientation="Forward", domain=lambda u, v: True):
        self.raw, self.Orientation, self.domain = raw, orientation, domain
        self.ParameterRange = (0.0, 1.0, 0.0, 1.0)

    def curvatureAt(self, u, v):  # noqa: N802 - FoamCAD API
        if self.raw is None:
            raise RuntimeError("pole")
        return self.raw

    def isPartOfDomain(self, u, v):  # noqa: N802
        return self.domain(u, v)

    def valueAt(self, u, v):  # noqa: N802
        return _Vec(u, v, 0.0)


class _Box:
    def __init__(self, d):
        self.DiagonalLength = d

    def add(self, other):
        self.DiagonalLength = max(self.DiagonalLength, other.DiagonalLength)


class _Arc:
    """A unit-speed circle of radius r in the xy plane."""

    def __init__(self, r, straight=False):
        self.r, self.straight = r, straight
        self.ParameterRange = (0.0, math.pi / 2)
        self.BoundBox = _Box(2 * r * math.sqrt(2))

    def valueAt(self, t):  # noqa: N802
        return _Vec(self.r * math.cos(t), self.r * math.sin(t), 0.0)

    def curvatureAt(self, t):  # noqa: N802
        if self.straight:
            raise RuntimeError("no normal")
        return 1.0 / self.r

    def normalAt(self, t):  # noqa: N802
        return _Vec(-math.cos(t), -math.sin(t), 0.0)


class OptionTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(cm.options(), cm.DEFAULTS)

    def test_refusals_name_the_option(self):
        for bad, word in (({"quantity": "torsion"}, "quantity"), ({"range": [1, 0]}, "range"),
                          ({"range": [0, float("inf")]}, "range"), ({"range": 3}, "range"),
                          ({"combs": 1}, "combs"), ({"comb_samples": 1}, "comb_samples"),
                          ({"comb_samples": 2.0}, "comb_samples"), ({"comb_scale": 0}, "comb_scale"),
                          ({"comb_scale": True}, "comb_scale"), ({"hue": 1}, "unknown")):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as caught:
                    cm.options(bad)
                self.assertIn(word, str(caught.exception))

    def test_range_is_normalised_to_floats(self):
        self.assertEqual(cm.options({"range": (-1, 2)})["range"], [-1.0, 2.0])


class SignTests(unittest.TestCase):
    def test_convex_is_positive_on_either_orientation(self):
        # OCC: a forward convex face reports -1/r; a reversed (cavity) face also -1/r,
        # and the cavity is concave from the material side.
        self.assertEqual(cm.principal(_Face((-0.1, -0.1)), 0, 0), (0.1, 0.1))
        self.assertEqual(cm.principal(_Face((-0.1, -0.1), "Reversed"), 0, 0), (-0.1, -0.1))

    def test_singular_points_have_no_value(self):
        self.assertIsNone(cm.principal(_Face(None), 0, 0))
        self.assertIsNone(cm.principal(_Face((float("nan"), 0.0)), 0, 0))
        self.assertIsNone(cm.quantity(None, "mean"))

    def test_a_singular_vertex_takes_the_value_just_inside(self):
        class _Pole(_Face):
            def curvatureAt(self, u, v):  # noqa: N802
                if v == 1.0:
                    raise RuntimeError("pole")
                return (-0.1, -0.1)

        self.assertIsNone(cm.principal(_Pole(), 0.5, 1.0))
        self.assertEqual(cm._principal_near(_Pole(), 0.5, 1.0), (0.1, 0.1))
        self.assertIsNone(cm._principal_near(_Face(None), 0.5, 1.0))

    def test_quantities(self):
        k = (0.2, -0.1)
        self.assertAlmostEqual(cm.quantity(k, "gaussian"), -0.02)
        self.assertAlmostEqual(cm.quantity(k, "mean"), 0.05)
        self.assertEqual((cm.quantity(k, "max"), cm.quantity(k, "min")), (0.2, -0.1))


class ColourTests(unittest.TestCase):
    def test_scale_runs_blue_green_red(self):
        self.assertEqual(cm.colour(0.0, 0.0, 1.0), (0.0, 0.0, 1.0))
        self.assertEqual(cm.colour(0.5, 0.0, 1.0), (0.0, 1.0, 0.0))
        self.assertEqual(cm.colour(1.0, 0.0, 1.0), (1.0, 0.0, 0.0))
        self.assertEqual(cm.colour(9.0, 0.0, 1.0), (1.0, 0.0, 0.0))  # clamped
        self.assertEqual(cm.colour(None, 0.0, 1.0), cm.NO_VALUE)

    def test_auto_range_ignores_spikes_and_never_collapses(self):
        values = [0.01 * i for i in range(100)] + [50.0, None]
        low, high = cm.auto_range(values)
        self.assertLess(high, 1.0)
        self.assertGreaterEqual(low, 0.0)
        flat = cm.auto_range([0.1] * 10)
        self.assertLess(flat[0], 0.1)
        self.assertGreater(flat[1], 0.1)
        self.assertLess(cm.auto_range([None])[0], cm.auto_range([None])[1])


class GridTests(unittest.TestCase):
    def test_grid_reports_signed_extremes_and_tightest_radius(self):
        got = cm.grid(_Face((-0.1, -0.05)), 3)
        self.assertEqual((got["samples_per_side"], got["samples"]), (3, 9))
        self.assertEqual(got["ranges_per_mm"]["max"], [0.1, 0.1])
        self.assertEqual(got["ranges_per_mm"]["min"], [0.05, 0.05])
        self.assertAlmostEqual(got["min_radius_mm"], 10.0)
        self.assertEqual(len(got["at"]), 3)

    def test_grid_skips_trimmed_away_points(self):
        got = cm.grid(_Face(domain=lambda u, v: u < 0.5), 4)
        self.assertEqual(got["samples"], 8)

    def test_flat_face_has_no_radius(self):
        got = cm.grid(_Face((0.0, 0.0)), 2)
        self.assertIsNone(got["min_radius_mm"])
        self.assertIsNone(cm.grid(_Face(None), 2)["ranges_per_mm"]["mean"])


class CombTests(unittest.TestCase):
    def test_teeth_point_away_from_the_centre_with_one_scale(self):
        small, large = _Arc(5.0), _Arc(10.0)
        got = cm.combs([small, large], 3, scale=10.0)
        self.assertEqual(got["max_curvature"], 0.2)
        (p, tip), = got["edges"][0][:1]
        self.assertAlmostEqual(tip.x - p.x, 2.0)  # outward, k * scale
        p, tip = got["edges"][1][0]
        self.assertAlmostEqual(tip.x - p.x, 1.0)  # half the curvature, half the tooth

    def test_auto_scale_sizes_the_longest_tooth(self):
        arc = _Arc(5.0)
        got = cm.combs([arc], 4)
        p, tip = got["edges"][0][0]
        self.assertAlmostEqual(tip.x - p.x, cm.COMB_SHARE * arc.BoundBox.DiagonalLength)

    def test_straight_edges_have_flat_combs(self):
        got = cm.combs([_Arc(5.0, straight=True)], 3)
        self.assertEqual(got["max_curvature"], 0.0)
        self.assertTrue(all(p is tip for p, tip in got["edges"][0]))


class GuiSourceTests(unittest.TestCase):
    def test_gui_overlay_is_unpickable_and_per_vertex(self):
        source = _GUI.read_text(encoding="utf-8")
        for token in ("UNPICKABLE", "PER_VERTEX_INDEXED", "partIndex", "coordIndex"):
            with self.subTest(token=token):
                self.assertIn(token, source)


class _Surface:
    def __init__(self, fail=()):
        self.fail, self.asked = set(fail), []

    def parameter(self, point):
        self.asked.append((point.x, point.y, point.z))
        if (point.x, point.y, point.z) in self.fail:
            raise RuntimeError("no projection")
        return point.x, point.y


class _SurfaceFace(_Face):
    def __init__(self, surface, **kw):
        super().__init__(**kw)
        self.Surface = surface


class _CountingShape:
    def __init__(self, faces):
        self._faces, self.reads = faces, 0

    @property
    def Faces(self):  # noqa: N802 - FoamCAD API
        self.reads += 1  # every read of Part's Faces builds a new list of face objects
        return self._faces


class _FakeFoamApp:
    Vector = _Vec


class VertexPrincipalTests(unittest.TestCase):
    """BUG-2653: the per-vertex read behind Curvature Map, done by CAD.CURVATURE's ``vertices`` mode."""

    def setUp(self):
        from _module_stubs import patch_modules

        patcher = patch_modules({"FoamApp": _FakeFoamApp})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_principal_per_point_with_none_where_a_point_does_not_project(self):
        surface = _Surface(fail={(9.0, 9.0, 9.0)})
        shape = _CountingShape([_SurfaceFace(_Surface()), _SurfaceFace(surface, raw=(-0.2, -0.1))])
        got = cm.vertex_principal(shape, {2: [(0.1, 0.2, 0.0), [9.0, 9.0, 9.0]]})
        self.assertEqual(got, {2: [(0.2, 0.1), None]})
        self.assertEqual(surface.asked, [(0.1, 0.2, 0.0), (9.0, 9.0, 9.0)])

    def test_the_shape_faces_are_read_once_not_per_face(self):
        shape = _CountingShape([_SurfaceFace(_Surface()) for _ in range(5)])
        cm.vertex_principal(shape, {i: [(0.5, 0.5, 0.0)] for i in range(1, 6)})
        self.assertEqual(shape.reads, 1)

    def test_vertex_values_is_a_quantity_of_the_principal_values(self):
        shape = _CountingShape([_SurfaceFace(_Surface(), raw=(-0.2, -0.1))])
        points = {1: [(0.5, 0.5, 0.0)]}
        principal = cm.vertex_principal(shape, points)
        for name in cm.QUANTITIES:
            with self.subTest(name=name):
                self.assertEqual(cm.vertex_values(shape, points, name),
                                 {1: [cm.quantity(principal[1][0], name)]})


class _Doc:
    Name = "Doc"


class _Obj:
    def __init__(self, name):
        self.Name, self.Document = name, _Doc()


class _Receipt:
    def __init__(self):
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class _Artifact:
    kind = "curvature_vertices"

    def __init__(self, principal):
        self.payload = {"principal": principal}


class _Result:
    def __init__(self, principal=None, message=""):
        self.message = message
        self.artifacts = [] if principal is None else [_Artifact(principal)]


class MapRequestTests(unittest.TestCase):
    """BUG-2653: Curvature Map asks CAD.CURVATURE (a worker) for the vertex curvatures instead of reading them."""

    def setUp(self):
        from Gui import curvature_map as gui_map

        self.gui = gui_map
        self.calls = []
        self.addCleanup(lambda: [gui_map._PRINCIPAL.pop(k) for k in gui_map._PRINCIPAL.keys()])

    def invoke(self, command_id, then=None, **params):
        receipt = _Receipt()
        self.calls.append((command_id, params, then, receipt))
        return receipt

    def site(self, name, stamp=(1, 2, 3)):
        return self.gui.Site(_Obj(name), None, None, 2, {1: [0, 1]},
                             {1: [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]}, stamp)

    def test_one_read_per_body_with_its_vertices_and_the_values_kept_per_mesh(self):
        ready = []
        a, b = self.site("A"), self.site("B")
        request = self.gui.MapRequest([a, b], lambda r: ready.append(r) or "drawn", self.invoke)
        self.assertEqual([(c[0], c[1]["target"]) for c in self.calls],
                         [("CAD.CURVATURE", "A"), ("CAD.CURVATURE", "B")])
        self.assertEqual(self.calls[0][1]["vertices"], {"1": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]})
        self.assertFalse(request.done)
        self.calls[0][2](_Result({"1": [[0.25, 0.0], None]}))
        self.assertFalse(request.done)
        self.assertEqual(a.principal(), {1: [(0.25, 0.0), None]})
        self.calls[1][2](_Result({"1": [[0.1, 0.1], [0.1, 0.1]]}))
        self.assertTrue(request.done)
        self.assertEqual((request.outcome, request.result, ready), ("adopted", "drawn", [request]))
        self.assertIsNone(self.site("A", stamp=(9, 9, 9)).principal(), "a new mesh asks again")
        self.assertIsNotNone(self.site("B").principal())

    def test_a_failed_read_finishes_failed_and_keeps_nothing(self):
        done = []
        request = self.gui.MapRequest([self.site("A")], lambda r: "failed", self.invoke)
        request.add_done_callback(done.append)
        self.calls[0][2](_Result(None, message="worker crashed"))
        self.assertEqual((request.done, request.outcome, request.detail, done),
                         (True, "failed", "worker crashed", [request]))
        self.assertIsNone(self.site("A").principal())

    def test_cancel_cancels_the_reads_and_a_late_answer_is_ignored(self):
        ready, done = [], []
        request = self.gui.MapRequest([self.site("A")], ready.append, self.invoke)
        request.add_done_callback(done.append)
        request.cancel()
        self.assertTrue(self.calls[0][3].cancelled)
        self.assertEqual((request.done, request.outcome, ready, done), (True, "cancelled", [], [request]))
        self.calls[0][2](_Result({"1": [[0.25, 0.0], None]}))
        self.assertIsNone(self.site("A").principal())

    def test_a_synchronous_invoke_finishes_in_the_call(self):
        def inline(command_id, **params):  # no `then`: family_async.call calls back with the result
            return _Result({"1": [[0.25, 0.0], [0.25, 0.0]]})

        request = self.gui.MapRequest([self.site("A")], lambda r: "drawn", inline)
        self.assertEqual((request.done, request.result), (True, "drawn"))
        self.assertIsNotNone(self.site("A").principal())

    def test_no_document_fails_instead_of_waiting_forever(self):
        request = self.gui.MapRequest([self.site("A")], lambda r: None,
                                      lambda command_id, then=None, **params: None)
        self.assertEqual((request.done, request.outcome), (True, "failed"))

    def sliced(self, other):
        """A sliced read whose object gets another mesh after its first step; *other*: what `renewed` does then."""
        old, turns, read = self.site("A"), [], []
        on_mesh = [True]

        def steps(label):
            for _step in range(3):
                read.append(label)
                yield

        old.steps, old.current, old.renewed = lambda: steps("old"), lambda: on_mesh[0], other
        new = self.site("B")
        new.steps, new.current = lambda: steps("new"), lambda: True
        budget, self.gui.STEP_BUDGET_S = self.gui.STEP_BUDGET_S, 0.0   # one step a turn
        self.addCleanup(setattr, self.gui, "STEP_BUDGET_S", budget)
        self.new = new
        request = self.gui.MapRequest([old], lambda r: None, self.invoke, turns.append)
        turns.pop()()
        on_mesh[0] = False
        while turns:
            turns.pop()()
        return request, read

    def test_a_mesh_swapped_between_two_steps_is_read_from_the_start(self):  # BUG-5024
        request, read = self.sliced(lambda: self.new)
        self.assertEqual(read, ["old", "new", "new", "new"])
        self.assertEqual([c[1]["target"] for c in self.calls], ["B"])
        self.assertFalse(request.failure)

    def test_a_body_deleted_between_two_steps_fails_the_read(self):  # BUG-5024
        def gone():
            raise ValueError("A is not in the document")

        request, read = self.sliced(gone)
        self.assertEqual((read, self.calls), (["old"], []))
        self.assertEqual((request.outcome, request.detail), ("failed", "A is not in the document"))


def _function(tree, name):
    return next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name)


def _called(node) -> set:
    names = set()
    for call in ast.walk(node):
        if isinstance(call, ast.Call):
            f = call.func
            names.add(f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", ""))
    return names


class OffGuiThreadTests(unittest.TestCase):
    """BUG-2653: the old Curvature Map read every view-mesh vertex's curvature on the GUI thread (~2 min on the
    pavilion: CurvatureMap 114.9 s, SurfaceQuality 117.8 s in the b8 sweep)."""

    root = Path(__file__).resolve().parents[1]

    def test_the_tool_asks_a_worker_and_draws_only_from_kept_values(self):
        tree = ast.parse((self.root / "Gui" / "commands_gp7.py").read_text(encoding="utf-8"))
        tool = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "CurvatureMap")
        apply = _function(tool, "apply")
        calls = _called(apply)
        self.assertIn("MapRequest", calls)
        self.assertIn("reads", calls, "apply asks what is not kept before drawing")
        self.assertNotIn("show", calls, "apply must not draw (read the curvatures) itself; draw() does, once kept")
        self.assertNotIn("vertex_values", _called(tool))
        self.assertNotIn("vertex_principal", _called(tool))

    def test_a_rebuilt_mesh_is_read_in_a_worker(self):
        tree = ast.parse((self.root / "Gui" / "curvature_map.py").read_text(encoding="utf-8"))
        rebuilt = _function(tree, "mesh_rebuilt")
        self.assertIn("MapRequest", _called(rebuilt))
        self.assertNotIn("vertex_principal", _called(rebuilt))
        self.assertNotIn("vertex_values", _called(tree))

    def test_view_coordinates_are_converted_once(self):
        tree = ast.parse((self.root / "Gui" / "curvature_map.py").read_text(encoding="utf-8"))
        site = _function(tree, "site")
        nested = [n for n in ast.walk(site) if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Subscript)]
        self.assertEqual(nested, [], "points[k][i] per vertex re-reads Coin vectors (~40 s on the pavilion)")

    def test_curvature_is_not_an_instant_op(self):
        import json

        ops = json.loads((self.root / "Resources" / "instant-ops.json").read_text(encoding="utf-8"))["ops"]
        self.assertIs(ops["CAD.CURVATURE"]["instant"], False)


class NodeParameterTests(unittest.TestCase):
    """BUG-2655: projecting each of the pavilion's 169k BSpline view vertices took ~1 min; the GUI now sends the
    triangulation nodes' (u, v) and the worker uses them when they evaluate to the point."""

    def setUp(self):
        from _module_stubs import patch_modules

        patcher = patch_modules({"FoamApp": _FakeFoamApp})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_matching_uv_is_used_without_projecting(self):
        surface = _Surface()
        shape = _CountingShape([_SurfaceFace(surface, raw=(-0.2, -0.1))])
        got = cm.vertex_principal(shape, {1: [[0.1, 0.2, 0.0, 0.1, 0.2], [0.3, 0.4, 0.0, 0.3, 0.4]]})
        self.assertEqual(got, {1: [(0.2, 0.1), (0.2, 0.1)]})
        self.assertEqual(surface.asked, [], "no projection when the node parameters match")

    def test_a_uv_that_does_not_reach_the_point_is_projected(self):
        surface = _Surface()
        shape = _CountingShape([_SurfaceFace(surface)])
        got = cm.vertex_principal(shape, {1: [[0.1, 0.2, 0.0, 0.5, 0.5], [0.3, 0.4, 0.0], [0.6, 0.7, 0.0, None, None]]})
        self.assertEqual(got, {1: [(0.1, 0.1)] * 3})
        self.assertEqual(surface.asked, [(0.1, 0.2, 0.0), (0.3, 0.4, 0.0), (0.6, 0.7, 0.0)])

    def test_each_face_is_evaluated_on_its_surface_not_through_the_face(self):
        # Part's Face.valueAt / curvatureAt build an adaptor per call (~0.16 ms on the pavilion: 17 of its 18 s).
        class _Geom(_Surface):
            def value(self, u, v):
                return _Vec(u, v, 0.0)

            def curvature(self, u, v, kind):
                return {"Min": -0.3, "Max": -0.1}[kind]

        class _SlowFace(_SurfaceFace):
            def valueAt(self, u, v):  # noqa: N802
                raise AssertionError("Face.valueAt per point")

            def curvatureAt(self, u, v):  # noqa: N802
                raise AssertionError("Face.curvatureAt per point")

        surface = _Geom()
        shape = _CountingShape([_SlowFace(surface), _SlowFace(_Geom(), orientation="Reversed")])
        got = cm.vertex_principal(shape, {1: [[0.1, 0.2, 0.0, 0.1, 0.2]], 2: [[0.5, 0.5, 0.0, 0.5, 0.5]]})
        self.assertEqual(got, {1: [(0.3, 0.1)], 2: [(-0.3, -0.1)]})
        self.assertEqual(surface.asked, [])

    def test_the_tolerance_admits_float32_points_only(self):
        face = _Face()
        self.assertEqual(cm._node_parameters(face, [100.0 + 1e-5, 2.0, 0.0, 100.0, 2.0]), (100.0, 2.0))
        self.assertIsNone(cm._node_parameters(face, [100.01, 2.0, 0.0, 100.0, 2.0]))

    def test_the_gui_sends_each_vertex_with_its_node_parameters(self):
        from Gui import curvature_map as gui_map

        class _Meshed:
            def getUVNodes(self):  # noqa: N802 - FoamCAD API
                return [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]

        class _Bare:
            def getUVNodes(self):  # noqa: N802
                raise RuntimeError("Face has no triangulation")

        self.assertEqual(gui_map._uv_nodes(_Meshed(), [4, 5, 6]), [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)])
        self.assertIsNone(gui_map._uv_nodes(_Meshed(), [4, 5, 6, 7]), "a different triangulation: project")
        self.assertIsNone(gui_map._uv_nodes(_Bare(), [0, 1]))


class _BoundBox:
    def __init__(self, low, high):
        self.XMin, self.YMin, self.ZMin = low
        self.XMax, self.YMax, self.ZMax = high

    @property
    def DiagonalLength(self):  # noqa: N802 - FoamCAD API
        return math.dist((self.XMin, self.YMin, self.ZMin), (self.XMax, self.YMax, self.ZMax))

    def add(self, other):
        self.XMin, self.YMin, self.ZMin = (min(a, b) for a, b in zip(
            (self.XMin, self.YMin, self.ZMin), (other.XMin, other.YMin, other.ZMin)))
        self.XMax, self.YMax, self.ZMax = (max(a, b) for a, b in zip(
            (self.XMax, self.YMax, self.ZMax), (other.XMax, other.YMax, other.ZMax)))


class _BoxedArc(_Arc):
    def __init__(self, r, straight=False):
        super().__init__(r, straight)
        self.BoundBox = _BoundBox((0.0, 0.0, 0.0), (r, r, 0.0))


class WorkerTeethTests(unittest.TestCase):
    """BUG-2656: the comb teeth were read on the GUI thread; the worker now sends them as plain data and the GUI
    only scales them (`comb_lines`), with the same lines `combs` drew."""

    def _same(self, edges, scale):
        old = cm.combs(edges, 5, scale)
        sent = cm.teeth(edges, 5)
        box = sent["box"]
        extent = math.dist(box[:3], box[3:])
        new = cm.comb_lines(sent["edges"], extent, scale)
        self.assertAlmostEqual(new["scale"], old["scale"])
        self.assertEqual(new["max_curvature"], old["max_curvature"])
        for old_row, new_row in zip(old["edges"], new["edges"], strict=True):
            for (p, tip), (base, new_tip) in zip(old_row, new_row, strict=True):
                for a, b in zip((p.x, p.y, p.z, tip.x, tip.y, tip.z), base + new_tip):
                    self.assertAlmostEqual(a, b)

    def test_worker_teeth_draw_the_same_combs(self):
        self._same([_BoxedArc(5.0), _BoxedArc(10.0)], None)
        self._same([_BoxedArc(5.0), _BoxedArc(10.0)], 10.0)
        self._same([_BoxedArc(5.0, straight=True)], None)

    def test_teeth_are_plain_lists(self):
        sent = cm.teeth([_BoxedArc(5.0), _BoxedArc(5.0, straight=True)], 3)
        self.assertEqual(len(sent["edges"][0][0]), 7)
        self.assertEqual(len(sent["edges"][1][0]), 4)
        self.assertEqual(sent["box"], [0.0, 0.0, 0.0, 5.0, 5.0, 0.0])
        self.assertEqual(cm.teeth([], 3), {"edges": [], "box": None})


class _Shape:
    def hashCode(self):  # noqa: N802 - FoamCAD API
        return 7


class _ShapedObj(_Obj):
    def __init__(self, name):
        super().__init__(name)
        self.Shape = _Shape()


class _TeethArtifact:
    kind = "curvature_teeth"

    def __init__(self, rows):
        self.payload = {"object": "A", "edges": rows, "box": [0, 0, 0, 1, 1, 1]}


class TeethRequestTests(unittest.TestCase):
    """BUG-2656: comb teeth are a `MapRequest` read like the vertex curvatures."""

    def setUp(self):
        from Gui import curvature_map as gui_map

        self.gui = gui_map
        self.calls = []
        self.addCleanup(lambda: [gui_map._TEETH.pop(k) for k in gui_map._TEETH.keys()])

    def invoke(self, command_id, then=None, **params):
        self.calls.append((command_id, params, then))
        return _Receipt()

    def test_teeth_are_read_in_the_worker_and_kept_per_shape_edges_and_count(self):
        ask = self.gui.Teeth(_ShapedObj("A"), [2, 3], 9)
        request = self.gui.MapRequest([ask], lambda r: "drawn", self.invoke)
        self.assertEqual(self.calls[0][:2], ("CAD.CURVATURE", {"target": "A", "teeth": {"samples": 9, "edges": [2, 3]}}))
        self.assertIsNone(ask.kept())
        rows = [[[0.0, 0.0, 0.0, 0.0]]]
        self.calls[0][2](SimpleNamespace(artifacts=[_TeethArtifact(rows)], message=""))
        self.assertEqual((request.done, request.outcome), (True, "adopted"))
        self.assertEqual(ask.kept(), {"edges": rows, "box": [0, 0, 0, 1, 1, 1]})
        self.assertIsNone(self.gui.Teeth(_ShapedObj("A"), [2], 9).kept(), "other edges ask again")
        self.assertIsNone(self.gui.Teeth(_ShapedObj("A"), [2, 3], 10).kept(), "another count asks again")

    def test_a_vertex_answer_does_not_land_teeth(self):
        ask = self.gui.Teeth(_ShapedObj("A"), [], 9)
        request = self.gui.MapRequest([ask], lambda r: None, self.invoke)
        self.calls[0][2](_Result({"1": [[0.1, 0.1]]}))
        self.assertEqual(request.outcome, "failed")
        self.assertIsNone(ask.kept())

    def test_nothing_to_read_finishes_at_once(self):
        request = self.gui.MapRequest([], lambda r: "drawn", self.invoke)
        self.assertEqual((request.done, request.result, self.calls), (True, "drawn", []))


class DisplayDrawsOnlyKeptTests(unittest.TestCase):
    """BUG-2656/2657: `CurvatureDisplay` (the tool's and the agent capture's drawing) never reads a curvature."""

    def test_the_display_calls_no_read(self):
        tree = ast.parse(_GUI.read_text(encoding="utf-8"))
        display = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "CurvatureDisplay")
        self.assertEqual(_called(display) & {"vertex_principal", "vertex_values", "edge_teeth", "combs", "teeth",
                                             "curvatureAt"}, set())
        self.assertIn("comb_lines", _called(display))


if __name__ == "__main__":
    unittest.main()
