"""Worker strategies from the parallel Boolean research: thread class and the opt-in union tree."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipIf(FoamApp is None, native_reason())
class StrategyTests(unittest.TestCase):
    def setUp(self):
        import Part
        from foamcad.cad import offload_strategy, offload_tasks as tasks, offload_compute
        self.Part, self.s, self.tasks, self.compute = Part, offload_strategy, tasks, offload_compute
        self.tmp = tempfile.mkdtemp(prefix="foamcad-strategy-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.environ.pop(self.s.FUSE_TREE_ENV, None)
        os.environ.pop(self.s.WORKERS_ENV, None)

    def _spheres(self, count):
        V = FoamApp.Vector
        return [self.Part.makeSphere(6, V(7 * i, 0, 0)) for i in range(count)]  # neighbours overlap

    def test_threads_follow_the_core_budget_not_the_operation(self):
        from foamcad.compute import budget
        base = self.Part.makeBox(100, 100, 10)
        few = [self.Part.makeCylinder(2, 20) for _ in range(3)]
        many = [self.Part.makeCylinder(2, 20, FoamApp.Vector(3 * i, 3, -5)) for i in range(120)]
        old = os.environ.get(budget.ENV)
        os.environ[budget.ENV] = "8"
        try:
            self.assertEqual(self.s.worker_threads(base, few, "Cut"), 8)       # alone: the whole budget
            self.assertEqual(self.s.worker_threads(base, many, "Cut"), 8)      # heavy or light, the same
            self.assertEqual(self.s.worker_threads(base, many, "Cut", share=2), 4)
            self.assertEqual(self.s.worker_threads(base, few, "Cut", share=64), 1)
        finally:
            os.environ.pop(budget.ENV, None)
            if old is not None:
                os.environ[budget.ENV] = old

    def test_fuse_tree_is_off_unless_asked_and_large(self):
        self.assertFalse(self.s.fuse_tree_enabled(500))
        os.environ[self.s.FUSE_TREE_ENV] = "1"
        self.assertFalse(self.s.fuse_tree_enabled(10))
        self.assertTrue(self.s.fuse_tree_enabled(self.s.FUSE_TREE_MIN_OPERANDS))

    def test_fuse_tree_matches_the_multi_argument_fuse(self):
        shapes = self._spheres(40)
        serial = shapes[0].fuse(shapes[1:], 0.0)
        tree = self.s.fuse_tree(shapes, 0.0)
        self.assertTrue(tree.isValid())
        self.assertEqual(len(tree.Solids), len(serial.Solids))
        self.assertAlmostEqual(tree.Volume, serial.Volume, delta=1e-6 * serial.Volume)
        self.assertAlmostEqual(tree.Area, serial.Area, delta=1e-6 * serial.Area)

    def _run_fuse(self, name, count):
        directory = os.path.join(self.tmp, name)
        os.makedirs(directory)
        shapes = self._spheres(count)
        inputs = {}
        for index, shape in enumerate(shapes):
            relative = "op%d.brep" % index
            shape.exportBrep(os.path.join(directory, relative))
            inputs["S%d" % index] = relative
        task = self.tasks.ShapeTask("CAD.BOOLEAN.FUSE", "Part::MultiFuse", "S0", ["S%d" % i for i in range(1, count)])
        task.inputs = inputs
        with open(os.path.join(directory, self.tasks.TASK_FILE), "w", encoding="utf-8") as handle:
            handle.write(task.to_json())
        return self.compute.run_workspace(directory)

    def test_worker_uses_the_tree_only_when_enabled_and_agrees_with_serial(self):
        serial = self._run_fuse("serial", 110)
        self.assertTrue(serial["ok"], serial.get("error"))
        self.assertNotIn("fuse_tree", serial)
        os.environ[self.s.FUSE_TREE_ENV] = "1"
        tree = self._run_fuse("tree", 110)
        self.assertTrue(tree["ok"], tree.get("error"))
        self.assertTrue(tree.get("fuse_tree"))
        self.assertTrue(tree["valid"])
        self.assertEqual(len(tree["solids"]), len(serial["solids"]))
        self.assertAlmostEqual(tree["volume"], serial["volume"], delta=1e-6 * serial["volume"])
        self.assertEqual(json.dumps(sorted(tree["invariants"])), json.dumps(sorted(serial["invariants"])))


if __name__ == "__main__":
    unittest.main()
