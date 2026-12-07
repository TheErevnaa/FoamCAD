# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unit tests for Distribution/critical_campaign.py: the parts that need no GUI (PLAN-015 N9-02)."""

import importlib.util
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "Distribution" / "critical_campaign.py"
_spec = importlib.util.spec_from_file_location("critical_campaign_under_test", _PATH)
cc = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = cc  # test-hygiene-ok: registers the real module it has just loaded from its file under a private name, as an import would
_spec.loader.exec_module(cc)


def _end(index, outcome="pass", committed=True, model_changing=True, checks=1, cls="PULL_FACE", task="T01"):
    return {"ev": "end", "index": index, "class": cls, "task": task, "model_changing": model_changing,
            "committed": committed, "outcome": outcome, "route": {"commit": "done"}, "ms": {"commit": 10.0 + index},
            "checks": [{"name": "c%d" % i, "ok": outcome != "fail", "detail": ""} for i in range(checks)], "error": ""}


class PlanTests(unittest.TestCase):
    def test_plan_is_a_pure_function_of_seed_and_index(self):
        a = [cc.plan_action(7, i) for i in range(50)]
        b = [cc.plan_action(7, i) for i in range(50)]
        self.assertEqual(a, b)
        self.assertNotEqual(a, [cc.plan_action(8, i) for i in range(50)])

    def test_any_index_is_reachable_without_the_prefix(self):
        self.assertEqual(cc.plan_action(3, 40), [cc.plan_action(3, i) for i in range(41)][40])

    def test_every_class_appears_and_is_known(self):
        seen = {cc.plan_action(11, i)["class"] for i in range(3000)}
        self.assertEqual(seen, set(cc.ACTION_CLASSES))

    def test_only_restricts_classes(self):
        self.assertEqual({cc.plan_action(1, i, {"MOVE_FACE"})["class"] for i in range(30)}, {"MOVE_FACE"})

    def test_model_changing_dominates(self):
        n = 2000
        share = sum(cc.plan_action(5, i)["model_changing"] for i in range(n)) / n
        self.assertGreater(share, 0.8)

    def test_route_mix_covers_every_commit_and_undo_route(self):
        plans = [cc.plan_action(9, i) for i in range(1500)]
        self.assertEqual({p["commit_route"] for p in plans}, {r for r, _ in cc.COMMIT_ROUTES})
        self.assertEqual({p["undo_route"] for p in plans}, {r for r, _ in cc.UNDO_ROUTES})
        self.assertEqual({p["settle"] for p in plans}, {True, False})


class TaskSetTests(unittest.TestCase):
    def test_twelve_frozen_tasks(self):
        self.assertEqual(sorted(cc.TASKS), ["T%02d" % i for i in range(1, 13)])

    def test_checkbox_is_clicked_on_its_indicator(self):
        # BUG-1552: the old click was rect().center(), x = 150 on a 300 px checkbox (empty space).
        self.assertEqual(cc.checkbox_click_point(300, 22), (10, 11))
        self.assertEqual(cc.checkbox_click_point(12, 20), (6, 10))

    def test_every_task_is_driven_or_explained(self):
        driven = {task for task, _, _, _ in cc.ACTION_CLASSES.values()}
        self.assertEqual(driven & set(cc.UNDRIVEN_TASKS), set())
        self.assertEqual(driven | set(cc.UNDRIVEN_TASKS), set(cc.TASKS))
        for task, reason in cc.UNDRIVEN_TASKS.items():
            self.assertGreater(len(reason), 30, task)

    def test_every_class_belongs_to_a_task(self):
        for name, (task, weight, _, _) in cc.ACTION_CLASSES.items():
            self.assertIn(task, cc.TASKS, name)
            self.assertGreater(weight, 0)


class OracleTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"size": (20, 30, 40), "pos": (100, 0, 0)}

    def test_pull_outward_and_cut(self):
        vol, bbox = cc.pull_box(self.spec, 2, 1, 5)
        self.assertAlmostEqual(vol, 20 * 30 * 45)
        self.assertEqual(bbox, (100, 0, 0, 120, 30, 45))
        vol, bbox = cc.pull_box(self.spec, 0, -1, -4)
        self.assertAlmostEqual(vol, 16 * 30 * 40)
        self.assertEqual(bbox[0], 104)

    def test_fillet_chamfer_hole_arithmetic(self):
        self.assertAlmostEqual(cc.fillet_volume_delta(10, 2), -(1 - math.pi / 4) * 40)
        self.assertAlmostEqual(cc.chamfer_volume_delta(10, 2), -20)
        self.assertAlmostEqual(cc.hole_volume_delta(4, 10), -math.pi * 40)

    def test_match_is_a_multiset_comparison(self):
        a = cc.solid_entry(10, (0, 0, 0, 1, 1, 10))
        b = cc.solid_entry(20, (5, 0, 0, 6, 1, 20))
        self.assertTrue(cc.match_solids([a, b], [b, a])[0])
        self.assertFalse(cc.match_solids([a], [a, b])[0])
        self.assertFalse(cc.match_solids([a, b, a], [a, b])[0])

    def test_wrong_target_and_collateral_are_caught(self):
        a = cc.solid_entry(10, (0, 0, 0, 1, 1, 10))
        b = cc.solid_entry(20, (5, 0, 0, 6, 1, 20))
        moved_wrong = cc.solid_entry(25, (5, 0, 0, 6, 1, 25))
        ok, extra, missing = cc.match_solids([a, moved_wrong], [cc.solid_entry(15, (0, 0, 0, 1, 1, 15)), b])
        self.assertFalse(ok)
        self.assertEqual(len(extra), 2)
        self.assertEqual(len(missing), 2)

    def test_tolerances_apply(self):
        a = cc.solid_entry(1000, (0, 0, 0, 1, 1, 1))
        self.assertTrue(cc.entries_match(cc.solid_entry(1000.005, (0, 0, 0, 1, 1, 1)), a))
        self.assertFalse(cc.entries_match(cc.solid_entry(1001, (0, 0, 0, 1, 1, 1)), a))
        self.assertFalse(cc.entries_match(cc.solid_entry(1000, (0, 0, 0, 1, 1, 1.01)), a))

    def test_replace_target(self):
        got = cc.replace_target([1, 2, 3], 1, [9])
        self.assertEqual(got, [1, 3, 9])


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "journal.jsonl"

    def tearDown(self):
        self.dir.cleanup()

    def test_resume_starts_after_the_last_index(self):
        cc.journal_append(self.path, {"ev": "start", "index": 0})
        cc.journal_append(self.path, _end(0))
        cc.journal_append(self.path, {"ev": "start", "index": 1})
        self.assertEqual(cc.next_index(cc.journal_read(self.path)), 2)

    def test_dangling_start_becomes_a_crash_never_a_pass(self):
        cc.journal_append(self.path, {"ev": "start", "index": 0, "class": "PULL_FACE", "task": "T01", "model_changing": True})
        self.assertEqual(cc.settle_dangling(self.path, "died"), [0])
        ends = [e for e in cc.journal_read(self.path) if e["ev"] == "end"]
        self.assertEqual(ends[0]["outcome"], "crash")
        self.assertEqual(cc.settle_dangling(self.path, "died"), [])
        self.assertEqual(cc.completed_model_changing(cc.journal_read(self.path)), 0)

    def test_corrupt_trailing_line_does_not_hide_the_rest(self):
        cc.journal_append(self.path, _end(0))
        with open(self.path, "a", encoding="utf-8") as h:
            h.write('{"ev": "end", "ind')
        events = cc.journal_read(self.path)
        self.assertEqual(events[-1]["ev"], "corrupt")
        self.assertEqual(cc.completed_model_changing(events), 1)

    def test_only_committed_model_changing_actions_count_as_completed(self):
        events = [_end(0), _end(1, outcome="invalid", committed=False), _end(2, committed=False),
                  _end(3, model_changing=False), _end(4, outcome="fail")]
        self.assertEqual(cc.completed_model_changing(events), 2)


class RecordTests(unittest.TestCase):
    CONFIG = {"seed": 1, "actions": 3}

    def test_empty_run_is_not_green(self):
        rec = cc.build_record([], self.CONFIG, {}, True)
        self.assertEqual(rec["verdict"], "not-green")
        self.assertTrue(any("0/0" in r for r in rec["verdict_reasons"]))

    def test_green_needs_target_reached_and_no_failures(self):
        rec = cc.build_record([_end(i) for i in range(3)], self.CONFIG, {}, True)
        self.assertEqual(rec["verdict"], "green")
        self.assertEqual(rec["totals"]["pass"], 3)
        self.assertEqual(rec["assertions"], 3)

    def test_below_one_thousand_never_meets_the_minimum(self):
        rec = cc.build_record([_end(i) for i in range(3)], self.CONFIG, {}, True)
        self.assertFalse(rec["meets_minimum"])
        big = cc.build_record([_end(i) for i in range(1000)], {"actions": 1000}, {}, True)
        self.assertTrue(big["meets_minimum"])

    def test_invalid_is_counted_apart_and_capped(self):
        events = [_end(0), _end(1, outcome="invalid", committed=False, checks=0)] + [_end(i) for i in range(2, 4)]
        rec = cc.build_record(events, self.CONFIG, {}, True)
        self.assertEqual(rec["totals"]["invalid"], 1)
        self.assertEqual(rec["totals"]["pass"], 3)
        self.assertEqual(len(rec["invalid"]), 1)
        mostly = [_end(0)] + [_end(i, outcome="invalid", committed=False, checks=0) for i in range(1, 6)]
        rec = cc.build_record(mostly, {"actions": 1}, {}, True)
        self.assertEqual(rec["verdict"], "not-green")

    def test_invalid_after_a_failed_check_counts_as_fail(self):
        # BUG-1494: campaign 1000 #528 -- undo failed its checks, then redo raised Invalid; that is a fail.
        bad = _end(2, outcome="invalid")
        bad["checks"] = [{"name": "undo restores the previous solids", "ok": False, "detail": ""}]
        rec = cc.build_record([_end(0), _end(1), bad], {"actions": 3, "max_invalid_fraction": 0.25}, {}, True)
        self.assertEqual(rec["totals"]["fail"], 1)
        self.assertEqual(rec["totals"]["invalid"], 0)
        self.assertEqual(rec["verdict"], "not-green")

    def test_failure_crash_and_partial_runs_are_not_green(self):
        for bad in (_end(2, outcome="fail"), _end(2, outcome="crash", committed=False), _end(2, outcome="timeout", committed=False)):
            rec = cc.build_record([_end(0), _end(1), bad, _end(3)], self.CONFIG, {}, True)
            self.assertEqual(rec["verdict"], "not-green", bad["outcome"])
        rec = cc.build_record([_end(i) for i in range(3)], self.CONFIG, {}, False)
        self.assertEqual(rec["verdict"], "not-green")

    def test_record_is_json_with_the_required_sections(self):
        rec = cc.build_record([_end(i) for i in range(3)], self.CONFIG, {"cpu": "x"}, True)
        json.dumps(rec)
        for key in ("config", "environment", "input_route", "totals", "routes", "performance_ms", "tolerances",
                    "by_class", "by_task", "failures", "harness_version"):
            self.assertIn(key, rec)
        self.assertEqual(rec["performance_ms"]["commit"]["n"], 3)

    def test_write_record_is_atomic_and_readable(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            cc.journal_append(out / "journal.jsonl", _end(0))
            cc.write_record(out, {"actions": 1}, {}, True)
            self.assertEqual(json.loads((out / "record.json").read_text())["totals"]["pass"], 1)
            self.assertFalse((out / "record.json.tmp").exists())

    def test_config_from_env(self):
        cfg = cc.config_from_env({"FOAMCAD_CAMPAIGN_ACTIONS": "12", "FOAMCAD_CAMPAIGN_SEED": "5",
                                  "FOAMCAD_CAMPAIGN_OUT": "x", "FOAMCAD_CAMPAIGN_ONLY": "A,B"})
        self.assertEqual((cfg["actions"], cfg["seed"], cfg["out"], cfg["only"]), (12, 5, "x", ["A", "B"]))


class ModuleSafetyTests(unittest.TestCase):
    def test_import_outside_the_gui_does_not_start_a_run(self):
        self.assertTrue(hasattr(cc, "main"))

    def test_plan_cli_prints_actions(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cc.main(["--plan", "3", "--seed", "4"]), 0)
        self.assertEqual(len(buf.getvalue().strip().splitlines()), 3)


if __name__ == "__main__":
    unittest.main()
