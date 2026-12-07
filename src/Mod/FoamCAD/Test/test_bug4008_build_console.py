# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4008: a console program started inside a clean build shares the build's hidden console.

The build tree was started DETACHED_PROCESS (no console), so each console grandchild got a console window of its own;
Windows Terminal opened one per child and, when the job ended the tree mid-launch, showed "error 0x800700e8 when
launching ...". The child here counts the processes on its console: 2 (parent and itself) means it inherited the
parent's hidden console instead of being given a new window.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

from Host import build_runner

CHILD = ("import ctypes,sys; a=(ctypes.c_uint32*8)(); "
         "sys.stdout.write(str(ctypes.windll.kernel32.GetConsoleProcessList(a, 8)))")
PARENT = ("import subprocess,sys; "
          f"r=subprocess.run([sys.executable,'-c',{CHILD!r}],capture_output=True,text=True); "
          "sys.stdout.write(r.stdout)")


@unittest.skipUnless(os.name == "nt", "Windows console allocation")
class BuildConsoleTests(unittest.TestCase):
    def test_flags_ask_for_a_hidden_console_not_none(self):
        flags = build_runner._BuildTreeGuard().popen_kwargs()["creationflags"]
        self.assertTrue(flags & 0x08000000, "CREATE_NO_WINDOW")
        self.assertFalse(flags & 0x00000008, "DETACHED_PROCESS gives every console grandchild its own window")

    def test_grandchild_shares_the_build_console(self):
        guard = build_runner._BuildTreeGuard()
        try:
            process = subprocess.Popen([sys.executable, "-c", PARENT], stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, **guard.popen_kwargs())
            guard.attach(process)
            out, err = process.communicate(timeout=120)
        finally:
            guard.terminate()
            guard.close()
        self.assertEqual(out.strip(), "2", err)


if __name__ == "__main__":
    unittest.main()
