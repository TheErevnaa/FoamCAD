# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1592: the q19 workload budget scales with Q19_REPS x fixtures instead of a fixed 720 s cap."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Distribution"))
with mock.patch.dict(os.environ):  # BUG-2452: run_checks sets FOAMCAD_VERIFY_INCREMENTAL as it imports
    import run_checks  # noqa: E402


class CheckBudget(unittest.TestCase):
    def test_default_q19_budget_holds_a_loaded_machine(self):
        # BUG-2465: after-run 2 timed out at 720 s with every step of every repetition 2.5-3x its quiet time
        # (open 4 s vs 1.5, reopen 12 vs 4.2; 14 repetitions in 427 s): the default run (24 airliner repetitions)
        # gets the same per-repetition estimate as an explicit Q19_REPS run.
        budget = run_checks.check_budget("q19_workload_check.py", {})
        self.assertGreaterEqual(budget, 60 + 24 * 31)
        self.assertEqual(budget, run_checks.check_budget("q19_workload_check.py", {"Q19_REPS": "26"}))

    def test_default_q19_run_can_meet_the_plateau_rule(self):
        # PERF r5: 24 repetitions left 22 measured cycles, and "22 cycles cannot show a plateau (needs >= 24)".
        import re
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from q19_stats import PLATEAU_MIN_LATE_POINTS
        source = (Path(__file__).resolve().parent / "q19_workload_check.py").read_text(encoding="utf-8")
        default = re.search(r"^DEFAULT_REPS = 2 \+ 3 \* PLATEAU_MIN_LATE_POINTS$", source, re.M)
        self.assertIsNotNone(default)
        self.assertIn('os.environ.get("Q19_REPS", str(DEFAULT_REPS))', source)
        self.assertEqual(run_checks.check_budget("q19_workload_check.py", {}),
                         run_checks.check_budget("q19_workload_check.py",
                                                 {"Q19_REPS": str(2 + 3 * PLATEAU_MIN_LATE_POINTS)}))

    def test_heavy_campaign_budget_scales_with_reps_and_fixtures(self):
        env = {"Q19_FIXTURES": "porsche", "Q19_REPS": "32"}
        self.assertGreaterEqual(run_checks.check_budget("q19_workload_check.py", env), 32 * 120)
        two = dict(env, Q19_FIXTURES="porsche,airliner")
        self.assertGreater(run_checks.check_budget("q19_workload_check.py", two),
                           run_checks.check_budget("q19_workload_check.py", env))

    def test_other_checks_use_the_static_table(self):
        self.assertEqual(run_checks.check_budget("shell_benchmark_native_check.py", {}), 3600)  # BUG-4305
        self.assertEqual(run_checks.check_budget("nothing_check.py", {}), 0)

    def test_bad_reps_fall_back(self):
        self.assertEqual(run_checks.check_budget("q19_workload_check.py", {"Q19_REPS": "x"}),
                         run_checks.check_budget("q19_workload_check.py", {}))


class GuiOnlyByDocstring(unittest.TestCase):
    """BUG-2468: a check whose own docstring says it runs under gui_evidence.py is skipped by design headless."""

    TEST = Path(__file__).resolve().parent

    def test_live_checks_named_by_their_run_line_are_skipped(self):
        for name in ("gui_block_by_tool_check.py", "hidden_bbox_deferred_check.py"):
            self.assertTrue(run_checks.gui_only_reason(name, self.TEST / name), name)

    def test_headless_checks_that_only_mention_the_gui_runner_still_run(self):
        for name in ("prime_preview_check.py", "fc1_distribution_check.py", "cr02_save_recovery_check.py",
                     "display_caps_native_check.py"):
            self.assertIsNone(run_checks.gui_only_reason(name, self.TEST / name), name)

    def test_the_name_alone_still_works(self):
        self.assertTrue(run_checks.gui_only_reason("x_gui_check.py"))
        self.assertIsNone(run_checks.gui_only_reason("x_check.py"))


class OutputVariableInjection(unittest.TestCase):
    """BUG-2514: run_check sets every FOAMCAD_*_OUT name a check mentions to its output FOLDER. A headless check
    that opens such a variable as a file (fuse_name_determinism_check used one as its child-process switch) then
    opens the folder and dies with "[Errno 13] Permission denied: '...\\\\output'" before its first line."""

    TEST = Path(__file__).resolve().parent

    def test_no_headless_check_opens_an_injected_variable_as_a_file(self):
        import re
        offenders = []
        for script in sorted(self.TEST.glob("*_check.py")):
            if run_checks.gui_only_reason(script.name, script):
                continue
            source = script.read_text(encoding="utf-8", errors="replace")
            for name in set(run_checks._OUTPUT_VARIABLE.findall(source)):
                aliases = [re.escape('"%s"' % name), re.escape("'%s'" % name)]
                aliases += [re.escape(m) for m in re.findall(r"^(\w+)\s*=\s*[\"']%s[\"']" % name, source, re.M)]
                if re.search(r"open\(\s*os\.environ\[\s*(?:%s)\s*\]" % "|".join(aliases), source):
                    offenders.append("%s: %s" % (script.name, name))
        self.assertEqual(offenders, [])


class PausedInstallerRoundTrip(unittest.TestCase):
    """BUG-3316: q22's install/upgrade round trip ran past 600 s while installer round trips are owner-paused;
    run_checks pauses that part with a reported reason and the check keeps its package checks."""

    TEST = Path(__file__).resolve().parent

    def test_q22_round_trip_is_paused_by_default_with_a_reason(self):
        var, reason = run_checks.paused_part("q22_install_check.py", {})
        self.assertEqual(var, "FOAMCAD_INSTALLERS_PAUSED")
        self.assertIn("paused by the owner", reason)
        self.assertIn("FOAMCAD_INSTALLERS_PAUSED=0", reason)
        self.assertEqual(run_checks.paused_part("q22_install_check.py", {"FOAMCAD_INSTALLERS_PAUSED": "1"})[0], var)

    def test_each_paused_check_reads_the_variable_run_checks_names(self):
        """BUG-4370: shell_benchmark_load_native_check's first opt-in (f66fbeb0e3, FOAMCAD_ALLOW_SYNTHETIC_LOAD) was
        replaced by the pause variable run_checks reports (12eae68f13); one name, read by the check itself."""
        for name, (var, reason) in run_checks.PAUSED_PARTS.items():
            source = self.TEST.joinpath(name).read_text(encoding="utf-8")
            self.assertIn('os.environ.get("%s"' % var, source, name)
            self.assertIn("%s=0" % var, reason, name)
        self.assertNotIn("FOAMCAD_ALLOW_SYNTHETIC_LOAD",
                         self.TEST.joinpath("shell_benchmark_load_native_check.py").read_text(encoding="utf-8"))

    def test_the_caller_can_run_the_round_trip(self):
        self.assertIsNone(run_checks.paused_part("q22_install_check.py", {"FOAMCAD_INSTALLERS_PAUSED": "0"}))
        self.assertIsNone(run_checks.paused_part("other_check.py", {}))

    def test_a_paused_part_refuses_the_release_baseline(self):
        prov = {"source_revision": "abc", "dirty": False}
        args = mock.Mock(filter=None, no_units=False, no_native=False, exclude=None)
        results = [{"check": "q22_install_check.py", "paused_part": "x"}, {"check": "a_check.py", "paused_part": ""}]
        self.assertEqual(run_checks.baseline_refusals(prov, prov, args, "identical to src", results),
                         ["partial run (paused part: q22_install_check.py)"])
        self.assertEqual(run_checks.baseline_refusals(prov, prov, args, "identical to src", results[1:]), [])

    def test_the_check_skips_only_the_round_trip(self):
        source = (self.TEST / "q22_install_check.py").read_text(encoding="utf-8")
        main = source[source.index("def main()"):source.index("def round_trip(")]
        self.assertIn('os.environ.get("FOAMCAD_INSTALLERS_PAUSED", "").strip() == "1"', main)
        self.assertIn("round_trip(probe)", main)
        self.assertIn("installer_script_checks()", main)
        # the package checks (steps 1-2) stay in main, ahead of the switch
        self.assertLess(main.index("bundle manifest verifies"), main.index("FOAMCAD_INSTALLERS_PAUSED"))
        self.assertLess(main.index("fresh profile created only under FOAMCAD_USER_HOME"),
                        main.index("FOAMCAD_INSTALLERS_PAUSED"))


if __name__ == "__main__":
    unittest.main()
