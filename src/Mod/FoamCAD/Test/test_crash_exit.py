"""BUG-2299: the GUI's crash filter must end the process, not hand it to Windows Error Reporting."""
import re
import unittest
from pathlib import Path

MAIN_GUI = Path(__file__).resolve().parents[3] / "Main" / "MainGui.cpp"


class TestCrashFilterEndsProcess(unittest.TestCase):
    def body(self):
        text = MAIN_GUI.read_text("utf-8", "replace")
        start = text.index("static LONG __stdcall MyCrashHandlerExceptionFilter")
        end = text.index("void InitMiniDumpWriter", start)
        return text[start:end]

    def test_filter_terminates_after_the_dump_and_stack(self):
        body = self.body()
        self.assertLess(body.index("WriteFoamCADMiniDump"), body.rindex("TerminateProcess"))
        self.assertLess(body.index("sw.ShowCallstack"), body.rindex("TerminateProcess"))

    def test_filter_never_falls_through_to_wer(self):
        body = self.body()
        code = re.sub(r"//[^\n]*", "", body)
        self.assertNotIn("return EXCEPTION_CONTINUE_SEARCH", code)

    def test_gpu_hints_still_exported(self):
        text = MAIN_GUI.read_text("utf-8", "replace")
        for name in ("NvOptimusEnablement", "AmdPowerXpressRequestHighPerformance"):
            self.assertIn(name, text)


MODULE = Path(__file__).resolve().parents[1]


class TestAccessViolationReachesTheFilter(unittest.TestCase):
    """W7 X47: an unhandled access violation must reach the crash filter (exit 0xC0000005), not abort()."""

    def test_sigsegv_reset_to_default_before_faulthandler(self):
        # Application::init's SIGSEGV handler throws from the CRT filter -> terminate -> abort (exit 3).
        text = (MODULE / "Init.py").read_text("utf-8")
        reset = text.index("_signal.signal(_signal.SIGSEGV, _signal.SIG_DFL)")
        self.assertLess(reset, text.index("_faulthandler.enable("))

    def test_native_check_crashes_natively(self):
        # ctypes.string_at(0) is SEH-wrapped on Windows: it raises OSError and never crashes the process.
        text = (MODULE / "Test" / "bug2299_crash_exit_check.py").read_text("utf-8")
        crash = text[text.index("CRASH = "):text.index("def close_politely")]
        self.assertIn("faulthandler._read_null", crash)
        self.assertNotIn("ctypes", crash)


if __name__ == "__main__":
    unittest.main()
