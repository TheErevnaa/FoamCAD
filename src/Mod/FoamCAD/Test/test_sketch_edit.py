# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-1 / SK-3 / SK-5 unit tests: sketch status, the chip model, op declarations, ribbon route.

Geometry is proved in Test/sketch_edit_native_check.py (real Sketcher); these
check the pure parts and that every new operation is declared everywhere an
operation must be.
"""

from pathlib import Path
from types import SimpleNamespace
import csv
import unittest

from foamcad.cad.sketch_edit import SKETCH_EDIT_HANDLERS, sketch_status
from foamcad.cad import sketch_operations as ops
from foamcad.facade import param_spec

ROOT = Path(__file__).resolve().parents[1]
NEW_OPS = ("CAD.SKETCH.TRIM", "CAD.SKETCH.EXTEND", "CAD.SKETCH.MIRROR", "CAD.SKETCH.OFFSET",
           "CAD.SKETCH.CHAMFER", "CAD.SKETCH.CORNER_TRIM", "CAD.SKETCH.CONVERT",  # +3 wave D7
           "CAD.SKETCH.CONSTRAINT.SET")


def _sketch(**kw):
    values = dict(GeometryCount=4, ConstraintCount=3, DoF=4, ConflictingConstraints=[],
                  MalformedConstraints=[], RedundantConstraints=[], PartiallyRedundantConstraints=[])
    values.update(kw)
    return SimpleNamespace(**values)


class SketchStatus(unittest.TestCase):
    def test_states(self):
        self.assertEqual(sketch_status(_sketch(GeometryCount=0, DoF=0))["state"], "empty")
        self.assertEqual(sketch_status(_sketch(DoF=4))["state"], "under")
        self.assertEqual(sketch_status(_sketch(DoF=0))["state"], "fully")
        self.assertEqual(sketch_status(_sketch(DoF=0, ConflictingConstraints=[2]))["state"], "over")
        self.assertEqual(sketch_status(_sketch(DoF=2, RedundantConstraints=[5]))["state"], "over")
        self.assertEqual(sketch_status(_sketch(DoF=2, MalformedConstraints=[1]))["state"], "over")

    def test_dof_is_reported_as_given(self):
        status = sketch_status(_sketch(DoF=7))
        self.assertEqual((status["dof"], status["geometry"], status["constraints"]), (7, 4, 3))

    def test_without_dof_falls_back_to_fully_constrained_flag(self):
        sketch = _sketch(FullyConstrained=True)
        del sketch.DoF
        self.assertEqual(sketch_status(sketch)["state"], "fully")


class ChipModel(unittest.TestCase):
    def setUp(self):
        from Gui import sketch_status_chip as chip
        self.chip = chip

    def test_text_and_colour_per_state(self):
        under = self.chip.model(sketch_status(_sketch(DoF=4)))
        self.assertEqual((under["text"], under["background"]), ("Under-defined - 4 DOF", "#2a6fdb"))
        fully = self.chip.model(sketch_status(_sketch(DoF=0)))
        self.assertEqual((fully["text"], fully["background"]), ("Fully defined - 0 DOF", "#2e8b57"))
        over = self.chip.model(sketch_status(_sketch(DoF=0, ConflictingConstraints=[11, 13])))
        self.assertEqual((over["text"], over["background"]),
                         ("Over-defined - 2 constraints in conflict", "#c0392b"))
        self.assertEqual(self.chip.model(sketch_status(_sketch(GeometryCount=0)))["state"], "empty")

    def test_over_defined_entries_remove_the_zero_based_constraint(self):
        status = sketch_status(_sketch(DoF=0, ConflictingConstraints=[11], RedundantConstraints=[11, 13]))
        view = self.chip.model(status, {11: "Distance", 13: "Distance"})
        self.assertEqual([index for _, index in view["entries"]], [10, 12])
        self.assertIn("Remove constraint 11 (Distance, conflicting)", view["entries"][0][0])

    def test_no_entries_unless_blamed(self):
        self.assertEqual(self.chip.model(sketch_status(_sketch(DoF=3)))["entries"], [])


class Declarations(unittest.TestCase):
    def test_handlers_cover_the_new_ops(self):
        self.assertEqual(set(SKETCH_EDIT_HANDLERS), set(NEW_OPS) | {"CAD.SKETCH.STATUS"})

    def test_param_spec_has_the_new_ops(self):
        for name in NEW_OPS:
            self.assertIn(name, param_spec.SPEC, name)
        required = {name: sorted(k for k, p in param_spec.SPEC[name].items() if p.required) for name in NEW_OPS}
        self.assertEqual(required["CAD.SKETCH.TRIM"], ["geometry", "point", "sketch"])
        self.assertEqual(required["CAD.SKETCH.EXTEND"], ["end", "geometry", "length", "sketch"])
        self.assertEqual(required["CAD.SKETCH.CHAMFER"], ["distance", "edges", "sketch"])

    def test_matrix_rows_exist_and_have_17_columns(self):
        rows = {r[0]: r for r in csv.reader(open(ROOT / "Resources" / "capability-assurance-matrix.csv",
                                                 encoding="utf8", newline=""))}
        for name in NEW_OPS:
            self.assertIn(name, rows, name)
            self.assertEqual(len(rows[name]), 17, name)

    def test_constraint_kinds(self):
        for kind in ("collinear", "concentric", "point_on_object", "midpoint", "symmetric", "block", "lock",
                     "tangent", "equal"):
            self.assertIn(kind, ops._GEOMETRIC, kind)

    def test_constraint_enum_in_spec_follows_the_table(self):
        enum = param_spec.SPEC["CAD.SKETCH.CONSTRAINT.ADD"]["constraint"].type
        for kind in ("symmetric", "midpoint", "point_on_object", "collinear", "concentric", "block", "lock"):
            self.assertTrue(enum.accepts(kind), kind)


class RibbonRoute(unittest.TestCase):
    def test_extrude_region_is_one_click_on_the_sketch_tab(self):
        from Gui.ribbon_spec import RIBBON_SPEC
        found = [b for tab in RIBBON_SPEC if tab.label == "Sketch" for g in tab.groups for b in g.buttons
                 if b.action == "FoamCAD_SketchExtrudeRegion"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].facade, "DIRECT.PULL.SKETCH_REGION")

    def test_constraints_reach_the_ribbon(self):
        from Gui.ribbon_spec import RIBBON_SPEC
        actions = {m.action for tab in RIBBON_SPEC if tab.label == "Sketch" for g in tab.groups for b in g.buttons
                   for m in (b, *b.menu)}
        for action in ("Sketcher_ConstrainPointOnObject", "Sketcher_ConstrainTangent",
                       "Sketcher_ConstrainEqual", "Sketcher_ConstrainSymmetric"):
            self.assertIn(action, actions, action)


if __name__ == "__main__":
    unittest.main()
