# SPDX-License-Identifier: LGPL-2.1-or-later
"""A rotating volume named with SEM.VOLUME.CREATE gets its axis from its bodies, so its sliding interface passes
its check (F4/F5), plain CPython with stand-in document objects.

r46 (ERE-3, Test/foammesh_samples_make.py): only CFD.ROTATING_REGION gave a zone its origin and axis. A zone named
by hand had none, and every sliding interface on it failed with "the rotating zone has no axis", even for a full
cylindrical rotor; no operation could set the axis.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fmh_support import Harness, faces, sig  # noqa: E402

from foamcad.semantic.region import SurfaceType  # noqa: E402

CYL = SurfaceType.CYLINDER


class Cylinder:
    def __init__(self, center, axis):
        self.Center, self.Axis = center, axis


class Plane:
    pass


def _body(faces_, volume, centre):
    return SimpleNamespace(Shape=SimpleNamespace(Faces=faces_, Solids=[1], Volume=volume,
                                                 CenterOfMass=SimpleNamespace(x=centre[0], y=centre[1], z=centre[2])))


class RotatingVolumeAxis(unittest.TestCase):
    # a full cylinder rotor R = 40, H = 50 about -Z (the stored axis is +Z), inside a stator with the same bore
    # (the bore signature differs in the last digits only so the two faces stay apart when regions are reconciled)
    SIGNATURES = {"Rotor.Face1": sig(12566.37, (0, 0, 25), None, CYL, radius=40.0, body="Rotor"),
                  "Stator.Face7": sig(12570.0, (0, 0, 25.001), None, CYL, radius=40.0, body="Stator")}

    def setUp(self):
        placed = mock.patch("foamcad.cad.partdesign.world_shape", lambda obj: obj.Shape)  # stand-ins, no container
        placed.start()
        self.addCleanup(placed.stop)
        rotor = _body([SimpleNamespace(Surface=Cylinder((0.0, 0.0, 50.0), (0.0, 0.0, -1.0)), Area=12566.37),
                       SimpleNamespace(Surface=Plane(), Area=5026.5), SimpleNamespace(Surface=Plane(), Area=5026.5)],
                      251327.4, (0.0, 0.0, 25.0))
        stator = _body([SimpleNamespace(Surface=Plane(), Area=1.0)] * 6
                       + [SimpleNamespace(Surface=Cylinder((0.0, 0.0, 0.0), (0.0, 0.0, 1.0)), Area=12566.37)],
                       1748672.6, (0.0, 0.0, 25.0))
        self.objects = {"Rotor": rotor, "Stator": stator, "Block": _body([SimpleNamespace(Surface=Plane(), Area=1)],
                                                                          1.0, (0, 0, 0))}
        self.h = Harness()
        self.doc = SimpleNamespace(Name="Doc", getObject=self.objects.get, Objects=[])

    def volume(self, name, role, members):
        """SEM.VOLUME.CREATE with the stand-in document bound (the other ops run on the identity model)."""
        self.h.facade._document = self.doc
        try:
            return self.h.ok("SEM.VOLUME.CREATE", name=name, role=role, members=members)
        finally:
            self.h.facade._document = None

    def test_volume_create_places_the_zone_and_the_sliding_pair_passes(self):
        h = self.h
        with faces(self.SIGNATURES):
            rotor_if = h.create("SEM.SURFACE.CREATE", "rotor_if", role="interface_side", members=["Rotor.Face1"])
            stator_if = h.create("SEM.SURFACE.CREATE", "stator_if", role="interface_side",
                                 members=["Stator.Face7"])
            made = self.volume("rotor", "rotating_volume", ["Rotor"])
            zone = h.regions.get_region(made.semantic_impacts[0].sem_id)
            self.assertEqual(zone.axis, (0.0, 0.0, 1.0))
            self.assertEqual(zone.origin, (0.0, 0.0, 25.0))
            result = h.ok("SEM.INTERFACE.CREATE", name="rotor_interface", side_a=str(stator_if.sem_id),
                          side_b=str(rotor_if.sem_id), kind="slidingInterface", zone=str(zone.sem_id))
            pair = h.regions.get_region(result.semantic_impacts[0].sem_id).pair
        self.assertEqual(pair.check["status"], "passed", pair.check["reason"])

    def test_classify_to_rotating_places_the_zone(self):
        h = self.h
        with faces(self.SIGNATURES):
            zone = h.regions.get_region(self.volume("rotor", "fluid_volume", ["Rotor"]).semantic_impacts[0].sem_id)
            self.assertIsNone(zone.axis)
            h.facade._document = self.doc
            h.ok("SEM.VOLUME.CLASSIFY", region=str(zone.sem_id), role="rotating_volume")
            self.assertEqual(h.regions.get_region(zone.sem_id).axis, (0.0, 0.0, 1.0))

    def test_a_body_with_no_turned_face_says_so(self):
        with faces({}):
            result = self.volume("block", "rotating_volume", ["Block"])
            zone = self.h.regions.get_region(result.semantic_impacts[0].sem_id)
        self.assertIsNone(zone.axis)
        self.assertTrue(any("no rotation axis" in w for w in result.warnings), result.warnings)


if __name__ == "__main__":
    unittest.main()
