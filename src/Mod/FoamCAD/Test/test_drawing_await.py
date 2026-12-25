"""PLAN-019 P7-DRW: ``await_geometry`` never waits, the GUI hook restarts HLR without blocking, the observer skips
change sets, and the op census keeps ``DRAWING.VIEW.AUXILIARY`` non-instant (plain CPython, no Qt)."""
from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import json
import sys
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from foamcad.drawing import handlers as H  # noqa: E402
from foamcad.drawing import observer as OBS  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, _MODULE / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


READY = _load("drawing_ready_under_test", "Gui/drawing_ready.py")


class FakeView:
    TypeId = "TechDraw::DrawViewPart"

    def __init__(self, name="View", edges=(), appears_after=None):
        self.Name = name
        self.edges = list(edges)
        self.appears_after = appears_after  # number of getVisibleEdges() calls before edges show up
        self.calls = 0
        self.touched = 0
        self.gone = False

    def getVisibleEdges(self):
        if self.gone:
            raise ReferenceError("deleted")
        self.calls += 1
        if self.appears_after is not None and self.calls > self.appears_after:
            return ["e1"]
        return list(self.edges)

    def touch(self):
        self.touched += 1


def _gui(up):
    stub = types.ModuleType("FoamApp")
    stub.GuiUp = up
    return patch_modules({"FoamApp": stub})


def _no_sleep():
    return patch.object(time, "sleep", side_effect=AssertionError("await_geometry must never sleep"))


class AwaitGeometry(unittest.TestCase):
    def test_returns_when_edges_exist_in_gui(self):
        with _gui(True), _no_sleep():
            H.await_geometry(FakeView(edges=["e"]))

    def test_raises_pending_when_gui_and_no_edges(self):
        with _gui(True), _no_sleep():
            view = FakeView("V1")
            with self.assertRaises(H.GeometryPending) as cm:
                H.await_geometry(view)
        self.assertEqual(cm.exception.code, "GEOMETRY_PENDING")
        self.assertTrue(cm.exception.retryable)
        self.assertEqual(view.calls, 1, "no polling")

    def test_headless_empty_view_returns(self):
        with _gui(False), _no_sleep():
            H.await_geometry(FakeView())

    def test_no_foamapp_is_headless(self):
        with patch_modules({"FoamApp": None}), _no_sleep():
            H.await_geometry(FakeView())

    def test_handler_wrapper_fails_with_code_and_message(self):
        ctx = SimpleNamespace(command=SimpleNamespace(command_id="DRAWING.VIEW.BASE"))
        with _gui(True), _no_sleep():
            with self.assertRaises(Exception) as cm:
                H._await_view(ctx, FakeView("V1"))
        text = str(cm.exception)
        self.assertIn("view V1 has no finished drawing yet; " + H.PENDING_MESSAGE, text)  # BUG-4262: plain words
        self.assertEqual(type(cm.exception).__name__, "GeometryError")

    def test_no_event_pump_left(self):
        self.assertFalse(hasattr(H, "EVENT_PUMP"))
        self.assertFalse(hasattr(H, "set_event_pump"))


class Scheduler:
    """A manual timer queue standing in for QTimer.singleShot."""

    def __init__(self):
        self.q = []
        self.delays = []

    def __call__(self, delay, fn):
        self.delays.append(delay)
        self.q.append(fn)

    def run(self, limit=1000):
        while self.q and limit:
            self.q.pop(0)()
            limit -= 1


class WhenReady(unittest.TestCase):
    def test_immediate(self):
        got = []
        sched = Scheduler()
        READY.when_geometry_ready(FakeView(edges=["e"]), got.append, schedule=sched)
        self.assertEqual(len(got), 1)
        self.assertEqual(sched.delays, [])

    def test_polls_with_backoff_then_calls(self):
        got = []
        sched = Scheduler()
        view = FakeView(appears_after=6)
        READY.when_geometry_ready(view, got.append, schedule=sched)
        self.assertEqual(got, [])
        sched.run()
        self.assertEqual(got, [view])
        self.assertEqual(sched.delays[0], 50)
        self.assertTrue(all(b >= a for a, b in zip(sched.delays, sched.delays[1:])))
        self.assertLessEqual(max(sched.delays), 250)

    def test_timeout_gives_none(self):
        now = [0.0]
        got = []
        sched = Scheduler()

        def tick(delay, fn):
            now[0] += delay / 1000.0
            sched(delay, fn)

        READY.when_geometry_ready(FakeView(), got.append, timeout_s=1.0, schedule=tick, clock=lambda: now[0])
        sched.run()
        self.assertEqual(got, [None])

    def test_deleted_view_gives_none(self):
        got = []
        sched = Scheduler()
        view = FakeView()
        READY.when_geometry_ready(view, got.append, schedule=sched)
        view.gone = True
        sched.run()
        self.assertEqual(got, [None])

    def test_never_sleeps_or_pumps(self):
        with _no_sleep():
            sched = Scheduler()
            READY.when_geometry_ready(FakeView(appears_after=3), lambda v: None, schedule=sched)
            sched.run()
        src = (_MODULE / "Gui" / "drawing_ready.py").read_text(encoding="utf-8")
        for word in ("processEvents", "sleep(", "QEventLoop", ".join(", ".wait("):
            self.assertNotIn(word, src)


class FakeDoc:
    def __init__(self, objs):
        self.objs = {o.Name: o for o in objs}
        self.Objects = list(objs)
        self.recomputed = []

    def getObject(self, name):
        return self.objs.get(name)

    def recompute(self, objs):
        self.recomputed.append([o.Name for o in objs])


def _ref(name, kind="object"):
    return SimpleNamespace(kind=kind, identifier=name)


class AfterApply(unittest.TestCase):
    def test_restarts_only_hlr_views_one_per_tick_then_refreshes(self):
        v1, v2 = FakeView("V1", appears_after=1), FakeView("V2", appears_after=2)
        dim = SimpleNamespace(Name="D", TypeId="TechDraw::DrawViewDimension")
        page = SimpleNamespace(Name="Page", TypeId="TechDraw::DrawPage")
        doc = FakeDoc([v1, v2, dim, page])
        result = SimpleNamespace(created=[_ref("Page"), _ref("V1"), _ref("D")],
                                 modified=[_ref("V2"), _ref("V1"), _ref("X", "region")])
        facade = SimpleNamespace(_document=doc)
        sched = Scheduler()
        refreshed = []
        with patch("foamcad.drawing.handlers.has_tracked", return_value=True), \
                patch("foamcad.drawing.handlers.refresh_document", side_effect=lambda d: refreshed.append(d)):
            READY.after_apply(facade, None, result, schedule=sched)
            self.assertEqual(doc.recomputed, [], "nothing runs inside the apply call")
            sched.q.pop(0)()
            self.assertEqual(doc.recomputed, [["V1"]], "one view per tick")
            sched.run()
        self.assertEqual(doc.recomputed, [["V1"], ["V2"]])
        self.assertEqual((v1.touched, v2.touched), (1, 1))
        self.assertEqual(refreshed, [doc], "dimensions re-bound once, after the last view has edges")

    def test_no_views_does_nothing(self):
        doc = FakeDoc([])
        sched = Scheduler()
        READY.after_apply(SimpleNamespace(_document=doc), None,
                          SimpleNamespace(created=[_ref("Box")], modified=[]), schedule=sched)
        self.assertEqual(sched.q, [])


class ObserverSkip(unittest.TestCase):
    def _run(self, applying):
        calls = []
        doc = SimpleNamespace(Objects=[], ApplyingChangeSet=applying)
        with patch("foamcad.drawing.handlers.has_tracked", side_effect=lambda o: calls.append(1) or False):
            OBS._DrawingObserver().slotRecomputedDocument(doc)
        return calls

    def test_skips_while_applying_a_change_set(self):
        self.assertEqual(self._run(True), [])

    def test_runs_otherwise(self):
        self.assertEqual(self._run(False), [1])


class OlderDrawingsSkip(unittest.TestCase):
    """BUG-4897: a file is looked at once, when it is first activated after it was read, and never inside a change set."""

    def test_only_a_file_just_read_and_not_a_change_set(self):
        doc = SimpleNamespace(Name="Old", Objects=[object()], Restoring=True, ApplyingChangeSet=False)
        observer = READY.OlderDrawings()
        with patch.object(READY, "show_as_printed") as shown:
            observer.slotActivateDocument(doc)  # not created in this session
            observer.slotCreatedDocument(doc)
            observer.slotActivateDocument(doc)  # still being read
            doc.Restoring, doc.ApplyingChangeSet = False, True
            observer.slotActivateDocument(doc)
            shown.assert_not_called()
            doc.ApplyingChangeSet = False
            observer.slotActivateDocument(doc)
            observer.slotActivateDocument(doc)
            shown.assert_called_once_with(doc)


class CensusOverride(unittest.TestCase):
    def test_regenerated_census_keeps_auxiliary_non_instant(self):
        census = _load("op_census_under_test", "Distribution/op_census.py")
        fast = [(1.0, 1, 10.0, "check")] * census.MIN_N
        pools = {"DRAWING.VIEW.AUXILIARY": fast, "DRAWING.VIEW.BASE": fast}
        ops, _short = census._aggregate(pools, ["DRAWING.VIEW.AUXILIARY", "DRAWING.VIEW.BASE"])
        self.assertIs(ops["DRAWING.VIEW.AUXILIARY"]["instant"], False)
        self.assertIn("instant_override", ops["DRAWING.VIEW.AUXILIARY"])
        self.assertIs(ops["DRAWING.VIEW.BASE"]["instant"], True, "other ops keep the timing rule")
        self.assertNotIn("instant_override", ops["DRAWING.VIEW.BASE"])

    def test_committed_census_agrees(self):
        data = json.loads((_MODULE / "Resources" / "instant-ops.json").read_text(encoding="utf-8"))
        self.assertIs(data["ops"]["DRAWING.VIEW.AUXILIARY"]["instant"], False)


    def test_new_sheet_never_waits_for_a_worker(self):
        """BUG-3643: 20 ms of work (no geometry) was queued behind busy workers for about 3 minutes."""
        from foamcad.sched import scheduler
        census = _load("op_census_sheet", "Distribution/op_census.py")
        ops, _short = census._aggregate({"DRAWING.NEW_SHEET": [(20.0, 1, 10.0, "check")] * census.MIN_N}, ["DRAWING.NEW_SHEET"])
        self.assertIs(ops["DRAWING.NEW_SHEET"]["instant"], True)
        self.assertIn("DRAWING.NEW_SHEET", scheduler.instant_ops())


class NoSynchronousHlr(unittest.TestCase):
    def test_registered_drawing_handlers_never_switch_hlr_inline(self):
        """BUG-4262 replaces the BUG-2232 `synchronous` wrapper: HLR stays on TechDraw's thread in the GUI."""
        import foamcad.drawing as D
        calls = []
        with patch_modules({"TechDraw": types.SimpleNamespace(setSynchronous=calls.append)}):
            for handler in D.DRAWING_HANDLERS.values():
                self.assertNotIn("setSynchronous", handler.__code__.co_names)
        self.assertEqual(calls, [])

if __name__ == "__main__":
    unittest.main()
