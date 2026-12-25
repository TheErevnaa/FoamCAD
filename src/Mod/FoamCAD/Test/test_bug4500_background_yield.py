# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4500 (lane H run 6g): the background warmer's replica-copy slices wait while the display pipeline has work, so
a copy slice does not share an event-loop turn with an adopt step and a render (19-32 ms pavilion cold-show stalls)."""
import ast
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "Gui" / "job_host.py"


def _load():
    text = SRC.read_text(encoding="utf-8")
    tree = ast.parse(text)
    keep = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in ("background_schedule", "_display_busy"))
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") in ("YIELD_MS", "SETTLE_S", "_last_busy")
                                                  for t in n.targets))]
    space = {"time": __import__("time"), "QtCore": type("Q", (), {"QTimer": type("T", (), {
        "singleShot": staticmethod(lambda ms, fn: None)})})}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(SRC), "exec"), space)  # noqa: S102
    return space, text


class BackgroundYieldTests(unittest.TestCase):
    def test_a_slice_waits_while_the_display_is_busy(self):
        space, _ = _load()
        timers, ran, busy = [], [], [True, True, False]
        space["background_schedule"](lambda: ran.append(1), busy=lambda: busy.pop(0),
                                     later=lambda ms, fn: timers.append((ms, fn)))
        delays = []
        while timers:
            ms, fn = timers.pop(0)
            delays.append(ms)
            fn()
        self.assertEqual(delays, [2, space["YIELD_MS"], space["YIELD_MS"]])
        self.assertEqual(ran, [1])

    def test_an_idle_display_runs_the_slice_on_the_next_turn(self):
        space, _ = _load()
        timers, ran = [], []
        space["background_schedule"](lambda: ran.append(1), busy=lambda: False,
                                     later=lambda ms, fn: timers.append((ms, fn)))
        ms, fn = timers.pop(0)
        fn()
        self.assertEqual((ms, ran, timers), (2, [1], []))

    def test_the_copy_waits_a_settle_time_after_the_queue_drains(self):
        space, _ = _load()
        busy, settle = space["_display_busy"], space["SETTLE_S"]
        self.assertTrue(busy(now=lambda: 10.0, pending=2))
        self.assertTrue(busy(now=lambda: 10.0 + settle / 2, pending=0))   # the first full render follows the drain
        self.assertFalse(busy(now=lambda: 10.0 + settle * 1.01, pending=0))

    def test_only_the_background_warmer_yields(self):
        _, text = _load()
        self.assertIn("keep_warm(background_schedule, entry.copies(doc),", text)
        # a tool's own first-preview copy (prime_preview) keeps its plain 2 ms schedule
        self.assertIn("return executor.prime_slot(lambda fn: QtCore.QTimer.singleShot(2, fn))", text)
        self.assertIn('pending = stats.get("pending", 0) + stats.get("adopting", 0)', text)


class IconWarmYieldTests(unittest.TestCase):
    """The idle icon warm (run 6g/6i: 16-26 ms idle slices, one inside pavilion G1a) skips turns while the display has work."""

    def test_the_icon_warm_skips_turns_while_the_display_is_busy(self):
        text = (SRC.parent / "icon_cache.py").read_text(encoding="utf-8")
        self.assertIn("SLICE_MS = 4.0", text)
        self.assertIn("GAP_MS = 20", text)
        self.assertIn("state = iter([(key, size) for key in ICON_MAP for size in SIZES])", text)
        tick = text[text.index("    def tick():"):text.index("    timer.timeout.connect(tick)")]
        busy = tick.index("if _display_pending():")
        self.assertLess(busy, tick.index("timer.setInterval(GAP_MS)"))
        self.assertLess(busy, tick.index("warm_step(state)"))
        self.assertIn("timer.setInterval(YIELD_MS)", tick)
        self.assertIn("timer.setInterval(GAP_MS)", tick)
        self.assertNotIn("timer.setInterval(0)", tick)
        self.assertIn('return stats.get("pending", 0) + stats.get("adopting", 0) > 0', text)
        part = (SRC.parents[2] / "Part" / "Gui" / "AppPartGui.cpp").read_text(encoding="utf-8")
        self.assertIn('d.setItem("adopting", number(queue.pending() - s.building - s.queued));', part)


class WarmTaskCopyTests(unittest.TestCase):
    """Run 6n: the repair warm-up task's copy (pool_executor._copy_ready) sliced on scheduler.post through G1a."""

    def test_the_warm_up_copy_uses_the_background_schedule(self):
        text = (SRC.parents[1] / "foamcad" / "sched" / "pool_executor.py").read_text(encoding="utf-8")
        body = text[text.index("    def _copy_ready(self, task)"):text.index("    def _needs_snapshot(")]
        self.assertIn('background = getattr(self, "background_schedule", None) if _warm_task(task) else None', body)
        self.assertIn('self._prime(name, background or getattr(self, "schedule", None) or self.scheduler.post,', body)
        self.assertIn("scheduler.executor.background_schedule = background_schedule", SRC.read_text(encoding="utf-8"))


class RenderGapTests(unittest.TestCase):
    """Run 6o: after a slice that drew a mesh, the next slice waits renderGapMs (the redraw gets its own turn)."""

    def test_a_drawing_slice_schedules_the_next_after_the_render_gap(self):
        part = SRC.parents[2] / "Part" / "Gui"
        header = (part / "DisplayApplyQueue.h").read_text(encoding="utf-8")
        body = (part / "DisplayApplyQueue.cpp").read_text(encoding="utf-8")
        self.assertIn("static constexpr int renderGapMs = 16;", header)
        run = body[body.index("void DisplayApplyQueue::runSlice()"):body.index("void DisplayApplyQueue::notifyIdle()")]
        self.assertIn("drewMesh = true;", run)
        self.assertIn("scheduleAfter(renderGapMs);", run)


if __name__ == "__main__":
    unittest.main()
