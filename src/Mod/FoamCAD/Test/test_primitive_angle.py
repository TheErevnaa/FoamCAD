# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2307: the sweep angle of a torus / sphere is Angle3, a cylinder / cone Angle, a box has none."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import handlers  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402


class Obj:
    """Like a Part primitive: assigning a property it does not have raises (PrimitivePy)."""

    def __init__(self, props):
        object.__setattr__(self, "_props", set(props))

    def __setattr__(self, name, value):
        if name not in self._props:
            raise AttributeError(f"'PrimitivePy' object has no attribute '{name}'")
        object.__setattr__(self, name, value)


PROPS = {"Part::Torus": ("Radius1", "Radius2", "Angle1", "Angle2", "Angle3"),
         "Part::Sphere": ("Radius", "Angle1", "Angle2", "Angle3"),
         "Part::Cylinder": ("Radius", "Height", "Angle"),
         "Part::Cone": ("Radius1", "Radius2", "Height", "Angle"),
         "Part::Box": ("Length", "Width", "Height")}


class Doc:
    def addObject(self, type_id, name):
        self.last = Obj(PROPS[type_id])
        return self.last


class Command:
    command_id = "CAD.PRIMITIVE.CREATE"

    def __init__(self, params):
        self.params = params


class Ctx:
    def __init__(self, params):
        self.command, self.document = Command(params), Doc()


class Angle(unittest.TestCase):
    def run_kind(self, kind, **extra):
        ctx = Ctx({"kind": kind, "angle": Quantity(90.0, "deg"), **extra})
        saved = (handlers._recompute, handlers._record)
        handlers._recompute = handlers._record = lambda *a, **k: None
        try:
            handlers.create_primitive(ctx)
        finally:
            handlers._recompute, handlers._record = saved
        return ctx.document.last

    def test_torus_and_sphere_sweep_is_angle3(self):
        self.assertEqual(self.run_kind("torus", radius1=Quantity(30.0, "mm"), radius2=Quantity(5.0, "mm")).Angle3, 90.0)
        self.assertEqual(self.run_kind("sphere").Angle3, 90.0)

    def test_cylinder_and_cone_sweep_is_angle(self):
        self.assertEqual(self.run_kind("cylinder").Angle, 90.0)
        self.assertEqual(self.run_kind("cone").Angle, 90.0)

    def test_a_box_has_no_sweep_angle_and_says_so(self):
        with self.assertRaises(GeometryError) as ctx:
            self.run_kind("box")
        self.assertIn("no sweep angle", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
