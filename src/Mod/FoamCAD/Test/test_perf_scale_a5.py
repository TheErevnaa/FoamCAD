"""A5 perf-scale regression tests (BUG-752, BUG-670 helpers, BUG-368/370 routing); plain CPython."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_assembly_gui_contract as _contract  # noqa: E402


class SingleAssemblyDestinationTests(unittest.TestCase):
    """BUG-752: nothing selected + exactly one assembly in the document is not a question to ask."""

    @classmethod
    def setUpClass(cls):
        _contract.AssemblyGuiTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        _contract.AssemblyGuiTests.tearDownClass.__func__(cls)

    def setUp(self):
        self.selection[:] = []
        type(self).gui_active_doc = self.doc

    def test_one_assembly_no_selection_needs_no_chooser(self):
        only = [o for o in self.doc.Objects if o is not self.nested]
        with patch.object(self.doc, "Objects", only), \
                patch.object(self.ui, "choose_assembly", side_effect=AssertionError("modal chooser opened")):
            self.assertIs(self.adapter.resolve_assembly(prompt="Large-assembly mode of"), self.assembly)

    def test_two_assemblies_still_ask(self):
        with patch.object(self.ui, "choose_assembly", return_value=self.nested) as choose:
            self.assertIs(self.adapter.resolve_assembly(), self.nested)
            choose.assert_called_once()


class _Shape:
    def __init__(self, faces):
        self._faces = faces
        self.Faces = [object()] * faces

    def isNull(self):
        return False

    def countElement(self, kind):
        assert kind == "Face"
        return self._faces


class _Doc:
    def __init__(self, **faces):
        self.objects = {name: type("O", (), {"Shape": _Shape(n)})() for name, n in faces.items()}

    def getObject(self, name):
        return self.objects.get(name)


class _Command:
    def __init__(self, command_id, **params):
        self.command_id, self.params = command_id, params


class AutoOffloadTests(unittest.TestCase):
    """BUG-368: an undecided user gets the worker for Booleans heavy enough to freeze the GUI, not for small ones."""

    def test_heavy_cut_is_wanted(self):
        from foamcad.cad import offload_tasks as tasks
        doc = _Doc(Plate=200, Holes=150)
        self.assertTrue(tasks.auto_wanted(doc, _Command("CAD.BOOLEAN.CUT", base="Plate", tool="Holes")))

    def test_small_cut_stays_in_process(self):
        from foamcad.cad import offload_tasks as tasks
        doc = _Doc(Box=6, Cyl=3)
        self.assertFalse(tasks.auto_wanted(doc, _Command("CAD.BOOLEAN.CUT", base="Box", tool="Cyl")))

    def test_fuse_tools_are_summed(self):
        from foamcad.cad import offload_tasks as tasks
        doc = _Doc(A=100, B=100, C=101)
        self.assertTrue(tasks.auto_wanted(doc, _Command("CAD.BOOLEAN.FUSE", base="A", tools=["B", "C"])))

    def test_other_commands_and_missing_operands_are_not_wanted(self):
        from foamcad.cad import offload_tasks as tasks
        doc = _Doc(A=1000)
        self.assertFalse(tasks.auto_wanted(doc, _Command("DIRECT.MOVE.BODY", base="A")))
        self.assertFalse(tasks.auto_wanted(doc, _Command("CAD.BOOLEAN.CUT", base="A", tool="Gone")))


class FirstUseWarmupTests(unittest.TestCase):
    """BUG-369: first-use imports are cut into separate idle slices after startup."""

    def test_one_import_per_slice_and_failures_do_not_stop_the_chain(self):
        import importlib
        warm = importlib.import_module("Gui.import_warmup")
        queue, imported = [], []
        real = __import__

        def spy(name, *args, **kwargs):
            if name.startswith("zz_a5_"):
                imported.append(name)
                if name == "zz_a5_missing":
                    raise ImportError(name)
                return object()
            return real(name, *args, **kwargs)

        with patch("builtins.__import__", spy):
            warm.warm_first_use(("zz_a5_one", "zz_a5_missing", "zz_a5_three"),
                                schedule=lambda delay, fn: queue.append((delay, fn)), start_ms=1500, gap_ms=300)
            self.assertEqual(imported, [], "nothing is imported while scheduling")
            self.assertEqual([d for d, _ in queue], [1500])
            queue.pop(0)[1]()
            self.assertEqual(imported, ["zz_a5_one"])
            queue.pop(0)[1]()
            queue.pop(0)[1]()
        self.assertEqual(imported, ["zz_a5_one", "zz_a5_missing", "zz_a5_three"])
        self.assertEqual(queue, [])

    def test_named_modules_cover_the_stalls_in_the_record(self):
        import importlib
        warm = importlib.import_module("Gui.import_warmup")
        self.assertIn("pivy.coin", warm.FIRST_USE_MODULES)
        self.assertIn("JointObject", warm.FIRST_USE_MODULES)
        # BUG-2566: what the first sketch edit imported inside setEdit
        self.assertTrue({"Show.mTempoVis", "Show.SceneDetails.Workbench", "Profiles"} <= set(warm.FIRST_USE_MODULES))


class _Pose:
    """A Part.Shape stand-in: TShape identity is `tshape`, the location is `base` / `q`."""

    def __init__(self, tshape, base=(0.0, 0.0, 0.0), q=(0.0, 0.0, 0.0, 1.0)):
        self.tshape = tshape
        vec = type("V", (), {"x": base[0], "y": base[1], "z": base[2]})()
        rot = type("R", (), {"Q": q})()
        self.Placement = type("P", (), {"Base": vec, "Rotation": rot})()

    def isPartner(self, other):
        return self.tshape is other.tshape

    def isNull(self):
        return False

    def isValid(self):
        raise AssertionError("isValid must not run for a shape that only moved")


class _Document:
    Name = "D"


class MovedShapeMemoTests(unittest.TestCase):
    """BUG-672: a body that only moved is not measured (BoundBox + Volume) again."""

    def setUp(self):
        from foamcad.cad import shape_memo
        self.memo = shape_memo
        self.memo.clear()
        self.document = _Document()

    def test_translated_partner_shifts_the_box_and_keeps_the_volume(self):
        tshape = object()
        self.memo.remember(self.document, _Pose(tshape), [0, 0, 0, 10, 20, 30], 6000.0)
        box, volume = self.memo.recall(self.document, _Pose(tshape, base=(1.0, -2.0, 0.5)))
        self.assertEqual(box, [1.0, -2.0, 0.5, 11.0, 18.0, 30.5])
        self.assertEqual(volume, 6000.0)

    def test_a_rotated_or_rebuilt_shape_is_measured(self):
        tshape = object()
        self.memo.remember(self.document, _Pose(tshape), [0, 0, 0, 1, 1, 1], 1.0)
        self.assertIsNone(self.memo.recall(self.document, _Pose(tshape, q=(0.0, 0.0, 0.7071067811865476, 0.7071067811865476))))
        self.assertIsNone(self.memo.recall(self.document, _Pose(object())))

    def test_the_memo_is_bounded_and_forgets_a_closed_document(self):
        for _ in range(self.memo.LIMIT + 5):
            self.memo.remember(self.document, _Pose(object()), [0] * 6, 1.0)
        self.assertLessEqual(len(self.memo._ENTRIES), self.memo.LIMIT)
        closed = type("Closed", (), {"Name": property(lambda self: (_ for _ in ()).throw(ReferenceError("closed")))})()
        self.memo.remember(closed, _Pose(object()), [0] * 6, 1.0)
        self.memo.remember(self.document, _Pose(object()), [0] * 6, 1.0)
        self.assertTrue(all(entry["document"] is self.document for entry in self.memo._ENTRIES))

    def test_a_shape_that_only_moved_is_not_revalidated(self):
        from foamcad.cad import handlers
        tshape = object()
        self.assertTrue(handlers._same_shape(_Pose(tshape, base=(5.0, 0.0, 0.0)), _Pose(tshape)))
        self.assertFalse(handlers._same_shape(_Pose(object()), _Pose(tshape)))
        self.assertFalse(handlers._same_shape(_Pose(tshape), None))
        self.assertTrue(handlers._same_shape(_Pose(object()), handlers.RIGID))  # an App::Part moved by Placement


if __name__ == "__main__":
    unittest.main()
