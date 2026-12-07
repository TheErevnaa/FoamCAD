"""BUG-222: CAD.MEASURE centroid and inertia on freeform solids.

ET-01 found the measured centroid of the Porsche's Side_R 168.7 mm from a
converged tessellation, Group009's 5.8 mm and the 992 BODY_OML's 0.36 mm,
while the measured volume agreed with it: the volume came from the adaptive integration
(BUG-133) and the centroid from the default fixed-point one. Both now come
from one adaptive integration. The reference here is a double-precision
tessellation refined until its centroid moves < 0.01 mm. Side_R itself is
not used: its tessellation still moves by more than that at 1.6 M triangles,
so it cannot referee 0.1 mm.

The benchmark files are copied first; the Plan artifacts are never opened in place.
"""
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
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402

_PORSCHE = Path("Plan/artifacts/porsche911-benchmark-20260930/output/P911_normalized.FCStd")
_OML = Path("Plan/artifacts/surface-modeling-20261004-p1/reference/BODY_OML.brep")
CENTROID_MM = 0.1   # ET-01 criterion, never loosened
VOLUME_REL = 1e-3


def _artifact(relative):
    for folder in Path(__file__).resolve().parents:
        if (folder / relative).is_file():
            return folder / relative
    return None


def _mesh_centroid(shape, settle_mm=0.01, levels=7):
    """Volume and centroid of a tessellation, halved until the centroid moves < settle_mm."""
    import numpy as np  # noqa: PLC0415

    box = shape.BoundBox
    o = np.array([box.Center.x, box.Center.y, box.Center.z])
    lin, last = 1e-3 * box.DiagonalLength, None
    for _ in range(levels):
        points, facets = shape.tessellate(lin)
        p = np.array([[q.x, q.y, q.z] for q in points]) - o
        t = np.asarray(facets, dtype=np.int64)
        a, b, c = p[t[:, 0]], p[t[:, 1]], p[t[:, 2]]
        dv = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6.0
        volume = dv.sum()
        centre = ((a + b + c) / 4.0 * dv[:, None]).sum(axis=0) / volume + o
        if last is not None and np.linalg.norm(centre - last) < settle_mm:
            return volume, centre, True
        last, lin = centre, lin / 2.0
    return volume, centre, False


@unittest.skipIf(FoamApp is None, native_reason())
class MeasureCentroidTests(unittest.TestCase):
    def _measure(self, source, name=None):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        copy = Path(shutil.copy(source, Path(folder) / source.name))
        if copy.suffix.lower() == ".fcstd":
            doc = FoamApp.openDocument(str(copy))
        else:
            import Part  # noqa: PLC0415
            doc = FoamApp.newDocument("centroid")
            doc.addObject("Part::Feature", "Imported").Shape = Part.read(str(copy))
            name = "Imported"
        self.addCleanup(FoamApp.closeDocument, doc.Name)
        facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv())
        register_all(facade)
        result = facade.execute(Command("CAD.MEASURE", Actor.USER, Source.GUI, facade.head,
                                        uuid4().hex, {"target": name, "density": 1000}))
        self.assertTrue(result.succeeded, result.message)
        payload = next(a.payload for a in result.artifacts if a.kind == "measurement")
        return doc.getObject(name).Shape, payload

    def _check(self, shape, payload):
        import numpy as np  # noqa: PLC0415

        volume, centre, settled = _mesh_centroid(shape)
        self.assertTrue(settled, "reference tessellation did not settle")
        measured = np.array(payload["center_of_mass_mm"])
        default = sum((s.CenterOfMass * s.Volume for s in shape.Solids[1:]),
                      shape.Solids[0].CenterOfMass * shape.Solids[0].Volume) * (
                          1.0 / sum(s.Volume for s in shape.Solids))
        error = float(np.linalg.norm(measured - centre))
        print(f"measured centroid {measured.round(4).tolist()}, mesh {centre.round(4).tolist()}, "
              f"off {error:.4f} mm (default GProp {np.linalg.norm(np.array(default) - centre):.4f} mm); "
              f"volume {payload['volume_mm3']:.6g} vs mesh {volume:.6g}")
        self.assertLessEqual(error, CENTROID_MM)
        self.assertLessEqual(abs(payload["volume_mm3"] - volume) / abs(volume), VOLUME_REL)
        # mass properties ride on the same integration: mass = rho x measured volume
        self.assertAlmostEqual(payload["mass_kg"], payload["volume_mm3"] * 1e-6, delta=1e-9 * payload["mass_kg"])

    def test_porsche_group009_centroid_matches_the_tessellation(self):
        """B-spline, offset and analytic faces; the default centroid is 5.8 mm off."""
        source = _artifact(_PORSCHE)
        if source is None:
            self.skipTest("Porsche benchmark file not in this checkout")
        self._check(*self._measure(source, "Group009"))

    def test_992_body_oml_centroid_matches_the_tessellation(self):
        source = _artifact(_OML)
        if source is None:
            self.skipTest("992 BODY_OML reference not in this checkout")
        self._check(*self._measure(source))

    def test_inertia_of_a_freeform_solid_agrees_with_its_tessellation(self):
        """The principal-axis moments about the centroid from the adaptive
        integration, against the mesh fallback's tetrahedra on the same solid
        (within 0.5 %; the default integration is 10 % off on I22 here)."""
        source = _artifact(_PORSCHE)
        if source is None:
            self.skipTest("Porsche benchmark file not in this checkout")
        from foamcad.cad.volume import mass_properties, mesh_mass_properties  # noqa: PLC0415
        shape, _ = self._measure(source, "Side_R")
        solid = max(shape.Solids, key=lambda s: len(s.Faces))
        _, _, m = mass_properties(solid)
        _, _, mm = mesh_mass_properties(solid)
        print(f"adaptive I11 {m.A11:.6g} I22 {m.A22:.6g} I33 {m.A33:.6g}; mesh {mm.A11:.6g} {mm.A22:.6g} {mm.A33:.6g}; "
              f"default {solid.MatrixOfInertia.A11:.6g} {solid.MatrixOfInertia.A22:.6g} {solid.MatrixOfInertia.A33:.6g}")
        for got, want in ((m.A11, mm.A11), (m.A22, mm.A22), (m.A33, mm.A33)):
            self.assertAlmostEqual(got, want, delta=5e-3 * abs(want))


if __name__ == "__main__":
    unittest.main()
