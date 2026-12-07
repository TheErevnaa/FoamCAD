# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2238: gui_evidence.py runs sessions in an isolated, seeded, removable profile; the real one is only read."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Distribution"))
import gui_evidence as ge  # noqa: E402


class IsolatedProfile(unittest.TestCase):
    def test_seed_copy_leaves_source_untouched_and_removal_is_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "APPDATA" / "FoamCAD" / "v0-10"
            (real / "Recovery").mkdir(parents=True)
            (real / "user.cfg").write_text("<cfg/>", encoding="utf-8")
            (real / "Recovery" / "keep.txt").write_text("x", encoding="utf-8")
            scratch = Path(tmp) / "foamcad-gui-abc"
            profile, seeded = ge.make_isolated_profile(scratch, real)
            self.assertEqual(seeded, ["user.cfg"])
            self.assertEqual((profile / "user.cfg").read_text(encoding="utf-8"), "<cfg/>")
            self.assertFalse((profile / "Recovery").exists())
            (profile / "Recovery").mkdir()
            self.assertTrue(ge.remove_profile(profile))
            self.assertFalse(profile.exists())
            self.assertTrue((real / "Recovery" / "keep.txt").is_file())      # the real profile is untouched
            self.assertTrue((real / "user.cfg").is_file())

    def test_remove_refuses_foreign_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            victim = Path(tmp) / "profile"
            victim.mkdir()
            self.assertFalse(ge.remove_profile(victim))
            self.assertTrue(victim.exists())

    def test_sessions_seed_from_the_versioned_profile_not_the_live_one(self):  # BUG-4060
        import inspect
        source = inspect.getsource(ge._session_once)
        self.assertIn("make_isolated_profile(scratch, VERSIONED_PROFILE)", source)
        self.assertFalse(hasattr(ge, "real_profile_dir"))
        with tempfile.TemporaryDirectory() as tmp:
            profile, seeded = ge.make_isolated_profile(Path(tmp) / "foamcad-gui-x", ge.VERSIONED_PROFILE)
            self.assertEqual(seeded, ["user.cfg", "system.cfg"])
            self.assertEqual((profile / "user.cfg").read_bytes(), (ge.VERSIONED_PROFILE / "user.cfg").read_bytes())
        self.assertEqual(len(ge.seed_digest(ge.VERSIONED_PROFILE)), 16)
        self.assertNotEqual(ge.seed_digest(ge.VERSIONED_PROFILE), ge.seed_digest(None))

    def test_the_versioned_profile_is_well_formed_and_impersonal(self):  # BUG-4060
        import re
        import xml.dom.minidom
        for name in ("user.cfg", "system.cfg"):
            text = (ge.VERSIONED_PROFILE / name).read_text(encoding="utf-8")
            xml.dom.minidom.parseString(text.encode("utf-8"))
            self.assertIsNone(re.search(r">\s*(?:[A-Za-z]:[\\/]|\\\\\w)", text), name)  # no absolute or UNC path
            self.assertNotRegex(text, r'Name="MRU[0-9]+">[^<]*[.][a-zA-Z]+<')  # no recent files
            self.assertNotIn("Users", re.sub(r'Name="UserSchema"', "", text))


class SessionLength(unittest.TestCase):
    """BUG-2402: one --timeout 3600 session held the machine-wide GUI lock for most of an hour and a queued runner
    gave up after 1800 s. The runner refuses a session longer than MAX_TIMEOUT_S before it takes the lock."""

    def test_a_long_session_is_refused_before_the_lock(self):
        from unittest import mock
        with mock.patch.object(ge.dirlock, "acquire") as acquire, mock.patch.object(ge, "run_gui_session"), \
                mock.patch("sys.stderr"):
            with self.assertRaises(SystemExit) as raised:
                ge.main(["--script", "Test/x_check.py", "--timeout", "3600", "--skip-build-check"])
        self.assertEqual(raised.exception.code, 2)
        acquire.assert_not_called()

    def test_the_bound_is_900_s(self):
        self.assertEqual(ge.MAX_TIMEOUT_S, 900)


class StartupMemoryFailure(unittest.TestCase):
    """BUG-3196: a session that died while FoamCAD started, for want of memory, is run again once; a second such
    death is INCONCLUSIVE with the reason, never a check failure without one."""

    STDERR = ("Error in FoamGuiInit.py: Not enough memory available\nSEH exception (3221225477) at "
              "nvoglv64.dll+0x76ea62 in a module that cannot unwind it; the process ends through the crash handler")

    def died(self, stderr=STDERR):
        return ge.GuiSessionResult(ok=False, returncode=3221225477, timed_out=False, stderr_tail=stderr,
                                   session={"elapsed_seconds": 7.5},
                                   reason="the GUI session produced no record at x (returncode=3221225477)")

    def ran(self):
        return ge.GuiSessionResult(ok=True, returncode=0, timed_out=False, verdict="PASS",
                                   session={"records": [{"ok": True, "passes": 3, "failures": 0}], "run_token": "t"})

    def test_only_a_recordless_death_with_a_memory_error_counts(self):
        self.assertTrue(ge.startup_memory_failure(self.died()))
        self.assertFalse(ge.startup_memory_failure(self.died("SEH exception at nvoglv64.dll")))
        self.assertFalse(ge.startup_memory_failure(self.ran()))
        failed_check = self.ran()
        failed_check.ok, failed_check.stderr_tail = False, "Not enough memory available"
        self.assertFalse(ge.startup_memory_failure(failed_check))   # the checks ran: their record decides

    def test_a_startup_death_is_run_again_once(self):
        from unittest import mock
        with mock.patch.object(ge, "_session_once", side_effect=[self.died(), self.ran()]) as once, \
                mock.patch.object(ge.time, "sleep") as sleep, mock.patch("sys.stderr"):
            result = ge.run_gui_session(Path("."), [Path("x_check.py")], timeout=60)
        self.assertEqual(once.call_count, 2)
        sleep.assert_called_once_with(ge.STARTUP_RETRY_WAIT_S)
        self.assertTrue(result.ok)
        self.assertIn("Not enough memory", result.session["startup_retries"][0])

    def test_two_startup_deaths_are_inconclusive_with_the_reason(self):
        from unittest import mock
        with mock.patch.object(ge, "_session_once", side_effect=[self.died(), self.died()]) as once, \
                mock.patch.object(ge.time, "sleep"), mock.patch("sys.stderr"):
            result = ge.run_gui_session(Path("."), [Path("x_check.py")])
        self.assertEqual(once.call_count, 2)
        self.assertFalse(result.ok)
        self.assertEqual(result.verdict, "INCONCLUSIVE")
        self.assertIn("not enough memory", result.reason)
        self.assertIn("rerun", result.reason)


class BuildRevisions(unittest.TestCase):
    """BUG-4063: after locked_build.py FoamCAD the exe still carries the BuildRevision of the last CMake configure; the
    record names the revision the module copies were built from, the exe's own stamp and the checkout's HEAD."""

    def exe_with_manifest(self, tmp, manifest):
        import json
        exe = Path(tmp) / "build" / "bin" / "FoamCAD.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("")
        module = Path(tmp) / "build" / "Mod" / "FoamCAD"
        module.mkdir(parents=True)
        if manifest is not None:
            (module / ".build_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return exe

    def test_the_manifest_revision_is_the_build_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.exe_with_manifest(tmp, {"source_revision": "1cdc81ad5e" + "f" * 30, "source_dirty": False,
                                               "identical_to_src": True, "tree_digest": "d" * 64})
            out = ge.build_revisions(Path(tmp), exe, "a0a5a8d545", git=lambda *a: "1cdc81ad5e" + "f" * 30)
        self.assertEqual(out["build_revision"], "1cdc81ad5e")
        self.assertEqual(out["binary_revision"], "a0a5a8d545")
        self.assertEqual(out["source_head"], "1cdc81ad5e")
        self.assertEqual(out["build_manifest"]["source_revision"][:10], "1cdc81ad5e")
        self.assertTrue(out["build_manifest"]["identical_to_src"])

    def test_a_dirty_build_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.exe_with_manifest(tmp, {"source_revision": "1cdc81ad5e", "source_dirty": True})
            out = ge.build_revisions(Path(tmp), exe, "a0a5a8d545", git=lambda *a: "")
        self.assertEqual(out["build_revision"], "1cdc81ad5e+dirty")

    def test_without_a_manifest_the_binary_stamp_stays(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.exe_with_manifest(tmp, None)
            out = ge.build_revisions(Path(tmp), exe, "a0a5a8d545", git=lambda *a: "")
        self.assertEqual((out["build_revision"], out["binary_revision"], out["build_manifest"]),
                         ("a0a5a8d545", "a0a5a8d545", {}))


if __name__ == "__main__":
    unittest.main()
