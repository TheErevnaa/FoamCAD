# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-10): facade-level macro record and replay."""

import json
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.agent import macro  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402


def _ok(message="done"):
    return types.SimpleNamespace(succeeded=True, needs_review=False, message=message)


def _bad(message="refused"):
    return types.SimpleNamespace(succeeded=False, needs_review=False, message=message)


class TestRecorder(unittest.TestCase):
    def test_records_only_while_started(self):
        rec = macro.MacroRecorder()
        rec.record("CAD.PAD", {"a": 1}, _ok())
        self.assertEqual(rec.steps, [])
        rec.start()
        rec.record("CAD.PAD", {"a": 1}, _ok())
        rec.stop()
        rec.record("CAD.PAD", {"a": 2}, _ok())
        self.assertEqual([s["op"] for s in rec.steps], ["CAD.PAD"])

    def test_failures_queries_and_dry_runs_are_not_recorded(self):
        rec = macro.MacroRecorder()
        rec.start()
        rec.record("CAD.PAD", {}, _bad())
        rec.record("QUERY.JOB_STATUS", {}, _ok())
        for analysis in ("CAD.MEASURE", "CAD.CURVATURE", "CAD.CURVE.ANALYZE", "CAD.SURFACE.CONTINUITY",
                         "CAD.SURFACE.DEVIATION", "CAD.COMPARE.BODIES", "CAD.ANALYZE.DRAFT"):  # BUG-5033
            rec.record(analysis, {}, _ok())
        rec.record("CAD.PAD", {}, None)
        self.assertEqual(rec.steps, [])

    def test_a_review_required_commit_is_recorded(self):
        rec = macro.MacroRecorder()
        rec.start()
        rec.record("DIRECT.SECTION_EDIT", {}, types.SimpleNamespace(succeeded=False, needs_review=True))
        self.assertEqual(len(rec.steps), 1)

    def test_params_are_copied_at_record_time(self):
        rec = macro.MacroRecorder()
        rec.start()
        params = {"faces": [1, 2]}
        rec.record("CAD.PAD", params, _ok())
        params["faces"].append(3)
        self.assertEqual(rec.steps[0]["params"]["faces"], [1, 2])


class TestFile(unittest.TestCase):
    def test_round_trip_keeps_quantities(self):
        steps = [{"op": "DIRECT.PULL.PLANAR", "params": {"distance": Quantity(5.0, "mm"), "faces": [1]}}]
        text = macro.dump(steps, "Pull five")
        data = json.loads(text)
        self.assertEqual(data["format"], macro.FORMAT)
        self.assertEqual(data["name"], "Pull five")
        back = macro.load(text)
        self.assertEqual(back[0]["op"], "DIRECT.PULL.PLANAR")
        self.assertEqual(back[0]["params"]["distance"], Quantity(5.0, "mm"))
        self.assertEqual(back[0]["params"]["faces"], [1])

    def test_load_refuses_a_foreign_or_broken_file(self):
        for text in ("not json", json.dumps({"format": "other", "steps": []}),
                     json.dumps({"format": macro.FORMAT, "steps": [{"params": {}}]}),
                     json.dumps({"format": macro.FORMAT, "steps": [{"op": "X", "params": 3}]}),
                     json.dumps({"format": macro.FORMAT})):
            with self.assertRaises(ValueError):
                macro.load(text)


class TestStockLine(unittest.TestCase):  # D-B089-1
    def test_the_stock_recorder_line_runs_the_call(self):
        line = macro.stock_line("DIRECT.PULL.PLANAR", {"target": "Plate", "face": "Face6",
                                                       "distance": Quantity(10.0, "mm")})
        first, second = line.split("\n")
        self.assertEqual(first, "import Gui.commands_macro")
        self.assertTrue(second.startswith("Gui.commands_macro.run_step("))
        text = eval(second[len("Gui.commands_macro.run_step("):-1])  # noqa: S307 - the line's own literal
        op, params = macro.step(text)
        self.assertEqual(op, "DIRECT.PULL.PLANAR")
        self.assertEqual(params["face"], "Face6")
        self.assertEqual(params["distance"], Quantity(10.0, "mm"))


class TestReplay(unittest.TestCase):
    STEPS = [{"op": "A", "params": {"x": 1}}, {"op": "B", "params": {"y": 2}}, {"op": "C", "params": {}}]

    def test_replays_every_step_in_order(self):
        seen = []

        def run(op, **params):
            seen.append((op, params))
            return _ok()

        report = macro.replay(self.STEPS, run)
        self.assertEqual(seen, [("A", {"x": 1}), ("B", {"y": 2}), ("C", {})])
        self.assertTrue(report.ok)
        self.assertEqual(report.done, 3)

    def test_stops_at_the_first_failure_and_says_where(self):
        def run(op, **params):
            return _bad("no such face") if op == "B" else _ok()

        report = macro.replay(self.STEPS, run)
        self.assertFalse(report.ok)
        self.assertEqual(report.done, 1)
        self.assertEqual(report.failed_at, 2)
        self.assertIn("step 2 (B)", report.message)
        self.assertIn("no such face", report.message)

    def test_a_missing_result_counts_as_a_failure(self):
        report = macro.replay(self.STEPS, lambda op, **p: None)
        self.assertFalse(report.ok)
        self.assertEqual(report.failed_at, 1)

    def test_replay_is_not_recorded_again(self):
        rec = macro.MacroRecorder()
        rec.start()
        with rec.paused():
            rec.record("A", {}, _ok())
        self.assertEqual(rec.steps, [])
        rec.record("A", {}, _ok())
        self.assertEqual(len(rec.steps), 1)

    def test_replaying_is_true_only_inside_paused(self):
        # BUG-1093: commands.invoke runs replay steps in-process (no worker) while this is true.
        rec = macro.MacroRecorder()
        self.assertFalse(rec.replaying)
        with rec.paused():
            self.assertTrue(rec.replaying)
        self.assertFalse(rec.replaying)


class TestOffloadedCommitsAreRecorded(unittest.TestCase):
    """BUG-1093: the worker path in Gui/commands.invoke returned before the recorder ran."""

    def _source(self, name):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "Gui", name), encoding="utf-8") as handle:
            return handle.read()

    def test_offload_finish_records_the_submitted_command(self):
        text = self._source("offload_host.py")
        self.assertIn("host().submitted[job.job_id] = command", text)
        self.assertIn("recorder().record(command.command_id, command.params, result)", text)

    def test_replay_does_not_offload(self):
        self.assertIn("and not _replaying() and not follow:", self._source("commands.py"))  # BUG-4246: follow too


if __name__ == "__main__":
    unittest.main()
