# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2600: the hang watcher reads Python stacks with one reused ``RemoteUnwinder``.

Building an unwinder maps the target's python3xx.dll file to find ``PyRuntime``; that ``NtCreateSection`` blocked for
11-36 s here, holding the watcher's GIL, so the native dump of the same episode never came and the record, written
when the read ended, carried the GUI stack of that later moment. The watcher now builds the unwinder at a poll where the
target beats and reuses it for every episode (Gui/native_stacks.py ``make_unwinder``).
"""
import os
import subprocess
import sys
import time
import unittest
import unittest.mock

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import native_stacks  # noqa: E402

try:
    import _remote_debugging  # noqa: F401
    REMOTE = sys.platform == "win32"
except ImportError:
    REMOTE = False


def _watch(ages, episode_result):
    """Run ``watch`` over one poll per beat age (seconds); returns (make_unwinder mock, unwinders the episodes got)."""
    ages = list(ages)
    seen = []

    def episode(pid, py_out, age, dump_dir, final, gui_thread, unwinder, started=True):  # BUG-4459: started
        seen.append(unwinder)
        return dict(episode_result)

    built = iter(["unwinder-%d" % n for n in range(1, 10)])
    with unittest.mock.patch.object(native_stacks, "make_unwinder", side_effect=lambda pid: next(built)) as make, \
            unittest.mock.patch.object(native_stacks, "_python_episode", side_effect=episode), \
            unittest.mock.patch.object(native_stacks, "_alive", side_effect=[True] * len(ages) + [False]), \
            unittest.mock.patch.object(native_stacks.time, "sleep"), \
            unittest.mock.patch.object(native_stacks.os.path, "getmtime",
                                       side_effect=lambda path: time.time() - ages.pop(0)):
        native_stacks.watch(1, "beat", "out", 60.0, py_after=0.5, py_out="py.jsonl")
    return make, seen


class TestReusedUnwinder(unittest.TestCase):
    def test_one_unwinder_built_while_beating_serves_every_episode(self):
        make, seen = _watch([0.1, 0.1, 0.8, 0.1, 0.9, 1.2, 0.1], {"threads": {}})
        self.assertEqual(make.call_count, 1, "built once, at the first poll the target beat in")
        self.assertEqual(seen, ["unwinder-1", "unwinder-1"], "one read per episode, both with the same unwinder")

    def test_a_failed_read_drops_the_unwinder_and_the_next_beating_poll_builds_one(self):
        make, seen = _watch([0.1, 0.8, 0.9, 1.0, 0.1, 0.8], {"error": "gone"})
        self.assertEqual(seen, ["unwinder-1", "unwinder-2"])
        self.assertEqual(make.call_count, 2, "not rebuilt at the 0.9 and 1.0 s polls inside the block")

    @unittest.skipUnless(REMOTE, "Windows with CPython 3.14 _remote_debugging")
    def test_a_reused_unwinder_follows_the_target_from_call_to_call(self):
        child = subprocess.Popen([sys.executable, "-c", CHILD], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 text=True)
        try:
            ident = child.stdout.readline().strip()
            unwinder = native_stacks.make_unwinder(child.pid)
            self.assertIsNotNone(unwinder)
            time.sleep(0.3)
            first = native_stacks.python_stacks(child.pid, unwinder)
            time.sleep(1.5)
            second = native_stacks.python_stacks(child.pid, unwinder)
        finally:
            child.kill()
            child.wait()
            child.stdout.close()
        self.assertEqual(first["threads"][ident][-1][2], "first_wait")
        self.assertEqual(second["threads"][ident][-1][2], "second_wait")


CHILD = r"""
import threading, time
def first_wait():
    time.sleep(1.0)
def second_wait():
    time.sleep(30)
print(threading.get_ident(), flush=True)
first_wait()
second_wait()
"""


if __name__ == "__main__":
    unittest.main()
