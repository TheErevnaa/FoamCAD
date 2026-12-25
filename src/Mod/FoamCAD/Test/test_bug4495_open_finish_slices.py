# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4495: the stepped open ran every after-open hook in its last tick: 250-440 ms on W3a-2 and BP4 (the ribbon's
load refresh of all 872 buttons, the first note's message imports), 2.8-4.1 s on the airliner (the missing
reference scan parsed its 74 MB Document.xml). Each hook now has its own tick, the scan runs in slices and parses
nothing when the file names no other file, and the ribbon refreshes only the buttons on show in its tick. Plain
CPython."""
from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
import unittest.mock
import zipfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_MODULE))

from _module_stubs import ModuleStubs  # noqa: E402
from foamcad.cad import pack_and_go  # noqa: E402
from Gui import import_warmup, open_session  # noqa: E402
from test_open_session import FakeApp, FakeDoc, Scheduler  # noqa: E402

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _STUBS.stubs["FoamApp"] = types.SimpleNamespace(Console=types.SimpleNamespace(PrintLog=lambda *_: None,
                                                                                    PrintWarning=lambda *_: None))
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")
with _STUBS:
    from Gui import ribbon  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_LINKED = ('<?xml version="1.0" encoding="utf-8"?><Document><ObjectData>'
           '<Object name="Shaft"><Properties><Property name="LinkedObject" type="App::PropertyXLink">'
           '<XLink file="parts/M7.foamcad" stamp="" name="Shaft"/></Property></Properties></Object>'
           '</ObjectData></Document>')


def _archive(folder, xml, name="A1.foamcad"):
    path = os.path.join(folder, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Document.xml", xml)
    return path


class HooksInTheirOwnTicks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "model.foamcad")
        Path(self.path).write_bytes(b"x")
        open_session._ACTIVE[0] = None

    def tearDown(self):
        open_session._ACTIVE[0] = None
        self.tmp.cleanup()

    def _open(self, hooks, doc=None, slice_ms=8.0):
        doc = doc or FakeDoc("model", ["done"])
        app = FakeApp(doc)
        sched, done, errors = Scheduler(), [], []
        with unittest.mock.patch.object(open_session, "AFTER_OPEN", list(hooks)):
            session = open_session.OpenSession(self.path, app=app, schedule=sched, progress=False, slice_ms=slice_ms,
                                               on_done=done.append, on_error=errors.append).start()
            sched.queue.pop(0)()  # the slice that ends the restore
        return session, app, sched, done, errors

    def test_one_hook_per_tick_then_the_callback(self):
        ran = []
        session, _app, sched, done, _errors = self._open([lambda d, p: ran.append("a"), lambda d, p: ran.append("b")])
        self.assertEqual((session.state, ran, done), ("done", [], []))  # nothing in the restore's last tick
        sched.queue.pop(0)()
        self.assertEqual((ran, done), (["a"], []))
        sched.queue.pop(0)()
        self.assertEqual(ran, ["a", "b"])
        self.assertEqual(len(done), 1)
        self.assertEqual(sched.queue, [])

    def test_a_hook_marked_at_once_runs_in_the_last_slice(self):  # BUG-5034
        ran = []

        def enable(_d, _p):
            ran.append("enable")
            raise RuntimeError("reported, the others still run")

        enable.at_once = True
        _session, _app, sched, done, _errors = self._open([lambda d, p: ran.append("a"), enable])
        self.assertEqual((ran, done), (["enable"], []))
        sched.run_all()
        self.assertEqual((ran, len(done)), (["enable", "a"], 1))

    def test_a_stepped_hook_runs_in_slices(self):
        steps = []

        def hook(_d, _p):
            raise AssertionError("the steps are run, not the hook")

        def stepped(_d, _p):
            for n in range(4):
                steps.append(n)
                yield

        hook.steps = stepped
        _session, _app, sched, done, _errors = self._open([hook], slice_ms=0.0)
        ticks = 0
        while sched.queue:
            sched.queue.pop(0)()
            ticks += 1
        self.assertEqual(steps, [0, 1, 2, 3])
        self.assertGreater(ticks, 2)  # one step per slice when the slice is 0 ms
        self.assertEqual(len(done), 1)

    def test_a_document_closed_between_the_hooks_reports_instead_of_done(self):
        _session, app, sched, done, errors = self._open([lambda d, p: app.closeDocument(d.Name), lambda d, p: None])
        sched.run_all()
        self.assertEqual(done, [])
        self.assertTrue(errors and errors[0].startswith("cancelled"), errors)

    def test_the_missing_reference_note_is_stepped(self):
        self.assertIs(open_session.note_missing_references.steps, open_session._missing_reference_steps)


class MissingReferencesInSteps(unittest.TestCase):
    def test_same_rows_as_the_one_call_in_many_steps(self):
        folder = tempfile.mkdtemp()
        path = _archive(folder, _LINKED.replace("<ObjectData>", "<ObjectData>" + "<Object name='Pad'/>" * 4000))
        steps = pack_and_go.iter_missing_references(path, chunk=4096)
        count = 0
        while True:
            try:
                next(steps)
                count += 1
            except StopIteration as stop:
                rows = stop.value
                break
        self.assertGreater(count, 10)
        self.assertEqual(rows, pack_and_go.missing_references(path))
        self.assertEqual([(r["owner"], r["reason"]) for r in rows], [("Shaft", "file_missing")])

    def test_a_file_naming_no_other_file_is_not_parsed(self):
        folder = tempfile.mkdtemp()
        path = _archive(folder, '<Document><ObjectData><Object name="Pad"><Properties><Property name="Placement">'
                                '<PropertyPlacement/></Property></Properties></Object></ObjectData></Document>')
        with unittest.mock.patch.object(pack_and_go.ET, "XMLParser", side_effect=AssertionError("parsed")):
            self.assertEqual(pack_and_go.missing_references(path), [])

    def test_an_unreadable_file_still_raises(self):
        folder = tempfile.mkdtemp()
        bad = os.path.join(folder, "bad.foamcad")
        Path(bad).write_bytes(b"not a zip")
        with self.assertRaises(pack_and_go.PackError):
            pack_and_go.missing_references(bad)


class RibbonLoadRefreshStopsAtTheVisibleButtons(unittest.TestCase):
    def test_stops_at_visible_done_and_syncs_the_buttons_on_show(self):
        queue, synced, updated, steps = [], [], [], []

        def refresh():
            for n in range(3):
                steps.append(n)
                yield
            yield ribbon.VISIBLE_DONE
            for n in range(3, 900):
                steps.append(n)
                yield

        trigger = ribbon.RefreshTrigger(refresh, lambda delay, fn: queue.append(fn), clock=lambda: 5.0,
                                        sync=lambda: synced.append(1), update=lambda: updated.append(1))
        trigger.load_finished(object(), "a.FCStd")
        self.assertEqual(steps, [0, 1, 2])  # the hidden buttons and menus wait for the sliced pass
        self.assertEqual((updated, synced), ([1], []))
        self.assertEqual(len(queue), 1)  # request(): the full first pass follows

    def test_the_first_open_imports_are_warmed(self):
        self.assertTrue({"Gui.result_text", "foamcad.facade.messages"} <= set(import_warmup.FIRST_USE_MODULES))


if __name__ == "__main__":
    unittest.main()
