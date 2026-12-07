# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1632: a fail-fast (0xC0000409) that bypasses every in-process handler
still leaves a dump, written by the attached supervisor."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Distribution"))

import crash_supervisor  # noqa: E402


class TestFatalClassification(unittest.TestCase):
    def test_fail_fast_codes_are_fatal_on_first_chance(self):
        for code in (0xC0000409, 0xC0000374, 0xC0000602):
            self.assertTrue(crash_supervisor.is_fatal(code, True))

    def test_ordinary_first_chance_exceptions_are_not(self):
        self.assertFalse(crash_supervisor.is_fatal(0xC0000005, True))  # may be handled by the app
        self.assertFalse(crash_supervisor.is_fatal(0xE06D7363, True))  # C++ throw, may be caught

    def test_second_chance_nt_error_is_fatal(self):
        self.assertTrue(crash_supervisor.is_fatal(0xC0000005, False))


class TestSehTranslatorGuard(unittest.TestCase):
    """BUG-1761/1762/1750: the SE translator must not throw out of a faulting foreign (Qt/Python/OCCT) frame."""

    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[4]
        cls.source = (root / "src" / "App" / "Application.cpp").read_text(encoding="utf-8", errors="replace")
        start = cls.source.index("void my_se_translator_filter")
        cls.body = cls.source[start:start + 3000]

    def test_translator_checks_the_faulting_module_before_throwing(self):
        self.assertIn("faultIsInEHaModule(pExp)", self.body)
        self.assertLess(self.body.index("faultIsInEHaModule"), self.body.index("throw"))

    def test_foreign_fault_ends_the_process_without_the_console(self):
        # BUG-1750 (SOAK): returning let a catch (...) in an /EHa frame swallow the raw SEH exception and unwind
        # the foreign frames anyway (Test/soak_seh_foreign_fault_check.py); the guard must end the process.
        guard = self.body[:self.body.index("switch (code)")]
        self.assertNotIn("return;", guard)
        self.assertIn("endForForeignFault(code, pExp)", guard)
        self.assertNotIn("Console().", guard)  # Console posts through QCoreApplication::postEvent's mutex
        end = self.source[self.source.index("static void endForForeignFault"):][:900]
        self.assertIn("SetUnhandledExceptionFilter", end)  # the crash handler writes the dump
        self.assertIn("RaiseFailFastException", end)  # no handler (FoamCADCmd): fail fast, as abort() does

    def test_occt_toolkits_count_as_unwindable(self):
        body = self.source[self.source.index("static bool faultIsInEHaModule"):][:1500]
        self.assertIn("occt[0] == 'T' && occt[1] == 'K'", body)  # TKernel.dll ..., not tk86t.dll

    def test_every_thread_after_init_gets_the_translator(self):
        # BUG-2528: _set_se_translator is per thread; worker/QThread/Python threads need it too.
        main = self.source[self.source.index('extern "C" BOOL WINAPI DllMain'):][:400]
        self.assertIn("DLL_THREAD_ATTACH", main)
        self.assertIn("seTranslatorInstalled.load", main)
        self.assertIn("_set_se_translator(my_se_translator_filter)", main)
        init = self.source[self.source.index("void Application::init(int argc"):][:1500]
        self.assertLess(init.index("_set_se_translator(my_se_translator_filter)"),
                        init.index("seTranslatorInstalled.store(true"))

    def test_only_foamcad_modules_count_as_unwindable(self):
        self.assertIn('"foamcad"', self.source)
        self.assertIn("Mod", self.source[self.source.index("faultIsInEHaModule"):][:2500])


@unittest.skipUnless(os.name == "nt", "Windows debug API")
class TestSupervisedFailFast(unittest.TestCase):
    def test_abort_leaves_a_dump_with_the_fail_fast_code(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(crash_supervisor.selftest(Path(folder)), 0)


if __name__ == "__main__":
    unittest.main()
