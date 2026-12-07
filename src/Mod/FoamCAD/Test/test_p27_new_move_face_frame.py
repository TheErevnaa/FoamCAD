# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane NEW: BUG-3987, Move Face with Target = Body keeps Position on the anchor in the chosen frame.

Probed headless (DIRECT.MOVE.BODY with the params each form sends): Frame = Reference and Done moved a box at
(5,6,7) to (94,5,7) from Move Face, while Move Body's resynced Position kept it. Both forms now share
`commands_direct.bind_frame`. GUI replay for the lead: R-NEW-1 in Plan/artifacts/plan-027-20261124/NEW/FIXES.md.
"""
import inspect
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
    from Gui import commands, commands_direct  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

from foamcad.cad import reference_frames  # noqa: E402


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self):
        for slot in self.slots:
            slot()


class _Spin:
    def __init__(self, value):
        self._value, self.editingFinished = value, _Signal()

    def value(self):
        return self._value

    def setValue(self, value):
        self._value = value


class _Combo:
    def __init__(self, text):
        self.text, self.currentIndexChanged = text, _Signal()

    def currentText(self):
        return self.text

    def choose(self, text):
        self.text = text
        self.currentIndexChanged.emit()


class TestMoveFaceBodyFrame(unittest.TestCase):

    def setUp(self):
        fields = {'frame': _Combo('Local'), 'reference': _Combo('')}
        fields.update({'position_' + k: _Spin(v) for k, v in zip('xyz', (5.0, 6.0, 7.0))})
        fields.update({'anchor_' + k: _Spin(0.0) for k in 'xyz'})
        self.fields = fields
        self.dock = types.SimpleNamespace(_foamcad_fields={k: (w,) for k, w in fields.items()})
        ref = object()
        self.obj = types.SimpleNamespace(Document=types.SimpleNamespace(
            getObject=lambda name: ref if name == 'Ref' else None))

        def frame(obj, name, reference, *types_):
            if name == 'Reference' and reference is None:
                raise ValueError('Reference frame requires a different existing object')
            return {'Local': (0, 0, 0), 'World': (0, 0, 0), 'Reference': (-100.0, 0.0, 0.0)}[name]

        def anchor(world, pose, local):  # a pure translation stand-in: world (5,6,7) seen from the frame origin
            return types.SimpleNamespace(x=5.0 + local[0] + pose[0], y=6.0 + local[1] + pose[1],
                                         z=7.0 + local[2] + pose[2])

        self.patches = [mock.patch.object(reference_frames, 'frame_placement', frame),
                        mock.patch.object(reference_frames, 'anchor_in_frame', anchor),
                        mock.patch.object(reference_frames, 'world_placement', lambda obj: None),
                        mock.patch.object(commands_direct.FoamApp, 'Vector', lambda *a: a, create=True),
                        mock.patch.object(commands_direct.FoamApp, 'Placement', object, create=True),
                        mock.patch.object(commands_direct.FoamApp, 'Rotation', object, create=True)]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])
        commands_direct.bind_frame(self.dock, self.obj)

    def position(self):
        return tuple(self.fields['position_' + k].value() for k in 'xyz')

    def test_a_frame_change_resyncs_position(self):
        self.fields['frame'].choose('Reference')
        self.assertEqual(self.position(), (5.0, 6.0, 7.0), 'no reference yet: Position untouched')
        self.fields['reference'].choose('Ref')
        self.assertEqual(self.position(), (-95.0, 6.0, 7.0))

    def test_an_anchor_edit_resyncs_and_a_tab_through_keeps_a_typed_position(self):
        self.fields['position_x'].setValue(40.0)
        self.fields['anchor_x'].editingFinished.emit()  # Tab through, offset unchanged
        self.assertEqual(self.position(), (40.0, 6.0, 7.0))
        self.fields['anchor_x'].setValue(10.0)
        self.fields['anchor_x'].editingFinished.emit()
        self.assertEqual(self.position(), (15.0, 6.0, 7.0))

    def test_move_face_binds_the_frame_and_move_body_shares_it(self):
        face = inspect.getsource(commands.MoveFace.Activated)
        self.assertIn('bind_frame(dock, moved)', face)  # BUG-4094: the body, or the component when Target is Component
        self.assertIn('bind_frame(dock, obj)', inspect.getsource(commands_direct._bind_pivot))


if __name__ == '__main__':
    unittest.main()
