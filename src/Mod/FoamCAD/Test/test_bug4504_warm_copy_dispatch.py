# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4504, plain CPython: a worker task never takes a whole-document saveCopy on the GUI thread because of the
repair warm-up's slot choice or of edits during its sliced copy.

ERE-3 probe h9 (lane H run 3): the document-open repair warm-up (`FOAMCAD.REPAIR.WARM`, Q-A8) waited for a sliced copy
on p0; `_primed_digest` then marked p0 preview-warmed, and the warm-up, which leaves such workers to previews,
skipped it and copied p1, then p2. Edits (new bodies) aborted p2's copy four times, which counted as a failure
(`MAX_PRIME_FAILURES`), so the task took `plan_sync`'s whole-document `saveCopy` in `_admit`: a 4.8 s GUI turn,
while p0 and p1 held the document and needed only a delta."""
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_prime_preview import Later, executor  # noqa: E402

from foamcad.replica import task_preview  # noqa: E402

ROUTED = types.SimpleNamespace(kind="routed", task_id="r")


def warm_task():
    return types.SimpleNamespace(kind="preview", command=types.SimpleNamespace(command_id=task_preview.WARM_COMMAND),
                                 task_id="w")


def start(ex, task):
    """`start` as the scheduler calls it; returns (slot, the slot's acked seq before the dispatch)."""
    ex.make_request = lambda t, plan, threads: ("request", t.task_id)
    name = ex._free_slot(task)
    acked = ex.master.replicas[name].acked_seq
    ex.start(task, 1)
    return task.handle, acked


class WarmTaskCopyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.later = Later()

    def test_the_warm_task_uses_the_copy_it_waited_for(self):
        ex = executor(self.tmp.name, names=("p0", "p1", "p2"))
        ex.schedule = self.later
        warm = warm_task()
        self.assertFalse(ex.can_start(warm))
        self.assertEqual(list(ex.priming), ["p0"])
        self.later.run()
        self.assertEqual(ex.preview_slots, [])            # was ["p0"]: the warm-up then left p0 to previews
        self.assertTrue(ex.can_start(warm))               # was False: a second copy started on p1
        self.assertEqual(ex.priming, {})
        self.assertEqual(start(ex, warm), ("p0", 4))      # the copy it waited for; a delta, not a snapshot
        self.assertEqual(ex.master.api.begun, 1)

    def test_a_copy_for_a_preview_still_marks_the_worker(self):
        ex = executor(self.tmp.name)
        ex.schedule = self.later
        preview = types.SimpleNamespace(kind="preview", command=types.SimpleNamespace(command_id="DIRECT.PULL.PLANAR"),
                                        task_id="p")
        self.assertFalse(ex.can_start(preview))
        self.later.run()
        self.assertEqual(ex.preview_slots, ["p0"])


class EditsDuringTheCopyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.later = Later()

    def test_edits_restart_the_copy_and_never_send_the_task_to_a_whole_save(self):
        for task in (warm_task(), ROUTED):
            ex = executor(self.tmp.name)
            ex.schedule = self.later
            ex.master.api.script = ["aborted"] * 4        # every session of the first copy is aborted by an edit
            self.assertFalse(ex.can_start(task))
            self.later.run()
            self.assertEqual((ex.priming, getattr(ex, "prime_failures", 0)), ({}, 0))
            self.assertEqual(ex.admits[-1], ex.scheduler._admit)
            self.assertFalse(ex.can_start(task))          # was True: plan_sync's whole-document saveCopy
            self.assertEqual(ex.master.planned, [])
            self.later.run()                              # the document is quiet now: the copy lands
            self.assertTrue(ex.can_start(task))
            self.assertEqual(start(ex, task), ("p0", 4))

    def test_a_copy_that_fails_for_another_reason_still_falls_back(self):
        ex = executor(self.tmp.name)
        ex.schedule = self.later

        def broken(doc, path, omit=()):
            raise RuntimeError("no session")
        ex.master.api.begin_snapshot = broken
        self.assertTrue(ex.can_start(ROUTED))             # as before: one failure, then the inline sync
        self.assertEqual(ex.prime_failures, 1)


if __name__ == "__main__":
    unittest.main()
