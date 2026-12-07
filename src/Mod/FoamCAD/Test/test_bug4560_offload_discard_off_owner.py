# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4560: a finished offload job's staging/worker directories are removed off the owner thread.

`OffloadService._end` (the commit's owner-thread turn) deleted the job's workspace in place; under a loaded disk the
5 MB pavilion workspace took ~15 s there (offload_heal_pavilion_check common_plain: largest owner slice 16.3 s with
commit_s 1.3 s). Now `_end` only hands the job id to a discard thread; `shutdown()` waits for it. Plain CPython.
"""
import os
import sys
import threading
import time
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from foamcad.offload.service import OffloadService  # noqa: E402
from foamcad.offload.states import JobOutcome, JobRecord, JobState  # noqa: E402


class SlowLauncher:
    """`cleanup` blocks until released and records the thread it ran on."""

    def __init__(self):
        self.release = threading.Event()
        self.cleaned = []

    def staging_dir(self, job_id):
        return job_id

    def run(self, request, cancel):  # never launched here
        raise AssertionError("no worker in this test")

    def cleanup(self, job_id):
        self.release.wait(10.0)
        self.cleaned.append((job_id, threading.get_ident()))


class DiscardOffOwnerTests(unittest.TestCase):
    def setUp(self):
        self.launcher = SlowLauncher()
        facade = SimpleNamespace(document=None, head="r0")
        self.service = OffloadService(facade, self.launcher, lambda fn: fn(), memory_bytes=1 << 30)

    def tearDown(self):
        self.launcher.release.set()
        self.service.flush_discards(10.0)

    def _job(self, job_id):
        job = JobRecord(job_id, "CAD.BOOLEAN.CUT", "r0", "", {})
        job.state = JobState.RUNNING
        self.service._jobs[job_id] = job  # noqa: SLF001
        self.service._cancels[job_id] = threading.Event()  # noqa: SLF001
        return job

    def test_end_returns_before_the_directories_are_removed(self):
        job = self._job("job-a")
        started = time.perf_counter()
        self.service._end(job, JobOutcome.COMMITTED, "committed")  # noqa: SLF001 - the owner-thread turn
        spent = time.perf_counter() - started
        self.assertLess(spent, 1.0, f"_end waited {spent:.2f} s for the workspace removal")
        self.assertTrue(job.done.is_set())
        self.assertEqual(self.launcher.cleaned, [], "the removal ran inside the owner turn")
        self.launcher.release.set()
        self.assertTrue(self.service.flush_discards(10.0))
        self.assertEqual([j for j, _t in self.launcher.cleaned], ["job-a"])
        self.assertNotEqual(self.launcher.cleaned[0][1], threading.get_ident(), "removed on the owner thread")

    def test_every_handed_over_job_is_removed_in_order(self):
        self.launcher.release.set()
        for n in range(5):
            self.service._end(self._job(f"job-{n}"), JobOutcome.FAILED, "x")  # noqa: SLF001
        self.assertTrue(self.service.flush_discards(10.0))
        self.assertEqual([j for j, _t in self.launcher.cleaned], [f"job-{n}" for n in range(5)])

    def test_an_idle_discard_thread_is_restarted_by_new_work(self):
        self.launcher.release.set()
        self.service._end(self._job("job-1"), JobOutcome.FAILED, "x")  # noqa: SLF001
        self.assertTrue(self.service.flush_discards(10.0))
        thread = self.service._discarder  # noqa: SLF001
        if thread is not None:
            thread.join(10.0)  # idles out after 5 s without work
        self.assertIsNone(self.service._discarder)  # noqa: SLF001
        self.service._end(self._job("job-2"), JobOutcome.FAILED, "x")  # noqa: SLF001
        self.assertTrue(self.service.flush_discards(10.0))
        self.assertEqual([j for j, _t in self.launcher.cleaned], ["job-1", "job-2"])

    def test_shutdown_waits_for_the_removal(self):
        self.service._end(self._job("job-s"), JobOutcome.FAILED, "x")  # noqa: SLF001
        threading.Timer(0.3, self.launcher.release.set).start()
        report = self.service.shutdown(timeout=10.0)
        self.assertTrue(report["discarded"], report)
        self.assertEqual([j for j, _t in self.launcher.cleaned], ["job-s"])

    def test_shutdown_reports_a_removal_still_pending_at_its_timeout(self):
        self.service._end(self._job("job-t"), JobOutcome.FAILED, "x")  # noqa: SLF001
        report = self.service.shutdown(timeout=0.2)
        self.assertFalse(report["discarded"], report)


if __name__ == "__main__":
    unittest.main()
