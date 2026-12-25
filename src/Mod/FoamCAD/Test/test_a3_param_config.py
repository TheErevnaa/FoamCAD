# SPDX-License-Identifier: LGPL-2.1-or-later
"""A3 (parity completion, wave A): parameter, history and configuration defects.

BUG-601 constraint dimension checking, BUG-602 legacy scalar-with-length-formula
migration and a changeable dimension, BUG-603 PARAM.SET rebuild option.
Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.facade import LifecycleState, Quantity  # noqa: E402
from foamcad.param import ParameterError, ParameterRegistry  # noqa: E402
from foamcad.param.registry import Parameter, new_parameter_id  # noqa: E402
from foamcad.semantic import NameTriple  # noqa: E402
from test_param import _Param  # noqa: E402


def _p(name, **kw):
    kw.setdefault("value", 1.0)
    kw.setdefault("default", 1.0)
    return Parameter(param_id=new_parameter_id(), names=NameTriple.from_display(name), **kw)


class TestConstraintDimensions(unittest.TestCase):
    """BUG-601: a constraint is dimension-checked like a formula."""

    def test_length_compared_with_a_bare_number_reads_it_in_mm(self):
        # BUG-600 (wave E): a bare literal next to a length is millimetres, as in SolidWorks equations
        reg = ParameterRegistry()
        reg.add(_p("Radius", value=80.0, dimension="length", unit="mm", constraints=("radius < 50",)))
        self.assertEqual(len(reg.violations()), 1)

    def test_length_compared_with_a_scalar_parameter_is_refused(self):
        reg = ParameterRegistry()
        reg.add(_p("Radius", value=10.0, dimension="length", unit="mm"))
        reg.add(_p("Ratio", value=2.0))
        with self.assertRaises(ParameterError) as caught:
            reg.add(_p("Limit", value=1.0, dimension="length", unit="mm",
                       constraints=("radius < ratio",)))
        self.assertIn("length", str(caught.exception))
        self.assertNotIn("limit", [p.export_name for p in reg.parameters.values()])

    def test_length_compared_with_an_angle_is_refused(self):
        reg = ParameterRegistry()
        reg.add(_p("Radius", value=10.0, dimension="length", unit="mm"))
        with self.assertRaises(ParameterError):
            reg.add(_p("Tilt", value=1.0, dimension="angle", unit="deg",
                       constraints=("radius < 30 deg",)))

    def test_a_unit_literal_constraint_is_accepted_and_checked(self):
        reg = ParameterRegistry()
        reg.add(_p("Radius", value=80.0, dimension="length", unit="mm",
                   constraints=("radius < 50 mm",)))
        self.assertEqual(len(reg.violations()), 1)

    def test_sin_of_an_angle_takes_degrees(self):
        reg = ParameterRegistry()
        reg.add(_p("Tilt", value=45.0, dimension="angle", unit="deg",
                   constraints=("sin(tilt) < 0.5",)))
        self.assertEqual(len(reg.violations()), 1)
        reg.parameters[next(iter(reg.parameters))].value = 20.0
        self.assertEqual(reg.violations(), [])

    def test_a_scalar_constraint_still_works(self):
        reg = ParameterRegistry()
        reg.add(_p("Inner", value=10.0))
        reg.add(_p("Outer", value=5.0, constraints=("outer > inner",)))
        self.assertEqual(len(reg.violations()), 1)

    def test_a_constraint_that_is_not_a_condition_is_refused(self):
        reg = ParameterRegistry()
        reg.add(_p("Radius", value=10.0, dimension="length", unit="mm"))
        with self.assertRaises(ParameterError):
            reg.add(_p("Odd", value=1.0, constraints=("radius * 2",)))


class TestLegacyScalarMigration(_Param):
    """BUG-602: an older scalar parameter holding a length formula is migrated."""

    def _legacy_payload(self):
        reg = ParameterRegistry()
        reg.add(_p("Radius", value=10.0, dimension="length", unit="mm"))
        data = reg.to_dict()
        old = _p("Diameter", value=20.0, dimension="scalar", formula="2 * radius")
        data["parameters"].append(old.to_dict())
        return data

    def test_loading_an_older_document_migrates_the_dimension(self):
        reg = ParameterRegistry.from_dict(self._legacy_payload())
        diameter = reg.find_by_export_name("diameter")
        self.assertEqual(diameter.dimension, "length")
        self.assertEqual(diameter.unit, "mm")
        reg.validate()  # no longer refused
        self.assertEqual(reg.evaluate()["diameter"], 20.0)
        self.assertEqual([m for m in reg.migrated], ["diameter"])

    def test_a_correct_dimension_is_left_alone(self):
        reg = ParameterRegistry()
        reg.add(_p("Radius", value=10.0, dimension="length", unit="mm"))
        reg.add(_p("Diameter", value=20.0, dimension="length", unit="mm", formula="2 * radius"))
        again = ParameterRegistry.from_dict(reg.to_dict())
        self.assertEqual(again.migrated, [])

    def test_replace_can_change_the_dimension(self):
        self.run_command("PARAM.REGISTER", name="Radius", value=Quantity(10.0, "mm"))
        self.run_command("PARAM.REGISTER", name="Ratio", value=Quantity(2.0, "ratio"))
        result = self.run_command("PARAM.REPLACE", parameter="ratio", dimension="length",
                                  formula="2 * radius")
        self.assertTrue(result.succeeded, result.message)
        ratio = self.registry().find_by_export_name("ratio")
        self.assertEqual((ratio.dimension, ratio.unit, ratio.value), ("length", "mm", 20.0))

    def test_replace_dimension_that_contradicts_the_formula_is_refused(self):
        self.run_command("PARAM.REGISTER", name="Radius", value=Quantity(10.0, "mm"))
        self.run_command("PARAM.REGISTER", name="Dia", formula="2 * radius")
        result = self.run_command("PARAM.REPLACE", parameter="dia", dimension="angle")
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertEqual(self.registry().find_by_export_name("dia").dimension, "length")


class TestBareNumberInAFormula(_Param):
    """BUG-600 (wave E): `radius + 10` registers through the Facade; 10 is read in mm."""

    def test_a_bare_literal_beside_a_length_is_millimetres(self):
        self.run_command("PARAM.REGISTER", name="Radius", value=Quantity(10.0, "mm"))
        result = self.run_command("PARAM.REGISTER", name="Gap", formula="radius + 10")
        self.assertTrue(result.succeeded, result.message)
        gap = self.registry().find_by_export_name("gap")
        self.assertEqual((gap.dimension, gap.unit, gap.value), ("length", "mm", 20.0))

    def test_a_scalar_parameter_beside_a_length_is_still_refused(self):
        self.run_command("PARAM.REGISTER", name="Radius", value=Quantity(10.0, "mm"))
        self.run_command("PARAM.REGISTER", name="Ratio", value=Quantity(2.0, "ratio"))
        result = self.run_command("PARAM.REGISTER", name="Bad", formula="radius + ratio")
        self.assertFalse(result.succeeded)
        self.assertIsNone(self.registry().find_by_export_name("bad"))


class TestSetRebuildOption(_Param):
    """BUG-603: PARAM.SET can rebuild the model in the same step."""

    def setUp(self):
        super().setUp()
        self.run_command("PARAM.REGISTER", name="Radius", value=Quantity(10.0, "mm"),
                         maximum=Quantity(50.0, "mm"))
        self.run_command("PARAM.BIND.PROPERTY", parameter="radius", object="Pad",
                         property="Length")

    def test_set_without_rebuild_leaves_the_model(self):
        self.run_command("PARAM.SET", parameter="radius", value=Quantity(20.0, "mm"))
        self.assertEqual(self.document.pad.Length, 10.0)

    def test_set_with_rebuild_writes_through_and_recomputes(self):
        before = self.document.recomputes
        result = self.run_command("PARAM.SET", parameter="radius",
                                  value=Quantity(20.0, "mm"), rebuild=True)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.document.pad.Length, 20.0)
        self.assertGreater(self.document.recomputes, before)
        self.assertEqual(self.registry().find_by_export_name("radius").value, 20.0)

    def test_rebuild_option_is_declared_in_the_spec(self):
        from foamcad.facade.param_spec import SPEC  # noqa: PLC0415
        self.assertIn("rebuild", SPEC["PARAM.SET"])


class TestDocumentPropertyEditsMarkChanged(unittest.TestCase):
    """BUG-364: a document-level property edit (e.g. its Label) is an unsaved change."""

    def setUp(self):
        import types  # noqa: PLC0415

        from Gui.history_observer import HistoryObserver  # noqa: PLC0415
        self.document = types.SimpleNamespace(Name="d", Restoring=False)
        self.observer = HistoryObserver(lambda _d: None, lambda _d: None)
        self.observer.state = lambda doc: self.observer.states.setdefault(
            "d", {"document": doc, "dirty": False, "depth": 0, "label": "", "loading": False,
                  "changed": False, "baseline": None, "source_path": ""})
        self.observer.state(self.document)

    def test_a_label_edit_marks_the_document_changed_without_a_snapshot(self):
        self.assertFalse(self.observer.unsaved_changes(self.document))
        self.observer.slotChangedDocument(self.document, "Label")
        self.assertTrue(self.observer.unsaved_changes(self.document))
        self.assertFalse(self.observer.states["d"]["dirty"])

    def test_system_properties_written_by_a_save_do_not_count(self):
        for prop in ("FileName", "LastModifiedDate", "Uid", "TransientDir"):
            self.observer.slotChangedDocument(self.document, prop)
        self.assertFalse(self.observer.unsaved_changes(self.document))

    def test_a_restore_is_not_an_edit(self):
        self.document.Restoring = True
        self.observer.slotChangedDocument(self.document, "Label")
        self.assertFalse(self.observer.unsaved_changes(self.document))


def _doc_with_configs(path, objects, registry_dict):
    """A synthetic .FCStd whose Document.xml carries FoamCADMetadata like a saved FoamCAD document."""
    import json  # noqa: PLC0415
    import zipfile  # noqa: PLC0415
    from xml.sax.saxutils import quoteattr  # noqa: PLC0415

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = json.dumps({"schema_version": 1, "regions": [], "memberships": [],
                       "parameters": registry_dict}, sort_keys=True)
    body = "".join('<Object name="%s"><Properties Count="1"><Property name="Label" '
                   'type="App::PropertyString"><String value="%s"/></Property></Properties></Object>'
                   % (n, n) for n in objects)
    xml = ('<?xml version="1.0" encoding="utf-8" standalone="no" ?><Document SchemaVersion="4">'
           '<Properties Count="1"><Property name="FoamCADMetadata" type="App::PropertyString">'
           '<String value=%s/></Property></Properties>'
           '<Objects Count="%d"></Objects><ObjectData Count="%d">%s</ObjectData></Document>'
           % (quoteattr(meta), len(objects), len(objects), body))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Document.xml", xml)
    return path


class TestPackAndGoConfigurations(unittest.TestCase):
    """BUG-720: Pack-and-Go packs and verifies part configurations."""

    def setUp(self):
        import shutil  # noqa: PLC0415
        import tempfile  # noqa: PLC0415

        self.tmp = Path(tempfile.mkdtemp(prefix="foamcad_a3_pack_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _registry(self, configs):
        reg = ParameterRegistry()
        reg.add(_p("Width", value=10.0, dimension="length", unit="mm", maximum=100.0))
        data = reg.to_dict()
        data["configurations"] = configs
        data["active_configuration"] = configs[0]["name"] if configs else ""
        return data

    def test_the_manifest_lists_each_documents_configurations(self):
        from foamcad.cad import pack_and_go as pg  # noqa: PLC0415

        top = _doc_with_configs(self.tmp / "src" / "Top.FCStd", ["Pad", "Chamfer"], self._registry([
            {"name": "Small", "values": {"width": 5.0}, "suppressed": [], "properties": {}},
            {"name": "Large", "values": {"width": 50.0}, "suppressed": ["Chamfer"], "properties": {}}]))
        result = pg.pack(top, self.tmp / "out")
        entry = result["files"][0]
        self.assertEqual([c["name"] for c in entry["configurations"]["configurations"]], ["Small", "Large"])
        self.assertEqual(entry["configurations"]["problems"], [])
        self.assertTrue(entry["configurations_verified"])
        self.assertEqual(result["summary"]["configurations"], 2)
        self.assertEqual(result["summary"]["configuration_problems"], 0)
        packed = pg.scan_configurations(self.tmp / "out" / "Top.FCStd")
        self.assertEqual([c["name"] for c in packed["configurations"]], ["Small", "Large"])

    def test_a_configuration_that_cannot_hold_is_reported_not_silently_packed(self):
        from foamcad.cad import pack_and_go as pg  # noqa: PLC0415

        top = _doc_with_configs(self.tmp / "src" / "Top.FCStd", ["Pad"], self._registry([
            {"name": "Bad", "values": {"width": 500.0, "ghost": 1.0}, "suppressed": ["Gone"],
             "properties": {}}]))
        result = pg.pack(top, self.tmp / "out", dry_run=True)
        problems = result["files"][0]["configurations"]["problems"]
        text = " | ".join(problems)
        self.assertIn("ghost", text)
        self.assertIn("Gone", text)
        self.assertIn("maximum", text)
        self.assertEqual(result["summary"]["configuration_problems"], len(problems))
        self.assertTrue(any("Bad" in w for w in result["warnings"]))

    def test_a_document_without_configurations_is_unchanged(self):
        from foamcad.cad import pack_and_go as pg  # noqa: PLC0415
        from test_pack_and_go import make_fcstd  # noqa: PLC0415

        top = make_fcstd(self.tmp / "src" / "Plain.FCStd", {"Box": []})
        result = pg.pack(top, self.tmp / "out")
        self.assertEqual(result["files"][0]["configurations"]["configurations"], [])
        self.assertEqual(result["summary"]["configurations"], 0)


class TestStudyPartialTable(unittest.TestCase):
    """BUG-770: cancelling a study keeps the rows already run."""

    def test_a_cancelled_run_leaves_its_partial_table_to_collect(self):
        from foamcad.facade import Actor, Command, Source  # noqa: PLC0415
        from foamcad.facade.envelope import CancellationToken  # noqa: PLC0415
        from foamcad.param import study  # noqa: PLC0415
        from test_param_study import _Study  # noqa: PLC0415

        class Case(_Study):
            def runTest(self):
                pass

        case = Case()
        case.setUp()
        token = CancellationToken()
        calls = []
        original = case.document.recompute

        def recompute():
            original()
            calls.append(1)
            if len(calls) == 2:
                token.cancel()

        case.document.recompute = recompute
        study.take_partial()  # nothing left over from another run
        case._keys += 1
        result = case.facade.execute(Command(
            "PARAM.STUDY.RUN", Actor.USER, Source.GUI, case.graph.head, "a3-%d" % case._keys,
            {"grid": {"pad_length": [Quantity(10, "mm"), Quantity(20, "mm"), Quantity(30, "mm"),
                                     Quantity(40, "mm")]}}, cancellation_token=token))
        self.assertIs(result.status, LifecycleState.CANCELLED)
        partial = study.take_partial()
        self.assertIsNotNone(partial)
        statuses = [r["status"] for r in partial["rows"]]
        self.assertIn("ok", statuses)
        self.assertIn("cancelled", statuses)
        self.assertTrue(partial["partial"])
        self.assertIsNone(study.take_partial())  # collected once


class TestSolverMeanings(unittest.TestCase):
    """BUG-641: only the codes the native solver can return are described; BUG-5031 added -7 (a joint does not hold)."""

    def test_only_the_codes_the_native_solver_returns(self):
        from foamcad.cad.assembly_operations import SOLVER_MEANINGS, solver_meaning  # noqa: PLC0415
        self.assertEqual(sorted(SOLVER_MEANINGS), [-7, -6, -1])
        self.assertEqual(solver_meaning(0), "success")
        self.assertIn("ground", solver_meaning(-6))
        self.assertIn("does not hold", solver_meaning(-7))
        self.assertIn("-3", solver_meaning(-3))  # an unknown code is quoted, not invented

    def test_error_code_points_at_the_listed_joints(self):
        from foamcad.cad.assembly_operations import solver_meaning  # noqa: PLC0415
        self.assertIn("over-constrained", solver_meaning(-1))


class TestInsertDialogHelpers(unittest.TestCase):
    """PM-1: the Insert Feature dialog's parameter line and operation list (pure helpers in Gui.tree_state)."""

    def test_parameter_line_keeps_lists_whole_and_reads_units(self):
        from Gui import tree_state  # noqa: PLC0415
        from foamcad.facade import Quantity  # noqa: PLC0415
        found = tree_state.parse_insert_params("edges=[5, 6], distance=1 mm, name=Chamfer, both=true")
        self.assertEqual(found["edges"], [5, 6])
        self.assertEqual(found["distance"], Quantity(1.0, "mm"))
        self.assertEqual(found["name"], "Chamfer")
        self.assertIs(found["both"], True)

    def test_a_piece_without_equals_is_named(self):
        from Gui import tree_state  # noqa: PLC0415
        with self.assertRaises(ValueError) as caught:
            tree_state.parse_insert_params("edges=[1], oops")
        self.assertIn("oops", str(caught.exception))
        self.assertEqual(tree_state.parse_insert_params(""), {})

    def test_only_based_modelling_operations_are_insertable(self):
        from Gui import tree_state  # noqa: PLC0415
        declared = {"CAD.CHAMFER": {"base"}, "CAD.PAD": {"profile"}, "CAD.HISTORY.INSERT": {"base"},
                    "CAD.BATCH": {"base"}, "CAD.HOLE": {"base"}, "CAD.FILLET": {"base"}}
        found = tree_state.insertable_operations(declared, {"CAD.CHAMFER", "CAD.HISTORY.INSERT", "CAD.BATCH",
                                                            "CAD.PAD", "CAD.HOLE"},
                                                 {"CAD.CHAMFER", "CAD.HOLE", "CAD.PAD", "CAD.FILLET"})
        self.assertEqual(found, ["CAD.CHAMFER", "CAD.HOLE"])

    def test_failure_choices_match_the_facade(self):
        from Gui import tree_state  # noqa: PLC0415
        from foamcad.cad import history  # noqa: PLC0415
        self.assertEqual([v for v, _ in tree_state.ON_FAILURE_CHOICES], list(history.FAILURE_MODES))
        self.assertEqual(tree_state.EXTRA_ACTIONS, ("rollback_before", "insert"))
        self.assertIn("insert", tree_state.ACTION_TEXT)


class TestEquationsGrid(unittest.TestCase):
    """PM-4: Name / Formula / Evaluates to, completion words, dependents and the link shortcut (pure model)."""

    ROWS = [
        {"display_name": "Width", "export_name": "width", "value": 40.0, "dimension": "length", "formula": ""},
        {"display_name": "Height", "export_name": "height", "value": 20.0, "dimension": "length",
         "formula": "width / 2"},
        {"display_name": "Angle", "export_name": "ang", "value": 30.0, "dimension": "angle", "formula": ""},
    ]

    def test_rows_show_the_result_and_what_reads_each_parameter(self):
        from foamcad.param import equations  # noqa: PLC0415
        rows = {r["export_name"]: r for r in equations.equation_rows(self.ROWS)}
        self.assertEqual(rows["height"]["evaluates_to"], "20 mm")
        self.assertTrue(rows["height"]["driven"])
        self.assertEqual(rows["width"]["dependents"], ["height"])
        self.assertEqual(rows["ang"]["evaluates_to"], "30 deg")

    def test_preview_evaluates_before_commit_and_refuses_with_the_reason(self):
        from foamcad.param import equations  # noqa: PLC0415
        self.assertEqual(equations.preview(self.ROWS, "height", "width * 2"), ("80 mm", ""))
        shown, problem = equations.preview(self.ROWS, "height", "ang")
        self.assertEqual(shown, "")
        self.assertIn("angle", problem)
        self.assertIn("cycle", equations.preview(self.ROWS, "height", "height + 1 mm")[1])
        self.assertIn("undefined", equations.preview(self.ROWS, "height", "nope + 1 mm")[1])
        self.assertEqual(equations.preview(self.ROWS, "", "hypot(width, height)")[0], "44.7213595 mm")

    def test_link_value_needs_the_same_dimension(self):
        from foamcad.param import equations  # noqa: PLC0415
        self.assertEqual(equations.link_formula(self.ROWS, "height", "width"), "width")
        with self.assertRaises(ValueError) as caught:
            equations.link_formula(self.ROWS, "height", "ang")
        self.assertIn("angle", str(caught.exception))

    def test_new_equation_takes_the_formulas_dimension(self):
        from foamcad.param import equations  # noqa: PLC0415
        area = equations.new_equation(self.ROWS, "Area", "width * height")
        self.assertEqual((area["dimension"], area["value"]), ("area", 800.0))
        self.assertEqual(equations.new_equation(self.ROWS, "Ratio", "width / height")["dimension"], "scalar")
        with self.assertRaises(ValueError):
            equations.new_equation(self.ROWS, "Bad", "width + ang")
        with self.assertRaises(ValueError):
            equations.new_equation(self.ROWS, "", "width")

    def test_completions_offer_names_functions_and_units(self):
        from foamcad.param import equations  # noqa: PLC0415
        words = equations.completions(self.ROWS)
        for word in ("width", "hypot", "clamp", "sqrt", "pi", "mm"):
            self.assertIn(word, words)


class TestRicherFunctions(unittest.TestCase):
    """PM-4: the added functions keep the dimension rules."""

    def test_functions_and_dimensions(self):
        from foamcad.param.formula import FormulaError, evaluate_typed  # noqa: PLC0415
        self.assertEqual(evaluate_typed("hypot(3 mm, 4 mm)", {}), (5.0, (1, 0)))
        self.assertEqual(evaluate_typed("clamp(12 mm, 0 mm, 10 mm)", {}), (10.0, (1, 0)))
        self.assertEqual(evaluate_typed("log10(1000)", {}), (3.0, (0, 0)))
        self.assertEqual(evaluate_typed("sign(-3 mm)", {})[0], -1)
        self.assertEqual(evaluate_typed("trunc(2.7 mm)", {}), (2, (1, 0)))
        self.assertEqual(evaluate_typed("hypot(3 mm, 4)", {}), (5.0, (1, 0)))  # BUG-600: 4 read as mm
        with self.assertRaises(FormulaError):
            evaluate_typed("hypot(3 mm, 4 deg)", {})
        with self.assertRaises(FormulaError):
            evaluate_typed("clamp(1 mm, 2 mm)", {})


if __name__ == "__main__":
    unittest.main()
