# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4492: q19 (26 cycles) and soak_lifecycle (45 rounds) measure growth inside one process and could not reach
their length under gui_evidence's 900 s cap. A check may declare a longer session, which gui_evidence and gui_slot
honour; every other check keeps the BUG-2402 bound."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE / "Distribution"))
import gui_evidence as ge  # noqa: E402
import gui_slot as g  # noqa: E402
sys.path.insert(0, str(MODULE / "Test"))
import q19_stats  # noqa: E402

Q19_DEFAULT_REPS = 60  # BUG-4456: both judged 60-cycle runs passed (LANE-Q round 3)

LONG = "# SPDX\n# gui_evidence long session: 1800 s -- why\n"


class Declaration(unittest.TestCase):
    def test_parse_and_bound(self):
        self.assertEqual(ge.declared_long_session(LONG), 1800)
        self.assertEqual(ge.declared_long_session("# gui_evidence long session: 9000 s -- x"), ge.LONG_SESSION_MAX_S)
        self.assertEqual(ge.declared_long_session("x = 1  # gui_evidence long session: 1800 s"), 0)  # whole line only
        self.assertEqual(ge.declared_long_session(None), 0)
        self.assertEqual(ge.session_cap(["plain"]), ge.MAX_TIMEOUT_S)
        self.assertEqual(ge.session_cap(["plain", LONG]), 1800)

    def test_session_timeout(self):
        self.assertEqual(ge.session_timeout(900, [LONG]), 1800)           # the default is raised to the declaration
        self.assertEqual(ge.session_timeout(900, ["plain"]), 900)
        self.assertEqual(ge.session_timeout(300, ['"""--timeout 4800"""']), 900)  # BUG-3041 budget stays capped


class Runner(unittest.TestCase):
    def run_main(self, script_text, timeout):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "x_check.py"
        path.write_text(script_text, encoding="utf-8")
        with mock.patch.object(ge.dirlock, "acquire") as acquire, \
                mock.patch.object(ge, "run_gui_session", side_effect=SystemExit(7)) as run, mock.patch("sys.stderr"):
            with self.assertRaises(SystemExit) as raised:
                ge.main(["--script", str(path), "--timeout", str(timeout), "--skip-build-check"])
        return raised.exception.code, acquire, run

    def test_declared_long_session_runs_at_its_length(self):
        code, acquire, run = self.run_main(LONG, 900)
        self.assertEqual(code, 7)
        self.assertEqual(run.call_args.kwargs["timeout"], 1800)
        self.assertGreater(acquire.call_args.kwargs["wait_s"], ge.LONG_SESSION_MAX_S)  # waiters outwait it

    def test_over_the_declaration_or_undeclared_is_refused_before_the_lock(self):
        for text, timeout in ((LONG, 2000), ("plain\n", 1200)):
            code, acquire, run = self.run_main(text, timeout)
            self.assertEqual(code, 2)
            acquire.assert_not_called()
            run.assert_not_called()

    def test_gui_slot_records_the_long_length(self):
        # a holder past timeout + grace is reaped as stale: it must carry the long length
        self.assertEqual(g.session_timeout_of(["--script", "Test/q19_workload_gui_check.py"], MODULE), 3000)
        self.assertEqual(g.session_timeout_of(["--script", "Test/test_gui_slot.py", "--timeout", "600"], MODULE), 600)


class Checks(unittest.TestCase):
    def test_q19_and_soak_declare_a_session_that_fits_their_length(self):
        # R29 part 2 (ERE-3): q19 33-41 s a cycle, needs 2 warm-up + 24; soak about 8.3 s a cycle, needs 135
        need = {"q19_workload_gui_check.py": Q19_DEFAULT_REPS * 41 + 120,  # BUG-4456: the proven 60 cycles on ERE-3
                "soak_lifecycle_gui_check.py": 135 * 8.3 * 1.3 + 120}
        for name, seconds in need.items():
            budget = ge.declared_long_session((MODULE / "Test" / name).read_text(encoding="utf-8"))
            self.assertGreaterEqual(budget, seconds, name)
            limit = q19_stats.wall_limit_s(None, str(ge.session_timeout(900, ["# gui_evidence long session: %d s"
                                                                             % budget]) * 1000 - 30000))
            self.assertGreaterEqual(limit, seconds - 120, name)  # what the check's own wall stop leaves it

    def test_full_length_is_the_default(self):
        # BUG-4492 (R30 part B): a run without Q19_GUI_REPS / SOAK_N must be the full retention length
        q19 = (MODULE / "Test" / "q19_workload_gui_check.py").read_text(encoding="utf-8")
        soak = (MODULE / "Test" / "soak_lifecycle_gui_check.py").read_text(encoding="utf-8")
        self.assertIn("os.environ.get('Q19_GUI_REPS', '%d')" % Q19_DEFAULT_REPS, q19)
        self.assertGreaterEqual(Q19_DEFAULT_REPS, 2 + q19_stats.COUNTER_PLATEAU_MIN_CYCLES)
        self.assertIn('os.environ.get("SOAK_N", "135")', soak)

    def test_soak_stops_inside_the_watchdog(self):
        source = (MODULE / "Test" / "soak_lifecycle_gui_check.py").read_text(encoding="utf-8")
        self.assertIn('wall_limit_s(None, os.environ.get("FOAMCAD_GUI_WATCHDOG_MS"))', source)
        self.assertIn("next_cycle_fits(time.perf_counter() - run_started, cycle_s, limit_s)", source)
        self.assertIn('check("all %d cycles returned" % n, len(rows) == n', source)  # a cut run still fails


if __name__ == "__main__":
    unittest.main()
