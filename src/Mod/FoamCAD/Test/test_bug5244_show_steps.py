# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5243 / 5244: a connected program's steps shown in the window, and the view that follows them."""
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agent_submit import Harness, request  # noqa: E402

from foamcad.agent import show_steps  # noqa: E402
from foamcad.agent.codec import encode  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.agent.job import JobManager, JobStep, finished, landed_names  # noqa: E402
from foamcad.agent.protocol import ApiRequest  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.facade.envelope import LifecycleState  # noqa: E402
from Gui import agent_show_steps as gui  # noqa: E402


class View:
    """Records what a StepView is told; `hidden`: nobody can see it."""

    def __init__(self, hold=0.02, hidden=False):
        self.hold, self.hidden, self.told = hold, hidden, []

    def seconds(self):
        return self.hold

    def card(self, operation_id, values, more, index, total):
        self.told.append(("card", operation_id, tuple(values), more, index, total))
        return not self.hidden

    def mark(self, names, seconds):
        self.told.append(("mark", tuple(names), seconds))
        return not self.hidden

    def clear(self):
        self.told.append(("clear",))
        return True

    def kinds(self):
        return [row[0] for row in self.told]


class Texts(unittest.TestCase):
    def test_a_value_reads_as_a_person_writes_it(self):
        metres = {"value": 3, "unit": "m"}
        for value, text in ((True, "yes"), (2.5, "2.5"), (Quantity(3, "m"), "3 m"), (metres, "3 m"),
                            ([0, 0, metres], "(0, 0, 3 m)"), (["Face1", "Face2"], "Face1, Face2"),
                            ([[0, 0], [1, 1]], "2 entries"), ({"side": metres}, "side 3 m"),
                            ({"$type": "output", "step": "Walls"}, "result of Walls"),
                            ({"$type": "entity", "kind": "solid", "identifier": "Pad"}, "Pad")):
            self.assertEqual(show_steps.value_text(value), text)

    def test_a_stored_recipe_step_is_read_out_of_its_wire_form(self):
        params = encode({"length": Quantity(5, "mm"), "at": (1, 2), "around": ["House"]})
        self.assertEqual(show_steps.cards("X", params), [("X", [("length", "5 mm"), ("at", "(1, 2)"), ("around", "House")])])

    def test_a_batch_has_a_card_for_each_child(self):
        rows = show_steps.cards("CAD.BATCH", {"steps": [
            {"operation": "CAD.PAD", "params": {"length": Quantity(5, "mm"), "taper": None}},
            {"operation": "CAD.FILLET", "params": {"radius": Quantity(1, "mm")}}]})
        self.assertEqual(rows, [("CAD.PAD", [("length", "5 mm")]), ("CAD.FILLET", [("radius", "1 mm")])])

    def test_the_hold_is_checked(self):
        self.assertEqual(show_steps.checked_seconds(0), 0.0)
        for wrong in (-1, 31, "1", True):
            with self.assertRaises(CadApiError):
                show_steps.checked_seconds(wrong)

    def test_the_card_names_the_step_and_its_values(self):
        title, lines = gui.card_text("CAD.PAD", [("taper_angle", "3 deg")], 2, 2, 5)
        self.assertIn("step 2 of 5", title)
        self.assertEqual(lines, "Taper angle: 3 deg\nand 2 more")


class Session(Harness):
    def setUp(self):
        super().setUp()
        self.facade.instant = True
        self.view = self.service.step_view = View()
        self.landed = []
        self.service.step_landed = lambda created, modified: self.landed.append(
            (created, modified, threading.current_thread().name))

    def shown(self, seconds=None, **changes):
        call = request(**changes)
        call.show_steps_seconds = seconds
        return self.service.execute_shown(call)

    def test_values_come_one_at_a_time_then_the_step_runs_then_the_result_is_marked(self):
        call = ApiRequest(operation_id="CAD.BOOLEAN.CUT", params={"base": "A", "tool": "B"}, expected_revision="r0",
                          request_id="q", mode="execute")
        ran = []
        with mock.patch.object(self.service, "execute_command", side_effect=lambda *a, _run=self.service.execute_command:
                               ran.append(len(self.view.told)) or _run(*a)):
            response = self.service.execute_shown(call)
        self.assertEqual(response.status, "COMMITTED")
        self.assertEqual([len(row[2]) for row in self.view.told[:2]], [1, 2])
        self.assertEqual(ran, [2], "the values are shown before the step runs")
        self.assertEqual(self.view.told[2:], [("mark", ("Cut",), 0.02), ("clear",)])

    def test_hold_zero_shows_and_waits_for_nothing_and_leaves_the_setting(self):
        self.view.hold = 5.0
        started = time.monotonic()
        self.assertEqual(self.shown(0).status, "COMMITTED")
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual((self.view.told, self.view.hold), ([], 5.0))

    def test_the_setting_off_shows_nothing_and_a_call_can_ask_for_it(self):
        self.view.hold = 0.0
        self.shown()
        self.assertEqual(self.view.told, [])
        self.shown(0.02, request_id="again", expected="r1")
        self.assertEqual(self.view.kinds(), ["card", "mark", "clear"])

    def test_no_wait_when_nobody_can_see_it(self):
        self.view.hold, self.view.hidden = 5.0, True
        started = time.monotonic()
        self.shown()
        self.assertLess(time.monotonic() - started, 2.0)

    def test_a_repeated_request_and_a_dry_run_are_not_shown(self):
        self.shown()
        del self.view.told[:]
        self.shown()
        self.shown(request_id="dry", mode="dry_run", expected="r1")
        self.assertEqual(self.view.told, [])

    def test_the_window_is_free_while_a_step_is_shown(self):
        self.view.hold = 0.5
        box, done = self.in_thread(self.shown)
        while not self.view.told:
            time.sleep(0.005)
        started = time.monotonic()
        self.owner.call(lambda: None)
        self.assertLess(time.monotonic() - started, 0.2)
        self.assertTrue(done.wait(10))

    def test_a_step_cancelled_while_it_is_announced_does_not_run(self):
        self.view.hold = 20.0
        box, done = self.in_thread(self.shown)
        while not self.view.told:
            time.sleep(0.005)
        self.assertTrue(self.service.cancel("req-1")["cancel_requested"])
        self.assertTrue(done.wait(5))
        self.assertEqual((box[0].status, self.facade.submitted, self.view.kinds()[-1]), ("CANCELLED", [], "clear"))

    def test_a_landed_step_is_told_on_the_window_thread_shown_or_not(self):
        self.shown(0)
        self.assertEqual(self.landed, [(["Cut"], [], "fake-gui")])


class Stepwise(unittest.TestCase):
    def manager(self):
        ran = []

        def execute(command):
            ran.append(command.command_id)
            return mock.MagicMock(status=LifecycleState.COMMITTED, message="ok", warnings=[], modified=[], deleted=[],
                                  created=[SimpleNamespace(identifier="Obj%d" % len(ran), kind="solid")], findings=[],
                                  recovery=None, history=[], semantic_impacts=[], artifacts=[], timings=None,
                                  error_code="", new_revision="r%d" % len(ran))
        facade = mock.MagicMock(head="r0", execute=execute)
        return JobManager(facade, step_runner=execute), ran

    def test_it_stops_before_and_after_each_step_and_ends_as_a_run_does(self):
        steps = [JobStep("CAD.PAD", {"length": 1}, step_id="a"), JobStep("CAD.FILLET", {"radius": 1}, step_id="b")]
        manager, ran = self.manager()
        generator, events = manager.stepwise(steps, job_id="j"), []
        while True:
            try:
                event = next(generator)
            except StopIteration as done:
                result = done.value
                break
            events.append((event[0], len(ran)))
        self.assertEqual(events, [("before", 0), ("after", 1), ("before", 1), ("after", 2)])
        plain = finished(self.manager()[0].stepwise(steps, job_id="j"))
        self.assertEqual([s.status for s in result.steps], [s.status for s in plain.steps])
        self.assertTrue(result.ok and plain.ok)

    def test_names_of_what_a_run_landed(self):
        ref = {"$type": "entity", "kind": "solid", "identifier": "Pad"}
        self.assertEqual(landed_names({"steps": [{"revision": "r1", "created": [ref], "modified": ["Body"]},
                                                 {"revision": None, "created": ["No"]}]}), ["Pad", "Body"])


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.now, self.pose, self.framed, self.brought = 0.0, (0.0,), [], []
        host = SimpleNamespace(when_drawn=lambda fn: fn())
        self.follow = gui.Follow(lambda: "doc", host, clock=lambda: self.now)
        self.follow._now = lambda: self.pose
        self.follow._bring = self.brought.append
        for target, value in (("Gui.native_calls.frame_new", lambda _d, names, _h: self.framed.append(names)),
                              ("Gui.agent_show_steps.follows", lambda: self.on)):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.on = True

    def test_each_step_is_framed_and_brought_into_view(self):
        self.follow.landed(["A"], [])
        self.follow.landed([], ["A"])
        self.assertEqual((self.framed, self.brought), ([{"A"}], [["A"], ["A"]]))

    def test_a_camera_the_person_moved_is_left_alone_for_a_while(self):
        self.follow.landed(["A"], [])
        self.pose = (1.0,)
        self.follow.landed(["B"], [])
        self.now = gui.MOVED_S - 1
        self.follow.landed(["C"], [])
        self.assertEqual(self.brought, [["A"]])
        self.now = gui.MOVED_S + 1
        self.follow.landed(["D"], [])
        self.assertEqual(self.brought, [["A"], ["D"]])

    def test_a_view_the_agent_chose_is_not_the_persons(self):
        self.follow.landed(["A"], [])
        self.pose = (1.0,)
        with self.follow.agent_view():  # a picture: the camera is still the person's
            pass
        self.follow.landed(["B"], [])
        self.assertEqual(self.brought, [["A"]])
        with self.follow.agent_view():
            self.pose = (2.0,)
        self.follow.landed(["C"], [])
        self.assertEqual(self.brought, [["A"], ["C"]])

    def test_off_a_new_solid_is_still_framed_as_for_a_persons_command(self):
        self.on = False
        self.follow.landed(["A"], [])
        self.assertEqual((self.framed, self.brought), ([{"A"}], []))

    def test_size_on_the_screen(self):
        self.assertAlmostEqual(gui.extent_share([(0, 0), (50, 20)], (1000, 500)), 0.1)
        self.assertEqual(gui.grown((0, 0, 0, 2, 1, 1), 2), (-1.0, -1.5, -1.5, 3.0, 2.5, 2.5))


if __name__ == "__main__":
    unittest.main()
