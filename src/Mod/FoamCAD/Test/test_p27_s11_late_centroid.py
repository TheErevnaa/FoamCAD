# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4475 (QRUN-20261203-ERE3-B): Link Circular Array spent 3.2 s, and Circular Pattern 3.0 s, in
`shapes_centroid` of the 2172-face pavilion before the card opened. The centroid now runs on a thread: a card that
would wait opens on the box centre, the Centre fields still showing it take the centroid when it lands, and a
commit made before then is given the centroid for them."""
import inspect
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import commands  # noqa: E402
    from Gui import commands_link_array  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

V = types.SimpleNamespace


class _Solid:
    """A solid whose mass properties wait for `gate` (the pavilion's 2-3 s of integrals)."""

    def __init__(self, box_centre, centroid, gate=None):
        self.BoundBox = V(Center=V(x=box_centre[0], y=box_centre[1], z=box_centre[2]))
        self._centroid, self._gate = centroid, gate

    @property
    def Volume(self):
        if self._gate is not None:
            self._gate.wait(5)
        return 10.0

    @property
    def CenterOfMass(self):
        return V(x=self._centroid[0], y=self._centroid[1], z=self._centroid[2])


class LateCentroidTest(unittest.TestCase):
    def test_a_quick_centroid_opens_the_card(self):
        late = commands.LateCentroid([_Solid((5, 5, 5), (1, 2, 3))])
        self.assertEqual(late.first, (1.0, 2.0, 3.0))
        values = {"centre_x": commands.Quantity(5.0, "mm")}
        self.assertEqual(late.settle(values)["centre_x"], commands.Quantity(5.0, "mm"))

    def test_a_slow_centroid_opens_on_the_box_and_settles_at_commit(self):
        gate = threading.Event()
        late = commands.LateCentroid([_Solid((5, 6, 7), (1, 2, 3), gate)], wait=0.01)
        self.assertEqual(late.first, (5.0, 6.0, 7.0))  # the card did not wait
        values = {"centre_x": commands.Quantity(5.0, "mm"), "centre_y": commands.Quantity(40.0, "mm"),
                  "centre_z": commands.Quantity(7.0 / 25.4, "in"), "count": 6}
        gate.set()
        late.settle(values)
        self.assertEqual(values["centre_x"], commands.Quantity(1.0, "mm"))   # untouched: the centroid
        self.assertEqual(values["centre_y"], commands.Quantity(40.0, "mm"))  # typed: kept
        self.assertEqual(values["centre_z"], commands.Quantity(3.0, "mm"))   # untouched, shown in inches
        self.assertEqual(values["count"], 6)

    def test_a_failed_centroid_keeps_the_box(self):
        broken = _Solid((5, 6, 7), (1, 2, 3))
        broken.BoundBox = V(Center=V(x=5, y=6, z=7))
        with mock.patch.object(commands, "shapes_centroid", side_effect=RuntimeError("no")):
            late = commands.LateCentroid([broken])
        values = {"centre_x": commands.Quantity(5.0, "mm")}
        self.assertEqual(late.settle(values)["centre_x"], commands.Quantity(5.0, "mm"))

    def _landed(self, dock):
        gate = threading.Event()
        late = commands.LateCentroid([_Solid((5, 6, 7), (1, 2, 3), gate)], wait=0.01)
        gate.set()
        late._thread.join(5)
        timer, after = mock.Mock(), mock.Mock()
        late._land(dock, timer, (after,))
        return timer, after

    def test_a_retired_card_stops_the_timer(self):
        """BUG-4479 (R29 item2_sweep s2, two crash reports): the sweep closed Circular Pattern and Link Circular
        Array on the pavilion before the centroid landed; the timer, a child of the retired dock, still ticked
        and read the `_foamcad_fields` that `_retire` had dropped."""
        retired = types.SimpleNamespace(_foamcad_retired=True)  # what _retire leaves: no _foamcad_* fields
        timer, after = self._landed(retired)
        timer.stop.assert_called_once_with()
        after.assert_not_called()

    def test_an_open_card_takes_the_centroid(self):
        class Field:
            def __init__(self, value):
                self.v, self.d = value, 2

            def value(self):
                return self.v

            def setValue(self, value):
                self.v = value

            def decimals(self):
                return self.d

            def setDecimals(self, d):
                self.d = d

            def blockSignals(self, flag):
                return False

        fields = {"centre_x": (Field(5.0), None), "centre_y": (Field(40.0), None), "centre_z": (Field(7.0), None)}
        dock = types.SimpleNamespace(_foamcad_fields=fields, _foamcad_rebase_field=mock.Mock())
        timer, after = self._landed(dock)
        timer.stop.assert_called_once_with()
        self.assertEqual([fields[n][0].v for n in commands.LateCentroid.NAMES], [1.0, 40.0, 3.0])
        after.assert_called_once_with()

    def test_the_cards_wait_only_at_commit(self):
        circular = inspect.getsource(commands.PatternCircular.Activated)
        self.assertNotIn("shapes_centroid(", circular)
        self.assertIn("late.settle(values)", circular)
        self.assertIn("params(values, wait=False)", circular)
        self.assertIn("late.fill(dock, axis_overlay, dock.request_preview)", circular)
        link = inspect.getsource(commands_link_array.LinkCircularArray.Activated)
        self.assertNotIn("shapes_centroid(", link)
        self.assertIn("late.settle(", link)
        self.assertIn("params(values, wait=False)", link)
        self.assertIn("late.fill(dock, dock.request_preview)", link)


class _Timer:
    """A QTimer stand-in: `tick()` is one timeout."""

    def __init__(self):
        self.running, self._slots = False, []
        self.timeout = types.SimpleNamespace(connect=self._slots.append)

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def tick(self):
        for slot in list(self._slots):
            slot()


class CommitBeforeTheCentroidTest(unittest.TestCase):
    """BUG-2349 (D2 sweep 2026-12-16, ERE-3): Circular Pattern on the pavilion, committed at once, spent 2593 ms of a
    2632 ms GUI turn in `settle`'s join. The commit now returns a pending Receipt and starts when the centroid is in."""

    def slow(self):
        gate = threading.Event()
        return gate, commands.LateCentroid([_Solid((5, 6, 7), (1, 2, 3), gate)], wait=0.01)

    def test_a_landed_centroid_commits_at_once(self):
        late = commands.LateCentroid([_Solid((5, 5, 5), (1, 2, 3))])
        late._thread.join(5)
        self.assertEqual(late.commit("CAD.PATTERN.CIRCULAR", lambda: "result"), "result")

    def test_a_commit_before_the_centroid_does_not_wait_and_starts_when_it_lands(self):
        gate, late = self.slow()
        started, timer = [], _Timer()
        done = types.SimpleNamespace(status=types.SimpleNamespace(value="committed"))
        receipt = late.commit("CAD.PATTERN.CIRCULAR", lambda: started.append(1) or done, timer)
        self.assertFalse(receipt.done)
        self.assertEqual(receipt.command_id, "CAD.PATTERN.CIRCULAR")
        timer.tick()                       # still integrating: nothing starts
        self.assertEqual(started, [])
        gate.set()
        late._thread.join(5)
        timer.tick()
        self.assertEqual(started, [1])
        self.assertFalse(timer.running)
        self.assertTrue(receipt.done)
        self.assertIs(receipt.result, done)
        self.assertEqual(receipt.outcome, "committed")

    def test_the_receipt_follows_a_routed_command(self):
        from foamcad.sched.tasks import Receipt
        gate, late = self.slow()
        inner, timer = Receipt(None), _Timer()
        receipt = late.commit("CAD.PATTERN.CIRCULAR", lambda: inner, timer)
        gate.set()
        late._thread.join(5)
        timer.tick()
        self.assertFalse(receipt.done)     # the worker is still running the pattern
        inner._finish("committed", "worker result", "routed")
        self.assertTrue(receipt.done)
        self.assertEqual((receipt.outcome, receipt.result), ("committed", "worker result"))

    def test_esc_before_the_start_cancels_and_never_starts(self):
        gate, late = self.slow()
        started, timer = [], _Timer()
        receipt = late.commit("CAD.PATTERN.CIRCULAR", lambda: started.append(1), timer)
        receipt.cancel()
        gate.set()
        late._thread.join(5)
        timer.tick()
        self.assertEqual((receipt.done, receipt.outcome, started), (True, "cancelled", []))
        self.assertFalse(timer.running)

    def test_both_cards_commit_through_it(self):
        self.assertIn("late.commit(self.operation_id, start)", inspect.getsource(commands.PatternCircular.Activated))
        self.assertIn("late.commit(operation, start)", inspect.getsource(commands_link_array._open))
        self.assertIn("late=late", inspect.getsource(commands_link_array.LinkCircularArray.Activated))


if __name__ == "__main__":
    unittest.main()
