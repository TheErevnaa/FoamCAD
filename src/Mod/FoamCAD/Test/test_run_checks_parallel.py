"""PARCHK (owner 2026-11-26): run_checks --jobs N runs independent checks in a pool of isolated workers.

A full serial run took 5+ hours. The pool must keep the STAGED chain in order, put timed / heavy checks in a
serial tail, give every worker its own temp dir, FoamCAD profile and LOCALAPPDATA, hold new checks back while
commit is short, and still write one evidence file in declared order. Checks are stubbed here.
"""

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("run_checks_parallel", MODULE / "Distribution" / "run_checks.py")
run_checks = importlib.util.module_from_spec(_SPEC)
with patch.dict(os.environ):  # BUG-2452: run_checks sets FOAMCAD_VERIFY_INCREMENTAL as it imports
    _SPEC.loader.exec_module(run_checks)

GiB = 2 ** 30


def paths(*names):
    return [Path("Test") / n for n in names]


class PartitionTests(unittest.TestCase):
    def test_staged_chain_is_one_unit_first_and_in_declared_order(self):
        scripts = paths("a_check.py", "mcp_plan_check.py", "mcp_manipulation_check.py", "human_edit_plan_check.py")
        units, tail = run_checks.partition(scripts, {})
        self.assertEqual([s.name for s in units[0]],
                         ["mcp_plan_check.py", "mcp_manipulation_check.py", "human_edit_plan_check.py"])
        self.assertEqual([[s.name for s in u] for u in units[1:]], [["a_check.py"]])
        self.assertEqual(tail, [])

    def test_timed_heavy_and_memory_heavy_checks_go_to_the_serial_tail(self):
        scripts = paths("a_check.py", "q19_workload_check.py", "pull_fixture_set_check.py",
                        "changeset_fuzz_check.py", "match_native_check.py", "big_check.py")
        history = {"big_check.py": {"peak_memory_mb": 5000}}
        units, tail = run_checks.partition(scripts, history)
        self.assertEqual([s.name for s in tail], ["q19_workload_check.py", "pull_fixture_set_check.py",
                                                  "match_native_check.py", "big_check.py"])
        # a 600 s change-set budget holds 2x its measured time: it shares the pool
        self.assertIn(["changeset_fuzz_check.py"], [[s.name for s in u] for u in units])
        self.assertIn("VERIFY_OFF", run_checks.serial_tail_reason("q19_workload_check.py"))
        self.assertIn("CHECK_TIMEOUT", run_checks.serial_tail_reason("pull_fixture_set_check.py"))
        self.assertIn("memory-heavy", run_checks.serial_tail_reason("big_check.py", history))
        self.assertEqual(run_checks.serial_tail_reason("a_check.py", history), "")

    def test_every_listed_tail_entry_names_a_real_check(self):
        for name in run_checks.SERIAL_TAIL:
            self.assertTrue((MODULE / "Test" / name).is_file(), name)

    def test_pool_order_is_longest_recorded_first_with_ties_in_declared_order(self):
        scripts = paths("a_check.py", "b_check.py", "c_check.py", "d_check.py")
        history = {"c_check.py": {"elapsed_s": 90}, "b_check.py": {"elapsed_s": 10}}
        units, _ = run_checks.partition(scripts, history)
        self.assertEqual([u[0].name for u in units], ["c_check.py", "b_check.py", "a_check.py", "d_check.py"])


class AdmissionTests(unittest.TestCase):
    def test_admission(self):
        admit = run_checks.admit
        self.assertEqual(admit(None, 0, GiB, 8 * GiB, True), "start")  # unmeasurable: no gate
        self.assertEqual(admit(1 * GiB, 0, GiB, 0, True), "start")  # floor off
        self.assertEqual(admit(9 * GiB, 0, 4 * GiB, 8 * GiB, False), "start")  # alone: the serial rule
        self.assertEqual(admit(7 * GiB, 0, GiB, 8 * GiB, False), "abort")
        self.assertEqual(admit(20 * GiB, 8 * GiB, 2 * GiB, 8 * GiB, True), "start")
        self.assertEqual(admit(20 * GiB, 10 * GiB, 3 * GiB, 8 * GiB, True), "wait")

    def test_need_uses_the_recorded_peak_with_margin_default_and_cap(self):
        history = {"a.py": {"peak_memory_mb": 2000}, "b.py": {"peak_memory_mb": 100}}
        self.assertEqual(run_checks.need_mb(["b.py"], history), run_checks.DEFAULT_NEED_MB)
        self.assertEqual(run_checks.need_mb(["a.py", "b.py"], history), 2000 * run_checks.NEED_MARGIN)
        self.assertEqual(run_checks.need_mb(["a.py"], history, cap_mb=1500), 1500)
        self.assertEqual(run_checks.need_mb(["unknown.py"], {}), run_checks.DEFAULT_NEED_MB)


class IsolationTests(unittest.TestCase):
    def test_each_worker_gets_its_own_temp_profile_and_localappdata(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as profile:
            Path(profile, "user.cfg").write_text("<cfg/>", encoding="utf-8")
            base = {"PATH": "x", "TEMP": "shared"}
            one = run_checks.worker_env(base, Path(root), 1, Path(profile))
            two = run_checks.worker_env(base, Path(root), 2, Path(profile))
            self.assertEqual(base, {"PATH": "x", "TEMP": "shared"})  # not mutated
            for key in ("TEMP", "TMP", "TMPDIR", "FOAMCAD_USER_HOME", "LOCALAPPDATA"):
                self.assertNotEqual(one[key], two[key], key)
                self.assertTrue(Path(one[key]).is_dir(), key)
                self.assertTrue(Path(one[key]).is_relative_to(root), key)
            self.assertEqual(one["PATH"], "x")
            self.assertEqual((one["FOAMCAD_CHECK_WORKER"], two["FOAMCAD_CHECK_WORKER"]), ("1", "2"))
            self.assertEqual(Path(one["FOAMCAD_USER_HOME"], "user.cfg").read_text(encoding="utf-8"), "<cfg/>")
            # a later check on the same worker keeps what the worker's profile now holds
            Path(one["FOAMCAD_USER_HOME"], "user.cfg").write_text("<changed/>", encoding="utf-8")
            again = run_checks.worker_env(base, Path(root), 1, Path(profile))
            self.assertEqual(Path(again["FOAMCAD_USER_HOME"], "user.cfg").read_text(encoding="utf-8"), "<changed/>")

    def test_workers_seed_from_the_versioned_profile_not_appdata(self):
        """BUG-4060: a worker's profile starts from Distribution/gui_profile whatever %APPDATA% holds."""
        versioned = MODULE / "Distribution" / "gui_profile"
        with tempfile.TemporaryDirectory() as appdata, tempfile.TemporaryDirectory() as root:
            Path(appdata, "FoamCAD", "v1-0").mkdir(parents=True)
            Path(appdata, "FoamCAD", "v1-0", "user.cfg").write_text("<live/>", encoding="utf-8")
            with patch.dict(os.environ, {"APPDATA": appdata, "FOAMCAD_PROFILE_SOURCE": appdata}):
                source = run_checks.profile_source()
            self.assertEqual(source.resolve(), versioned.resolve())
            env = run_checks.worker_env({}, Path(root), 1, source)
            for name in ("user.cfg", "system.cfg"):
                self.assertEqual(Path(env["FOAMCAD_USER_HOME"], name).read_bytes(), (versioned / name).read_bytes())

    def test_evidence_records_the_seed(self):
        versioned = MODULE / "Distribution" / "gui_profile"
        pooled = run_checks.profile_seed(2, versioned)
        self.assertEqual((pooled["isolated"], pooled["source"]), (True, str(versioned)))
        self.assertEqual(pooled["digest"], run_checks.seed_digest(versioned))
        self.assertEqual(len(pooled["digest"]), 16)
        self.assertEqual(pooled["seeded"], ["user.cfg", "system.cfg"])
        self.assertFalse(run_checks.profile_seed(1, versioned)["isolated"])
        source = (MODULE / "Distribution" / "run_checks.py").read_text(encoding="utf-8")
        self.assertIn('"profile_seed": profile_seed(args.jobs, profile_source())', source)
        self.assertNotIn('"APPDATA"', source.split("def profile_source", 1)[1].split("def worker_env", 1)[0])


class PoolTests(unittest.TestCase):
    def run_pool(self, units, jobs, work, free=lambda: None, need=lambda u: GiB, floor=0):
        finished = []
        main = threading.get_ident()

        def on_done(index, worker, value, seconds):
            self.assertEqual(threading.get_ident(), main)  # the log is written by one thread
            finished.append((index, worker, value))

        done, abort, never = run_checks.run_pool(units, jobs, work, need, free, floor, on_done, poll=0.02)
        return done, abort, never, finished

    def test_concurrency_is_bounded_and_workers_are_distinct(self):
        lock, live, peak, seen = threading.Lock(), [0], [0], {}

        def work(unit, worker):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
                self.assertNotIn(worker, seen.values())  # no two running units share a worker
                seen[unit] = worker
            time.sleep(0.05)
            with lock:
                live[0] -= 1
                del seen[unit]
            return unit * 10, ""

        done, abort, never, finished = self.run_pool(list(range(12)), 3, work)
        self.assertEqual(peak[0], 3)
        self.assertEqual(done, {i: i * 10 for i in range(12)})
        self.assertEqual((abort, never), ("", []))
        self.assertTrue({w for _, w, _ in finished} <= {1, 2, 3})

    def test_short_commit_holds_units_back_until_one_finishes(self):
        lock, live, peak = threading.Lock(), [0], [0]

        def work(unit, worker):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            time.sleep(0.05)
            with lock:
                live[0] -= 1
            return unit, ""

        # 12 GiB free, 8 GiB floor, 3 GiB per unit: only one fits beside another's reservation
        done, abort, _, _ = self.run_pool(list(range(5)), 4, work, free=lambda: 12 * GiB,
                                          need=lambda u: 3 * GiB, floor=8 * GiB)
        self.assertEqual(peak[0], 1)
        self.assertEqual(len(done), 5)
        self.assertEqual(abort, "")

    def test_out_of_commit_with_nothing_running_stops_and_names_the_rest(self):
        done, abort, never, _ = self.run_pool(list(range(4)), 2, lambda u, w: (u, ""),
                                              free=lambda: 2 * GiB, floor=8 * GiB)
        self.assertEqual(done, {})
        self.assertIn("below the 8 GiB floor", abort)
        self.assertEqual(never, [0, 1, 2, 3])

    def test_a_unit_that_cannot_start_its_process_stops_further_starts(self):
        def work(unit, worker):
            return unit, ("could not start the check: WinError 1455" if unit == 0 else "")

        done, abort, never, _ = self.run_pool(list(range(6)), 1, work)
        self.assertEqual(list(done), [0])
        self.assertIn("1455", abort)
        self.assertEqual(never, [1, 2, 3, 4, 5])


class HistoryTests(unittest.TestCase):
    def test_history_reads_peaks_and_times_and_tolerates_a_missing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            dist = Path(folder)
            (dist / "anomalies").mkdir()
            old = dist / "release-evidence.json"
            old.write_text(json.dumps({"checks": [{"check": "a.py", "peak_memory_mb": 1}]}), encoding="utf-8")
            new = dist / "anomalies" / "release-evidence-partial-1.json"
            new.write_text(json.dumps({"checks": [{"check": "a.py", "peak_memory_mb": 7, "elapsed_s": 3.5},
                                                  {"check": "abort.py", "machine_abort": "x"}]}), encoding="utf-8")
            os.utime(old, (1, 1))
            self.assertEqual(run_checks.newest_evidence(dist), new)
            history = run_checks.load_history(new)
            self.assertEqual(history["a.py"], {"peak_memory_mb": 7, "elapsed_s": 3.5})
            self.assertEqual(run_checks.load_history(dist / "missing.json"), {})
            self.assertEqual(run_checks.load_history(None), {})


class MainTests(unittest.TestCase):
    """main() end to end with run_check stubbed: declared-order evidence, workers recorded, tail run alone."""

    NAMES = ["a7_chamfer_check.py", "a7_draft_check.py", "a7_hole_check.py", "a7_measure_check.py",
             "match_native_check.py"]  # the last is a serial-tail check

    def run_main(self, *extra):
        calls = []
        lock = threading.Lock()

        def fake_run_check(cmd, env, script, timeout, shared_output=None, memory_bytes=None):
            with lock:
                calls.append((script.name, env.get("FOAMCAD_CHECK_WORKER"), env.get("LOCALAPPDATA")))
            time.sleep(0.05 if script.name != "a7_chamfer_check.py" else 0.2)  # finishes last in the pool
            return {"check": script.name, "passes": 1, "fails": 0, "returncode": 0, "timed_out": False,
                    "ok": True, "aborted": False, "discrepancy": "", "anomaly_log": "", "output_tail": "",
                    "paused_part": "", "memory_capped": False, "peak_memory_mb": 10, "elapsed_s": 0.1}

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "evidence.json"
            argv = ["--skip-build-check", "--no-units", "--no-native", "--json", str(out),
                    "--history", str(Path(folder) / "none.json"), "--only", ",".join(self.NAMES), *extra]
            raw = io.BytesIO()
            log = io.TextIOWrapper(raw, encoding="utf-8")
            # BUG-4015: inside a parallel run_checks the unit suite itself runs on a pool worker and inherits
            # FOAMCAD_CHECK_WORKER; the runner under test must start from a runner's own environment
            with patch.dict(os.environ), patch.object(run_checks, "run_check", fake_run_check), \
                    patch.object(run_checks, "find_foamcadcmd", lambda root: Path("FoamCADCmd.exe")), \
                    patch.object(run_checks, "free_commit_bytes", lambda: None), \
                    contextlib.redirect_stdout(log):
                os.environ.pop("FOAMCAD_CHECK_WORKER", None)
                code = run_checks.main(argv)
            log.flush()
            return code, json.loads(out.read_text(encoding="utf-8")), calls, raw.getvalue().decode("utf-8")

    def test_parallel_run_records_declared_order_workers_and_a_serial_tail(self):
        code, evidence, calls, log = self.run_main("--jobs", "3")
        self.assertEqual(code, 0)
        self.assertEqual([r["check"] for r in evidence["checks"]], self.NAMES)
        self.assertEqual(evidence["jobs"], 3)
        self.assertEqual([t["check"] for t in evidence["serial_tail"]], ["match_native_check.py"])
        by_name = {r["check"]: r for r in evidence["checks"]}
        self.assertEqual(by_name["match_native_check.py"]["worker"], 0)
        self.assertTrue(all(1 <= by_name[n]["worker"] <= 3 for n in self.NAMES[:4]))
        # the tail ran last, in the runner's own environment
        self.assertEqual(calls[-1][0], "match_native_check.py")
        self.assertIsNone(calls[-1][1])
        pool_dirs = {c[2] for c in calls[:-1]}
        self.assertGreater(len(pool_dirs), 1)  # different workers, different LOCALAPPDATA
        self.assertIn("[TIME]", log)
        self.assertIn("per-check summary (declared order)", log)
        self.assertIn("partial run (--only)", evidence["baseline_refusals"])

    def test_serial_default_keeps_declared_order_and_the_runner_environment(self):
        code, evidence, calls, log = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual([c[0] for c in calls], self.NAMES)
        self.assertTrue(all(c[1] is None for c in calls))
        self.assertEqual(evidence["jobs"], 1)
        self.assertNotIn("per-check summary", log)

    def test_jobs_past_the_cap_are_refused_unless_raised(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            run_checks.main(["--list", "--jobs", str(run_checks.MAX_JOBS + 1)])
        with patch.dict(os.environ, {"FOAMCAD_CHECK_MAX_JOBS": "8"}), \
                contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
            self.assertEqual(run_checks.main(["--list", "--jobs", "6", "--only", "a7_hole_check.py"]), 0)

    def test_only_refuses_an_unknown_name(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            run_checks.main(["--list", "--only", "no_such_check.py"])


if __name__ == "__main__":
    unittest.main()
