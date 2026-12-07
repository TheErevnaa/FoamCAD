# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 B2: live parameter edits (PARAM.EDIT.* and PARAM.REGENERATE coalesce=) and the slider maths (B1).

A drag is many regenerates and ONE undo step; Cancel puts the values and the model back and leaves no step; a
refused tick leaves the model at the last good value and the drag open. The document is a stub that does
transactions the way the Facade uses them (open / commit / abort, one undo entry per committed change), so the
undo-step count is observable without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402
from foamcad.param import edit, register_all  # noqa: E402
from foamcad.param.slider import (  # noqa: E402
    NONE, SLIDER, SPIN, control_for, preview_values, ranged, round_step, slider_scale)
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


class _Box:
    def __init__(self, name, length):
        self.Name = name
        self.Length = length
        self.Width = 10.0
        self.State = []
        self.Shape = None
        self.InListRecursive = []
        self.built = length  # what the last recompute built


class _TransactingDocument:
    """Objects with plain float properties; a transaction snapshots them, commit pushes one undo entry."""

    Name = "doc"
    UndoMode = 1

    def __init__(self):
        self.a = _Box("BoxA", 20.0)
        self.b = _Box("BoxB", 30.0)
        self.Objects = [self.a, self.b]
        self.undo_stack = []
        self._open = None
        self.recomputed = []
        self.fail_above = None  # BoxA's recompute fails when its Length is above this

    def getObject(self, name):
        return {o.Name: o for o in self.Objects}.get(name)

    def _state(self):
        return {o.Name: (o.Length, o.Width) for o in self.Objects}

    def openTransaction(self, label):
        self._open = (label, self._state())

    def commitTransaction(self):
        if self._open is not None and self._open[1] != self._state():
            self.undo_stack.append(self._open)
        self._open = None

    def abortTransaction(self):
        if self._open is not None:
            for o in self.Objects:
                o.Length, o.Width = self._open[1][o.Name]
                o.State = []
                o.built = o.Length
        self._open = None

    @property
    def UndoCount(self):
        return len(self.undo_stack)

    def undo(self):
        label, state = self.undo_stack.pop()
        for o in self.Objects:
            o.Length, o.Width = state[o.Name]
            o.built = o.Length

    def recompute(self, *args):
        for o in self.Objects:
            if o.built != o.Length:
                self.recomputed.append(o.Name)
                o.built = o.Length
        a = self.a
        a.State = ["Invalid"] if self.fail_above is not None and a.Length > self.fail_above else []


class _Edit(unittest.TestCase):
    def setUp(self):
        self.document = _TransactingDocument()
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.document)
        register_all(self.facade)
        self._keys = 0
        for name, obj, value in (("Span", "BoxA", 20.0), ("Depth", "BoxB", 30.0)):
            self.ok(self.run_command("PARAM.REGISTER", name=name, value=Quantity(value, "mm"),
                                     minimum=Quantity(5.0, "mm"), maximum=Quantity(100.0, "mm")))
            self.ok(self.run_command("PARAM.BIND.PROPERTY", parameter=name.lower(), object=obj, property="Length"))
        self.document.undo_stack.clear()
        self.document.recomputed.clear()

    def run_command(self, command_id, **params):
        self._keys += 1
        return self.facade.execute(Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                                           expected_revision=self.graph.head, idempotency_key=f"edit-{self._keys}",
                                           params=params))

    def ok(self, result):
        self.assertTrue(result.succeeded or result.needs_review, result.message)
        return result

    def payload(self, result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)

    def values(self):
        return {p.export_name: p.value for p in self.regions.__foamcad_parameters__.parameters.values()}

    def begin(self, *names):
        result = self.ok(self.run_command("PARAM.EDIT.BEGIN", parameters=list(names)))
        return self.payload(result, "parameter_edit")["token"]

    def tick(self, token, **values):
        return self.run_command("PARAM.REGENERATE", coalesce=token,
                                values={k: Quantity(v, "mm") for k, v in values.items()})


class TestCoalescedEdit(_Edit):
    def test_a_drag_is_one_undo_step(self):
        token = self.begin("span")
        for value in (25.0, 30.0, 42.5, 50.0):
            self.ok(self.tick(token, span=value))
            self.assertEqual(self.document.a.Length, value)
        self.assertEqual(self.document.UndoCount, 0, "nothing is a step until the drag ends")
        result = self.ok(self.run_command("PARAM.EDIT.COMMIT", token=token))
        self.assertEqual(self.payload(result, "parameter_edit")["ticks"], 4)
        self.assertEqual(self.document.UndoCount, 1)
        self.assertEqual(self.document.undo_stack[0][0], "FoamCAD: Drag Span")
        self.document.undo()
        self.assertEqual(self.document.a.Length, 20.0)

    def test_a_tick_rebuilds_only_what_the_moved_parameter_drives(self):
        token = self.begin("span")
        result = self.ok(self.tick(token, span=40.0))
        self.assertEqual(self.document.recomputed, ["BoxA"])
        self.assertEqual(self.payload(result, "design_point")["objects_touched"], ["BoxA"])
        self.assertEqual(self.document.b.Length, 30.0)
        self.ok(self.run_command("PARAM.EDIT.COMMIT", token=token))

    def test_a_pending_value_of_another_parameter_is_not_written_by_a_tick(self):
        self.ok(self.run_command("PARAM.SET", parameter="depth", value=Quantity(60.0, "mm")))  # Set Only
        token = self.begin("span")
        self.ok(self.tick(token, span=40.0))
        self.assertEqual(self.document.b.Length, 30.0, "Depth stays pending, as Set Only left it")
        self.ok(self.run_command("PARAM.EDIT.COMMIT", token=token))

    def test_cancel_restores_the_values_and_the_model_and_leaves_no_step(self):
        token = self.begin("span", "depth")
        self.ok(self.tick(token, span=60.0))
        self.ok(self.tick(token, depth=70.0))
        result = self.ok(self.run_command("PARAM.EDIT.CANCEL", token=token))
        self.assertTrue(self.payload(result, "parameter_edit")["cancelled"])
        self.assertEqual((self.document.a.Length, self.document.b.Length), (20.0, 30.0))
        self.assertEqual(self.values(), {"span": 20.0, "depth": 30.0})
        self.assertEqual(self.regions.__foamcad_parameters__.pending(), {})
        self.assertEqual(self.document.UndoCount, 0)
        self.assertIsNone(edit.session(self.facade))

    def test_a_value_out_of_range_is_refused_and_the_drag_goes_on(self):
        token = self.begin("span")
        self.ok(self.tick(token, span=40.0))
        refused = self.tick(token, span=150.0)
        self.assertFalse(refused.succeeded)
        self.assertIn("above its maximum", refused.message)
        self.assertEqual(self.payload(refused, "parameter_edit_refused")["last_good"], {"span": 40.0})
        self.assertEqual(self.document.a.Length, 40.0)
        self.ok(self.tick(token, span=45.0))
        self.ok(self.run_command("PARAM.EDIT.COMMIT", token=token))
        self.assertEqual(self.document.UndoCount, 1)

    def test_a_failed_rebuild_rolls_back_to_the_last_good_value(self):
        self.document.fail_above = 50.0
        token = self.begin("span")
        self.ok(self.tick(token, span=45.0))
        refused = self.tick(token, span=55.0)
        self.assertFalse(refused.succeeded)
        self.assertIn("did not rebuild", refused.message)
        self.assertIn("last good value: span = 45", refused.message)
        self.assertEqual(self.document.a.Length, 45.0)
        self.assertEqual(self.values()["span"], 45.0)
        self.assertEqual(self.document.a.State, [])
        self.ok(self.tick(token, span=48.0))
        result = self.ok(self.run_command("PARAM.EDIT.COMMIT", token=token))
        self.assertEqual(self.payload(result, "parameter_edit")["refused"], 1)
        self.assertEqual(self.document.UndoCount, 1, "the refusal did not split the drag")
        self.document.undo()
        self.assertEqual(self.document.a.Length, 20.0)

    def test_keyboard_steps_are_one_undo_step_each(self):
        for value in (21.0, 22.0):
            token = self.begin("span")
            self.ok(self.tick(token, span=value))
            self.ok(self.run_command("PARAM.EDIT.COMMIT", token=token))
        self.assertEqual(self.document.UndoCount, 2)

    def test_refusals_of_the_bracket(self):
        token = self.begin("span")
        again = self.run_command("PARAM.EDIT.BEGIN", parameters=["depth"])
        self.assertIs(again.status, LifecycleState.FAILED)
        self.assertIn("is open", again.message)
        stranger = self.tick("not-the-token", span=30.0)
        self.assertIn("no open edit has the token", stranger.message)
        other = self.tick(token, depth=40.0)
        self.assertIn("not part of the edit", other.message)
        self.ok(self.run_command("PARAM.EDIT.CANCEL", token=token))
        late = self.run_command("PARAM.EDIT.COMMIT", token=token)
        self.assertIs(late.status, LifecycleState.FAILED)

    def test_a_driven_parameter_cannot_be_dragged(self):
        self.ok(self.run_command("PARAM.REGISTER", name="Twice", value=Quantity(40.0, "mm"),
                                 formula="2 * span"))
        result = self.run_command("PARAM.EDIT.BEGIN", parameters=["twice"])
        self.assertFalse(result.succeeded)
        self.assertIn("driven by the formula", result.message)

    def test_a_driven_dependent_follows_the_tick(self):
        self.ok(self.run_command("PARAM.REGISTER", name="Twice", value=Quantity(40.0, "mm"),
                                 formula="2 * span"))
        self.ok(self.run_command("PARAM.BIND.PROPERTY", parameter="twice", object="BoxB", property="Width"))
        token = self.begin("span")
        self.ok(self.tick(token, span=30.0))
        self.assertEqual(self.document.b.Width, 60.0)
        self.ok(self.run_command("PARAM.EDIT.COMMIT", token=token))

    def test_the_operations_are_in_the_catalogue(self):
        for op in edit.EDIT_OPS:
            self.assertIn(op, SPEC)
        self.assertIn("coalesce", SPEC["PARAM.REGENERATE"])


class TestSliderMaths(unittest.TestCase):
    def test_round_steps(self):
        self.assertEqual(round_step(100.0), 0.5)
        self.assertEqual(round_step(42.3), 0.2)
        self.assertEqual(round_step(0.27), 0.001)
        self.assertEqual(round_step(1e6), 5000.0)
        self.assertEqual(round_step(200.0), 1.0)

    def test_steps_are_one_two_or_five_and_give_enough_positions(self):
        for low, high in ((0, 100), (5, 47.3), (0.1, 0.37), (-30, 30), (1, 1000), (12.345, 98.76), (0, 7e-4)):
            scale = slider_scale(low, high)
            mantissa = float(("%e" % scale.step).split("e")[0])
            self.assertIn(mantissa, (1.0, 2.0, 5.0))
            self.assertGreaterEqual((high - low) / scale.step, 200)
            self.assertLess((high - low) / (scale.step * (2.5 if mantissa == 2.0 else 2.0)), 200,
                            "the next coarser step would still fit: not the coarsest")

    def test_the_ends_are_exact_and_the_inner_stops_round(self):
        scale = slider_scale(12.345, 98.76)
        self.assertEqual(scale.value_at(0), 12.345)
        self.assertEqual(scale.value_at(scale.count - 1), 98.76)
        self.assertEqual(scale.value_at(1), 12.4)
        self.assertEqual(scale.value_at(scale.count - 2), 98.6)
        for index in range(1, scale.count - 1):
            value = scale.value_at(index)
            self.assertAlmostEqual(value / scale.step, round(value / scale.step), places=6)
            self.assertEqual(scale.index_of(value), index)
        values = [scale.value_at(i) for i in range(scale.count)]
        self.assertEqual(values, sorted(set(values)))

    def test_index_of_clamps_and_rounds(self):
        scale = slider_scale(0.0, 100.0)
        self.assertEqual(scale.index_of(-5.0), 0)
        self.assertEqual(scale.index_of(500.0), scale.count - 1)
        self.assertEqual(scale.value_at(scale.index_of(33.37)), 33.5)

    def test_preview_values(self):
        self.assertEqual(preview_values(0.0, 10.0, 4), [0.0, 2.5, 5.0, 7.5, 10.0])
        self.assertEqual(len(preview_values(5.0, 100.0)), 11)
        self.assertEqual(preview_values(1, 4, 10, integer=True), [1, 2, 3, 4])
        with self.assertRaises(ValueError):
            preview_values(5.0, 5.0)

    def test_which_rows_get_a_slider(self):
        rows = [
            {"type": "continuous", "minimum": 1.0, "maximum": 10.0},
            {"type": "integer", "minimum": 1, "maximum": 8},
            {"type": "continuous", "minimum": 1.0, "maximum": None},
            {"type": "continuous", "minimum": 5.0, "maximum": 5.0},
            {"type": "continuous", "minimum": 1.0, "maximum": 10.0, "formula": "2 * a"},
            {"type": "boolean"},
            {"type": "discrete", "minimum": 1.0, "maximum": 3.0, "choices": [1.0, 3.0]},
        ]
        kinds = [control_for(r)[0] for r in rows]
        self.assertEqual(kinds, [SLIDER, SPIN, NONE, NONE, NONE, NONE, NONE])
        self.assertIn("Maximum", control_for(rows[2])[1])
        self.assertIn("formula", control_for(rows[4])[1])
        self.assertEqual(ranged(rows), rows[:2])


class TestDragState(unittest.TestCase):
    def test_throttle_latest_wins(self):
        from foamcad.param.slider import DragState
        drag = DragState(10.0, interval=0.1)
        self.assertEqual(drag.move(11.0, 0.00), 11.0)   # the first tick goes at once
        self.assertIsNone(drag.move(12.0, 0.03))        # held back by the throttle
        self.assertIsNone(drag.move(13.0, 0.06))        # replaces the held value
        self.assertIsNone(drag.flush(0.08))             # not yet due
        self.assertAlmostEqual(drag.due_in(0.08), 0.02)
        self.assertEqual(drag.flush(0.11), 13.0)        # the newest one wins, 12 is never sent
        self.assertIsNone(drag.flush(0.30))
        self.assertEqual(drag.ticks, 2)
        self.assertEqual(drag.release(), 13.0)

    def test_escape_restores_and_commits_nothing(self):
        from foamcad.param.slider import DragState
        drag = DragState(10.0)
        drag.move(15.0, 0.0)
        self.assertEqual(drag.cancel(), 10.0)
        self.assertIsNone(drag.move(16.0, 1.0))
        self.assertIsNone(drag.release())

    def test_refusal_keeps_last_good(self):
        from foamcad.param.slider import DragState
        drag = DragState(10.0)
        drag.answered(12.0, True)
        drag.answered(99.0, False, "out of range")
        self.assertEqual((drag.last_good, drag.refusal), (12.0, "out of range"))
        drag.answered(13.0, True)
        self.assertEqual((drag.last_good, drag.refusal), (13.0, ""))

    def test_release_where_it_started_is_no_step(self):
        from foamcad.param.slider import DragState
        drag = DragState(10.0)
        drag.move(12.0, 0.0)
        drag.move(10.0, 1.0)
        self.assertIsNone(drag.release())


if __name__ == "__main__":
    unittest.main()
