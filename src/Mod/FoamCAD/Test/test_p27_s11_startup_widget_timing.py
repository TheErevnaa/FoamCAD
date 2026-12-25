# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 13 lane D, BUG-4459: the ~2 s start-up widget turn is split.

R29 "named" the 2.1 s start-up block from where the watcher's 2 s snapshot landed (the ribbon's hmac import, the
status bar toggle). Those were points inside one span: ``install_widgets`` ran all 15 installers in one event turn
and the ribbon built all 16 tab pages in it (~1.3 s on the lead PC). Lead decision Q-D1 (a)+(b):
  (a) the ribbon builds only the landing tab (Design) at start-up; every other page is built when first shown, and
      the rest one per event turn after start-up (``ribbon.ensure_pages`` builds them at once for a check);
  (b) the installers run one per event turn (``Gui.startup_turns``); the first pass logs each one's ms and sets
      ``FoamGui.__foamcad_shell_ready__``, which the gui_evidence driver waits for.
BUG-4509 (run 3): the one-per-turn pass took 3.0-3.5 s for ~0.42 s of work, because the ribbon's idle page builder
took a turn between every two turns of the pass. Light installers now share a turn, the ribbon and the workers keep
their own, and the page builder starts after the pass (``after_pass``).
BUG-4522 (run 7): the share was time-based, so a slow light installer split it into a sixth turn (up to 1.2 s); the
turns are now fixed (``TURN_STARTS``) and the workers go last.
Runs in plain CPython; the ribbon part with PySide6 offscreen and FoamApp / FoamGui stubbed.
"""
from __future__ import annotations

import ast
import os
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

from Gui import startup_turns  # noqa: E402
from Gui.startup_turns import TURN_STARTS, after_pass, run_one_per_turn  # noqa: E402

INITGUI = MODULE / "InitGui.py"
DRIVER = MODULE / "Distribution" / "gui_evidence.py"

try:
    import PySide6
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    PySide6 = None

if PySide6 is not None:
    _PYSIDE = types.ModuleType("PySide")
    _PYSIDE.QtCore, _PYSIDE.QtGui, _PYSIDE.QtWidgets = QtCore, QtGui, QtWidgets
    _STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock(), "PySide": _PYSIDE})
    with _STUBS:
        from Gui import ribbon
        from Gui.ribbon_spec import TAB_BY_LABEL
    setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def function(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)


def _initgui_order():
    """The installer labels of InitGui's ``install_widgets`` specs, in order."""
    source = INITGUI.read_text(encoding="utf-8")
    widgets = function(function(ast.parse(source), "_install_gui_shell"), "install_widgets")
    specs = next(n.value for n in ast.walk(widgets) if isinstance(n, ast.Assign) and n.targets[0].id == "specs")
    return [ast.literal_eval(item)[0] for item in specs.elts]


INITGUI_ORDER = _initgui_order()


class OnePerTurn(unittest.TestCase):
    """(b) on a stand-in event loop: each queued callback is one turn."""

    def setUp(self):
        self.calls = []

    def run_steps(self, steps):
        turns, log, results = [], [], []
        run_one_per_turn(steps, turns.append, results.append)
        log.append(list(self.calls))
        while turns:
            self.calls.clear()
            turns.pop(0)()
            log.append(list(self.calls))
        return log, results

    def step(self, label, fail=False):
        def fn():
            self.calls.append(label)
            if fail:
                raise RuntimeError(label + " not yet")
        return label, fn

    def test_each_installer_has_a_turn_of_its_own(self):
        log, results = self.run_steps([self.step("ribbon"), self.step("structure"), self.step("status bar")])
        self.assertEqual(log, [["ribbon"], ["structure"], ["status bar"]])
        self.assertEqual(len(results), 1)  # done once, after the last
        self.assertEqual([r[0] for r in results[0]], ["ribbon", "structure", "status bar"])

    def test_a_failing_installer_is_reported_and_the_next_still_runs(self):
        _log, results = self.run_steps([self.step("structure", fail=True), self.step("tool modes")])
        (structure, error, _ms, first), (modes, none, _ms2, second) = results[0]
        self.assertEqual((first, second), (0, 1))
        self.assertEqual((structure, modes), ("structure", "tool modes"))
        self.assertIsInstance(error, RuntimeError)
        self.assertIsNone(none)

    def test_nothing_left_to_install_is_done_at_once(self):
        done = []
        run_one_per_turn([], lambda fn: self.fail("no turn needed"), done.append)
        self.assertEqual(done, [[]])


class FixedTurns(unittest.TestCase):
    """BUG-4522 (was BUG-4509's time share): on a stand-in event loop and clock, the turns are the same groups on
    every start, whatever each installer takes; the workers go last, in a turn of their own."""

    def setUp(self):
        self.now, self.calls = [0.0], []

    def clock(self):
        return self.now[0]

    def step(self, label, ms):
        def fn():
            self.calls.append(label)
            self.now[0] += ms / 1000.0
        return label, fn

    def run_steps(self, steps, **kw):
        turns, log, results = [], [], []
        run_one_per_turn(steps, turns.append, results.append, clock=self.clock, **kw)
        log.append(list(self.calls))
        while turns:
            self.calls.clear()
            turns.pop(0)()
            log.append(list(self.calls))
        return log, results

    def startup(self, **slow):  # InitGui's order; the ms of the quiet R31 ERE-3 start-ups, or the slow ones given
        ms = {"checkbox contrast": 31, "ribbon": 288, "structure": 3, "tool guides": 7, "mini-toolbar": 3, "ruler": 5,
              "status bar": 11, "preview primer": 4, "tool modes": 1, "gestures": 6, "suggestions": 5,
              "theme lines": 1, "report cap": 1, "workers": 105}
        ms.update({k.replace("_", " "): v for k, v in slow.items()})
        return [self.step(label, ms[label]) for label in INITGUI_ORDER]

    FOUR = [["checkbox contrast"], ["ribbon"],
            ["structure", "tool guides", "mini-toolbar", "ruler", "status bar", "preview primer", "tool modes",
             "gestures", "suggestions", "theme lines", "report cap"],
            ["workers"]]

    def test_the_light_installers_share_one_turn_the_ribbon_and_the_workers_have_their_own(self):
        log, results = self.run_steps(self.startup(), starts=TURN_STARTS)
        self.assertEqual(log, self.FOUR)
        self.assertEqual([r[3] for r in results[0]], [0, 1] + [2] * 11 + [3])

    def test_a_slow_installer_does_not_split_a_turn(self):
        """The R31 6-turn starts: suggestions 36 ms, gestures 18 ms, theme lines 30 ms, preview primer after a
        14 ms status bar, and the cold start's structure 40 ms each split the time-shared turn."""
        for slow in ({"suggestions": 36}, {"gestures": 18, "suggestions": 24}, {"theme_lines": 30},
                     {"status_bar": 14, "ruler": 6, "structure": 4}, {"structure": 40}):
            with self.subTest(slow=slow):
                log, _results = self.run_steps(self.startup(**slow), starts=TURN_STARTS)
                self.calls.clear()
                self.assertEqual(log, self.FOUR)

    def test_no_installer_runs_after_the_workers(self):
        self.assertEqual(INITGUI_ORDER[-1], "workers")
        self.assertEqual(TURN_STARTS[-1], "workers")

    def test_without_starts_each_installer_has_a_turn(self):
        log, _results = self.run_steps(self.startup())
        self.assertEqual(len(log), 14)

    def test_the_wait_before_each_later_turn_is_recorded(self):  # BUG-4522: the span is installers plus waits
        turns, waits, results = [], [], []
        run_one_per_turn(self.startup(), turns.append, results.append, clock=self.clock, starts=TURN_STARTS,
                         waits=waits)
        for delay in (0.012, 0.640, 0.020):  # other events ahead of each queued turn (a first paint: 640 ms)
            self.now[0] += delay
            turns.pop(0)()
        self.assertEqual(turns, [])
        self.assertEqual([round(ms) for ms in waits], [12, 640, 20])
        self.assertEqual(len(results), 1)


class AfterPass(unittest.TestCase):
    """BUG-4509: idle-time work handed to ``after_pass`` waits for the running pass."""

    def tearDown(self):
        self.assertEqual(startup_turns._PASSES, [0])
        self.assertEqual(startup_turns._AFTER, [])

    def test_outside_a_pass_it_runs_at_once(self):
        ran = []
        after_pass(lambda: ran.append(1))
        self.assertEqual(ran, [1])

    def test_inside_a_pass_it_runs_after_done(self):
        order, turns = [], []
        steps = [("a", lambda: after_pass(lambda: order.append("idle"))), ("b", lambda: order.append("b"))]
        run_one_per_turn(steps, turns.append, lambda results: order.append("done"))
        self.assertEqual(order, [])
        while turns:
            turns.pop(0)()
        self.assertEqual(order, ["b", "done", "idle"])

    def test_a_failing_done_still_ends_the_pass(self):
        ran = []

        def done(_results):
            after_pass(lambda: ran.append(1))
            raise RuntimeError("done failed")

        with self.assertRaises(RuntimeError):
            run_one_per_turn([], lambda fn: None, done)
        self.assertEqual(ran, [1])


class InitGuiUsesIt(unittest.TestCase):
    def setUp(self):
        self.source = INITGUI.read_text(encoding="utf-8")
        self.shell = function(ast.parse(self.source), "_install_gui_shell")
        self.widgets = ast.get_source_segment(self.source, function(self.shell, "install_widgets"))
        self.done = ast.get_source_segment(self.source, function(self.shell, "widgets_done"))

    def test_the_installers_go_through_run_one_per_turn(self):
        self.assertIn("run_one_per_turn(todo, schedule,", self.widgets)
        self.assertIn("QtCore.QTimer.singleShot(0, fn)", self.widgets)
        self.assertNotIn("getattr(module, function_name)()", self.widgets)  # the old all-in-one-turn loop

    def test_the_installers_run_in_fixed_turns(self):  # BUG-4509, BUG-4522
        self.assertIn("starts=TURN_STARTS, waits=waits)", self.widgets)
        self.assertNotIn("share_ms", self.widgets)
        self.assertIn("for label, exc, _ms, _turn in results:", self.done)
        self.assertIn('" | ".join(', self.done)
        self.assertIn('" | ".join("%.0f" % ms for ms in waits)', self.done)  # BUG-4522

    def test_the_ribbon_pages_wait_for_the_pass(self):  # BUG-4509
        source = (MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        later = ast.get_source_segment(source, function(ast.parse(source), "_build_pages_later"))
        self.assertIn("    when_usable(step)", later)  # BUG-4908: after the pass and once the window can be used

    def test_the_first_pass_logs_and_marks_the_shell_ready(self):
        text = ast.get_source_segment(self.source, self.shell)
        self.assertLess(text.index("shell_started = time.perf_counter()"), text.index("start_watchdog"))
        self.assertLess(text.index("FoamGui.__foamcad_shell_ready__ = False"),
                        text.rindex("QtCore.QTimer.singleShot(0, install_widgets)"))
        first = self.done[self.done.index("if attempt == 0:"):self.done.index("if not pending:")]
        self.assertIn("FoamApp.Console.PrintLog(", first)
        self.assertIn("began - shell_started", first)
        self.assertIn("FoamGui.__foamcad_shell_ready__ = True", first)

    def test_the_evidence_driver_waits_for_the_shell_and_the_pages(self):
        driver = DRIVER.read_text(encoding="utf-8")
        start = driver.index("    def _main():")
        main = driver[start:driver.index("_body()", start)]
        self.assertIn('"__foamcad_shell_ready__"', main)
        self.assertIn("ribbon.ensure_pages()", main)

    def test_the_evidence_driver_waits_for_start_up_to_show_the_window(self):  # BUG-4557
        driver = DRIVER.read_text(encoding="utf-8")
        start = driver.index("    def _main():")
        main = driver[start:driver.index("_body()", start)]
        self.assertIn("not window.isVisible() and _SHOWN_WAITS[0] < 600", main)
        self.assertLess(main.index("_SHOWN_WAITS[0] += 1"), main.index("ribbon.ensure_pages()"))


def _tree(widget):
    """What a page shows: every descendant's class, object name, text and hidden flag, in creation order."""
    return [(type(w).__name__, w.objectName(), w.text() if hasattr(w, "text") else "", w.isHidden())
            for w in widget.findChildren(QtWidgets.QWidget)
            if type(w).__name__ in ("QToolButton", "QLabel", "QWidget")]


@unittest.skipIf(PySide6 is None, "PySide6 is not available")
class LazyPages(unittest.TestCase):
    """(a) with real Qt widgets: a deferred page is complete the first time it is shown."""

    @classmethod
    def setUpClass(cls):
        if QtCore.QCoreApplication.instance() is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls._app = QtWidgets.QApplication([])

    def setUp(self):
        from Gui import ribbon_customize
        self.applied = []
        for patch in (mock.patch.object(ribbon, "_command_action", return_value=None),
                      mock.patch.object(ribbon, "_icon", return_value=QtGui.QIcon()),
                      mock.patch.object(ribbon, "_SHELL", [None]),
                      mock.patch.object(ribbon_customize, "apply",
                                        lambda tabs, hidden=None: self.applied.append(tabs))):
            patch.start()
            self.addCleanup(patch.stop)

    def ribbon_tabs(self, lazy):
        tabs = QtWidgets.QTabWidget()
        self.addCleanup(tabs.deleteLater)
        for label in ("Design", "Sketch", "Surface"):
            page = ribbon._page(TAB_BY_LABEL[label], tabs, lazy=lazy and label != "Design")
            page._foamcad_tab_widget = tabs
            tabs.tabBar().setTabData(tabs.addTab(page, label), label)
        tabs.resize(1600, 160)
        tabs.show()
        QtWidgets.QApplication.processEvents()
        return tabs

    def test_only_the_landing_page_is_built_at_start_up(self):
        tabs = self.ribbon_tabs(lazy=True)
        self.assertIsNotNone(tabs.widget(0).widget())
        pending = ribbon.pending_pages(tabs)
        self.assertEqual(len(pending), 2)
        self.assertIs(pending[0], tabs.widget(1))
        self.assertIsNone(tabs.widget(1).widget())

    def test_a_page_is_complete_when_first_shown(self):
        lazy, eager = self.ribbon_tabs(lazy=True), self.ribbon_tabs(lazy=False)
        builds = []
        real = ribbon._fill_page
        with mock.patch.object(ribbon, "_fill_page", lambda s, t: (builds.append(t.label), real(s, t))):
            lazy.setCurrentIndex(1)  # the user's first click on Sketch: built inside the show, before any paint
            self.assertEqual(builds, ["Sketch"])
            page = lazy.widget(1).widget()
            self.assertIsNotNone(page)
            self.assertTrue(page.isVisible())
            self.assertEqual(page.objectName(), "FoamCADRibbonPage_Sketch")
            self.assertIs(self.applied[-1], lazy)  # hidden groups are applied to it as to the start-up pages
            eager.setCurrentIndex(1)
            QtWidgets.QApplication.processEvents()
            shown = _tree(page)
            self.assertGreater(len([w for w in shown if w[0] == "QToolButton"]), 20)
            self.assertEqual(shown, _tree(eager.widget(1).widget()))
            self.assertEqual(len(lazy.widget(1)._foamcad_groups), len(TAB_BY_LABEL["Sketch"].groups))
            self.assertEqual(lazy.widget(1).sizeHint(), eager.widget(1).sizeHint())
            lazy.setCurrentIndex(0)
            lazy.setCurrentIndex(1)
            self.assertEqual(builds, ["Sketch"])  # once

    def test_the_ribbon_height_does_not_change(self):
        heights = []
        for lazy in (True, False):
            dock = QtWidgets.QDockWidget()
            self.addCleanup(dock.deleteLater)
            tabs = self.ribbon_tabs(lazy=lazy)
            dock.setWidget(tabs)
            ribbon._pin_ribbon_height(dock, tabs)
            heights.append((dock.height(), tabs.sizeHint().height()))
        self.assertEqual(heights[0], heights[1])

    def test_ensure_pages_builds_every_deferred_page(self):
        tabs = self.ribbon_tabs(lazy=True)
        self.assertEqual(ribbon.ensure_pages(tabs), 2)
        self.assertEqual(ribbon.pending_pages(tabs), [])
        self.assertEqual(ribbon.ensure_pages(tabs), 0)
        self.assertEqual(len(tabs.widget(2)._foamcad_groups), len(TAB_BY_LABEL["Surface"].groups))

    def test_no_installer_runs_inside_the_first_show_turn(self):
        """The start-up chain on Qt's own event loop, with the user's first click on Sketch queued between two
        installers: the page is built in that click's turn, outside every installer, and no installer runs while
        it is built."""
        events, running, holder = [], [None], {}

        def installer(label):
            def fn():
                running[0] = label
                events.append(("install", label))
                if label == "ribbon":
                    holder["tabs"] = self.ribbon_tabs(lazy=True)
                    QtCore.QTimer.singleShot(0, lambda: holder["tabs"].setCurrentIndex(1))
                running[0] = None
            return label, fn

        real = ribbon._fill_page

        def fill(scroll, tab):
            events.append(("build", tab.label, running[0]))
            real(scroll, tab)
            events.append(("built", tab.label))

        finished = []
        with mock.patch.object(ribbon, "_fill_page", fill):
            run_one_per_turn([installer(n) for n in ("ribbon", "structure", "status bar", "tool modes")],
                             lambda fn: QtCore.QTimer.singleShot(0, fn), finished.append)
            for _ in range(200):
                if finished:
                    break
                QtWidgets.QApplication.processEvents()
        self.assertTrue(finished)
        start = events.index(("build", "Sketch", None))  # None: not inside an installer
        self.assertEqual(events[start + 1], ("built", "Sketch"))  # nothing ran in between
        self.assertEqual([e[1] for e in events if e[0] == "install"],
                         ["ribbon", "structure", "status bar", "tool modes"])
        self.assertLess(events.index(("install", "ribbon")), start)

    def test_the_idle_page_builder_waits_for_the_pass(self):
        """BUG-4509: install_ribbon starts the idle page builder inside the pass; on Qt's own event loop no page is
        built until the last installer has run, then every page is built, one per turn."""
        events, holder = [], {}

        def installer(label):
            def fn():
                events.append(("install", label))
                if label == "ribbon":
                    holder["tabs"] = self.ribbon_tabs(lazy=True)
                    ribbon._build_pages_later(holder["tabs"])
            return label, fn

        real = ribbon._fill_page
        finished = []
        with mock.patch.object(ribbon, "_fill_page", lambda s, t: (events.append(("build", t.label)), real(s, t))):
            run_one_per_turn([installer(n) for n in ("ribbon", "structure", "status bar", "tool modes", "theme")],
                             lambda fn: QtCore.QTimer.singleShot(0, fn), lambda r: events.append(("done",)))
            until = time.monotonic() + 20.0  # BUG-4908: the pages wait for the window to be quiet, 0.5 s of real time
            while time.monotonic() < until and ("tabs" not in holder or ribbon.pending_pages(holder["tabs"])):
                QtWidgets.QApplication.processEvents()
                time.sleep(0.005)
        self.assertIn("tabs", holder, "the ribbon installer did not build the tabs in 20 s; events: %s" % events)
        events.remove(("build", "Design"))  # the landing page, built by the ribbon installer itself
        self.assertEqual(events[:6], [("install", n) for n in ("ribbon", "structure", "status bar", "tool modes",
                                                                "theme")] + [("done",)])
        self.assertEqual(events[6:], [("build", "Sketch"), ("build", "Surface")])
        self.assertEqual(ribbon.pending_pages(holder["tabs"]), [])


if __name__ == "__main__":
    unittest.main()
