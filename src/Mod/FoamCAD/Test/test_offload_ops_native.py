"""Offloaded CAD.BOOLEAN.FUSE / COMMON (and CUT with a merge gap): parity with the in-process command.

Each case runs the same command twice on identical documents -- once synchronously through the
stock handler, once through `OffloadService` (snapshot -> run_workspace -> validate -> commit) --
and compares validity, solid and face counts, per-solid volume and area, bounding box, the
recorded revision signature and the undo count. Fall-back cases tamper the worker's result file.
"""
import json
import os
import queue
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad import offload_tasks as tasks  # noqa: E402
from foamcad.cad.offload_result import PrecomputedResult  # noqa: E402
from foamcad.offload.service import OffloadService  # noqa: E402
from foamcad.offload.states import JobOutcome  # noqa: E402
from test_offload_service_native import InProcessLauncher, _real_launcher  # noqa: E402


def _mm(value):
    from foamcad.cad.units import Quantity  # noqa: PLC0415
    return Quantity(value, "mm")


def _fixture(name):
    """A document with Base (plate), Tool (4 cylinders through it), T2 (a box overlapping the plate edge)
    and Far (a box clear of everything, so a fuse with it has two solids)."""
    import Part
    V = FoamApp.Vector
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    doc.addObject("Part::Feature", "Base").Shape = Part.makeBox(100, 100, 20)
    doc.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(
        [Part.makeCylinder(3, 40, V(10 + 20 * i, 50, -10)) for i in range(4)])
    doc.addObject("Part::Feature", "T2").Shape = Part.makeBox(30, 30, 30, V(90, 90, 5))
    doc.addObject("Part::Feature", "Far").Shape = Part.makeBox(10, 10, 10, V(300, 0, 0))
    doc.recompute()
    facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=doc)
    register_all(facade)
    return doc, facade


def _command(facade, command_id, **params):
    return Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                   expected_revision=facade.head, idempotency_key=uuid4().hex, params=params)


def _measure(doc, facade, name):
    obj = doc.getObject(name)
    shape = obj.Shape
    box = shape.BoundBox
    return {
        "valid": bool(shape.isValid()), "solids": len(shape.Solids), "faces": len(shape.Faces),
        "per_solid": sorted((round(s.Volume, 6), round(s.Area, 6)) for s in shape.Solids),
        "bbox": [round(v, 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)],
        "signature": {k: facade._graph.get(facade.head).body_inventory[name].get(k) for k in ("bbox", "volume")},
    }


CASES = {
    # name: (command, params, expected solids)
    "fuse_one_tool": ("CAD.BOOLEAN.FUSE", {"base": "Base", "tool": "T2", "name": "R"}, 1),
    "fuse_many_tools": ("CAD.BOOLEAN.FUSE", {"base": "Base", "tools": ["Tool", "T2"], "name": "R"}, 1),
    "fuse_disjoint_two_solids": ("CAD.BOOLEAN.FUSE", {"base": "Base", "tools": ["T2", "Far"], "name": "R"}, 2),
    "fuse_unrefined": ("CAD.BOOLEAN.FUSE", {"base": "Base", "tool": "T2", "name": "R", "refine": False}, 1),
    "fuse_merge_gap": ("CAD.BOOLEAN.FUSE", {"base": "Base", "tool": "T2", "name": "R", "merge_gap": _mm(0.01)}, 1),
    "common": ("CAD.BOOLEAN.COMMON", {"base": "Base", "tool": "T2", "name": "R"}, 1),
    "common_compound_tool": ("CAD.BOOLEAN.COMMON", {"base": "Base", "tool": "Tool", "name": "R"}, 4),
    "cut_merge_gap": ("CAD.BOOLEAN.CUT", {"base": "Base", "tool": "Tool", "name": "R", "merge_gap": _mm(0.01)}, 1),
}


@unittest.skipIf(FoamApp is None, native_reason())
class OffloadOpsParityTests(unittest.TestCase):
    def setUp(self):
        self.doc, self.facade = _fixture("OffloadOps")
        self.ref_doc, self.ref_facade = _fixture("OffloadOpsRef")
        self.root = tempfile.mkdtemp(prefix="offload_ops_")
        self.posts = queue.Queue()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        FoamApp.closeDocument(self.ref_doc.Name)
        shutil.rmtree(self.root, ignore_errors=True)

    def _pump(self, job, timeout=60):
        end = time.time() + timeout
        while not job.done.is_set() and time.time() < end:
            try:
                self.posts.get(timeout=0.02)()
            except queue.Empty:
                pass
        self.assertTrue(job.done.is_set(), "job did not finish")
        return job

    def _service(self, launcher=None, **kw):
        return OffloadService(self.facade, launcher or InProcessLauncher(self.root), self.posts.put, **kw)

    def _offload(self, command_id, params, launcher=None):
        undo_before = self.doc.UndoCount
        job = self._pump(self._service(launcher).submit(_command(self.facade, command_id, **params)))
        return job, self.doc.UndoCount - undo_before

    def test_parity_with_in_process_command(self):
        for case, (command_id, params, solids) in CASES.items():
            with self.subTest(case):
                params = {**params, "name": case}
                reference = self.ref_facade.execute(_command(self.ref_facade, command_id, **params))
                self.assertEqual(reference.status.value, "COMMITTED", reference.message)
                job, undo_steps = self._offload(command_id, params)
                self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
                self.assertEqual(job.command_status, "COMMITTED")
                self.assertEqual(undo_steps, 1, "one undo step")
                got, want = _measure(self.doc, self.facade, case), _measure(self.ref_doc, self.ref_facade, case)
                self.assertEqual(got["solids"], solids)
                self.assertTrue(got["valid"])
                for key in ("valid", "solids", "faces", "bbox"):
                    self.assertEqual(got[key], want[key], key)
                self.assertEqual(len(got["per_solid"]), len(want["per_solid"]))
                for (gv, ga), (wv, wa) in zip(got["per_solid"], want["per_solid"]):
                    self.assertAlmostEqual(gv, wv, delta=max(1e-6, abs(wv) * 1e-9))
                    self.assertAlmostEqual(ga, wa, delta=max(1e-6, abs(wa) * 1e-9))
                self.assertEqual(got["signature"]["bbox"], want["signature"]["bbox"])
                self.assertAlmostEqual(got["signature"]["volume"], want["signature"]["volume"], places=3)
                self.assertEqual(list(self.doc.getObject(case).State), ["Up-to-date"])
                self.doc.undo()
                self.assertIsNone(self.doc.getObject(case))
                self.ref_doc.undo()

    def test_recorded_signature_matches_measuring_the_installed_shape(self):
        from foamcad.revision.model import geometry_signature
        for command_id, params in (("CAD.BOOLEAN.FUSE", {"base": "Base", "tools": ["Tool", "T2"], "name": "F"}),
                                   ("CAD.BOOLEAN.COMMON", {"base": "Base", "tool": "T2", "name": "C"})):
            job, _ = self._offload(command_id, params)
            self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
            entry = self.facade._graph.get(self.facade.head).body_inventory[params["name"]]
            measured = geometry_signature(self.doc.getObject(params["name"]))
            for key in ("bbox", "volume"):
                self.assertEqual(entry[key], measured[key], key)

    def test_each_op_has_its_own_attest_list(self):
        lists = {t: tasks.ATTESTS[t] for t in tasks.OFFLOAD_TYPES}
        # BUG-2187 / BUG-2181 added the fillet and the planar pull to the three Booleans
        self.assertEqual(set(lists), {"Part::Cut", "Part::Common", "Part::MultiFuse", "Part::Fillet",
                                      "Direct::PullPlanar"})
        self.assertEqual(len({lists[t][-1] for t in lists}), 5, "each op ends in its own invariant")
        self.assertEqual(set(tasks.OFFLOAD_COMMANDS.values()), set(tasks.OFFLOAD_TYPES))

    # -- falling back ----------------------------------------------------------------
    def _tampered(self, **changes):
        root = self.root

        class Tamper(InProcessLauncher):
            def run(self, request, cancel):
                outcome = super().run(request, cancel)
                path = os.path.join(outcome.workspace, tasks.RESULT_FILE)
                with open(path, encoding="utf-8") as handle:
                    payload = json.load(handle)
                payload.update(changes)
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle)
                return outcome

        return Tamper(root)

    def test_broken_invariant_falls_back_to_stock_handler(self):
        for command_id, params, invariant in (
                ("CAD.BOOLEAN.FUSE", {"base": "Base", "tool": "T2", "name": "R"}, "volume_within_union_bounds"),
                ("CAD.BOOLEAN.COMMON", {"base": "Base", "tool": "T2", "name": "R"}, "volume_le_smallest_operand"),
                ("CAD.BOOLEAN.CUT", {"base": "Base", "tool": "Tool", "name": "R"}, "volume_le_base")):
            with self.subTest(command_id):
                job, undo_steps = self._offload(command_id, params, self._tampered(invariants={invariant: False}))
                self.assertEqual(job.outcome, JobOutcome.FELL_BACK, job.detail)
                self.assertIn(invariant, job.detail)
                self.assertEqual(undo_steps, 1)
                self.assertTrue(self.doc.getObject("R").Shape.isValid())
                self.doc.undo()

    def test_repair_paths_fall_back(self):
        for changes in ({"valid": False}, {"inverted": True}, {"overrun_faces": [1]},
                        {"slivers": [1], "solids": [[1.0, 1.0], [1.0e-12, 1.0]]}):
            with self.subTest(changes=list(changes)):
                job, _ = self._offload("CAD.BOOLEAN.FUSE", {"base": "Base", "tool": "T2", "name": "R"},
                                       self._tampered(**changes))
                self.assertEqual(job.outcome, JobOutcome.FELL_BACK, job.detail)
                self.assertTrue(self.doc.getObject("R").Shape.isValid())
                self.doc.undo()

    def _large_fallback(self, scheduler):
        """BUG-2462: a broken invariant on operands counted as large (threshold 0)."""
        self.facade.scheduler = scheduler
        try:
            service = self._service(self._tampered(invariants={"volume_le_base": False}))
            service.fallback_inline_faces = 0
            undo_before = self.doc.UndoCount
            job = self._pump(service.submit(_command(self.facade, "CAD.BOOLEAN.CUT", base="Base", tool="Tool",
                                                     name="R")))
            return job, self.doc.UndoCount - undo_before
        finally:
            self.facade.scheduler = None

    def test_large_fallback_runs_on_the_worker_route_not_this_thread(self):
        facade, routed = self.facade, []

        class Route:  # stands in for the scheduler: records the hand-over, then plays the worker's commit
            def submit(self, command, then=None, **_kw):
                routed.append(command.command_id)
                self_result = facade.execute(command)
                then(self_result)

        job, undo_steps = self._large_fallback(Route())
        self.assertEqual(routed, ["CAD.BOOLEAN.CUT"])
        self.assertEqual(job.outcome, JobOutcome.FELL_BACK, job.detail)
        self.assertIn("volume_le_base", job.detail)
        self.assertIn("on a worker", job.detail)
        self.assertEqual(undo_steps, 1)
        self.assertTrue(self.doc.getObject("R").Shape.isValid())

    def test_large_fallback_without_a_worker_route_is_refused_and_applies_nothing(self):
        job, undo_steps = self._large_fallback(None)
        self.assertEqual(job.outcome, JobOutcome.COMMAND_REFUSED, job.detail)
        self.assertIn("no worker route", job.detail)
        self.assertEqual(undo_steps, 0)
        self.assertIsNone(self.doc.getObject("R"))

    def test_small_fallback_says_where_it_ran(self):
        job, _ = self._offload("CAD.BOOLEAN.CUT", {"base": "Base", "tool": "Tool", "name": "R"},
                               self._tampered(invariants={"volume_le_base": False}))
        self.assertEqual(job.outcome, JobOutcome.FELL_BACK, job.detail)
        self.assertIn("recomputed in process with the stock handler", job.detail)
        self.assertNotIn("nothing was applied", job.detail)

    def test_invariants_hold_for_real_results_and_catch_a_wrong_volume(self):
        import Part
        from foamcad.cad.offload_compute import invariants
        base, tool = self.doc.Base.Shape, self.doc.T2.Shape
        self.assertEqual(invariants("Part::Cut", [base, tool], base.cut(tool).Volume, 0.0), {"volume_le_base": True})
        self.assertEqual(invariants("Part::Cut", [base, tool], base.Volume * 1.01, 0.0), {"volume_le_base": False})
        self.assertEqual(invariants("Part::Common", [base, tool], tool.Volume * 2, 0.0),
                         {"volume_le_smallest_operand": False})
        fused = base.fuse(tool).Volume
        self.assertTrue(invariants("Part::MultiFuse", [base, tool], fused, 0.0)["volume_within_union_bounds"])
        self.assertFalse(invariants("Part::MultiFuse", [base, tool], base.Volume * 0.5, 0.0)["volume_within_union_bounds"])
        self.assertFalse(invariants("Part::MultiFuse", [base, tool], base.Volume + tool.Volume + 1, 0.0)["volume_within_union_bounds"])
        shell = Part.makeShell(base.Faces)  # no solid: the invariant does not apply
        self.assertEqual(invariants("Part::Cut", [shell, tool], 1.0, 0.0), {"volume_le_base": None})
        self.assertTrue(PrecomputedResult("", None, {"ok": True, "valid": True, "invariants": {"volume_le_base": None}}).usable()[0])

    # -- describe ----------------------------------------------------------------------
    def test_describe_reads_operands_like_the_handler(self):
        fuse = tasks.describe(self.doc, _command(self.facade, "CAD.BOOLEAN.FUSE", base="Base", tools=["Tool", "T2"]))
        self.assertEqual((fuse.type_id, fuse.base, fuse.tools), ("Part::MultiFuse", "Base", ["Tool", "T2"]))
        one = tasks.describe(self.doc, _command(self.facade, "CAD.BOOLEAN.FUSE", base="Base", tool="T2"))
        self.assertEqual(one.tools, ["T2"])
        # COMMON / CUT ignore `tools`, as the stock handler does
        common = tasks.describe(self.doc, _command(self.facade, "CAD.BOOLEAN.COMMON", base="Base", tool="T2", tools=["Far"]))
        self.assertEqual((common.type_id, common.tools), ("Part::Common", ["T2"]))

    def test_describe_refuses_what_the_snapshot_cannot_carry(self):
        for params in ({"base": "Base"}, {"base": "Base", "tool": "Base"}, {"base": "Base", "tools": ["T2", "T2"]},
                       {"base": "Base", "tool": "Missing"}, {"base": "Base", "tool": "T2", "merge_gap": _mm(-1.0)}):
            with self.subTest(params=params):
                with self.assertRaises(tasks.OffloadRefused):
                    tasks.describe(self.doc, _command(self.facade, "CAD.BOOLEAN.FUSE", **params))
        with self.assertRaises(tasks.OffloadRefused):
            tasks.describe(self.doc, _command(self.facade, "CAD.BOOLEAN.SLICE", base="Base", tool="T2"))

    def test_operand_edit_rejects_a_fuse_result(self):
        import threading
        gate = threading.Event()
        service = self._service(InProcessLauncher(self.root, gate), stale_policy="inputs")
        job = service.submit(_command(self.facade, "CAD.BOOLEAN.FUSE", base="Base", tools=["Tool", "T2"], name="R"))
        self.doc.getObject("T2").Placement.Base = FoamApp.Vector(1, 0, 0)  # a tool, not the base
        self.doc.recompute()
        gate.set()
        self._pump(job)
        self.assertEqual(job.outcome, JobOutcome.STALE_INPUT)
        self.assertIsNone(self.doc.getObject("R"))


@unittest.skipIf(FoamApp is None, native_reason())
class OffloadOpsSupervisedWorkerTests(unittest.TestCase):
    def setUp(self):
        self.doc, self.facade = _fixture("OffloadOpsReal")
        self.root = tempfile.mkdtemp(prefix="offload_ops_real_")
        self.posts = queue.Queue()
        self.launcher = _real_launcher(self.root)
        if self.launcher is None:
            self.skipTest("FoamCADCmd.exe not found next to the running FoamCAD")

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        shutil.rmtree(self.root, ignore_errors=True)

    def test_real_worker_fuse_and_common(self):
        for command_id, params, solids in (
                ("CAD.BOOLEAN.FUSE", {"base": "Base", "tools": ["Tool", "T2"], "name": "F"}, 1),
                ("CAD.BOOLEAN.COMMON", {"base": "Base", "tool": "T2", "name": "C"}, 1)):
            service = OffloadService(self.facade, self.launcher, self.posts.put)
            job = service.submit(_command(self.facade, command_id, **params))
            end = time.time() + 120
            while not job.done.is_set() and time.time() < end:
                try:
                    self.posts.get(timeout=0.02)()
                except queue.Empty:
                    pass
            self.assertEqual(job.outcome, JobOutcome.COMMITTED, job.detail)
            self.assertEqual(len(self.doc.getObject(params["name"]).Shape.Solids), solids)


if __name__ == "__main__":
    unittest.main()
