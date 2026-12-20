"""BUG-2591: a handle reads a direction field's axis (a CompositeField, not a combo) without raising.

Seen live on build 7 (G2 g2_transform_turned_part): ``axis_name = pair[0].currentText()`` in
ParameterHandle.rebuild raised "AttributeError: 'CompositeField' object has no attribute 'currentText'" for the
angle handle of a tool whose ``axis`` is a direction field (+X ... -Z, Picked, Flip).
"""
import ast
import sys
import unittest
import types
from pathlib import Path
from pivy import coin
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
with fixture._STUBS:  # the fixture's stand-ins only while these import and while the cases run
    from Gui import manipulator, options_host
    from Gui.options_host import OptionField, show_options, _dispose_existing
setUpModule, tearDownModule = fixture.start, fixture.stop

_SOURCE = (Path(__file__).resolve().parents[1] / 'Gui' / 'manipulator.py').read_text(encoding='utf-8')


class Vector:
    def __init__(self, x=0, y=0, z=0):
        if isinstance(x, Vector):
            x, y, z = x.x, x.y, x.z
        self.x, self.y, self.z = x, y, z
        self.Length = (x * x + y * y + z * z) ** .5

    def normalize(self):
        self.x, self.y, self.z = self.x / self.Length, self.y / self.Length, self.z / self.Length

    def __add__(self, other):
        return Vector(self.x + other.x, self.y + other.y, self.z + other.z)

    def __mul__(self, k):
        return Vector(self.x * k, self.y * k, self.z * k)


class DirectionAxisHandleTests(unittest.TestCase):
    def setUp(self):
        fixture.sys.modules['FoamApp'].Vector = Vector
        fixture.sys.modules['FoamApp'].Rotation = lambda: types.SimpleNamespace(multVec=lambda v: v)
        self.root = coin.SoSeparator()
        self.camera = coin.SoOrthographicCamera()
        self.camera.height = 100
        gui = fixture.sys.modules['FoamGui']
        gui.Selection = types.SimpleNamespace(getSelectionEx=lambda: [])
        gui.activeDocument = lambda: types.SimpleNamespace(getInEdit=lambda: None,
            activeView=lambda: types.SimpleNamespace(getSceneGraph=lambda: self.root,
                                                     getCameraNode=lambda: self.camera))
        fixture.window.show()

    def tearDown(self):
        _dispose_existing()
        fixture.window.hide()
        fixture.app.processEvents()

    def open(self):
        fields = (OptionField('angle', 'Angle', 'angle', 45.0, minimum=-360.0, maximum=360.0),
                  OptionField('axis', 'Axis', kind='direction', default='+Z'))
        dock = show_options('Transform', 'Transform', fields, lambda values: None, preview=lambda values: None)
        handle = dock._foamcad_handle
        self.assertIsNotNone(handle)
        return dock, handle

    def direction(self, handle):
        return tuple(round(v, 9) for v in (handle.direction.x, handle.direction.y, handle.direction.z))

    def test_angle_handle_builds_about_the_direction_field(self):
        dock, handle = self.open()  # attach builds the angle handle: it raised here
        self.assertEqual(handle.name, 'angle')
        self.assertEqual(self.direction(handle), (0.0, 0.0, 1.0))
        box = dock._foamcad_fields['axis'][0]
        box._foamcad_combo.setCurrentText('+X')
        handle.rebuild()
        self.assertEqual(self.direction(handle), (1.0, 0.0, 0.0))
        box._foamcad_flip.click()  # Flip reverses the axis the ring turns about (M7 OD-2: a click turns it round)
        handle.rebuild()
        self.assertEqual(self.direction(handle), (-1.0, 0.0, 0.0))

    def test_accessor_reads_a_plain_choice_and_a_direction_field(self):
        dock, _handle = self.open()
        box = dock._foamcad_fields['axis'][0]
        self.assertIs(manipulator.choice_box(box), box._foamcad_combo)
        combo = options_host.choice_combo()
        combo.addItems(['X', 'Y', 'Z'])
        self.assertIs(manipulator.choice_box(combo), combo)
        self.assertIsNone(manipulator.direction_vector(combo))
        box._foamcad_combo.setCurrentText('-Y')
        self.assertEqual(manipulator.direction_vector(box), (0.0, -1.0, 0.0))
        options_host._set_direction_pick(box, 'Edge1', (0.0, 0.0, 2.0))  # a picked edge's tangent
        self.assertEqual(manipulator.direction_vector(box), (0.0, 0.0, 1.0))
        box._foamcad_vector = None  # "Picked" with no vector: none, the handle keeps its default
        self.assertIsNone(manipulator.direction_vector(box))


class OptionWidgetReadsTests(unittest.TestCase):
    """Every choice read on an option field goes through choice_box; only unit combos are read directly."""

    def test_no_bare_combo_read_on_a_field_widget(self):
        unit_names = {'units', 'unit'}
        bare = []
        for node in ast.walk(ast.parse(_SOURCE)):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ('currentText', 'setCurrentText', 'findText')):
                continue
            receiver = node.func.value
            if isinstance(receiver, ast.Call) and getattr(receiver.func, 'id', '') == 'choice_box':
                continue
            if isinstance(receiver, ast.Name) and receiver.id in unit_names | {'combo'}:
                continue  # a unit combo, or the combo choice_box/direction_vector unwrapped
            if (isinstance(receiver, ast.Subscript) and isinstance(receiver.slice, ast.Constant)
                    and receiver.slice.value == 1):
                continue  # pair[1]: the unit combo of a value + unit field
            if isinstance(receiver, ast.Attribute) and receiver.attr == 'chooser':
                continue  # the handle's own dimension chooser, not an option field
            bare.append('line %d: %s' % (node.lineno, ast.unparse(node)))
        self.assertEqual(bare, [])


if __name__ == '__main__':
    unittest.main()
