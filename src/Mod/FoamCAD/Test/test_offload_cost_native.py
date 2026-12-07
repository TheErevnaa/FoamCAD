"""Operand cache and hidden-assign install of an offloaded result (FoamCADCmd; no GUI, no worker)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipIf(FoamApp is None, native_reason())
class OperandCacheTests(unittest.TestCase):
    def setUp(self):
        import Part
        from foamcad.cad import offload_tasks as tasks
        self.Part, self.tasks = Part, tasks
        self.tmp = tempfile.TemporaryDirectory()
        self.doc = FoamApp.newDocument("CostCache")
        self.doc.addObject("Part::Feature", "A").Shape = Part.makeBox(10, 10, 10)
        self.doc.addObject("Part::Feature", "B").Shape = Part.makeBox(5, 5, 5)
        self.tasks.OPERANDS._entries.clear()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)
        self.tmp.cleanup()

    def _snapshot(self, base="A", tool="B"):
        out = os.path.join(self.tmp.name, "s%d" % len(os.listdir(self.tmp.name)))
        os.makedirs(out)
        task = self.tasks.ShapeTask("CAD.BOOLEAN.CUT", "Part::Cut", base, [tool])
        self.tasks.write_snapshot(self.doc, task, out)
        return out, task

    @staticmethod
    def _load(shape, path):
        (shape.importBinary if path.endswith(".bin") else shape.read)(path)

    def test_unchanged_operand_is_not_serialised_twice(self):
        self._snapshot()
        self.assertIsNotNone(self.tasks.OPERANDS.lookup(self.doc.getObject("A").Shape))
        out, task = self._snapshot()
        for name in ("A", "B"):
            restored = self.Part.Shape()
            self._load(restored, os.path.join(out, task.inputs[name]))
            self.assertAlmostEqual(restored.Volume, self.doc.getObject(name).Shape.Volume)

    def test_changed_operand_misses(self):
        self._snapshot()
        self.doc.getObject("A").Shape = self.Part.makeBox(20, 10, 10)
        self.assertIsNone(self.tasks.OPERANDS.lookup(self.doc.getObject("A").Shape))
        out, task = self._snapshot()
        restored = self.Part.Shape()
        self._load(restored, os.path.join(out, task.inputs["A"]))
        self.assertAlmostEqual(restored.Volume, 2000.0)

    def test_reversed_orientation_is_a_different_key(self):
        shape = self.doc.getObject("A").Shape
        path = os.path.join(self.tmp.name, "a.brep")
        shape.exportBrep(path)
        self.tasks.OPERANDS.remember(shape, path)
        flipped = shape.copy()
        flipped.reverse()
        self.assertIsNone(self.tasks.OPERANDS.lookup(flipped))

    def test_cache_is_bounded(self):
        for i in range(self.tasks.OPERANDS.LIMIT + 3):
            shape = self.Part.makeBox(1 + i, 1, 1)
            path = os.path.join(self.tmp.name, "b%d.brep" % i)
            shape.exportBrep(path)
            self.tasks.OPERANDS.remember(shape, path)
        self.assertLessEqual(len(self.tasks.OPERANDS._entries), self.tasks.OPERANDS.LIMIT)

    def test_installed_result_becomes_the_next_operand(self):
        from foamcad.cad import offload_result as result
        out, task = self._snapshot()
        workspace = os.path.join(self.tmp.name, "w")
        os.makedirs(workspace)
        cut = self.doc.getObject("A").Shape.cut(self.doc.getObject("B").Shape)
        cut.exportBrep(os.path.join(workspace, self.tasks.RESULT_SHAPE))
        pre = result.PrecomputedResult(workspace, task, {})
        pre.shape = cut
        feature = self.doc.addObject("Part::Feature", "R")
        pre.install(feature)
        self.assertIsNotNone(self.tasks.OPERANDS.lookup(feature.Shape))

    def test_headless_install_does_not_defer_display(self):
        from foamcad.cad import offload_result as result
        self.assertIsNone(result.display_hook)
        feature = self.doc.addObject("Part::Feature", "R")
        self.assertFalse(result.PrecomputedResult._hide_for_assign(feature))


if __name__ == "__main__":
    unittest.main()
