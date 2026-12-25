# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P5 L-A: the preview lane's rules, with a fake backend (plain CPython)."""
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import preview as P


class FakeBackend:
    """Holds every submitted request until the test lands it."""

    def __init__(self):
        self.jobs = []

    def submit_preview(self, document, facade, command_id, params, then):
        job = type("Job", (), {})()
        job.params, job.then, job.cancelled = params, then, False
        job.cancel = lambda _j=job: setattr(_j, "cancelled", True)
        self.jobs.append(job)
        return job


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 0.001
        return self.t


class LaneTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeBackend()
        self.shown, self.done = [], []
        self.valid = [True]
        self.lane = P.PreviewLane(self.backend, lambda doc, res, scope: self.shown.append(res), Clock(),
                                  valid=lambda _c: self.valid[0])

    def ask(self, value):
        return self.lane.request("doc", None, "OP", {"d": value}, self.done.append, "ctx")

    def test_one_request_in_flight_and_the_newest_value_is_queued(self):
        for value in range(1, 6):
            self.ask(value)
        self.assertEqual([j.params for j in self.backend.jobs], [{"d": 1}])
        self.assertEqual(self.lane.state.coalesced, 3)           # 2, 3 and 4 were replaced by 5
        self.backend.jobs[0].then("r1")
        self.assertEqual([j.params for j in self.backend.jobs], [{"d": 1}, {"d": 5}])
        self.assertEqual(self.shown, ["r1"])                    # the older result is still shown
        self.backend.jobs[1].then("r5")
        self.assertEqual(self.shown, ["r1", "r5"])
        self.assertEqual(self.done, ["r1", "r5"])

    def test_a_result_older_than_the_displayed_one_is_dropped(self):
        state = self.lane.state
        a, b = state.request("a"), state.request("b")
        self.assertEqual(state.result(b, 0), "display")
        self.assertEqual(state.result(a, 0), "drop_stale")

    def test_supersede_drops_the_late_result_and_cancels_the_backend(self):
        self.ask(1)
        self.ask(2)
        self.lane.supersede()
        self.assertTrue(self.backend.jobs[0].cancelled)
        self.backend.jobs[0].then("late")
        self.assertEqual(self.shown, [])
        self.assertEqual(self.done, [])
        self.assertEqual(len(self.backend.jobs), 1)             # the queued value 2 was dropped with it
        self.ask(3)                                             # the tool is still open: the lane works again
        self.assertEqual(self.backend.jobs[-1].params, {"d": 3})
        self.backend.jobs[-1].then("r3")
        self.assertEqual(self.shown, ["r3"])

    def test_close_stops_all_requests(self):
        self.lane.close()
        self.ask(1)
        self.assertEqual(self.backend.jobs, [])

    def test_a_result_for_a_changed_model_is_dropped(self):
        self.ask(1)
        self.valid[0] = False
        self.backend.jobs[0].then("r1")
        self.assertEqual(self.shown, [])
        self.assertEqual(self.done, [])
        self.assertEqual(self.lane.telemetry[-1]["action"], "drop_stale")

    def test_a_result_dropped_for_a_changed_selection_is_asked_again_once(self):
        # G-THICKEN-FULL: the Thicken arrow's click asks the flip preview, then its release re-selects what lies
        # behind (BUG-297); the result was dropped as stale and nothing asked again, so the panel said RUNNING forever
        self.lane._recontext = lambda doc, facade: "ctx2"
        self.ask(1)
        self.valid[0] = False
        self.backend.jobs[0].then("r1")
        self.assertEqual(self.lane.telemetry[-1]["action"], "drop_stale")
        self.assertEqual([j.params for j in self.backend.jobs], [{"d": 1}, {"d": 1}])   # the same value, again
        self.valid[0] = True
        self.backend.jobs[1].then("r1b")
        self.assertEqual(self.shown, ["r1b"])
        self.assertEqual(self.done, ["r1b"])

    def test_the_second_stale_drop_is_not_asked_again_and_esc_never_is(self):
        self.lane._recontext = lambda doc, facade: "ctx2"
        self.ask(1)
        self.valid[0] = False
        self.backend.jobs[0].then("r1")
        self.backend.jobs[1].then("r1b")                        # still stale: no endless loop
        self.assertEqual(len(self.backend.jobs), 2)
        self.valid[0] = True
        self.ask(2)
        self.lane.supersede()                                   # Esc / Enter: a dropped result is never asked again
        self.backend.jobs[2].then("late")
        self.assertEqual(len(self.backend.jobs), 3)
        self.assertEqual(self.shown, [])

    def test_a_selection_that_changes_again_under_the_second_asking_is_asked_a_third_time(self):
        # BUG-4735: an empty click clears the selection and the panel puts its target back within 200 ms: a result
        # landing between the two was asked again under the empty selection, found stale again and lost for good
        now = ["picked"]
        self.lane._valid = lambda context: context == now[0]
        self.lane._recontext = lambda doc, facade: now[0]
        self.lane.request("doc", None, "OP", {"d": 1}, self.done.append, "picked")
        now[0] = "cleared"
        self.backend.jobs[0].then("r1")
        now[0] = "picked"
        self.backend.jobs[1].then("r1b")
        self.assertEqual([j.params for j in self.backend.jobs], [{"d": 1}] * 3)
        self.backend.jobs[2].then("r1c")
        self.assertEqual(self.shown, ["r1c"])
        self.assertEqual(self.done, ["r1c"])
        self.assertEqual(len(self.backend.jobs), 3)

    def test_a_cancelled_job_shows_nothing_and_the_next_value_goes_on(self):
        self.ask(1)
        self.ask(2)
        self.backend.jobs[0].then(None)
        self.assertEqual(self.shown, [])
        self.assertEqual(self.backend.jobs[1].params, {"d": 2})
        self.assertEqual(self.lane.telemetry[0]["action"], "cancelled")

    def test_a_display_failure_reaches_the_tool_as_a_failed_result(self):
        def boom(*_a):
            raise ValueError("no mesh")
        self.lane._display = boom
        self.ask(1)
        self.backend.jobs[0].then("r1")
        self.assertEqual(len(self.done), 1)
        self.assertEqual(self.done[0].status.value, "FAILED")
        self.assertIn("no mesh", self.done[0].message)

    def test_a_backend_that_raises_is_a_failed_preview_and_the_lane_recovers(self):
        class Broken:
            def submit_preview(self, *_a):
                raise RuntimeError("pool gone")
        self.lane.backend = Broken()
        self.ask(1)
        self.assertEqual(self.done[0].status.value, "FAILED")
        self.lane.backend = self.backend
        self.ask(2)
        self.assertEqual(self.backend.jobs[-1].params, {"d": 2})

    def test_telemetry_records_queue_compute_and_display_times(self):
        self.ask(1)
        self.backend.jobs[0].then("r1")
        record = self.lane.telemetry[0]
        self.assertEqual(record["action"], "display")
        for key in ("queue_ms", "compute_ms", "display_ms"):
            self.assertGreater(record[key], 0.0)

    def test_the_gui_cost_per_value_is_constant(self):
        self.lane._clock = lambda: 0.0      # all within CANCEL_INFLIGHT_AFTER_S (BUG-2454 resubmits past it)
        for value in range(2000):
            self.ask(value)
        self.assertEqual(len(self.backend.jobs), 1)             # nothing was submitted per value

    def test_module_supersede_reaches_every_lane(self):
        P._LANES["Doc"] = self.lane
        try:
            self.ask(1)
            P.supersede_lane()
            self.assertTrue(self.backend.jobs[0].cancelled)
        finally:
            P._LANES.pop("Doc", None)

    def test_inline_execution_means_todays_path(self):
        import os
        old = os.environ.get("FOAMCAD_EXECUTION")
        os.environ["FOAMCAD_EXECUTION"] = "inline"
        try:
            self.assertFalse(P.lane_enabled())
            self.assertIsNone(P.backend_for(None, None))
        finally:
            if old is None:
                os.environ.pop("FOAMCAD_EXECUTION")
            else:
                os.environ["FOAMCAD_EXECUTION"] = old


class SettableClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class CancellingBackend(FakeBackend):
    """Like the scheduler: `cancel()` of a job still pending calls `then(None, None)` at once."""

    def submit_preview(self, document, facade, command_id, params, then):
        job = super().submit_preview(document, facade, command_id, params, then)

        def cancel(_j=job):
            if not _j.cancelled:
                _j.cancelled = True
                _j.then(None, None)
        job.cancel = cancel
        return job


class SlowInFlightTests(unittest.TestCase):
    """BUG-2454: a new value cancels a preview in flight past CANCEL_INFLIGHT_AFTER_S and is submitted at once."""

    def setUp(self):
        self.clock = SettableClock()
        self.backend = CancellingBackend()
        self.shown, self.done = [], []
        self.lane = P.PreviewLane(self.backend, lambda doc, res, scope: self.shown.append(res), self.clock)

    def ask(self, value, at):
        self.clock.t = at
        return self.lane.request("doc", None, "OP", {"d": value}, self.done.append, "ctx")

    def params(self):
        return [j.params["d"] for j in self.backend.jobs]

    def test_the_threshold_is_the_schedulers_kill_threshold(self):
        from foamcad.sched.scheduler import Scheduler
        self.assertGreaterEqual(P.CANCEL_INFLIGHT_AFTER_S, Scheduler.preview_kill_after_s)

    def test_a_new_value_before_the_threshold_lets_the_in_flight_preview_land(self):
        self.ask(1, 0.0)
        self.ask(2, 3.0)                                        # a ~3 s preview lands
        self.assertEqual(self.params(), [1])
        self.assertFalse(self.backend.jobs[0].cancelled)
        self.backend.jobs[0].then("r1")
        self.assertEqual(self.shown, ["r1"])
        self.assertEqual(self.params(), [1, 2])

    def test_a_new_value_after_the_threshold_cancels_and_is_submitted_at_once(self):
        self.ask(1, 0.0)
        self.ask(2, 5.5)
        self.assertTrue(self.backend.jobs[0].cancelled)
        self.assertEqual(self.params(), [1, 2])                 # submitted without waiting for 1
        self.backend.jobs[0].then("late r1")                    # a backend that still answers: never shown
        self.assertEqual(self.shown, [])
        self.assertEqual(self.done, [])                         # no idle/failed result reaches the tool
        self.backend.jobs[1].then("r2")
        self.assertEqual(self.shown, ["r2"])
        self.assertEqual(self.done, ["r2"])
        self.assertEqual([r["action"] for r in self.lane.telemetry], ["superseded", "display"])
        self.assertEqual(self.lane.state.superseded, 1)

    def test_a_backend_that_ignores_cancel_still_never_shows_the_old_result(self):
        self.lane.backend = FakeBackend()
        self.backend = self.lane.backend
        self.ask(1, 0.0)
        self.ask(2, 5.2)
        self.assertEqual(self.params(), [1, 2])
        self.backend.jobs[0].then("late r1")
        self.backend.jobs[1].then("r2")
        self.assertEqual(self.shown, ["r2"])

    def test_several_values_after_the_cancel_only_the_last_is_submitted_next(self):
        self.ask(1, 0.0)
        for i, value in enumerate((2, 3, 4, 5)):
            self.ask(value, 5.1 + 0.05 * i)                     # 2 cancels 1; 3..5 arrive while 2 is fresh
        self.assertEqual(self.params(), [1, 2])
        self.backend.jobs[1].then("r2")
        self.assertEqual(self.params(), [1, 2, 5])
        self.backend.jobs[2].then("r5")
        self.assertEqual(self.shown, ["r2", "r5"])

    def test_a_value_queued_behind_a_slow_preview_is_submitted_at_the_deadline_with_no_new_value(self):
        # BUG-3160: the Fillet panel opened at r0.02 (a preview that never ends), r0.6 typed 1 s later, then
        # nothing more: the r0.6 preview waited for ever. The deadline now cancels the old one and submits it.
        timers = []
        self.lane._defer = lambda seconds, fn: timers.append((seconds, fn))
        self.ask(1, 0.0)
        self.ask(2, 1.0)
        self.assertEqual(self.params(), [1])
        self.assertEqual([round(s, 6) for s, _ in timers], [P.CANCEL_INFLIGHT_AFTER_S - 1.0])
        self.clock.t = 3.0
        timers[0][1]()                                          # an early timer does nothing
        self.assertEqual(self.params(), [1])
        self.clock.t = 5.0
        timers[0][1]()
        self.assertTrue(self.backend.jobs[0].cancelled)
        self.assertEqual(self.params(), [1, 2])
        self.backend.jobs[1].then("r2")
        self.assertEqual(self.shown, ["r2"])

    def test_the_deadline_does_nothing_after_esc(self):
        timers = []
        self.lane._defer = lambda seconds, fn: timers.append((seconds, fn))
        self.ask(1, 0.0)
        self.ask(2, 1.0)
        self.lane.supersede()
        self.clock.t = 6.0
        timers[0][1]()
        self.assertEqual(self.params(), [1])

    def test_esc_after_a_cancel_still_cancels_everything(self):
        self.ask(1, 0.0)
        self.ask(2, 5.5)
        self.ask(3, 5.6)
        self.lane.supersede()
        self.assertTrue(all(j.cancelled for j in self.backend.jobs))
        self.assertEqual(self.params(), [1, 2])                 # the queued 3 was dropped
        self.assertEqual(self.shown, [])
        self.assertEqual(self.done, [])


class FakeGhost:
    """Stage 1 (BUG-2403): records what is on screen; `cheap` says whether the edit has a cheap shape."""

    def __init__(self):
        self.on_screen = None
        self.cheap = True

    def show(self, document, command_id, params):
        self.on_screen = None
        self.command = command_id
        if self.cheap:
            self.on_screen = params["d"]
        return self.cheap

    def clear(self):
        self.on_screen = None


class GhostStagingTests(unittest.TestCase):
    """BUG-2403: the ghost of a value is on screen at once; the exact preview replaces it when it lands."""

    def setUp(self):
        self.backend = FakeBackend()
        self.ghost = FakeGhost()
        self.shown, self.done = [], []
        self.lane = P.PreviewLane(self.backend, lambda doc, res, scope: self.shown.append(res), Clock(),
                                  ghost=self.ghost)

    def ask(self, value):
        return self.lane.request("doc", None, "OP", {"d": value}, self.done.append, "ctx")

    def test_the_ghost_is_shown_before_the_exact_preview_lands(self):
        self.ask(5)
        self.assertEqual(self.ghost.on_screen, 5)               # stage 1, in the request's own turn
        self.assertEqual(self.shown, [])                        # stage 2 still computing
        self.assertEqual(len(self.lane.ghosts), 1)
        self.backend.jobs[0].then("r5")
        self.assertEqual(self.shown, ["r5"])
        self.assertIsNone(self.ghost.on_screen)                 # the exact preview replaced it

    def test_an_older_exact_preview_never_replaces_a_newer_ghost(self):
        self.ask(1)
        self.ask(2)                                             # ghost 2 on screen, 1 in flight, 2 queued
        self.assertEqual(self.ghost.on_screen, 2)
        self.backend.jobs[0].then("r1")
        self.assertEqual(self.shown, [])                        # r1 is behind the ghost of 2
        self.assertEqual(self.done, [])
        self.assertEqual(self.ghost.on_screen, 2)
        self.assertEqual(self.lane.telemetry[-1]["action"], "behind_ghost")
        self.backend.jobs[1].then("r2")
        self.assertEqual(self.shown, ["r2"])
        self.assertIsNone(self.ghost.on_screen)

    def test_a_refusal_clears_the_ghost_and_reaches_the_tool(self):
        self.ask(-500)
        refusal = P.PreviewLane._failed("OP", "refused")
        self.backend.jobs[0].then(refusal)
        self.assertIsNone(self.ghost.on_screen)
        self.assertEqual(self.done, [refusal])

    def test_enter_or_esc_during_stage_one_clears_the_ghost_and_drops_stage_two(self):
        self.ask(5)
        self.lane.supersede()                                   # `clear()`: Enter commits by its own precheck path
        self.assertIsNone(self.ghost.on_screen)
        self.assertTrue(self.backend.jobs[0].cancelled)
        self.backend.jobs[0].then("late")
        self.assertEqual(self.shown, [])

    def test_a_value_with_no_cheap_shape_takes_the_old_ghost_down(self):
        self.ask(1)
        self.ghost.cheap = False
        self.ask(2)
        self.assertIsNone(self.ghost.on_screen)                 # never the ghost of an older value
        self.backend.jobs[0].then("r1")
        self.assertEqual(self.shown, ["r1"])                    # no newer ghost: today's rule, the older one shows

    def test_every_face_edit_kind_is_staged_through_the_lane(self):
        from foamcad.direct.ghost import GHOST_COMMANDS
        kinds = ("DIRECT.PULL.PLANAR", "DIRECT.PULL.CONICAL", "DIRECT.PULL.UP_TO", "DIRECT.PULL.CYLINDRICAL",
                 "DIRECT.PULL.REVOLVE", "DIRECT.PULL.SKETCH_REGION", "DIRECT.MOVE.FACE", "DIRECT.MOVE.BODY",
                 "DIRECT.OFFSET.FACE")
        self.assertEqual(set(GHOST_COMMANDS), set(kinds))
        for n, kind in enumerate(kinds):
            self.lane.request("doc", None, kind, {"d": n}, self.done.append, "ctx")
            self.assertEqual((self.ghost.command, self.ghost.on_screen), (kind, n))
            self.backend.jobs[-1].then("r%d" % n)
            self.assertEqual(self.shown[-1], "r%d" % n, kind)
            self.assertIsNone(self.ghost.on_screen, kind)

    def test_a_kind_without_a_builder_shows_no_ghost_and_the_exact_preview_still_lands(self):
        from foamcad.direct.ghost import ghost_pieces

        class RealDispatch(FakeGhost):
            def show(self, document, command_id, params):
                self.cheap = bool(ghost_pieces(document, command_id, params))
                return super().show(document, command_id, params)

        ghost = RealDispatch()
        lane = P.PreviewLane(self.backend, lambda doc, res, scope: self.shown.append(res), Clock(), ghost=ghost)
        lane.request("doc", None, "DIRECT.PULL.SWEEP", {"d": 1}, self.done.append, "ctx")
        self.assertEqual((ghost.command, ghost.on_screen), ("DIRECT.PULL.SWEEP", None))
        self.backend.jobs[-1].then("r1")
        self.assertEqual(self.shown, ["r1"])

    def test_a_moved_piece_is_drawn_apart_from_added_and_removed(self):
        self.assertNotIn("moved", P._PULL_MATERIALS)            # MOVE.FACE tilt/feature, MOVE.BODY: default tint
        self.assertNotIn(P._DEFAULT_MATERIAL, (P._PULL_MATERIALS["added"], P._PULL_MATERIALS["removed"]))


if __name__ == "__main__":
    unittest.main()
