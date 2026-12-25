# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure direction checks for transient GUI parameter handles."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import re
import types
import unittest
from pathlib import Path

from Gui.manipulator import datum_axis_direction, dimensions, field_axis


def OptionField(name, label, kind="length", axis=""):  # noqa: N802 - Gui.options_host.OptionField's shape
    """The OptionField metadata field_axis reads; the real class needs FoamGui."""
    return types.SimpleNamespace(name=name, label=label, kind=kind, axis=axis)


class _Rotation:
    def __init__(self, mapping):
        self.mapping = mapping

    def multVec(self, vector):
        return self.mapping[tuple(vector)]


class TestManipulatorDirections(unittest.TestCase):
    def test_datum_plane_normals_match_create_datum_frames(self):
        self.assertEqual(datum_axis_direction("Z", plane="XY"), (0, 0, 1))
        self.assertEqual(datum_axis_direction("Z", plane="XZ"), (0, -1, 0))
        self.assertEqual(datum_axis_direction("Z", plane="YZ"), (1, 0, 0))

    def test_datum_rotation_axes_are_local_to_plane(self):
        self.assertEqual(datum_axis_direction("Y", plane="XZ"), (0, 0, 1))
        self.assertEqual(datum_axis_direction("X", plane="YZ"), (0, 0, -1))

    def test_selected_support_uses_local_rotation(self):
        rotation = _Rotation({(1, 0, 0): (0, 1, 0), (0, 1, 0): (0, 0, 1), (0, 0, 1): (1, 0, 0)})
        self.assertEqual(datum_axis_direction("X", rotation=rotation), (0, 1, 0))

    def test_selected_face_attachment_basis_wins_over_parent_rotation(self):
        basis = ((0, 1, 0), (0, 0, 1), (1, 0, 0))
        self.assertEqual(datum_axis_direction("X", basis=basis), (0, 1, 0))
        self.assertEqual(datum_axis_direction("Z", basis=basis), (1, 0, 0))

    def test_invalid_axis_and_plane_are_refused(self):
        with self.assertRaises(ValueError):
            datum_axis_direction("Q", plane="XY")
        with self.assertRaises(ValueError):
            datum_axis_direction("X", plane="AB")



class TestFieldAxis(unittest.TestCase):
    """BUG-070: a length field's drag axis comes from its metadata, not a name list."""

    #: The name list field_axis replaced; these must keep their axes.
    LEGACY = {'length': (1, 0, 0), 'width': (0, 1, 0), 'height': (0, 0, 1),
              'position_x': (1, 0, 0), 'position_y': (0, 1, 0), 'position_z': (0, 0, 1),
              'x': (1, 0, 0), 'y': (0, 1, 0), 'z': (0, 0, 1),
              'pad_xmin': (-1, 0, 0), 'pad_xmax': (1, 0, 0),
              'pad_ymin': (0, -1, 0), 'pad_ymax': (0, 1, 0),
              'pad_zmin': (0, 0, -1), 'pad_zmax': (0, 0, 1)}

    def test_existing_names_keep_their_axes(self):
        for name, axis in self.LEGACY.items():
            with self.subTest(name=name):
                self.assertEqual(field_axis(OptionField(name, name.title())), axis)

    def test_other_axis_names_get_their_axis(self):
        for name, label, axis in (('dx', 'Offset X', (1, 0, 0)), ('dy', 'Offset Y', (0, 1, 0)),
                                  ('centre_z', 'Centre Z', (0, 0, 1)), ('base_y', 'Base Y', (0, 1, 0)),
                                  ('seed_x', 'Seed X', (1, 0, 0)), ('feature_z', 'Move Z', (0, 0, 1)),
                                  ('anchor_y', 'Anchor offset Y', (0, 1, 0))):
            with self.subTest(name=name):
                self.assertEqual(field_axis(OptionField(name, label)), axis)

    def test_label_names_the_axis_when_the_name_does_not(self):
        self.assertEqual(field_axis(OptionField('shift', 'Offset X')), (1, 0, 0))
        self.assertEqual(field_axis(OptionField('grow', '-Z padding')), (0, 0, -1))

    def test_explicit_axis_metadata_wins(self):
        self.assertEqual(field_axis(OptionField('dx', 'Offset X', axis='-Y')), (0, -1, 0))
        self.assertEqual(field_axis(OptionField('lift', 'Lift', axis='Z')), (0, 0, 1))

    def test_fields_without_an_axis_use_the_selection(self):
        for name, label in (('distance', 'Distance'), ('offset', 'Offset'), ('thickness', 'Thickness'),
                            ('box', 'Box size'), ('max_deviation', 'Maximum deviation'),
                            ('side', 'Sides / clearance'), ('size', 'Display size')):
            with self.subTest(name=name):
                self.assertIsNone(field_axis(OptionField(name, label)))
        self.assertIsNone(field_axis(OptionField('x', 'X', 'angle')))

    def test_every_tool_length_field_naming_an_axis_drags_along_it(self):
        """Sweep every OptionField literal in Gui/: an X/Y/Z in the name or label is the axis."""
        gui = Path(__file__).resolve().parents[1] / 'Gui'
        seen = 0
        for path in sorted(gui.glob('*.py')):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if not (isinstance(node, ast.Call)
                        and getattr(node.func, 'id', getattr(node.func, 'attr', None)) == 'OptionField'):
                    continue
                args = [getattr(a, 'value', None) for a in node.args]
                kw = {k.arg: getattr(k.value, 'value', None) for k in node.keywords}
                name = args[0] if args else kw.get('name')
                label = args[1] if len(args) > 1 else kw.get('label')
                kind = args[2] if len(args) > 2 else kw.get('kind', 'length')
                if not (isinstance(name, str) and isinstance(label, str)) or kind != 'length':
                    continue
                named = re.search(r'(?:^|_)d?([xyz])(?:min|max)?$', name)                     or re.search(r'(?:^|\s)[+-]?([XYZ])(?:\s|$)', label)
                if not named:
                    continue
                seen += 1
                axis = field_axis(OptionField(name, label))
                with self.subTest(file=path.name, name=name, label=label):
                    self.assertIsNotNone(axis)
                    self.assertEqual(abs(axis['xyz'.index(named.group(1).lower())]), 1)
        self.assertGreater(seen, 20)


class TestWhichFieldsGetAHandle(unittest.TestCase):
    """SM-45: magnitudes get a handle; tolerances never do."""

    @staticmethod
    def field(name, kind, handle_scale=0.0, enabled=True):
        return types.SimpleNamespace(name=name, kind=kind, handle_scale=handle_scale, enabled=enabled)

    def test_lengths_angles_and_scaled_numbers_only(self):
        fields = (self.field("distance", "length"), self.field("angle", "angle"),
                  self.field("first_tension", "number", 0.5), self.field("samples", "number"),
                  self.field("tolerance", "length"), self.field("g1_tolerance", "angle"),
                  self.field("search_tolerance", "length"), self.field("deflection", "length"),
                  self.field("max_deviation", "length"),
                  self.field("depth", "length", enabled=False), self.field("solid", "bool"))
        self.assertEqual([f.name for f in dimensions(fields)], ["distance", "angle", "first_tension"])


class TestCloseGapsHandle(unittest.TestCase):
    """BUG-1023: Close gaps is a draggable length; only true tolerances are typed-only."""

    def test_close_gaps_gets_a_handle_but_tolerance_does_not(self):
        field = TestWhichFieldsGetAHandle.field
        got = dimensions((field("close_gaps", "length"), field("tolerance", "length")))
        self.assertEqual([f.name for f in got], ["close_gaps"])


class TestHandleDragKeepsTheClickPoint(unittest.TestCase):
    """ISSUE-26: the selection put back after a handle drag keeps its pick."""

    def test_whole_object_pick_is_captured_from_the_complete_selection(self):
        import sys
        from unittest import mock

        from Gui.manipulator import _selection_with_picks

        point = types.SimpleNamespace(x=3.0, y=4.0, z=5.0)
        whole = types.SimpleNamespace(DocumentName="D", ObjectName="Body",
                                      SubElementNames=(), PickedPoints=())
        face = types.SimpleNamespace(DocumentName="D", ObjectName="Wing",
                                     SubElementNames=("Face2",), PickedPoints=(point,))
        complete = types.SimpleNamespace(DocumentName="D", ObjectName="Body",
                                         SubElementNames=(), PickedPoints=(point,))
        gui = types.SimpleNamespace(Selection=types.SimpleNamespace(
            getCompleteSelection=lambda: [complete]))
        with patch_modules({"FoamGui": gui}):
            captured = _selection_with_picks([whole, face])
        self.assertEqual(captured, (("D", "Body", (), ((3.0, 4.0, 5.0),)),
                                    ("D", "Wing", ("Face2",), ((3.0, 4.0, 5.0),))))


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, other):
        return _Vec(self.x + other.x, self.y + other.y, self.z + other.z)

    def __mul__(self, k):
        return _Vec(self.x * k, self.y * k, self.z * k)


class _OrthoView:
    """Top view, 1 world unit = 10 px, origin of the screen at the camera minus 40/30 units."""

    def __init__(self):
        self.camera = types.SimpleNamespace(position=types.SimpleNamespace(value=(40.0, 30.0, 100.0)))
        self.camera.position.getValue = lambda: self.camera.position.value
        self.camera.position.setValue = lambda x, y, z: setattr(self.camera.position, "value", (x, y, z))

    def getSize(self):
        return 800, 600

    def getCameraNode(self):
        return self.camera

    def getPointOnScreen(self, x, y, z):
        cx, cy, _ = self.camera.position.value
        return (x - cx) * 10 + 400, (y - cy) * 10 + 300

    def getPointOnFocalPlane(self, px, py):
        cx, cy, _ = self.camera.position.value
        return _Vec((px - 400) / 10.0 + cx, (py - 300) / 10.0 + cy, 0.0)


class TestHandleStaysReachable(unittest.TestCase):
    """BUG-109: a long pull must not carry the grip off the view."""

    def test_reach_shift_is_zero_inside_and_minimal_outside(self):
        from Gui.manipulator import reach_shift
        self.assertEqual(reach_shift([(100, 100), (200, 150)], (800, 600), 20), (0.0, 0.0))
        self.assertEqual(reach_shift([(100, 590), (100, 640)], (800, 600), 20), (0.0, -60.0))
        self.assertEqual(reach_shift([(-30, 100)], (800, 600), 20), (50.0, 0.0))

    def test_reach_shift_centres_the_anchor_when_the_span_cannot_fit(self):
        from Gui.manipulator import reach_shift
        self.assertEqual(reach_shift([(400, 700), (400, -500)], (800, 600), 20), (0.0, -400.0))

    def test_off_screen_handle_pans_back_into_view(self):
        from Gui.manipulator import ARROW_GAP, ParameterHandle
        view = _OrthoView()
        handle = types.SimpleNamespace(
            view=view, direction=_Vec(0, 1, 0), scale=2.0, name="distance", arrow_gap=ARROW_GAP,
            fields={"distance": types.SimpleNamespace(kind="length")})
        point = _Vec(40, 70, 0)  # 400 px above the centre: off a 600 px view
        ParameterHandle._keep_reachable(handle, point)
        margin = 600 * .06
        for k in (0.0, ARROW_GAP - 1.3, ARROW_GAP + 2.2):  # BUG-4631: the anchor and the arrow that starts at it
            _x, y = view.getPointOnScreen(40, 70 + 2.0 * k, 0)
            self.assertGreaterEqual(y, margin - 1e-6)
            self.assertLessEqual(y, 600 - margin + 1e-6)
        before = view.camera.position.value
        ParameterHandle._keep_reachable(handle, point)  # already reachable: no drift
        self.assertEqual(view.camera.position.value, before)


if __name__ == "__main__":
    unittest.main()
