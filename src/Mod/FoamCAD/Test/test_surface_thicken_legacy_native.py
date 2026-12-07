"""CAD.SURFACE.THICKEN T2, second half (split from test_surface_thicken_offsets_native to keep each
module short): the refusal rules of Plan/artifacts/thicken-t2-20261013/CONTRACT.md, the equivalence of
the legacy thickness/side calls with their offset mapping, and a save/reopen/recompute round trip of
both the new and the pre-T2 (Thickness/Side) feature layout.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_thicken_native import (FoamApp, OP, SIDES, TOL, ThickenBase, fx_L,  # noqa: E402
                                         fx_cylinder, fx_plane, fx_strip_mixed, native_reason)

if FoamApp is not None:
    from foamcad.facade.envelope import Quantity  # noqa: E402

T = 1.0


@unittest.skipIf(FoamApp is None, native_reason())
class ThickenLegacyEquivalence(ThickenBase):
    """thickness/side must give the same solid as their (offset1, offset2, reverse) mapping."""

    MAPPING = {"normal": lambda t: (t, 0.0, False), "reverse": lambda t: (t, 0.0, True),
               "symmetric": lambda t: (t / 2, t / 2, False)}

    def test_every_side_on_each_fixture(self):
        for make in (fx_plane, lambda: fx_cylinder(False), lambda: fx_cylinder(True), fx_L, fx_strip_mixed):
            for side in SIDES:
                for t in (0.5, 2.0):
                    fx = make()
                    with self.subTest(fixture=fx.name, side=side, t=t):
                        self.setUp_fresh()
                        self.add_source(fx.shape)
                        refs = ["Src.Face%d" % (i + 1) for i in range(len(self.doc.Src.Shape.Faces))]
                        legacy = self.thicken(refs, t, side, name="Legacy")
                        o1, o2, rev = self.MAPPING[side](t)
                        new = self.thicken_offsets(refs, o1, o2, rev, name="New")
                        self.assertTrue(legacy.succeeded, legacy.message)
                        self.assertTrue(new.succeeded, new.message)
                        a, b = self.doc.Legacy.Shape, self.doc.New.Shape
                        self.assertAlmostEqual(a.Volume, b.Volume, delta=1e-9 * a.Volume)
                        self.assertLess((a.CenterOfMass - b.CenterOfMass).Length, 1e-9)
                        self.assertAlmostEqual(a.common(b).Volume, a.Volume, delta=1e-6 * a.Volume)
                        ra = [x.payload for x in legacy.artifacts if x.kind == "thicken_report"][0]
                        self.assertEqual((ra["offset1_mm"], ra["offset2_mm"], bool(ra["reverse"])), (o1, o2, rev))
                        self.assertEqual(ra["side"], side)
                        self.assertEqual(ra["thickness_mm"], t)


@unittest.skipIf(FoamApp is None, native_reason())
class ThickenOffsetsRefusals(ThickenBase):
    """CONTRACT: exactly one of thickness / offset1; side only with thickness; offset2 / reverse only with
    offset1; offset1 + offset2 strictly above the tolerance. All INVALID_INPUT, document unchanged."""

    def setUp(self):
        super().setUp()
        self.add_source(fx_plane().shape)
        self.refs = ["Src.Face1"]

    def refused(self, rule=True, **params):
        """`rule`: the refusal must come from the contract rules (the keys exist), not from 'unknown key'."""
        base_params = {"name": "Bad", "source": self.refs}
        base_params.update(params)
        r = self.assert_clean_refusal(lambda: self.run_op(OP, **base_params), code="INVALID_INPUT")
        if rule:
            self.assertNotIn("does not accept parameter", r.message)
        return r

    def q(self, v):
        return Quantity(v, "mm")

    def test_thickness_and_offset1_together(self):
        self.refused(thickness=self.q(1), offset1=self.q(1))

    def test_neither_thickness_nor_offset1(self):
        self.refused()
        self.refused(offset2=self.q(1))

    def test_side_with_offsets(self):
        self.refused(offset1=self.q(1), side="reverse")
        self.refused(offset1=self.q(1), offset2=self.q(1), side="symmetric")

    def test_offset2_or_reverse_with_thickness(self):
        self.refused(thickness=self.q(1), offset2=self.q(1))
        self.refused(thickness=self.q(1), reverse=True)

    def test_sum_not_above_zero_or_tolerance(self):
        for o1, o2 in ((1.0, -1.0), (0.0, 0.0), (1.0, -2.0), (0.005, 0.004), (0.01, 0.0), (1.0, -0.995)):
            with self.subTest(o1=o1, o2=o2):
                self.refused(offset1=self.q(o1), offset2=self.q(o2))
        with self.subTest(tolerance="0.1"):
            self.refused(offset1=self.q(0.05), offset2=self.q(0.04), tolerance=self.q(0.1))

    def test_unknown_key_and_bad_types(self):
        self.refused(rule=False, offset1=self.q(1), offset3=self.q(1))
        self.refused(offset1="thick")
        self.refused(offset1=self.q(1), reverse="yes")

    def test_just_above_the_tolerance_commits(self):
        r = self.thicken_offsets(self.refs, 0.011, 0.0, False)
        self.assertTrue(r.succeeded, r.message)
        self.assertAlmostEqual(self.doc.getObject(r.created[0].identifier).Shape.Volume, 200 * 0.011, delta=0.002)

    def test_negative_offset_that_keeps_positive_thickness_commits(self):
        r = self.thicken_offsets(self.refs, 1.0, -0.5, False)
        self.assertTrue(r.succeeded, r.message)
        shape = self.doc.getObject(r.created[0].identifier).Shape
        self.assertAlmostEqual(shape.Volume, 100.0, delta=0.1)
        self.assertAlmostEqual(shape.BoundBox.ZMin, 0.5, delta=TOL)
        self.assertAlmostEqual(shape.BoundBox.ZMax, 1.0, delta=TOL)


@unittest.skipIf(FoamApp is None, native_reason())
class ThickenDocumentRoundTrip(ThickenBase):
    """Save, reopen, recompute: new layout (Offset1/Offset2/Reverse) and the pre-T2 layout (Thickness/Side)."""

    def reopen(self, name):
        path = str(Path(tempfile.mkdtemp(prefix="thk-")) / (name + ".FCStd"))
        self.doc.saveAs(path)
        FoamApp.closeDocument(self.doc.Name)
        self.doc = FoamApp.openDocument(path)
        return self.doc

    def recomputed(self, obj):
        obj.touch()
        self.doc.recompute()
        self.assertNotIn("Invalid", obj.State, obj.State)
        return obj.Shape

    def test_new_layout_round_trip(self):
        self.add_source(fx_plane().shape)
        r = self.thicken_offsets(["Src.Face1"], 2.0, 1.0, True, name="Thk")
        self.assertTrue(r.succeeded, r.message)
        before = self.doc.Thk.Shape
        doc = self.reopen("t2")
        thk = doc.getObject("Thk")
        self.assertEqual((thk.Offset1.Value, thk.Offset2.Value, bool(thk.Reverse)), (2.0, 1.0, True))
        after = self.recomputed(thk)
        self.assertAlmostEqual(after.Volume, before.Volume, delta=1e-9 * before.Volume)
        self.assertLess((after.CenterOfMass - before.CenterOfMass).Length, 1e-9)

    def test_feature_set_edits_every_offset_property(self):
        """BUG-295: CAD.FEATURE.SET edits Offset1, Offset2, Reverse and Tolerance."""
        self.add_source(fx_plane().shape)
        r = self.thicken_offsets(["Src.Face1"], 1.0, 0.0, False, name="Thk")
        self.assertTrue(r.succeeded, r.message)

        def set_(prop, value):
            res = self.run_op("CAD.FEATURE.SET", object="Thk", property=prop, value=value)
            self.assertTrue(res.succeeded, "%s: %s" % (prop, res.message))

        set_("Offset1", Quantity(3.0, "mm"))
        self.assertAlmostEqual(self.doc.Thk.Shape.Volume, 600.0, delta=0.6)
        set_("Offset2", Quantity(1.0, "mm"))
        self.assertAlmostEqual(self.doc.Thk.Shape.Volume, 800.0, delta=0.8)
        self.assertAlmostEqual(self.doc.Thk.Shape.BoundBox.ZMin, -1.0, delta=TOL)
        set_("Reverse", True)
        self.assertAlmostEqual(self.doc.Thk.Shape.BoundBox.ZMin, -3.0, delta=TOL)
        self.assertAlmostEqual(self.doc.Thk.Shape.BoundBox.ZMax, 1.0, delta=TOL)
        set_("Tolerance", Quantity(0.1, "mm"))
        self.assertAlmostEqual(self.doc.Thk.Tolerance.Value, 0.1)
        # the same edits equal a fresh thicken with those values
        fresh = self.thicken_offsets(["Src.Face1"], 3.0, 1.0, True, name="Fresh", tolerance=Quantity(0.1, "mm"))
        self.assertTrue(fresh.succeeded, fresh.message)
        self.assertAlmostEqual(self.doc.Thk.Shape.Volume, self.doc.Fresh.Shape.Volume, delta=1e-9 * 800)
        # an edit that breaks the rule is refused and leaves the feature alone
        before = self.doc.Thk.Shape.Volume
        res = self.run_op("CAD.FEATURE.SET", object="Thk", property="Offset1", value=Quantity(-2.0, "mm"))
        self.assertFalse(res.succeeded, "offset1 + offset2 <= 0 must be refused")
        self.assertAlmostEqual(self.doc.Thk.Shape.Volume, before, delta=1e-9 * before)

    def make_legacy_feature(self, name, thickness, side, tolerance=0.01):
        """A Thicken laid out as before T2: Source, Thickness, Side, Tolerance (no Offset properties)."""
        from foamcad.cad import surface_utils as su
        obj = self.doc.addObject("Part::FeaturePython", name)
        obj.addProperty("App::PropertyLinkSubList", "Source", "Thicken", "Faces to thicken")
        obj.addProperty("App::PropertyLength", "Thickness", "Thicken", "Solid thickness")
        obj.addProperty("App::PropertyEnumeration", "Side", "Thicken", "normal, reverse or symmetric")
        obj.addProperty("App::PropertyLength", "Tolerance", "Thicken", "Largest allowed far-skin error")
        obj.Side = list(SIDES)
        obj.Source = [(self.doc.Src, ["Face1"])]
        obj.Thickness, obj.Side, obj.Tolerance = thickness, side, tolerance
        su.SurfaceThickenFeature(obj)
        self.doc.recompute()
        return obj

    def test_pre_t2_document_reopens_and_recomputes_unchanged(self):
        self.add_source(fx_cylinder(False).shape)
        expect = {}
        for side in SIDES:
            obj = self.make_legacy_feature("Legacy_" + side, 1.5, side)
            self.assertNotIn("Invalid", obj.State, obj.State)
            self.assertNotIn("Offset1", obj.PropertiesList, "fixture must be the pre-T2 layout")
            expect[obj.Name] = (side, obj.Shape.Volume, obj.Shape.CenterOfMass)
        doc = self.reopen("pre_t2")
        for name, (side, volume, centre) in expect.items():
            thk = doc.getObject(name)
            self.assertIsNotNone(thk, name)
            shape = self.recomputed(thk)
            self.assertAlmostEqual(shape.Volume, volume, delta=1e-9 * volume, msg=side)
            self.assertLess((shape.CenterOfMass - centre).Length, 1e-9, side)
            self.assertTrue(shape.isValid())
            self.assertEqual(len(shape.Solids), 1)
        # the legacy feature is still editable: Thickness and Side
        name = "Legacy_normal"
        before = doc.getObject(name).Shape.Volume
        self.fac = self.fresh_facade(doc)
        res = self.run_op("CAD.FEATURE.SET", object=name, property="Thickness", value=Quantity(3.0, "mm"))
        self.assertTrue(res.succeeded, res.message)
        self.assertGreater(doc.getObject(name).Shape.Volume, 1.9 * before)
        res = self.run_op("CAD.FEATURE.SET", object=name, property="Side", value="reverse")
        self.assertTrue(res.succeeded, res.message)
        self.assertLess(doc.getObject(name).Shape.CenterOfMass.x ** 2 + doc.getObject(name).Shape.CenterOfMass.y ** 2,
                        9.0 ** 2, "reverse puts the solid inside the cylinder (face centroid radius 9.003)")

    def fresh_facade(self, doc):
        from foamcad.agent.discovery import register_families
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Facade
        from foamcad.revision import OperationJournal, RevisionGraph
        from foamcad.semantic import RegionTable
        fac = Facade(graph=RevisionGraph(root_actor="user"), journal=OperationJournal(), regions=RegionTable(),
                     capabilities=CapabilityRegistry.from_csv(), document=doc)
        register_families(fac)
        return fac


if __name__ == "__main__":
    unittest.main()
