"""CAD.SURFACE.THICKEN T5: result = new / add / cut (Plan/SURFACE-THICKEN-PARITY-PLAN-20261013 T5; wave-2 CONTRACT).

Oracles are analytic and independent of the product: a 40 x 40 x 20 box (z 0..20) and a 20 x 10 plate
face thickened by known offsets, so vol(result) = vol(box) +/- (overlap-aware plate volume), within 0.1 %
(ET-03). Plus: one feature / one undo step, parametric recompute, and the refusal rules, each leaving the
document and the revision head unchanged.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_thicken_native import (FoamApp, OP, ThickenBase, native_reason)  # noqa: E402

if FoamApp is not None:
    import Part  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402

    V = FoamApp.Vector

REL = 1e-3          # ET-03: volumes within 0.1 %
BOX = 40.0 * 40.0 * 20.0
PLATE_AREA = 20.0 * 10.0


@unittest.skipIf(FoamApp is None, native_reason())
class ThickenResult(ThickenBase):
    def box(self, name="Box", l=40.0, w=40.0, h=20.0):
        obj = self.doc.addObject("Part::Box", name)
        obj.Length, obj.Width, obj.Height = l, w, h
        self.doc.recompute()
        return obj

    def plate(self, z, name="Src"):
        """A 20 x 10 plane at height z (normal +Z), well inside the box footprint."""
        return self.add_source(Part.makePlane(20, 10, V(10, 10, z), V(0, 0, 1)), name)

    def run_result(self, result, target="Box", o1=2.0, o2=0.0, **extra):
        params = {"name": "Thk", "source": ["Src.Face1"], "offset1": Quantity(o1, "mm"),
                  "offset2": Quantity(o2, "mm"), "result": result}
        if target is not None:
            params["target"] = target
        params.update(extra)
        return self.run_op(OP, **params)

    def assert_volume(self, name, expected):
        shape = self.doc.getObject(name).Shape
        self.assertTrue(shape.isValid(), name)
        self.assertEqual(len(shape.Solids), 1, name)
        self.assertLessEqual(abs(shape.Volume - expected) / expected, REL,
                             "%s volume %.6g vs %.6g" % (name, shape.Volume, expected))

    # ------------------------------------------------------------------ add
    def test_add_touching(self):
        self.box(); self.plate(20.0)
        r = self.run_result("add", o1=2.0)
        self.assertTrue(r.succeeded, r.message)
        self.assert_volume("Thk", BOX + PLATE_AREA * 2.0)

    def test_add_overlapping(self):
        """Plate spans z 19..21: 1 mm of it is inside the box (200 mm3), 1 mm sticks out."""
        self.box(); self.plate(19.0)
        r = self.run_result("add", o1=2.0)
        self.assertTrue(r.succeeded, r.message)
        self.assert_volume("Thk", BOX + PLATE_AREA * 1.0)

    def test_add_wholly_inside_is_refused(self):
        """offset2 grows against the normal: z 18..20, entirely inside the box, adds nothing."""
        self.box(); self.plate(20.0)
        self.assert_clean_refusal(lambda: self.run_result("add", o1=0.0, o2=2.0), code="INVALID_INPUT")

    # ------------------------------------------------------------------ cut
    def test_cut_pocket(self):
        """Plate spans z 17..20 (offset2 = 3): a 20 x 10 x 3 pocket in the top."""
        self.box(); self.plate(20.0)
        r = self.run_result("cut", o1=0.0, o2=3.0)
        self.assertTrue(r.succeeded, r.message)
        self.assert_volume("Thk", BOX - PLATE_AREA * 3.0)

    def test_cut_straddling_top(self):
        """Spans z 19..21: only the 1 mm inside the box is removed."""
        self.box(); self.plate(19.0)
        r = self.run_result("cut", o1=2.0)
        self.assertTrue(r.succeeded, r.message)
        self.assert_volume("Thk", BOX - PLATE_AREA * 1.0)

    def test_cut_without_overlap_is_refused(self):
        self.box(); self.plate(30.0)
        r = self.assert_clean_refusal(lambda: self.run_result("cut", o1=2.0), code="INVALID_INPUT")
        self.assertIn("overlap", r.message)

    def test_cut_touching_only_is_refused(self):
        self.box(); self.plate(20.0)
        self.assert_clean_refusal(lambda: self.run_result("cut", o1=2.0), code="INVALID_INPUT")

    def test_add_disjoint_is_refused(self):
        self.box(); self.plate(30.0)
        r = self.assert_clean_refusal(lambda: self.run_result("add", o1=2.0), code="INVALID_INPUT")
        self.assertIn("touch", r.message)

    # ------------------------------------------------------------------ feature structure
    def test_one_result_feature_one_undo_step(self):
        self.box(); self.plate(20.0)
        before = self.names()
        r = self.run_result("add", o1=2.0)
        self.assertTrue(r.succeeded, r.message)
        thk = self.doc.getObject("Thk")
        self.assertEqual(thk.TypeId, "Part::MultiFuse")
        self.assertEqual([o.Name for o in thk.Shapes], ["Box", "Thk_Thicken"])
        self.assertEqual(sorted(set(self.names()) - set(before)), ["Thk", "Thk_Thicken"])
        self.assertTrue(thk.Visibility)
        self.assertFalse(self.doc.getObject("Box").Visibility)
        self.assertFalse(self.doc.getObject("Thk_Thicken").Visibility)
        u = self.run_op("DOC.HISTORY.UNDO")
        self.assertTrue(u.succeeded, u.message)
        self.assertEqual(self.names(), before)
        self.assertTrue(self.run_op("DOC.HISTORY.REDO").succeeded)
        self.assertEqual(sorted(set(self.names()) - set(before)), ["Thk", "Thk_Thicken"])
        self.assert_volume("Thk", BOX + PLATE_AREA * 2.0)

    def test_cut_feature_is_a_part_cut(self):
        self.box(); self.plate(20.0)
        self.assertTrue(self.run_result("cut", o1=0.0, o2=3.0).succeeded)
        thk = self.doc.getObject("Thk")
        self.assertEqual((thk.TypeId, thk.Base.Name, thk.Tool.Name), ("Part::Cut", "Box", "Thk_Thicken"))

    def test_result_and_target_properties(self):
        self.box(); self.plate(20.0)
        self.assertTrue(self.run_result("cut", o1=0.0, o2=3.0).succeeded)
        thk = self.doc.getObject("Thk")
        self.assertEqual((thk.Result, thk.Target.Name), ("cut", "Box"))

    def test_taken_name_is_renamed_not_confused(self):
        """The result is the object the command created, even when FoamCAD renamed it (Thk is taken)."""
        self.box(); self.plate(20.0)
        self.box("Thk", 5.0, 5.0, 5.0)
        r = self.run_result("add", o1=2.0)
        self.assertTrue(r.succeeded, r.message)
        made = [c.identifier for c in r.created if self.doc.getObject(c.identifier).TypeId == "Part::MultiFuse"]
        self.assertEqual(len(made), 1)
        self.assertNotEqual(made[0], "Thk")
        self.assert_volume(made[0], BOX + PLATE_AREA * 2.0)

    def test_result_new_is_unchanged(self):
        self.box(); self.plate(20.0)
        r = self.run_result("new", target=None, o1=2.0)
        self.assertTrue(r.succeeded, r.message)
        self.assertEqual(self.doc.getObject("Thk").TypeId, "Part::FeaturePython")
        self.assertIsNone(self.doc.getObject("Thk_Thicken"))
        self.assertTrue(self.doc.getObject("Box").Visibility)

    # ------------------------------------------------------------------ parametric recompute
    def test_target_edit_recomputes_the_result(self):
        self.box(); self.plate(20.0)
        self.assertTrue(self.run_result("add", o1=2.0).succeeded)
        self.doc.getObject("Box").Length = 60.0
        self.doc.recompute()
        self.assert_volume("Thk", 60.0 * 40.0 * 20.0 + PLATE_AREA * 2.0)

    def test_thickness_edit_recomputes_the_result(self):
        self.box(); self.plate(20.0)
        self.assertTrue(self.run_result("add", o1=2.0).succeeded)
        self.doc.getObject("Thk_Thicken").Offset1 = 5.0
        self.doc.recompute()
        self.assert_volume("Thk", BOX + PLATE_AREA * 5.0)

    # ------------------------------------------------------------------ refusals
    def test_add_and_cut_need_a_target(self):
        self.box(); self.plate(20.0)
        for mode in ("add", "cut"):
            self.assert_clean_refusal(lambda: self.run_result(mode, target=None))

    def test_new_with_a_target_is_refused(self):
        self.box(); self.plate(20.0)
        self.assert_clean_refusal(lambda: self.run_result("new", target="Box"))

    def test_unknown_result_is_refused(self):
        self.box(); self.plate(20.0)
        self.assert_clean_refusal(lambda: self.run_result("merge"))

    def test_target_must_exist(self):
        self.box(); self.plate(20.0)
        self.assert_clean_refusal(lambda: self.run_result("add", target="Nope"))

    def test_target_must_be_a_solid(self):
        self.box(); self.plate(20.0)
        self.add_source(Part.makePlane(30, 30, V(0, 0, 20)), "Skin")
        r = self.assert_clean_refusal(lambda: self.run_result("add", target="Skin"))
        self.assertIn("solid", r.message)

    def test_target_may_not_be_a_sub_element(self):
        self.box(); self.plate(20.0)
        self.assert_clean_refusal(lambda: self.run_result("add", target="Box.Face6"))

    def test_target_is_the_sources_own_body(self):
        self.box()
        r = self.assert_clean_refusal(lambda: self.run_op(
            OP, name="Thk", source=["Box.Face6"], offset1=Quantity(2.0, "mm"), result="add", target="Box"))
        self.assertIn("belong", r.message)

    def test_source_built_from_the_target_is_refused(self):
        """A skin made from the target's own face cannot be added back (it would depend on itself)."""
        self.box()
        off = self.run_op("CAD.SURFACE.OFFSET", name="Off", source=["Box.Face6"], distance=Quantity(2.0, "mm"))
        self.assertTrue(off.succeeded, off.message)
        self.assert_clean_refusal(lambda: self.run_op(
            OP, name="Thk", source=["Off"], offset1=Quantity(1.0, "mm"), result="add", target="Box"))

    # ------------------------------------------------------------------ replace (the re-edit panel's Result / Target)
    def replace_with(self, result, target="Box", **extra):
        """Rebuild the feature `Thk` under its own name with another Result (the panel's Done on a changed Result)."""
        return self.run_result(result, target=target, o1=extra.pop("o1", 2.0), o2=extra.pop("o2", 0.0),
                               replace="Thk", **extra)

    def test_replace_add_with_cut(self):
        self.box(); self.plate(20.0)
        self.assertTrue(self.run_result("add", o1=2.0).succeeded)
        before = self.names()
        r = self.replace_with("cut", o1=0.0, o2=3.0)
        self.assertTrue(r.succeeded, r.message)
        self.assertEqual(self.names(), before)  # the same two objects, under the same names
        thk = self.doc.getObject("Thk")
        self.assertEqual((thk.TypeId, thk.Result, thk.Target.Name), ("Part::Cut", "cut", "Box"))
        self.assert_volume("Thk", BOX - PLATE_AREA * 3.0)
        self.assertTrue(thk.Visibility)
        self.assertFalse(self.doc.getObject("Box").Visibility)
        self.assertTrue(self.run_op("DOC.HISTORY.UNDO").succeeded)  # one undo step restores the add
        self.assertEqual(self.doc.getObject("Thk").TypeId, "Part::MultiFuse")
        self.assert_volume("Thk", BOX + PLATE_AREA * 2.0)

    def test_replace_add_with_new_shows_the_target_again(self):
        self.box(); self.plate(20.0)
        self.assertTrue(self.run_result("add", o1=2.0).succeeded)
        r = self.run_op(OP, name="Thk", source=["Src.Face1"], offset1=Quantity(2.0, "mm"), replace="Thk")
        self.assertTrue(r.succeeded, r.message)
        self.assertEqual(self.names(), ["Box", "Src", "Thk"])
        self.assertEqual(self.doc.getObject("Thk").TypeId, "Part::FeaturePython")
        self.assertTrue(self.doc.getObject("Box").Visibility)

    def test_replace_new_with_add(self):
        self.box(); self.plate(20.0)
        r = self.run_op(OP, name="Thk", source=["Src.Face1"], offset1=Quantity(2.0, "mm"))
        self.assertTrue(r.succeeded, r.message)
        r = self.replace_with("add")
        self.assertTrue(r.succeeded, r.message)
        self.assertEqual(self.names(), ["Box", "Src", "Thk", "Thk_Thicken"])
        self.assert_volume("Thk", BOX + PLATE_AREA * 2.0)

    def test_replace_changes_the_target(self):
        self.box(); self.box("Other", 50.0, 50.0, 20.0)
        self.plate(20.0)
        self.assertTrue(self.run_result("add", o1=2.0).succeeded)
        r = self.replace_with("add", target="Other")
        self.assertTrue(r.succeeded, r.message)
        self.assertEqual(self.doc.getObject("Thk").Target.Name, "Other")
        self.assert_volume("Thk", 50.0 * 50.0 * 20.0 + PLATE_AREA * 2.0)
        self.assertTrue(self.doc.getObject("Box").Visibility)

    def test_replace_accepts_the_tool_as_well_as_the_result(self):
        self.box(); self.plate(20.0)
        self.assertTrue(self.run_result("add", o1=2.0).succeeded)
        r = self.run_result("cut", o1=0.0, o2=3.0, replace="Thk_Thicken")
        self.assertTrue(r.succeeded, r.message)
        self.assert_volume("Thk", BOX - PLATE_AREA * 3.0)

    def test_replace_refuses_a_feature_something_is_built_on(self):
        self.box(); self.plate(20.0)
        self.assertTrue(self.run_result("add", o1=2.0).succeeded)
        mirror = self.doc.addObject("Part::Mirroring", "Mir")
        mirror.Source = self.doc.getObject("Thk")
        self.doc.recompute()
        r = self.assert_clean_refusal(lambda: self.replace_with("cut", o1=0.0, o2=3.0), code="INVALID_INPUT")
        self.assertIn("Mir", r.message)

    def test_replace_refuses_an_object_that_is_no_thicken(self):
        self.box(); self.plate(20.0)
        r = self.assert_clean_refusal(lambda: self.run_result("add", replace="Box"), code="INVALID_INPUT")
        self.assertIn("neither", r.message)


if __name__ == "__main__":
    unittest.main()
