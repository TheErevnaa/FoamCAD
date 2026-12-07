# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3235 (BUG-3228 root cause, every edit mode): the viewer's event callback sits near the front of the scene
root and hands every event to an active edit mode first. Move's triad (translation arrows and rotation rings) was
appended after it, so an edit mode saw, and could take, a press meant for an arrow. Its groups now go first in
the scene, as a parameter handle's does (BUG-3228)."""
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
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Signal:
    def connect(self, _fn):
        pass


class _Spin:
    valueChanged = _Signal()

    def value(self):
        return 0.0


def _coin():
    try:
        from pivy import coin
    except ImportError:
        return None
    coin.SoDB.init()
    coin.SoInteraction.init()
    return coin


class TriadFirstInScene(unittest.TestCase):
    def setUp(self):
        self.coin = _coin()
        if self.coin is None:
            self.skipTest('pivy is not available')

    def triad(self, root):
        """A MoveTriadHandle on *root* with its three arrows (no FoamCAD GUI needed)."""
        handle = manipulator.MoveTriadHandle.__new__(manipulator.MoveTriadHandle)
        handle.coin = self.coin
        handle.root = root
        handle.fields = {name: (_Spin(), None) for name in manipulator.MoveTriadHandle._NAMES}
        handle._frame_pose = None
        handle.parent_rotation = types.SimpleNamespace(multVec=lambda v: v)
        handle.position = _Vector()
        handle.scale = 1.0
        handle.groups, handle.transforms, handle._signals = [], [], []
        handle.pick_styles, handle.draggers, handle.dragger_axes = {}, {}, {}
        handle.axis_widget = None
        handle.pill = None
        handle._bind = lambda dragger: None
        handle.sync = lambda *_: None
        handle._add_axis_label = lambda *args, **kw: None
        handle._build()
        return handle

    def scene(self):
        """Like the viewer: the camera in the super scene graph above the scene root (`getSceneGraph()`), whose
        first child is the event callback an edit mode listens on."""
        c = self.coin
        top = c.SoSeparator()
        camera = c.SoOrthographicCamera()
        camera.position = (0, 0, 10)
        camera.height = 10
        camera.farDistance = 40
        top.addChild(camera)
        root = c.SoSeparator()
        top.addChild(root)
        self.top = top
        presses = []
        callback = c.SoEventCallback()

        def edit_mode(_data, node):
            event = node.getEvent()
            if event.getButton() == c.SoMouseButtonEvent.BUTTON1 and event.getState() == c.SoButtonEvent.DOWN:
                presses.append(True)
                node.setHandled()  # the Sketcher starting a box selection

        callback.addEventCallback(c.SoMouseButtonEvent.getClassTypeId(), edit_mode)
        root.addChild(callback)
        return root, callback, presses

    def test_every_triad_group_comes_before_the_event_callback(self):
        root, callback, _presses = self.scene()
        handle = self.triad(root)
        where = root.findChild(callback)
        self.assertEqual(len(handle.groups), 3)
        for group in handle.groups:
            self.assertLess(root.findChild(group), where)

    def test_a_press_on_an_arrow_is_the_arrow_s_not_the_edit_mode_s(self):
        c = self.coin
        root, _callback, presses = self.scene()
        handle = self.triad(root)
        started = []
        for dragger in handle.draggers:
            dragger.addStartCallback(lambda *_: started.append(True))
        region = c.SbViewportRegion(400, 400)
        event = c.SoMouseButtonEvent()
        event.setButton(c.SoMouseButtonEvent.BUTTON1)
        event.setState(c.SoButtonEvent.DOWN)
        event.setPosition(c.SbVec2s(240, 200))  # on the X arrow, right of the triad's origin
        action = c.SoHandleEventAction(region)
        action.setEvent(event)
        action.apply(self.top)
        self.assertTrue(started, "no arrow took the press")
        self.assertEqual(presses, [], "the edit mode saw the press meant for the arrow")


if __name__ == '__main__':
    unittest.main()
