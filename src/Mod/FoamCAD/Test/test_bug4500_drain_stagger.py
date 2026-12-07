# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4500 (lane H run 6v): the work that starts when the display queue drains is spread over later turns.

The whenDisplayIdle callbacks ran together in the turn of the last adopt slice, among the drain's redraw: one 17-27 ms
stall at the end of the pavilion cold show. Now the callbacks run one per turn, after the last mesh's redraw."""
import types
import unittest
from pathlib import Path

try:
    from test_bug4505_warmer_adopt_wait import _load
except ImportError:  # imported as Test.<module>
    from Test.test_bug4505_warmer_adopt_wait import _load

_PART = Path(__file__).resolve().parents[2] / "Part" / "Gui"
_GUI = Path(__file__).resolve().parents[1] / "Gui"


class IdleCallbackTests(unittest.TestCase):
    def test_idle_callbacks_run_one_per_turn_after_the_last_redraw(self):
        body = (_PART / "DisplayApplyQueue.cpp").read_text(encoding="utf-8")
        run = body[body.index("void DisplayApplyQueue::runSlice()"):body.index("void DisplayApplyQueue::notifyIdle()")]
        gap = run.index("else if (drewMesh && !idleCallbacks.empty()) {")
        self.assertLess(gap, run.rindex("notifyIdle();"))
        self.assertIn("scheduleAfter(renderGapMs);", run[gap:])
        notify = body[body.index("void DisplayApplyQueue::notifyIdle()"):body.index("void DisplayApplyQueue::whenIdle(")]
        self.assertIn("std::function<void()> callback = std::move(idleCallbacks.front());", notify)
        self.assertIn("idleCallbacks.erase(idleCallbacks.begin());", notify)
        self.assertNotIn("callbacks.swap(idleCallbacks);", notify)
        self.assertLess(notify.index("callback();"), notify.index("schedule();"))


class _Timer:
    def __init__(self):
        self.active, self.interval = False, None
        self.timeout = types.SimpleNamespace(connect=lambda _f: None)

    def setInterval(self, ms):  # noqa: N802 - Qt API
        self.interval = ms

    def isActive(self):  # noqa: N802 - Qt API
        return self.active

    def start(self):
        self.active = True

    def stop(self):
        self.active = False


class WarmerSliceTests(unittest.TestCase):
    """BUG-4500 (lead, after run 6n-lead: the one NVIDIA stall in pavilion G1a was the frame warmer's and the icon
    warm's drain-time work): slices of at most 4 ms, the first one a quiet interval after the drain."""

    def setUp(self):
        self.sb = _load()
        self.clock = [0.0]
        self.sb.time = types.SimpleNamespace(perf_counter=lambda: self.clock[0])
        self.timer = _Timer()
        self.warmer = self.sb._FrameWarmer(self.timer)
        self.warmer._camera_moving = lambda: False
        self.sb._defer_to_display = lambda *_a: False
        self.steps = 0

    def _run(self, cost_s):
        def work():
            while True:
                self.steps += 1
                self.clock[0] += cost_s
                yield
        self.warmer.running = (("D", "O"), work())
        self.warmer.step()

    def test_the_first_slice_after_the_drain_waits_the_quiet_interval(self):
        self.assertEqual(self.sb._FrameWarmer.SLICE_S, 0.004)
        # out of the gate's settle after the drain (one idle turn + 50 ms), inside BUG-4505's 250 ms start bar
        self.assertTrue(100 <= self.sb._FrameWarmer.DRAIN_QUIET_MS <= 150)
        self.warmer.pending[("D", "O")] = None
        self.warmer._resume()
        self.assertTrue(self.timer.active)
        self.assertEqual(self.timer.interval, self.sb._FrameWarmer.DRAIN_QUIET_MS)
        self.warmer.pending.clear()
        self.warmer.step()
        self.assertEqual(self.timer.interval, self.sb._FrameWarmer.INTERVAL_MS)

    def test_a_step_does_not_start_when_it_would_overrun_the_slice(self):
        self._run(0.003)  # one 3 ms step; a second would end at 6 ms
        self.assertEqual(self.steps, 1)

    def test_short_steps_fill_the_slice(self):
        self._run(0.001)
        self.assertEqual(self.steps, 3)  # the fourth would end at 4 ms


class WarmerDrainCameraTests(unittest.TestCase):
    """BUG-4505 (R37 round A, 289-292 ms): the first step after the drain does not wait a camera rest for the drain's
    view fit or for the first camera the warmer sees; a camera change after that still does."""

    def setUp(self):
        self.sb = _load()
        self.clock = [100.0]
        self.sb.time = types.SimpleNamespace(perf_counter=lambda: self.clock[0])
        self.key = [("fit",)]
        self.sb._camera_key = lambda: self.key[0]
        self.sb._defer_to_display = lambda *_a: False
        self.warmer = self.sb._FrameWarmer(_Timer())
        self.steps = 0

        def work():
            while True:
                self.steps += 1
                self.clock[0] += 0.003
                yield
        self.warmer.running = (("D", "O"), work())

    def test_the_first_step_after_the_drain_takes_the_camera_as_it_is(self):
        self.warmer._resume()
        self.warmer.step()
        self.assertEqual(self.steps, 1)

    def test_a_camera_move_after_the_drain_still_waits(self):
        self.warmer._resume()
        self.warmer.step()
        self.key[0] = ("orbit",)
        self.clock[0] += 0.016
        self.warmer.step()
        self.assertEqual(self.steps, 1)
        self.clock[0] += self.warmer.CAMERA_REST_S + 0.01
        self.warmer.step()
        self.assertEqual(self.steps, 2)

    def test_without_a_drain_the_first_camera_still_starts_a_rest(self):
        self.warmer.step()
        self.assertEqual(self.steps, 0)


class IconWarmQuietTests(unittest.TestCase):
    def test_the_icon_warm_waits_after_the_drain_and_keeps_its_slice(self):
        text = (_GUI / "icon_cache.py").read_text(encoding="utf-8")
        self.assertIn("DRAIN_QUIET_S = 0.3", text)
        tick = text[text.index("    def tick():"):text.index("    timer.timeout.connect(tick)")]
        busy = tick.index("if _display_pending():")
        quiet = tick.index("if now - last_busy[0] < DRAIN_QUIET_S:")
        self.assertLess(tick.index("last_busy[0] = now"), quiet)
        self.assertLess(busy, quiet)
        self.assertLess(quiet, tick.index("warm_step(state)"))
        step = text[text.index("def warm_step("):text.index("def _display_pending(")]
        self.assertIn("if (2 * now - begun - item_begun) * 1000.0 >= budget_ms:", step)


if __name__ == "__main__":
    unittest.main()
