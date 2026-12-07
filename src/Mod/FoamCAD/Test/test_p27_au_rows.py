# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 6 lane AU: BUG-3664 (Shell of the drone airframe), BUG-4127 (Offset Face kernel text),
BUG-4125 (document inventory time), on plain doubles.

The geometry was probed headless on copies of Pusher_Drone.foamcad and Pavilion_Shell.FCStd (lane record
fix-AU/FIXES.md); these pin the decisions around it.
"""
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from foamcad.direct import handlers, stack


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __sub__(self, o):
        return _Vec(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, k):
        return _Vec(self.x * k, self.y * k, self.z * k)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def normalize(self):
        return self * (1.0 / self.dot(self) ** 0.5)

    @property
    def Length(self):
        return self.dot(self) ** 0.5


class SurfaceOfRevolution:
    """A dome about the x axis: radius 14 at v=0 down to ``end`` at v=1."""

    def __init__(self, end):
        self.Location, self.Direction, self.end = _Vec(0, 0, 0), _Vec(-1, 0, 0), end

    def value(self, _u, v):
        return _Vec(100 * v, 14 + (self.end - 14) * v, 0)


class _Face:
    def __init__(self, surface, offsets=()):
        self.Surface, self.ParameterRange, self.offsets = surface, (0.0, 6.28, 0.0, 1.0), offsets
        self.BoundBox = SimpleNamespace(DiagonalLength=130.0)

    def copy(self):
        return self

    def makeOffsetShape(self, value, _tol, fill=False):
        if abs(value) in self.offsets:
            return SimpleNamespace(Solids=[object()], isValid=lambda: True)
        raise RuntimeError("GeomAdaptor_Surface::EvalD0: evaluation failed")


_POLE = "revolved surface that closes to a point on its axis"


class TestShellFaceReasons(unittest.TestCase):
    """BUG-3664 (R738): the airframe Shell said 'use a thinner wall' at 3, 0.3 and 0.01 mm; its boom tail caps fail
    at any thickness. The hint is given only when a thinner wall offsets every refusing face."""

    def test_pole_cap_is_named_and_gets_no_thinner_hint(self):
        text = stack._tight_faces_text([(8, _POLE, "any", None), (29, _POLE, "any", None)], 0.01)
        self.assertIn("Face8 and Face29 (each a revolved surface that closes to a point on its axis) cannot be "
                      "offset inward at any thickness (they fail at 0.0001 mm too)", text)
        self.assertIn("a thinner wall does not help", text)
        self.assertNotIn("use a thinner wall", text)
        self.assertTrue(handlers._TIGHT_FACE.search(text))

    def test_mixed_reasons_give_no_thinner_hint(self):
        text = stack._tight_faces_text([(9, "freeform surface", "thinner", None), (8, _POLE, "any", None)], 0.3)
        self.assertIn("Face9 (a freeform surface) cannot be offset inward by 0.3 mm (a 0.03 mm wall offsets it)", text)
        self.assertNotIn("use a thinner wall", text)

    def test_thinner_hint_only_when_every_face_takes_one(self):
        text = stack._tight_faces_text([(9, "freeform surface", "thinner", None),
                                        (11, "freeform surface", "thinner", None)], 3)
        self.assertIn("Face9 and Face11 (each a freeform surface) cannot be offset inward by 3 mm (a 0.3 mm wall "
                      "offsets them); use a thinner wall, or open those faces too", text)

    def test_smaller_only_is_not_a_thinner_hint(self):
        text = stack._tight_faces_text([(9, "freeform surface", "smaller", None)], 3)
        self.assertIn("cannot be offset inward by 3 mm, nor by 0.3 mm", text)
        self.assertNotIn("use a thinner wall", text)

    def test_radius_text_unchanged(self):
        self.assertEqual(stack._tight_faces_text([(13, "cylinder", "radius", 0.5)], 1.3),
                         "Face13 (a cylinder of radius 0.5 mm) is tighter than the 1.3 mm wall; use a wall under "
                         "0.5 mm, or open that face too")

    def test_verdict_probes_a_tenth_then_a_tiny_wall(self):
        self.assertEqual(stack._face_verdict(_Face(None, offsets=(0.3,)), 3), "thinner")
        self.assertEqual(stack._face_verdict(_Face(None, offsets=(0.001,)), 3), "smaller")
        self.assertEqual(stack._face_verdict(_Face(None), 3), "any")

    def test_pole_detection(self):
        self.assertTrue(stack._closes_on_axis(_Face(SurfaceOfRevolution(0.0))))
        self.assertFalse(stack._closes_on_axis(_Face(SurfaceOfRevolution(5.0))))
        self.assertEqual(stack._face_words(_Face(SurfaceOfRevolution(0.0))), _POLE)

    def test_lead_text_starts_at_the_first_face(self):
        reason = stack._tight_faces_text([(9, "freeform surface", "smaller", None), (8, _POLE, "any", None)], 3)
        self.assertEqual(handlers._tight_part("DIRECT.SHELL: Shell failed: " + reason), reason)

    def test_column_shell_names_every_refusing_face(self):
        source = Path(stack.__file__).read_text(encoding="utf-8")
        body = source[source.index("def column_shell("):source.index("def compute_shell(")]
        self.assertIn("tight.append(_tight_entry(face, index, t))", body)
        self.assertIn("raise ShellFaceError(_tight_faces_text(tight, t))", body)


class TestOffsetKernelText(unittest.TestCase):
    """BUG-4127 (R114): Offset Face on the spinner's OffsetFace said 'GeomAPI_PointsToBSplineSurface: Surface not
    done'; the band route's kernel failure goes on to the slab route with a reason in words."""

    def test_reason_in_words(self):
        text = stack._unextendable("Face8", -1.7)
        self.assertTrue(text.startswith("Offset of Face8 by -1.7 mm could not be built"))
        for raw in ("GeomAPI", "Surface not done", "BSpline"):
            self.assertNotIn(raw, text)

    def test_kernel_failure_of_band_route_is_caught(self):
        source = Path(stack.__file__).read_text(encoding="utf-8")
        body = source[source.index("def compute_offset_face("):source.index("_COMPUTE = {")]
        self.assertIn("DirectEditError(_unextendable(names, distance_mm))", body)
        self.assertLess(body.index("except DirectEditError as exc:"), body.index("except Exception:"))


class _Measured:
    """A shape that records which thread read each measurement and how often BRepCheck ran."""

    def __init__(self, faces, log):
        self.faces, self.log, self.ShapeType = faces, log, "Compound"
        self.Solids, self.Shells, self.CenterOfMass = (), (), None
        self.Faces, self.Edges, self.Vertexes = [0] * faces, [0] * faces, [0] * faces

    def _seen(self, what):
        self.log.append((what, threading.current_thread().name))

    @property
    def Area(self):
        self._seen("Area")
        return float(self.faces)

    def countElement(self, kind):
        return {"Face": self.faces, "Solid": 0, "Shell": 0, "Edge": self.faces, "Vertex": self.faces}[kind]

    def optimalBoundingBox(self, *_flags):
        self._seen("box")
        return SimpleNamespace(XMin=0.0, YMin=0.0, ZMin=0.0, XMax=1.0, YMax=2.0, ZMax=float(self.faces),
                               isValid=lambda: True)

    def isNull(self):
        return False

    def isClosed(self):
        return True

    def isValid(self):
        self._seen("isValid")
        return True

    def isEqual(self, other):
        return other is self

    def isPartner(self, other):
        return other is self


class _Obj:
    def __init__(self, name, shape):
        self.Name = self.Label = name
        self.TypeId, self.State, self.OutList, self.InList, self.Shape = "Part::Feature", [], [], [], shape


class _Doc:
    def __init__(self, objects):
        self.Name = self.Label = "Doc"
        self.FileName, self.Restoring, self.Objects = "", False, objects

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


def _facade(doc):
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Facade
    from foamcad.revision import OperationJournal, RevisionGraph
    from foamcad.semantic.region import RegionTable

    return Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                  capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(), document=doc)


class TestInventoryMeasuresEveryShape(unittest.TestCase):
    """BUG-4125 (P10) and its follow-ups. The pavilion inventory took 333 s; lane AU's first fix left volume, area,
    centre and validity out of its 13 shapes over 500 faces (regression). Now every shape is measured, on a pool,
    and only the BRepCheck verdict of a shape over 500 faces is given on request (BUG-4131: off the owner thread)."""

    def setUp(self):
        from foamcad.query import read_models
        self.rm = read_models
        self.log = []
        self.big = _Measured(read_models.VALIDITY_ON_REQUEST_FACES + 1, self.log)
        self.small = _Measured(3, self.log)
        self.doc = _Doc([_Obj("Big", self.big), _Obj("Small", self.small)])
        with read_models._CACHE_LOCK:
            read_models._VALIDITY.clear()

    def _inventory(self):
        from foamcad.facade import Actor, Source
        from foamcad.query import Query, query_facade
        answer = query_facade(_facade(self.doc)).execute(Query("QUERY.DOCUMENT_INVENTORY", Actor.AGENT,
                                                               Source.API)).to_dict()
        self.assertEqual(answer["status"], "ANSWERED", answer.get("message"))
        return answer["payload"]

    def test_heavy_row_is_measured_but_its_validity_is_on_request(self):
        payload = self._inventory()
        rows = {r["name"]: r for r in payload["objects"]}
        self.assertEqual(rows["Big"]["area_mm2"], 501.0)
        self.assertEqual(rows["Big"]["face_count"], 501)
        self.assertEqual(rows["Big"]["bounding_box"], self.rm._tight_box(self.big))
        self.assertIsNone(rows["Big"]["is_valid_shape"])
        self.assertIs(rows["Small"]["is_valid_shape"], True)
        self.assertEqual(payload["on_request"]["fields"], ["is_valid_shape"])
        self.assertEqual(payload["on_request"]["objects"], ["Big"])
        self.assertIn("QUERY.GEOMETRY_PROPERTIES", payload["on_request"]["remedy"])
        self.assertNotIn("not_measured", payload)
        self.assertEqual(payload["counts"]["faces"], 504)
        self.assertEqual(sum(1 for what, _ in self.log if what == "isValid"), 1)  # Small only

    def test_validity_asked_on_request_is_reported_by_the_next_inventory(self):
        self.assertIs(self.rm.shape_validity(self.big), True)  # what QUERY.GEOMETRY_PROPERTIES runs
        payload = self._inventory()
        rows = {r["name"]: r for r in payload["objects"]}
        self.assertIs(rows["Big"]["is_valid_shape"], True)
        self.assertNotIn("on_request", payload)

    def test_live_session_measures_off_the_owner_thread(self):
        from concurrent.futures import ThreadPoolExecutor

        from foamcad.agent.session import SessionService
        owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="owner-gui")
        self.addCleanup(owner.shutdown)
        service = SessionService(_facade(self.doc), owner_mode="live_gui")
        service.set_owner_dispatcher(lambda callback: owner.submit(callback).result())
        answer = service.query({"query_id": "QUERY.DOCUMENT_INVENTORY"})
        rows = {r["name"]: r for r in answer["payload"]["objects"]}
        self.assertEqual(rows["Big"]["area_mm2"], 501.0)
        self.assertEqual(answer["payload"]["counts"]["faces"], 504)
        self.assertTrue(self.log)
        self.assertFalse([who for _what, who in self.log if who.startswith("owner-gui")], self.log)
        self.assertEqual(rows, {r["name"]: r for r in self._inventory()["objects"]})

    def test_shapes_are_measured_on_a_pool_largest_first(self):
        source = Path(self.rm.__file__).read_text(encoding="utf-8")
        body = source[source.index("def measure_rows("):source.index("def shape_validity(")]
        self.assertIn("ThreadPoolExecutor(workers", body)
        self.assertIn("work.sort(key=lambda item: -item[2])", body)

    def test_on_request_check_runs_on_the_session_thread_and_is_remembered(self):
        from concurrent.futures import ThreadPoolExecutor

        from foamcad.agent.session import SessionService
        owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="owner-gui")
        self.addCleanup(owner.shutdown)
        service = SessionService(_facade(self.doc), owner_mode="live_gui")
        service.set_owner_dispatcher(lambda callback: owner.submit(callback).result())
        answer = service.query({"query_id": "QUERY.GEOMETRY_PROPERTIES", "params": {"target": "Big"}})
        self.assertEqual(answer["status"], "ANSWERED", answer.get("message"))
        self.assertIs(answer["payload"]["shape"]["is_valid_shape"], True)
        self.assertEqual(answer["payload"]["shape"]["area_mm2"], 501.0)
        checks = [who for what, who in self.log if what == "isValid"]
        self.assertEqual(len(checks), 1)
        self.assertFalse(checks[0].startswith("owner-gui"), checks)
        rows = {r["name"]: r for r in self._inventory()["objects"]}
        self.assertIs(rows["Big"]["is_valid_shape"], True)

    def test_memo_drops_the_cheapest_entry(self):
        memo = []
        for cost in [5.0] + [0.06] * (self.rm.MASS_LIMIT + 3):
            self.rm._keep(memo, ("doc", object(), cost))
        self.assertEqual(len(memo), self.rm.MASS_LIMIT)
        self.assertIn(5.0, [entry[-1] for entry in memo])

    def test_element_count_without_lists(self):
        self.assertEqual(self.rm._face_count(SimpleNamespace(Faces=[1, 2])), 2)
        self.assertEqual(self.rm._face_count(self.small), 3)


class _Listless(_Measured):
    """BUG-4131: a shape whose sub-shape lists must not be built (one `Edges` read held the GIL 150 ms)."""

    @property
    def Faces(self):
        raise AssertionError("Faces listed")

    @property
    def Edges(self):
        raise AssertionError("Edges listed")

    @property
    def Vertexes(self):
        raise AssertionError("Vertexes listed")

    @Faces.setter
    def Faces(self, _value):
        pass

    @Edges.setter
    def Edges(self, _value):
        pass

    @Vertexes.setter
    def Vertexes(self, _value):
        pass


class _Slow(_Measured):
    """Area (GIL-free in Part) takes a while; isClosed stands for the Python side of a measurement."""

    state = None

    @property
    def Area(self):
        with self.state["lock"]:
            self.state["area"] += 1
            self.state["most_area"] = max(self.state["most_area"], self.state["area"])
        import time
        time.sleep(0.15)
        with self.state["lock"]:
            self.state["area"] -= 1
        return float(self.faces)

    def isClosed(self):
        with self.state["lock"]:
            self.state["python"] += 1
            self.state["most_python"] = max(self.state["most_python"], self.state["python"])
        import time
        time.sleep(0.02)
        with self.state["lock"]:
            self.state["python"] -= 1
        return True


class TestMeasuringKeepsTheWindowRunning(unittest.TestCase):
    """BUG-4131: the live inventory held the GUI thread about 13 s on the pavilion. The owner thread now only
    builds the rows; every measurement runs on the session thread's pool, one worker in Python at a time, the
    GIL-free integrals side by side; QUERY.GEOMETRY_PROPERTIES' face rows go there too."""

    def setUp(self):
        from foamcad.query import read_models
        self.rm = read_models
        self.log = []
        with read_models._CACHE_LOCK:
            read_models._VALIDITY.clear()
            read_models._AREAS.clear()

    def _service(self, doc):
        from concurrent.futures import ThreadPoolExecutor

        from foamcad.agent.session import SessionService
        owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="owner-gui")
        self.addCleanup(owner.shutdown)
        service = SessionService(_facade(doc), owner_mode="live_gui")
        service.set_owner_dispatcher(lambda callback: owner.submit(callback).result())
        return service

    def test_the_measuring_pool_stays_within_its_ceiling(self):
        from foamcad.compute import budget
        original = budget.core_budget
        self.addCleanup(setattr, budget, "core_budget", original)
        for cores, workers in ((32, self.rm.MEASURE_WORKERS_MAX), (2, 2), (0, 1)):
            budget.core_budget = lambda logical=None, _c=cores: _c
            self.assertEqual(self.rm._measure_workers(), workers)

    def test_measuring_hands_the_gil_on_every_millisecond_and_puts_the_interval_back(self):
        import sys
        before = sys.getswitchinterval()
        seen = []
        real = self.rm._measure_rows
        self.addCleanup(setattr, self.rm, "_measure_rows", real)
        self.rm._measure_rows = lambda *_a: seen.append(sys.getswitchinterval()) or 0
        with self.rm._quick_switch():  # a second session measuring at the same time
            self.rm.measure_rows({}, [])
            self.assertAlmostEqual(sys.getswitchinterval(), self.rm.QUICK_SWITCH_S)
        self.assertAlmostEqual(seen[0], self.rm.QUICK_SWITCH_S)
        self.assertAlmostEqual(sys.getswitchinterval(), before)

    def test_a_long_measurement_gives_the_owner_turns_and_puts_the_profile_back(self):
        import sys
        import threading
        import time as _time
        pace = self.rm.PACE_S
        n = 1000
        while True:  # one C call (`sum`) of over the pace
            start = _time.perf_counter()
            sum(range(n))
            if _time.perf_counter() - start > 1.5 * pace:
                break
            n *= 2
        turns = []
        before = sys.getprofile()
        with self.rm._paced(lambda: turns.append(sys.getprofile())):
            len("x")  # a short run: no turn
            self.assertEqual(turns, [])
            for _ in range(3):
                sum(range(n))  # a slow call: a turn after each
            self.assertEqual(len(turns), 3)
            del turns[:]
            end = _time.perf_counter() + 5 * pace
            while _time.perf_counter() < end:  # Python and short calls add up: turns, fewer than the calls
                len("x")
            self.assertTrue(3 <= len(turns) <= 6, turns)
        self.assertIs(sys.getprofile(), before)
        del turns[:]
        lock = threading.Lock()
        lock.acquire()
        with self.rm._paced(lambda: turns.append(sys.getprofile())):
            _time.sleep(3 * pace)  # waits keep the GIL free: no turn
            lock.acquire(timeout=3 * pace)
        self.assertEqual(turns, [])
        with self.rm._paced(lambda: turns.append(sys.getprofile())):
            sum(range(n))
        self.assertEqual(len(turns), 1)
        self.assertTrue(all(p is None for p in turns))  # the turn itself is not paced
        self.assertIs(sys.getprofile(), before)
        with self.rm._paced(None):  # headless: nothing is installed
            self.assertIs(sys.getprofile(), before)

    def test_the_analytic_test_stops_at_the_first_freeform_face(self):
        from foamcad.cad import volume
        read = []

        class Shape:
            def __init__(self, kinds):
                self.kinds = kinds

            def countElement(self, kind):
                return len(self.kinds)

            def getElement(self, name):
                read.append(name)
                return SimpleNamespace(Surface=type(self.kinds[int(name[4:]) - 1], (), {})())

        self.assertFalse(volume._all_analytic(Shape(["BSplineSurface"] + ["Plane"] * 99)))
        self.assertEqual(read, ["Face1"])
        self.assertTrue(volume._all_analytic(Shape(["Plane", "Cylinder", "Toroid"])))
        self.assertFalse(volume._all_analytic(Shape(["Plane", "Cylinder", "SurfaceOfRevolution"])))

    def test_free_edges_are_judged_on_the_wires_without_the_shape_s_edge_list(self):
        from foamcad.direct import handlers

        def edge(key, degenerated=False):
            return SimpleNamespace(hashCode=lambda: key, Degenerated=degenerated)

        def face(*keys):
            return SimpleNamespace(Wires=[SimpleNamespace(OrderedEdges=[edge(k, k == 9) for k in keys])])

        class Shape:
            Faces = [face(1, 2, 3, 9), face(3, 4, 5, 5)]  # 5 a seam (twice in its wire), 9 a pole

            @property
            def Edges(self):
                raise AssertionError("the edge list: one call holding the GIL")

        self.assertEqual(handlers.free_edge_hashes(Shape()), frozenset({1, 2, 4}))

    def test_solids_are_taken_by_element_not_from_the_solids_list(self):
        from foamcad.cad import volume

        class Compound:
            ShapeType = "Compound"

            def __init__(self):
                self.solid = SimpleNamespace(countElement=lambda kind: {"Face": 4, "Edge": 6}[kind])

            @property
            def Solids(self):
                raise AssertionError("Solids listed: each one builds its element map with the GIL held")

            def countElement(self, kind):
                return {"Solid": 1, "Face": 4, "Edge": 6}[kind]

            def getElement(self, name):
                assert name == "Solid1", name
                return self.solid

        shape = Compound()
        self.assertEqual(self.rm._shape_type(shape, 1), "Solid")
        self.assertEqual(volume._solids(shape), [shape.solid])
        self.assertEqual(volume._solids(SimpleNamespace(Solids=["a"])), ["a"])  # a foreign shape: its list

    def test_counts_are_read_without_building_lists(self):
        summary = self.rm.shape_summary(_Listless(7, self.log), validity=False)
        self.assertEqual((summary["face_count"], summary["edge_count"], summary["vertex_count"]), (7, 7, 7))

    def test_one_worker_runs_python_while_the_integrals_run_side_by_side(self):
        state = {"lock": threading.Lock(), "area": 0, "most_area": 0, "python": 0, "most_python": 0}
        shapes = []
        for n in range(4):
            shape = _Slow(10 + n, self.log)
            shape.state = state
            shapes.append(shape)
        payload = {"objects": [{"name": "S%d" % n} for n in range(4)]}
        original = self.rm._measure_workers
        self.rm._measure_workers = lambda: 4
        self.addCleanup(setattr, self.rm, "_measure_workers", original)
        self.assertEqual(self.rm.measure_rows(payload, [("S%d" % n, s) for n, s in enumerate(shapes)]), 4)
        self.assertEqual([row["area_mm2"] for row in payload["objects"]], [10.0, 11.0, 12.0, 13.0])
        self.assertGreater(state["most_area"], 1)    # the integrals overlapped
        self.assertEqual(state["most_python"], 1)    # Python never did

    def test_gil_free_passes_the_turn_only_on_a_measuring_worker(self):
        from foamcad.cad import volume
        self.assertEqual(volume.gil_free(lambda: 5), 5)
        turn = threading.Lock()
        turn.acquire()
        volume._TURN.lock = turn
        try:
            self.assertFalse(volume.gil_free(turn.locked))
            self.assertTrue(turn.locked())
        finally:
            volume._TURN.lock = None
            turn.release()

    def test_geometry_properties_face_rows_are_read_on_the_session_thread(self):
        doc = _Doc([_Obj("Big", _Measured(4, self.log))])
        rows = [{"reference": "Face1", "surface_type": "Plane"}, {"reference": "Face2", "surface_type": "Plane"}]
        seen = []
        original = self.rm.face_rows
        self.rm.face_rows = lambda shape: seen.append(threading.current_thread().name) or [dict(r) for r in rows]
        self.addCleanup(setattr, self.rm, "face_rows", original)
        answer = self._service(doc).query({"query_id": "QUERY.GEOMETRY_PROPERTIES", "params": {"target": "Big"}})
        self.assertEqual(answer["status"], "ANSWERED", answer.get("message"))
        self.assertEqual(answer["payload"]["faces"], rows)
        self.assertEqual(answer["payload"]["surface_types"], {"Plane": 2})
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].startswith("owner-gui"), seen)

    def test_lane_at_entries_and_memo_rows_are_taken(self):
        shape = _Measured(3, self.log)
        payload = {"objects": [{"name": "A"}]}
        self.assertEqual(self.rm.check_deferred_validity(payload, [("A", shape, "doc")]), 1)
        self.assertEqual(payload["objects"][0]["area_mm2"], 3.0)
        memo = [("doc", object(), 1.0, [0, 0, 0], None)]  # lane AT's 5-part entry, no cost
        self.rm._keep(memo, ("doc", object(), 1.0, [0, 0, 0], None, 2.0))
        self.assertEqual(len(memo), 2)


class TestOffsetFaceTime4130(unittest.TestCase):
    """BUG-4130: Offset Face on the spinner's OffsetFace answered after 139-1090 s."""

    def setUp(self):
        from foamcad.direct import stack
        self.stack = stack

    def test_a_sheet_piece_holds_no_region_and_is_not_point_tested(self):
        asked = []

        def contains(piece, point, tol, on_surface):
            asked.append(piece.name)
            return piece.name == "slab"

        sheet = SimpleNamespace(name="sheet", Volume=0.0)
        thin = SimpleNamespace(name="thin", Volume=-0.05)
        slab = SimpleNamespace(name="slab", Volume=-41.0)
        kept = self.stack._kept_pieces([sheet, thin, slab], ["p1", "p2"], 0.16, contains)
        self.assertEqual(kept, [slab])
        self.assertEqual(asked, ["slab"])  # the sheets cost nothing
        self.assertEqual(self.stack._kept_pieces([sheet], ["p1"], 0.16, contains), [])

    def test_the_kernel_offset_runs_within_its_budget(self):
        calls = []

        class Solid:
            def offsetFaces(self, faces, budget=None):
                calls.append(budget)
                raise RuntimeError("offsetFaces stopped at its time budget of 5.000000 s")

        with self.assertRaises(self.stack.DirectEditError) as caught:
            self.stack._kernel_offset(Solid(), ["Face12"], -1.7, "Face12")
        self.assertEqual(calls, [self.stack.KERNEL_OFFSET_BUDGET_S])
        self.assertIn("The kernel cannot offset Face12 by -1.7 mm", str(caught.exception))
        self.assertLessEqual(self.stack.KERNEL_OFFSET_BUDGET_S, 10.0)

    def test_a_part_without_the_budget_argument_still_offsets(self):
        made = SimpleNamespace(isNull=lambda: False, Solids=["solid"])

        class OldSolid:
            def offsetFaces(self, faces):
                return made

        self.assertEqual(self.stack._kernel_offset(OldSolid(), ["Face1"], 1.0, "Face1"), "solid")


if __name__ == "__main__":
    unittest.main()
