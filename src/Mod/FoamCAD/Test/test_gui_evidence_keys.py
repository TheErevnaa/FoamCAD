# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2553 round 9: gui_evidence records and drops operating-system keys no check sent, and calls such a session
INCONCLUSIVE (rerun required), never PASS.

The guard is pure Python (`gui_evidence._KEY_GUARD`, embedded in the driver); these tests run it on plain values: a
QTest key has native scan code and virtual key 0, a key from the operating system has a native code.
"""
import ast
import inspect
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Distribution"))
import gui_evidence as ge  # noqa: E402

GUARD = {}
exec(compile(ge._KEY_GUARD, "_KEY_GUARD", "exec"), GUARD)  # noqa: S102 - the driver's own source
ForeignKeys, declares_real_keys = GUARD["ForeignKeys"], GUARD["declares_real_keys"]

OS_S = dict(key=83, text="s", scan=31, vk=83)  # the stray 's' of BUG-2553, as Windows delivers it


class Declaration(unittest.TestCase):
    def test_module_flag_declares_real_keys(self):
        self.assertTrue(declares_real_keys('"""doc"""\nimport os\nGUI_EVIDENCE_REAL_KEYS = True\n'))
        self.assertTrue(declares_real_keys("GUI_EVIDENCE_REAL_KEYS=True  # keybd_event Esc\n"))

    def test_anything_else_does_not(self):
        for source in ("", "GUI_EVIDENCE_REAL_KEYS = False\n", "# GUI_EVIDENCE_REAL_KEYS = True\n",
                       "    GUI_EVIDENCE_REAL_KEYS = True\n", "x = 'GUI_EVIDENCE_REAL_KEYS = True'\n", None):
            self.assertFalse(declares_real_keys(source), source)

    def test_the_real_input_check_declares_it(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "w3_pending_cancel_gui_check.py"), encoding="utf-8") as handle:
            self.assertTrue(declares_real_keys(handle.read()))


class Filter(unittest.TestCase):
    def test_qtest_keys_pass_untouched(self):
        guard = ForeignKeys()
        guard.start("check.py", "")
        for kind in ("override", "press", "release"):
            self.assertFalse(guard.decide(kind, 53, "5", 0, 0, 100))
        self.assertEqual((guard.foreign_count, guard.dropped_events, guard.expected), (0, 0, 0))

    def test_an_os_key_is_dropped_everywhere_and_recorded_once(self):
        guard = ForeignKeys()
        guard.start("bug2553_pull_typing_gui_check.py", "")
        # one key event offered to the line edit, the spin box and the dock (propagation), with its override first
        drops = [guard.decide(kind, OS_S["key"], "s", OS_S["scan"], OS_S["vk"], 777, 1.5, "QLineEdit/edit", "Main/")
                 for kind in ("override", "override", "press", "press", "press", "release")]
        self.assertEqual(drops, [True] * 6)
        self.assertEqual(guard.foreign_count, 1)
        self.assertEqual(guard.dropped_events, 6)
        entry = guard.foreign[0]
        self.assertEqual((entry["text"], entry["scan"], entry["script"], entry["focus"], entry["window"], entry["t"]),
                         ("s", 31, "bug2553_pull_typing_gui_check.py", "QLineEdit/edit", "Main/", 1.5))
        guard.decide("press", OS_S["key"], "s", OS_S["scan"], OS_S["vk"], 900)  # the same key again, later
        self.assertEqual(guard.foreign_count, 2)

    def test_injected_key_with_virtual_key_only_counts(self):
        # keybd_event / SendInput with scan code 0 still carries the virtual key
        guard = ForeignKeys()
        self.assertTrue(guard.decide("press", 0x1000000, "", 0, 0x1B, 5))
        self.assertEqual(guard.foreign_count, 1)
        self.assertEqual(guard.foreign[0]["script"], "")  # between checks

    def test_a_declaring_check_gets_its_keys(self):
        guard = ForeignKeys()
        guard.start("w3_pending_cancel_gui_check.py", "GUI_EVIDENCE_REAL_KEYS = True\n")
        self.assertFalse(guard.decide("override", 0x1000000, "", 1, 0x1B, 9))
        self.assertFalse(guard.decide("press", 0x1000000, "", 1, 0x1B, 9))
        self.assertFalse(guard.decide("press", 0x1000000, "", 1, 0x1B, 9))
        self.assertEqual((guard.expected, guard.foreign_count, guard.dropped_events), (1, 0, 0))
        guard.stop()  # the next check did not declare: the same kind of key is foreign again
        guard.start("next_check.py", "")
        self.assertTrue(guard.decide("press", 0x1000000, "", 1, 0x1B, 10))
        self.assertEqual(guard.foreign_count, 1)

    def test_session_wide_opt_in(self):
        guard = ForeignKeys(expected_all=True)
        guard.start("any.py", "")
        self.assertFalse(guard.decide("press", **dict(OS_S, stamp=1)))
        self.assertEqual((guard.expected, guard.foreign_count), (1, 0))

    def test_record_is_bounded_but_the_count_is_not(self):
        guard = ForeignKeys()
        for stamp in range(ForeignKeys.LIMIT + 50):
            guard.decide("press", **dict(OS_S, stamp=stamp))
        self.assertEqual(guard.foreign_count, ForeignKeys.LIMIT + 50)
        self.assertEqual(len(guard.foreign), ForeignKeys.LIMIT)
        self.assertEqual(guard.summary("dropping")["foreign_count"], ForeignKeys.LIMIT + 50)


class Verdict(unittest.TestCase):
    def test_clean_sessions_keep_their_result(self):
        clean = {"mode": "dropping", "foreign_count": 0, "foreign": [], "expected": 3}
        self.assertEqual(ge.os_key_verdict(True, clean), ("PASS", ""))
        self.assertEqual(ge.os_key_verdict(False, clean), ("FAIL", ""))

    def test_foreign_keys_make_it_inconclusive_never_pass(self):
        guard = ForeignKeys()
        guard.start("bug2553_pull_typing_gui_check.py", "")
        guard.decide("press", **dict(OS_S, stamp=1, focus="QLineEdit/qt_spinbox_lineedit"))
        for ok in (True, False):
            verdict, reason = ge.os_key_verdict(ok, guard.summary("dropping"))
            self.assertEqual(verdict, "INCONCLUSIVE")
            self.assertIn("rerun required", reason)
            self.assertIn("bug2553_pull_typing_gui_check.py", reason)
            self.assertIn("qt_spinbox_lineedit", reason)

    def test_no_guard_record_is_inconclusive(self):
        for record in (None, {}, {"mode": "", "error": "Traceback ..."}):
            self.assertEqual(ge.os_key_verdict(True, record)[0], "INCONCLUSIVE")

    def test_the_result_reports_its_verdict(self):
        result = ge.GuiSessionResult(ok=False, returncode=0, timed_out=False, verdict="INCONCLUSIVE")
        self.assertEqual(result.to_dict()["verdict"], "INCONCLUSIVE")
        self.assertEqual(ge.GuiSessionResult(ok=True, returncode=0, timed_out=False).to_dict()["verdict"], "PASS")


class Driver(unittest.TestCase):
    def test_the_driver_embeds_the_guard_and_parses(self):
        ast.parse(ge._DRIVER)
        self.assertNotIn("@KEY_GUARD@", ge._DRIVER)
        self.assertIn("class ForeignKeys", ge._DRIVER)
        self.assertIn("installEventFilter", ge._DRIVER)
        self.assertIn('session["os_keys"] = _key_record()', ge._DRIVER)
        self.assertIn(ge.ENV_REAL_KEYS, ge._DRIVER)


class RerunSkips(unittest.TestCase):
    """open-190 M-1: a check that printed "SKIPPED ... rerun" was recorded PASS (regions_list r2/r4/r5/r7)."""

    CLEAN = {"mode": "dropping", "foreign_count": 0}

    def session(self, *outputs):
        return {"os_keys": self.CLEAN, "records": [{"script": "c%d.py" % i, "output": text}
                                                   for i, text in enumerate(outputs)]}

    def test_a_check_asking_for_a_rerun_is_inconclusive_not_pass(self):
        out = ("  [PASS] R3 one undo step\n  [SKIP] window not active: R4 double-click\n"
               "REGIONS LIST GUI CHECK: SKIPPED (1, window not active; rerun)\n")
        verdict, why = ge.session_verdict(True, self.session(out))
        self.assertEqual(verdict, "INCONCLUSIVE")
        self.assertIn("c0.py", why)

    def test_a_skip_for_an_absent_fixture_stays_pass(self):
        out = "[PASS] box round trip\n[SKIP] pavilion STEP absent: a grid of boxes stands in\n"
        self.assertEqual(ge.session_verdict(True, self.session(out)), ("PASS", ""))

    def test_a_failure_stays_fail_even_with_a_rerun_skip(self):
        out = "[FAIL] R6 menu\nCHECK: SKIPPED (1; rerun)\n"
        self.assertEqual(ge.session_verdict(False, self.session(out))[0], "FAIL")

    def test_foreign_keys_still_win(self):
        session = self.session("[PASS] x\n")
        session["os_keys"] = {"mode": "dropping", "foreign_count": 2, "foreign": [{"key": 32}]}
        self.assertEqual(ge.session_verdict(True, session)[0], "INCONCLUSIVE")

    def test_clean_pass_is_pass(self):
        self.assertEqual(ge.session_verdict(True, self.session("[PASS] a\n", "[PASS] b\n")), ("PASS", ""))

    def test_the_driver_fails_a_script_that_exits_non_zero(self):
        # rc != 0 without SKIPPED is a FAIL: the driver turns SystemExit(code != 0) into a failed record
        self.assertIn("record[\"ok\"] = (exc.code in (0, None))", ge._DRIVER)
        self.assertEqual(ge.session_verdict(False, self.session("[PASS] a\n")), ("FAIL", ""))


class CrashFileCopy(unittest.TestCase):
    """A crash dump still being written (WinError 32) is retried, then skipped; it never ends the session record."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.dir = Path(tempfile.mkdtemp())
        self.source, self.target = self.dir / "crash-1.dmp", self.dir / "kept" / "crash-1.dmp"
        self.source.write_bytes(b"MDMP")
        self.target.parent.mkdir()
        self.real_copy = ge.shutil.copy2

    def tearDown(self):
        ge.shutil.copy2 = self.real_copy
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def busy(self, times):
        calls = []

        def copy2(src, dst):
            calls.append(src)
            if len(calls) <= times:
                raise PermissionError(32, "The process cannot access the file because it is being used by another process")
            return self.real_copy(src, dst)
        ge.shutil.copy2 = copy2
        return calls

    def test_a_dump_freed_after_a_retry_is_kept(self):
        calls = self.busy(2)
        self.assertTrue(ge.keep_crash_file(self.source, self.target, attempts=5, delay=0))
        self.assertEqual((len(calls), self.target.read_bytes()), (3, b"MDMP"))

    def test_a_dump_that_stays_locked_is_skipped_without_raising(self):
        calls = self.busy(99)
        self.assertFalse(ge.keep_crash_file(self.source, self.target, attempts=3, delay=0))
        self.assertEqual(len(calls), 3)
        self.assertFalse(self.target.exists())

    def test_the_session_uses_the_guarded_copy(self):
        source = inspect.getsource(ge._session_once)
        self.assertIn("keep_crash_file(item, target)", source)
        self.assertNotIn("shutil.copy2", source)


if __name__ == "__main__":
    unittest.main()
