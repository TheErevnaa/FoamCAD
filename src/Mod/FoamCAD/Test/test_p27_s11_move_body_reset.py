# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4210 (PLAN-027 audit-8 W1d-2): Move Body's Reset put Position and the anchor offsets back to the values read
before the pivot was applied (the body's origin, or where it stood before an earlier commit of the open tool), so
they no longer named where the pivot is and the next typed value moved the body by that difference as well. The
Options form now calls the command's ``_foamcad_after_reset`` after a Reset; Move Body re-applies its pivot there.
Fake widgets stand in for Qt.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
for _name in ("FoamApp", "FoamGui"):
    _STUBS.stubs.setdefault(_name, sys.modules.get(_name) or types.ModuleType(_name))
_STUBS.stubs["FoamApp"].ActiveDocument = None

with _STUBS:
    from Gui import commands_direct  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)


class FakeSpin:
    def __init__(self, value=0.0):
        self.v, self.blocked = value, False

    def value(self):
        return self.v

    def setValue(self, value):  # noqa: N802 - Qt API
        self.v = value

    def blockSignals(self, on):  # noqa: N802 - Qt API
        self.blocked = on


class FakeChoice:
    def __init__(self, text):
        self.text = text
        self.currentIndexChanged = _Signal()

    def currentText(self):  # noqa: N802 - Qt API
        return self.text


class FakeCheck:
    def __init__(self):
        self.toggled = _Signal()


class FakeCount(FakeSpin):
    def setEnabled(self, on):  # noqa: N802 - Qt API
        self.enabled = on


class MoveBodyResetTests(unittest.TestCase):
    def test_reset_reapplies_the_pivot(self):
        point = types.SimpleNamespace(x=5.0, y=6.0, z=7.0)
        fields = {'anchor_' + k: (FakeSpin(), None) for k in 'xyz'}
        fields.update(pivot=(FakeChoice('Centre'), None), count=(FakeCount(1), None), copy=(FakeCheck(), None))
        dock = types.SimpleNamespace(_foamcad_fields=fields)
        synced = []
        with mock.patch.object(commands_direct, 'bind_frame', return_value=lambda: synced.append(True)):
            commands_direct._bind_pivot(dock, object(), {'Centre': point})
        self.assertEqual(len(synced), 1)
        for key in 'xyz':  # what the form's Reset does: the anchors back to their opening 0
            fields['anchor_' + key][0].setValue(0.0)
        dock._foamcad_after_reset()
        self.assertEqual([fields['anchor_' + k][0].value() for k in 'xyz'], [5.0, 6.0, 7.0])
        self.assertEqual(len(synced), 2)  # Position follows the pivot again


if __name__ == '__main__':
    unittest.main()
