# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2608: Surface Thicken's Second Offset handle could not be grabbed after the First Offset drag.

The plate lies between the camera and the handle that points away from it. A1-06 hides a body under the preview
with an INVISIBLE draw style but leaves it pickable, so Coin's ray pick met the plate first and the press never
reached the dragger: the drag read 1.000 -> 1.000, and the check's retry presses clicked the plate, which
changed the selection, so the preview stopped following. A handle is drawn over the model (SoAnnotation); it is
now picked over it too (SoPickStyle SHAPE_ON_TOP in every ParameterHandle and its companions).

PLAN-021 2B.5: a drag release applies only a tool that applies on leaving. ``leave`` already kept a Done-only
tool's value ('keep'); ``apply_on_release`` now returns without queueing ``leave`` for one, which covers every
non-auto tool with handles (all of them reach it through the options dock's ``_foamcad_auto_apply``).
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import manipulator, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_GUI = Path(__file__).resolve().parents[1] / 'Gui'


class _Timer:
    queued = []

    @classmethod
    def singleShot(cls, _ms, fn):
        cls.queued.append(fn)


class ReleaseGateTests(unittest.TestCase):
    def setUp(self):
        _Timer.queued = []
        patcher = mock.patch.object(options_host, '_qt', lambda: (types.SimpleNamespace(QTimer=_Timer),))
        patcher.start()
        self.addCleanup(patcher.stop)

    def release(self, auto):
        reasons = []
        dock = types.SimpleNamespace(_foamcad_leave=reasons.append, _foamcad_auto_apply=auto)
        manipulator.apply_on_release(dock)
        for fn in _Timer.queued:
            fn()
        return reasons

    def test_a_done_only_tool_is_not_left_on_release(self):
        self.assertEqual(self.release(False), [])

    def test_an_auto_apply_tool_is_left_on_release(self):
        self.assertEqual(self.release(True), ['drag_release'])

    def test_thicken_is_a_done_only_tool(self):
        self.assertFalse(options_host.auto_apply_for('SurfaceThicken', 'Thicken'))
        self.assertTrue(options_host.auto_apply_for('Pull', 'Pull'))
        self.assertEqual(options_host.leave_action('drag_release', auto_apply=False, pending=True), 'keep')

    def test_the_options_dock_says_whether_it_applies_on_leaving(self):
        host = (_GUI / 'options_host.py').read_text(encoding='utf-8')
        self.assertIn('dock._foamcad_auto_apply = auto', host)


class HandlePickTests(unittest.TestCase):
    def test_every_parameter_handle_is_picked_on_top(self):
        source = (_GUI / 'manipulator.py').read_text(encoding='utf-8')
        rebuild = source[source.index('    def rebuild(self, *_):'):source.index('    def _pull_direction(self):')]
        on_top = rebuild.index('axis_group.addChild(self.pick_style)')  # W7-X35: kept to follow the camera
        self.assertIn('self.pick_style = on_top_pick_style(c)', rebuild)
        self.assertLess(rebuild.index('axis_group = c.SoAnnotation()'), on_top)
        self.assertLess(on_top, rebuild.index('axis_group.addChild(self.dragger)'))

    def test_a_dragger_behind_a_body_takes_the_press(self):
        try:
            from pivy import coin
        except ImportError:
            self.skipTest('pivy is not available')
        coin.SoDB.init()
        coin.SoInteraction.init()

        def press(on_top):
            root = coin.SoSeparator()
            camera = coin.SoOrthographicCamera()
            camera.position = (0, 0, 10)
            camera.height = 10
            camera.farDistance = 40
            root.addChild(camera)
            plate = coin.SoCube()
            plate.width = plate.height = 8
            plate.depth = 0.5
            root.addChild(plate)
            handle = coin.SoAnnotation()
            if on_top:
                handle.addChild(manipulator.on_top_pick_style(coin))
            move = coin.SoTranslation()
            move.translation = (0, 0, -3)  # behind the plate, seen from the camera
            handle.addChild(move)
            dragger = coin.SoTranslate1Dragger()
            handle.addChild(dragger)
            root.addChild(handle)
            started = []
            dragger.addStartCallback(lambda *_: started.append(True))
            region = coin.SbViewportRegion(400, 400)
            event = coin.SoMouseButtonEvent()
            event.setButton(coin.SoMouseButtonEvent.BUTTON1)
            event.setState(coin.SoButtonEvent.DOWN)
            event.setPosition(coin.SbVec2s(200, 200))
            action = coin.SoHandleEventAction(region)
            action.setEvent(event)
            action.apply(root)
            return bool(started)

        self.assertFalse(press(False))  # the old graph: the plate took the press (BUG-2608)
        self.assertTrue(press(True))


if __name__ == '__main__':
    unittest.main()


class HandleFirstInSceneTests(unittest.TestCase):
    """BUG-3228: a parameter handle goes first in the viewer's scene graph, before the viewer's event callback
    (which hands every event to an edit mode first): the Sketcher took the arrow press for the start of a box
    selection, which the next click on empty canvas finished, or it took the drag's release."""

    def test_the_parameter_handle_is_inserted_at_the_front_of_the_scene(self):
        source = (_GUI / 'manipulator.py').read_text(encoding='utf-8')
        self.assertIn('self.root.insertChild(self.group, 0)', source)
        start = source.index('self.dragger = c.SoRotateDiscDragger() if field.kind')
        self.assertNotIn('self.root.addChild(self.group)', source[start:start + 400])


class EndOnHandlePickTests(unittest.TestCase):
    """W7-X35 (BUG-3044, underlay_gui_check): a linear handle seen end-on is a dot over the point the tool works
    at; Edit Underlay's Offset arrow sat on the picture's centre in the top view and took the second scale pick's
    press, so only one of the two picks was recorded. It is unpickable while end-on, pickable again once the
    camera turns; a ring (angle) faces the camera then and stays pickable."""

    def handle(self, kind, end_on):
        handle = object.__new__(manipulator.ParameterHandle)
        handle.coin = types.SimpleNamespace(
            SoPickStyle=types.SimpleNamespace(UNPICKABLE='unpickable', SHAPE_ON_TOP='on_top'))
        handle.closed = False
        handle.name = 'offset'
        handle.fields = {'offset': types.SimpleNamespace(kind=kind)}
        handle.pick_style = types.SimpleNamespace(style='on_top')
        handle.end_on = lambda: end_on[0]
        return handle

    def test_an_end_on_linear_handle_does_not_take_the_press(self):
        view = [True]
        handle = self.handle('length', view)
        handle.sync_pickable()
        self.assertEqual(handle.pick_style.style, 'unpickable')
        view[0] = False  # the camera turned: the arrow has length on screen again
        handle.sync_pickable()
        self.assertEqual(handle.pick_style.style, 'on_top')

    def test_a_ring_seen_face_on_stays_pickable(self):
        handle = self.handle('angle', [True])
        handle.sync_pickable()
        self.assertEqual(handle.pick_style.style, 'on_top')

    def test_the_pick_style_follows_the_build_and_the_camera(self):
        source = (_GUI / 'manipulator.py').read_text(encoding='utf-8')
        self.assertIn('self.root.insertChild(self.group, 0)\n        self.sync_pickable()', source)
        moved = source[source.index('    def camera_moved(self):'):source.index('    def bind(self):')]
        self.assertIn('handle.sync_pickable()', moved)


class DatumHingeFromReferencesTests(unittest.TestCase):
    """W7-X35 (BUG-3044, datum_tool_gui_check 3): Datum's angle ring turns about the edge among its picks. Since
    A2-02 the picks are in the References field and Attach to only reads "Picked references", so the ring found
    no hinge and sat on the face's centre, turning about the face normal."""

    def handle(self, references):
        class Box:
            def __init__(self, text):
                self.value = text

            def currentText(self):
                return self.value

            def text(self):
                return self.value

        handle = object.__new__(manipulator.ParameterHandle)
        handle.name = 'angle'
        handle._datum_frame = ('frame',)
        handle.dock = types.SimpleNamespace(_foamcad_tool_id='Datum', _foamcad_fields={
            'mode': (Box('Angle'), None), 'reference': (Box('Picked references'), None),
            'references': (Box(references), None)})
        return handle

    def hinge(self, references):
        seen = []

        def resolve(_doc, text, _datum, _frame):
            seen.append(text)
            return ((0.0, 0.0, 10.0), (1.0, 0.0, 0.0)) if text == 'Box.Edge9' else None

        field = types.SimpleNamespace(kind='angle')
        with mock.patch.object(manipulator, 'resolve_hinge', resolve):
            return self.handle(references)._hinge_axis(field), seen

    def test_the_ring_turns_about_the_picked_edge(self):
        found, seen = self.hinge('Box.Face6, Box.Edge9')
        self.assertEqual(found, ((0.0, 0.0, 10.0), (1.0, 0.0, 0.0)))
        self.assertEqual(seen, ['Box.Face6', 'Box.Edge9'])

    def test_no_line_among_the_picks_is_no_hinge(self):
        found, seen = self.hinge('Box.Face6')
        self.assertIsNone(found)
        self.assertNotIn('Picked references', seen)
