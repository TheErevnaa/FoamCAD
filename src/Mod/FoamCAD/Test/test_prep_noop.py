# SPDX-License-Identifier: LGPL-2.1-or-later
"""Regression tests for TD-L5-001, -002, -005 and -008 (repair no-ops).

* Stitch must not turn a clean solid into a shell, and must refuse a sew that
  closes nothing; a sew that closes the shell yields a solid.
* Heal must actually remove small edges/faces, refuse when nothing changed,
  and keep its result in the source's container.
* Every governed repair refuses an identical result instead of committing a
  copy (hidden source, lost parametric type, an undo step for nothing), while
  real defects still commit.
* A working tolerance above the declared maximum is refused.

The policy and the no-op comparison run on a bare interpreter. The geometry
tests need FoamCAD's Part module and are skipped without it; they run under
FoamCADCmd (import this module and hand it to unittest).
"""

from __future__ import annotations

import itertools
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.prep import RepairPolicy, Tolerance, tolerance_from_params  # noqa: E402
from foamcad.prep.handlers import _unchanged  # noqa: E402

try:
    import FoamApp  # noqa: F401
    import Part

    # Other test modules register empty FoamCAD/Part stubs; only the real module has newDocument.
    HAVE_PART = hasattr(FoamApp, "newDocument") and hasattr(Part, "makeBox")
except ImportError:
    HAVE_PART = False


class TestWorkingAboveMaximum(unittest.TestCase):
    """TD-L5-005 / TI-E-012: 0.5 mm working under a 0.1 mm maximum."""

    def test_refused(self):
        with self.assertRaises(ValueError) as caught:
            Tolerance(policy=RepairPolicy.DECLARED_TOLERANCE, working_mm=0.5, maximum_mm=0.1)
        self.assertIn("exceeds the declared maximum", str(caught.exception))

    def test_refused_from_params(self):
        with self.assertRaises(ValueError):
            tolerance_from_params({"tolerance": Quantity(0.5, "mm"),
                                   "max_deviation": Quantity(0.1, "mm")})

    def test_equal_and_below_accepted(self):
        Tolerance(working_mm=0.1, maximum_mm=0.1)
        Tolerance(working_mm=0.01, maximum_mm=0.1)


def _fake(volume=24000.0, area=5200.0, faces=6, valid=True, shape_type="Solid", xmax=30.0):
    return SimpleNamespace(
        ShapeType=shape_type, Solids=[1], Shells=[1], Faces=[1] * faces,
        Edges=[1] * 12, Vertexes=[1] * 8, isValid=lambda: valid,
        Volume=volume, Area=area,
        BoundBox=SimpleNamespace(XMin=0.0, YMin=0.0, ZMin=0.0, XMax=xmax, YMax=20.0,
                                 ZMax=40.0, DiagonalLength=53.85),
    )


class TestUnchanged(unittest.TestCase):
    """TD-L5-008: the generic no-op comparison used by `_governed`."""

    def test_identical_is_unchanged(self):
        self.assertTrue(_unchanged(_fake(), _fake()))

    def test_kernel_noise_is_unchanged(self):
        self.assertTrue(_unchanged(_fake(), _fake(volume=24000.0 + 1e-8, xmax=30.0 + 1e-8)))

    def test_orientation_flip_is_a_change(self):
        self.assertFalse(_unchanged(_fake(volume=-24000.0), _fake(volume=24000.0)))

    def test_topology_change_is_a_change(self):
        self.assertFalse(_unchanged(_fake(faces=10), _fake(faces=6)))

    def test_validity_change_is_a_change(self):
        self.assertFalse(_unchanged(_fake(valid=False), _fake(valid=True)))

    def test_type_change_is_a_change(self):
        self.assertFalse(_unchanged(_fake(shape_type="Compound"), _fake(shape_type="Shell")))

    def test_moved_wall_is_a_change(self):
        self.assertFalse(_unchanged(_fake(), _fake(xmax=30.01)))


@unittest.skipUnless(HAVE_PART, "needs FoamCAD's Part module (run under FoamCADCmd)")
class TestRepairNoOps(unittest.TestCase):
    _counter = itertools.count()

    def setUp(self):
        from foamcad.cad import register_all as register_cad
        from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source
        from foamcad.prep import register_all as register_prep
        from foamcad.revision import OperationJournal, RevisionGraph
        from foamcad.semantic import RegionTable

        self.doc = FoamApp.newDocument(f"prepnoop{next(self._counter)}")
        self.doc.UndoMode = 1
        graph = RevisionGraph(root_actor="user")
        facade = Facade(
            graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(), document=self.doc,
        )
        register_cad(facade)
        register_prep(facade)

        def run(command_id, **params):
            return facade.execute(Command(
                command_id=command_id, actor=Actor.USER, source=Source.GUI,
                expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
                idempotency_key=f"prepnoop-{next(self._counter)}", params=params,
            ))

        self.run_op = run

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def add(self, name, shape, type_id="Part::Feature"):
        obj = self.doc.addObject(type_id, name)
        if shape is not None:
            obj.Shape = shape
        self.doc.recompute()
        return obj

    def created(self, result):
        names = [e.identifier for e in result.created if e.kind == "object"]
        return self.doc.getObject(names[0])

    def assert_refused(self, command_id, obj, expect=None, **params):
        objects, undo, type_id = len(self.doc.Objects), self.doc.UndoCount, obj.TypeId
        result = self.run_op(command_id, target=obj.Name, **params)
        self.assertFalse(result.succeeded, f"{command_id} committed on {obj.Name}")
        self.assertEqual(len(self.doc.Objects), objects)
        self.assertEqual(self.doc.UndoCount, undo)
        self.assertEqual(obj.TypeId, type_id)
        self.assertTrue(obj.Visibility)
        if expect:
            self.assertIn(expect, result.message)
        return result

    def test_clean_parametric_box_is_refused_by_every_repair(self):
        box = self.add("Box", None, "Part::Box")
        for command_id in ("PREP.HEAL", "PREP.ORIENT_FIX", "PREP.REMOVE_DUPLICATES",
                           "PREP.REMOVE_EXTRA_EDGES", "PREP.FIX_INEXACT_EDGES",
                           "PREP.SIMPLIFY", "PREP.MERGE_FACES"):
            with self.subTest(command_id):
                self.assert_refused(command_id, box, "nothing to change")

    def test_stitch_refuses_a_clean_solid(self):
        box = self.add("Box", None, "Part::Box")
        self.assert_refused("PREP.SEW", box, "nothing to stitch")

    def test_stitch_refuses_working_above_maximum(self):
        loose = self.add("Loose", Part.makeCompound([f.copy() for f in Part.makeBox(10, 10, 10).Faces]))
        self.assert_refused("PREP.SEW", loose, "exceeds the declared maximum",
                            tolerance=Quantity(0.5, "mm"), max_deviation=Quantity(0.1, "mm"))

    def test_stitch_refuses_a_sew_that_closes_nothing(self):
        faces = Part.makeBox(20, 20, 20).Faces
        lid = faces[5].copy()
        lid.translate(FoamApp.Vector(0, 0, 0.02))
        gapped = self.add("Gapped", Part.makeCompound([Part.Shell(faces[:5]), lid]))
        self.assert_refused("PREP.SEW", gapped, "nothing stitched")

    def test_stitch_that_closes_the_shell_makes_a_solid(self):
        loose = self.add("Loose", Part.makeCompound([f.copy() for f in Part.makeBox(10, 10, 10).Faces]))
        result = self.run_op("PREP.SEW", target=loose.Name)
        self.assertTrue(result.succeeded, result.message)
        shape = self.created(result).Shape
        self.assertEqual(shape.ShapeType, "Solid")
        self.assertAlmostEqual(shape.Volume, 1000.0, places=6)

    def test_heal_removes_short_edges_and_sliver(self):
        # A 5e-5 mm chamfer: 7.07e-5 mm edges and a 40 x 7e-5 mm sliver face.
        solid = Part.makeBox(60, 40, 100)
        edge = next(e for e in solid.Edges if abs(e.Length - 40) < 1e-9)
        chamfered = solid.makeChamfer(5e-5, [edge])
        self.assertEqual(len(chamfered.Faces), 7)
        body = self.add("Chamfered", chamfered)
        result = self.run_op("PREP.HEAL", target=body.Name)
        self.assertTrue(result.succeeded, result.message)
        healed = self.created(result).Shape
        self.assertTrue(healed.isValid())
        self.assertEqual(len(healed.Faces), 6)
        self.assertGreater(min(e.Length for e in healed.Edges), 0.01)

    def test_heal_keeps_the_result_in_the_source_container(self):
        solid = Part.makeBox(60, 40, 100)
        edge = next(e for e in solid.Edges if abs(e.Length - 40) < 1e-9)
        rig = self.doc.addObject("App::Part", "Rig")
        body = self.add("Chamfered", solid.makeChamfer(5e-5, [edge]))
        rig.addObject(body)
        self.doc.recompute()
        result = self.run_op("PREP.HEAL", target=body.Name)
        self.assertTrue(result.succeeded, result.message)
        self.assertIs(self.created(result).getParentGeoFeatureGroup(), rig)

    @staticmethod
    def _gapped_box_faces(gap):
        """A 20 mm box's six faces, the lid lifted by `gap` mm."""
        faces = [f.copy() for f in Part.makeBox(20, 20, 20).Faces]
        faces[5].translate(FoamApp.Vector(0, 0, gap))
        return faces

    def test_sew_shape_honours_its_tolerance(self):
        # ISSUE-26: TopoShapePy::sewShape parsed the tolerance and sewed at 1e-6.
        for tolerance, closed in ((1e-2, True), (1e-7, False)):
            with self.subTest(tolerance=tolerance):
                shape = Part.makeCompound(self._gapped_box_faces(1e-3))
                shape.sewShape(tolerance)
                self.assertEqual(bool(shape.Shells) and all(s.isClosed() for s in shape.Shells),
                                 closed)

    def test_stitch_closes_a_gap_within_the_working_tolerance(self):
        faces = self._gapped_box_faces(1e-3)
        gapped = self.add("Gapped", Part.makeCompound([Part.Shell(faces[:5]), faces[5]]))
        self.assert_refused("PREP.SEW", gapped, "nothing stitched", policy="kernel_tolerance")
        result = self.run_op("PREP.SEW", target=gapped.Name, tolerance=Quantity(0.01, "mm"))
        self.assertTrue(result.succeeded, result.message)
        shape = self.created(result).Shape
        self.assertEqual(shape.ShapeType, "Solid")
        self.assertAlmostEqual(shape.Volume, 8000.0, delta=1.0)

    @staticmethod
    def _chamfered(length):
        solid = Part.makeBox(length, 40, 100)
        edge = next(e for e in solid.Edges if abs(e.Length - 40) < 1e-9)
        return solid.makeChamfer(5e-5, [edge])

    def test_heal_result_is_parametric_on_its_source(self):
        body = self.add("Chamfered", self._chamfered(60))
        result = self.run_op("PREP.HEAL", target=body.Name, tolerance=Quantity(0.001, "mm"))
        self.assertTrue(result.succeeded, result.message)
        healed = self.created(result)
        self.assertEqual(healed.TypeId, "Part::FeaturePython")
        self.assertIs(healed.Source, body)
        self.assertEqual((healed.Policy, healed.WorkingTolerance, healed.MaximumDeviation),
                         ("declared_tolerance", 0.001, -1.0))
        self.assertEqual(len(healed.Shape.Faces), 6)

        # Editing the source re-heals the result.
        body.Shape = self._chamfered(80)
        self.doc.recompute()
        self.assertNotIn("Invalid", healed.State)
        self.assertEqual(len(healed.Shape.Faces), 6)
        self.assertAlmostEqual(healed.Shape.BoundBox.XLength, 80.0, places=6)

        # The link, the budget and the proxy survive save and reopen.
        import tempfile

        path = str(Path(tempfile.mkdtemp()) / "healed.FCStd")
        name = healed.Name
        self.doc.saveAs(path)
        FoamApp.closeDocument(self.doc.Name)
        self.doc = FoamApp.openDocument(path)
        healed, body = self.doc.getObject(name), self.doc.getObject("Chamfered")
        self.assertIs(healed.Source, body)
        self.assertEqual(type(healed.Proxy).__name__, "HealedFeature")
        self.assertEqual(healed.WorkingTolerance, 0.001)
        body.Shape = self._chamfered(50)
        self.doc.recompute()
        self.assertNotIn("Invalid", healed.State)
        self.assertAlmostEqual(healed.Shape.BoundBox.XLength, 50.0, places=6)
        self.assertEqual(len(healed.Shape.Faces), 6)

    def test_over_budget_reheal_fails_the_recompute_and_keeps_the_shape(self):
        # ISSUE-26. ShapeFix moves geometry by at most the working tolerance,
        # so a real edit rarely reaches the budget; the re-heal's result is
        # displaced 0.5 mm and the recompute's own measure and check refuse it.
        from unittest import mock

        from foamcad.prep import handlers

        body = self.add("Chamfered", self._chamfered(60))
        result = self.run_op("PREP.HEAL", target=body.Name, tolerance=Quantity(0.001, "mm"),
                             max_deviation=Quantity(0.001, "mm"))
        self.assertTrue(result.succeeded, result.message)
        healed = self.created(result)
        real = handlers._heal_result

        def displaced(shape, tolerance, label=""):
            shape = real(shape, tolerance)[0].copy()
            shape.translate(FoamApp.Vector(0.5, 0, 0))
            return shape, None

        with mock.patch.object(handlers, "_heal_result", displaced):
            body.Shape = self._chamfered(80)
            self.doc.recompute()
        # A recompute error naming the deviation and the budget; the status
        # bar's RecomputeErrorObserver shows State + getStatusString.
        self.assertIn("Invalid", healed.State)
        self.assertIn("0.5 mm", healed.getStatusString())
        self.assertIn("budget of 0.001 mm", healed.getStatusString())
        # The previous valid shape stays, not a blank one, and reopens as such.
        self.assertAlmostEqual(healed.Shape.BoundBox.XLength, 60.0, places=6)
        self.assertEqual(len(healed.Shape.Faces), 6)
        import tempfile

        path = str(Path(tempfile.mkdtemp()) / "overbudget.FCStd")
        name = healed.Name
        self.doc.saveAs(path)
        FoamApp.closeDocument(self.doc.Name)
        self.doc = FoamApp.openDocument(path)
        healed, body = self.doc.getObject(name), self.doc.getObject("Chamfered")
        self.assertAlmostEqual(healed.Shape.BoundBox.XLength, 60.0, places=6)

        # An edit that heals within budget clears the error.
        body.Shape = self._chamfered(70)
        self.doc.recompute()
        self.assertNotIn("Invalid", healed.State)
        self.assertAlmostEqual(healed.Shape.BoundBox.XLength, 70.0, places=6)

    def test_a_real_source_edit_reaches_the_over_budget_path(self):
        # ISSUE-26: no mock. A working tolerance above the 0.01 mm declared
        # budget with no maximum (Property view: WorkingTolerance 0.05,
        # MaximumDeviation -1) lets ShapeFix collapse a 0.02 mm chamfer strip,
        # which moves the corner by 0.02/sqrt(2) mm -- over the budget.
        def chamfered(width):
            solid = Part.makeBox(60, 40, 100)
            edge = next(e for e in solid.Edges if abs(e.Length - 40) < 1e-9)
            return solid.makeChamfer(width, [edge])

        body = self.add("Chamfered", chamfered(5e-5))
        result = self.run_op("PREP.HEAL", target=body.Name, tolerance=Quantity(0.05, "mm"))
        self.assertTrue(result.succeeded, result.message)
        healed = self.created(result)
        self.assertEqual((healed.WorkingTolerance, healed.MaximumDeviation), (0.05, -1.0))
        self.assertEqual(len(healed.Shape.Faces), 6)

        body.Shape = chamfered(0.02)
        self.doc.recompute()
        self.assertIn("Invalid", healed.State)
        status = healed.getStatusString()
        self.assertIn("0.0141421 mm", status)
        self.assertIn("budget of 0.01 mm", status)
        self.assertEqual(len(healed.Shape.Faces), 6)  # the last valid shape stays

        body.Shape = chamfered(0.008)  # 0.0057 mm: within budget again
        self.doc.recompute()
        self.assertNotIn("Invalid", healed.State)

    def test_real_defects_still_commit(self):
        inverted = self.add("Inverted", Part.makeBox(30, 20, 40).reversed())
        result = self.run_op("PREP.ORIENT_FIX", target=inverted.Name)
        self.assertTrue(result.succeeded, result.message)
        self.assertAlmostEqual(self.created(result).Shape.Volume, 24000.0, places=6)

        for command_id in ("PREP.REMOVE_EXTRA_EDGES", "PREP.MERGE_FACES"):
            fused = self.add("Fused", Part.makeBox(20, 20, 20).fuse(
                Part.makeBox(20, 20, 20, FoamApp.Vector(20, 0, 0))))
            self.assertEqual(len(fused.Shape.Faces), 10)
            result = self.run_op(command_id, target=fused.Name)
            self.assertTrue(result.succeeded, result.message)
            self.assertEqual(len(self.created(result).Shape.Faces), 6)


if __name__ == "__main__":
    unittest.main()
