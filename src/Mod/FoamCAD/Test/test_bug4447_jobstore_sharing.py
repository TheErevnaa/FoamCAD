# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4447: job store reads and writes racing the atomic replace of state.json on Windows.

A reader that opens ``state.json`` while ``os.replace`` (MoveFileEx) swaps it gets a sharing
violation (PermissionError, errno 13), and a replace while a reader holds the old file open
(Python opens without FILE_SHARE_DELETE) fails with WinError 5. The full suite under load hit the
first in test_worker_host.test_cancellation_reaches_a_running_worker; its WinError 32 in tearDown
on events.ndjson followed from it (the job thread was still running a 60 s worker when the
test's read raised). Both sides now retry that error only, briefly.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from foamcad.release.model import ReleaseDataError  # noqa: E402
from Host import jobstore  # noqa: E402
from Host.jobstore import JobSpec, JobState, JobStore, OwnerIdentity  # noqa: E402
from Host.protocol import ResourceLimits  # noqa: E402


def _spec(job_id="job-1"):
    return JobSpec(
        job_id=job_id, operation="CAD.BUILD", revision_id="rev-1",
        parent_revision_id="rev-root", command=(sys.executable, "-c", "pass"),
        limits=ResourceLimits(10, 10, 64 * 1024**2, 1 << 20, 1),
        expected_outputs=("out/result.json",),
    )


class JobStoreSharing(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = JobStore(Path(self.temp.name) / "store", lease_seconds=30.0)
        self.store.submit(_spec())
        self.store.claim("job-1", OwnerIdentity(worker_id="w1", pid=os.getpid()))
        self.state_path = self.store._folder("job-1") / "state.json"

    def tearDown(self):
        self.temp.cleanup()

    def test_read_retries_a_sharing_violation(self):
        real = jobstore.load_json
        failures = []

        def flaky(path):
            if Path(path).name == "state.json" and len(failures) < 3:
                error = PermissionError(13, "Permission denied")
                failures.append(path)
                raise ReleaseDataError(f"cannot read release JSON {path}: {error}") from error
            return real(path)

        with mock.patch.object(jobstore, "load_json", flaky):
            record = self.store.read("job-1")
        self.assertEqual(len(failures), 3)
        self.assertIs(record.state, JobState.LEASED)

    def test_other_read_errors_are_not_retried(self):
        calls = []

        def broken(path):
            calls.append(path)
            raise ReleaseDataError(f"cannot read release JSON {path}: bad JSON")

        with mock.patch.object(jobstore, "load_json", broken):
            with self.assertRaises(ReleaseDataError):
                self.store.read("job-1")
        self.assertEqual(len(calls), 1)

    def test_a_lasting_sharing_violation_still_raises(self):
        def held(path):
            error = PermissionError(13, "Permission denied")
            raise ReleaseDataError(f"cannot read release JSON {path}: {error}") from error

        with mock.patch.object(jobstore, "SHARING_RETRY_SECONDS", 0.05), \
                mock.patch.object(jobstore, "load_json", held):
            with self.assertRaises(ReleaseDataError):
                self.store.read("job-1")

    @unittest.skipUnless(os.name == "nt", "the replace-while-open refusal is Windows behaviour")
    def test_write_waits_for_a_reader_holding_the_file(self):
        stream = self.state_path.open("r", encoding="utf-8")
        released = threading.Event()

        def release():
            time.sleep(0.2)
            stream.close()
            released.set()

        threading.Thread(target=release, daemon=True).start()
        try:
            record = self.store.report_progress("job-1", fraction=0.5, message="half")
        finally:
            released.wait(5)
            stream.close()
        self.assertTrue(released.is_set())
        self.assertEqual(self.store.read("job-1").progress, record.progress)

    def test_reads_racing_replaces(self):
        """One thread replaces state.json as fast as it can, another reads it; neither may fail."""
        errors = []
        stop = threading.Event()
        writes = [0]

        def writer():
            try:
                while not stop.is_set():
                    self.store.report_progress("job-1", fraction=(writes[0] % 100) / 100.0)
                    writes[0] += 1
            except Exception as exc:  # noqa: BLE001 - recorded for the assertion
                errors.append(("write", repr(exc)))

        thread = threading.Thread(target=writer)
        thread.start()
        reads = 0
        # both sides must race long enough; a slow disk takes longer, not fewer (the 1.5 s window failed with 43 writes)
        enough = time.monotonic() + 1.5
        deadline = time.monotonic() + 20.0
        try:
            while time.monotonic() < deadline and not errors and (
                    time.monotonic() < enough or reads <= 50 or writes[0] <= 50):
                try:
                    self.store.read("job-1")
                    reads += 1
                except Exception as exc:  # noqa: BLE001 - recorded for the assertion
                    errors.append(("read", repr(exc)))
        finally:
            stop.set()
            thread.join(10)
        self.assertEqual(errors, [], f"after {reads} reads and {writes[0]} writes")
        self.assertGreater(reads, 50)
        self.assertGreater(writes[0], 50)


if __name__ == "__main__":
    unittest.main()
