# SPDX-License-Identifier: LGPL-2.1-or-later
"""Gui/open_session.py: the stepped-open driver, against a fake document (no Qt, no FoamApp)."""
import os
import sys
import tempfile
import unittest
import unittest.mock

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import open_session  # noqa: E402


class FakeDoc:
    def __init__(self, name, script, reason="", boom_at=None):
        self.Name = name
        self.FileName = ""
        self.script = list(script)
        self.reason = reason
        self.boom_at = boom_at
        self.began = None
        self.aborted = None
        self.steps = 0

    def beginRestore(self, path):
        self.began = path

    def stepRestore(self, budget):
        self.steps += 1
        if self.boom_at == self.steps:
            raise RuntimeError("boom")
        return self.script.pop(0) if self.script else "idle"

    def restoreProgress(self):
        return min(1.0, self.steps / 10.0)

    def restoreAbortReason(self):
        return self.reason

    def abortRestore(self, reason=""):
        self.aborted = reason


class FakeApp:
    def __init__(self, doc=None, sync_doc=None):
        self.doc = doc
        self.sync_doc = sync_doc
        self.closed = []
        self.opened = []
        self.docs = {}

    def listDocuments(self):
        return list(self.docs)

    def getDocument(self, name):
        return self.docs[name]

    def setActiveDocument(self, name):
        self.active = name

    def newDocument(self, name, label=None):
        self.labels = getattr(self, "labels", []) + [label]
        self.docs[self.doc.Name] = self.doc
        return self.doc

    def closeDocument(self, name):
        self.closed.append(name)
        self.docs.pop(name, None)

    def openDocument(self, path):
        self.opened.append(path)
        if self.sync_doc is not None:  # the stock open registers its document, as newDocument does
            self.docs[self.sync_doc.Name] = self.sync_doc
        return self.sync_doc


class Scheduler:
    """Runs scheduled ticks only when told to, so a test can cancel between slices."""

    def __init__(self):
        self.queue = []

    def __call__(self, callback):
        self.queue.append(callback)

    def run_all(self, limit=1000):
        while self.queue and limit:
            limit -= 1
            self.queue.pop(0)()


class TestOpenSession(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "model.foamcad")
        with open(self.path, "wb") as handle:
            handle.write(b"x")
        open_session._ACTIVE[0] = None
        open_session.AFTER_OPEN[:] = []

    def tearDown(self):
        open_session._ACTIVE[0] = None
        open_session.AFTER_OPEN[:] = []
        self.tmp.cleanup()

    def start(self, app, **kwargs):
        sched = Scheduler()
        done, errors = [], []
        session = open_session.OpenSession(
            self.path, app=app, schedule=sched, progress=False,
            on_done=done.append, on_error=errors.append, **kwargs).start()
        return session, sched, done, errors

    def test_slices_until_done_then_hooks_and_callback(self):
        doc = FakeDoc("model", ["running", "running", "done"])
        hooked = []
        open_session.AFTER_OPEN.append(lambda d, p: hooked.append((d.Name, p)))
        session, sched, done, errors = self.start(FakeApp(doc))
        self.assertEqual(doc.began, session.path)
        self.assertIs(open_session.active(), session)
        sched.run_all()
        self.assertEqual(session.state, "done")
        self.assertEqual(session.slices, 3)
        self.assertEqual(done, [doc])
        self.assertEqual(errors, [])
        self.assertEqual(hooked, [("model", session.path)])
        self.assertIsNone(open_session.active())

    def test_cancel_between_slices_aborts_and_closes_the_half_document(self):
        doc = FakeDoc("model", ["running"] * 5)
        app = FakeApp(doc)
        session, sched, done, errors = self.start(app)
        sched.queue.pop(0)()  # one slice
        session.cancel()
        self.assertEqual(session.state, "cancelled")
        self.assertEqual(doc.aborted, "cancelled by the user")
        self.assertEqual(app.closed, ["model"])
        self.assertEqual(errors, ["cancelled by the user"])
        self.assertEqual(done, [])
        self.assertIsNone(open_session.active())
        sched.run_all()  # the pending tick must do nothing
        self.assertEqual(doc.steps, 1)

    def test_aborted_session_closes_the_document_and_reports(self):
        doc = FakeDoc("model", ["running", "aborted"], reason="file is damaged")
        app = FakeApp(doc)
        session, sched, done, errors = self.start(app)
        sched.run_all()
        self.assertEqual(session.state, "failed")
        self.assertEqual(app.closed, ["model"])
        self.assertEqual(errors, ["file is damaged"])

    def test_exception_in_a_slice_leaves_nothing_half_open(self):
        doc = FakeDoc("model", ["running"] * 3, boom_at=2)
        app = FakeApp(doc)
        session, sched, done, errors = self.start(app)
        sched.run_all()
        self.assertEqual(session.state, "failed")
        self.assertIn("boom", session.reason)
        self.assertEqual(app.closed, ["model"])
        self.assertIsNone(open_session.active())

    def test_a_document_closed_between_two_slices_ends_the_open_quietly(self):
        """BUG-5049: it was reported as failed, with an error box, and another document of that name was closed."""
        class Gone:
            def __getattr__(self, name):
                raise ReferenceError("Cannot access attribute '%s' of deleted object" % name)

        for other in ({}, {"model": FakeDoc("model", [])}):
            app = FakeApp(FakeDoc("model", ["running"] * 3))
            session, sched, done, errors = self.start(app)
            sched.queue.pop(0)()  # one slice
            app.docs, session.document = dict(other), Gone()
            sched.run_all()
            self.assertEqual((session.state, done, app.closed, app.docs), ("cancelled", [], [], other))
            self.assertTrue(errors[0].startswith("cancelled"), errors)
            self.assertIsNone(open_session.active())

    def test_linked_documents_fall_back_to_the_synchronous_open(self):
        doc = FakeDoc("model", ["running", "linked"], reason="the file links other documents")
        sync_doc = FakeDoc("model", [])
        app = FakeApp(doc, sync_doc)
        session, sched, done, errors = self.start(app)
        sched.run_all()
        self.assertEqual(app.closed, ["model"])
        self.assertEqual(app.opened, [session.path])
        self.assertEqual(session.state, "done")
        self.assertEqual(done, [sync_doc])

    def test_begin_failure_closes_the_new_document_and_raises(self):
        doc = FakeDoc("model", [])

        def refuse(path):
            raise RuntimeError("refused")

        doc.beginRestore = refuse
        app = FakeApp(doc)
        with self.assertRaises(RuntimeError):
            open_session.OpenSession(self.path, app=app, schedule=Scheduler(), progress=False).start()
        self.assertEqual(app.closed, ["model"])
        self.assertIsNone(open_session.active())

    def test_a_second_open_is_refused_while_one_runs(self):
        session, sched, done, errors = self.start(FakeApp(FakeDoc("model", ["running"] * 3)))
        with self.assertRaises(RuntimeError):
            open_session.OpenSession(self.path, app=FakeApp(FakeDoc("b", [])), schedule=Scheduler(),
                                     progress=False).start()
        session.cancel()

    def test_an_open_document_is_made_current_not_reopened(self):
        existing = FakeDoc("model", [])
        existing.FileName = self.path
        app = FakeApp(FakeDoc("other", []))
        app.docs["model"] = existing
        session, sched, done, errors = self.start(app)
        self.assertEqual(session.state, "done")
        self.assertEqual(app.active, "model")
        self.assertEqual(done, [existing])
        self.assertIsNone(open_session.active())

    # _report would import the real native FoamApp, whose Init installs the process-wide merge
    # observer and leaks it into every later test; the warning text is not what is asserted.
    @unittest.mock.patch.object(open_session.OpenSession, "_report")
    def test_hook_failure_does_not_stop_the_open(self, _report):
        def bad_hook(doc, path):
            raise ValueError("nope")

        open_session.AFTER_OPEN.append(bad_hook)
        session, sched, done, errors = self.start(FakeApp(FakeDoc("model", ["done"])))
        sched.run_all()
        self.assertEqual(session.state, "done")
        self.assertEqual(len(done), 1)

    @unittest.mock.patch.object(open_session.OpenSession, "_report")
    def test_no_hook_runs_for_a_document_closed_after_the_open(self, report):
        """BUG-4938: closed between the last slice and a hook's turn, also when another took its name."""
        class Gone:
            @property
            def Name(self):
                raise ReferenceError("Cannot access attribute 'Name' of deleted object")

        for other in ({}, {"model": FakeDoc("model", [])}):
            ran = []
            app = FakeApp(FakeDoc("model", ["done"]))
            session, sched, done, errors = self.start(app)

            def closes(_doc, _path):
                app.docs, session.document = dict(other), Gone()

            open_session.AFTER_OPEN[:] = [closes, lambda doc, _path: ran.append(doc)]
            sched.run_all()
            self.assertEqual((ran, done, session.state, len(errors)), ([], [], "cancelled", 1))
        report.assert_not_called()

    def test_enabled_follows_the_environment(self):
        saved = {k: os.environ.pop(k, None) for k in ("FOAMCAD_EXECUTION", "FOAMCAD_STEPPED_OPEN")}
        try:
            self.assertTrue(open_session.enabled())
            os.environ["FOAMCAD_EXECUTION"] = "inline"
            self.assertFalse(open_session.enabled())
            del os.environ["FOAMCAD_EXECUTION"]
            os.environ["FOAMCAD_STEPPED_OPEN"] = "0"
            self.assertFalse(open_session.enabled())
        finally:
            for key in ("FOAMCAD_EXECUTION", "FOAMCAD_STEPPED_OPEN"):
                os.environ.pop(key, None)
            for key, value in saved.items():
                if value is not None:
                    os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
