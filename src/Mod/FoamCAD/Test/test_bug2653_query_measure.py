# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2653: QUERY.DOCUMENT_INVENTORY / QUERY.GEOMETRY_PROPERTIES measure large shapes off the GUI thread.

Plain CPython. The old path measured every shape where the query ran (the GUI thread): `ReadModels` took no
`measurements` provider and the Inspect dock had no worker lane. The byte-identity of the worker's records is
`bug2653_query_measure_check.py` (FoamCADCmd).
"""

import json
import sys
import tempfile
import unittest
from importlib import util
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from foamcad.query import handlers, read_models  # noqa: E402
from foamcad.query.read_models import ReadModels  # noqa: E402

_spec = util.spec_from_file_location("bug2653_query_jobs", MODULE / "Gui" / "query_jobs.py")
query_jobs = util.module_from_spec(_spec)
_spec.loader.exec_module(query_jobs)

RECORD = {"summary": {"shape_type": "Solid", "face_count": 2172, "volume_mm3": 1.5}, "faces": [{"reference": "Face1"}]}


class Untouchable:
    """A shape whose measurement on this thread fails the test."""

    def __getattr__(self, name):
        raise AssertionError("measured here: %s" % name)


class Shape:
    def __init__(self, key, faces=3000):
        self.key, self.faces, self.exported = key, faces, []

    def countElement(self, kind):
        return self.faces if kind == "Face" else 0

    def exportBinary(self, path):
        Path(path).write_bytes(b"shape")
        self.exported.append(path)


class Provider:
    def __init__(self, answer):
        self.answer, self.asked = answer, 0

    def measured(self, _shape):
        self.asked += 1
        return self.answer


class Pool:
    def __init__(self):
        self.requests, self.answer, self.cancelled = [], None, 0

    def submit(self, key, request):
        source = Path(request["source"])
        self.requests.append(json.loads((source / "preview.json").read_text(encoding="utf-8")))
        return key

    def take(self, _ticket, cache_success=True):
        return self.answer

    def cancel(self):
        self.cancelled += 1


def jobs_on(pool, root, keep=query_jobs.KEEP):
    return query_jobs.MeasureJobs(pool, root, keep=keep)


class ReadModelsProvider(unittest.TestCase):
    def test_a_measured_shape_is_not_measured_here(self):
        provider = Provider(RECORD)
        models = ReadModels(measurements=provider)
        self.assertEqual(models._shape_summary(Untouchable()), RECORD["summary"])
        self.assertEqual(models._face_rows(Untouchable()), RECORD["faces"])
        self.assertEqual(provider.asked, 2)

    def test_answers_are_copies(self):
        models = ReadModels(measurements=Provider(RECORD))
        models._shape_summary(Untouchable())["volume_mm3"] = 0
        models._face_rows(Untouchable()).clear()
        self.assertEqual(RECORD["summary"]["volume_mm3"], 1.5)
        self.assertEqual(RECORD["faces"], [{"reference": "Face1"}])

    def test_no_answer_measures_here_as_before(self):
        for provider in (None, Provider(None), Provider({"other": 1})):
            models = ReadModels(measurements=provider)
            self.assertEqual(models._shape_summary(None), read_models.shape_summary(None))
            self.assertEqual(models._face_rows(None), [])
        broken = SimpleNamespace(measured=lambda _s: (_ for _ in ()).throw(RuntimeError("lost")))
        shape = SimpleNamespace(ShapeType="Shell", Faces=(1, 2), Solids=(), Shells=(1,), Edges=(), Vertexes=())
        self.assertEqual(ReadModels(measurements=broken)._shape_summary(shape), read_models.shape_summary(shape))

    def test_query_facade_passes_the_provider(self):
        provider = Provider(RECORD)
        queries = handlers.query_facade(SimpleNamespace(), measurements=provider, register=False)
        self.assertIs(queries.models._measurements, provider)


MASS = {"density_kg_m3": 7850.0, "mass_kg": 12.5}


class Solid:
    """A solid whose mass properties computed on this thread fail the test (BUG-2658)."""

    Solids = (1,)

    def __getattr__(self, name):
        raise AssertionError("measured here: %s" % name)


class MassProvider(Provider):
    def __init__(self, answer):
        super().__init__(None)
        self.mass, self.densities = answer, []

    def measured_mass(self, _shape, density):
        self.densities.append(density)
        return self.mass


class MassFromProvider(unittest.TestCase):
    """BUG-2658: mass and inertia at a density or material leave the GUI thread too."""

    def test_measured_mass_is_not_computed_here(self):
        provider = MassProvider(MASS)
        found = ReadModels(measurements=provider)._mass_properties(SimpleNamespace(Name="P"), Solid(), 7850)
        self.assertEqual((found, provider.densities), (MASS, [7850.0]))
        found["mass_kg"] = 0
        self.assertEqual(MASS["mass_kg"], 12.5)

    def test_no_density_asks_nothing(self):
        provider = MassProvider(MASS)
        obj = SimpleNamespace(Name="P", ShapeMaterial=None)
        self.assertIsNone(ReadModels(measurements=provider)._mass_properties(obj, Solid(), None))
        self.assertEqual(provider.densities, [])

    def test_density_keys_agree_with_the_worker(self):
        from foamcad.query.measure_worker import density_key
        for value in (7850, 7850.0, 2700.5, 1e-3):
            self.assertEqual(query_jobs.density_key(value), density_key(value))


class MeasurementsProvider(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lane = jobs_on(Pool(), self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def provider(self, collect):
        return query_jobs.Measurements(self.lane, collect=collect, stamper=lambda s: s.key)

    def test_collecting_notes_large_unknown_shapes_only(self):
        collecting = self.provider(True)
        big, small = Shape("big"), Shape("small", faces=query_jobs.LARGE_FACES)
        self.assertIs(collecting.measured(big), query_jobs.STAND_IN)
        self.assertIsNone(collecting.measured(small))
        self.assertEqual(list(collecting.missing), ["big"])

    def test_not_collecting_never_stands_in(self):
        answering = self.provider(False)
        self.assertIsNone(answering.measured(Shape("big")))
        self.assertEqual(answering.missing, {})

    def test_mass_is_collected_per_density(self):
        collecting = self.provider(True)
        self.lane.records["big"] = {"summary": {}, "faces": [], "mass": {query_jobs.density_key(7850): MASS}}
        self.assertIs(collecting.measured_mass(Shape("big"), 7850), MASS)
        self.assertIs(collecting.measured_mass(Shape("big"), 2700), query_jobs.STAND_IN_MASS)
        self.assertIsNone(collecting.measured_mass(Shape("small", faces=3), 2700))
        self.assertEqual(collecting.wants, {"big": {"summary": False, "densities": {2700.0}}})
        self.assertIsNone(self.provider(False).measured_mass(Shape("big"), 2700))

    def test_a_record_without_a_summary_is_measured_again(self):
        self.lane.records["big"] = {"mass": {}}
        collecting = self.provider(True)
        self.assertIs(collecting.measured(Shape("big")), query_jobs.STAND_IN)
        self.assertTrue(collecting.wants["big"]["summary"])

    def test_known_and_unreadable_shapes(self):
        self.lane.records["big"] = RECORD
        self.lane.records["bad"] = query_jobs.HERE
        collecting = self.provider(True)
        self.assertIs(collecting.measured(Shape("big")), RECORD)
        self.assertIsNone(collecting.measured(Shape("bad")))
        self.assertEqual(collecting.missing, {})


class Stamps(unittest.TestCase):
    """BUG-2658: OCCT tightens a shape's bounding box once the 3D view meshes it; the stamp must not change then."""

    def test_the_stamp_does_not_read_the_bounding_box(self):
        class Meshed:
            def hashCode(self):
                return 7

            def countElement(self, kind):
                return {"Face": 2172}.get(kind, 0)

            @property
            def Placement(self):
                raise AttributeError("no placement")

            @property
            def BoundBox(self):
                raise AssertionError("the stamp read the bounding box")

        self.assertEqual(query_jobs.stamp(Meshed()), "7|-|2172|0|0|0")


class Lane(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pool = Pool()
        self.lane = jobs_on(self.pool, self.tmp.name, keep=2)
        self.landed = []

    def tearDown(self):
        self.tmp.cleanup()

    def callback(self, token, ok, message):
        self.landed.append((token, ok, message))

    def test_request_and_answer(self):
        big = Shape("big")
        self.lane.submit({"s1": big, "s2": Shape("other")}, "tok", self.callback)
        request = self.pool.requests[-1]
        self.assertEqual((request["schema"], request["kind"]), (1, "shape_measure"))
        self.assertEqual([b["stamp"] for b in request["bodies"]], ["s1", "s2"])
        self.assertTrue(all(Path(b["path"]).exists() for b in request["bodies"]))
        self.assertTrue(self.lane.poll())  # still out
        self.assertEqual(self.landed, [])
        self.pool.answer = {"status": "PLANNED", "kind": "shape_measure", "measured": {"s1": RECORD},
                            "errors": {"s2": "unreadable"}, "artifacts": []}
        self.assertFalse(self.lane.poll())
        self.assertEqual(self.landed, [("tok", True, "")])
        self.assertEqual(self.lane.record("s1"), RECORD)
        self.assertIs(self.lane.record("s2"), query_jobs.HERE)

    def test_densities_are_asked_alone_and_merged(self):
        self.lane.records["s1"] = dict(RECORD, mass={"7850.0": MASS})
        wants = {"s1": {"summary": False, "densities": {2700.0}}}
        self.lane.submit({"s1": Shape("big")}, "tok", self.callback, wants)
        body = self.pool.requests[-1]["bodies"][0]
        self.assertEqual((body["summary"], body["densities"]), (False, [2700.0]))
        other = dict(MASS, density_kg_m3=2700.0)
        self.pool.answer = {"status": "PLANNED", "kind": "shape_measure", "measured": {"s1": {"mass": {"2700.0": other}}}}
        self.lane.poll()
        merged = self.lane.record("s1")
        self.assertEqual(merged["summary"], RECORD["summary"])
        self.assertEqual(merged["mass"], {"7850.0": MASS, "2700.0": other})

    def test_a_failed_request_stores_nothing(self):
        self.lane.submit({"s1": Shape("big")}, "tok", self.callback)
        self.pool.answer = {"status": "FAILED", "message": "worker gone", "artifacts": []}
        self.assertFalse(self.lane.poll())
        self.assertEqual(self.landed, [("tok", False, "worker gone")])
        self.assertIsNone(self.lane.record("s1"))

    def test_a_cancelled_request_is_never_delivered(self):
        self.lane.submit({"s1": Shape("big")}, "tok", self.callback)
        self.lane.cancel()
        self.pool.answer = {"status": "PLANNED", "kind": "shape_measure", "measured": {"s1": RECORD}}
        self.assertFalse(self.lane.poll())
        self.assertEqual((self.landed, self.lane.record("s1")), ([], None))
        self.assertEqual(self.pool.cancelled, 1)

    def test_a_shape_is_exported_once_and_old_files_are_removed(self):
        big = Shape("big")
        self.lane.submit({"s1": big}, "t", self.callback)
        self.lane.submit({"s1": big}, "t", self.callback)
        self.assertEqual(len(big.exported), 1)
        first = big.exported[0]
        self.lane.submit({"s2": Shape("b"), "s3": Shape("c")}, "t", self.callback)  # keep=2 evicts s1
        self.assertFalse(Path(first).exists())
        self.assertEqual(list(self.lane.files), ["s2", "s3"])


class StaleAnswers(unittest.TestCase):
    def test_only_the_same_document_state_takes_an_answer(self):
        doc, other = object(), object()
        token = (doc, 4, "QUERY.DOCUMENT_INVENTORY", "{}")
        self.assertTrue(query_jobs.landed_for((doc, 4, "QUERY.DOCUMENT_INVENTORY", "{}"), token))
        self.assertFalse(query_jobs.landed_for((other, 4, "QUERY.DOCUMENT_INVENTORY", "{}"), token))
        self.assertFalse(query_jobs.landed_for((doc, 5, "QUERY.DOCUMENT_INVENTORY", "{}"), token))
        self.assertFalse(query_jobs.landed_for((doc, 4, "QUERY.GEOMETRY_PROPERTIES", "{}"), token))
        self.assertFalse(query_jobs.landed_for((doc, 4, "QUERY.DOCUMENT_INVENTORY", "{'target': 'A'}"), token))
        self.assertFalse(query_jobs.landed_for((doc, 4, "QUERY.DOCUMENT_INVENTORY", "{}"), None))


class Wiring(unittest.TestCase):
    """The dock asks through the lane, and the worker serves the request kind."""

    def test_panel_collects_then_measures_in_the_lane(self):
        text = (MODULE / "Gui" / "panel_query.py").read_text(encoding="utf-8")
        self.assertIn('MEASURED_QUERIES = frozenset({"QUERY.DOCUMENT_INVENTORY", "QUERY.GEOMETRY_PROPERTIES"})', text)
        # BUG-2658: every pass collects; a pass after an answer landed never measures a missed shape here.
        self.assertIn("query_jobs.Measurements(query_jobs.jobs(), collect=True)", text)
        self.assertNotIn("collect=not again", text)
        self.assertIn("if tries >= MEASURE_TRIES:", text)
        self.assertIn("_measure_then_refresh(dock, collecting.missing, collecting.wants)", text)
        self.assertIn("_query_jobs().landed_for(current, asked)", text)
        self.assertIn("measurements=measurements", (MODULE / "Gui" / "commands_query.py").read_text(encoding="utf-8"))

    def test_worker_serves_shape_measure(self):
        text = (MODULE / "Host" / "preview_entry.py").read_text(encoding="utf-8")
        self.assertIn("request.get('kind') == 'shape_measure'", text)
        self.assertIn("from foamcad.query.measure_worker import measure", text)


if __name__ == "__main__":
    unittest.main()
