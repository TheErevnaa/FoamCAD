# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4262: drawing operations never run TechDraw's hidden-line removal (HLR) inline on the GUI thread.

The hang (hang-210396, W4d-2 on the A1 assembly): a drawing handler run in the GUI process (instant, or pinned because
A1 links other files) switched ``TechDraw.setSynchronous`` on and recomputed the document, so a touched detail view ran
``GeometryObject::projectShape`` on the GUI thread for over 5 s. Now no handler forces HLR inline: a view still drawing
on TechDraw's thread is named in a ``drawing_pending`` artifact (the GUI checks it when done), layout estimates its
size from the model, and the scheduler holds a GUI-process drawing operation while a view is still drawing.
Fakes only; plain CPython.
"""
from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.drawing import assembly_handlers as AH  # noqa: E402
from foamcad.drawing import handlers as H  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from test_sched_preview import _Executor, _Journal, _command  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, _MODULE / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


READY = _load("drawing_ready_4262", "Gui/drawing_ready.py")


def _gui(up):
    stub = types.ModuleType("FoamApp")
    stub.GuiUp = up
    return patch_modules({"FoamApp": stub})


class View:
    """A TechDraw view: ``waiting`` None means a build without FoamCAD's ``waitingForResult`` binding."""

    TypeId = "TechDraw::DrawViewPart"

    def __init__(self, name="V", edges=(), waiting=None, state=()):
        self.Name = self.Label = name
        self.edges = list(edges)
        self.State = list(state)
        if waiting is not None:
            self.waiting = waiting
            self.waitingForResult = lambda: self.waiting

    def getVisibleEdges(self):
        return list(self.edges)


def _ctx(op="DRAWING.VIEW.BASE"):
    return SimpleNamespace(command=SimpleNamespace(command_id=op), artifacts=[], deferred=None)


class NoInlineHlr(unittest.TestCase):
    def test_no_foamcad_code_switches_techdraw_to_synchronous(self):
        hits = [str(p.relative_to(_MODULE)) for p in list((_MODULE / "foamcad").rglob("*.py")) +
                list((_MODULE / "Gui").rglob("*.py")) if "setSynchronous(" in p.read_text(encoding="utf-8")]
        self.assertEqual(hits, [], "the hang came from setSynchronous around a GUI-thread recompute")

    def test_registered_handlers_are_the_plain_handlers(self):
        import foamcad.drawing as D
        self.assertIs(D.DRAWING_HANDLERS["DRAWING.VIEW.BASE"], H.DRAWING_HANDLERS["DRAWING.VIEW.BASE"])
        self.assertFalse(hasattr(H, "synchronous"))


class ViewState(unittest.TestCase):
    def test_states_in_the_gui(self):
        with _gui(True):
            self.assertEqual(H.view_state(View(edges=["e"], waiting=True)), "pending", "old edges while redrawing")
            self.assertEqual(H.view_state(View(edges=["e"], waiting=False)), "ready")
            self.assertEqual(H.view_state(View(waiting=False)), "empty", "finished with nothing")
            self.assertEqual(H.view_state(View()), "pending", "no binding: no edges counts as still drawing")
            self.assertEqual(H.view_state(View(edges=["e"])), "ready")

    def test_headless_runs_hlr_inline(self):
        with _gui(False):
            self.assertEqual(H.view_state(View()), "empty")
            self.assertEqual(H.view_state(View(edges=["e"], waiting=True)), "ready")
        self.assertEqual(H.view_state(View(waiting=True), gui=True), "pending", "the GUI's callers force it")


class CheckView(unittest.TestCase):
    def test_a_view_still_drawing_is_named_not_waited_for(self):
        ctx = _ctx()
        with _gui(True):
            H._check_view(ctx, View("Front", waiting=True))
            H._check_view(ctx, View("Top"))
            H._check_view(ctx, View("Front", waiting=True))
        pending = [a for a in ctx.artifacts if a.kind == H.PENDING_ARTIFACT]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].payload["views"], ["Front", "Top"])

    def test_empty_and_invalid_views_still_fail(self):
        with _gui(True):
            with self.assertRaises(Exception) as cm:
                H._check_view(_ctx(), View("E", waiting=False))
            self.assertIn("no visible edges", str(cm.exception))
            with self.assertRaises(Exception) as cm:
                H._check_view(_ctx(), View("I", waiting=False, state=["Invalid"]))
            self.assertIn("failed to recompute", str(cm.exception))
        with _gui(False):
            with self.assertRaises(Exception):
                H._check_view(_ctx(), View("Headless"))

    def test_edge_count_is_none_while_drawing(self):
        with _gui(True):
            self.assertIsNone(H.edge_count(View(edges=["a"], waiting=True)))
            self.assertEqual(H.edge_count(View(edges=["a", "b"], waiting=False)), 2)

    def test_a_reader_of_a_view_still_drawing_refuses_in_plain_words(self):
        with _gui(True):
            with self.assertRaises(Exception) as cm:
                H._await_view(_ctx("DRAWING.EXPORT.PDF"), View("Front", edges=["e"], waiting=True))
        text = str(cm.exception)
        self.assertIn("still being drawn", text)
        for developer in ("FOAMCAD_EXECUTION", "pool", "GEOMETRY_PENDING"):
            self.assertNotIn(developer, text)


def _p(x, y, z):
    return SimpleNamespace(x=x, y=y, z=z)


class _Edge:
    def __init__(self, a, b):
        self.a, self.b = a, b

    def discretize(self, n):
        return [_p(*(a + (b - a) * i / (n - 1) for a, b in zip(self.a, self.b))) for i in range(n)]


def _source(*edges):
    return SimpleNamespace(Name="Sk", Shape=SimpleNamespace(isNull=lambda: False, Edges=[_Edge(*e) for e in edges]))


class EmptyAdviceBug4430(unittest.TestCase):
    """BUG-4430: a finished view with no visible edges names the cause it can see: every source edge is a straight
    line along the view direction (a sketch line drawn straight away from the viewer), not "not a solid"."""

    def _view(self, direction, *sources, name="Top"):
        view = View(name, waiting=False)
        view.Direction, view.Source = _p(*direction), list(sources)
        return view

    def test_lines_along_the_direction_are_seen_end_on(self):
        view = self._view((0, 0, 1), _source(((0, 0, 0), (0, 0, 25)), ((10, 0, 5), (10, 0, -5))))
        self.assertTrue(H.seen_end_on(view))
        self.assertEqual(H.empty_advice(view), H.END_ON_ADVICE)
        with _gui(True), self.assertRaises(Exception) as cm:
            H._check_view(_ctx(), view)
        self.assertIn("Top has no visible edges; from this direction every edge", str(cm.exception))
        self.assertNotIn("solids or faces", str(cm.exception))

    def test_any_edge_across_the_direction_keeps_the_general_advice(self):
        for edges in ((((0, 0, 0), (0, 0, 25)), ((0, 0, 0), (5, 0, 0))), (((0, 0, 0), (1, 0, 25)),)):
            view = self._view((0, 0, 1), _source(*edges))
            self.assertFalse(H.seen_end_on(view))
            self.assertEqual(H.empty_advice(view), H.EMPTY_ADVICE)

    def test_views_without_direction_or_edges_keep_the_general_advice(self):
        self.assertEqual(H.empty_advice(View("Plain", waiting=False)), H.EMPTY_ADVICE)
        self.assertFalse(H.seen_end_on(self._view((0, 0, 1))))
        self.assertFalse(H.seen_end_on(self._view((0, 0, 1), _source())))

    def test_the_gui_status_after_drawing_names_the_same_cause(self):
        view = self._view((0, -1, 0), _source(((0, 0, 0), (0, 30, 0))), name="SkView")
        view.waiting = True
        said = WatchPending._watch(WatchPending(), view, steps=[lambda: setattr(view, "waiting", False)])
        self.assertEqual(len(said), 1)
        self.assertIn("SkView has no visible edges; from this direction every edge", said[0])
        self.assertIn("(Undo removes the view)", said[0])


class LayoutWithoutEdges(unittest.TestCase):
    def test_extent_of_a_view_still_drawing_comes_from_its_sources(self):
        box = SimpleNamespace(XMin=0, YMin=0, ZMin=0, XMax=100, YMax=40, ZMax=10)
        source = SimpleNamespace(Shape=SimpleNamespace(BoundBox=box))
        vec = lambda x, y, z: SimpleNamespace(x=x, y=y, z=z)  # noqa: E731
        view = View("S", waiting=True)
        view.Source, view.Scale = [source], 0.5
        view.Direction, view.XDirection = vec(0, -1, 0), vec(1, 0, 0)   # front: width X, height Z
        with _gui(True):
            self.assertEqual(AH._extent(view), (50.0, 5.0))
            view.waiting, view.edges = False, []
            self.assertEqual(AH._extent(view), (0.0, 0.0), "a finished empty view has no extent")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Timers:
    def __init__(self, clock):
        self.q, self.clock = [], clock

    def __call__(self, delay, fn):
        self.q.append((delay, fn))

    def run(self, limit=2000):
        while self.q and limit:
            delay, fn = self.q.pop(0)
            self.clock.now += delay / 1000.0
            fn()
            limit -= 1


class Doc:
    def __init__(self, *objs):
        self.objs = {o.Name: o for o in objs}
        self.Objects = list(objs)

    def getObject(self, name):
        return self.objs.get(name)


def _result(*names):
    return SimpleNamespace(artifacts=[SimpleNamespace(kind=H.PENDING_ARTIFACT, payload={"views": list(names)})])


class WatchPending(unittest.TestCase):
    def _watch(self, *views, steps=None, timeout_s=60.0):
        clock = Clock()
        timers = Timers(clock)
        said = []
        READY.watch_pending(Doc(*views), _result(*[v.Name for v in views]), report=said.append, schedule=timers,
                            timeout_s=timeout_s, clock=clock)
        self.assertEqual(said, [], "nothing is said while the call runs")
        for step in steps or ():
            timers.q and timers.q.pop(0)[1]()
            step()
        timers.run()
        return said

    def test_finished_with_edges_says_nothing(self):
        view = View("Front", waiting=True)
        def done():
            view.waiting, view.edges = False, ["e"]
        self.assertEqual(self._watch(view, steps=[done]), [])

    def test_finished_empty_is_reported_once(self):
        view = View("Iso", waiting=True)
        def done():
            view.waiting = False
        said = self._watch(view, steps=[done])
        self.assertEqual(len(said), 1)
        self.assertIn("Iso has no visible edges", said[0])

    def test_still_drawing_after_the_limit_is_reported(self):
        said = self._watch(View("Big", waiting=True), timeout_s=1.0)
        self.assertEqual(len(said), 1)
        self.assertIn("still being drawn", said[0])

    def test_a_view_undone_meanwhile_says_nothing(self):
        view = View("Gone", waiting=True)
        doc = Doc(view)
        clock = Clock()
        timers = Timers(clock)
        said = []
        READY.watch_pending(doc, _result("Gone"), report=said.append, schedule=timers, clock=clock, timeout_s=1.0)
        doc.objs.clear()
        timers.run()
        self.assertEqual(said, [])

    def test_waits_for_the_new_drawing_not_the_old_edges(self):
        got = []
        view = View("Front", edges=["old"], waiting=True)
        timers = Timers(Clock())
        READY.when_geometry_ready(view, got.append, schedule=timers)
        self.assertEqual(got, [])
        view.waiting = False
        timers.run()
        self.assertEqual(got, [view])


class PinnedHold(unittest.TestCase):
    def test_hold_is_for_drawing_operations_while_a_view_draws_and_has_a_limit(self):
        clock = Clock()
        view = View("Detail", waiting=True)
        view.TypeId = "TechDraw::DrawViewDetail"
        hold = READY.pinned_hold(Doc(view, SimpleNamespace(Name="Body", TypeId="PartDesign::Body")), clock=clock)
        task = lambda op: SimpleNamespace(command=SimpleNamespace(command_id=op), extra={})  # noqa: E731
        self.assertFalse(hold(task("CAD.DISPLAY.SET")))
        drawing = task("DRAWING.EXPORT.PDF")
        self.assertTrue(hold(drawing))
        view.waiting = False
        self.assertTrue(hold(drawing), "BUG-4432: one settle step after the last view finished")
        clock.now += READY.SETTLE_S
        self.assertFalse(hold(drawing))
        view.waiting = True
        clock.now += READY.HOLD_LIMIT_S
        self.assertFalse(hold(drawing), "never held for ever")

    def test_an_operation_that_never_waited_starts_at_once_and_a_redraw_restarts_the_settle(self):
        # BUG-4432: the settle step only follows a wait; a view that draws again during it restarts the wait
        clock = Clock()
        view = View("Front", waiting=False)
        hold = READY.pinned_hold(Doc(view), clock=clock)
        task = lambda: SimpleNamespace(command=SimpleNamespace(command_id="DRAWING.EXPORT.PDF"), extra={})  # noqa: E731
        self.assertFalse(hold(task()))
        waited = task()
        view.waiting = True
        self.assertTrue(hold(waited))
        view.waiting = False
        self.assertTrue(hold(waited))
        clock.now += READY.SETTLE_S / 2
        view.waiting = True
        self.assertTrue(hold(waited))
        view.waiting = False
        clock.now += READY.SETTLE_S / 2
        self.assertTrue(hold(waited), "the settle counts from the last finish")
        clock.now += READY.SETTLE_S
        self.assertFalse(hold(waited))

    def test_views_busy_ignores_objects_without_the_binding(self):
        self.assertFalse(READY.views_busy(Doc(View("Old"))))


class _Facade:
    def __init__(self):
        self.journal, self.head, self.scheduler = _Journal(), "r1", None
        self.document = SimpleNamespace(Name="D")
        self.executed = []

    def execute(self, command):
        self.executed.append(command.command_id)
        return SimpleNamespace(status=SimpleNamespace(value="committed"))

    def footprint(self, command):
        from foamcad.facade.footprint import Footprint
        return Footprint(whole_document=True, whole_write=True)


class SchedulerHold(unittest.TestCase):
    def test_a_held_pinned_drawing_task_waits_without_blocking_then_runs(self):
        deferred = []
        facade = _Facade()
        sched = Scheduler(facade, _Executor(), defer=lambda seconds, fn: deferred.append(fn))
        busy = [True]
        sched.pinned_hold = lambda task: busy[0]
        receipt = sched.submit(_command(op="DRAWING.EXPORT.PDF", sheet="Page", path="x.pdf"))
        self.assertEqual((receipt.state, facade.executed), ("queued", []), "submit returned without running it")
        self.assertEqual(len(deferred), 1, "one re-admit is scheduled")
        deferred.pop()()
        self.assertEqual((receipt.state, len(deferred)), ("queued", 1))
        busy[0] = False
        deferred.pop()()
        self.assertEqual(facade.executed, ["DRAWING.EXPORT.PDF"])
        self.assertTrue(receipt.done)

    def test_no_hold_runs_a_pinned_task_at_once(self):
        facade = _Facade()
        sched = Scheduler(facade, _Executor(), defer=lambda seconds, fn: None)
        sched.submit(_command(op="DRAWING.EXPORT.PDF", sheet="Page", path="x.pdf"))
        self.assertEqual(facade.executed, ["DRAWING.EXPORT.PDF"])

    def test_a_failing_hold_never_blocks(self):
        facade = _Facade()
        sched = Scheduler(facade, _Executor(), defer=lambda seconds, fn: None)
        sched.pinned_hold = lambda task: 1 / 0
        sched.submit(_command(op="DRAWING.EXPORT.PDF", sheet="Page", path="x.pdf"))
        self.assertEqual(facade.executed, ["DRAWING.EXPORT.PDF"])


class GuiWiring(unittest.TestCase):
    def test_gui_installs_the_hold_and_watches_pending_views(self):
        host = (_MODULE / "Gui" / "job_host.py").read_text(encoding="utf-8")
        self.assertIn("scheduler.pinned_hold = pinned_hold(doc)", host)
        commands = (_MODULE / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn("watch_pending(doc, result)", commands)

    def test_binding_is_declared_for_the_build(self):
        src = _MODULE.parent / "TechDraw" / "App"
        if not src.is_dir():
            self.skipTest("TechDraw sources not beside this module")
        self.assertIn("def waitingForResult(self) -> bool:", (src / "DrawViewPart.pyi").read_text(encoding="utf-8"))
        self.assertIn("DrawViewPartPy::waitingForResult", (src / "DrawViewPartPyImp.cpp").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
