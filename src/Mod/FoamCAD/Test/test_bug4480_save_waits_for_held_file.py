# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4480 (plain CPython): a worker save waits for another process to let go of its file.

R29 item 6 (ERE-3, build 18aa327e2a): the first worker save of a freshly copied pavilion fell back to the inline save
with "file is marked as read-only or write permission is not available" from ``beginExternalSave``: the core's write
test (``FileInfo::isWritable``) opens the file for writing with no sharing, so any open handle of another reader (a
worker replica still reading the file just opened, a virus scan of the copy) reads as a read-only file. The inline
fallback then failed the same way and its stock modal error box held worker_save_as_gui_check until the 870 s
watchdog. Here the held file is real: this process opens it, as another reader would.
"""
import os
import stat
import sys
import tempfile
import types
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.dirname(_HERE), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _module_stubs import patch_modules  # noqa: E402
from Gui import save_driver  # noqa: E402
from test_save_driver import Backend, EngineDoc, Sched  # noqa: E402

READ_ONLY = "Unable to save document because file is marked as read-only or write permission is not available."
WINDOWS = os.name == "nt"


class CoreDoc(EngineDoc):
    """``beginExternalSave`` refuses as the core does: a held or read-only file is "read-only"."""

    def __init__(self, tmp, **kw):
        super().__init__(tmp, **kw)
        with open(self.FileName, "wb") as handle:
            handle.write(b"PK\x05\x06" + b"\0" * 18)
        self.begins = 0
        self.refuse_once = False

    def beginExternalSave(self, target=None):
        self.begins += 1
        if self.refuse_once or save_driver.file_held(self.FileName) or save_driver.file_read_only(self.FileName):
            self.refuse_once = False
            raise OSError(READ_ONLY)
        return super().beginExternalSave(target)


@unittest.skipUnless(WINDOWS, "the no-sharing write test is the Windows core's")
class FileHeld(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "m.foamcad")
        with open(self.path, "wb") as handle:
            handle.write(b"x")

    def test_an_open_reader_holds_the_file(self):
        self.assertFalse(save_driver.file_held(self.path))
        with open(self.path, "rb"):
            self.assertTrue(save_driver.file_held(self.path))
            self.assertFalse(save_driver.file_read_only(self.path))   # writable: only held
        self.assertFalse(save_driver.file_held(self.path))
        with open(self.path, "rb") as handle:
            self.assertEqual(handle.read(), b"x")                     # the look never changed the file

    def test_missing_and_read_only_files_are_not_held(self):
        self.assertFalse(save_driver.file_held(os.path.join(self.tmp.name, "none.foamcad")))
        os.chmod(self.path, stat.S_IREAD)
        self.addCleanup(os.chmod, self.path, stat.S_IREAD | stat.S_IWRITE)
        self.assertFalse(save_driver.file_held(self.path))
        self.assertTrue(save_driver.file_read_only(self.path))


@unittest.skipUnless(WINDOWS, "the no-sharing write test is the Windows core's")
class SaveWaitsForTheFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.logs = []
        app = types.ModuleType("FoamApp")
        app.Console = types.SimpleNamespace(PrintLog=self.logs.append, PrintMessage=self.logs.append,
                                            PrintWarning=self.logs.append)
        mods = patch_modules({"FoamApp": app})
        mods.start()
        self.addCleanup(mods.stop)
        self.sched = Sched()
        self.fell, self.finished, self.dropped = [], [], []
        self.doc = CoreDoc(self.tmp.name, seq=5)
        self.doc.Label = "Pav_First"
        self.backend = Backend(5)

    def job(self):
        return save_driver.WorkerSave(
            self.doc, self.backend, schedule=self.sched, after=self.sched.after, docs=lambda: {self.doc.Name: self.doc},
            on_finished=self.finished.append, on_fallback=self.fell.append, on_dropped=self.dropped.append,
            wait_for_worker=save_driver.START_WAIT_S)

    def poll(self):
        timers, self.sched.timers = self.sched.timers, []
        for fn in timers:
            fn()

    def test_a_held_file_is_waited_for_then_the_worker_writes_it(self):
        reader = open(self.doc.FileName, "rb")      # a replica still reading the file it just opened
        try:
            job = self.job()
            self.assertTrue(job.start())            # the hook keeps the save: no inline write, no error box
            self.assertEqual((job.state, self.doc.begins), ("locked", 0))   # no StartSave while it is held
            self.assertTrue(any("waiting for another program" in str(line) for line in self.logs), self.logs)
            self.assertEqual(job.target, self.doc.FileName)
            self.poll()
            self.assertEqual((job.state, len(self.sched.timers), self.doc.begins), ("locked", 1, 0))
        finally:
            reader.close()
        self.poll()
        self.sched.run()
        self.assertEqual(job.state, "waiting")
        self.backend.deliver()
        self.assertEqual(job.state, "finished")
        self.assertEqual((self.finished, self.fell), ([job], []))

    def test_held_between_the_look_and_the_core_test_waits_too(self):
        self.doc.refuse_once = True
        job = self.job()
        self.assertTrue(job.start())
        self.assertEqual((job.state, self.doc.begins), ("locked", 1))
        self.poll()
        self.sched.run()
        self.assertEqual(job.state, "waiting")
        self.assertEqual(self.fell, [])

    def test_a_lock_that_outlasts_the_wait_gives_the_core_refusal(self):
        with open(self.doc.FileName, "rb"):
            job = self.job()
            job.start()
            job._lock_until = 0.0                   # LOCK_WAIT_S is over
            self.poll()
        self.assertEqual(job.state, "fallback")
        self.assertIn("read-only", self.fell[0])
        self.assertEqual(self.doc.aborted, [])      # no save-copy session of ours was open
        self.assertEqual(self.sched.timers, [])

    def test_a_really_read_only_file_is_not_waited_for(self):
        os.chmod(self.doc.FileName, stat.S_IREAD)
        self.addCleanup(os.chmod, self.doc.FileName, stat.S_IREAD | stat.S_IWRITE)
        job = self.job()
        self.assertFalse(job.start())               # at once, as before: the caller's stock path says why
        self.assertIn("read-only", job.reason)
        self.assertEqual(self.sched.timers, [])

    def test_closed_while_waiting_drops_the_save(self):
        with open(self.doc.FileName, "rb"):
            job = self.job()
            job.start()
            job.closed = True
            self.poll()
        self.assertEqual((job.state, self.dropped, self.fell), ("dropped", [job], []))

    def test_the_wait_is_bounded(self):
        self.assertGreaterEqual(save_driver.LOCK_WAIT_S, 30.0)
        self.assertLessEqual(save_driver.LOCK_WAIT_S, save_driver.START_WAIT_S)


if __name__ == "__main__":
    unittest.main()
