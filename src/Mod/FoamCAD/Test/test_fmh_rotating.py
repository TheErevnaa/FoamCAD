# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamMesh hand-off lane A, F4: the proven inside point, a rotating zone's axis, and the sliding interface
CFD.ROTATING_REGION now pairs instead of warning. Plain CPython: the inside-point search and the axis rule
are pure; the zone's axis and the pairing are driven with stand-in document objects (no kernel). The live
split itself (`cfd.handlers._split_fluid`) is covered by Test/test_feature_set_native.py.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fmh_support import Harness, faces, sig  # noqa: E402

from foamcad.cfd import handlers as cfd  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.semantic import inside_point  # noqa: E402
from foamcad.semantic.pair_checks import zone_axis  # noqa: E402
from foamcad.semantic.region import SemanticRole, SurfaceType  # noqa: E402

CYL = SurfaceType.CYLINDER


def _box_tests(lo, hi):
    def contains(p):
        return all(lo[i] < p[i] < hi[i] for i in range(3))

    def clearance(p):
        return min(min(p[i] - lo[i], hi[i] - p[i]) for i in range(3))

    return contains, clearance


class InsidePoint(unittest.TestCase):
    def test_centre_when_inside_and_clear(self):
        contains, clearance = _box_tests((0, 0, 0), (10, 10, 10))
        point, gap = inside_point.find((0, 0, 0, 10, 10, 10), contains, clearance, 0.01, start=(5, 5, 5))
        self.assertEqual((point, gap), ((5, 5, 5), 5))

    def test_grid_when_the_centre_is_outside(self):
        # an L: the box less its upper-right quarter column, so its centre of mass sits in the notch's corner
        def contains(p):
            return 0 < p[0] < 10 and 0 < p[1] < 10 and 0 < p[2] < 10 and not (p[0] >= 5 and p[1] >= 5)

        def clearance(p):
            walls = [p[0], 10 - p[0], p[1], 10 - p[1], p[2], 10 - p[2]]
            if p[0] < 5 and p[1] < 5:
                walls.append(max(5 - p[0], 5 - p[1]))
            elif p[0] < 5:
                walls.append(5 - p[0])
            else:
                walls.append(5 - p[1])
            return min(walls)

        point, gap = inside_point.find((0, 0, 0, 10, 10, 10), contains, clearance, 0.01, start=(5, 5, 5))
        self.assertTrue(contains(point))
        self.assertGreaterEqual(gap, 0.01)

    def test_none_when_nothing_is_clear(self):
        contains, clearance = _box_tests((0, 0, 0), (10, 10, 0.001))
        self.assertIsNone(inside_point.find((0, 0, 0, 10, 10, 0.001), contains, clearance, 0.01, start=(5, 5, 0)))


class Axis(unittest.TestCase):
    def test_sign_rule(self):
        self.assertEqual(zone_axis((0, 0, -2)), (0.0, 0.0, 1.0))
        self.assertEqual(zone_axis((0, 3, 0)), (0.0, 1.0, 0.0))
        self.assertIsNone(zone_axis((0, 0, 0)))

    def _ctx(self, params, objects=None):
        doc = SimpleNamespace(getObject=lambda name: (objects or {}).get(name), Name="Doc")
        return SimpleNamespace(command=SimpleNamespace(command_id="CFD.ROTATING_REGION", params=params), document=doc)

    def test_cylinder_zone(self):
        shape = SimpleNamespace(CenterOfMass=SimpleNamespace(x=10.0, y=10.0, z=10.0))
        ctx = self._ctx({"zone": "cylinder", "base": [Quantity(10, "mm"), Quantity(10, "mm"), Quantity(8, "mm")],
                         "axis": [0, 0, -1]})
        self.assertEqual(cfd._zone_axis(ctx, shape), ((10.0, 10.0, 10.0), (0.0, 0.0, 1.0)))

    def test_named_body_uses_its_largest_turned_face(self):
        class Cylinder:
            Center, Axis = (1.0, 2.0, 0.0), (1.0, 0.0, 0.0)

        class Plane:
            pass

        body = SimpleNamespace(Shape=SimpleNamespace(Solids=[1], Faces=[
            SimpleNamespace(Surface=Plane(), Area=500.0), SimpleNamespace(Surface=Cylinder(), Area=50.0)]))
        shape = SimpleNamespace(CenterOfMass=SimpleNamespace(x=4.0, y=2.0, z=0.0))
        with mock.patch.object(cfd, "world_shape", lambda obj: obj.Shape):  # the stand-in has no container
            self.assertEqual(cfd._zone_axis(self._ctx({"zone": "Rotor"}, {"Rotor": body}), shape),
                             ((4.0, 2.0, 0.0), (1.0, 0.0, 0.0)))

    def test_box_zone_has_no_axis(self):
        self.assertIsNone(cfd._zone_axis(self._ctx({"zone": "box"}), None))


class SlidingPair(unittest.TestCase):
    """`_sliding_pair` names the shared faces and pairs them on the zone, in the one split command."""

    SIGNATURES = {"Rotor.Face1": sig(100, (0, 0, 5), None, CYL, radius=5.0, body="Rotor"),
                  "Rotor.Face2": sig(78.5, (0, 0, 10), (0, 0, 1), body="Rotor"),
                  "Outer.Face7": sig(100, (0, 0, 5), None, CYL, radius=5.0, body="Outer"),
                  "Outer.Face8": sig(78.5, (0, 0, 10), (0, 0, -1), body="Outer")}

    def test_pairs_as_sliding_interface_with_the_zone(self):
        h = Harness()
        with faces(self.SIGNATURES):
            zone = h.create("SEM.VOLUME.CREATE", "Rotating", members=["Rotor"], role="rotating_volume")
            zone.axis, zone.origin = (0.0, 0.0, 1.0), (0.0, 0.0, 5.0)
            made = {}

            def split(ctx):  # stands in for the end of _split_fluid
                inside = SimpleNamespace(Name="Rotor", Label="Rotor")
                outside = SimpleNamespace(Name="Outer", Label="Outer")
                made["pair"] = cfd._sliding_pair(ctx, ctx.regions.get_region(zone.sem_id), inside, outside,
                                                 {"inside": ["Face1", "Face2"], "outside": ["Face7", "Face8"]})

            h.facade.register("SEM.INTERFACE.CHECK", split)
            head = h.graph.head
            result = h.run("SEM.INTERFACE.CHECK")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(h.graph.get(h.graph.head).parent, head, "one journaled revision")
        pair = h.region(made["pair"])
        self.assertEqual(pair.pair.kind, "slidingInterface")
        self.assertEqual(pair.pair.zone, zone.sem_id)
        self.assertEqual(pair.pair.transform, {"type": "coincident"})
        self.assertEqual(pair.pair.check["status"], "passed", pair.pair.check["reason"])
        side_a = h.regions.get_region(pair.pair.side_a)
        self.assertEqual((side_a.display_name, side_a.role), ("interface_Rotor_to_Outer", SemanticRole.INTERFACE_SIDE))


if __name__ == "__main__":
    unittest.main()
