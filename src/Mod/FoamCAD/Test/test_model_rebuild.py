# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-022 R3: `model_rebuild` (agent/rebuild.py) and the `timing` of workflow_run, on plain CPython.

The geometry half (a real 10-feature model, the measured recompute set, STL/STEP files, < 5 s) is
`plan022_model_rebuild_check.py` under FoamCADCmd; this covers the call's contract with a stub facade: revision and
argument checks, number -> Quantity in the parameter's unit, the measured `recomputed` list, variant overlay, a failed
variant that does not stop the batch, restore / leave_at, and no checkpoint unless asked.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import rebuild  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.agent.job import JobManager, JobStep  # noqa: E402
from foamcad.agent.mcp import _LIVE_WORKFLOW, TOOLS  # noqa: E402
from foamcad.agent.session import WORKFLOW_METHODS  # noqa: E402
from foamcad.agent.workflow import WorkflowService  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade, LifecycleState, Quantity  # noqa: E402
from foamcad.facade.envelope import CommandResult  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


class _Obj:
    def __init__(self, doc, name):
        self.Name = self.Label = name
        self.Document = doc
        self.State = []


class _Doc:
    Name = "Stub"

    def __init__(self, names):
        self.Objects = [_Obj(self, n) for n in names]

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


#: parameter -> the objects that depend on it (what a recompute of a change to it runs)
DEPENDS = {"hole_radius": ["Hole", "Cut"], "rib_height": ["Rib", "Fuse"]}


class _Facade:
    """Just what model_rebuild reads: head, document, parameters(), execute()."""

    def __init__(self):
        self.document = _Doc(["Plate", "Hole", "Cut", "Rib", "Fuse"])
        self.revision = 0
        self.values = {"hole_radius": 4.0, "rib_height": 15.0}
        self.commands = []
        self.observers = []

    @property
    def head(self):
        return f"rev{self.revision}"

    def parameters(self):
        return [{"export_name": n, "display_name": n.replace("_", " "), "dimension": "length", "value": v}
                for n, v in self.values.items()]

    def execute(self, command):
        self.commands.append(command)
        if command.command_id != "PARAM.REGENERATE":
            return CommandResult(LifecycleState.COMMITTED, command.command_id, message="exported")
        point = {k: (v.value if isinstance(v, Quantity) else v) for k, v in command.params["values"].items()}
        changed = [k for k, v in point.items() if self.values[k] != v]
        for obs in self.observers:
            for name in changed:
                obj = self.document.getObject(DEPENDS[name][0])
                obs.slotChangedObject(obj, "Length")
                for dep in DEPENDS[name]:
                    target = self.document.getObject(dep)
                    target.State = ["Invalid"] if point[name] == 0 else []
                    obs.slotRecomputedObject(target)
            obs.slotRecomputedDocument(self.document)
        if any(v == 0 for v in point.values()):
            for obj in self.document.Objects:
                obj.State = []  # the Facade's rollback restores the document
            return CommandResult(LifecycleState.ROLLED_BACK, "PARAM.REGENERATE", message="did not rebuild")
        self.values.update(point)
        self.revision += 1
        return CommandResult(LifecycleState.COMMITTED, "PARAM.REGENERATE", new_revision=self.head)


class _Service:
    def __init__(self):
        self.facade = _Facade()
        self.checkpoints = []

    def checkpoint(self, label):
        self.checkpoints.append(label)
        return {"id": "cp1", "label": label}

    def located(self, record):
        return {**record, "path": "x"}


class ModelRebuildTests(unittest.TestCase):
    def setUp(self):
        self.service = _Service()
        self.facade = self.service.facade
        api = rebuild._observer_api
        rebuild._observer_api = lambda: (self.facade.observers.append, self.facade.observers.remove)
        self.addCleanup(setattr, rebuild, "_observer_api", api)

    def call(self, **kwargs):
        kwargs.setdefault("inspect", False)
        return rebuild.model_rebuild(self.service, kwargs.pop("expected_revision", self.facade.head), **kwargs)

    def regenerated(self):
        return [{k: (v.value if isinstance(v, Quantity) else v) for k, v in c.params["values"].items()}
                for c in self.facade.commands if c.command_id == "PARAM.REGENERATE"]

    def test_stale_revision_is_refused_with_stale_revision(self):
        with self.assertRaises(CadApiError) as caught:
            self.call(values={"hole_radius": 5.0}, expected_revision="rev-old")
        self.assertEqual(caught.exception.code.value, "STALE_REVISION")
        self.assertEqual(self.facade.commands, [])

    def test_bad_arguments_are_invalid_input(self):
        for kwargs in ({"values": {"nope": 1.0}}, {"values": {"hole_radius": True}},
                       {"export": {"format": "obj", "path": "C:/x.obj"}}, {"export": {"path": "relative.stl"}},
                       {"leave_at": 0}, {"variants": []}, {"variants": [{"values": {}}], "leave_at": 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(CadApiError) as caught:
                self.call(**kwargs)
            self.assertEqual(caught.exception.code.value, "INVALID_INPUT")

    def test_a_number_is_a_quantity_in_the_parameter_unit_and_recomputed_is_measured(self):
        result = self.call(values={"hole_radius": 5.0})
        sent = self.facade.commands[0].params["values"]["hole_radius"]
        self.assertEqual((sent.value, sent.unit), (5.0, "mm"))
        self.assertTrue(result["valid"])
        self.assertEqual(result["recomputed"], ["Hole", "Cut"])
        self.assertNotIn("Rib", result["recomputed"])
        self.assertEqual(result["revision"], self.facade.head)
        self.assertLessEqual({"set_s", "recompute_s", "inspect_s", "export_s"}, set(result["timing"]))

    def test_display_names_are_accepted(self):
        self.call(values={"hole radius": 6.0})
        self.assertEqual(self.regenerated(), [{"hole_radius": 6.0}])

    def test_no_checkpoint_unless_asked(self):
        self.call(values={"hole_radius": 5.0})
        self.assertEqual(self.service.checkpoints, [])
        result = self.call(values={"hole_radius": 6.0}, checkpoint=True)
        self.assertEqual(len(self.service.checkpoints), 1)
        self.assertEqual(result["checkpoint"]["id"], "cp1")

    def test_a_failed_build_names_the_feature_and_keeps_the_revision(self):
        head = self.facade.head
        result = self.call(values={"hole_radius": 0.0})
        self.assertFalse(result["valid"])
        self.assertEqual(result["revision"], head)
        self.assertEqual([f["name"] for f in result["failed_features"]], ["Hole", "Cut"])
        self.assertEqual(result["error"]["code"], "INVALID_GEOMETRY")
        self.assertEqual(result["error"]["object"], "Hole")

    def test_export_paths_per_format_and_variant(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "part.stl")
            single = self.call(values={"hole_radius": 5.0}, export={"format": "both", "path": path})
            self.assertEqual(single["export_paths"], {"stl": str(Path(folder) / "part.stl"),
                                                      "step": str(Path(folder) / "part.step")})
            batch = self.call(variants=[{"values": {"hole_radius": 6.0}}], export={"path": path})
            self.assertEqual(batch["variants"][0]["export_paths"], {"stl": str(Path(folder) / "part_v0.stl")})
            sent = [c.params for c in self.facade.commands if c.command_id.startswith("DOC.EXPORT.")]
            self.assertTrue(all(p["overwrite"] for p in sent))

    def test_a_failed_variant_does_not_stop_the_batch_and_the_start_is_restored(self):
        start = dict(self.facade.values)
        result = self.call(variants=[{"values": {"hole_radius": 5.0}}, {"values": {"rib_height": 0.0}},
                                     {"values": {"rib_height": 20.0}}])
        self.assertEqual([b["valid"] for b in result["variants"]], [True, False, True])
        self.assertEqual(result["variants"][1]["revision"], result["variants"][0]["revision"])
        # each variant is the start values with its own on top, so variant 2 puts hole_radius back
        self.assertEqual(self.regenerated()[2], {"hole_radius": 4.0, "rib_height": 20.0})
        self.assertEqual(result["left_at"], "start")
        self.assertEqual(self.facade.values, start)
        self.assertEqual(self.regenerated()[-1], start)
        self.assertFalse(result["valid"])

    def test_leave_at_keeps_a_variant(self):
        result = self.call(variants=[{"values": {"hole_radius": 5.0}}, {"values": {"hole_radius": 6.0}}], leave_at=0)
        self.assertEqual(result["left_at"], 0)
        self.assertEqual(self.facade.values["hole_radius"], 5.0)
        self.assertEqual(result["revision"], self.facade.head)

    def test_leave_at_on_the_last_variant_writes_nothing_more(self):
        self.call(variants=[{"values": {"hole_radius": 5.0}}], leave_at=0)
        self.assertEqual(len(self.regenerated()), 1)

    def test_leave_at_a_failed_variant_restores_the_start(self):
        result = self.call(variants=[{"values": {"hole_radius": 0.0}}, {"values": {"hole_radius": 6.0}}], leave_at=0)
        self.assertEqual(result["left_at"], "start")
        self.assertEqual(self.facade.values["hole_radius"], 4.0)
        self.assertIn("warnings", result)


class ToolSurfaceTests(unittest.TestCase):
    def test_model_rebuild_is_a_tool_and_runs_on_a_live_session(self):
        row = next(r for r in TOOLS if r[0] == "model_rebuild")
        self.assertEqual(tuple(row[3]), ("expected_revision",))
        self.assertLessEqual({"values", "export", "inspect", "checkpoint", "variants", "leave_at"}, set(row[2]))
        self.assertEqual(_LIVE_WORKFLOW["model_rebuild"], "rebuild")
        self.assertIn("rebuild", WORKFLOW_METHODS)
        self.assertTrue(callable(WorkflowService.rebuild))


class RunTimingTests(unittest.TestCase):
    def setUp(self):
        self.facade = Facade(graph=RevisionGraph(root_actor="agent"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
        register_naming(self.facade)
        self.steps = [JobStep("SEM.SURFACE.CREATE", {"name": "Inlet", "role": "inlet"}),
                      JobStep("SEM.SURFACE.CREATE", {"name": "Outlet", "role": "outlet"})]

    def test_job_steps_and_totals_carry_timing(self):
        result = JobManager(self.facade).run(self.steps).to_dict()
        for step in result["steps"]:
            self.assertGreaterEqual(step["timing"]["seconds"], 0.0)
            self.assertIn("handler_s", step["timing"])
        self.assertLessEqual({"total_s", "steps_s"}, set(result["timing"]))
        self.assertGreaterEqual(result["timing"]["total_s"], result["timing"]["steps_s"])

    def test_workflow_run_reports_checkpoint_and_call_time(self):
        service = WorkflowService(self.facade)
        head = str(self.facade.head)
        service.put("r", [s.to_dict() for s in self.steps], head)
        result = service.run("r", head)
        self.assertTrue(result["ok"])
        self.assertLessEqual({"total_s", "steps_s", "checkpoint_s", "final_checkpoint_s", "record_s", "call_s"},
                             set(result["timing"]))
        self.assertTrue(all("checkpoint_s" in s["timing"] for s in result["steps"]))


if __name__ == "__main__":
    unittest.main()
