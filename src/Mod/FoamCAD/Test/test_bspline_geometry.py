# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-10: B-spline sketch geometry options, validated on plain CPython.

`Part` and `FoamCAD` are stubbed: these tests pin which native call each
spec reaches with which arguments, and that contradictory input is refused
with a GeometryError before any native call.
"""

from types import ModuleType, SimpleNamespace
import math
import unittest

from foamcad.facade.envelope import Quantity
from foamcad.cad.handlers import GeometryError
from foamcad.cad.sketch_operations import _build_geometry


def mm(x, y):
    return [Quantity(x, "mm"), Quantity(y, "mm")]


class _Curve:
    def __init__(self, calls):
        self.calls = calls

    def buildFromPoles(self, *args):
        self.calls.append(("buildFromPoles", args, {}))

    def buildFromPolesMultsKnots(self, *args):
        self.calls.append(("buildFromPolesMultsKnots", args, {}))

    def interpolate(self, **kwargs):
        self.calls.append(("interpolate", (), kwargs))


class TestBSplineGeometry(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.foamcad = ModuleType("FoamApp")
        self.foamcad.Vector = lambda x, y, z: SimpleNamespace(x=x, y=y, z=z)
        self.part = ModuleType("Part")
        self.part.BSplineCurve = lambda: _Curve(self.calls)

    def build(self, **spec):
        _build_geometry(dict(geometry="bspline", **spec), self.foamcad, self.part)
        self.assertEqual(len(self.calls), 1)
        return self.calls[0]

    def refused(self, fragment, **spec):
        with self.assertRaises(GeometryError) as caught:
            _build_geometry(dict(geometry="bspline", **spec), self.foamcad, self.part)
        self.assertIn(fragment, str(caught.exception))
        self.assertEqual(self.calls, [], "refused before any native call")

    POLES = [mm(0, 0), mm(10, 10), mm(20, -10), mm(30, 0)]

    # Legacy calls reach exactly the old native calls.
    def test_legacy_poles_call_is_unchanged(self):
        name, args, _ = self.build(poles=self.POLES)
        self.assertEqual((name, args[1], args[2]), ("buildFromPoles", False, 3))
        self.calls.clear()
        name, args, _ = self.build(poles=self.POLES[:3], degree=5)  # legacy clip to poles - 1
        self.assertEqual((name, args[1], args[2]), ("buildFromPoles", False, 2))
        self.calls.clear()
        name, args, _ = self.build(poles=self.POLES, closed=True, degree=2)
        self.assertEqual((name, args[1], args[2]), ("buildFromPoles", True, 2))

    def test_legacy_interpolation_call_is_unchanged(self):
        name, _, kwargs = self.build(points=self.POLES)
        self.assertEqual(name, "interpolate")
        self.assertEqual(set(kwargs), {"Points", "PeriodicFlag"})
        self.assertFalse(kwargs["PeriodicFlag"])

    # Explicit mode and periodic.
    def test_mode_must_agree_with_the_key_given(self):
        self.assertEqual(self.build(mode="poles", poles=self.POLES)[0], "buildFromPoles")
        self.calls.clear()
        self.assertEqual(self.build(mode="interpolate", points=self.POLES)[0], "interpolate")
        self.calls.clear()
        self.refused("contradicts", mode="poles", points=self.POLES)
        self.refused("contradicts", mode="interpolate", poles=self.POLES)
        self.refused("needs poles", mode="poles")
        self.refused("must be 'poles' or 'interpolate'", mode="fit", poles=self.POLES)
        self.refused("not both", poles=self.POLES, points=self.POLES)

    def test_periodic_is_closed_and_conflicts_are_refused(self):
        name, args, _ = self.build(poles=self.POLES, periodic=True, degree=3)
        self.assertEqual((name, args[1]), ("buildFromPoles", True))
        self.calls.clear()
        self.assertTrue(self.build(points=self.POLES, periodic=True, closed=True)[2]["PeriodicFlag"])
        self.calls.clear()
        self.refused("disagree", poles=self.POLES, periodic=True, closed=False)
        self.refused("disagree", points=self.POLES, periodic=False, closed=True)
        self.refused("true or false", poles=self.POLES, periodic="yes")
        self.refused("more than 3 poles", poles=self.POLES[:3], periodic=True)

    # Rational and knot vectors.
    def test_weights_use_the_legacy_uniform_knots(self):
        name, args, _ = self.build(poles=self.POLES, weights=[1, 0.5, 2, 1])
        self.assertEqual(name, "buildFromPolesMultsKnots")
        _, mults, knots, periodic, degree, weights = args
        self.assertEqual((mults, knots, periodic, degree), ([4, 4], [0.0, 1.0], False, 3))
        self.assertEqual(weights, [1.0, 0.5, 2.0, 1.0])
        self.calls.clear()
        _, mults, knots, periodic, degree, _ = self.build(
            poles=self.POLES, weights=[Quantity(1, "ratio")] * 4, periodic=True, degree=2)[1]
        self.assertEqual((mults, knots, periodic, degree), ([1] * 5, [0, 0.25, 0.5, 0.75, 1], True, 2))

    def test_weight_rejections(self):
        self.refused("3 entries for 4 poles", poles=self.POLES, weights=[1, 1, 1])
        self.refused("greater than zero", poles=self.POLES, weights=[1, 0, 1, 1])
        self.refused("greater than zero", poles=self.POLES, weights=[1, -2, 1, 1])
        self.refused("must be a list", poles=self.POLES, weights=1.0)
        self.refused("weights[1]", poles=self.POLES, weights=[1, Quantity(1, "mm"), 1, 1])
        self.refused("applies to a bspline from poles", points=self.POLES, weights=[1, 1, 1, 1])

    def test_clamped_knot_vector(self):
        poles = self.POLES + [mm(40, 10), mm(50, 0)]
        name, args, _ = self.build(poles=poles, degree=3, knots=[0, 0.3, 1], multiplicities=[4, 2, 4])
        self.assertEqual(name, "buildFromPolesMultsKnots")
        self.assertEqual(args[1:5], ([4, 2, 4], [0.0, 0.3, 1.0], False, 3))
        self.assertIsNone(args[5])

    def test_knot_rejections(self):
        poles = self.POLES + [mm(40, 10), mm(50, 0)]
        self.refused("summing to 10", poles=poles, degree=3, knots=[0, 1], multiplicities=[4, 4])
        self.refused("given together", poles=poles, knots=[0, 1])
        self.refused("given together", poles=poles, multiplicities=[4, 2, 4])
        self.refused("same length", poles=poles, knots=[0, 0.5, 1], multiplicities=[4, 6])
        self.refused("strictly increasing", poles=poles, knots=[0, 0.5, 0.5, 1], multiplicities=[4, 1, 1, 4])
        self.refused("integers of at least 1", poles=poles, knots=[0, 0.5, 1], multiplicities=[4, 0, 6])
        self.refused("interior multiplicities up to 3", poles=poles, degree=3,
                     knots=[0, 0.5, 1], multiplicities=[3, 4, 3])
        self.refused("end multiplicities up to 4", poles=poles, degree=3,
                     knots=[0, 0.5, 1], multiplicities=[5, 2, 3])
        self.refused("at least 7 poles", poles=poles, degree=6, knots=[0, 1], multiplicities=[7, 7])
        self.refused("applies to a bspline from poles", points=poles, knots=[0, 1], multiplicities=[4, 4])

    def test_periodic_knot_vector(self):
        name, args, _ = self.build(poles=self.POLES, periodic=True, degree=3,
                                   knots=[0, 1, 2, 3, 4], multiplicities=[1, 1, 1, 1, 1])
        self.assertEqual((name, args[3]), ("buildFromPolesMultsKnots", True))
        self.calls.clear()
        self.refused("except the last to sum to the pole count (4); they sum to 3", poles=self.POLES,
                     periodic=True, knots=[0, 1, 2, 3], multiplicities=[1, 1, 1, 1])
        self.refused("equal first and last", poles=self.POLES, periodic=True,
                     knots=[0, 1, 2, 3], multiplicities=[2, 1, 1, 1])
        self.refused("up to 3", poles=self.POLES + [mm(40, 0)], periodic=True,
                     knots=[0, 1, 2], multiplicities=[1, 4, 1])

    def test_degree_range(self):
        self.refused("from 1 to 25", poles=self.POLES, degree=0)
        self.refused("from 1 to 25", poles=self.POLES, degree=26)
        self.refused("from 1 to 25", poles=self.POLES, degree=True)
        self.refused("interpolated one is cubic", points=self.POLES, degree=3)

    # Interpolation options.
    def test_parameterization(self):
        points = [mm(0, 0), mm(3, 4), mm(3, 13)]  # gaps 5 and 9
        for name, expected in (("uniform", [0, 1, 2]), ("chord_length", [0, 5, 14]),
                               ("centripetal", [0, math.sqrt(5), math.sqrt(5) + 3])):
            self.calls.clear()
            kwargs = self.build(points=points, parameterization=name)[2]
            for got, want in zip(kwargs["Parameters"], expected):
                self.assertAlmostEqual(got, want)
        self.calls.clear()
        kwargs = self.build(points=points, closed=True, parameterization="uniform")[2]
        self.assertEqual(kwargs["Parameters"], [0, 1, 2, 3], "a periodic fit spans the closing gap")
        self.calls.clear()
        self.refused("must be one of", points=points, parameterization="foley")
        self.refused("repeat consecutively", points=[mm(0, 0), mm(0, 0), mm(1, 1)], parameterization="uniform")
        self.refused("applies to an interpolated bspline", poles=points, parameterization="uniform")

    def test_end_tangents(self):
        kwargs = self.build(points=self.POLES, tangents={"start": [0, 2], "end": [Quantity(3, ""), -4]})[2]
        self.assertEqual(kwargs["TangentFlags"], [True, False, False, True])
        start, end = kwargs["Tangents"][0], kwargs["Tangents"][-1]
        self.assertEqual((start.x, start.y), (0, 1))
        self.assertAlmostEqual(end.x, 0.6)
        self.assertAlmostEqual(end.y, -0.8)
        self.calls.clear()
        kwargs = self.build(points=self.POLES, tangents={"end": [1, 0]})[2]
        self.assertEqual(kwargs["TangentFlags"], [False, False, False, True])
        self.calls.clear()
        self.refused("applies to an interpolated bspline", poles=self.POLES, tangents={"start": [1, 0]})
        self.refused("periodic one has no ends", points=self.POLES, closed=True, tangents={"start": [1, 0]})
        self.refused("'start' and/or 'end'", points=self.POLES, tangents={"middle": [1, 0]})
        self.refused("'start' and/or 'end'", points=self.POLES, tangents=[[1, 0], [0, 1]])
        self.refused("zero vector", points=self.POLES, tangents={"start": [0, 0]})
        self.refused("two-element", points=self.POLES, tangents={"start": [1, 0, 0]})
        self.refused("tangents.end[0]", points=self.POLES, tangents={"end": [Quantity(1, "mm"), 0]})


if __name__ == "__main__":
    unittest.main()
