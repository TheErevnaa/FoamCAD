# SPDX-License-Identifier: LGPL-2.1-or-later
"""Focused callback and cleanup tests for the Move XYZ handle group."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import types
import unittest

from Gui.manipulator import MoveTriadHandle, world_placement


class _Widget:
    def __init__(self, value=10.0):
        self.value_value = value
        self.minimum_value = -1000.0
        self.maximum_value = 1000.0

    def value(self):
        return self.value_value

    def setValue(self, value):
        self.value_value = value

    def blockSignals(self, blocked):
        return False

    def minimum(self):
        return self.minimum_value

    def maximum(self):
        return self.maximum_value


class _Translation:
    def __init__(self, x=0.0):
        self.x = x

    def getValue(self):
        return (self.x, 0.0, 0.0)


class _Dragger:
    def __init__(self):
        self.translation = _Translation()
        self.enabled = True


class _Rotation:
    def __init__(self, radians=0.0):
        from math import sin, cos
        self.value = (0.0, 0.0, sin(radians / 2.0), cos(radians / 2.0))

    def getValue(self):
        return self.value


class _RotationField:
    def __init__(self, radians=0.0):
        self.value = _Rotation(radians)

    def getValue(self):
        return self.value

    def setValue(self, value):
        self.value = value


class _RotateDragger:
    def __init__(self, radians=0.0):
        self.rotation = _RotationField(radians)


class _AxisWidget:
    def __init__(self):
        self.value = "Z"

    def setCurrentText(self, value):
        self.value = value

    def currentText(self):
        return self.value


class _Root:
    def __init__(self):
        self.removed = []

    def removeChild(self, child):
        self.removed.append(child)


class TestMoveTriadHandle(unittest.TestCase):
    def setUp(self):
        # exact drag arithmetic: the A1-07 drag increment off (BUG-3558 steps the triad as other handles)
        from unittest.mock import patch
        for name, value in (('drag_increment', 0.0), ('_ctrl_held', False)):
            patcher = patch('Gui.manipulator.' + name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_link_world_pose_walks_nested_assembly_owners(self):
        class Placement:
            def __init__(self, x):
                self.Base = x

            def multiply(self, other):
                return Placement(self.Base + other.Base)

        root = types.SimpleNamespace(TypeId='Assembly::AssemblyObject',
                                     Placement=Placement(100), InList=[])
        nested = types.SimpleNamespace(TypeId='Assembly::AssemblyObject',
                                       Placement=Placement(20), InList=[root])
        link = types.SimpleNamespace(TypeId='App::Link', Placement=Placement(3),
                                     InList=[nested])
        root.Group = [nested]
        nested.Group = [link]
        self.assertEqual(world_placement(link).Base, 123)

    def handle(self):
        handle = MoveTriadHandle.__new__(MoveTriadHandle)
        handle.closed = False
        handle.moving = False
        handle.active_name = None
        handle.scale = 1.0
        handle.root = _Root()
        handle.groups = [object(), object(), object()]
        handle.pick_styles = {}
        handle.rotation_pick_styles = []
        handle.bound = []
        handle._signals = []
        handle.view = types.SimpleNamespace()
        handle.draggers = {_Dragger(): "position_x"}
        handle.rotation_draggers = set()
        handle.dragger_axes = {}
        handle.coin = types.SimpleNamespace(SbRotation=lambda: _Rotation())
        handle.axis_widget = _AxisWidget()
        handle.fields = {"position_x": (_Widget(), None)}
        handle.dock = types.SimpleNamespace(_foamcad_request_preview=lambda: setattr(handle, "previewed", True))
        return handle

    def test_each_dragger_updates_its_matching_position_field(self):
        handle = self.handle()
        dragger = next(iter(handle.draggers))
        MoveTriadHandle.start(handle, dragger)
        dragger.translation.x = 4.0
        MoveTriadHandle.motion(handle, dragger)
        self.assertEqual(handle.fields["position_x"][0].value(), 14.0)
        MoveTriadHandle.finish(handle, dragger)
        self.assertTrue(handle.previewed)

    def test_a_click_or_a_drag_back_to_its_start_keeps_a_value_between_two_steps(self):
        """BUG-5061: the release ran the drag step without a drag, which rounded 10.3 to 10.5."""
        from unittest.mock import patch
        step = patch('Gui.manipulator.drag_increment', return_value=.5)  # on, as in the program
        step.start()
        self.addCleanup(step.stop)
        handle = self.handle()
        dragger = next(iter(handle.draggers))
        box = handle.fields["position_x"][0]
        box.setValue(10.3)
        MoveTriadHandle.start(handle, dragger)
        MoveTriadHandle.finish(handle, dragger)
        self.assertEqual(box.value(), 10.3)
        dragger.translation = _Translation()
        MoveTriadHandle.start(handle, dragger)
        dragger.translation.x = 4.0
        MoveTriadHandle.motion(handle, dragger)
        self.assertEqual(box.value(), 14.5)
        dragger.translation.x = 0.0
        MoveTriadHandle.motion(handle, dragger)
        MoveTriadHandle.finish(handle, dragger)
        self.assertEqual(box.value(), 10.3)

    def test_rotation_ring_selects_axis_and_updates_exact_angle(self):
        handle = self.handle()
        dragger = _RotateDragger()
        handle.draggers[dragger] = "rotation"
        handle.rotation_draggers.add(dragger)
        handle.dragger_axes[dragger] = "X"
        handle.fields["rotation"] = (_Widget(10.0), None)

        MoveTriadHandle.start(handle, dragger)
        self.assertEqual(handle.axis_widget.value, "X")
        dragger.rotation = _RotationField(0.5)
        MoveTriadHandle.motion(handle, dragger)
        self.assertAlmostEqual(handle.fields["rotation"][0].value(), 38.6479, places=3)
        MoveTriadHandle.finish(handle, dragger)
        self.assertTrue(handle.previewed)

    def test_rotation_ring_wraps_continuously_across_180_degrees(self):
        from math import radians
        handle = self.handle()
        dragger = _RotateDragger(radians(179.0))
        handle.draggers[dragger] = "rotation"
        handle.rotation_draggers.add(dragger)
        handle.dragger_axes[dragger] = "Y"
        handle.fields["rotation"] = (_Widget(0.0), None)

        MoveTriadHandle.start(handle, dragger)
        dragger.rotation = _RotationField(radians(-179.0))
        MoveTriadHandle.motion(handle, dragger)
        self.assertAlmostEqual(handle.fields["rotation"][0].value(), 2.0)

    def test_close_removes_all_triads_and_stops_callbacks(self):
        handle = self.handle()
        groups = tuple(handle.groups)
        handle.close()
        self.assertTrue(handle.closed)
        self.assertEqual(handle.groups, [])
        self.assertEqual(handle.draggers, {})
        self.assertEqual(handle.root.removed, list(groups))

    def test_frame_switch_preserves_world_pivot_under_rotated_parent(self):
        class Vector:
            def __init__(self, x, y, z):
                self.x, self.y, self.z = x, y, z

        class Parent:
            def multVec(self, point):
                return Vector(100 - point.y, point.x, point.z)

            def inverse(self):
                return types.SimpleNamespace(
                    multVec=lambda point: Vector(point.y, 100 - point.x, point.z)
                )

        handle = self.handle()
        handle.fields = {name: (_Widget(value), None) for name, value in
                         zip(MoveTriadHandle._NAMES, (10, 20, 30))}
        handle.parent_placement = Parent()
        handle.frame_widget = _AxisWidget()
        handle.frame_widget.value = 'World'
        handle._display_frame = 'Local'
        handle.pill = None
        handle.remove = lambda: None
        handle._build = lambda: None
        with patch_modules({'FoamApp': types.SimpleNamespace(Vector=Vector)}):
            handle._frame_changed()
            self.assertEqual([handle.fields[name][0].value() for name in MoveTriadHandle._NAMES],
                             [80, 10, 30])
            handle.frame_widget.value = 'Local'
            handle._frame_changed()
            self.assertEqual([handle.fields[name][0].value() for name in MoveTriadHandle._NAMES],
                             [10, 20, 30])


if __name__ == "__main__":
    unittest.main()
