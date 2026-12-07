# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parameter study (PM-9 / CF-9, plan Q17): PARAM.STUDY.RUN over design points.

Plain CPython on the fake document of test_param_configs. The fake pad has a shape whose volume
is 100 x Length; the fake chamfer fails (State "Invalid") when the pad is shorter than 5, which is
how a design point that cannot rebuild is produced.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.facade import LifecycleState, Quantity  # noqa: E402
from foamcad.facade.envelope import CancellationToken  # noqa: E402
from foamcad.param import configs  # noqa: E402

from test_param_configs import _Configured  # noqa: E402


class _Shape:
    def __init__(self, pad):
        self._pad = pad
        self.BoundBox = None
        self.Faces = [0] * 6
        self.Solids = [0]

    @property
    def Volume(self):
        return 100.0 * self._pad.Length

    @property
    def Area(self):
        return 10.0 * self._pad.Length

    def isNull(self):
        return False

    def isValid(self):
        return True


def _v(x):
    return getattr(x, "value", x)


def mm(v):
    return Quantity(float(v), "mm")


class _Study(_Configured):
    def setUp(self):
        super().setUp()
        self.document.pad.Shape = _Shape(self.document.pad)
        self.ok("PARAM.REGISTER", name="Width", value=mm(4.0), minimum=mm(1.0), maximum=mm(50.0))
        self.ok("PARAM.REGISTER", name="Twice", formula="2 * pad_length")

    def study(self, **params):
        return self.run_command("PARAM.STUDY.RUN", **params)

    def table(self, result):
        return self.artifact(result, "parameter_study")

    def state(self):
        reg = self.registry()
        return (self.document.pad.Length, self.chamfer.Suppressed, self.chamfer.State,
                {p.export_name: p.value for p in reg.parameters.values()}, reg.active_configuration,
                [dict(r["values"]) for r in reg.configurations])


class TestRegistration(_Study):
    def test_operation_is_bound_and_in_the_matrix(self):
        self.assertIn("PARAM.STUDY.RUN", self.bound)
        from foamcad.capability import CapabilityRegistry
        self.assertIn("PARAM.STUDY.RUN", {c.operation_id for c in CapabilityRegistry.from_csv().family("parameters")})


class TestSweep(_Study):
    def test_grid_gives_one_row_per_point_with_closed_form_outputs(self):
        before = self.state()
        result = self.study(grid={"pad_length": [mm(10), mm(20), mm(30)]})
        self.assertTrue(result.succeeded, result.message)
        rows = self.table(result)["rows"]
        self.assertEqual([r["status"] for r in rows], ["ok"] * 3)
        self.assertEqual([r["outputs"]["volume_mm3"] for r in rows], [1000.0, 2000.0, 3000.0])
        self.assertEqual([r["outputs"]["area_mm2"] for r in rows], [100.0, 200.0, 300.0])
        self.assertEqual([r["resolved"]["twice"] for r in rows], [20.0, 40.0, 60.0])
        self.assertEqual(self.state(), before)

    def test_the_run_ends_in_the_original_document_state_and_reports_no_change(self):
        result = self.study(grid={"pad_length": [mm(10), mm(20)]})
        self.assertEqual(self.document.pad.Length, 10.0)
        self.assertEqual(result.status, LifecycleState.COMMITTED)

    def test_cartesian_order_is_sorted_by_name_last_fastest(self):
        rows = self.table(self.study(grid={"width": [mm(2), mm(3)], "pad_length": [mm(10), mm(20)]}))["rows"]
        self.assertEqual([(r["point"]["pad_length"], r["point"]["width"]) for r in rows],
                         [(10.0, 2.0), (10.0, 3.0), (20.0, 2.0), (20.0, 3.0)])

    def test_range_form_includes_both_ends(self):
        rows = self.table(self.study(grid={"pad_length": {"start": mm(10), "stop": mm(30), "count": 3}}))["rows"]
        self.assertEqual([r["point"]["pad_length"] for r in rows], [10.0, 20.0, 30.0])

    def test_explicit_points_run_in_the_order_given(self):
        rows = self.table(self.study(points=[{"pad_length": mm(25)}, {"pad_length": mm(15)}]))["rows"]
        self.assertEqual([r["point"]["pad_length"] for r in rows], [25.0, 15.0])

    def test_units_are_converted_per_value(self):
        rows = self.table(self.study(grid={"pad_length": [Quantity(1.0, "in")]}))["rows"]
        self.assertAlmostEqual(rows[0]["point"]["pad_length"], 25.4)
        self.assertAlmostEqual(rows[0]["outputs"]["volume_mm3"], 2540.0)

    def test_same_inputs_give_the_same_table(self):
        grid = {"pad_length": [mm(8), mm(3), mm(12)]}
        first, second = self.table(self.study(grid=grid)), self.table(self.study(grid=grid))
        self.assertEqual(first["rows"], second["rows"])
        self.assertEqual(first["digest"], second["digest"])

    def test_mass_needs_a_density_and_is_volume_times_it(self):
        refused = self.study(grid={"pad_length": [mm(10)]}, measures=["mass"])
        self.assertFalse(refused.succeeded)
        self.assertIn("density", refused.message)
        rows = self.table(self.study(grid={"pad_length": [mm(10)]}, measures=["volume", "mass"],
                                     density_g_per_mm3=0.0078))["rows"]
        self.assertAlmostEqual(rows[0]["outputs"]["mass_g"], 1000.0 * 0.0078)


class TestUnmeasurable(unittest.TestCase):
    def test_bug2297_a_consumed_body_names_what_consumed_it(self):
        from foamcad.param import study as study_module

        class Obj:
            def __init__(self, name, in_list=()):
                self.Name, self.InList = name, list(in_list)

        domain = Obj("FluidDomain")
        body = Obj("Body", [domain])
        doc = type("D", (), {"getObject": staticmethod({"Body": body}.get)})()
        ctx = type("C", (), {"document": doc})()
        text = study_module._unmeasurable(ctx, ["Body"], {"FluidDomain": {}})
        self.assertIn("FluidDomain", text)
        self.assertIn("consumed", text)
        self.assertIn("Body", text)


class TestIsolation(_Study):
    def _patched(self, refuse):
        """study._regenerate_point that fails (RuntimeError) whenever refuse(point, calls so far) says so."""
        from foamcad.param import study as study_module
        real, calls = study_module._regenerate_point, []

        def fake(ctx, point, *a, **kw):
            calls.append(dict(point))
            if refuse(point, calls):
                raise RuntimeError("the sketch solver cannot reach 4.1 for constraint 'xr' even in 16 steps")
            return real(ctx, point, *a, **kw)

        study_module._regenerate_point = fake
        self.addCleanup(setattr, study_module, "_regenerate_point", real)
        return calls

    def test_bug2294_an_unexpected_solver_error_fails_that_point_only(self):
        self._patched(lambda point, calls: _v(point.get("pad_length")) == 20.0 and len(calls) < 4)
        result = self.study(grid={"pad_length": [mm(10), mm(20), mm(30)]})
        self.assertTrue(result.succeeded, result.message)
        rows = self.table(result)["rows"]
        self.assertEqual([r["status"] for r in rows], ["ok", "failed", "ok"])
        self.assertIn("cannot reach", rows[1]["reason"])
        self.assertEqual(rows[2]["outputs"]["volume_mm3"], 3000.0)

    def test_bug2294_a_way_back_that_fails_keeps_the_point_and_the_table(self):
        # the first direct jump back to the starting value is refused; the halfway route works
        original = self.document.pad.Length

        def refuse(point, calls):
            return _v(point.get("pad_length")) == original and len(calls) in (2, 4)

        self._patched(refuse)
        result = self.study(grid={"pad_length": [mm(3), mm(12)]})
        self.assertTrue(result.succeeded, result.message)
        rows = self.table(result)["rows"]
        self.assertEqual([r["status"] for r in rows], ["failed", "ok"])
        self.assertEqual(self.document.pad.Length, original)

    def test_bug2294_a_way_back_that_never_works_is_reported_not_fatal(self):
        original = self.document.pad.Length
        self._patched(lambda point, calls: _v(point.get("pad_length")) != 12.0 and len(calls) > 1)
        result = self.study(grid={"pad_length": [mm(12), mm(14)]})
        self.assertTrue(result.succeeded, result.message)
        table = self.table(result)
        self.assertEqual(len(table["rows"]), 2)
        self.assertEqual(table["rows"][0]["status"], "ok")
        self.assertTrue(table["restore_failed"])
        self.assertTrue(any("could not be returned" in w for w in result.warnings))

    def test_an_out_of_range_point_is_failed_and_located_and_later_points_run(self):
        before = self.state()
        rows = self.table(self.study(grid={"pad_length": [mm(10), mm(0.5), mm(20)]}))["rows"]
        self.assertEqual([r["status"] for r in rows], ["ok", "failed", "ok"])
        self.assertIn("'Pad length'", rows[1]["reason"])
        self.assertIn("minimum", rows[1]["reason"])
        self.assertEqual(rows[1]["outputs"], {})
        self.assertEqual(rows[2]["outputs"]["volume_mm3"], 2000.0)
        self.assertEqual(self.state(), before)

    def test_a_point_that_does_not_rebuild_names_the_feature_and_is_isolated(self):
        before = self.state()
        rows = self.table(self.study(grid={"pad_length": [mm(10), mm(3), mm(12)]}))["rows"]
        self.assertEqual([r["status"] for r in rows], ["ok", "failed", "ok"])
        self.assertIn("Chamfer", rows[1]["reason"])
        self.assertEqual(rows[2]["outputs"]["volume_mm3"], 1200.0)
        self.assertEqual(self.chamfer.State, [])
        self.assertEqual(self.state(), before)

    def test_a_wrong_dimension_value_fails_that_point_only(self):
        rows = self.table(self.study(grid={"pad_length": [Quantity(30.0, "deg"), mm(10)]}))["rows"]
        self.assertEqual([r["status"] for r in rows], ["failed", "ok"])
        self.assertTrue(rows[0]["reason"])

    def test_the_failures_do_not_leak_into_the_summary_of_the_good_points(self):
        result = self.study(grid={"pad_length": [mm(3), mm(10)]})
        summary = self.table(result)["summary"]
        self.assertEqual((summary["points"], summary["ok"], summary["failed"]), (2, 1, 1))
        self.assertTrue(any("failed" in w for w in result.warnings))

    def test_a_driven_parameter_cannot_be_swept_and_nothing_runs(self):
        before = self.state()
        result = self.study(grid={"twice": [mm(1)]})
        self.assertFalse(result.succeeded)
        self.assertIn("driven by a formula", result.message)
        self.assertEqual(self.state(), before)

    def test_an_unknown_parameter_is_refused_naming_it(self):
        result = self.study(grid={"nope": [mm(1)]})
        self.assertFalse(result.succeeded)
        self.assertIn("'nope'", result.message)


class TestConfigurations(_Study):
    def setUp(self):
        super().setUp()
        self.populate()  # M6 (10 mm, active), M8 (20 mm, chamfer suppressed), M10 (30 mm)

    def test_each_point_runs_in_each_configuration_without_contamination(self):
        frozen = [(r["name"], dict(r["values"]), list(r["suppressed"]), dict(r["properties"]))
                  for r in self.registry().configurations]
        before = self.state()
        result = self.study(grid={"width": [mm(2), mm(6)]}, configurations=["M6", "M8", "M10"])
        rows = self.table(result)["rows"]
        self.assertEqual([(r["configuration"], r["point"]["width"]) for r in rows],
                         [(c, w) for c in ("M6", "M8", "M10") for w in (2.0, 6.0)])
        self.assertEqual([r["outputs"]["volume_mm3"] for r in rows],
                         [1000.0, 1000.0, 2000.0, 2000.0, 3000.0, 3000.0])
        after = [(r["name"], dict(r["values"]), list(r["suppressed"]), dict(r["properties"]))
                 for r in self.registry().configurations]
        self.assertEqual(after, frozen)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.registry().active_configuration, "M6")
        self.assertFalse(self.chamfer.Suppressed)

    def test_a_failing_configuration_point_is_isolated_from_the_others(self):
        self.ok("PARAM.CONFIG.ADD", name="Short", values={"pad_length": mm(3)})
        rows = self.table(self.study(grid={"width": [mm(2)]}, configurations=["M6", "Short", "M10"]))["rows"]
        self.assertEqual([r["status"] for r in rows], ["ok", "failed", "ok"])
        self.assertIn("Chamfer", rows[1]["reason"])
        self.assertEqual(rows[2]["outputs"]["volume_mm3"], 3000.0)

    def test_an_unknown_configuration_is_refused(self):
        result = self.study(grid={"width": [mm(2)]}, configurations=["M99"])
        self.assertFalse(result.succeeded)
        self.assertIn("M99", result.message)


class TestCancellation(_Study):
    def test_cancelling_stops_the_run_marks_the_rest_and_restores(self):
        token = CancellationToken()
        calls = []
        original = self.document.recompute

        def recompute():
            original()
            calls.append(1)
            if len(calls) == 2:
                token.cancel()

        self.document.recompute = recompute
        before = self.state()
        self._keys += 1
        from foamcad.facade import Actor, Command, Source
        head = self.graph.head
        result = self.facade.execute(Command("PARAM.STUDY.RUN", Actor.USER, Source.GUI, self.graph.head,
                                             f"pm-{self._keys}",
                                             {"grid": {"pad_length": [mm(10), mm(20), mm(30), mm(40)]}},
                                             cancellation_token=token))
        # Cooperative cancel (15.2): the run stops at the next point, the Facade reports CANCELLED,
        # commits nothing, and the model is as it was.
        self.assertIs(result.status, LifecycleState.CANCELLED)
        self.assertLess(len(calls), 6)  # stopped early, not after all four points and the restores
        self.assertEqual(self.graph.head, head)
        self.assertEqual(self.state(), before)


class TestEntryRefusals(_Study):
    def test_nothing_to_run_and_both_forms_are_refused(self):
        for params in ({}, {"grid": {}}, {"grid": {"pad_length": []}},
                       {"grid": {"pad_length": [mm(1)]}, "points": [{"pad_length": mm(1)}]}):
            self.assertFalse(self.study(**params).succeeded, params)

    def test_too_many_points_are_refused_before_anything_runs(self):
        before = self.state()
        result = self.study(grid={"pad_length": [mm(10 + i) for i in range(6)]}, max_points=5)
        self.assertFalse(result.succeeded)
        self.assertIn("max_points", result.message)
        self.assertEqual(self.state(), before)

    def test_a_bad_range_spec_is_refused(self):
        self.assertFalse(self.study(grid={"pad_length": {"start": mm(1), "stop": mm(2), "count": 0}}).succeeded)
        self.assertFalse(self.study(grid={"pad_length": {"start": mm(1), "stop": Quantity(2.0, "in"),
                                                          "count": 3}}).succeeded)


class TestExport(_Study):
    def test_csv_and_json_carry_the_failed_rows_too(self):
        folder = tempfile.mkdtemp(prefix="foamcad_study_")
        grid = {"pad_length": [mm(10), mm(0.5), mm(20)]}
        csv_path, json_path = os.path.join(folder, "t.csv"), os.path.join(folder, "t.json")
        self.assertTrue(self.study(grid=grid, export_path=csv_path).succeeded)
        self.assertTrue(self.study(grid=grid, export_path=json_path).succeeded)
        rows = list(csv.DictReader(io.StringIO(Path(csv_path).read_text(encoding="utf-8"))))
        self.assertEqual([r["status"] for r in rows], ["ok", "failed", "ok"])
        self.assertEqual(rows[2]["volume_mm3"], "2000.0")
        self.assertIn("minimum", rows[1]["reason"])
        data = json.loads(Path(json_path).read_text(encoding="utf-8"))
        self.assertEqual(data["summary"]["failed"], 1)

    def test_a_bad_extension_is_refused_before_running(self):
        result = self.study(grid={"pad_length": [mm(10)]}, export_path="C:/table.xlsx")
        self.assertFalse(result.succeeded)
        self.assertIn(".csv", result.message)

    def test_to_csv_is_pure(self):
        from foamcad.param import study
        rows = [{"index": 1, "configuration": "", "status": "ok", "reason": "", "point": {"a": 1.5},
                 "resolved": {}, "outputs": {"volume_mm3": 2.0}}]
        self.assertEqual(study.to_csv(rows).splitlines(), ["index,configuration,status,reason,a,volume_mm3",
                                                          "1,,ok,,1.5,2.0"])


class TestNoCrossStateWithConfigEdits(_Study):
    def test_a_study_does_not_write_into_the_active_configuration(self):
        self.populate()
        self.study(grid={"pad_length": [mm(12), mm(14)]})
        self.assertEqual(self.value("M6"), 10.0)


if __name__ == "__main__":
    unittest.main()
