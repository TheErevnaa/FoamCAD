# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4446: OCCT HLR reads one int past a full row of its malloc'd rejection table; Part pads TKHLR's malloc.

The live proof is ``p27s11b_r19_hlr_pad_check.py`` (FoamCADCmd): with every TKHLR block ending on a no-access
page the R27 plate's iso view faults at TKHLR+0x21a66 exactly as R27 did, and with Part's 16-byte pad it draws
every edge. These tests hold the pieces that plain CPython can see.
"""

import os
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

APP_PART = HERE.parents[1] / "Part" / "App" / "AppPart.cpp"
TKHLR = Path(sys.prefix) / "Library" / "bin" / "TKHLR.dll"


class PartPadsTkhlrMalloc(unittest.TestCase):
    def setUp(self):
        if not APP_PART.is_file():
            self.skipTest("Part sources are not beside this module")
        self.text = APP_PART.read_text(encoding="utf-8")

    def test_the_pad_is_installed_before_the_part_module_starts(self):
        init = self.text[self.text.index("PyMOD_INIT_FUNC(Part)"):]
        self.assertLess(init.index("padHlrMalloc();"), init.index("Part::initModule()"))

    def test_it_replaces_tkhlrs_crt_malloc_import(self):
        body = self.text[self.text.index("void padHlrMalloc()"):self.text.index("PyMOD_INIT_FUNC(Part)")]
        self.assertIn('GetModuleHandleW(L"TKHLR.dll")', body)
        self.assertIn('"api-ms-win-crt-heap-"', body)
        self.assertIn('"malloc"', body)
        self.assertIn("&paddedHlrMalloc", body)

    def test_the_pad_covers_the_stray_int_and_keeps_alignment(self):
        pad = int(re.search(r"hlrMallocPad = (\d+);", self.text).group(1))
        self.assertGreaterEqual(pad, 4)
        self.assertEqual(pad % 16, 0)


@unittest.skipUnless(os.name == "nt" and TKHLR.is_file(), "needs Windows and the environment's TKHLR.dll")
class GuardAllocator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ctypes

        cls.ctypes = ctypes
        cls.dll = ctypes.WinDLL(str(TKHLR))
        import p27s11b_r19_hlr_guard as G

        cls.G = G

    def test_tkhlr_takes_malloc_from_the_crt_heap_import(self):
        _base, slots = self.G.iat_slots("TKHLR.dll", "api-ms-win-crt-heap", {"malloc", "free"})
        self.assertEqual(set(slots), {"malloc", "free"})

    def test_a_read_past_a_guarded_block_faults(self):
        guard = self.G.Guard()
        block = guard._malloc(32)
        try:
            self.assertEqual(len(self.ctypes.string_at(block + 28, 4)), 4)
            with self.assertRaises(OSError):
                self.ctypes.string_at(block + 32, 4)
        finally:
            guard._free(block)
        self.assertEqual(guard.blocks, {})

    def test_the_pad_keeps_the_stray_read_inside(self):
        guard = self.G.Guard(pad=16)
        block = guard._malloc(32)
        try:
            self.assertEqual(len(self.ctypes.string_at(block + 32, 4)), 4)
        finally:
            guard._free(block)


if __name__ == "__main__":
    unittest.main()
