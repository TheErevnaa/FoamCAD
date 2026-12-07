# SPDX-License-Identifier: LGPL-2.1-or-later
"""Distribution/hang_cycles.py: chunking, classification (a lock timeout is never a pass) and the summary."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Distribution"))
import hang_cycles as hc  # noqa: E402


def _kw(**over):
    base = dict(returncode=0, console="", session=None, record=None, expected=100, native_files=[], log_silent_s=None)
    base.update(over)
    return base


class HangCycles(unittest.TestCase):
    def test_chunks_split_each_model(self):
        chunks = hc.make_chunks(hc.parse_plan("small=2500,boxes400=1000"), 1000)
        self.assertEqual([(c["id"], c["cycles"]) for c in chunks],
                         [("small-000", 1000), ("small-001", 1000), ("small-002", 500), ("boxes400-000", 1000)])
        with self.assertRaises(ValueError):
            hc.parse_plan("nope=5")

    def test_lock_timeout_and_refusal_are_not_run(self):
        status, _ = hc.classify(**_kw(returncode=2, console="ERROR: GUI.lock held by x"))
        self.assertEqual(status, "not_run")
        status, _ = hc.classify(**_kw(returncode=1))
        self.assertEqual(status, "not_run")

    def test_pass_needs_all_cycles(self):
        ok = {"run": {"ok": True, "timed_out": False}}
        self.assertEqual(hc.classify(**_kw(session=ok, record={"completed": 100}))[0], "passed")
        self.assertEqual(hc.classify(**_kw(session=ok, record={"completed": 99}))[0], "failed")

    def test_timeout_is_hung_only_with_evidence(self):
        timed = {"run": {"ok": False, "timed_out": True}}
        self.assertEqual(hc.classify(**_kw(session=timed, record={"completed": 7}))[0], "not_run")
        self.assertEqual(hc.classify(**_kw(session=timed, native_files=["x.native.txt"]))[0], "hung")
        self.assertEqual(hc.classify(**_kw(session=timed, log_silent_s=120))[0], "hung")

    def test_summary_counts(self):
        chunks = hc.make_chunks([("small", 200)], 100)
        chunks[0].update(status="passed", completed=100, elapsed_s=100.0)
        chunks[1].update(status="not_run")
        out = hc.summarize({"plan": [], "chunk_size": 100, "chunks": chunks})
        self.assertEqual(out["gate"], "incomplete")
        self.assertEqual(out["models"]["small"]["completed"], 100)
        self.assertEqual(out["models"]["small"]["seconds_per_cycle"], 1.0)


if __name__ == "__main__":
    unittest.main()
