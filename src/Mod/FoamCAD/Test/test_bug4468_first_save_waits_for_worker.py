# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4468 (plain CPython): the first Save of a session waits for the document's starting worker instead of writing
inline on the GUI thread (5.2 s of BREP write on the pavilion, ERE-3, hang-16920-20261203-095018); a worker the pool
gives up on, or one that does not come up in time, still gives the inline save. A job whose result is not wanted
(document closed, a stock save of the file finished first) is forgotten by the driver."""
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.dirname(_HERE), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _module_stubs import patch_modules  # noqa: E402
from Gui import save_driver  # noqa: E402
from test_save_driver import Backend, EngineDoc, Sched  # noqa: E402


class StartingBackend(Backend):
    """A worker that is still starting (`usable` False) until the test says it is up."""

    def __init__(self, seq_sent=5):
        super().__init__(seq_sent)
        self.ok = False
        self.gave_up = False

    def disabled(self):
        return self.gave_up


class WaitForWorker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sched = Sched()
        self.fell, self.finished, self.dropped = [], [], []

    def tearDown(self):
        self.tmp.cleanup()

    def job(self, doc, backend, wait=save_driver.START_WAIT_S):
        return save_driver.WorkerSave(
            doc, backend, schedule=self.sched, after=self.sched.after, docs=lambda: {doc.Name: doc},
            on_finished=self.finished.append, on_fallback=self.fell.append, on_dropped=self.dropped.append,
            wait_for_worker=wait)

    def poll(self):
        timers, self.sched.timers = self.sched.timers, []
        for fn in timers:
            fn()

    def test_first_save_waits_then_goes_to_the_worker(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), StartingBackend(5)
        job = self.job(doc, backend)
        self.assertTrue(job.start())                       # the hook takes the save: no inline write
        self.assertEqual(job.state, "starting")
        self.assertEqual(doc.began_sidecar, 0)
        self.assertEqual(job.target, doc.FileName)
        self.poll()                                        # still starting: polled again
        self.assertEqual((job.state, len(self.sched.timers)), ("starting", 1))
        backend.ok = True
        self.poll()
        self.sched.run()
        self.assertEqual(job.state, "waiting")
        backend.deliver()
        self.assertEqual(job.state, "finished")
        self.assertTrue(os.path.isfile(doc.FileName))
        self.assertEqual((self.finished, self.fell), ([job], []))

    def test_without_wait_a_starting_worker_still_means_inline(self):
        # checkpoints keep their own rule (autosave.checkpoint_inline slices); only explicit saves wait
        self.assertFalse(self.job(EngineDoc(self.tmp.name), StartingBackend(), wait=0).start())

    def test_a_worker_the_pool_gave_up_on_falls_back_to_inline(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), StartingBackend(5)
        backend.gave_up = True
        self.assertFalse(self.job(doc, backend).start())   # given up before the save: inline at once
        backend.gave_up = False
        job = self.job(doc, backend)
        job.start()
        backend.gave_up = True
        self.poll()
        self.assertEqual(job.state, "fallback")
        self.assertEqual(self.fell, ["the save worker could not start"])
        self.assertEqual(doc.aborted, [])                  # no save-copy session of ours was open: none aborted

    def test_a_worker_that_does_not_come_up_in_time_falls_back(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), StartingBackend(5)
        job = self.job(doc, backend, wait=30)
        job.start()
        job._wait_until = 0.0
        self.poll()
        self.assertEqual(job.state, "fallback")
        self.assertIn("did not start within 30 s", self.fell[0])
        self.assertEqual(self.sched.timers, [])

    def test_a_worker_that_cannot_be_asked_falls_back(self):
        """BUG-4967: the error ended the polling, the job stayed "starting", and every later Save waited for it."""
        doc, backend = EngineDoc(self.tmp.name, seq=5), StartingBackend(5)
        job = self.job(doc, backend)
        job.start()
        backend.usable = mock.Mock(side_effect=OSError("no temporary folder"))
        self.poll()
        self.assertEqual((job.state, self.sched.timers), ("fallback", []))
        self.assertIn("no temporary folder", self.fell[0])

    def test_closed_or_superseded_while_waiting_drops_the_job(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), StartingBackend(5)
        job = self.job(doc, backend)
        job.start()
        job.closed = True
        self.poll()
        self.assertEqual((job.state, self.dropped, self.fell), ("dropped", [job], []))
        job2 = self.job(doc, backend)
        job2.start()
        job2.superseded = True
        backend.ok = True
        self.poll()
        self.assertEqual((job2.state, doc.began_sidecar), ("dropped", 0))

    def test_begin_failing_after_the_wait_falls_back(self):
        class NoBegin(EngineDoc):
            def beginExternalSave(self, target=None):
                raise RuntimeError("document is being restored")

        doc, backend = NoBegin(self.tmp.name, seq=5), StartingBackend(5)
        job = self.job(doc, backend)
        job.start()
        backend.ok = True
        self.poll()
        self.assertEqual(job.state, "fallback")
        self.assertIn("beginExternalSave", self.fell[0])


class DriverHook(unittest.TestCase):
    """SaveDriver._on_save hands the first Save to a waiting job and forgets a dropped one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.timers = []
        self.logs = []
        app = types.ModuleType("FoamApp")
        app.Console = types.SimpleNamespace(PrintLog=self.logs.append, PrintMessage=self.logs.append,
                                            PrintWarning=self.logs.append)
        self.mods = patch_modules({"FoamApp": app})
        self.mods.start()
        self.addCleanup(self.mods.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_first_save_is_taken_and_waits(self):
        doc = EngineDoc(self.tmp.name, seq=5)
        doc.Label = "Pav"
        backend = StartingBackend(5)
        driver = save_driver.SaveDriver()
        with mock.patch.object(save_driver, "_after", lambda s, fn: self.timers.append(fn)), \
                mock.patch.object(save_driver, "_single_shot", lambda fn: fn()), \
                mock.patch.object(driver, "eligible", lambda d, legacy=False, linked=False: True), \
                mock.patch.object(driver, "backend_for", lambda d, create=True: backend):
            self.assertTrue(driver._on_save(doc, False))   # True: the stock inline save does not run
            job = driver.jobs[doc.Name]
            self.assertEqual(job.state, "starting")
            self.assertTrue(any("save worker is starting" in str(line) for line in self.logs), self.logs)
            # a second Save meanwhile starts no second write beside it (BUG-4967: it follows when this one ends)
            self.assertTrue(driver._on_save(doc, False))
            self.assertIs(driver.jobs[doc.Name], job)
            job.closed = True
            self.timers.pop(0)()
        self.assertEqual(job.state, "dropped")
        self.assertNotIn(doc.Name, driver.jobs)            # forgotten: the next Save is not refused
        self.assertEqual(driver.history[-1]["state"], "dropped")


if __name__ == "__main__":
    unittest.main()
