# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2474 / BUG-2473: tolerances come from the geometry.

* refine (the operation that inflated the pavilion to 4.07e7 mm) ends within the commit bound;
* the commit rule refuses a result that carries more than 100x what its geometry needs;
* PREP.FIX_INEXACT_EDGES lowers an inflated body's tolerances and reports before/after.

Run under FoamCADCmd (native runtime); skipped under plain CPython.
"""
import math
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _layout import plan_path  # noqa: E402
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

A, B = 50000.0, 25000.0


def _sweep(pts):
    import Part
    V = FoamApp.Vector
    vs = [V(A + u, 0, z) for u, z in pts]
    path = Part.Wire([Part.Ellipse(V(0, 0, 0), A, B).toShape()])
    return path.makePipeShell([Part.makePolygon(vs + [vs[0]])], True, True)


def _intake(t):
    import Part
    V = FoamApp.Vector
    p = V(A * math.cos(t), B * math.sin(t), 0)
    tan = V(-A * math.sin(t), B * math.cos(t), 0)
    tan.normalize()
    box = Part.makeBox(3400.0, 600.0, 300.0)
    box.translate(V(0, -300.0, -400.0))
    turn = FoamApp.Rotation(V(0, 0, 1), math.degrees(math.atan2(-tan.x, tan.y)))
    box.Placement = FoamApp.Placement(p, turn).multiply(box.Placement)
    return box


def _inflated_box():
    """A 100 mm box whose edges and vertices are stamped 5 mm wide: geometry exact, tolerances not."""
    import Part
    box = Part.makeBox(100, 60, 40)
    limits = Part.ShapeFix.ShapeTolerance()
    for edge in box.Edges:
        limits.setTolerance(edge, 5.0)
    for vertex in box.Vertexes:
        limits.setTolerance(vertex, 5.0)
    return box


@unittest.skipIf(FoamApp is None, native_reason())
class ToleranceHealthTests(unittest.TestCase):
    def test_refine_of_the_pavilion_cut_ends_within_the_bound(self):
        # The pavilion step that inflated (BUG-2474): refine of a cut through a body swept round an ellipse.
        # Raw removeSplitter unites faces across the closed surface's seam (1.5e6 mm, Face14/19/21 past their
        # surface's end on build 3 too); no tolerance repair heals that. What the product commits is
        # `tolerance_health.refined`: the refined body when its geometry is sound, else the unrefined one.
        from foamcad.cad import tolerance_health as th
        outer = _sweep([(-2700, -500), (2700, -500), (3100, 2200), (0, 3900), (-3100, 2200)])
        inner = _sweep([(-2600, 0), (2600, 0), (3000, 2150), (0, 3780), (-3000, 2150)])
        duct = _sweep([(-300, -400), (300, -400), (300, -100), (-300, -100)])
        import Part
        cut = outer.cut(inner).cut(duct).cut(Part.Compound([_intake(math.pi / 2), _intake(3 * math.pi / 2)]))
        body = th.refined(cut)
        self.assertEqual(th.faces_past_surface(body), [])
        self.assertTrue(body.isValid())
        self.assertLessEqual(body.getTolerance(1), th.bound(body, cut.getTolerance(1)),
                             f"committed {body.getTolerance(1):.4g} mm (unrefined {cut.getTolerance(1):.4g})")
        self.assertIsNone(th.tolerance_fault(body, cut.getTolerance(1)))
        self.assertAlmostEqual(body.Volume / cut.Volume, 1.0, places=6)  # the user's body, not a smaller one

    def test_a_lone_vertex_keeps_the_commit_rule(self):
        # BUG-2502: a shape without extent has bound 0; its 1e-7 mm is what its geometry needs, not a fault
        import Part
        from foamcad.cad import tolerance_health as th
        self.assertIsNone(th.tolerance_fault(Part.Vertex(1, 2, 3)))

    def test_a_fuzzy_boolean_feature_of_a_placed_base_stays_in_place(self):
        # BUG-2497: `compute` returns a placed base's result in the base's frame; a recomputing feature's Shape takes
        # the feature's Placement, so `install` hands it the result's frame (without it the cut landed 2000 mm away)
        import FoamApp as App
        import Part
        from foamcad.cad.fuzzy_boolean import FuzzyBooleanFeature
        doc = App.newDocument("placed_fuzzy")
        try:
            base = doc.addObject("Part::Feature", "B")
            base.Shape = Part.makeBox(100, 100, 100)
            base.Placement = App.Placement(App.Vector(1000, -2000, 300), App.Rotation(App.Vector(0, 0, 1), 30))
            tool = doc.addObject("Part::Feature", "T")
            tool.Shape = Part.makeBox(30, 30, 300, base.Shape.Vertexes[0].Point - App.Vector(10, 10, 10))
            feature = doc.addObject("Part::FeaturePython", "F")
            FuzzyBooleanFeature.setup(feature, "Cut", base, [tool], 0.0, False)
            for turn in (30, 45):  # the base turned again: the result follows it
                base.Placement = App.Placement(App.Vector(1000, -2000, 300), App.Rotation(App.Vector(0, 0, 1), turn))
                doc.recompute()
                want, got = base.Shape.cut(tool.Shape).BoundBox, feature.Shape.BoundBox
                self.assertLess(max(abs(a - b) for a, b in zip(
                    (got.XMin, got.YMin, got.ZMin, got.XMax, got.YMax, got.ZMax),
                    (want.XMin, want.YMin, want.ZMin, want.XMax, want.YMax, want.ZMax))), 1e-6)
        finally:
            App.closeDocument(doc.Name)

    def test_retolerance_takes_the_tolerances_from_the_geometry(self):
        from foamcad.cad import tolerance_health as th
        box = _inflated_box()
        self.assertIsNotNone(th.tolerance_fault(box))
        fixed, report = th.retolerance(box)
        self.assertEqual(report["max_tolerance_before_mm"], 5.0)
        self.assertLess(report["max_tolerance_after_mm"], 1e-6)
        self.assertEqual(report["edges_changed"], 12)
        self.assertEqual(report["vertices_changed"], 8)
        self.assertEqual(report["wide_vertices"], [])
        self.assertTrue(fixed.isValid())
        self.assertAlmostEqual(fixed.Volume, box.Volume, places=6)
        self.assertIsNone(th.tolerance_fault(fixed))
        self.assertEqual(box.getTolerance(1), 5.0)  # the source is not touched

    def test_a_healed_copy_changed_in_place_does_not_poison_the_memo(self):
        # BUG-2535: healed() handed out its memo entry; the edit installed it, ShellPlugged's MultiFuse refine
        # rewrote its tolerances in place (0.0102 -> 4.07e7 mm) and every later hit computed on the damage
        import Part
        from foamcad.cad import tolerance_health as th
        box = _inflated_box()
        first, report = th.healed(box)
        clean = th.max_tolerance(first)
        self.assertLess(clean, 1e-6)
        stamp = Part.ShapeFix.ShapeTolerance()
        for edge in first.Edges:
            stamp.setTolerance(edge, 7.0)
        self.assertGreaterEqual(th.max_tolerance(first), 7.0)
        again, report_again = th.healed(box)
        self.assertIs(report_again, report)                              # a memo hit, not a second heal
        self.assertFalse(again.isPartner(first))
        self.assertEqual(th.max_tolerance(again), clean)

    def test_a_body_healed_then_moved_is_healed_where_it_now_is(self):
        # the heal memo matched on isPartner / fingerprint, both blind to location: the same body under a new
        # Placement got the copy healed at the old one
        from foamcad.cad import tolerance_health as th
        box = _inflated_box()
        first, _report = th.healed(box)
        moved = box.copy()
        moved.Placement = FoamApp.Placement(FoamApp.Vector(500.0, -200.0, 30.0),
                                            FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 30.0))
        again, _report = th.healed(moved)
        self.assertLess(again.getTolerance(1), 1e-6)
        self.assertTrue(again.Placement.isSame(moved.Placement, 1e-9), again.Placement)
        want, got = moved.BoundBox, again.BoundBox
        for a, b in ((want.XMin, got.XMin), (want.YMin, got.YMin), (want.ZMin, got.ZMin),
                     (want.XMax, got.XMax), (want.YMax, got.YMax), (want.ZMax, got.ZMax)):
            self.assertAlmostEqual(a, b, delta=1e-6)
        self.assertGreater((again.BoundBox.Center - first.BoundBox.Center).Length, 100.0)


_HEALED_VENTS50 = plan_path("Plan/artifacts/plan-021-20261111/3A/bug2488/vents50_healed.bin")


@unittest.skipIf(FoamApp is None, native_reason())
@unittest.skipUnless(_HEALED_VENTS50, "the saved pavilion body is not on this machine")
class PlacedValidityTests(unittest.TestCase):
    """BUG-2497: BRepCheck is not frame-independent; the vents50 body is valid at the identity and not under
    Placement (1000,-2000,300) yaw 30 (2A r12). Every FoamCAD gate judges a body in its own frame."""

    @classmethod
    def setUpClass(cls):
        import Part
        body = Part.Shape()
        body.importBinary(str(_HEALED_VENTS50))
        cls.body = body.Solids[0] if body.ShapeType != "Solid" and len(body.Solids) == 1 else body
        cls.frame = FoamApp.Placement(FoamApp.Vector(1000, -2000, 300), FoamApp.Rotation(30, 0, 0))

    def placed(self):
        shape = self.body.copy(False)  # fresh sub-shapes: nothing in the validity memo
        shape.Placement = self.frame
        return shape

    def test_the_host_operand_check_judges_a_placed_body_in_its_own_frame(self):
        from foamcad.cad.handlers import _checked_valid
        from foamcad.direct import stack
        placed = self.placed()
        self.assertFalse(self.placed().isValid(), "premise: BRepCheck fails the placed body")
        self.assertTrue(_checked_valid(placed))
        self.assertTrue(stack.known_valid(placed))  # the worker's trust list (offload_tasks operand_valid)

    def test_tolerances_from_the_geometry_keep_the_body_valid_wherever_it_stands(self):
        # BUG-2497 at the cause: retolerance stamped each edge at exactly the deviation it measured (1.4e-7 mm on 75
        # edges of Face2), so BRepCheck measuring again under a Placement went over by round-off (1e-11 mm)
        from foamcad.cad import tolerance_health as th
        fixed, _report = th.retolerance(self.body)
        self.assertTrue(fixed.isValid())
        for frame in (self.frame, FoamApp.Placement(FoamApp.Vector(0.001, 0, 0), FoamApp.Rotation()),
                      FoamApp.Placement(FoamApp.Vector(65536, 0, 0), FoamApp.Rotation())):
            moved = fixed.copy(False)
            moved.Placement = frame
            self.assertTrue(moved.isValid(), frame)

    def test_the_worker_attests_a_placed_result_in_its_base_frame(self):
        import Part
        from foamcad.cad import fuzzy_boolean
        from foamcad.cad.tolerance_health import valid_in_own_frame
        placed = self.placed()
        corner = placed.Vertexes[0].Point
        tool = Part.makeBox(400.0, 400.0, 400.0, corner - FoamApp.Vector(200.0, 200.0, 200.0))
        result = fuzzy_boolean.compute(placed, [tool], "Cut", 0.0, False)
        print(f"BUG-2497 placed Cut: Placement {result.Placement}, isValid as placed {result.isValid()}", flush=True)
        self.assertTrue(valid_in_own_frame(result, frame=placed.Placement))  # offload_compute's attest

    def setUp(self):
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Facade
        from foamcad.prep.handlers import register_all as register_prep
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable
        self.doc = FoamApp.newDocument("ToleranceHealth")
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_prep(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def command(self, op, **params):
        from foamcad.facade import Actor, Command, Source
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def test_fix_inexact_edges_lowers_the_tolerances_and_says_by_how_much(self):
        from foamcad.facade import LifecycleState
        base = self.doc.addObject("Part::Feature", "Inflated")
        base.Shape = _inflated_box()
        self.doc.recompute()
        result = self.command("PREP.FIX_INEXACT_EDGES", target=base.Name)
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        repaired = self.doc.getObject(result.created[0].identifier).Shape
        self.assertLess(repaired.getTolerance(1), 1e-6)
        self.assertTrue(repaired.isValid())
        self.assertAlmostEqual(repaired.Volume, base.Shape.Volume, places=6)
        self.assertTrue(any("largest tolerance 5 mm -> " in w for w in result.warnings), result.warnings)

    def test_commit_rule_refuses_a_result_that_carries_tolerance_its_geometry_does_not_need(self):
        from foamcad.facade import EntityRef, LifecycleState

        def inflate(ctx):
            obj = self.doc.addObject("Part::Feature", "Made")
            obj.Shape = _inflated_box()
            ctx.created.append(EntityRef("object", obj.Name))

        self.facade.register("PREP.SIMPLIFY", inflate)
        self.doc.addObject("Part::Box", "Known")  # a name no object has is refused before the start
        result = self.command("PREP.SIMPLIFY", target="Known")
        self.assertIs(result.status, LifecycleState.ROLLED_BACK, result.message)
        self.assertIn("its geometry needs", result.message)
        self.assertIsNone(self.doc.getObject("Made"))

    def test_a_tolerance_the_operation_chose_and_reported_is_not_inflation(self):
        """Round 15: SHARE_TOPOLOGY's auto_tolerance runs with an estimate it reports, not a request's own; a result
        carrying that tolerance keeps the commit rule (it is what the operation chose), more does not."""
        from foamcad.cad.tolerance_health import tolerance_fault
        from foamcad.cad.units import Quantity
        from foamcad.cfd.solver_prep import _with_params
        from foamcad.facade import EntityRef, LifecycleState

        self.assertIsNone(tolerance_fault(_inflated_box(), 0.0, 5.5))
        self.assertIsNotNone(tolerance_fault(_inflated_box(), 0.0, 1.0))

        def inner(ctx):
            obj = self.doc.addObject("Part::Feature", "Made")
            obj.Shape = _inflated_box()
            ctx.created.append(EntityRef("object", obj.Name))

        self.facade.register("PREP.SIMPLIFY", lambda ctx: _with_params(ctx, inner, tolerance=Quantity(5.5, "mm")))
        self.doc.addObject("Part::Box", "Known")  # a name no object has is refused before the start
        result = self.command("PREP.SIMPLIFY", target="Known")
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)


if __name__ == "__main__":
    unittest.main()
