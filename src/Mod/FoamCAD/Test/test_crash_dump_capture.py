# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-100: FoamCAD.exe keeps a minidump of a native crash.

The live proof (crash a launched FoamCAD.exe, read its dump) is
``Distribution/crash_dump_evidence.py``. These tests pin the source contract
it depends on and the startup retention, in plain CPython.
"""
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from foamcad.support.diagnostics import CRASH_DUMP_KEEP, crash_dump_total, prune_crash_dumps  # noqa: E402

MAIN_GUI = HERE.parents[2] / "Main" / "MainGui.cpp"


class TestNativeCapture(unittest.TestCase):
    def setUp(self):
        self.source = MAIN_GUI.read_text(encoding="utf-8")

    def _filter_body(self):
        start = self.source.index("static LONG __stdcall MyCrashHandlerExceptionFilter")
        return self.source[start:self.source.index("\n}\n", start)]

    def test_unhandled_filter_dumps_before_the_stack_walker(self):
        # The StackWalker allocates and loads symbols; in a heap-corrupt process
        # it died before the stock code reached MiniDumpWriteDump.
        body = self._filter_body()
        self.assertLess(body.index("WriteFoamCADMiniDump(pEx"), body.index("MyStackWalker sw;"))

    def test_recursive_unhandled_fault_stops_before_allocating_or_dumping_again(self):
        # BUG-2141: the stack walker can fault too; re-entering it recursively
        # printed the same access violation about 90 times and could corrupt more state.
        body = self._filter_body()
        guard = body.index("InterlockedCompareExchange(&handling, 1, 0)")
        termination = body.index("TerminateProcess(GetCurrentProcess()")
        self.assertLess(guard, termination)
        self.assertLess(termination, body.index("WriteFoamCADMiniDump(pEx"))

    def test_heap_corruption_has_a_vectored_handler(self):
        # 0xC0000374 fails fast inside ntdll and never reaches the filter.
        self.assertIn("AddVectoredExceptionHandler(1, FoamCADHeapCorruptionHandler)", self.source)
        start = self.source.index("static LONG __stdcall FoamCADHeapCorruptionHandler")
        handler = self.source[start:self.source.index("\n}\n", start)]
        self.assertIn("0xC0000374", handler)
        self.assertIn("EXCEPTION_CONTINUE_SEARCH", handler)

    def test_dump_goes_to_diagnostics_with_pid_and_time(self):
        self.assertRegex(self.source, r'dmpfile \+= "Diagnostics";')
        self.assertIn(r"\\crash-%lu-%04u%02u%02uT%02u%02u%02u-%03u.dmp", self.source)
        self.assertIn('L"\\\\fault.log"', self.source)

    def test_handler_does_not_allocate(self):
        # Inside a corrupt heap: no std::string / new / Console in the writer.
        start = self.source.index("static void WriteFoamCADMiniDump")
        writer = self.source[start:self.source.index("\n}\n", start)]
        for forbidden in ("std::string", "std::wstring(", "new ", "Base::Console", "malloc"):
            self.assertNotIn(forbidden, writer)

    def test_stock_address_log_uses_a_pointer_format(self):
        self.assertNotRegex(self._filter_body(), re.escape('ExpAddress: 0x%8.8X'))


class TestPruneCrashDumps(unittest.TestCase):
    def _dumps(self, folder, count):
        paths = []
        for index in range(count):
            path = Path(folder) / ("crash-%d-20261001T1200%02d-000.dmp" % (100 + index, index))
            path.write_bytes(b"MDMP")
            stamp = time.time() - 1000 + index
            os.utime(path, (stamp, stamp))
            paths.append(path)
        return paths

    def test_keeps_the_newest(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = self._dumps(folder, 8)
            (Path(folder) / "fault.log").write_text("log")
            (Path(folder) / "crash-2026-10-01T11-39-02-81756.txt").write_text("report")
            removed = prune_crash_dumps(folder, 3)
            self.assertEqual(sorted(removed), sorted(str(p) for p in paths[:5]))
            left = sorted(os.listdir(folder))
            self.assertEqual(left, sorted([p.name for p in paths[5:]]
                                          + ["fault.log", "crash-2026-10-01T11-39-02-81756.txt"]))

    def test_pruned_dumps_stay_counted(self):
        # BUG-2074: the on-disk count stops at the retention limit; the recorded total does not
        with tempfile.TemporaryDirectory() as folder:
            self._dumps(folder, 8)
            (Path(folder) / "fault.log").write_text("*** FoamCAD pid=1 abort 0xC0000409: minidump written x\n")
            self.assertEqual(crash_dump_total(folder), 8)
            prune_crash_dumps(folder, 3)
            self.assertEqual(len(list(Path(folder).glob("crash-*.dmp"))), 3)
            self.assertEqual(crash_dump_total(folder), 8)
            self.assertEqual(prune_crash_dumps(folder, 3), [])
            self.assertEqual(crash_dump_total(folder), 8)
            self.assertEqual((Path(folder) / "fault.log").read_text().count("pruned crash dump"), 5)
        self.assertEqual(crash_dump_total(os.path.join(tempfile.gettempdir(), "no-such-foamcad-dir")), 0)

    def test_default_and_missing_folder(self):
        self.assertEqual(CRASH_DUMP_KEEP, 5)
        self.assertEqual(prune_crash_dumps(os.path.join(tempfile.gettempdir(), "no-such-foamcad-dir")), [])
        with tempfile.TemporaryDirectory() as folder:
            self._dumps(folder, 4)
            self.assertEqual(prune_crash_dumps(folder), [])

    def test_open_dump_is_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = self._dumps(folder, 3)
            with open(paths[0], "rb"):  # Windows refuses to delete an open file
                removed = prune_crash_dumps(folder, 1)
            self.assertNotIn(str(paths[0]), removed if os.name == "nt" else [])
            self.assertIn(str(paths[1]), removed)


if __name__ == "__main__":
    unittest.main()
