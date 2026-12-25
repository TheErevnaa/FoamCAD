# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-239: the release runner's native-module gate and layout overrides. Plain CPython."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _layout  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("run_checks_gate", MODULE / "Distribution" / "run_checks.py")
run_checks = importlib.util.module_from_spec(_SPEC)
with patch.dict(os.environ):  # BUG-2452: run_checks sets FOAMCAD_VERIFY_INCREMENTAL as it imports
    _SPEC.loader.exec_module(run_checks)


SKIP_CALLS = {"skip", "skipIf", "skipUnless", "skipTest", "SkipTest"}
#: A skip that speaks of the program core; one that only looks for a built program to start says so with BUILT.
CORE_WORDS = re.compile(r"\bnative\b|\bkernel\b|\bcore module|FoamCADCmd|\bFoamApp\b|\bOCCT\b|\b(?:needs|requires|inside|without) "
                        r"(?:the )?FoamCAD\b|\b(?:Part|Mesh|Sketcher|Import) module\b")
BUILT = re.compile(r"FOAMCAD_BUILD_DIR|\bbuilt\b|\bbuild_bin\b")


def core_skips(source):
    """BUG-5080: the skips in a test file outside the native runner that would then run nowhere.

    Two forms: the condition or the reason names the program core (names and helper functions of the module are
    looked up), or the test is skipped when FoamCAD's own Python does not import: that hides a broken import, and
    a module that starts to need the core takes its tests out of both runners without a word."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    meaning = {}  # name -> source of everything the module binds to it
    own = set()  # names set to None when an import of our own code fails
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for name in (n.id for t in node.targets for n in ast.walk(t) if isinstance(n, ast.Name)):
                meaning.setdefault(name, []).append(ast.unparse(node.value))
        elif isinstance(node, ast.FunctionDef) and node in tree.body:
            meaning.setdefault(node.name, []).append(ast.unparse(node))
        elif isinstance(node, ast.Try) and _imports_own_code(node):
            own.update(n.id for h in node.handlers for a in ast.walk(h) if isinstance(a, ast.Assign)
                       for t in a.targets for n in ast.walk(t) if isinstance(n, ast.Name))
    found = []
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or ast.unparse(call.func).split(".")[-1] not in SKIP_CALLS:
            continue
        parts, hidden, child, node = list(call.args), False, call, parents.get(call)
        while node is not None and not isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            if isinstance(node, ast.If) and child is not node.test:
                parts.append(node.test)
            hidden = hidden or (isinstance(node, ast.Try) and child in node.handlers and _imports_own_code(node))
            child, node = node, parents.get(node)
        names = {n.id for part in parts for n in ast.walk(part) if isinstance(n, ast.Name)}
        text = " ".join([ast.unparse(p) for p in parts] + [m for name in names for m in meaning.get(name, ())])
        if hidden or names & own or (CORE_WORDS.search(text) and not BUILT.search(text)):
            found.append("line %d: %s" % (call.lineno, ast.unparse(call)[:120]))
    return found


def _imports_own_code(node):
    """Whether the body of a try statement imports foamcad or Gui code."""
    for n in (n for statement in node.body for n in ast.walk(statement)):
        names = [a.name for a in n.names] if isinstance(n, ast.Import) else (
            [n.module or ""] if isinstance(n, ast.ImportFrom) else [])
        if any(name.split(".")[0] in ("foamcad", "Gui") or (MODULE / "Gui" / (name + ".py")).is_file() for name in names):
            return True
    return False


def result(loaded, run=None, failures=0, errors=0, skipped=0):
    run = loaded if run is None else run
    return {"loaded": loaded, "run": run, "failures": failures, "errors": errors,
            "skipped": skipped, "skips": [["t", "requires the native FoamCAD runtime"]] * skipped}


class NativeGateTests(unittest.TestCase):
    def test_clean_run_passes(self):
        ok, totals, problems = run_checks.native_verdict(["a", "b"], {"a": result(3), "b": result(2, skipped=1)})
        self.assertTrue(ok, problems)
        self.assertEqual(totals["run"], 5)

    def test_a_module_whose_every_test_skipped_fails(self):
        ok, _, problems = run_checks.native_verdict(["a"], {"a": result(4, skipped=4)})
        self.assertFalse(ok)
        self.assertIn("every test skipped", problems[0])

    def test_missing_module_short_run_and_failures_fail(self):
        self.assertFalse(run_checks.native_verdict(["a", "b"], {"a": result(1)})[0])
        self.assertFalse(run_checks.native_verdict(["a"], {"a": result(5, run=3)})[0])
        self.assertFalse(run_checks.native_verdict(["a"], {"a": result(5, failures=1)})[0])
        self.assertFalse(run_checks.native_verdict(["a"], {"a": {"load_error": "ImportError()"}})[0])
        self.assertFalse(run_checks.native_verdict([], {})[0])

    def test_native_modules_cover_the_suffix_and_the_named_extras(self):
        names = run_checks.native_modules(MODULE / "Test")
        self.assertIn("test_workflow_native", names)
        self.assertIn("test_geometry_preview", names)
        self.assertNotIn("test_native_gate", names)
        self.assertIn("test_display_mesh_blob", names)  # BUG-5080: not on the old list by hand
        self.assertIn("test_bug4610_3mf_unit", names)

    def test_a_file_that_uses_the_core_is_found_by_its_code(self):
        cases = {
            "try:\n    import Part\nexcept ImportError:\n    Part = None\n": True,
            "class T:\n    def test(self):\n        from Sketcher import Constraint\n": True,
            "from _native import native_foamcad\n": True,
            "import importlib.util\nHAVE = importlib.util.find_spec('Mesh')\n": True,
            "from _native import use_module_tree\n": False,
            "import types, FoamGui\nSTUBS = {'FoamApp': types.ModuleType('FoamApp'), 'Part': None}\n": False,
            "from foamcad.cad import Part\n": False,
            "SCRIPT = 'import Part'\n": False,
            "import Part (\n": False,
        }
        with tempfile.TemporaryDirectory() as temporary:
            probe = Path(temporary) / "test_probe.py"
            for source, expected in cases.items():
                probe.write_text(source, encoding="utf-8")
                self.assertEqual(run_checks.uses_core(probe), expected, source)

    def test_no_test_is_skipped_in_both_runners(self):
        """BUG-5080: 15 test files skipped their core parts under plain Python and were not in the native runner."""
        test = MODULE / "Test"
        native = set(run_checks.native_modules(test))
        found = ["%s %s" % (path.name, line) for path in sorted(test.glob("test_*.py")) if path.stem not in native
                 for line in core_skips(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [], "skipped under plain Python and not run by FoamCADCmd either; name the file "
                                    "*_native.py, or ask for the core with _native.native_foamcad:\n" + "\n".join(found))

    def test_the_guard_sees_each_form(self):
        cases = {
            "@unittest.skipIf(X, 'needs the FoamCAD kernel')\nclass T: pass\n": 1,
            "HAVE = False\nWHY = 'not running inside FoamCADCmd'\n@unittest.skipUnless(HAVE, WHY)\nclass T: pass\n": 1,
            "def _runtime():\n    return probe('FoamApp')\n@unittest.skipUnless(_runtime(), 'x')\nclass T: pass\n": 1,
            "def setUpModule():\n    if FoamApp is None:\n        raise unittest.SkipTest('not here')\n": 1,
            "try:\n    from foamcad.cad import sew\nexcept ImportError:\n    sew = None\n"
            "@unittest.skipIf(sew is None, 'x')\nclass T: pass\n": 1,
            "class T:\n    def test(self):\n        try:\n            from Gui import ribbon\n"
            "        except ImportError as exc:\n            self.skipTest(str(exc))\n": 1,
            "try:\n    from pivy import coin\nexcept ImportError:\n    coin = None\n"
            "@unittest.skipIf(coin is None, 'pivy is not here')\nclass T: pass\n": 0,
            "class T:\n    def test(self):\n        if not exe.is_file():\n"
            "            self.skipTest('no FoamCADCmd.exe; set FOAMCAD_BUILD_DIR to the build tree')\n": 0,
            "class T:\n    def test(self):\n        self.skipTest('Part sources are not in this tree')\n": 0,
        }
        for source, count in cases.items():
            self.assertEqual(len(core_skips(source)), count, source)


class FilterAndZeroResultTests(unittest.TestCase):
    """BUG-412 (--filter reaches the native stage) and BUG-673 (zero results is never green)."""

    def test_filter_selects_native_modules_by_name(self):
        names = ["test_a_native", "test_b_native", "test_geometry_preview"]
        self.assertEqual(run_checks.select_native(names, "geometry"), ["test_geometry_preview"])
        self.assertEqual(run_checks.select_native(names, None), names)
        self.assertEqual(run_checks.select_native(names, "nothing"), [])

    def test_nothing_run_is_not_green(self):
        self.assertFalse(run_checks.overall_ok(0, 0, None, None))
        self.assertTrue(run_checks.overall_ok(2, 2, None, None))
        self.assertFalse(run_checks.overall_ok(1, 2, None, None))
        self.assertTrue(run_checks.overall_ok(0, 0, {"ok": True}, None))
        self.assertFalse(run_checks.overall_ok(2, 2, {"ok": False}, None))

    def test_a_check_that_printed_nothing_is_not_ok(self):
        # rc 0, no [PASS], no [FAIL]: a crashed check seen through a naive driver (BUG-673).
        import subprocess
        from pathlib import Path as P
        with tempfile.TemporaryDirectory() as temporary:
            script = P(temporary) / "silent_check.py"
            script.write_text("pass", encoding="utf-8")
            done = subprocess.CompletedProcess([], 0, stdout="", stderr="")
            # E10 (BUG-258/319): run_check runs the check through run_tree (whole-tree timeout).
            with patch.object(run_checks, "run_tree", return_value=(done, [])):
                outcome = run_checks.run_check(P("x"), {}, script, 5)
        self.assertFalse(outcome["ok"])
        self.assertEqual((outcome["passes"], outcome["fails"]), (0, 0))


class LayoutOverrideTests(unittest.TestCase):
    def test_build_dir_override_reaches_tests_and_runner(self):
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary) / "bin").mkdir()
            (Path(temporary) / "bin" / "FoamCADCmd.exe").write_bytes(b"")
            with patch.dict(os.environ, {"FOAMCAD_BUILD_DIR": temporary}):
                self.assertEqual(_layout.build_bin(), Path(temporary) / "bin")
                with patch.dict(os.environ, {"FOAMCAD_CMD_EXE": ""}):
                    self.assertEqual(run_checks.find_foamcadcmd(MODULE),
                                     Path(temporary) / "bin" / "FoamCADCmd.exe")

    def test_plan_dir_override_resolves_plan_relative_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "artifacts" / "x.FCStd"
            target.parent.mkdir()
            target.write_bytes(b"")
            with patch.dict(os.environ, {"FOAMCAD_PLAN_DIR": temporary}):
                self.assertEqual(_layout.plan_path("Plan/artifacts/x.FCStd"), target)
                self.assertIsNone(_layout.plan_path("Plan/artifacts/missing.FCStd"))


class CheckExitOutputTests(unittest.TestCase):
    """BUG-2360: a check that ends in sys.exit under FoamCADCmd lost its buffered [PASS]/[FAIL] lines: every handler
    of the exit ends the process with exit(), which skips Python's finalisation. Runs the build's FoamCADCmd."""

    def run_script(self, source):
        exe = _layout.build_bin() / "FoamCADCmd.exe"
        if not exe.is_file():
            self.skipTest("no FoamCADCmd.exe; set FOAMCAD_BUILD_DIR to the build tree")
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "exit_probe.py"
            script.write_text(source, encoding="utf-8")
            done = subprocess.run([str(exe), str(script)], capture_output=True, text=True, errors="replace",
                                  timeout=120, cwd=temporary)
        return done.returncode, done.stdout + done.stderr

    def test_a_check_ending_in_sys_exit_keeps_its_output(self):
        code, output = self.run_script(
            'import sys\nprint("[PASS] stdout line")\nprint("[FAIL] stderr line", file=sys.stderr)\nsys.exit(3)\n')
        self.assertEqual(code, 3, output[-2000:])
        self.assertIn("[PASS] stdout line", output)
        self.assertIn("[FAIL] stderr line", output)

    def test_raise_system_exit_zero_keeps_its_output(self):
        code, output = self.run_script('print("[PASS] before the exit")\nraise SystemExit(0)\n')
        self.assertEqual(code, 0, output[-2000:])
        self.assertIn("[PASS] before the exit", output)


_TREE_PROBE = """\
import os, sys
sys.path.insert(0, %(test)r)
src = %(src)r
def trees():
    files = [m.__file__ for n, m in list(sys.modules.items())
             if (n == "foamcad" or n.startswith("foamcad.")) and getattr(m, "__file__", None)]
    inside = sum(os.path.normcase(os.path.abspath(f)).startswith(os.path.normcase(src) + os.sep) for f in files)
    return "%%d of %%d foamcad modules from src" %% (inside, len(files))
sys.path.insert(0, src)
import foamcad.facade
print("NAIVE", trees(), flush=True)
from _native import use_module_tree
use_module_tree(src)
import foamcad.facade
print("HELPER", trees(), flush=True)
"""


class ModuleTreeTests(unittest.TestCase):
    """BUG-2359: a check meant to run the source tree under FoamCADCmd ran the build's foamcad (or a mix)."""

    def test_use_module_tree_replaces_every_foamcad_entry(self):
        import types
        from _native import use_module_tree
        stale = {"foamcad": types.ModuleType("foamcad"), "foamcad.cad": types.ModuleType("foamcad.cad")}
        with tempfile.TemporaryDirectory() as root, patch_modules(stale), \
                patch.object(sys, "path", list(sys.path)):
            (Path(root) / "foamcad").mkdir()
            (Path(root) / "foamcad" / "__init__.py").write_text("", encoding="utf-8")
            package = use_module_tree(root)
            self.assertIs(sys.modules["foamcad"], package)
            self.assertNotIn("foamcad.cad", sys.modules)  # no stale submodule left to mix in
            self.assertTrue(Path(package.__file__).resolve().is_relative_to(Path(root).resolve()))
            self.assertEqual(os.path.normcase(sys.path[0]), os.path.normcase(os.path.abspath(root)))

    def test_under_foamcadcmd_every_foamcad_module_comes_from_the_tree(self):
        exe = _layout.build_bin() / "FoamCADCmd.exe"
        if not exe.is_file():
            self.skipTest("no FoamCADCmd.exe; set FOAMCAD_BUILD_DIR to the build tree")
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "tree_probe.py"
            script.write_text(_TREE_PROBE % {"test": str(MODULE / "Test"), "src": str(MODULE)}, encoding="utf-8")
            done = subprocess.run([str(exe), str(script)], capture_output=True, text=True, errors="replace",
                                  timeout=120, cwd=temporary)
        output = done.stdout + done.stderr
        helper = next((line for line in output.splitlines() if line.startswith("HELPER")), "")
        self.assertRegex(helper, r"^HELPER (\d+) of \1 foamcad modules from src$", output[-3000:])


class LoadGuardTests(unittest.TestCase):
    """BUG-2390: rg6_benchmark_check and par_recompute_scaling_check judged absolute times frozen on a quiet machine,
    so their verdict depended on what else ran. The gate now divides out a load measured in the same run."""

    def test_load_is_divided_out_but_a_real_slowdown_still_fails(self):
        from _native import LOAD_CAP, timing_verdict
        cases = [
            ((2.265, 2.0, 1.0), "fail"),   # the baseline [FAIL] with no load measured: still a fail
            ((2.265, 2.0, 1.3), "pass"),   # the same number with six agents on the machine (load 1.3x)
            ((4.1, 2.0, 1.0), "fail"),     # a 2x slower product on a quiet machine
            ((4.1, 2.0, 1.5), "fail"),     # a 2x slower product under 1.5x load: more than the load explains
            ((2.1, 2.0, 0.5), "fail"),     # a faster machine never loosens the ceiling
            ((7.9, 2.0, LOAD_CAP), "pass"),
            ((9.0, 2.0, LOAD_CAP + 1), "inconclusive"),  # past the cap: no verdict, and never a pass
            ((11.0, 2.0, LOAD_CAP + 1), "fail"),
            ((1 / 0.56, 1 / 0.6, 1.2), "pass"),  # K=8 efficiency 0.56 when 8 processes run 1.2x slower than one
            ((1 / 0.33, 1 / 0.6, 1.2), "fail"),  # efficiency 0.33 (BUG-2266) is not machine load
        ]
        for (measured, ceiling, load), expected in cases:
            self.assertEqual(timing_verdict(measured, ceiling, load), expected, (measured, ceiling, load))

    def test_parallel_load_measures_the_reference_under_foamcadcmd(self):
        from _native import parallel_load
        exe = _layout.build_bin() / "FoamCADCmd.exe"
        if not exe.is_file():
            self.skipTest("no FoamCADCmd.exe; set FOAMCAD_BUILD_DIR to the build tree")
        with tempfile.TemporaryDirectory() as temporary:
            load = parallel_load(exe, 1, temporary, timeout=120)  # one process at a time: alone, then "together"
        self.assertGreaterEqual(load, 1.0)
        self.assertLess(load, 10.0)



class FreeCoresGateTests(unittest.TestCase):
    """BUG-2240/2266: the reference ratio read 1.01x and 1.04x while other lanes ran; a parallel timing gate is now
    judged only when other processes left it the cores it needed, else it is a SKIP with the reason."""

    def test_other_load_is_the_busy_time_less_our_own(self):
        from _native import other_busy_cpus
        # 1 s on 32 logical CPUs = 32 CPU-s; 20 busy of which 4 are ours -> 16 CPUs of other load
        self.assertAlmostEqual(other_busy_cpus((0.0, 0.0, 0.0), (32.0, 20.0, 4.0), logical=32), 16.0)
        self.assertEqual(other_busy_cpus((0.0, 0.0, 0.0), (32.0, 3.0, 4.0), logical=32), 0.0)
        self.assertIsNone(other_busy_cpus(None, (1.0, 1.0, 1.0)))
        self.assertIsNone(other_busy_cpus((1.0, 0.0, 0.0), (1.0, 0.0, 0.0)))

    def test_judged_only_with_free_cores_and_never_loosened(self):
        from _native import free_cores_verdict
        self.assertTrue(free_cores_verdict([0.4, 2.3], 5, cores=16)[0])
        self.assertTrue(free_cores_verdict([11.0], 5, cores=16)[0])       # 11 busy can hold 11 cores: 5 left
        judged, reason = free_cores_verdict([0.5, 11.2], 5, cores=16)     # one contended window is enough to skip
        self.assertFalse(judged)
        self.assertIn("4 of 16 physical cores", reason)
        self.assertFalse(free_cores_verdict([1.0, None], 5, cores=16)[0])
        self.assertFalse(free_cores_verdict([], 5, cores=16)[0])

    @unittest.skipUnless(sys.platform == "win32", "Windows CPU counters")
    def test_snapshots_read_the_machine(self):
        from _native import cpu_snapshot, physical_cores
        first = cpu_snapshot()
        self.assertEqual(len(first), 3)
        self.assertGreaterEqual(first[0], first[1])
        cores = physical_cores()
        self.assertTrue(1 <= cores <= (os.cpu_count() or cores))

    def test_the_scaling_check_skips_rather_than_loosens(self):
        source = (Path(__file__).resolve().parent / "par_recompute_scaling_check.py").read_text(encoding="utf-8")
        # BUG-4137: the reference load only decides whether a gate is judged; it never scales a bar
        self.assertNotIn("timing_verdict", source)
        self.assertEqual(source.count("reference_detail("), 1)
        self.assertNotIn("parallel_load(", source)
        self.assertIn('timing_gate("4 independent bodies on 4 workers <= 1.5x one body", row4["ratio_to_one_body"], 1.5,', source)
        self.assertIn("1 / max(top[\"efficiency\"], 1e-9), 1 / 0.6,", source)
        gate = source[source.index("def timing_gate("):source.index("\ndef ", source.index("def timing_gate(") + 5)]
        self.assertIn("ratios, others = reference_readings(loads)", gate)
        self.assertIn("contention_verdict(ratios, others=others)", gate)  # BUG-4473: never positional (2nd is limit)
        self.assertIn("check(label, measured <= bar,", gate)
        # a reading before and after the timed runs of both gates
        self.assertEqual(source.count("reference_load(k)"), 4)
        self.assertIn('near_windows + row4.pop("windows"), row4["loads"])', source)
        self.assertIn('strong_serial_windows + top["windows"], top["loads"])', source)

    def test_the_k4_baseline_is_timed_beside_the_k4_runs_at_the_same_bar(self):
        """BUG-2240: the one-body baseline of the weak K=4 gate is timed just before and after the K=4 runs (the
        first one-body runs of a cold machine ran 1.22x faster than the same body beside them); the bar stays 1.5."""
        source = (Path(__file__).resolve().parent / "par_recompute_scaling_check.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("one_body_runs(near_windows)"), 2)
        self.assertIn('"ratio_to_one_body": tk / base,', source)
        self.assertIn('"ratio_to_first_one_body": tk / t1,', source)

    def test_strong_gates_at_k4_and_at_the_largest_hostable_k(self):
        """BUG-4493: a strong K=4 gate always; the top gate at a K the machine can host (K=8 needs 11 cores: on an
        8-core machine it could only SKIP), each at the frozen 0.6 bar."""
        source = (Path(__file__).resolve().parent / "par_recompute_scaling_check.py").read_text(encoding="utf-8")
        helper = source[source.index("def hostable_k("):source.index("\ndef ", source.index("def hostable_k(") + 5)]
        namespace = {}
        exec(helper, namespace)
        hostable_k = namespace["hostable_k"]
        ks = [1, 2, 4, 8]
        self.assertEqual(hostable_k(ks, 8), 4)        # ERE-3: 8 cores, 16 threads
        self.assertEqual(hostable_k(ks, 16), 8)
        self.assertEqual(hostable_k(ks, 10), 4)
        self.assertEqual(hostable_k(ks, 11), 8)
        self.assertIsNone(hostable_k(ks, 6))           # K=4 alone: its gate is still run and skips by free cores
        self.assertIsNone(hostable_k(ks, None))
        self.assertIsNone(hostable_k([1, 2], 16))
        self.assertIn("gated = sorted({k for k in (4, top_k) if k in strong_ks})", source)
        self.assertEqual(source.count("1 / max(top[\"efficiency\"], 1e-9), 1 / 0.6,"), 1)


class ContentionGateTests(unittest.TestCase):
    """BUG-4137: the 4-worker gate read 1.50-1.91x on every build with 9-11 of 16 physical cores free; a reference
    workload timed in the gate's process count around its runs makes such contention a SKIP, never a pass."""

    def test_judged_only_below_the_limit(self):
        from _native import CONTENTION_LIMIT, contention_verdict
        self.assertTrue(contention_verdict([1.0, 1.04])[0])
        self.assertTrue(contention_verdict([CONTENTION_LIMIT, 1.0])[0])
        judged, reason = contention_verdict([1.02, 1.31])          # one contended reading is enough to skip
        self.assertFalse(judged)
        self.assertIn("1.31x", reason)
        self.assertFalse(contention_verdict([1.6], limit=1.5)[0])
        self.assertTrue(contention_verdict([1.4], limit=1.5)[0])

    def test_an_unmeasured_window_is_not_judged(self):
        from _native import contention_verdict
        self.assertFalse(contention_verdict([])[0])
        self.assertFalse(contention_verdict([1.0, None])[0])
        self.assertIn("could not be timed", contention_verdict([None])[1])


class QuietMachineReferenceTests(unittest.TestCase):
    """BUG-4451: on idle ERE-3 (8C/16T laptop, about 1.3 logical CPUs of owner load) the reference ran 1.18-1.21x
    slower in 4 processes than alone (all-core clock below one-core boost), so the gates were never judged. A
    reference slowdown with other processes quiet is the machine's own: judged at the same bar; with other load
    busy it is still a SKIP (BUG-4137)."""

    def test_the_ere3_readings_are_judged(self):
        from _native import contention_verdict
        judged, reason = contention_verdict([1.18, 1.19], others=[1.5, 1.4], quiet=2.4)
        self.assertTrue(judged, reason)
        self.assertIn("machine's own", reason)
        self.assertIn("frozen bar", reason)

    def test_the_bug4137_contention_still_skips(self):
        from _native import contention_verdict, quiet_cpus
        quiet = quiet_cpus(32)  # the lead PC: 16 cores, 32 logical CPUs
        judged, reason = contention_verdict([1.10, 1.31], others=[5.2, 8.7], quiet=quiet)
        self.assertFalse(judged)
        self.assertIn("8.7 logical CPUs", reason)
        self.assertFalse(contention_verdict([1.18, 1.31], others=[1.0, quiet + 0.1], quiet=quiet)[0])

    def test_unknown_other_load_keeps_the_old_rule(self):
        from _native import contention_verdict
        self.assertFalse(contention_verdict([1.18, 1.19])[0])
        self.assertFalse(contention_verdict([1.18, 1.19], others=[1.0, None], quiet=2.4)[0])
        self.assertFalse(contention_verdict([1.18, 1.19], others=[1.0], quiet=2.4)[0])
        self.assertFalse(contention_verdict([1.18, None], others=[1.0, 1.0], quiet=2.4)[0])
        self.assertTrue(contention_verdict([1.0, 1.04], others=[None, None])[0])  # below the limit: as before

    def test_quiet_is_a_share_of_the_logical_cpus(self):
        from _native import QUIET_SHARE, quiet_cpus
        self.assertAlmostEqual(quiet_cpus(16), 16 * QUIET_SHARE)
        self.assertLess(quiet_cpus(32), 5.0)   # BUG-4137 had 5-9 busy on the lead PC
        self.assertGreater(quiet_cpus(16), 1.9)  # ERE-3 read up to 1.9 with only the owner's process
        self.assertEqual(quiet_cpus(2), 1.0)

    def test_the_gate_reads_ratio_and_other_load_per_reading(self):
        source = (Path(__file__).resolve().parent / "par_recompute_scaling_check.py").read_text(encoding="utf-8")
        helper = source[source.index("def reference_readings("):source.index("\ndef ", source.index("def reference_readings(") + 5)]
        namespace = {}
        exec(helper, namespace)
        ratios, others = namespace["reference_readings"](
            [{"ratio": 1.18, "other_cpus": [1.2, 1.5]}, None, {"ratio": 1.2, "other_cpus": [None, 1.0]}])
        self.assertEqual(ratios, [1.18, None, 1.2])
        self.assertEqual(others, [1.5, None, None])

    @unittest.skipUnless(sys.platform == "win32", "Windows CPU counters")
    def test_reference_detail_times_both_windows_and_waits_for_the_parent(self):
        import _native
        script = '''import os, time
open("ready", "w").close()
while not os.path.exists(%(go)r):
    time.sleep(0.005)
start = time.perf_counter()
while time.perf_counter() - start < 0.1:  # longer than the 15.6 ms tick of GetSystemTimes, or other_cpus is None
    pass
with open("result.tmp", "w") as handle:
    handle.write(repr(max(time.perf_counter() - start, 1e-6)))
os.replace("result.tmp", "result")
deadline = time.monotonic() + 60
while not os.path.exists(%(done)r) and time.monotonic() < deadline:
    time.sleep(0.005)
assert os.path.exists(%(done)r), "the parent never released us"
'''
        self.assertIn("%(done)r", _native._REFERENCE_SCRIPT)
        with tempfile.TemporaryDirectory() as temporary, patch.object(_native, "_REFERENCE_SCRIPT", script):
            detail = _native.reference_detail(sys.executable, 2, temporary, timeout=60)
            self.assertTrue(os.path.exists(os.path.join(temporary, "together-done")))
        self.assertGreaterEqual(detail["ratio"], 1.0)
        self.assertEqual(len(detail["other_cpus"]), 2)
        for other in detail["other_cpus"]:
            self.assertIsNotNone(other)
            self.assertGreaterEqual(other, 0.0)


if __name__ == "__main__":
    unittest.main()
