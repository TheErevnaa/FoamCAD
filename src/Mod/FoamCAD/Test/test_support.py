# SPDX-License-Identifier: LGPL-2.1-or-later
"""Crash diagnostics (FC1 / WP-A5).

A crash reporter runs exactly when nothing else works, so the one thing it must
never do is add a second failure to the first. These tests are mostly about
that: the hook writes a report, and it calls the chained hook whatever happens
— including when writing the report is what fails.

The other half is the report's verdict. It leads with libraries that loaded
from outside the installation, because that is the failure this distribution
actually shipped: a global PySide6 shadowing the bundled one, failing with a
message that named neither. See diagnostics.py.

Runs without FoamCAD: `Environment` is plain data.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.support import (  # noqa: E402
    Environment,
    Library,
    build_environment,
    crash_report_path,
    default_install_roots,
    install_excepthook,
    make_excepthook,
    probe_libraries,
    render_report,
)

INSTALL = os.path.join("C:", os.sep, "Program Files", "FoamCAD")


def env(**kw) -> Environment:
    base = dict(
        version="0.1.0",
        build_revision="abc1234",
        python="3.11.14",
        platform="Windows-11",
        install_roots=(INSTALL,),
        profile="standard",
        mode="standard",
    )
    base.update(kw)
    return Environment(**base)


def bundled(name="PySide6", version="6.8.3", build="6.8.3"):
    return Library(
        name=name,
        runtime_version=version,
        build_version=build,
        location=os.path.join(INSTALL, "lib", "site-packages", name),
    )


def foreign(name="PySide6", version="6.9.2", build="6.8.3"):
    return Library(
        name=name,
        runtime_version=version,
        build_version=build,
        location=os.path.join("C:", os.sep, "Users", "kiran", "Roaming", name),
    )


class TestForeignLibraryDetection(unittest.TestCase):
    """The bug this reporter exists for."""

    def test_a_library_inside_the_installation_is_not_foreign(self):
        self.assertEqual(env(libraries=(bundled(),)).foreign, ())

    def test_a_library_outside_the_installation_is_foreign(self):
        found = env(libraries=(foreign(),)).foreign
        self.assertEqual([lib.name for lib in found], ["PySide6"])

    def test_an_unknown_location_is_not_reported_as_foreign(self):
        """An unknown is not a failure — the same rule the reconciler follows.
        Claiming a library is misplaced because we could not tell where it came
        from would send readers hunting for a problem that may not exist."""
        self.assertEqual(env(libraries=(Library("PySide6", "6.8.3"),)).foreign, ())

    def test_without_an_install_root_nothing_is_foreign(self):
        report = Environment(install_roots=(), libraries=(foreign(),))
        self.assertEqual(report.foreign, ())

    def test_a_subdirectory_of_the_install_root_is_not_foreign(self):
        deep = Library(
            "OCCT", "7.8.1", location=os.path.join(INSTALL, "lib", "occt", "x")
        )
        self.assertEqual(env(libraries=(deep,)).foreign, ())

    def test_a_sibling_directory_is_not_mistaken_for_the_install_root(self):
        """`startswith` on a bare prefix would call C:\\Program Files\\FoamCAD-old
        part of C:\\Program Files\\FoamCAD."""
        sibling = Library("Qt", "6.8.3", location=INSTALL + "-old")
        self.assertEqual([lib.name for lib in env(libraries=(sibling,)).foreign], ["Qt"])

    def test_a_library_under_any_root_is_not_foreign(self):
        """An installation spans more than one directory: the executable's home
        and the Python prefix its site-packages sit under. Checking one root
        reported the *bundled* PySide6 as foreign on every build-tree run —
        found by running the reporter for real, not by unit test."""
        other = os.path.join("D:", os.sep, "env", "Lib", "site-packages")
        report = env(
            install_roots=(INSTALL, other),
            libraries=(Library("PySide6", "6.8.3", location=os.path.join(other, "PySide6")),),
        )
        self.assertEqual(report.foreign, ())

    def test_a_library_outside_every_root_is_still_foreign(self):
        """The extra roots must not blunt the check the reporter exists for."""
        other = os.path.join("D:", os.sep, "env", "Lib", "site-packages")
        report = env(install_roots=(INSTALL, other), libraries=(foreign(),))
        self.assertEqual([lib.name for lib in report.foreign], ["PySide6"])

    def test_an_empty_root_is_ignored_rather_than_matching_everything(self):
        """normpath("") is ".", which would silently make every relative path
        look installed."""
        report = env(install_roots=("", INSTALL), libraries=(foreign(),))
        self.assertEqual([lib.name for lib in report.foreign], ["PySide6"])


class TestVersionSkew(unittest.TestCase):
    def test_matching_versions_are_not_skewed(self):
        self.assertFalse(bundled().skewed)

    def test_differing_versions_are_skewed(self):
        self.assertTrue(foreign().skewed)

    def test_an_unknown_build_version_is_not_skew(self):
        self.assertFalse(Library("PySide6", "6.9.2", build_version="").skewed)


class TestReport(unittest.TestCase):
    def test_the_verdict_leads(self):
        """A report whose one useful line is on page two gets skimmed."""
        text = render_report(env(libraries=(foreign(),)), "2026-07-16T12:00:00", "boom")
        self.assertIn("LIKELY RELEVANT", text)
        self.assertLess(text.index("LIKELY RELEVANT"), text.index("Traceback"))

    def test_a_foreign_library_names_the_path(self):
        text = render_report(env(libraries=(foreign(),)), "t", "boom")
        self.assertIn("OUTSIDE this installation", text)
        self.assertIn(foreign().location, text)

    def test_a_clean_environment_has_no_verdict_section(self):
        text = render_report(env(libraries=(bundled(),)), "t", "boom")
        self.assertNotIn("LIKELY RELEVANT", text)

    def test_the_traceback_survives(self):
        text = render_report(env(), "t", "ZeroDivisionError: division by zero")
        self.assertIn("ZeroDivisionError: division by zero", text)

    def test_a_missing_log_file_is_stated_not_blank(self):
        self.assertIn("(none configured)", render_report(env(), "t", "x"))

    def test_skew_is_reported_even_when_the_library_is_bundled(self):
        """The binary's own config said PySide 6.9.2 while Qt was 6.8.3. That
        is worth surfacing even when nothing is shadowed."""
        text = render_report(
            env(libraries=(bundled(version="6.8.3", build="6.9.2"),)), "t", "x"
        )
        self.assertIn("LIKELY RELEVANT", text)
        self.assertIn("runtime 6.8.3 != build 6.9.2", text)


class TestReportPath(unittest.TestCase):
    def test_two_crashes_do_not_collide(self):
        first = crash_report_path("d", "2026-07-16T12:00:00", 111)
        second = crash_report_path("d", "2026-07-16T12:00:00", 222)
        self.assertNotEqual(first, second)

    def test_a_timestamp_cannot_escape_the_directory(self):
        """The timestamp is formatted by us, but it reaches a filename. A
        colon is illegal on Windows and a slash would be a path traversal."""
        path = crash_report_path("d", "2026/07/16T12:00:00", 1)
        self.assertNotIn(":", os.path.basename(path))
        self.assertEqual(os.path.dirname(path), "d")


class TestExceptHook(unittest.TestCase):
    """The chained hook is the product's real error handling. It must run."""

    def setUp(self):
        self.chained = []
        self.announced = []

    def hook(self, directory, writer=None):
        return make_excepthook(
            lambda: env(libraries=(foreign(),)),
            directory,
            chain=lambda *a: self.chained.append(a),
            clock=lambda: "2026-07-16T12-00-00",
            announce=self.announced.append,
            writer=writer,
        )

    def _boom(self):
        try:
            raise ValueError("boom")
        except ValueError:
            return sys.exc_info()

    def test_it_writes_a_report(self):
        with tempfile.TemporaryDirectory() as directory:
            self.hook(directory)(*self._boom())
            written = list(Path(directory).glob("crash-*.txt"))
            self.assertEqual(len(written), 1)
            text = written[0].read_text(encoding="utf-8")
            self.assertIn("boom", text)
            self.assertIn("LIKELY RELEVANT", text)

    def test_it_chains_to_the_previous_hook(self):
        with tempfile.TemporaryDirectory() as directory:
            self.hook(directory)(*self._boom())
        self.assertEqual(len(self.chained), 1)

    def test_it_still_chains_when_writing_the_report_fails(self):
        """The whole point. If the reporter breaks, the user must still see the
        error they actually came to report — ours must not replace theirs."""

        def explode(_path, _text):
            raise OSError("read-only filesystem")

        self.hook("nowhere", writer=explode)(*self._boom())
        self.assertEqual(len(self.chained), 1)
        self.assertEqual(self.announced, [])

    def test_it_announces_where_the_report_went(self):
        with tempfile.TemporaryDirectory() as directory:
            self.hook(directory)(*self._boom())
        self.assertEqual(len(self.announced), 1)
        self.assertIn("crash-", self.announced[0])

    def test_it_creates_the_directory_if_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            nested = os.path.join(directory, "Diagnostics", "crashes")
            self.hook(nested)(*self._boom())
            self.assertTrue(list(Path(nested).glob("crash-*.txt")))

    def test_it_still_chains_when_the_environment_cannot_be_built(self):
        """The environment is assembled at crash time, so it can fail at crash
        time — on a process already broken enough to be crashing."""

        def explode():
            raise RuntimeError("cannot read config")

        make_excepthook(
            explode,
            "nowhere",
            chain=lambda *a: self.chained.append(a),
            clock=lambda: "t",
        )(*self._boom())
        self.assertEqual(len(self.chained), 1)


# ===========================================================================
# Probing the running process
# ===========================================================================


CONFIG = {
    "PYSIDE_VERSION": "6.9.2",
    "QT_VERSION": "6.8.3",
    "PYTHON_VERSION": "3.11.14",
    "ExeName": "FoamCAD",
    "BuildVersionMajor": "0",
    "BuildVersionMinor": "1",
    "BuildVersionPoint": "0",
    "BuildVersionSuffix": "FC1-dev",
    "BuildRevision": "abc1234",
}


class _FakeCore:
    @staticmethod
    def qVersion():
        return "6.8.3"


class TestProbeLibraries(unittest.TestCase):
    def named(self, libraries, name):
        return next(lib for lib in libraries if lib.name == name)

    def test_it_does_not_import_anything(self):
        """The rule that makes this safe to call from Init.py, which runs on
        every console start and must not drag Qt in. It is also the only way
        the answer means anything: importing PySide6 to find out which PySide6
        would load makes the answer 'the one I just imported'."""
        before = set(sys.modules)
        probe_libraries(CONFIG, modules={})
        self.assertEqual(set(sys.modules) - before, set())

    def test_an_unloaded_library_reports_no_runtime_version(self):
        """Not loaded must not read as 'agrees with the build'."""
        pyside = self.named(probe_libraries(CONFIG, modules={}), "PySide6")
        self.assertEqual(pyside.runtime_version, "")
        self.assertEqual(pyside.build_version, "6.9.2")
        self.assertFalse(pyside.skewed)

    def test_a_loaded_library_reports_version_and_location(self):
        module = type("m", (), {"__version__": "6.8.3", "__file__": r"C:\x\PySide6\__init__.py"})
        pyside = self.named(
            probe_libraries(CONFIG, modules={"PySide6": module}), "PySide6"
        )
        self.assertEqual(pyside.runtime_version, "6.8.3")
        self.assertEqual(pyside.location, r"C:\x\PySide6")

    def test_it_catches_the_build_against_runtime_skew(self):
        """The real one. This build reports PYSIDE_VERSION 6.9.2 while Qt is
        6.8.3 — configured against the foreign PySide6 that Init.py now
        reorders away at runtime."""
        module = type("m", (), {"__version__": "6.8.3", "__file__": r"C:\x\PySide6\i.py"})
        pyside = self.named(
            probe_libraries(CONFIG, modules={"PySide6": module}), "PySide6"
        )
        self.assertTrue(pyside.skewed)

    def test_qt_version_comes_from_the_loaded_binding(self):
        qt = self.named(
            probe_libraries(CONFIG, modules={"PySide6.QtCore": _FakeCore}), "Qt"
        )
        self.assertEqual(qt.runtime_version, "6.8.3")
        self.assertFalse(qt.skewed)

    def test_a_probe_that_raises_does_not_crash_the_crash(self):
        class Broken:
            @staticmethod
            def qVersion():
                raise RuntimeError("Qt is not usable")

        qt = self.named(
            probe_libraries(CONFIG, modules={"PySide6.QtCore": Broken}), "Qt"
        )
        self.assertEqual(qt.runtime_version, "")


class TestDefaultInstallRoots(unittest.TestCase):
    def test_it_includes_the_python_prefix(self):
        """Where a bundled PySide6 actually lives."""
        self.assertIn(sys.prefix, default_install_roots())

    def test_it_keeps_the_callers_root_first(self):
        roots = default_install_roots(("N:\\FoamCAD",))
        self.assertEqual(roots[0], "N:\\FoamCAD")

    def test_it_does_not_repeat_a_root(self):
        roots = default_install_roots((sys.prefix,))
        normalised = [os.path.normcase(os.path.normpath(r)) for r in roots]
        self.assertEqual(len(normalised), len(set(normalised)))


class TestBuildEnvironment(unittest.TestCase):
    def test_it_composes_the_version_from_config(self):
        self.assertEqual(build_environment(CONFIG).version, "0.1.0-FC1-dev")

    def test_it_carries_the_build_revision(self):
        self.assertEqual(build_environment(CONFIG).build_revision, "abc1234")

    def test_a_missing_suffix_does_not_leave_a_dangling_dash(self):
        config = dict(CONFIG, BuildVersionSuffix="")
        self.assertEqual(build_environment(config).version, "0.1.0")


class _Hooks:
    """Stand-in for `sys`, so tests never touch the real excepthook."""

    def __init__(self):
        self.excepthook = self._original

    @staticmethod
    def _original(*_a):
        return "original"


class TestInstallExceptHook(unittest.TestCase):
    def test_it_installs_and_chains(self):
        hooks = _Hooks()
        install_excepthook(CONFIG, "d", hooks=hooks)
        self.assertIsNot(hooks.excepthook, _Hooks._original)
        self.assertTrue(hooks.excepthook.__foamcad_crash_reporter__)

    def test_it_is_idempotent(self):
        """FoamCAD may exec Init.py more than once. Chaining to ourselves would
        write a report per re-exec and then recurse."""
        hooks = _Hooks()
        install_excepthook(CONFIG, "d", hooks=hooks)
        first = hooks.excepthook
        install_excepthook(CONFIG, "d", hooks=hooks)
        self.assertIs(hooks.excepthook, first)


class TestFaultLogCap(unittest.TestCase):
    """BUG-2165: one session must not grow fault.log without bound."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.log = os.path.join(self._tmp.name, "fault.log")
        self.handle = open(self.log, "a", encoding="utf-8")
        self.disabled = []

    def tearDown(self):
        self.handle.close()
        self._tmp.cleanup()

    def _watch(self, sizes):
        """Run the watcher; the log grows to each of `sizes` before each check."""
        from foamcad.support.diagnostics import watch_fault_log

        def sleep(_interval):
            if not sizes:
                raise SystemExit  # ends the thread: the watcher never stopped
            self.handle.write("x" * (sizes.pop(0) - os.path.getsize(self.log)))
            self.handle.flush()

        watch_fault_log(self.handle, self.log, lambda: self.disabled.append(True),
                        cap=100, sleep=sleep).join(5)

    def test_logging_stops_once_the_log_passes_the_cap(self):
        self._watch([50, 90, 150])
        self.assertEqual(self.disabled, [True])
        with open(self.log, encoding="utf-8") as handle:
            self.assertIn("native fault logging stopped", handle.read())

    def test_a_log_under_the_cap_is_left_alone(self):
        self._watch([50, 90, 100])
        self.assertEqual(self.disabled, [])


class TestFaultLogRotation(unittest.TestCase):
    """BUG-102: a launch past the size limit must not wipe the old log."""

    def setUp(self):
        from foamcad.support.diagnostics import open_fault_log

        self.open = open_fault_log
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.log = os.path.join(self.dir, "fault.log")
        self.old = os.path.join(self.dir, "fault.log.1")

    def tearDown(self):
        self._tmp.cleanup()

    def _seed(self, text):
        with open(self.log, "w", encoding="utf-8") as handle:
            handle.write(text)

    def _read(self, path):
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def test_a_small_log_is_appended_to(self):
        self._seed("pid=1 crash\n")
        with self.open(self.dir, limit=100) as handle:
            handle.write("pid=2 start\n")
        self.assertEqual(self._read(self.log), "pid=1 crash\npid=2 start\n")
        self.assertFalse(os.path.exists(self.old))

    def test_a_large_log_is_kept_as_fault_log_1(self):
        self._seed("pid=1 crash\n" * 20)
        with self.open(self.dir, limit=100) as handle:
            handle.write("pid=2 start\n")
        self.assertEqual(self._read(self.old), "pid=1 crash\n" * 20)
        self.assertEqual(self._read(self.log), "pid=2 start\n")

    def test_rotation_works_while_another_process_holds_the_log(self):
        self._seed("x" * 200)
        other = open(self.log, "a", encoding="utf-8")  # another FoamCAD process
        try:
            with self.open(self.dir, limit=100) as handle:
                handle.write("new\n")
            other.write("other\n")
            other.flush()
        finally:
            other.close()
        self.assertEqual(self._read(self.old), "x" * 200)
        self.assertEqual(self._read(self.log), "new\nother\n")

    def test_only_one_rotation_is_kept(self):
        self._seed("first" * 50)
        self.open(self.dir, limit=100).close()
        self._seed("second" * 50)
        self.open(self.dir, limit=100).close()
        self.assertEqual(self._read(self.old), "second" * 50)
        self.assertEqual(sorted(os.listdir(self.dir)), ["fault.log", "fault.log.1"])

    def test_a_failed_copy_truncates_nothing(self):
        self._seed("y" * 200)
        os.makedirs(self.old)  # copyfile onto a directory raises OSError
        self.open(self.dir, limit=100).close()
        self.assertEqual(self._read(self.log), "y" * 200)

    def test_the_directory_is_created(self):
        nested = os.path.join(self.dir, "Diagnostics")
        self.open(nested).close()
        self.assertTrue(os.path.isfile(os.path.join(nested, "fault.log")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
