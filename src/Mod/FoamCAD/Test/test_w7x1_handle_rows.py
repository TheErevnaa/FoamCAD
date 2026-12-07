# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X1 (W7-E-008): ui_state lists the open tool's in-canvas handles with the view pixel to press, the
option each drives and a drag path that grows its value, so an agent can drag a handle with input_pointer.

The geometry is checked with a plain projector (world x, y -> view pixels, y down); the rows of a real Move triad
and of a parameter handle (Coin transforms and draggers, no FoamCAD window) come out of ``describe_handles``."""
import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402


class _Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)


_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_foamapp_stub.Vector = _Vector
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import manipulator  # noqa: E402
    from foamcad.agent import input_tools  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def project(point):
    """Top view, 10 px per mm, origin at (500, 400), y down on screen."""
    return 500.0 + 10.0 * point[0], 400.0 - 10.0 * point[1]


def _coin():
    try:
        from pivy import coin
    except ImportError:
        return None
    coin.SoDB.init()
    coin.SoInteraction.init()
    return coin


class _Signal:
    def connect(self, _fn):
        pass


class _Spin:
    valueChanged = _Signal()

    def __init__(self, value=0.0):
        self._value = value

    def value(self):
        return self._value


class _Units:
    def __init__(self, text):
        self.text = text

    def currentText(self):
        return self.text


class Geometry(unittest.TestCase):
    def test_linear_press_point_is_on_the_arrowhead_and_the_path_grows_the_value(self):
        row = manipulator.linear_handle_geometry((0, 0, 0), (1, 0, 0), 2.0, project)
        self.assertEqual(row['centre'], [500.0, 400.0])
        self.assertEqual(row['pixel'], [523.0, 400.0])  # 1.15 dragger units x 2 mm x 10 px, whole pixels
        self.assertEqual(row['increase'], [1.0, 0.0])
        self.assertEqual(row['pixels_per_mm'], 10.0)
        self.assertFalse(row['edge_on'])
        self.assertIsNone(row['grabbable'])  # no pick test given
        self.assertEqual(row['drag_path'], [[523.0, 400.0], [583.0, 400.0]])

    def test_the_first_grab_point_the_pick_test_takes_is_the_press_point(self):
        tried = []

        def takes(pixel):
            tried.append(pixel)
            return pixel == [500.0, 400.0]  # only the bar's root (0.0 units) takes the handle

        row = manipulator.linear_handle_geometry((0, 0, 0), (1, 0, 0), 2.0, project, takes=takes)
        self.assertEqual(row['pixel'], [500.0, 400.0])
        self.assertTrue(row['grabbable'])
        self.assertEqual(tried[:4], [[523.0, 400.0], [526.0, 400.0], [521.0, 400.0], [500.0, 400.0]])
        row = manipulator.linear_handle_geometry((0, 0, 0), (1, 0, 0), 2.0, project, takes=lambda pixel: False)
        self.assertEqual((row['pixel'], row['grabbable']), ([523.0, 400.0], False))

    def test_linear_share_and_screen_direction(self):
        row = manipulator.linear_handle_geometry((1, 1, 0), (0, 1, 0), 1.0, project, share=.5)
        self.assertEqual(row['increase'], [0.0, -1.0])  # +Y in the world is up on screen
        self.assertEqual(row['pixels_per_mm'], 5.0)  # half the drag goes to this side

    def test_a_handle_pointing_at_the_camera_is_edge_on(self):
        row = manipulator.linear_handle_geometry((0, 0, 0), (0, 0, 1), 2.0, project)
        self.assertTrue(row['edge_on'])
        self.assertIsNone(row['pixels_per_mm'])

    def test_angle_arc_turns_positively_about_u_cross_v(self):
        row = manipulator.angle_handle_geometry((0, 0, 0), (1, 0, 0), (0, 1, 0), 2.0, project)
        first, last = row['drag_path'][0], row['drag_path'][-1]
        self.assertEqual(row['pixel'], first)
        a0 = math.degrees(math.atan2(-(first[1] - 400), first[0] - 500))
        a1 = math.degrees(math.atan2(-(last[1] - 400), last[0] - 500))
        self.assertAlmostEqual(a0, manipulator.ARC_STARTS[0], delta=1)
        self.assertAlmostEqual(a1 - a0, manipulator.ARC_SWEEP, delta=1)  # counter-clockwise seen from +Z
        for x, y in row['drag_path']:
            self.assertAlmostEqual(math.hypot(x - 500, y - 400), 20.0, delta=.8)  # press point in whole pixels
        self.assertFalse(row['edge_on'])

    def test_an_edge_on_disc_is_flagged(self):
        row = manipulator.angle_handle_geometry((0, 0, 0), (1, 0, 0), (0, 0, 1), 2.0, project)
        self.assertTrue(row['edge_on'])


class Rows(unittest.TestCase):
    def setUp(self):
        self.coin = _coin()
        if self.coin is None:
            self.skipTest('pivy is not available')

    def transform(self, origin, local, direction, scale):
        c = self.coin
        node = c.SoTransform()
        node.translation = origin
        node.scaleFactor = (scale, scale, scale)
        node.rotation = c.SbRotation(c.SbVec3f(*local), c.SbVec3f(*direction))
        return node

    def triad(self):
        handle = manipulator.MoveTriadHandle.__new__(manipulator.MoveTriadHandle)
        handle.coin = self.coin
        handle.root = self.coin.SoSeparator()
        handle.fields = {name: (_Spin(3.0), _Units('mm')) for name in manipulator.MoveTriadHandle._NAMES}
        handle.fields['rotation'] = (_Spin(0.0), _Units('deg'))
        handle.axis_widget = object()
        handle._frame_pose = None
        handle.parent_rotation = types.SimpleNamespace(multVec=lambda v: v)
        handle.position = _Vector(1, 2, 0)
        handle.scale = 1.0
        handle.groups, handle.transforms, handle._signals = [], [], []
        handle.pick_styles, handle.draggers, handle.dragger_axes = {}, {}, {}
        handle.rotation_draggers, handle.rotation_pick_styles = set(), []
        handle.pill = None
        handle.closed = handle.moving = False
        handle.active_name = None
        handle._bind = lambda dragger: None
        handle.sync = lambda *_: None
        handle._add_axis_label = lambda *args, **kw: None
        handle._configure_rotation_dragger = lambda *args: None
        handle._color_dragger = lambda *args: None
        handle._build()
        return handle

    def test_move_triad_lists_three_arrows_and_three_rings(self):
        rows = manipulator.describe_handles(self.triad(), project)
        self.assertEqual([r['id'] for r in rows], ['position_x', 'position_y', 'position_z',
                                                   'rotation_X', 'rotation_Y', 'rotation_Z'])
        by_id = {r['id']: r for r in rows}
        x = by_id['position_x']
        self.assertEqual((x['option'], x['role'], x['value'], x['unit']), ('position_x', 'linear', 3.0, 'mm'))
        self.assertEqual(x['pixel'], [522.0, 380.0])  # (1, 2) + 1.15 mm along X
        self.assertEqual(x['increase'], [1.0, 0.0])
        self.assertEqual(by_id['position_y']['increase'], [0.0, -1.0])
        self.assertTrue(by_id['position_z']['edge_on'])  # Z points at this top view
        ring = by_id['rotation_Z']
        self.assertEqual((ring['option'], ring['role'], ring['axis']), ('rotation', 'angle', 'Z'))
        self.assertFalse(ring['edge_on'])
        radius = manipulator._ROTATION_RING_RADIUS * 10
        self.assertAlmostEqual(math.hypot(ring['pixel'][0] - 510, ring['pixel'][1] - 380), radius, delta=.8)
        self.assertTrue(by_id['rotation_X']['edge_on'])

    def test_the_row_names_the_box_its_value_is_typed_into(self):
        # BUG-3684 / BUG-3914: Move Body's value box is the floating pill, which a view capture does not hold
        triad = self.triad()
        triad.pill = types.SimpleNamespace(_field_name=lambda: 'position_y',
                                           widget=types.SimpleNamespace(isVisible=lambda: True))
        self.assertEqual({r['id']: r['value_box'] for r in manipulator.describe_handles(triad, project)
                          if r['value_box']}, {'position_y': 'FoamCADFloatingPillValue'})

    def test_each_triad_row_is_pick_tested_against_its_own_dragger(self):
        triad = self.triad()
        asked = {}

        def takes(node, pixel):
            asked.setdefault(triad.draggers[node] + ('/turn' if node in triad.rotation_draggers else ''), pixel)
            return True

        rows = manipulator.describe_handles(triad, project, takes)
        self.assertEqual(sorted(asked), ['position_x', 'position_y', 'position_z', 'rotation/turn'])
        self.assertTrue(all(r['grabbable'] is True for r in rows))
        self.assertNotIn('_node', rows[0])

    def parameter(self, kind, name='distance', mirror=False, share=1.0, letter='A'):
        c = self.coin
        handle = manipulator.ParameterHandle.__new__(manipulator.ParameterHandle)
        handle.coin = c
        handle.name = name
        handle.fields = {name: types.SimpleNamespace(name=name, label=name.title(), kind=kind)}
        handle.dock = types.SimpleNamespace(_foamcad_fields={name: (_Spin(5.0), _Units('deg' if kind == 'angle'
                                                                                      else 'mm'))})
        local = (0, 0, 1) if kind == 'angle' else (1, 0, 0)
        handle.axis_transform = self.transform((0, 0, 0), local, (0, 0, 1) if kind == 'angle' else (1, 0, 0), 2.0)
        handle.dragger = c.SoRotateDiscDragger() if kind == 'angle' else c.SoTranslate1Dragger()
        handle.closed = handle.moving = False
        handle.mirror, handle.share, handle.letter = mirror, share, letter
        handle.companions = ()
        handle.layer = types.SimpleNamespace(entries={name + ('_other' if mirror else ''): object()})
        return handle

    def test_parameter_handle_and_its_far_side(self):
        main = self.parameter('length', share=.5)
        other = self.parameter('length', mirror=True, share=.5, letter='B')
        other.axis_transform = self.transform((0, 0, 0), (1, 0, 0), (-1, 0, 0), 2.0)
        main.companions = (other,)
        rows = manipulator.describe_handles(main, project)
        self.assertEqual([r['id'] for r in rows], ['distance', 'distance_other'])
        near, far = rows
        self.assertEqual((near['option'], near['role'], near['letter'], near['canvas_label']),
                         ('distance', 'linear', 'A', 'FoamCADCanvasLabel_distance'))
        self.assertEqual(near['increase'], [1.0, 0.0])
        self.assertEqual(far['increase'], [-1.0, 0.0])
        self.assertEqual(near['pixels_per_mm'], 5.0)
        seen = []
        manipulator.describe_handles(main, project, lambda node, pixel: seen.append(node) or True)
        self.assertEqual(seen, [main.dragger, other.dragger])

    def test_angle_parameter_handle(self):
        row = manipulator.describe_handles(self.parameter('angle', name='angle'), project)[0]
        self.assertEqual((row['role'], row['unit']), ('angle', 'deg'))
        self.assertAlmostEqual(math.hypot(row['pixel'][0] - 500, row['pixel'][1] - 400),
                               manipulator.DISC_GRAB * 2.0 * 10, delta=.8)
        self.assertNotIn('pixels_per_mm', row)

    def test_closed_or_missing_handles_list_nothing(self):
        self.assertEqual(manipulator.describe_handles(None, project), [])
        handle = self.parameter('length')
        handle.closed = True
        self.assertEqual(manipulator.describe_handles(handle, project), [])

    def test_move_handle_reports_its_active_handle(self):
        move = manipulator.MoveHandle.__new__(manipulator.MoveHandle)
        move.__dict__['active'] = self.parameter('length')
        self.assertEqual([r['id'] for r in manipulator.describe_handles(move, project)], ['distance'])


class Schema(unittest.TestCase):
    def test_ui_state_and_probe_document_the_handles(self):
        rows = {row[0]: row[1] for row in input_tools.TOOLS}
        for word in ('handles', 'drag_path', 'grabbable', 'FoamCADHandleChooser', 'pixel'):
            self.assertIn(word, rows['ui_state'])
        self.assertIn('view.handle', rows['input_probe'])


if __name__ == '__main__':
    unittest.main()
