# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 W3-SAVE, plain CPython: the worker-save pieces against fakes (no FoamApp, no Qt).

header (document-level properties by hash), zip_append (GUI sidecar entries), the SaveRequest/SaveReport
messages, save_task.run_save, the Gui/save_driver.WorkerSave state machine, RecoveryStore.begin_external, and
Gui/open_session.open_from_gui (Std_Open / drop entry, queue).
"""
import os
import sys
import tempfile
import threading
import types
import unittest
import unittest.mock
import zipfile
from dataclasses import replace
from pathlib import Path

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from foamcad.replica import header, messages, save_task, zip_append  # noqa: E402
from foamcad.replica.messages import SaveReport, SaveRequest  # noqa: E402
from Gui import open_session, save_driver  # noqa: E402


class FakeDoc:
    """The slice of App.Document the helpers use."""

    def __init__(self, name="Doc", uuid="u-1", seq=0, props=None):
        self.Name = name
        self.Uid = uuid
        self.ChangeSeq = seq
        self.FileName = ""
        self.Restoring = False
        self._props = dict(props or {})
        self._types = {n: ("App::PropertyMap" if isinstance(v, dict) else
                           "App::PropertyBool" if isinstance(v, bool) else "App::PropertyString")
                       for n, v in self._props.items()}
        self.added = []
        self.saved = []

    @property
    def PropertiesList(self):
        return list(self._props)

    def getTypeIdOfProperty(self, name):
        return self._types[name]

    def getGroupOfProperty(self, name):
        return "Base"

    def getPropertyStatus(self, name):
        return ["Hidden"] if name.startswith("Foam") else []

    def getPropertyByName(self, name):
        return self._props[name]

    def addProperty(self, type_id, name, group):
        self._props[name] = ""
        self._types[name] = type_id
        self.added.append(name)

    def setPropertyStatus(self, name, status):
        pass

    def __setattr__(self, name, value):
        props = self.__dict__.get("_props", {})
        if name in props and not name.startswith("_"):
            props[name] = value
        else:
            object.__setattr__(self, name, value)


class FakeApi:
    def doc_uuid(self, doc):
        return doc.Uid

    def seq(self, doc):
        return doc.ChangeSeq

    def save_snapshot(self, doc, path):
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("Document.xml", "<Document/>")
            z.writestr("Shape.bin", b"\x00" * 10)
        doc.saved.append(path)


class TestHeader(unittest.TestCase):
    def test_collect_skips_identity_and_unsupported(self):
        doc = FakeDoc(props={"Label": "A", "FileName": "x", "Uid": "y", "Meta": {"k": "v"}, "ShowHidden": False,
                             "FoamCADWorkflow": "{}"})
        got = header.collect(doc)
        self.assertEqual(sorted(got), ["FoamCADWorkflow", "Label", "Meta", "ShowHidden"])
        self.assertTrue(got["FoamCADWorkflow"]["hidden"])
        self.assertEqual(got["Meta"]["value"], {"k": "v"})

    def test_values_sent_once_then_only_hashes(self):
        master = FakeDoc(props={"Label": "A", "FoamCADWorkflow": "W" * 1000})
        sent = header.Sent()
        first = sent.message(header.collect(master))
        self.assertIn("value", first["FoamCADWorkflow"])
        sent.delivered(first)
        second = sent.message(header.collect(master))
        self.assertNotIn("value", second["FoamCADWorkflow"])
        master.Label = "B"
        third = sent.message(header.collect(master))
        self.assertIn("value", third["Label"])
        self.assertNotIn("value", third["FoamCADWorkflow"])
        forced = sent.message(header.collect(master), force=("FoamCADWorkflow",))
        self.assertIn("value", forced["FoamCADWorkflow"])

    def test_apply_sets_creates_and_asks_for_what_it_lacks(self):
        master = FakeDoc(props={"Label": "A", "FoamCADWorkflow": "W"})
        replica = FakeDoc(props={"Label": "Replica"})
        sent, cache = header.Sent(), {}
        msg = sent.message(header.collect(master))
        self.assertEqual(header.apply(replica, msg, cache), [])
        self.assertEqual(replica.getPropertyByName("Label"), "A")
        self.assertEqual(replica.added, ["FoamCADWorkflow"])
        sent.delivered(msg)
        # a re-opened replica (empty cache, other values) cannot match a hash-only header: it names what it lacks
        fresh = FakeDoc(props={"Label": "Other", "FoamCADWorkflow": "stale"})
        need = header.apply(fresh, sent.message(header.collect(master)), {})
        self.assertEqual(sorted(need), ["FoamCADWorkflow", "Label"])
        # ... and a replica that already holds the master's value does not need it re-sent
        same = FakeDoc(props={"Label": "A", "FoamCADWorkflow": "W"})
        self.assertEqual(header.apply(same, sent.message(header.collect(master)), {}), [])
        self.assertEqual(same.added, [])


class TestZipAppend(unittest.TestCase):
    def test_appends_in_sidecar_order_without_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            body, side = os.path.join(tmp, "body.zip"), os.path.join(tmp, "side.zip")
            with zipfile.ZipFile(body, "w") as z:
                z.writestr("Document.xml", "<Document/>")
                z.writestr("a.bin", b"1")
            with zipfile.ZipFile(side, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("GuiDocument.xml", "<Gui/>")
                z.writestr("thumbnails/Thumbnail.png", b"png")
                z.writestr("a.bin", b"DUP")
            self.assertEqual(zip_append.append_entries(body, side), ["GuiDocument.xml", "thumbnails/Thumbnail.png"])
            with zipfile.ZipFile(body) as z:
                self.assertEqual(z.namelist(), ["Document.xml", "a.bin", "GuiDocument.xml", "thumbnails/Thumbnail.png"])
                self.assertEqual(z.read("a.bin"), b"1")
                self.assertIsNone(z.testzip())


class TestMessages(unittest.TestCase):
    def test_round_trip(self):
        req = SaveRequest("s1", "u-1", 7, "C:/x/y.tmp", {"Label": {"sha": "1", "value": "A"}}, "side.zip")
        self.assertEqual(messages.from_wire(*messages.to_wire(req)), req)
        rep = SaveReport("s1", "need_header", seq=7, need=["Label"])
        self.assertEqual(messages.from_wire(*messages.to_wire(rep)), rep)


class TestSaveTask(unittest.TestCase):
    def request(self, tmp, **kw):
        base = dict(save_id="s", doc_uuid="u-1", seq=3, tmp_path=os.path.join(tmp, "out.tmp"), header={}, sidecar="")
        base.update(kw)
        return SaveRequest(**base)

    def test_done_writes_exact_path_with_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            side = os.path.join(tmp, "side.zip")
            with zipfile.ZipFile(side, "w") as z:
                z.writestr("GuiDocument.xml", "<Gui/>")
            doc = FakeDoc(seq=3)
            req = self.request(tmp, sidecar=side)
            rep = save_task.run_save(FakeApi(), doc, req, {})
            self.assertEqual((rep.status, rep.seq), ("done", 3))
            self.assertEqual(rep.size, os.path.getsize(req.tmp_path))
            self.assertEqual(doc.saved, [req.tmp_path])          # the path exactly: no suffix added
            with zipfile.ZipFile(req.tmp_path) as z:
                self.assertEqual(z.namelist()[-1], "GuiDocument.xml")

    def test_wrong_revision_resyncs_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            req = self.request(tmp)
            rep = save_task.run_save(FakeApi(), FakeDoc(seq=2), req, {})
            self.assertEqual(rep.status, "resync")
            self.assertFalse(os.path.exists(req.tmp_path))
            self.assertEqual(save_task.run_save(FakeApi(), FakeDoc(uuid="other", seq=3), req, {}).status, "resync")

    def test_missing_header_value_asks(self):
        with tempfile.TemporaryDirectory() as tmp:
            req = self.request(tmp, header={"Label": {"sha": "zz", "type": "App::PropertyString", "group": "Base"}})
            rep = save_task.run_save(FakeApi(), FakeDoc(seq=3, props={"Label": "x"}), req, {})
            self.assertEqual((rep.status, rep.need), ("need_header", ["Label"]))

    def test_failure_is_an_error_report_and_removes_the_partial(self):
        class Boom(FakeApi):
            def save_snapshot(self, doc, path):
                open(path, "wb").write(b"partial")
                raise OSError("disk full")

        with tempfile.TemporaryDirectory() as tmp:
            req = self.request(tmp)
            rep = save_task.run_save(Boom(), FakeDoc(seq=3), req, {})
            self.assertEqual(rep.status, "error")
            self.assertIn("disk full", rep.detail)
            self.assertFalse(os.path.exists(req.tmp_path))


# --------------------------------------------------------------------------------------------- the engine

class Sched:
    def __init__(self):
        self.queue, self.timers = [], []

    def __call__(self, fn):
        self.queue.append(fn)

    def after(self, seconds, fn):
        self.timers.append(fn)

    def run(self, limit=100):
        while self.queue and limit:
            limit -= 1
            self.queue.pop(0)()


class EngineDoc(FakeDoc):
    def __init__(self, tmp, sidecar_script=("running", "done"), **kw):
        super().__init__(**kw)
        self.tmp = tmp
        self.FileName = os.path.join(tmp, "model.foamcad")
        self.script = list(sidecar_script)
        self.finished = []
        self.began_sidecar = 0
        self.aborted = []

    def beginExternalSave(self, target=None):
        t = target or self.FileName
        return {"target": t, "tmp": t + ".abcd1234", "policy": True, "ownFile": target is None}

    def beginSaveCopy(self, path, skip, gui_only):
        assert gui_only
        self.began_sidecar += 1
        self._sidecar = path
        return {}

    def stepSaveCopy(self, ms):
        state = self.script.pop(0) if self.script else "done"
        if state == "done":
            with zipfile.ZipFile(self._sidecar, "w") as z:
                z.writestr("GuiDocument.xml", "<Gui/>")
        return state

    def abortSaveCopy(self, reason=""):
        self.aborted.append(reason)

    def finishExternalSave(self, tmp, target):
        self.finished.append((tmp, target))
        os.replace(tmp, target)
        return True


class Backend:
    """submit() writes the worker's archive immediately and keeps the reply for the test to deliver."""

    def __init__(self, seq_sent=5, status="done"):
        self.seq_sent = seq_sent
        self.status = status
        self.replies = []
        self.resent = []
        self.aborted = False
        self.ok = True

    def usable(self):
        return self.ok

    def submit(self, doc, tmp, sidecar, save_id, on_reply, kind="save"):
        if isinstance(self.seq_sent, str):
            return self.seq_sent
        self.on_reply, self.tmp, self.sidecar, self.save_id, self.kind = on_reply, tmp, sidecar, save_id, kind
        return self.seq_sent

    def deliver(self, status=None, **kw):
        status = status or self.status
        if isinstance(status, Exception):
            return self.on_reply(status)
        size = 0
        if status == "done":
            with zipfile.ZipFile(self.tmp, "w") as z:
                z.writestr("Document.xml", "<Document/>")
                z.writestr("GuiDocument.xml", "<Gui/>")      # the GUI sidecar entries the worker appends
            size = os.path.getsize(self.tmp)
        self.on_reply(SaveReport(self.save_id, status, seq=self.seq_sent, size=kw.pop("size", size), **kw))

    def resend(self, save_id, need):
        self.resent.append(tuple(need))

    def abort(self):
        self.aborted = True


class TestWorkerSave(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sched = Sched()
        self.fell = []
        self.finished = []

    def tearDown(self):
        self.tmp.cleanup()

    def job(self, doc, backend, **kw):
        return save_driver.WorkerSave(
            doc, backend, schedule=self.sched, after=self.sched.after, docs=lambda: {doc.Name: doc},
            on_finished=self.finished.append, on_fallback=self.fell.append, **kw)

    def test_save_at_the_saved_revision_is_clean(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend)
        self.assertTrue(job.start())
        self.sched.run()
        self.assertEqual(job.state, "waiting")
        self.assertEqual(job.timings["slices"], 2)
        backend.deliver()
        self.assertEqual(job.state, "finished")
        self.assertTrue(job.clean)
        self.assertEqual(doc.finished, [(backend.tmp, doc.FileName)])
        self.assertTrue(os.path.isfile(doc.FileName))
        self.assertFalse(os.path.exists(backend.tmp))
        self.assertFalse(os.path.exists(backend.sidecar))
        self.assertEqual(self.finished, [job])

    def test_a_display_change_during_the_save_leaves_the_document_dirty(self):
        """BUG-4967: a colour set while the worker wrote was in no file, and the document was marked saved."""
        for state, clean in (("sidecar", False), ("waiting", False), ("no change", True)):
            doc, backend, watched = EngineDoc(self.tmp.name, seq=5), Backend(5), []

            def watch(job, watched=watched):
                watched.append(job)
                return lambda: watched.remove(job)
            job = self.job(doc, backend, watch_view=watch)
            job.start()
            self.assertEqual((job.state, watched), ("sidecar", [job]))
            if state == "waiting":
                self.sched.run()
            if state != "no change":
                job.view_changed = True
            self.sched.run()
            backend.deliver()
            self.assertEqual((job.state, job.clean, watched), ("finished", clean, []), state)

    def test_edit_during_the_save_leaves_the_document_dirty(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend)
        job.start()
        self.sched.run()
        doc.ChangeSeq = 6                      # the user edited while the worker wrote
        backend.deliver()
        self.assertEqual(job.state, "finished")
        self.assertFalse(job.clean)
        self.assertTrue(os.path.isfile(doc.FileName))     # the file is valid at revision 5

    def test_sidecar_aborts_are_retried_then_fall_back(self):
        doc = EngineDoc(self.tmp.name, sidecar_script=("aborted", "aborted", "done"), seq=5)
        backend = Backend(5)
        job = self.job(doc, backend)
        job.start()
        self.sched.run()
        self.assertEqual((job.state, job.aborts, doc.began_sidecar), ("waiting", 2, 3))
        doc2 = EngineDoc(self.tmp.name, sidecar_script=("aborted",) * 9, seq=5)
        job2 = self.job(doc2, Backend(5))
        job2.start()
        self.sched.run()
        self.assertEqual(job2.state, "fallback")
        self.assertIn("interrupting", job2.reason)
        self.assertEqual(len(self.fell), 1)

    def test_worker_failures_fall_back_and_clean_up(self):
        for status in ("resync", "error", RuntimeError("worker gone")):
            doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
            job = self.job(doc, backend)
            job.start()
            self.sched.run()
            sidecar = backend.sidecar
            backend.deliver(status)
            self.assertEqual(job.state, "fallback", status)
            self.assertFalse(os.path.exists(sidecar))
            self.assertEqual(doc.finished, [])
        self.assertEqual(len(self.fell), 3)

    def test_wrong_size_archive_falls_back(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend)
        job.start()
        self.sched.run()
        backend.deliver(size=1)
        self.assertEqual(job.state, "fallback")
        self.assertEqual(doc.finished, [])

    def _delivered(self, writer, **kw):
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend)
        job.start()
        self.sched.run()
        with zipfile.ZipFile(backend.tmp, "w") as z:
            writer(z)
        backend.on_reply(SaveReport(backend.save_id, "done", seq=5, size=os.path.getsize(backend.tmp), **kw))
        return job, doc

    def test_archive_without_document_xml_or_gui_entries_falls_back(self):
        """BUG-2253: a right-sized zip that is not a document archive is not moved into place."""
        job, doc = self._delivered(lambda z: z.writestr("GuiDocument.xml", "<Gui/>"))
        self.assertEqual((job.state, doc.finished), ("fallback", []))
        self.assertIn("Document.xml", job.reason)
        job, doc = self._delivered(lambda z: z.writestr("Document.xml", "<D/>"))
        self.assertEqual((job.state, doc.finished), ("fallback", []))
        self.assertIn("GuiDocument.xml", job.reason)

    def test_archive_that_is_not_a_zip_or_has_a_wrong_sha_falls_back(self):
        job, doc = self._delivered(lambda z: None)       # an empty zip: no Document.xml
        self.assertEqual(job.state, "fallback")
        doc2, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job2 = self.job(doc2, backend)
        job2.start()
        self.sched.run()
        with open(backend.tmp, "wb") as handle:
            handle.write(b"not a zip at all")
        backend.on_reply(SaveReport(backend.save_id, "done", seq=5, size=16))
        self.assertEqual(job2.state, "fallback")
        self.assertIn("zip", job2.reason)
        job3, doc3 = self._delivered(lambda z: (z.writestr("Document.xml", "<D/>"), z.writestr("GuiDocument.xml", "g")),
                                     sha256="0" * 64)
        self.assertEqual((job3.state, doc3.finished), ("fallback", []))
        self.assertIn("sha256", job3.reason)

    def test_need_header_asks_once_then_falls_back(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend)
        job.start()
        self.sched.run()
        backend.deliver("need_header", need=["Label"])
        self.assertEqual((job.state, backend.resent), ("waiting", [("Label",)]))
        backend.deliver("need_header", need=["Label"])
        self.assertEqual(job.state, "fallback")
        backend.on_reply = job._reply
        backend.deliver("done")                           # a late reply after the fallback is ignored
        self.assertEqual(doc.finished, [])

    def test_no_worker_yet_or_cannot_send_means_inline(self):
        backend = Backend(5)
        backend.ok = False
        self.assertFalse(self.job(EngineDoc(self.tmp.name, seq=5), backend).start())
        doc = EngineDoc(self.tmp.name, seq=5)
        job = self.job(doc, Backend("the replica needs a saveCopy snapshot"))
        job.start()
        self.sched.run()
        self.assertEqual(job.state, "fallback")

    def test_a_warmer_copy_holding_the_session_yields_to_the_save(self):
        # G-M4PD: the job host's warmer writes a worker copy in the document's one save-copy session; the save's
        # sidecar used to fail to start ("already open") and fall back to a blocking inline save
        class Busy(EngineDoc):
            held = True

            def beginSaveCopy(self, path, skip, gui_only):
                if self.held:
                    raise RuntimeError("A save-copy session is already open for this document")
                return super().beginSaveCopy(path, skip, gui_only)

        doc = Busy(self.tmp.name, seq=5)
        yielded = []

        def yield_priming(name, reason):
            yielded.append(name)
            doc.held = False
            return 1

        fake = types.ModuleType("Gui.job_host")
        fake.yield_priming = yield_priming
        saved = sys.modules.get("Gui.job_host")
        sys.modules["Gui.job_host"] = fake
        import Gui
        had = getattr(Gui, "job_host", None)
        Gui.job_host = fake
        try:
            backend = Backend(5)
            job = self.job(doc, backend)
            self.assertTrue(job.start())
            self.sched.run()
        finally:
            if saved is None:
                sys.modules.pop("Gui.job_host", None)
            else:
                sys.modules["Gui.job_host"] = saved
            if had is None:
                del Gui.job_host
            else:
                Gui.job_host = had
        self.assertEqual(yielded, [doc.Name])
        self.assertEqual(job.state, "waiting", job.reason)
        self.assertEqual(self.fell, [])

    def test_stock_save_finishing_first_supersedes_the_worker_file(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend)
        job.start()
        self.sched.run()
        job.superseded = True
        backend.deliver()
        self.assertEqual((job.state, doc.finished), ("dropped", []))
        self.assertFalse(os.path.exists(backend.tmp))

    def test_document_closed_mid_save_drops_the_result(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend)
        job.start()
        self.sched.run()
        job.closed = True
        backend.deliver()
        self.assertEqual((job.state, doc.finished), ("dropped", []))
        self.assertFalse(os.path.exists(backend.tmp))

    def test_document_closed_before_an_interrupted_sidecar_begins_again_drops_the_result(self):
        """BUG-4967: it asked the deleted document for its name, raised, and cleaned nothing up."""
        doc, backend, dropped = EngineDoc(self.tmp.name, sidecar_script=("aborted",), seq=5), Backend(5), []
        job = self.job(doc, backend, on_dropped=dropped.append)
        job.start()
        self.sched.run(1)               # interrupted by the close's own save: begins again on the next turn
        job.closed = True
        del doc.Name                    # what is left of a deleted document answers nothing
        self.sched.run()
        self.assertEqual((job.state, dropped, doc.began_sidecar), ("dropped", [job], 1))

    def test_the_time_limit_of_a_closed_document_ends_nobody_elses_save(self):
        """BUG-5022: the claim on the worker was another document's by then, and the inline save asked for this one."""
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend, timeout_s=1.0)
        job.start()
        self.sched.run()
        job.closed = True
        self.sched.timers[0]()
        self.assertEqual((job.state, backend.aborted, self.fell), ("dropped", False, []))
        self.assertFalse(os.path.exists(backend.sidecar))
        backend.deliver()                   # the worker ends after all
        self.assertEqual(os.listdir(self.tmp.name), [])

    def test_a_file_the_worker_still_has_open_is_removed_when_it_is_let_go(self):
        """BUG-5022; also what a killed worker had begun (`<archive>.<8 digits>`)."""
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend)
        job.start()
        self.sched.run()
        for path in (backend.tmp, backend.tmp + ".0123abcd", doc.FileName):
            Path(path).write_bytes(b"x")
        stock, held = os.remove, [True]

        def remove(path):
            if held[0] and path == backend.tmp:
                raise PermissionError(13, "in use", path)
            stock(path)
        with unittest.mock.patch.object(save_driver.os, "remove", remove):
            job.closed = True
            self.sched.timers.clear()
            backend.on_reply(RuntimeError("the worker process ended"))
            self.assertEqual(sorted(os.listdir(self.tmp.name)), ["model.foamcad", "model.foamcad.abcd1234"])
            held[0] = False
            self.sched.timers.pop()()
        self.assertEqual(os.listdir(self.tmp.name), ["model.foamcad"])

    def test_hung_worker_times_out_to_the_inline_save(self):
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend, timeout_s=1.0)
        job.start()
        self.sched.run()
        self.assertEqual(len(self.sched.timers), 1)
        self.sched.timers[0]()
        self.assertEqual(job.state, "fallback")
        self.assertTrue(backend.aborted)

    def test_checkpoint_kind_renames_into_place_and_completes_the_record(self):
        class Ext:
            def __init__(self, payload):
                self.payload = Path(payload)
                self.completed = False
                self.abandoned = False

            def complete(self):
                self.completed = True

            def abandon(self):
                self.abandoned = True

        payload = os.path.join(self.tmp.name, "123.foamcad")
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        ext = Ext(payload)
        job = self.job(doc, backend, kind="checkpoint", checkpoint=ext, skip_thumbnail=True)
        job.start()
        self.sched.run()
        backend.deliver()
        self.assertEqual(job.state, "finished")
        self.assertTrue(ext.completed)
        self.assertTrue(os.path.isfile(payload))
        self.assertEqual(doc.finished, [])        # no FinishSave for a checkpoint: it is not a document save

    def test_checkpoint_fallback_abandons_the_payload_name(self):
        class Ext:
            payload = Path("x")
            abandoned = False

            def abandon(self):
                self.abandoned = True

        ext = Ext()
        doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
        job = self.job(doc, backend, kind="checkpoint", checkpoint=ext)
        job.start()
        self.sched.run()
        backend.deliver("error")
        self.assertTrue(ext.abandoned)


class TestModelOnlyCheckpoint(unittest.TestCase):
    """BUG-2586: continuous editing never turns a checkpoint into a blocking save."""

    class Ext:
        def __init__(self, payload):
            self.payload = Path(payload)
            self.completed = self.abandoned = False

        def complete(self):
            self.completed = True

        def abandon(self):
            self.abandoned = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sched = Sched()
        self.fell, self.finished = [], []

    def job(self, doc, backend, **kw):
        return save_driver.WorkerSave(
            doc, backend, schedule=self.sched, after=self.sched.after, docs=lambda: {doc.Name: doc},
            on_finished=self.finished.append, on_fallback=self.fell.append, **kw)

    def test_a_sidecar_that_keeps_aborting_gives_a_model_only_checkpoint(self):
        payload = os.path.join(self.tmp.name, "123.foamcad")
        doc, backend = EngineDoc(self.tmp.name, sidecar_script=("aborted",) * 9, seq=5), Backend(5)
        ext = self.Ext(payload)
        job = self.job(doc, backend, kind="checkpoint", checkpoint=ext, skip_thumbnail=True)
        job.start()
        self.sched.run()
        self.assertEqual((job.state, job.model_only, backend.sidecar, backend.kind), ("waiting", True, "", "checkpoint"))
        self.assertEqual(job.aborts, save_driver.MAX_SIDECAR_ABORTS + 1)
        self.assertEqual(self.fell, [])
        self.assertEqual(list(Path(self.tmp.name).glob("*.gui")), [])    # the partial sidecar is gone
        with zipfile.ZipFile(backend.tmp, "w") as z:                      # the worker's archive: the model only
            z.writestr("Document.xml", "<Document/>")
        backend.on_reply(SaveReport(backend.save_id, "done", seq=5, size=os.path.getsize(backend.tmp)))
        self.assertEqual(job.state, "finished")
        self.assertTrue(ext.completed)
        self.assertTrue(os.path.isfile(payload))
        self.assertTrue(job.timings["model_only"])

    def test_a_save_still_falls_back(self):
        doc, backend = EngineDoc(self.tmp.name, sidecar_script=("aborted",) * 9, seq=5), Backend(5)
        job = self.job(doc, backend)
        job.start()
        self.sched.run()
        self.assertEqual((job.state, job.model_only), ("fallback", False))
        self.assertIn("interrupting", job.reason)

    def test_a_save_and_a_checkpoint_tell_the_backend_their_kind(self):
        for kind, ext in (("save", None), ("checkpoint", self.Ext(os.path.join(self.tmp.name, "c.foamcad")))):
            doc, backend = EngineDoc(self.tmp.name, seq=5), Backend(5)
            self.job(doc, backend, kind=kind, checkpoint=ext).start()
            self.sched.run()
            self.assertEqual(backend.kind, kind)


class TestReplicaPlan(unittest.TestCase):
    """BUG-2586: only a checkpoint may seed a replica from an empty document; a save drops such a replica."""

    class Master:
        def __init__(self, plans):
            self.plans, self.seen, self.dropped, self.armed = list(plans), [], [], 0
            self.blank_base = False

        def drop_blank(self, name):
            self.dropped.append(name)

        def arm_file_base(self):
            self.armed += 1

        def sync(self):
            self.seen.append(self.blank_base)
            return self.plans.pop(0)

    def test_a_checkpoint_allows_the_blank_base_only_while_it_plans(self):
        master = self.Master(["plan"])
        self.assertEqual(save_driver._plan(master, "checkpoint", master.sync, "p0"), "plan")
        self.assertEqual((master.seen, master.blank_base, master.dropped, master.armed), ([True], False, [], 0))

    def test_a_save_drops_a_blank_replica_and_never_allows_one(self):
        master = self.Master([None, "plan"])
        self.assertEqual(save_driver._plan(master, "save", master.sync, "p0"), "plan")
        self.assertEqual((master.seen, master.blank_base, master.dropped, master.armed), ([False, False], False,
                                                                                          ["p0"], 1))

    def test_the_flag_is_cleared_when_planning_raises(self):
        master = self.Master([])
        with self.assertRaises(IndexError):
            save_driver._plan(master, "checkpoint", master.sync, "p0")
        self.assertFalse(master.blank_base)


class TestWorkerPossible(unittest.TestCase):
    def test_switches_and_a_disabled_worker(self):
        from unittest.mock import patch

        doc = types.SimpleNamespace(Name="D")
        driver = save_driver.SaveDriver()
        with patch.object(save_driver, "driver", lambda: driver), \
                patch.dict(os.environ, {"FOAMCAD_WORKER_SAVE": "0"}):
            self.assertFalse(save_driver.worker_possible(doc))
        with patch.object(save_driver, "driver", lambda: driver), patch.dict(os.environ, {"FOAMCAD_WORKER_SAVE": "1",
                                                                                         "FOAMCAD_EXECUTION": ""}):
            driver.backends["D"] = types.SimpleNamespace(disabled=lambda: True)
            self.assertFalse(save_driver.worker_possible(doc))
            driver.backends["D"] = types.SimpleNamespace(disabled=lambda: False)
            self.assertTrue(save_driver.worker_possible(doc))


class TestEnv(unittest.TestCase):
    def test_enabled_switches(self):
        keep = {k: os.environ.get(k) for k in ("FOAMCAD_WORKER_SAVE", "FOAMCAD_EXECUTION")}
        try:
            os.environ.pop("FOAMCAD_WORKER_SAVE", None)
            os.environ.pop("FOAMCAD_EXECUTION", None)
            self.assertTrue(save_driver.enabled())
            os.environ["FOAMCAD_EXECUTION"] = "inline"
            self.assertFalse(save_driver.enabled())
            os.environ["FOAMCAD_EXECUTION"] = "scheduled"
            os.environ["FOAMCAD_WORKER_SAVE"] = "0"
            self.assertFalse(save_driver.enabled())
        finally:
            for k, v in keep.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


class TestExternalCheckpoint(unittest.TestCase):
    def test_complete_records_and_abandon_discards(self):
        from foamcad.release.recovery_store import RecoveryStore

        class D:
            Name = "Doc"
            Label = "Doc"
            FileName = ""
            Restoring = False

        with tempfile.TemporaryDirectory() as tmp:
            store = RecoveryStore(tmp)
            done = []
            ext = store.begin_external(D(), reason="autosave", on_done=lambda r, e: done.append((r, e)))
            ext.payload.write_bytes(b"PK-archive")
            ext.complete()
            self.assertTrue(store.flush(10))
            record, error = done[0]
            self.assertIsNone(error)
            self.assertEqual(record.file, ext.filename)
            self.assertEqual(record.size, 10)
            ext2 = store.begin_external(D(), reason="autosave")
            ext2.payload.write_bytes(b"x")
            ext2.abandon()
            self.assertFalse(ext2.payload.exists())


# --------------------------------------------------------------------------------- Std_Open / drop entry

class OpenDoc:
    def __init__(self, name, script):
        self.Name = name
        self.FileName = ""
        self.script = list(script)

    def beginRestore(self, path):
        pass

    def stepRestore(self, ms):
        return self.script.pop(0)

    def restoreProgress(self):
        return 0.5

    def restoreAbortReason(self):
        return "boom"

    def abortRestore(self, reason=""):
        pass

    def isAutoCreated(self):
        return False

    Objects = ()


class OpenApp:
    ActiveDocument = None

    def __init__(self, docs):
        self.pending = list(docs)
        self.docs = {}
        self.closed = []

    def listDocuments(self):
        return list(self.docs)

    def getDocument(self, name):
        return self.docs[name]

    def setActiveDocument(self, name):
        pass

    def newDocument(self, name, label=None):
        doc = self.pending.pop(0)
        self.docs[doc.Name] = doc
        return doc

    def closeDocument(self, name):
        self.closed.append(name)
        self.docs.pop(name, None)


class TestOpenFromGui(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved_env = {k: os.environ.pop(k, None) for k in ("FOAMCAD_STEPPED_OPEN", "FOAMCAD_EXECUTION")}
        self.sched = Sched()
        self.keep = (open_session._single_shot, sys.modules.get("FoamApp"))
        open_session._single_shot = self.sched
        open_session._REQUESTS.clear()
        open_session._QUEUE[:] = []
        open_session._ACTIVE[0] = None
        open_session._PUMP_QUEUED[0] = False

    def tearDown(self):
        open_session._single_shot = self.keep[0]
        if self.keep[1] is None:
            sys.modules.pop("FoamApp", None)
        else:
            sys.modules["FoamApp"] = self.keep[1]
        for k, v in self.saved_env.items():
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)  # BUG-2452: a test that failed before its own pop
        open_session._REQUESTS.clear()
        open_session._QUEUE[:] = []
        open_session._ACTIVE[0] = None
        open_session._PUMP_QUEUED[0] = False
        self.tmp.cleanup()

    def file(self, name):
        path = os.path.join(self.tmp.name, name)
        Path(path).write_bytes(b"x")
        return path

    def test_not_taken_when_off_or_not_ours_or_missing(self):
        sys.modules["FoamApp"] = OpenApp([])
        a = self.file("a.foamcad")
        os.environ["FOAMCAD_STEPPED_OPEN"] = "0"
        self.assertFalse(open_session.open_from_gui(a))
        os.environ.pop("FOAMCAD_STEPPED_OPEN")
        os.environ["FOAMCAD_EXECUTION"] = "inline"
        self.assertFalse(open_session.open_from_gui(a))
        os.environ.pop("FOAMCAD_EXECUTION")
        self.assertFalse(open_session.open_from_gui(self.file("b.step")))
        self.assertFalse(open_session.open_from_gui(os.path.join(self.tmp.name, "nope.foamcad")))
        self.assertEqual(open_session._REQUESTS, {})

    def test_open_runs_to_done_and_is_taken_once(self):
        app = OpenApp([OpenDoc("a", ["running", "done"])])
        sys.modules["FoamApp"] = app
        path = self.file("a.foamcad")
        self.assertTrue(open_session.open_from_gui(path))
        self.assertTrue(open_session.open_from_gui(path))          # same file again: still ours, no second open
        self.assertEqual(open_session.request_state(path), "pending")
        self.sched.run()
        self.assertEqual(open_session.take_request(path), ("done", "a", ""))
        self.assertEqual(open_session.request_state(path), "unknown")

    def test_a_finished_open_nobody_took_does_not_swallow_the_next_open(self):
        # P24-W6OD-A-002: File > Open from the ribbon (open_router.open_dialog) never calls take_request, so the
        # finished request stayed and the same file, closed and opened again, was silently not opened.
        app = OpenApp([OpenDoc("a", ["done"]), OpenDoc("a", ["done"])])
        sys.modules["FoamApp"] = app
        path = self.file("a.foamcad")
        self.assertTrue(open_session.open_from_gui(path))
        self.sched.run()
        self.assertEqual(open_session.request_state(path), "done")
        app.closeDocument("a")
        self.assertTrue(open_session.open_from_gui(path))
        self.assertEqual(open_session.request_state(path), "pending")
        self.sched.run()
        self.assertEqual(app.pending, [])  # the second open ran
        self.assertEqual(open_session.take_request(path), ("done", "a", ""))

    def test_several_files_open_one_after_the_other(self):
        app = OpenApp([OpenDoc("a", ["running", "done"]), OpenDoc("b", ["done"])])
        sys.modules["FoamApp"] = app
        a, b = self.file("a.foamcad"), self.file("b.FCStd")
        self.assertTrue(open_session.open_from_gui(a))
        self.assertTrue(open_session.open_from_gui(b))
        self.assertEqual(open_session.request_state(b), "pending")
        self.assertEqual([d.Name for d in app.pending], ["a", "b"])  # BUG-3157: nothing starts inside the event
        self.assertEqual(len(self.sched.queue), 1)                  # one queued start for both files
        self.sched.queue.pop(0)()                                   # the next turn starts a
        self.assertEqual(app.pending[0].Name, "b")                  # b has not started
        self.sched.run()
        self.assertEqual(open_session.take_request(a)[0], "done")
        self.assertEqual(open_session.take_request(b), ("done", "b", ""))

    def test_failed_open_is_reported_and_the_queue_goes_on(self):
        app = OpenApp([OpenDoc("a", ["aborted"]), OpenDoc("b", ["done"])])
        sys.modules["FoamApp"] = app
        a, b = self.file("a.foamcad"), self.file("b.foamcad")
        open_session.open_from_gui(a)
        open_session.open_from_gui(b)
        self.sched.run()
        state, name, reason = open_session.take_request(a)
        self.assertEqual((state, name), ("failed", ""))
        self.assertIn("boom", reason)
        self.assertEqual(open_session.take_request(b)[0], "done")

    def test_the_start_up_document_closes_after_the_new_document_exists(self):
        """BUG-3157: closed first, the start-up document took the last GL context with it."""
        events = []

        class Start(OpenDoc):
            def isAutoCreated(self):
                return True

        app = OpenApp([OpenDoc("a", ["done"])])
        app.docs["Unnamed"] = app.ActiveDocument = Start("Unnamed", [])
        new, close = app.newDocument, app.closeDocument
        app.newDocument = lambda name, label=None: events.append("new " + name) or new(name, label)
        app.closeDocument = lambda name: events.append("close " + name) or close(name)
        sys.modules["FoamApp"] = app
        gui = types.SimpleNamespace(getDocument=lambda name: types.SimpleNamespace(Modified=False))
        keep = sys.modules.get("FoamGui")
        sys.modules["FoamGui"] = gui
        try:
            open_session.open_from_gui(self.file("a.foamcad"))
            self.assertEqual(events, [])                              # nothing inside the drop event
            self.sched.run()
        finally:
            if keep is None:
                sys.modules.pop("FoamGui", None)
            else:
                sys.modules["FoamGui"] = keep
        self.assertEqual(events, ["new a", "close Unnamed"])
        self.assertEqual(open_session.take_request(self.file("a.foamcad"))[0], "done")

    def test_already_open_file_is_left_to_the_stock_reload(self):
        doc = OpenDoc("a", [])
        doc.FileName = self.file("a.foamcad")
        app = OpenApp([])
        app.docs["a"] = doc
        sys.modules["FoamApp"] = app
        self.assertFalse(open_session.open_from_gui(doc.FileName))


if __name__ == "__main__":
    unittest.main()


class TestClaimReplyAfterAbort(unittest.TestCase):
    """open-190 lane G: a save reply that arrives after the save was given up (abort: the document closed) raised
    KeyError 'request' on the GUI thread (gui_block_by_tool b1, after FoamCAD_AssemblyPlace on box)."""

    def test_a_late_reply_after_abort_is_ignored(self):
        released, aborted = [], []
        executor = types.SimpleNamespace(release_slot=released.append, abort_claimed=aborted.append, claimed=set())
        backend = save_driver.ClaimBackend(object(), executor, post=lambda fn: fn(), current=lambda: True)
        backend._active, backend.slot = backend, "w0"
        backend._last = {"request": None, "collected": {}, "on_reply": lambda reply: None}
        backend.abort()
        backend._reply(types.SimpleNamespace(status="done"))     # raised KeyError before
        self.assertEqual(aborted, ["w0"])
        self.assertEqual(released, ["w0"])                     # released once, by the abort

    def test_the_answer_of_a_closed_documents_save_reaches_the_save(self):
        """BUG-5022: nobody heard it, so its files stayed beside the model until the time limit."""
        released, heard = [], []
        executor = types.SimpleNamespace(release_slot=released.append, claimed={"w0": "save"})
        backend = save_driver.ClaimBackend(object(), executor, post=lambda fn: fn(), current=lambda: True)
        backend._active, backend.slot = backend, "w0"
        backend._last = {"request": None, "collected": {}, "on_reply": heard.append}
        backend.close()
        self.assertEqual((released, heard), (["w0"], []))
        backend.close(wait=True)                                # quitting closes it once more
        backend._reply("answer")
        backend._reply("answer")
        self.assertEqual((released, heard), (["w0"], ["answer"]))

    def test_closing_a_document_leaves_another_documents_claim(self):
        """BUG-5022: a backend kept the name of the worker it once used and gave up whatever claim was on it later."""
        released = []
        executor = types.SimpleNamespace(release_slot=released.append, claimed={"w0": "save"})
        backend = save_driver.ClaimBackend(object(), executor, post=lambda fn: fn(), current=lambda: True)
        backend.slot = "w0"
        backend._release()                                      # its own save ended; the next claim is another's
        backend.close()
        self.assertEqual(released, ["w0"])


class TestCloseWithASaveUnderWay(unittest.TestCase):
    """BUG-5022: a Save, the document closed at once and "Discard" answered: the edit that was saved was lost."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.fell = folder.name, []
        self.sched, self.doc, self.backend = Sched(), EngineDoc(folder.name, seq=5), Backend(5)
        self.driver = save_driver.SaveDriver()
        self.job = save_driver.WorkerSave(
            self.doc, self.backend, schedule=self.sched, after=self.sched.after, docs=lambda: {"Doc": self.doc},
            on_finished=lambda job: self.driver.jobs.pop("Doc"), on_fallback=self.fell.append)
        self.job.start()
        self.driver.jobs["Doc"] = self.job

    def test_the_worker_is_waited_for(self):
        self.sched.run()
        later = threading.Timer(0.2, lambda: self.driver.inbox.append(self.backend.deliver))
        later.start()
        self.driver.finish_now("Doc")
        later.join()
        self.assertEqual((self.job.state, self.fell, os.listdir(self.folder)), ("finished", [], ["model.foamcad"]))

    def test_a_save_no_worker_has_begun_is_written_in_the_window(self):
        self.driver.finish_saves()
        self.assertEqual((self.job.state, len(self.fell)), ("fallback", 1))

    def test_a_worker_that_does_not_end_is_not_waited_for_without_end(self):
        self.sched.run()
        with unittest.mock.patch.object(save_driver, "CLOSE_WAIT_S", 0.05):
            self.driver.finish_now("Doc")
        self.assertEqual((self.job.state, len(self.fell)), ("fallback", 1))
        self.backend.deliver()
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_file_the_close_has_just_saved_is_newer(self):
        self.sched.run()
        self.job.superseded = True
        self.driver.finish_now("Doc")
        self.assertEqual((self.job.state, self.fell), ("waiting", []))


class TestQuitWithASaveUnderWay(unittest.TestCase):
    def test_the_files_go_with_the_program(self):
        """BUG-5022: no answer and no timer comes any more when FoamCAD quits."""
        with tempfile.TemporaryDirectory() as folder:
            sched, closed = Sched(), []
            doc, backend = EngineDoc(folder, seq=5), Backend(5)
            backend.close = lambda wait=False: closed.append(wait)
            driver = save_driver.SaveDriver()
            job = save_driver.WorkerSave(doc, backend, schedule=sched, after=sched.after, docs=lambda: {doc.Name: doc})
            job.start()
            sched.run()
            Path(backend.tmp).write_bytes(b"half")
            driver.jobs[doc.Name], driver.backends[doc.Name] = job, backend
            driver.shutdown()
            self.assertEqual((job.state, closed, os.listdir(folder)), ("dropped", [False, True], []))
