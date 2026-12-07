# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4459 (PLAN-027 step 11 lane A): a GUI block whose Python stack names nothing gets the native stack too.

Every cold start on ERE-3 logged one "GUI thread blocked 2.1 s" whose only frame was ``File "<string>", line 0, in
<module>``: C++ had run a code string (``runString``) and the GUI thread worked in C++ under it, so the Python stack
named no file and no function, and the native stacks come only with the hang dump at 5 s (20 s before the first
beat). The watcher now walks the GUI thread's native stack in that case and says when the GUI had not beaten yet.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import native_stacks  # noqa: E402

try:
    import _remote_debugging  # noqa: F401
    REMOTE = True
except ImportError:
    REMOTE = False

# the GUI thread of the row: C++ (here ctypes) running under the module code of a string, nothing else on the stack
UNDER_A_STRING = r"""
import threading
print(threading.get_ident(), flush=True)
exec(compile("import ctypes\nctypes.windll.kernel32.Sleep(30000)\n", "<string>", "exec"))
"""
IN_A_FUNCTION = r"""
import threading, time
def blocked_in_sleep():
    time.sleep(30)
print(threading.get_ident(), flush=True)
blocked_in_sleep()
"""


def _episode(code, started):
    proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    ident = proc.stdout.readline().strip()
    time.sleep(0.4)  # into the blocking call
    try:
        with tempfile.TemporaryDirectory() as tmp, \
                unittest.mock.patch.object(native_stacks, "dump", wraps=native_stacks.dump) as walked:
            for _attempt in range(3):  # a read can race the child's module list, as the watcher allows for
                record = native_stacks._python_episode(proc.pid, os.path.join(tmp, "py.jsonl"), 2.1, tmp, False,
                                                       ident, None, started=started)
                if record is not None:
                    break
                time.sleep(0.2)
            with open(os.path.join(tmp, "fault.log"), encoding="utf-8") as handle:
                fault = handle.read()
            with open(os.path.join(tmp, "py.jsonl"), encoding="utf-8") as handle:
                written = json.loads(handle.readline())
    finally:
        proc.kill()
        proc.wait()
        proc.stdout.close()
    return ident, record, written, fault, walked


@unittest.skipUnless(sys.platform == "win32" and REMOTE, "Windows with CPython 3.14 _remote_debugging")
class UnattributedBlockTests(unittest.TestCase):
    def test_a_block_under_a_code_string_names_its_native_frames(self):
        ident, record, written, fault, walked = _episode(UNDER_A_STRING, started=False)
        self.assertEqual([f[2] for f in record["threads"][ident]], ["<module>"])      # all the row had
        self.assertTrue(native_stacks.unattributed(record["threads"][ident]))
        walked.assert_called_once()
        self.assertEqual(walked.call_args.kwargs["only"], {int(ident)})              # the GUI thread alone
        self.assertTrue(any("Sleep" in line or "DelayExecution" in line for line in record["gui_native"]),
                        record["gui_native"])                                         # was: no native frame at 2 s
        self.assertEqual(written["gui_native"], record["gui_native"])
        self.assertIn("before its first beat (start-up)", fault)
        self.assertIn("native stack of the GUI thread", fault)
        self.assertFalse(written["started"])

    def test_a_python_frame_that_names_the_block_is_left_as_it_was(self):
        ident, record, written, fault, walked = _episode(IN_A_FUNCTION, started=True)
        self.assertEqual(record["threads"][ident][-1][2], "blocked_in_sleep")
        walked.assert_not_called()                                                   # no native walk, no cost
        self.assertNotIn("gui_native", written)
        self.assertNotIn("before its first beat", fault)

    def test_what_counts_as_unattributed(self):
        self.assertTrue(native_stacks.unattributed([]))
        self.assertTrue(native_stacks.unattributed([["<string>", 0, "<module>"]]))
        self.assertFalse(native_stacks.unattributed([["<string>", 3, "f"]]))
        self.assertFalse(native_stacks.unattributed([["C:/x/InitGui.py", 752, "<module>"]]))


if __name__ == "__main__":
    unittest.main()
