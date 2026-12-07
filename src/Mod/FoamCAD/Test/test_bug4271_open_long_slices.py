# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4271: open-time stalls sat inside one C++ stepRestore slice and the records named only
``OpenSession._tick``, so no GUI session could say which document, stage or object cost the time. Each
slice now runs in a stall-monitor stage owned by ``open:<document>`` (detail: the restore stage), and a
slice over LONG_SLICE_MS is kept on the session and logged with the stage and progress before and
after it. Run 16: the C++ session times each object and data file of a slice (RestoreItemClock) and the row
and log line name the slowest one (Document.restoreSlowestItem). Plain CPython; no Qt, no FoamApp."""
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.dirname(_HERE), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from Gui import open_session, stall_monitor  # noqa: E402
from test_open_session import FakeApp, FakeDoc, Scheduler  # noqa: E402
from _module_stubs import patch_modules  # noqa: E402


class StagedDoc(FakeDoc):
    """A restore whose third slice spends 120 ms in the "files" stage."""

    def __init__(self, clock):
        super().__init__("Plate", ["running"] * 4 + ["done"])
        self.clock = clock

    def restoreStage(self):
        return "objects" if self.steps < 2 else ("files" if self.steps < 4 else "after")

    def stepRestore(self, budget):
        result = super().stepRestore(budget)
        self.clock[0] += 0.120 if self.steps == 3 else 0.004
        return result

    def restoreSlowestItem(self):
        return ("file PartShape3.brp (Body.Shape)", 112.04) if self.steps == 3 else ("restore Body", 3.0)


class OldStagedDoc(StagedDoc):
    """A build without the item clock."""

    def __getattribute__(self, name):
        if name == "restoreSlowestItem":
            raise AttributeError(name)
        return super().__getattribute__(name)


class LongSlices(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "plate.foamcad")
        with open(self.path, "wb") as handle:
            handle.write(b"x")
        open_session._ACTIVE[0] = None
        self.addCleanup(open_session._ACTIVE.__setitem__, 0, None)
        hooks = mock.patch.object(open_session, "AFTER_OPEN", [])
        hooks.start()
        self.addCleanup(hooks.stop)

    def run_open(self, doc, clock):
        sched = Scheduler()
        with mock.patch.object(open_session.time, "perf_counter", lambda: clock[0]), \
                mock.patch.object(open_session, "start_shape_prefetch", lambda path: None), \
                mock.patch.object(open_session, "_clear_shape_prefetch", lambda: None):
            session = open_session.OpenSession(self.path, app=FakeApp(doc), schedule=sched, progress=False).start()
            sched.run_all()
        return session

    def test_a_long_slice_names_its_stage_and_progress(self):
        clock = [100.0]
        session = self.run_open(StagedDoc(clock), clock)
        self.assertEqual(session.state, "done")
        self.assertEqual(len(session.long_slices), 1)
        row = session.long_slices[0]
        self.assertEqual((row["slice"], row["ms"], row["stage"]), (3, 120.0, "files"))
        self.assertEqual(row["progress"], 0.2)          # FakeDoc: steps / 10 before the slice
        self.assertEqual((row["stage_after"], row["progress_after"]), ("files", 0.3))
        self.assertEqual((row["item"], row["item_ms"]), ("file PartShape3.brp (Body.Shape)", 112.0))

    def test_a_build_without_the_item_clock_still_records_the_slice(self):
        clock = [100.0]
        session = self.run_open(OldStagedDoc(clock), clock)
        self.assertEqual(session.state, "done")
        self.assertEqual([(r["slice"], r["item"], r["item_ms"]) for r in session.long_slices], [(3, "", -1.0)])

    def test_short_slices_and_an_older_document_record_nothing(self):
        clock = [100.0]
        doc = FakeDoc("Old", ["running", "done"])       # no restoreStage: the open still works
        session = self.run_open(doc, clock)
        self.assertEqual((session.state, session.long_slices), ("done", []))
        self.assertEqual(session._where(), ("", -1.0))

    def test_each_slice_runs_in_a_stage_owned_by_the_open(self):
        monitor = stall_monitor.StallMonitor(100.0, stacks=False)
        clock = [100.0]
        with mock.patch.object(stall_monitor, "_ACTIVE", monitor):
            self.run_open(StagedDoc(clock), clock)
        spans = [s for s in monitor.spans if s["stage"] == "open.restore"]
        self.assertEqual(len(spans), 5)
        self.assertEqual({s["owner"] for s in spans}, {"open:Plate"})
        self.assertEqual([s["detail"] for s in spans], ["objects", "objects", "files", "files", "after"])

    def test_the_log_line_names_the_slowest_item(self):
        lines = []
        console = mock.Mock(PrintLog=lines.append)
        clock = [100.0]
        with patch_modules({"FoamApp": mock.Mock(Console=console)}):
            self.run_open(StagedDoc(clock), clock)
        self.assertEqual(len(lines), 1)
        self.assertIn("slice 3 took 120.0 ms in files", lines[0])
        self.assertIn("slowest: file PartShape3.brp (Body.Shape) 112.0 ms", lines[0])

    def test_listed(self):
        with open(os.path.join(os.path.dirname(_HERE), "CMakeLists.txt"), encoding="utf-8") as handle:
            self.assertIn("Test/test_bug4271_open_long_slices.py", handle.read())


SRC = pathlib.Path(_HERE).resolve().parents[2]


def _source(rel):
    path = SRC / rel
    if not path.is_file():
        raise unittest.SkipTest("C++ source not found at %s (build tree)" % path)
    return path.read_text(encoding="utf-8")


class ItemClockInTheCxxSession(unittest.TestCase):
    """The C++ half (needs a build): every object and data file of a stepped open is an item."""

    def test_clock_keeps_the_slowest_item(self):
        src = _source("App/private/DocumentP.h")
        clock = src[src.index("struct RestoreItemClock"):src.index("struct RestoreObjectsState")]
        self.assertIn("end();\n        name = std::move(item);", clock)
        self.assertIn("if (ms > slowestMs) {", clock)
        self.assertEqual(src.count("RestoreItemClock* clock {nullptr};"), 2)

    def test_restore_loops_name_their_items(self):
        src = _source("App/Document.cpp")
        for item in ('"create " + name', '"restore " + name', '"afterRestore " + obj->getFullName()',
                     '"dependency sort"', '"onDocumentRestored " + obj->getFullName()'):
            self.assertIn("st.clock->begin(%s);" % item, src)
        self.assertNotIn("getNameInDocument());  // FoamCAD BUG-4271", src)

    def test_each_slice_resets_and_stores_its_slowest_item(self):
        src = _source("App/RestoreSession.cpp")
        step = src[src.index("Document::RestoreState Document::stepRestore("):src.index("void Document::abortRestore(")]
        self.assertLess(step.index("s.clock.reset();"), step.index("Running running(s, app);"))
        self.assertIn('s.clock.begin(std::string("<") + stageItem(s.stage) + ">");', step)
        self.assertLess(step.index('s.clock.begin("<finish>");'), step.index("app.signalFinishRestoreDocument(*this);"))
        self.assertIn("s.clock.end();\n        d->lastRestoreItem = s.clock.slowest;", step)
        self.assertIn("s.clock.begin(fileItem(fileEntry));", src)
        self.assertIn("s.objects.clock = &s.clock;", src)
        self.assertIn("s.after.clock = &s.clock;", src)

    def test_python_binding(self):
        self.assertIn("def restoreSlowestItem(self) -> Tuple[str, float]:", _source("App/Document.pyi"))
        self.assertIn("PyObject* DocumentPy::restoreSlowestItem(PyObject* args)", _source("App/DocumentPyImp.cpp"))


if __name__ == "__main__":
    unittest.main()
