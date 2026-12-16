"""Real Coin handle callbacks and Qt controls, with no desktop application control."""
import sys
import unittest
import types
from pathlib import Path
from unittest.mock import patch
from pivy import coin
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
with fixture._STUBS:  # BUG-2453: the fixture's stand-ins only while these import and while the cases run
    from Gui import manipulator, options_host
    from Gui.options_host import OptionField, show_options, _dispose_existing
setUpModule, tearDownModule = fixture.start, fixture.stop


class HandleTests(unittest.TestCase):
    def setUp(self):
        class Vector:
            def __init__(self, x=0, y=0, z=0):
                if isinstance(x, Vector):  # FoamApp.Vector(other) copies
                    x, y, z = x.x, x.y, x.z
                self.x, self.y, self.z = x, y, z
                self.Length = (x*x+y*y+z*z)**.5
            def normalize(self):
                self.x, self.y, self.z = self.x/self.Length, self.y/self.Length, self.z/self.Length
            def __add__(self, other):
                return Vector(self.x+other.x, self.y+other.y, self.z+other.z)
            def __mul__(self, k):
                return Vector(self.x*k, self.y*k, self.z*k)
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
        self.applied = []
        self.previews = []

    def tearDown(self):
        _dispose_existing()
        # setUp showed the shared fixture window; left visible, it stays the active window (the BUG-1495
        # focus hand-back activates the main window) and later GUI tests lose their key focus to it.
        fixture.window.hide()
        fixture.app.processEvents()

    def form(self, fields=None):
        fields = fields or (OptionField('distance', 'Distance', default=5),)
        self.dock = show_options('Pull', 'Pull', fields,
                                 lambda values: self.applied.append(values),
                                 preview=lambda values: self.previews.append(values))
        self.assertIsNotNone(getattr(self.dock, '_foamcad_handle', None))
        return self.dock._foamcad_handle

    def test_drag_changes_field_without_committing(self):
        handle = self.form()
        handle.start(handle, handle.dragger)
        handle.dragger.translation = (2, 0, 0)
        handle.motion(handle, handle.dragger)
        self.assertAlmostEqual(self.dock._foamcad_fields['distance'][0].value(), 14)
        handle.finish(handle, handle.dragger)
        self.assertEqual(self.applied, [])

    def test_typed_value_is_next_drag_baseline(self):
        handle = self.form()
        widget = self.dock._foamcad_fields['distance'][0]
        widget.setValue(20)
        handle.start(handle, handle.dragger)
        handle.dragger.translation = (1, 0, 0)
        handle.finish(handle, handle.dragger)
        self.assertAlmostEqual(widget.value(), 24.5)

    def test_units_convert_model_distance(self):
        handle = self.form()
        widget, units = self.dock._foamcad_fields['distance']
        units.setCurrentText('cm')
        handle.start(handle, handle.dragger)
        handle.dragger.translation = (2, 0, 0)
        handle.finish(handle, handle.dragger)
        # D8 (UX-9): picking cm converts the shown 5 mm to 0.5 cm (it used to keep the bare 5),
        # then the 9 mm drag adds 0.9 cm.
        self.assertAlmostEqual(widget.value(), 1.4)

    def test_cancel_removes_handle_and_never_applies(self):
        self.form()
        self.assertEqual(self.root.getNumChildren(), 1)
        self.dock._foamcad_close()
        self.assertEqual(self.root.getNumChildren(), 0)
        self.assertEqual(self.applied, [])

    def test_replace_form_disposes_previous_handle(self):
        first = self.form()
        second = self.form()
        self.assertTrue(first.closed)
        self.assertEqual(self.root.getNumChildren(), 1)
        self.assertFalse(second.closed)

    def test_angle_uses_degrees_not_distance(self):
        handle = self.form((OptionField('angle', 'Angle', 'angle', 10),))
        handle.start(handle, handle.dragger)
        handle.dragger.rotation.setValue(coin.SbRotation(coin.SbVec3f(0,0,1), 0.5))
        with patch.object(manipulator, 'drag_increment', return_value=0.0):  # A1-07's 1 deg step judged apart
            handle.finish(handle, handle.dragger)
        self.assertAlmostEqual(self.dock._foamcad_fields['angle'][0].value(), 38.6479, places=3)

    def test_move_builds_three_colored_rotation_rings_on_exact_controls(self):
        fields = (
            OptionField('position_x', 'Position X'),
            OptionField('position_y', 'Position Y'),
            OptionField('position_z', 'Position Z'),
            OptionField('rotation', 'Rotate by', 'angle', 10),
            OptionField('axis', 'About axis', 'choice', 'Z', ('X', 'Y', 'Z')),
        )
        self.dock = show_options(
            'Move', 'Move Body', fields,
            lambda values: self.applied.append(values),
            preview=lambda values: self.previews.append(values),
        )
        handle = self.dock._foamcad_handle
        self.assertIsInstance(handle, manipulator.MoveTriadHandle)
        self.assertEqual(len(handle.draggers), 6)
        self.assertEqual(len(handle.rotation_draggers), 3)

        ring = next(d for d in handle.rotation_draggers if handle.dragger_axes[d] == 'X')
        handle.start(handle, ring)
        ring.rotation.setValue(coin.SbRotation(coin.SbVec3f(0, 0, 1), 0.5))
        # pin the stepping inputs: in a full suite run an earlier module's Qt/FoamApp state leaks in
        with patch.object(manipulator, 'drag_increment', return_value=1.0), \
                patch.object(manipulator, '_ctrl_held', return_value=False):
            handle.finish(handle, ring)

        self.assertEqual(self.dock._foamcad_fields['axis'][0].currentText(), 'X')
        # 10 + 28.6479 deg, stepped to the 1 deg drag increment like every other handle (BUG-3558)
        self.assertAlmostEqual(self.dock._foamcad_fields['rotation'][0].value(), 39.0, places=3)
        self.assertEqual(self.applied, [])

    def test_hidden_field_not_offered_for_dragging(self):
        handle = self.form((OptionField('distance', 'Distance'), OptionField('height', 'Height')))
        self.dock._foamcad_show_field('distance', False)
        self.assertEqual(handle.chooser.currentData(), 'height')

    def test_hiding_a_field_takes_its_error_away(self):
        """BUG-3503: Revolve End passing through Up To Face marked the Up to box; once End moved on and the box
        was hidden, its note still refused Done ("Not applied. Up to: ...")."""
        QtWidgets = fixture.QtWidgets
        self.form((OptionField('distance', 'Distance'), OptionField('up_to', 'Up to', 'text', '')))
        self.dock._foamcad_mark_field_error('up_to', 'pick the face', focus=False)
        self.assertIsNotNone(self.dock.findChild(QtWidgets.QLabel, 'FoamCADFieldError_up_to'))
        self.dock._foamcad_show_field('up_to', False)
        fixture.app.processEvents()
        self.assertIsNone(self.dock.findChild(QtWidgets.QLabel, 'FoamCADFieldError_up_to'))
        self.dock._foamcad_apply()
        self.assertEqual(len(self.applied), 1, "Done is no longer refused by the hidden field's note")

    def test_saved_dimension_drag_waits_for_facade_commit(self):
        from Gui.dimension_edit import open_dimension
        from Gui import commands
        gui = fixture.sys.modules['FoamGui']
        gui.Selection.clearSelection = lambda: None
        gui.Selection.addSelection = lambda *_: None
        obj = types.SimpleNamespace(Name='PullResult', Label='Pull result', Distance=5,
                                    getTypeIdOfProperty=lambda _: 'App::PropertyDistance')
        with patch.object(commands, 'invoke') as invoke:
            dock = open_dimension(obj)
            handle = dock._foamcad_handle
            handle.start(handle, handle.dragger)
            handle.dragger.translation = (1, 0, 0)
            handle.finish(handle, handle.dragger)
            self.assertEqual(obj.Distance, 5)
            invoke.assert_not_called()
            dock._foamcad_apply()
            self.assertEqual(invoke.call_args.args, ('CAD.FEATURE.SET',))
            self.assertEqual(invoke.call_args.kwargs['property'], 'Distance')
            self.assertAlmostEqual(invoke.call_args.kwargs['value'].value, 9.5)

    def test_changed_source_refuses_stale_apply(self):
        version = [1]
        obj = types.SimpleNamespace(Name='Body', Shape=types.SimpleNamespace(hashCode=lambda: version[0]),
                                    getGlobalPlacement=lambda: 'identity')
        doc = types.SimpleNamespace(Name='StaleDocument', Objects=[obj])  # an open document (BUG-2456)
        # Patch the FoamCAD options_host bound at import, not whatever stub
        # sys.modules holds now: a test module that later replaced the stub made
        # this patch miss the staleness check (BUG-132).
        with patch.object(options_host.FoamApp, 'ActiveDocument', doc):
            self.form()
            version[0] = 2
            self.dock._foamcad_apply()
            self.assertEqual(self.applied, [])
            self.assertIn('model changed', self.dock._foamcad_status.text())
            # BUG-4705: Done is answered. This form has no command to open again on the changed model, so it
            # closes (and says so) instead of staying open with a Done that does nothing.
            fixture.app.processEvents()
            self.assertEqual(self.applied, [])
            self.assertIsNot(options_host._find(), self.dock)


if __name__ == '__main__':
    unittest.main()
