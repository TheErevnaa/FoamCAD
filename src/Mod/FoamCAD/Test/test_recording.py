# SPDX-License-Identifier: LGPL-2.1-or-later
"""Agent-session recording (live-agent-recipes plan 2.1, phase 2): which calls
are recorded, object and face linking, face-query replay, new parts."""
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Not a bare `import FoamApp`: see _native.py.
from _native import native_foamcad
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import references
from foamcad.agent.codec import FaceQuery, OutputRef, decode, encode, resolve
from foamcad.agent.errors import CadApiError, ErrorCode
from foamcad.agent.job import JobManager, JobStep
from foamcad.agent.protocol import ApiRequest
from foamcad.agent.recording import SessionRecorder
from foamcad.agent.session import SessionService
from foamcad.agent.workflow import RecipeStore, WorkflowService
from foamcad.cad.support_reference import SupportReference
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Facade, Quantity
from foamcad.facade.envelope import ExecutionMode
from foamcad.facade.params import DECLARED, REFERENCES
from foamcad.revision import OperationJournal, RevisionGraph
from foamcad.semantic import RegionTable

TOP = {"body": "Box", "type": "face", "normal": "+z"}


def memory_store():
    return RecipeStore(SimpleNamespace(document=None))


class _Facade:
    """Commits a new revision per execute; a dry run or preview changes nothing."""

    def __init__(self):
        self.document = SimpleNamespace(Name="Doc")
        self.head = "r0"
        self.fail = False

    def execute(self, command):
        created = []
        if command.mode is ExecutionMode.EXECUTE and not self.fail:
            self.head = f"r{int(self.head[1:]) + 1}"
            if command.params.get("name"):
                created = [SimpleNamespace(identifier=command.params["name"], kind="object")]
        return SimpleNamespace(status=SimpleNamespace(value="FAILED" if self.fail else "COMMITTED"),
                               succeeded=not self.fail, message="", warnings=[], created=created,
                               modified=[], deleted=[])


class _Session:
    def __init__(self):
        self.facade = _Facade()
        self.store = memory_store()
        self.checkpoints = []

        def checkpoint(label):
            record = {"id": f"cp{len(self.checkpoints) + 1}", "label": label, "revision": self.facade.head}
            self.checkpoints.append(record)
            return record

        self.service = SessionService(self.facade)
        self.recorder = self.service.recorder = SessionRecorder(self.store, checkpoint)

    def run(self, op, mode="execute", request_id="", note="", group=None, **params):
        return self.service.execute_command(ApiRequest(op, params, request_id=request_id, mode=mode,
                                                       note=note, group=group))

    def recipes(self):
        return self.store.snapshot()[0]

    def steps(self, name=None):
        return self.recipes()[name or self.recorder.name]["steps"]


class ReferenceTableTests(unittest.TestCase):
    def test_every_reference_op_and_key_is_declared(self):
        for op, keys in REFERENCES.items():
            self.assertTrue(op in DECLARED, f"{op} is not in DECLARED")
            for key, form in keys.items():
                self.assertIn(key, DECLARED[op], f"{op}.{key}")
                if isinstance(form, tuple):
                    self.assertIn(form[0], ("index", "subname"))
                    self.assertIn(form[1], DECLARED[op], f"{op}.{key} body key")
                else:
                    self.assertIn(form, ("object", "dotted", "support"))

    def test_unknown_normal_text_is_an_error_not_plus_z(self):
        for bad in ("sideways", "up", [0, 0, 0]):
            with self.assertRaises(CadApiError) as caught:
                references._parse_axis_vector(bad)
            self.assertEqual(caught.exception.code, ErrorCode.INVALID_INPUT)
        self.assertEqual(references._parse_axis_vector("-Y"), [0.0, -1.0, 0.0])


class CodecTests(unittest.TestCase):
    def test_job_step_group_round_trips_and_is_optional(self):
        step = JobStep("CAD.PAD", {"length": 3}, note="Pad it", step_id="s1", group="Walls")
        self.assertEqual(JobStep.from_dict(step.to_dict()), step)
        plain = JobStep("CAD.PAD", {}, step_id="s1").to_dict()
        self.assertNotIn("group", plain)
        self.assertIsNone(JobStep.from_dict(plain).group)

    def test_fixed_reference_mark_survives_a_recipe_rewrite(self):
        step = JobStep("DIRECT.PULL.PLANAR", {"faces": [6]}, step_id="s2", group="Inlet", fixed_reference=True)
        self.assertTrue(JobStep.from_dict(step.to_dict()).fixed_reference)
        self.assertNotIn("fixed_reference", JobStep("CAD.PAD", {}).to_dict())

    def test_face_query_round_trips(self):
        value = {"faces": [FaceQuery(OutputRef("s1"), {"type": "face", "normal": "+z"}, "index")]}
        self.assertEqual(decode(encode(value)), value)
        with self.assertRaises(ValueError):
            decode({"$type": "face-query", "body": "Box", "query": {}, "form": "guess"})

    def test_resolve_without_facade_keeps_the_query_with_its_body_resolved(self):
        outputs = {"s1": [SimpleNamespace(identifier="Box001")]}
        value = resolve([FaceQuery(OutputRef("s1"), {"type": "face"}, "index")], outputs)
        self.assertEqual(value, [FaceQuery("Box001", {"type": "face"}, "index")])

    def test_resolve_with_facade_builds_each_form(self):
        facade = SimpleNamespace(document=SimpleNamespace(Name="Replay"), head="r9")
        answer = {"reference": "Face6"}
        with mock.patch.object(references, "resolve_reference", return_value=answer) as resolver:
            got = [resolve(FaceQuery("Box", {"type": "face"}, form), {}, facade)
                   for form in ("index", "subname", "dotted", "support")]
        self.assertEqual(got, [6, "Face6", "Box.Face6", SupportReference("Replay", "Box", "Face6")])
        self.assertEqual(resolver.call_args.args[1], {"type": "face", "body": "Box"})

    def test_ambiguous_replay_query_stops_that_step_with_the_resolver_error(self):
        facade = Facade(graph=RevisionGraph(root_actor="agent"), journal=OperationJournal(),
                        regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
        facade._document = SimpleNamespace(Name="Replay")
        refused = CadApiError(ErrorCode.AMBIGUOUS_REFERENCE, "Ambiguous reference: query matched 6 faces")
        step = JobStep("CAD.SKETCH.CREATE", {"support": "Box", "support_face": FaceQuery(
            "Box", {"type": "face", "surface": "plane"}, "index")}, step_id="s2")
        with mock.patch.object(references, "resolve_reference", side_effect=refused):
            result = JobManager(facade).run([step])
        self.assertFalse(result.ok)
        self.assertEqual(result.steps[0].status, "error")
        self.assertTrue(result.steps[0].message.startswith("AMBIGUOUS_REFERENCE: Ambiguous reference"),
                        result.steps[0].message)


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.s = _Session()

    def test_only_committed_execute_calls_are_recorded(self):
        s = self.s
        self.assertTrue(s.run("CAD.PRIMITIVE.CREATE", mode="dry_run", kind="box", name="Box").ok)
        self.assertTrue(s.run("CAD.PRIMITIVE.CREATE", mode="preview_only", kind="box", name="Box").ok)
        s.facade.fail = True
        self.assertFalse(s.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box").ok)
        s.facade.fail = False
        self.assertEqual(s.recipes(), {})
        response = s.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", note="Outer box", group="Walls")
        self.assertTrue(response.ok, response)
        (name,) = s.recipes()
        self.assertRegex(name, r"^Agent session \d{4}-\d\d-\d\d \d\d:\d\d$")
        recipe = s.recipes()[name]
        self.assertEqual(recipe["base_revision"], "r0")
        self.assertEqual(recipe["checkpoints"], [s.checkpoints[0]])
        self.assertEqual(recipe["runs"][0]["committed"], 1)
        (row,) = recipe["steps"]
        self.assertEqual((row["step_id"], row["note"], row["group"], row["confirmed"]),
                         ("s1", "Outer box", "Walls", False))
        self.assertNotIn("fixed_reference", row)

    def test_a_receipt_replay_is_not_recorded_twice(self):
        s = self.s
        first = s.run("CAD.PRIMITIVE.CREATE", request_id="req-1", kind="box", name="Box")
        again = s.run("CAD.PRIMITIVE.CREATE", request_id="req-1", kind="box", name="Box")
        self.assertEqual(first.to_dict(), again.to_dict())
        self.assertEqual(len(s.steps()), 1)

    def test_object_parameters_link_but_a_label_equal_to_a_name_does_not(self):
        s = self.s
        s.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box")
        s.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Duct")
        s.run("CAD.BOOLEAN.CUT", base="Box", tool="Duct", name="Fluid")
        s.run("CAD.ASSEMBLY.RENAME", target="Fluid", label="Box")
        steps = [JobStep.from_dict(row) for row in s.steps()]
        self.assertEqual(steps[2].params, {"base": OutputRef("s1"), "tool": OutputRef("s2"), "name": "Fluid"})
        self.assertEqual(steps[3].params, {"target": OutputRef("s3"), "label": "Box"})
        WorkflowService.validate_steps(s.steps())

    def test_a_resolved_face_becomes_a_face_query(self):
        s = self.s
        s.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box")
        answer = {"document": "Doc", "body": "Box", "type": "face", "reference": "Face6", "revision": "r1"}
        with mock.patch("foamcad.agent.session.resolve_reference", return_value=answer):
            s.service.resolve(dict(TOP), expected_revision="r1")
        s.run("CAD.SKETCH.CREATE", name="Sk", support="Box", support_face=6)
        row = s.steps()[1]
        self.assertNotIn("fixed_reference", row)
        params = JobStep.from_dict(row).params
        self.assertEqual(params["support"], OutputRef("s1"))
        self.assertEqual(params["support_face"],
                         FaceQuery(OutputRef("s1"), {"type": "face", "normal": "+z"}, "index"))
        WorkflowService.validate_steps(s.steps())

    def test_a_face_named_directly_or_by_a_stale_answer_is_a_fixed_reference(self):
        s = self.s
        s.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box")
        stale = {"document": "Doc", "body": "Box", "type": "face", "reference": "Face6", "revision": "r0"}
        s.recorder.remember(dict(TOP), stale)
        s.run("CAD.SKETCH.CREATE", name="Sk", support="Box", support_face=6)
        s.run("CAD.FILLET", base="Box", edges=[1], radius=1)  # not in REFERENCES
        rows = s.steps()
        self.assertTrue(rows[1]["fixed_reference"])
        self.assertEqual(JobStep.from_dict(rows[1]).params["support_face"], 6)
        self.assertTrue(rows[2]["fixed_reference"])
        self.assertEqual(JobStep.from_dict(rows[2]).params["base"], "Box")

    def test_an_outside_change_starts_a_new_part_with_its_own_base(self):
        s = self.s
        s.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box")
        first = s.recorder.name
        s.facade.head = "r7"  # a person edited the model between agent steps
        s.run("CAD.BOOLEAN.CUT", base="Box", tool="Other", name="Cut")
        self.assertEqual(s.recorder.name, first + " (part 2)")
        part = s.recipes()[s.recorder.name]
        self.assertEqual((part["base_revision"], part["checkpoints"]), ("r7", [s.checkpoints[1]]))
        # Nothing links across parts: part 2 cannot replay part 1's outputs.
        self.assertEqual(JobStep.from_dict(part["steps"][0]).params["base"], "Box")
        self.assertEqual(len(s.recipes()[first]["steps"]), 1)
        s.run("CAD.BOOLEAN.CUT", base="Cut", tool="Other", name="Cut2")
        self.assertEqual(len(part["steps"]) + 1, len(s.steps()))
        for recipe in s.recipes().values():
            WorkflowService.validate_steps(recipe["steps"])

    def test_recording_failure_is_a_warning_not_a_failed_command(self):
        s = self.s
        s.recorder._checkpoint = mock.Mock(side_effect=OSError("disk full"))
        response = s.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box")
        self.assertTrue(response.ok)
        self.assertIn("Step not recorded: disk full", response.warnings)
        self.assertEqual(s.recipes(), {})

    def test_group_note_and_fixed_reference_survive_workflow_put_edit_and_suppress(self):
        facade = Facade(graph=RevisionGraph(root_actor="agent"), journal=OperationJournal(),
                        regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
        for op in ("CAD.PRIMITIVE.CREATE", "CAD.FILLET", "CAD.PAD"):  # BUG-2821: put refuses unregistered ops
            facade.register(op, lambda ctx: None)
        service = WorkflowService(facade)
        # BUG-291: put checks each step against the spec, so the pad length is a Quantity
        rows = [JobStep("CAD.PRIMITIVE.CREATE", {"kind": "box"}, note="Box", step_id="s1",
                        group="Walls").to_dict(),
                JobStep("CAD.FILLET", {"base": OutputRef("s1"), "edges": [1]}, note="Round it",
                        step_id="s2", group="Walls", fixed_reference=True).to_dict(),
                JobStep("CAD.PAD", {"length": Quantity(3, "mm")}, note="Pad", step_id="s3").to_dict()]
        self.assertEqual(rows[1]["fixed_reference"], True)
        self.assertNotIn("fixed_reference", rows[0])
        head = str(facade.head)
        self.assertEqual(service.put("r", rows, head)["steps"], rows)
        self.assertEqual(service.edit("r", rows, head)["steps"], rows)
        self.assertEqual(service.suppress("r", "s3", head)["steps"], rows[:2])

    def test_note_and_group_travel_through_the_request_envelope(self):
        request = ApiRequest.from_dict(ApiRequest("CAD.PAD", note="n", group="Walls").to_dict())
        self.assertEqual((request.note, request.group), ("n", "Walls"))
        self.assertNotIn("note", ApiRequest("CAD.PAD").to_dict())


@unittest.skipIf(FoamApp is None, "requires native FoamCAD")
class NativeFaceQueryReplayTests(unittest.TestCase):
    """A recorded top-face sketch replays onto the top face of a taller box
    in another document; an ambiguous query stops the replay."""

    def setUp(self):
        from foamcad.cad import register_all
        self.initial = set(FoamApp.listDocuments())
        self.temp = tempfile.TemporaryDirectory()
        self.register_all = register_all

    def tearDown(self):
        for name in set(FoamApp.listDocuments()) - self.initial:
            FoamApp.closeDocument(name)
        self.temp.cleanup()

    def facade(self, name):
        doc = FoamApp.newDocument(name)
        facade = Facade(graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                        document=doc)
        self.register_all(facade)
        return facade

    def record(self):
        facade = self.facade("Recorded")
        session = SessionService(facade)
        session.recorder = SessionRecorder(RecipeStore(facade), WorkflowService(facade, self.temp.name).checkpoint)
        size = {k: Quantity(20, "mm") for k in ("length", "width", "height")}
        box = session.execute_command(ApiRequest("CAD.PRIMITIVE.CREATE", {"kind": "box", "name": "Box", **size}))
        self.assertTrue(box.ok, box)
        answer = session.resolve(dict(TOP), session.revision)
        self.assertEqual(answer["reference"], "Face6")
        sketch = session.execute_command(ApiRequest("CAD.SKETCH.CREATE", {
            "name": "Sk", "support_ref": SupportReference(facade.document.Name, "Box", "Face6")}))
        self.assertTrue(sketch.ok, sketch)
        steps = RecipeStore(facade).snapshot()[0][session.recorder.name]["steps"]
        WorkflowService.validate_steps(steps)
        return steps

    def test_face_query_replays_on_the_new_top_face_in_another_document(self):
        steps = self.record()
        self.assertNotIn("fixed_reference", steps[1])
        decoded = [JobStep.from_dict(row) for row in steps]
        self.assertEqual(decoded[1].params["support_ref"], FaceQuery(OutputRef("s1"), {"type": "face", "normal": "+z"}, "support"))
        decoded[0].params["height"] = Quantity(30, "mm")
        replay = self.facade("Replay")
        result = JobManager(replay).run(decoded)
        self.assertTrue(result.ok, result.to_dict())
        sketch = replay.document.getObject("Sk")
        self.assertEqual(sketch.AttachmentSupport[0][0].Name, "Box")
        self.assertEqual(sketch.AttachmentSupport[0][1], ("Face6",))
        self.assertAlmostEqual(sketch.Placement.Base.z, 30.0, places=6)

    def test_an_ambiguous_query_stops_the_replay_at_that_step(self):
        steps = self.record()
        decoded = [JobStep.from_dict(row) for row in steps]
        decoded[1].params["support_ref"] = FaceQuery(OutputRef("s1"), {"type": "face", "surface": "plane"}, "support")
        replay = self.facade("Ambiguous")
        result = JobManager(replay).run(decoded)
        self.assertFalse(result.ok)
        self.assertEqual([s.status for s in result.steps][-1], "error")
        self.assertTrue(result.steps[-1].message.startswith("AMBIGUOUS_REFERENCE"), result.steps[-1].message)
        self.assertIsNone(replay.document.getObject("Sk"))


if __name__ == "__main__":
    unittest.main()
