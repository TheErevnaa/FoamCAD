# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deterministic stale-model signatures for Options forms."""

import types
import unittest
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui.options_host import model_stamp
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _VolatileShape:
    def __init__(self, brep):
        self.brep = brep
        self.counter = 0

    def hashCode(self):
        self.counter += 1
        return self.counter

    def exportBrepToString(self):
        return self.brep


class _Placement:
    def __init__(self, x=0.0):
        self.Base = types.SimpleNamespace(x=x, y=0.0, z=0.0)
        self.Rotation = types.SimpleNamespace(Q=(0.0, 0.0, 0.0, 1.0))


class _Object:
    def __init__(self, name, shape=None, placement=None, type_id='Part::Feature'):
        self.Name = name
        self.TypeId = type_id
        if shape is not None:
            self.Shape = shape
        self.placement = placement or _Placement()

    def getGlobalPlacement(self):
        return self.placement


class ModelStampTests(unittest.TestCase):
    def test_volatile_native_hash_does_not_change_semantic_stamp(self):
        shape = _VolatileShape('same evaluated geometry')
        document = types.SimpleNamespace(Objects=[_Object('X_Axis', shape, type_id='App::Line')])
        self.assertEqual(model_stamp(document), model_stamp(document))

    def test_geometry_and_placement_edits_change_stamp(self):
        shape = _VolatileShape('before')
        obj = _Object('Body', shape)
        document = types.SimpleNamespace(Objects=[obj])
        baseline = model_stamp(document)
        shape.brep = 'after'
        self.assertNotEqual(model_stamp(document), baseline)
        baseline = model_stamp(document)
        obj.placement = _Placement(5.0)
        self.assertNotEqual(model_stamp(document), baseline)

    def test_shape_less_object_addition_changes_stamp(self):
        document = types.SimpleNamespace(Objects=[_Object('Assembly', type_id='Assembly::AssemblyObject')])
        baseline = model_stamp(document)
        document.Objects.append(_Object('Joints', type_id='Assembly::JointGroup'))
        self.assertNotEqual(model_stamp(document), baseline)


if __name__ == '__main__':
    unittest.main()
