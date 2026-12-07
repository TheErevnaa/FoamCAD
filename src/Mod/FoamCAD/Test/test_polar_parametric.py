# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-803 (plain CPython): the parametric polar array builds the right constraint structure.

Part, Sketcher and the sketch are stubs: this checks what is added (radius lines, Equal, Angle chain bound to
PolarStep, rollback on a failed solve), not the Sketcher's solution. test waveG_native_check.py solves it for real.
"""
import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class V:
    def __init__(self, x=0, y=0, z=0):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, o):
        return V(self.x - o.x, self.y - o.y, 0)

    @property
    def Length(self):
        return math.hypot(self.x, self.y)


class Line:
    def __init__(self, a, b):
        self.a, self.b = a, b

    def copy(self):
        return Line(V(self.a.x, self.a.y), V(self.b.x, self.b.y))

    # Part.LineSegment's end points: the seed-direction pin (sketch_transform._polar_parametric) reads them.
    StartPoint = property(lambda self: self.a)
    EndPoint = property(lambda self: self.b)


Line.__name__ = "LineSegment"


class Pt:
    def __init__(self, p):
        self.p = p


class Constraint:
    def __init__(self, *args):
        self.args = args
        self.Name = ""


class Sketch:
    def __init__(self, solve_code=0):
        self.Geometry = [Line(V(10, 0), V(20, 0))]
        self.cons = []
        self.constr = {}
        self.expr = {}
        self.solve_code = solve_code
        self.construction = {}

    GeometryCount = property(lambda self: len(self.Geometry))
    ConstraintCount = property(lambda self: len(self.cons))

    def addGeometry(self, g, c=False):
        self.Geometry.append(g)
        self.construction[len(self.Geometry) - 1] = c
        return len(self.Geometry) - 1

    def getConstruction(self, i):
        return self.construction.get(i, False)

    def getPoint(self, i, pos):
        g = self.Geometry[i]
        if isinstance(g, Pt):
            return g.p
        return g.a if pos == 1 else g.b

    def addConstraint(self, c):
        self.cons.append(c)
        return len(self.cons) - 1

    def delConstraint(self, i):
        del self.cons[i]

    def delGeometries(self, ids):
        for i in sorted(ids, reverse=True):
            del self.Geometry[i]

    def renameConstraint(self, i, name):
        self.cons[i].Name = name

    def setExpression(self, path, text):
        self.expr[path] = text

    def solve(self):
        return self.solve_code


def install():
    part = types.ModuleType("Part")
    part.Point = Pt
    part.LineSegment = lambda a, b: Line(a, b)
    sk = types.ModuleType("Sketcher")
    sk.Constraint = Constraint
    sys.modules["Part"], sys.modules["Sketcher"] = part, sk
    from foamcad.cad import sketch_transform as T
    T._foamcad = lambda: types.SimpleNamespace(Vector=V)

    def rot(g, centre, degrees):
        a = math.radians(degrees)
        for p in (g.a, g.b):
            x, y = p.x - centre.x, p.y - centre.y
            p.x, p.y = centre.x + x * math.cos(a) - y * math.sin(a), centre.y + x * math.sin(a) + y * math.cos(a)
    T._rotated = rot
    return T


class PolarTest(unittest.TestCase):
    def setUp(self):
        self._saved = {k: sys.modules.get(k) for k in ("Part", "Sketcher")}
        from foamcad.cad import sketch_transform as T
        self._orig = (T._foamcad, T._rotated)

    def tearDown(self):
        from foamcad.cad import sketch_transform as T
        T._foamcad, T._rotated = self._orig
        for k, v in self._saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    def test_structure(self):
        T = install()
        s = Sketch()
        T._polar_parametric(s, [0], V(0, 0), 3, 120.0)
        lines = [g for g in s.Geometry if isinstance(g, Line)]
        self.assertEqual(len(lines), 3 + 2 * 3)           # seed + 2 copies, 2 ends x 3 instances of radius lines
        # the step chain, then one pin per seed radius line holding it to its own direction (Angle to the
        # sketch H axis, -1): added after this test was written, so the pins are counted apart
        angles = [c for c in s.cons if c.args[0] == "Angle" and c.args[1] != -1]
        pins = [c for c in s.cons if c.args[0] == "Angle" and c.args[1] == -1]
        self.assertEqual(len(angles), 4)                  # 2 ends x 2 copies
        self.assertEqual(len(pins), 2)                    # the seed's 2 radius lines, both along +X here
        self.assertTrue(all(abs(c.args[-1]) < 1e-12 for c in pins))
        self.assertEqual(sum(1 for c in s.cons if c.args[0] == "Equal"), 4)
        self.assertEqual([c.Name for c in angles].count("PolarStep"), 1)
        self.assertEqual(len(s.expr), 3)
        self.assertTrue(all(v == "Constraints.PolarStep" for v in s.expr.values()))
        self.assertTrue(all(abs(c.args[-1] - math.radians(120)) < 1e-12 for c in angles))
        # the copy really is turned 120 degrees
        copy = s.Geometry[4]
        self.assertAlmostEqual(math.degrees(math.atan2(copy.a.y, copy.a.x)) % 360, 120.0, places=6)

    def test_refuses_big_step_and_other_curves(self):
        T = install()
        with self.assertRaises(Exception):
            T._polar_parametric(Sketch(), [0], V(0, 0), 2, 200.0)
        s = Sketch()
        s.Geometry[0] = type("BSplineCurve", (), {"copy": lambda self: self})()
        with self.assertRaises(Exception):
            T._polar_parametric(s, [0], V(0, 0), 3, 120.0)

    def test_rolls_back_on_failed_solve(self):
        T = install()
        s = Sketch(solve_code=-1)
        with self.assertRaises(Exception):
            T._polar_parametric(s, [0], V(0, 0), 3, 120.0)
        self.assertEqual((len(s.Geometry), len(s.cons)), (1, 0))


if __name__ == "__main__":
    unittest.main()
