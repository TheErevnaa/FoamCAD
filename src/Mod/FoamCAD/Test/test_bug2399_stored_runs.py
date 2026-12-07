# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2399: a recipe stores a bounded, compact run history in the workflow property."""
import unittest

from foamcad.agent.job import MAX_STORED_RUNS, JobResult, StepOutcome, append_run, stored_run


def result(n):
    step = StepOutcome(0, "CAD.PRIMITIVE.CREATE", "COMMITTED", True, revision="rev_%d" % n, message="made",
                       impacts=[{"region": "r", "kind": "kept"}],
                       artifacts=[{"kind": "report", "path": "", "payload": {"big": "x" * 2000}}],
                       findings=[{"code": "F", "detail": "y" * 500}], history=["h"] * 50,
                       journal_entry="j%d" % n)
    return JobResult(steps=[step], started_head="rev_%d" % (n - 1), final_head="rev_%d" % n).to_dict()


class StoredRuns(unittest.TestCase):
    def test_a_stored_run_keeps_the_summary_and_outcomes_and_drops_the_evidence(self):
        full = result(1)
        run = stored_run(full)
        for key in ("ok", "atomic", "rolled_back", "cancelled", "started_head", "final_head", "committed",
                    "failed", "bundle"):
            self.assertEqual(run[key], full[key], key)
        step = run["steps"][0]
        for key in ("index", "command_id", "status", "committed", "revision", "message", "error_code",
                    "warnings", "created", "modified", "deleted", "journal_entry"):
            self.assertEqual(step[key], full["steps"][0][key], key)
        for key in ("impacts", "artifacts", "findings", "recovery", "history"):
            self.assertNotIn(key, step)
        self.assertIn("artifacts", full["steps"][0], "the caller's result is untouched")
        self.assertLess(len(repr(run)), len(repr(full)) / 4)

    def test_runs_are_bounded_newest_last(self):
        recipe = {"steps": []}
        for n in range(1, MAX_STORED_RUNS + 6):
            append_run(recipe, result(n))
        self.assertEqual(len(recipe["runs"]), MAX_STORED_RUNS)
        self.assertEqual(recipe["runs"][-1]["final_head"], "rev_%d" % (MAX_STORED_RUNS + 5))
        self.assertEqual(recipe["runs"][0]["final_head"], "rev_6")

    def test_a_recipe_without_runs_gets_one(self):
        recipe = append_run({}, result(1))
        self.assertEqual(len(recipe["runs"]), 1)
        self.assertEqual(recipe["runs"][0]["committed"], 1)


if __name__ == "__main__":
    unittest.main()
