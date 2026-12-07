# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AA, BUG-3883 (owner decision D16, replay R515): Circular Pattern offers an edge picked on an
assembly component as its axis.

The resolved pick names the part's own object in the part's file ("Shaft.Edge1"), which the assembly document does
not have, so `circular_axis_refs` dropped it and the Axis list held only X/Y/Z. The unresolved pick now names it
through the component ("Hinge.Shaft.Edge1"), read with Part.getShape. Stand-ins only (plain CPython; fails on
1cdc81ad5e: no `component_pick_refs`); the facade half is bug3883_component_axis_native_check.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Doc:
    def __init__(self, name):
        self.Name = name
        self.objects = {}

    def add(self, name, type_id, **kw):
        obj = types.SimpleNamespace(Name=name, TypeId=type_id, Document=self, **kw)
        self.objects[name] = obj
        return obj

    def getObject(self, name):  # noqa: N802 - kernel API name
        return self.objects.get(name)


def _model():
    part = _Doc("M9")
    shaft = part.add("Shaft", "Part::Cylinder")
    a1 = _Doc("A1")
    hinge = a1.add("Hinge", "App::Link", LinkedObject=shaft)
    assembly = a1.add("A1_Assembly", "Assembly::AssemblyObject")
    return a1, assembly, hinge


class ComponentPickRefs(unittest.TestCase):
    def test_a_pick_through_a_component_is_named_through_it(self):
        a1, assembly, hinge = _model()
        entries = [types.SimpleNamespace(Object=assembly, SubElementNames=["Hinge.Shaft.Edge1", "Hinge.Shaft.Face3"])]
        self.assertEqual(commands.component_pick_refs(entries, a1), ["Hinge.Shaft.Edge1", "Hinge.Shaft.Face3"])

    def test_the_component_itself_picked(self):
        a1, _assembly, hinge = _model()
        entries = [types.SimpleNamespace(Object=hinge, SubElementNames=["Edge2", "Vertex1"])]
        self.assertEqual(commands.component_pick_refs(entries, a1), ["Hinge.Edge2"])

    def test_a_plain_body_pick_is_not_a_component_pick(self):
        a1, _assembly, _hinge = _model()
        box = a1.add("Box", "Part::Box")
        entries = [types.SimpleNamespace(Object=box, SubElementNames=["Edge4"])]
        self.assertEqual(commands.component_pick_refs(entries, a1), [])


class AxisOfferedFromAComponent(unittest.TestCase):
    def test_a_circular_component_edge_is_offered(self):
        a1, _assembly, hinge = _model()
        part = types.ModuleType("Part")
        circle = types.SimpleNamespace(Curve=types.SimpleNamespace(TypeId="Part::GeomCircle"))
        flat = types.SimpleNamespace(Surface=type("Plane", (), {})())
        part.getShape = lambda obj, sub, needSubElement=False: circle if sub.endswith("Edge1") else flat
        with mock.patch.object(commands.FoamApp, "ActiveDocument", a1, create=True), \
                patch_modules({"Part": part}):
            axes = commands.circular_axis_refs(["Hinge.Shaft.Edge1", "Hinge.Shaft.Face2", "Shaft.Edge1"], "Hinge",
                                               False)
        # the resolved name "Shaft.Edge1" is not in the assembly's document: never offered
        self.assertEqual(axes, ("Hinge.Shaft.Edge1",))


if __name__ == "__main__":
    unittest.main()
