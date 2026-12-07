# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC4 exit criterion 3: exact numeric editing and drag interaction agree.

The claim under test is structural, not statistical. A drag's only effect on
the model is `apply_drag`, which writes `Distance` -- the same property the
dimension box writes and the same one `execute()` reads. There are not two
implementations to compare; there is one property.

So these tests assert that the drag path *is* the numeric path, and that the
drag arithmetic is exact. What they cannot test is the pointer: turning mouse
motion into millimetres is Coin3D's job and needs a real GUI session. That half
is reported as PARTIAL in the FC4 check rather than claimed here.

Runs without FoamCAD or a display: `drag_delta` and `apply_drag` are pure.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

from dragghost import (  # noqa: E402
    GHOST_TRANSPARENCY,
    ghost_faces,
    ghost_translation,
)
from viewprovider import (  # noqa: E402
    DRAG_DEADZONE_DEG,
    DRAG_DEADZONE_MM,
    DRAG_DIMENSION,
    DRAG_SNAP_DEG,
    DRAG_SNAP_MM,
    apply_drag,
    delta_for,
    drag_delta,
    drag_dimension,
    read_dimension,
    rotation_angle_deg,
)


class _Node:
    """The only surface a drag touches."""

    def __init__(self, distance=0.0):
        self.Distance = distance
        self.Shape = "untouched"
        self.Targets = ["Face1"]


class TestDragArithmetic(unittest.TestCase):
    def test_movement_becomes_a_delta(self):
        self.assertAlmostEqual(drag_delta(0.0, 5.0), 5.0)
        self.assertAlmostEqual(drag_delta(10.0, 7.0), -3.0)

    def test_snapping_makes_a_drag_exact(self):
        """7.2 requires entering an exact value while dragging.

        Snapping means a dragged value is already exact at the increment, so a
        drag and a typed value agree at the same precision instead of the drag
        producing 4.9999997.
        """
        self.assertAlmostEqual(drag_delta(0.0, 4.97), 5.0)
        self.assertAlmostEqual(drag_delta(0.0, 5.04), 5.0)
        self.assertAlmostEqual(drag_delta(0.0, 5.06), 5.1)

    def test_deadzone_ignores_a_click(self):
        """A click that moves a pixel must not change a dimension."""
        self.assertEqual(drag_delta(0.0, DRAG_DEADZONE_MM / 2.0), 0.0)
        self.assertEqual(drag_delta(0.0, 0.0), 0.0)

    def test_deadzone_does_not_swallow_a_real_drag(self):
        self.assertNotEqual(drag_delta(0.0, DRAG_SNAP_MM * 3), 0.0)

    def test_snapping_can_be_disabled(self):
        self.assertAlmostEqual(drag_delta(0.0, 4.97, snap=0.0), 4.97)

    def test_delta_is_deterministic(self):
        """20.5: the same input must always give the same result."""
        values = {drag_delta(1.0, 6.03) for _ in range(50)}
        self.assertEqual(len(values), 1)


class TestDragAndTypedAgree(unittest.TestCase):
    """The load-bearing claim of FC4 exit criterion 3."""

    def test_drag_writes_only_distance(self):
        """A drag must not compute geometry or touch the shape.

        If it did, a dragged edit and a typed edit would be two code paths and
        could diverge. The recompute is FoamCAD's, exactly as when the user
        types in the property editor.
        """
        node = _Node(distance=5.0)
        apply_drag(node, 5.0, 3.0)

        self.assertEqual(node.Distance, 8.0)
        self.assertEqual(node.Shape, "untouched")
        self.assertEqual(node.Targets, ["Face1"])

    def test_drag_result_equals_typed_result(self):
        """Same value by either route, because it is the same property."""
        dragged = _Node(distance=5.0)
        apply_drag(dragged, 5.0, 7.0)

        typed = _Node(distance=5.0)
        typed.Distance = 12.0

        self.assertEqual(dragged.Distance, typed.Distance)

    def test_drag_returns_the_value_it_wrote(self):
        node = _Node(distance=2.0)
        self.assertEqual(apply_drag(node, 2.0, 1.5), node.Distance)

    def test_a_dragged_value_is_exactly_representable(self):
        """A snapped drag lands on a value a user could have typed.

        Not 4.999999999: a value the dimension box would show unrounded.
        """
        node = _Node(distance=0.0)
        apply_drag(node, 0.0, drag_delta(0.0, 4.97))
        self.assertEqual(node.Distance, 5.0)
        self.assertEqual(float(f"{node.Distance:.10g}"), node.Distance)


class TestNoSecondImplementation(unittest.TestCase):
    """3.5, applied to interaction: the GUI must not reimplement the edit."""

    def test_viewprovider_does_no_geometry(self):
        source = (_MODULE / "Gui" / "viewprovider.py").read_text(encoding="utf-8")
        for forbidden in ("import Part", "addObject", ".Shape =", "makeBox"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(
                    forbidden,
                    source,
                    f"the view provider must not do geometry ({forbidden})",
                )

    def test_apply_drag_is_small_enough_to_audit(self):
        """The drag's whole effect should be readable at a glance.

        If it grows, it has started doing something other than writing a
        property -- and that is when the two paths begin to diverge.
        """
        import ast

        source = (_MODULE / "Gui" / "viewprovider.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        function = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "apply_drag"
        )

        # Count real statements via the AST. A line-based count treats the
        # interior of a docstring as code, which is how an earlier version of
        # this test failed a three-statement function for being nine lines.
        body = function.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            body = body[1:]  # drop the docstring

        self.assertLessEqual(
            len(body),
            4,
            f"apply_drag has grown to {len(body)} statements; if it does more "
            f"than write a property, the dragged and typed paths have started "
            f"to diverge",
        )


class _Quantity:
    """What FoamCAD hands back for a Distance or an Angle property."""

    def __init__(self, value):
        self.Value = float(value)


class TestEveryKindDragsTheDimensionItReads(unittest.TestCase):
    """R5 P5: the handle writes the property that kind's `execute()` reads.

    Before P5 the drag wrote `Distance` for every kind. Three kinds do not read
    it: `compute_pull_revolve` and `compute_pull_sweep` say so in their
    docstrings, and `compute_fill_face` does not take the argument at all. On
    those nodes the handle moved, the number changed, and the solid did not.
    """

    def test_the_table_covers_exactly_the_stack_s_kinds(self):
        from foamcad.direct.stack import KINDS

        self.assertEqual(sorted(DRAG_DIMENSION), sorted(KINDS))
        self.assertGreaterEqual(len(KINDS), 9, "the stack lost kinds")

    def test_the_kinds_that_ignore_distance_get_no_distance_handle(self):
        """Derived from the stack, not from a copy of today's answer.

        Two independent facts in `foamcad.direct.stack` decide this, and both
        are read here rather than restated: `execute()` special-cases the one
        kind it does not pass `Distance` to at all, and the compute functions
        that take the argument to keep a single dispatch signature say in
        their own docstrings when they do not use it. A kind that starts
        reading `Distance` will fail this test rather than quietly pass it.
        """
        import inspect

        from foamcad.direct import stack

        dispatch = inspect.getsource(stack.DirectEdit.execute)
        audited = 0
        for kind, compute in stack._COMPUTE.items():
            passed_distance = (
                "if kind == KIND_FILL_FACE:" not in dispatch or kind != stack.KIND_FILL_FACE
            )
            reads_distance = passed_distance and (
                "`distance_mm` is unused" not in inspect.getsource(compute)
            )
            dimension = drag_dimension(kind)
            if reads_distance:
                self.assertEqual(
                    (dimension or ("", ""))[0], "Distance",
                    "%s reads Distance but the handle drags something else" % kind,
                )
            else:
                self.assertNotEqual(
                    (dimension or ("", ""))[0], "Distance",
                    "%s drags Distance but does not read it" % kind,
                )
            audited += 1
        self.assertEqual(audited, len(stack._COMPUTE))
        self.assertGreaterEqual(audited, 9)
        # Anti-vacuity: the split is real in both directions.
        without = [k for k in stack._COMPUTE if (drag_dimension(k) or ("",))[0] != "Distance"]
        self.assertEqual(sorted(without), ["fill_face", "move_feature", "move_features", "pull_revolve", "pull_sweep"])

    def test_revolve_drags_its_angle(self):
        self.assertEqual(drag_dimension("pull_revolve"), ("Angle", "angle"))

    def test_sweep_and_fill_decline_rather_than_offer_a_dead_handle(self):
        self.assertIsNone(drag_dimension("pull_sweep"))
        self.assertIsNone(drag_dimension("fill_face"))

    def test_an_unknown_kind_gets_no_handle(self):
        self.assertIsNone(drag_dimension("pull_something_new"))
        self.assertIsNone(drag_dimension(""))

    def test_setedit_declines_when_there_is_no_dimension(self):
        from types import SimpleNamespace
        from viewprovider import ViewProviderDirectEdit
        provider = ViewProviderDirectEdit.__new__(ViewProviderDirectEdit)
        for kind in ('pull_sweep', 'fill_face', 'unknown'):
            view = SimpleNamespace(Object=SimpleNamespace(EditKind=kind))
            self.assertFalse(provider.setEdit(view))
            self.assertFalse(provider.doubleClicked(view))


class TestTheAngularDragIsTheSameRule(unittest.TestCase):
    """P5's rotate handle reuses `drag_delta`; only the steps differ."""

    def test_degrees_snap_at_the_angular_increment(self):
        self.assertAlmostEqual(delta_for("angle", 0.0, 12.34), 12.5)
        self.assertAlmostEqual(delta_for("angle", 0.0, DRAG_DEADZONE_DEG / 2.0), 0.0)
        self.assertGreater(DRAG_SNAP_DEG, DRAG_SNAP_MM)

    def test_millimetres_are_unchanged(self):
        self.assertAlmostEqual(delta_for("length", 0.0, 4.97), 5.0)
        self.assertAlmostEqual(delta_for("length", 0.0, DRAG_DEADZONE_MM / 2.0), 0.0)
        self.assertAlmostEqual(
            delta_for("length", 0.0, 4.97), drag_delta(0.0, 4.97),
        )

    def test_an_unknown_unit_falls_back_to_the_linear_steps(self):
        self.assertAlmostEqual(delta_for("furlong", 0.0, 4.97), drag_delta(0.0, 4.97))

    def test_a_coin_quaternion_becomes_a_signed_angle(self):
        import math

        for degrees in (-179.0, -90.0, -0.5, 0.0, 0.5, 45.0, 90.0, 179.0):
            half = math.radians(degrees) / 2.0
            quaternion = (0.0, 0.0, math.sin(half), math.cos(half))
            self.assertAlmostEqual(rotation_angle_deg(quaternion), degrees, places=6)

    def test_the_angle_wraps_the_short_way(self):
        import math

        half = math.radians(350.0) / 2.0
        quaternion = (0.0, 0.0, math.sin(half), math.cos(half))
        self.assertAlmostEqual(rotation_angle_deg(quaternion), -10.0, places=6)


class TestApplyDragWritesOneProperty(unittest.TestCase):
    """The structural claim, restated for the per-kind property."""

    def test_the_named_property_is_the_only_thing_written(self):
        node = _Node(3.0)
        node.Angle = 20.0
        apply_drag(node, 20.0, 12.5, "Angle")
        self.assertAlmostEqual(node.Angle, 32.5)
        self.assertAlmostEqual(node.Distance, 3.0, msg="a second property moved")
        self.assertEqual(node.Shape, "untouched")

    def test_distance_remains_the_default(self):
        node = _Node(3.0)
        self.assertAlmostEqual(apply_drag(node, 3.0, 1.5), 4.5)
        self.assertAlmostEqual(node.Distance, 4.5)

    def test_a_quantity_property_is_read_as_a_number(self):
        node = _Node(0.0)
        node.Angle = _Quantity(37.5)
        self.assertAlmostEqual(read_dimension(node, "Angle"), 37.5)
        self.assertAlmostEqual(read_dimension(node, "Distance"), 0.0)
        self.assertAlmostEqual(read_dimension(node, "Nonexistent"), 0.0)


class TestTheGhostIsDecorationOnly(unittest.TestCase):
    """R5 P6, cheap tier. The preview moves with the drag and nothing else.

    P6's honest disclosure is the point of these tests as much as the
    behaviour: the ghost is a translated stand-in, so it is checked to be
    exactly a translation, and the module is checked to write nothing.
    """

    class _Face:
        pass

    class _Shape:
        def __init__(self, count):
            self.Faces = [TestTheGhostIsDecorationOnly._Face() for _ in range(count)]

    class _Vector:
        def __init__(self, x, y, z):
            self.x, self.y, self.z = x, y, z

    def test_the_ghost_moves_exactly_as_the_committed_edit_will(self):
        direction = self._Vector(0.0, 0.0, 1.0)
        self.assertEqual(ghost_translation(direction, 5.0), (0.0, 0.0, 5.0))
        self.assertEqual(ghost_translation(direction, -2.5), (0.0, 0.0, -2.5))
        self.assertEqual(ghost_translation(direction, 0.0), (0.0, 0.0, 0.0))
        self.assertEqual(ghost_translation(direction, None), (0.0, 0.0, 0.0))

    def test_an_oblique_normal_scales_every_component(self):
        direction = self._Vector(0.6, 0.0, 0.8)
        x, y, z = ghost_translation(direction, 10.0)
        self.assertAlmostEqual(x, 6.0)
        self.assertAlmostEqual(y, 0.0)
        self.assertAlmostEqual(z, 8.0)

    def test_targets_resolve_one_based_and_skip_what_is_not_a_face(self):
        shape = self._Shape(3)
        self.assertEqual(ghost_faces(shape, ["Face1"]), [shape.Faces[0]])
        self.assertEqual(ghost_faces(shape, ["Face3"]), [shape.Faces[2]])
        self.assertEqual(ghost_faces(shape, ["Edge2", "Vertex1", ""]), [])
        self.assertEqual(ghost_faces(shape, ["Face9"]), [], "out of range must be dropped")
        self.assertEqual(ghost_faces(shape, []), [])
        self.assertEqual(len(ghost_faces(shape, ["Face1", "Face2"])), 2)

    def test_the_ghost_is_translucent_enough_to_read_through(self):
        self.assertGreater(GHOST_TRANSPARENCY, 0.3)
        self.assertLess(GHOST_TRANSPARENCY, 1.0)

    def test_the_preview_module_writes_nothing_to_the_document(self):
        source = (_MODULE / "Gui" / "dragghost.py").read_text(encoding="utf-8")
        for forbidden in ("setattr(", ".Distance =", ".Shape =", "recompute("):
            self.assertNotIn(
                forbidden, source, "the ghost must not touch the document: %s" % forbidden
            )
        self.assertIn("tessellate(", source, "the ghost draws nothing")



if __name__ == "__main__":
    unittest.main(verbosity=2)
