"""SM-61: CAD.FILLET.VARIABLE through radius stations along an edge.

The radius is measured, not read back: on a box corner a blend of radius r
cuts the corner back by r*(sqrt(2)-1) along the diagonal, so the depth of the
first point inside the solid along that diagonal gives r at that height.
"""
import math
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source, Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402

H = 60.0


def mm(value):
    return Quantity(value, "mm")


@unittest.skipIf(FoamApp is None, native_reason())
class FilletStationsTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("Stations" + uuid4().hex[:6])
        self.addCleanup(lambda: FoamApp.closeDocument(self.doc.Name))
        self.doc.UndoMode = 1
        box = self.doc.addObject("Part::Box", "Block")
        box.Length, box.Width, box.Height = 40, 40, H
        self.doc.recompute()
        # The vertical edge on the Z axis, and which way it runs.
        self.edge = next(i for i, e in enumerate(box.Shape.Edges, 1)
                         if e.BoundBox.XMax < 1e-9 and e.BoundBox.YMax < 1e-9)
        edge = box.Shape.Edges[self.edge - 1]
        self.upward = edge.valueAt(edge.FirstParameter).z < 1e-9
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def run_op(self, **params):
        return self.facade.execute(Command("CAD.FILLET.VARIABLE", Actor.USER, Source.GUI, self.facade.head,
                                           uuid4().hex, {"base": "Block", "edges": [self.edge], **params}))

    def z(self, at):
        """Height of the station `at` (fraction from the edge's first vertex)."""
        return at * H if self.upward else (1 - at) * H

    @staticmethod
    def radius(shape, z):
        lo, hi = 0.0, 20.0
        for _ in range(40):
            mid = (lo + hi) / 2
            d = mid / math.sqrt(2)
            if shape.isInside(FoamApp.Vector(d, d, z), 1e-7, True):
                hi = mid
            else:
                lo = mid
        return hi / (math.sqrt(2) - 1)

    def test_stations_shape_the_radius_and_stay_editable(self):
        result = self.run_op(radius_start=mm(3), radius_end=mm(3), name="Bulge",
                             stations=[{"at": 0.25, "radius": mm(8)}])
        self.assertTrue(result.succeeded, result.message)
        obj = self.doc.getObject("Bulge")
        self.assertEqual(obj.TypeId, "Part::FeaturePython")
        self.assertEqual(list(obj.StationAt), [0.0, 0.25, 1.0])
        shape = obj.Shape
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids), 1)
        near_start, peak, late = (self.radius(shape, self.z(at)) for at in (0.02, 0.25, 0.75))
        print(f"radius near start {near_start:.3f}, at the station {peak:.3f}, at 0.75 {late:.3f}")
        self.assertAlmostEqual(peak, 8.0, delta=0.4)
        self.assertAlmostEqual(near_start, 3.0, delta=0.6)
        self.assertLess(late, peak - 1.0)

        # Parametric: a new station radius rebuilds the blend.
        obj.StationRadius = [3.0, 5.0, 3.0]
        self.doc.recompute()
        self.assertNotIn("Invalid", obj.State)
        self.assertAlmostEqual(self.radius(obj.Shape, self.z(0.25)), 5.0, delta=0.3)

        # Persisted: it reopens with its stations and still rebuilds.
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        path = str(Path(folder) / "stations.FCStd")
        self.doc.saveAs(path)
        FoamApp.closeDocument(self.doc.Name)
        self.doc = FoamApp.openDocument(path)
        obj = self.doc.getObject("Bulge")
        self.assertEqual(list(obj.StationRadius), [3.0, 5.0, 3.0])
        obj.StationRadius = [3.0, 6.0, 3.0]
        self.doc.recompute()
        self.assertNotIn("Invalid", obj.State)
        self.assertAlmostEqual(self.radius(obj.Shape, self.z(0.25)), 6.0, delta=0.3)

    def test_without_stations_it_is_still_a_part_fillet(self):
        result = self.run_op(radius_start=mm(2), radius_end=mm(4), name="Linear")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.doc.getObject("Linear").TypeId, "Part::Fillet")

    def test_bad_stations_are_refused_and_change_nothing(self):
        names = {o.Name for o in self.doc.Objects}
        head = self.facade.head
        for stations, message in (
                ([{"at": 0.0, "radius": mm(5)}], "strictly between"),
                ([{"at": 0.6, "radius": mm(5)}, {"at": 0.4, "radius": mm(4)}], "increasing order"),
                ([{"at": 0.5, "radius": mm(-1)}], "greater than zero"),
                ([{"at": 0.5}], "objects (dicts) with keys at, radius"),  # the Facade's spec check (MCP P1)
                ([{"at": 0.5, "radius": mm(3)}], "constant blend")):
            result = self.run_op(radius_start=mm(3), radius_end=mm(3), stations=stations)
            self.assertFalse(result.succeeded, stations)
            self.assertIn(message, result.message)
            self.assertEqual({o.Name for o in self.doc.Objects}, names)
            self.assertEqual(self.facade.head, head)


if __name__ == "__main__":
    unittest.main()
