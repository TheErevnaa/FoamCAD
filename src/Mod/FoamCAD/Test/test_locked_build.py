# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-110: one build of a tree at a time, for every target. Plain CPython."""
from pathlib import Path
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Distribution"))

import locked_build  # noqa: E402

from unittest import mock  # noqa: E402
# BUG-2452: set only while this module runs, not for the whole discover run (tests must not touch the programme's SHARED.lock)
_ENV = mock.patch.dict(os.environ, {"FOAMCAD_LOCK_DISABLE": os.environ.get("FOAMCAD_LOCK_DISABLE", "1")})
setUpModule, tearDownModule = _ENV.start, _ENV.stop


class BuildLock(unittest.TestCase):
    def test_a_second_build_waits_for_the_first(self):
        order = []
        with tempfile.TemporaryDirectory() as tree:
            def second():
                with locked_build.build_lock(tree, poll=0.05, report=order.append):
                    order.append("second")

            with locked_build.build_lock(tree):
                thread = threading.Thread(target=second)
                thread.start()
                time.sleep(0.3)
                order.append("first done")
            thread.join(5)
        self.assertEqual(order[-2:], ["first done", "second"])
        self.assertIn("waiting", order[0])

    def test_every_target_goes_through_cmake_in_one_call(self):
        calls = []
        with tempfile.TemporaryDirectory() as tree:
            original = (locked_build.subprocess.call, locked_build.run_build, locked_build.preflight,
                        locked_build.import_probe)
            locked_build.subprocess.call = lambda command, env=None: calls.append(command) or 0
            locked_build.run_build = lambda command, env=None: (calls.append(command), (0, False))[1]
            locked_build.preflight = lambda *a, **k: ({}, None)
            locked_build.import_probe = lambda *a, **k: []
            try:
                locked_build.main(["--build-dir", tree, "FoamGui", "AssemblyApp"])
                locked_build.main(["--build-dir", tree, "--repair"])
            finally:
                (locked_build.subprocess.call, locked_build.run_build, locked_build.preflight,
                 locked_build.import_probe) = original
        # BUG-2505: a named C++ target is followed by all, so no dependent of a changed library stays stale.
        self.assertEqual(calls[0], ["cmake", "--build", tree, "--target", "FoamGui", "AssemblyApp", "all"])
        self.assertEqual(calls[1], ["ninja", "-C", tree, "-t", "recompact"])


class ProgrammeLock(unittest.TestCase):
    """BUG-700: main() takes SHARED.lock itself and releases it."""

    def test_main_holds_the_shared_lock_during_the_build_and_releases_it(self):
        seen = []
        with tempfile.TemporaryDirectory() as tree:
            lock = Path(tree, "SHARED.lock")
            old = {k: os.environ.get(k) for k in ("FOAMCAD_LOCK_DISABLE", "FOAMCAD_SHARED_LOCK")}
            os.environ.pop("FOAMCAD_LOCK_DISABLE", None)
            os.environ["FOAMCAD_SHARED_LOCK"] = str(lock)
            original = locked_build.run_build, locked_build.preflight, locked_build.import_probe
            locked_build.run_build = lambda command, env=None: (seen.append(lock.is_dir()), (0, False))[1]
            locked_build.preflight = lambda *a, **k: ({}, None)
            locked_build.import_probe = lambda *a, **k: []
            try:
                code = locked_build.main(["--build-dir", tree, "FoamGui"])
            finally:
                locked_build.run_build, locked_build.preflight, locked_build.import_probe = original
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            self.assertEqual(code, 0)
            self.assertEqual(seen, [True])
            self.assertFalse(lock.exists())


def _tree(root):
    """A build tree with two output images in bin and one module in Mod."""
    for rel in ("bin/FoamCADBase.dll", "bin/FoamCADCmd.exe", "Mod/Part/Part.pyd", "bin/qt.conf"):
        path = Path(root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(rel.encode())


MSVC = {"PATH": "", "INCLUDE": "x", "LIB": "y"}


class Preflight(unittest.TestCase):
    """BUG-247: refuse before cmake when outputs are held or MSVC is missing."""

    def run_preflight(self, tree, targets=("FoamGui",), held=(), pids=None, msvc=lambda env, report: env,
                      **kw):
        self.reports = []
        return locked_build.preflight(
            tree, list(targets), environ=dict(MSVC), probe=lambda p: p.name in held,
            holders=lambda build, files: dict(pids or {}), setup_msvc=msvc,
            report=self.reports.append, **kw)

    def test_held_output_is_refused_naming_files_and_pids(self):
        with tempfile.TemporaryDirectory() as tree:
            _tree(tree)
            env, reason = self.run_preflight(tree, held={"FoamCADBase.dll", "Part.pyd"},
                                             pids={113052: "FoamCADCmd.exe"})
            self.assertIsNone(env)
            self.assertIn("FoamCADBase.dll", reason)
            self.assertIn("Part.pyd", reason)
            self.assertIn("FoamCADCmd.exe (PID 113052)", reason)
            self.assertIn("--move-locked", reason)

    def test_no_held_output_and_msvc_present_builds(self):
        with tempfile.TemporaryDirectory() as tree:
            _tree(tree)
            env, reason = self.run_preflight(tree)
            self.assertIsNone(reason)
            self.assertEqual(env["INCLUDE"], "x")

    def test_copy_only_target_skips_both_checks(self):
        with tempfile.TemporaryDirectory() as tree:
            _tree(tree)
            env, reason = self.run_preflight(tree, targets=("FoamCAD",), held={"FoamCADBase.dll"},
                                             msvc=lambda env, report: None)
            self.assertIsNone(reason)
            self.assertIsNotNone(env)

    def test_foamcad_copy_is_refused_while_foamcad_runs_from_the_build(self):
        with tempfile.TemporaryDirectory() as tree:
            _tree(tree)
            for targets in (("FoamCAD",), ()):
                env, reason = self.run_preflight(tree, targets=targets, pids={79364: "FoamCAD.exe"})
                self.assertIsNone(env)
                self.assertIn("FoamCAD.exe (PID 79364)", reason)

    def test_other_targets_ignore_a_running_foamcad(self):
        with tempfile.TemporaryDirectory() as tree:
            _tree(tree)
            env, reason = self.run_preflight(tree, targets=("AssemblyApp",), pids={79364: "FoamCAD.exe"})
            self.assertIsNone(reason)

    def test_all_targets_build_is_checked(self):
        with tempfile.TemporaryDirectory() as tree:
            _tree(tree)
            env, reason = self.run_preflight(tree, targets=(), held={"FoamCADCmd.exe"})
            self.assertIsNone(env)
            self.assertIn("FoamCADCmd.exe", reason)

    def test_move_locked_renames_never_deletes_and_copies_back(self):
        with tempfile.TemporaryDirectory() as tree:
            _tree(tree)
            Path(tree, "bin/FoamCADBase.dll.stale-zombie").write_bytes(b"older zombie")
            env, reason = self.run_preflight(tree, held={"FoamCADBase.dll"}, move_locked=True)
            self.assertIsNone(reason)
            bin_dir = Path(tree, "bin")
            self.assertEqual((bin_dir / "FoamCADBase.dll.stale-zombie").read_bytes(), b"older zombie")
            self.assertEqual((bin_dir / "FoamCADBase.dll.stale-zombie-2").read_bytes(), b"bin/FoamCADBase.dll")
            self.assertEqual((bin_dir / "FoamCADBase.dll").read_bytes(), b"bin/FoamCADBase.dll")
            self.assertTrue(any("FoamCADBase.dll.stale-zombie-2" in r for r in self.reports))

    def test_missing_msvc_is_refused(self):
        with tempfile.TemporaryDirectory() as tree:
            _tree(tree)
            env, reason = self.run_preflight(tree, msvc=lambda env, report: None)
            self.assertIsNone(env)
            self.assertIn("cl.exe", reason)

    def test_main_refuses_with_exit_2_and_does_not_call_cmake(self):
        calls = []
        with tempfile.TemporaryDirectory() as tree:
            original = locked_build.run_build, locked_build.preflight
            locked_build.run_build = lambda command, env=None: (calls.append(command), (0, False))[1]
            locked_build.preflight = lambda *a, **k: (None, "held")
            try:
                code = locked_build.main(["--build-dir", tree, "FoamGui"])
            finally:
                locked_build.run_build, locked_build.preflight = original
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])

    def test_real_probe_sees_an_unlocked_file_as_free(self):
        with tempfile.TemporaryDirectory() as tree:
            _tree(tree)
            self.assertEqual(locked_build.held_images(tree), [])
            self.assertEqual([p.name for p in locked_build.output_images(tree)],
                             ["FoamCADBase.dll", "FoamCADCmd.exe", "Part.pyd"])


    def test_real_probe_sees_a_loaded_module_as_held(self):
        import ctypes
        with tempfile.TemporaryDirectory() as tree:
            Path(tree, "bin").mkdir()
            module = Path(tree, "bin", "probe.dll")
            shutil.copy2(Path(sys.base_prefix, "python3.dll"), module)
            handle = ctypes.WinDLL(str(module))._handle
            try:
                self.assertEqual(locked_build.held_images(tree), [module])
            finally:
                ctypes.windll.kernel32.FreeLibrary(ctypes.c_void_p(handle))


class MsvcEnv(unittest.TestCase):
    def test_present_toolchain_is_used_as_is(self):
        with tempfile.TemporaryDirectory() as tools:
            Path(tools, "cl.exe").write_bytes(b"")
            env = {"PATH": tools, "INCLUDE": "i", "LIB": "l", "PATHEXT": ".EXE"}
            self.assertIs(locked_build.msvc_env(env, find_vcvars=lambda: self.fail("probed"),
                                                report=lambda m: None), env)

    def test_missing_toolchain_loads_vcvars(self):
        with tempfile.TemporaryDirectory() as tools:
            Path(tools, "cl.exe").write_bytes(b"")
            loaded = lambda bat, env: dict(env, PATH=tools, INCLUDE="i", LIB="l")
            env = locked_build.msvc_env({"PATH": "", "PATHEXT": ".EXE"}, find_vcvars=lambda: "vcvars64.bat",
                                        load=loaded, report=lambda m: None)
            self.assertEqual(env["LIB"], "l")

    def test_no_visual_studio_gives_none(self):
        self.assertIsNone(locked_build.msvc_env({"PATH": ""}, find_vcvars=lambda: None,
                                                report=lambda m: None))

    @staticmethod
    def _answers(images, tasklist, modules):
        """A fake `run`: the process list, `tasklist /m` and the per-process module paths (BUG-2392)."""
        def run(cmd):
            if cmd[0] == "tasklist":
                return tasklist
            return modules if ".Modules" in cmd[-1] else images
        return run

    def test_holders_parse_image_path_and_loaded_modules(self):
        with tempfile.TemporaryDirectory() as tree:
            bin_dir = Path(tree, "bin").resolve()
            pids = locked_build.processes_holding(tree, [bin_dir / "FoamCADBase.dll"], run=self._answers(
                "113052|FoamCADCmd.exe|%s\\FoamCADCmd.exe\n4|System|\n9|python.exe|C:\\py\\python.exe\n" % bin_dir,
                '"python.exe","9","FoamCADBase.dll"\n',
                "9|C:\\py\\python.exe\n9|%s\n" % (bin_dir / "FoamCADBase.dll")))
        self.assertEqual(pids, {113052: "FoamCADCmd.exe", 9: "python.exe"})

    def test_a_same_named_module_from_another_folder_is_not_a_holder(self):
        """BUG-2392: `tasklist /m Part.pyd` also names a process that loaded Part.pyd from a copy of the build."""
        with tempfile.TemporaryDirectory() as tree, tempfile.TemporaryDirectory() as copy:
            bin_dir = Path(tree, "bin").resolve()
            pids = locked_build.processes_holding(tree, [bin_dir / "Part.pyd"], run=self._answers(
                "73428|FoamCADCmd.exe|%s\\FoamCADCmd.exe\n" % copy,
                '"FoamCADCmd.exe","73428","Part.pyd"\n',
                "73428|%s\\Part.pyd\n" % copy))
        self.assertEqual(pids, {})

    def test_a_process_whose_modules_cannot_be_read_is_still_named(self):
        """Safer to refuse a build than to replace a file under a process that may hold it."""
        with tempfile.TemporaryDirectory() as tree:
            bin_dir = Path(tree, "bin").resolve()
            pids = locked_build.processes_holding(tree, [bin_dir / "Part.pyd"], run=self._answers(
                "", '"FoamCADCmd.exe","51","Part.pyd"\n', "51|?\n"))
        self.assertEqual(pids, {51: "FoamCADCmd.exe"})


class BuildCompleteness(unittest.TestCase):
    """BUG-2505 / 2400 / 2405: a partial C++ target list left dependents of a changed header stale (_PartDesign.pyd
    "The specified procedure could not be found", Part_tests_run.exe rc 127), and LNK1104 struck when another
    process loaded Part.pyd between the move and the link."""

    def test_a_named_cpp_target_is_followed_by_all(self):
        self.assertEqual(locked_build.build_targets(["Part", "PartGui"]), ["Part", "PartGui", "all"])
        self.assertEqual(locked_build.build_targets(["FoamCAD", "Part"]), ["FoamCAD", "Part", "all"])
        self.assertEqual(locked_build.build_targets(["FoamCAD"]), ["FoamCAD"])
        self.assertEqual(locked_build.build_targets([]), [])
        self.assertEqual(locked_build.build_targets(["all"]), ["all"])

    def _main(self, builds, preflights, probe=(), targets=("Part",)):
        calls = {"build": 0, "preflight": 0, "probe": 0}

        def run_build(command, env=None):
            calls["build"] += 1
            return builds[calls["build"] - 1]

        def preflight(*a, **k):
            calls["preflight"] += 1
            return preflights[calls["preflight"] - 1]

        def import_probe(*a, **k):
            calls["probe"] += 1
            return list(probe)

        with tempfile.TemporaryDirectory() as tree,                 mock.patch.object(locked_build, "run_build", run_build),                 mock.patch.object(locked_build, "preflight", preflight),                 mock.patch.object(locked_build, "import_probe", import_probe),                 mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            code = locked_build.main(["--build-dir", tree] + list(targets))
        return code, calls

    def test_lnk1104_is_checked_again_and_retried(self):
        code, calls = self._main([(1, True), (0, False)], [({}, None), ({}, None)])
        self.assertEqual((code, calls["build"], calls["preflight"], calls["probe"]), (0, 2, 2, 1))

    def test_lnk1104_with_a_holder_again_refuses_naming_it(self):
        code, calls = self._main([(1, True)], [({}, None), (None, "held: Part.pyd by host.exe (PID 7)")])
        self.assertEqual((code, calls["build"], calls["probe"]), (2, 1, 0))

    def test_lnk1104_retries_are_bounded(self):
        code, calls = self._main([(1, True)] * 3, [({}, None)] * 3)
        self.assertEqual((code, calls["build"]), (1, 1 + locked_build.LINK_RETRIES))

    def test_other_build_errors_are_not_retried(self):
        code, calls = self._main([(1, False)], [({}, None)])
        self.assertEqual((code, calls["build"], calls["probe"]), (1, 1, 0))

    def test_a_failed_import_probe_fails_the_build(self):
        code, calls = self._main([(0, False)], [({}, None)], probe=["FAIL _PartDesign: DLL load failed"])
        self.assertEqual(code, locked_build.EXIT_PROBE)

    def test_the_copy_only_target_is_not_probed(self):
        with mock.patch.object(locked_build, "verify_copies", lambda *a, **k: True):
            code, calls = self._main([(0, False)], [({}, None)], targets=("FoamCAD",))
        self.assertEqual((code, calls["probe"]), (0, 0))

    def test_probe_reports_module_and_test_binary_failures(self):
        with tempfile.TemporaryDirectory() as tree:
            for rel in ("bin/FoamCADCmd.exe", "bin/FoamApp.pyd", "Mod/Part/Part.pyd", "Mod/PartDesign/_PartDesign.pyd",
                        "Mod/Part/Part.pyd.stale-zombie", "bin/Part_tests_run.exe", "bin/Base_tests_run.exe"):
                Path(tree, rel).parent.mkdir(parents=True, exist_ok=True)
                Path(tree, rel).write_bytes(b"x")

            def run(command, env=None, **k):
                if command[0].endswith("FoamCADCmd.exe"):
                    names = [Path(p).stem for p in env["FOAMCAD_PROBE_MODULES"].split(os.pathsep)]
                    self.assertEqual(sorted(names), ["FoamApp", "Part", "_PartDesign"])
                    Path(env["FOAMCAD_PROBE_RESULT"]).write_text(
                        "OK   FoamApp\nOK   Part\nFAIL _PartDesign: DLL load failed\n", encoding="utf-8")
                    return mock.Mock(returncode=0)
                return mock.Mock(returncode=127 if "Part_tests_run" in command[0] else 0)

            failures = locked_build.import_probe(tree, {}, run=run)
        self.assertEqual(failures, ["FAIL _PartDesign: DLL load failed",
                                    "FAIL Part_tests_run.exe --gtest_list_tests: rc=127"])

    def test_a_probe_that_dies_part_way_is_a_failure(self):
        with tempfile.TemporaryDirectory() as tree:
            for rel in ("bin/FoamCADCmd.exe", "Mod/Part/Part.pyd", "Mod/Part/PartGui.pyd"):
                Path(tree, rel).parent.mkdir(parents=True, exist_ok=True)
                Path(tree, rel).write_bytes(b"x")

            def run(command, env=None, **k):
                Path(env["FOAMCAD_PROBE_RESULT"]).write_text("OK   Part\n", encoding="utf-8")
                return mock.Mock(returncode=-1073741819)

            failures = locked_build.import_probe(tree, {}, run=run)
        self.assertEqual(len(failures), 1)
        self.assertIn("1 of 2 modules reported", failures[0])


if __name__ == "__main__":
    unittest.main()
