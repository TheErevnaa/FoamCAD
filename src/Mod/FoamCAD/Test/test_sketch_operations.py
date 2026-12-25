# SPDX-License-Identifier: LGPL-2.1-or-later
"""Validation tests for the small editable Sketcher operation surface."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
from types import ModuleType, SimpleNamespace
import math
import sys
import unittest
from unittest import mock

from foamcad.facade.envelope import Quantity
from foamcad.cad import sketch_operations
from foamcad.cad.units import UnitError
from foamcad.cad.sketch_operations import (
    add_sketch_constraint,
    create_sketch_geometry,
    remove_sketch_constraint,
    sketch_fillet,
)
from foamcad.cad.handlers import GeometryError


class _Sketch:
    TypeId = "Sketcher::SketchObject"
    Name = "Sketch"
    GeometryCount = 0
    ConstraintCount = 0
    State = []
    Shape = None

    def __init__(self):
        self.geometries = []
        self.constraints = []
        self.renamed = {}

    def addGeometry(self, geometry, construction):
        self.geometries.append((geometry, construction))
        self.GeometryCount = len(self.geometries)
        return self.GeometryCount - 1

    def addConstraint(self, constraint):
        self.constraints.append(constraint)
        self.ConstraintCount = len(self.constraints)
        return self.ConstraintCount - 1

    def getGeometryId(self, index):
        return index + 1

    @property
    def Constraints(self):  # noqa: N802 - FoamCAD API; enough for a constraint on one curve
        return [SimpleNamespace(Type=c[0], Name="", First=c[1], FirstPos=0, Second=-2000, SecondPos=0, Third=-2000,
                                ThirdPos=0) for c in self.constraints]

    def renameConstraint(self, index, name):
        self.renamed[index] = name

    def delConstraint(self, index):
        del self.constraints[index]
        self.ConstraintCount = len(self.constraints)


class _Doc:
    Name = "Doc"
    Objects = ()  # _recompute follows derived objects through doc.Objects

    def __init__(self, sketch):
        self.sketch = sketch
        self.recomputes = 0

    def getObject(self, name):
        return self.sketch if name == "Sketch" else None

    def recompute(self):
        self.recomputes += 1


def _ctx(doc, **params):
    return SimpleNamespace(
        command=SimpleNamespace(command_id="CAD.SKETCH.TEST", params=params),
        document=doc,
        modified=[],
        artifacts=[],
        add_time=lambda key, seconds: None,
    )


class TestSketchOperations(unittest.TestCase):
    def setUp(self):
        self.sketch = _Sketch()
        self.doc = _Doc(self.sketch)
        self.foamcad = ModuleType("FoamApp")
        self.foamcad.Vector = lambda x, y, z: (x, y, z)
        self.foamcad.getActiveTransaction = lambda: None
        self.part = ModuleType("Part")
        self.part.LineSegment = lambda start, end: ("line", start, end)
        self.part.Circle = lambda center, axis, radius: ("circle", center, axis, radius)
        self.part.ArcOfCircle = lambda circle, start, end: ("arc", circle, start, end)
        self.sketcher = ModuleType("Sketcher")
        self.sketcher.Constraint = lambda *args: args

    def _modules(self):
        return patch_modules({
            "FoamApp": self.foamcad,
            "Part": self.part,
            "Sketcher": self.sketcher,
        })

    def test_line_geometry_requires_explicit_length_units(self):
        with self._modules():
            create_sketch_geometry(_ctx(
                self.doc,
                sketch="Sketch",
                geometry="line",
                start=[Quantity(0, "mm"), Quantity(0, "mm")],
                end=[Quantity(10, "mm"), Quantity(5, "mm")],
            ))
        self.assertEqual(self.sketch.GeometryCount, 1)

        with self._modules():
            with self.assertRaises(UnitError):
                create_sketch_geometry(_ctx(
                    self.doc,
                    sketch="Sketch",
                    geometry="line",
                    start=[0.0, Quantity(0, "mm")],
                    end=[Quantity(10, "mm"), Quantity(5, "mm")],
                ))
        self.assertEqual(self.sketch.GeometryCount, 1)

    def test_constraint_indices_and_units_are_validated_before_mutation(self):
        self.sketch.addGeometry("line", False)
        before = len(self.sketch.constraints)
        with self._modules():
            with self.assertRaises(GeometryError):
                add_sketch_constraint(_ctx(
                    self.doc,
                    sketch="Sketch",
                    constraint="distance",
                    geometry=9,
                    value=Quantity(2, "mm"),
                ))
            with self.assertRaises(UnitError):
                add_sketch_constraint(_ctx(
                    self.doc,
                    sketch="Sketch",
                    constraint="distance",
                    geometry=0,
                    value=2.0,
                ))
        self.assertEqual(len(self.sketch.constraints), before)

    def test_add_and_remove_named_geometric_constraint(self):
        self.sketch.addGeometry("line", False)
        self.sketch.addGeometry("line", False)
        with self._modules():
            ctx = _ctx(
                self.doc,
                sketch="Sketch",
                constraint="coincident",
                geometry=0,
                point=2,
                other_geometry=1,
                other_point=1,
                name="join",
            )
            add_sketch_constraint(ctx)
            self.assertEqual(self.sketch.renamed, {0: "join"})
            remove_sketch_constraint(_ctx(self.doc, sketch="Sketch", constraint_index=0))
        self.assertEqual(self.sketch.ConstraintCount, 0)

    def test_equal_is_binary_and_angle_is_stored_in_radians(self):
        self.sketch.addGeometry("line", False)
        self.sketch.addGeometry("line", False)
        with self._modules():
            add_sketch_constraint(_ctx(
                self.doc,
                sketch="Sketch",
                constraint="equal",
                geometry=0,
                other_geometry=1,
            ))
            add_sketch_constraint(_ctx(
                self.doc,
                sketch="Sketch",
                constraint="angle",
                geometry=0,
                value=Quantity(90, "deg"),
            ))
        self.assertEqual(self.sketch.constraints[0], ("Equal", 0, 1))
        self.assertAlmostEqual(self.sketch.constraints[1][-1], math.pi / 2)


    def test_fillet_adds_a_radius_constraint_per_arc_and_rejects_bad_input(self):
        self.sketch.addGeometry("line", False)
        self.sketch.addGeometry("line", False)
        calls = []

        def round_corner(sketch, *args):   # the trimming itself: sketch_corner_native_check
            calls.append(args)
            return sketch.addGeometry("arc", False), None

        self.sketch.Geometry = ()
        with self._modules(), mock.patch.object(sketch_operations, "round_corner", round_corner), \
                mock.patch.object(sketch_operations, "corner_curves", lambda _s, g, p: (g, 1, "a", "b")):
            ctx = _ctx(self.doc, sketch="Sketch", radius=Quantity(3, "mm"), corners=[[0, 2]])
            sketch_fillet(ctx)
            with self.assertRaises(GeometryError):
                sketch_fillet(_ctx(self.doc, sketch="Sketch", radius=Quantity(0, "mm"), corners=[[0, 2]]))
            with self.assertRaises(GeometryError):
                sketch_fillet(_ctx(self.doc, sketch="Sketch", radius=Quantity(3, "mm"), corners=[[0, 3]]))
            with self.assertRaises(GeometryError):
                sketch_fillet(_ctx(self.doc, sketch="Sketch", radius=Quantity(3, "mm")))
            with self.assertRaises(UnitError):
                sketch_fillet(_ctx(self.doc, sketch="Sketch", radius=3.0, corners=[[0, 2]]))
        self.assertEqual(calls, [(0, 1, "a", "b", 3.0)])
        self.assertEqual(self.sketch.constraints, [("Radius", 2, 3.0)])
        payload = ctx.artifacts[0].payload
        self.assertEqual((payload["arcs"], payload["removed_constraints"], payload["geometry_map"]), ([2], [], {}))


if __name__ == "__main__":
    unittest.main()
