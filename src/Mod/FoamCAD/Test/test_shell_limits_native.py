"""SM-63: the CAD.SHELL restrictions left open in ISSUE-31/ISSUE-35, as failing fixtures.

Each test asserts the behaviour the restriction stops, and is marked
expectedFailure while it stands. When one starts passing ("unexpected success"), the
restriction is lifted: update KNOWN_ISSUES and the register, then drop the
marker. Each test prints what it measured, so a failure for another reason
(an exception before the measurement) shows as a missing line.

Benchmark files are copied first; the Plan artifacts are never opened in place.
"""
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
from _layout import plan_path  # noqa: E402  (BUG-239: FOAMCAD_PLAN_DIR)
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source, Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402

_AIRLINER = Path("Plan/artifacts/airliner-benchmark-20260930/output/FoamCAD_Airliner_Benchmark.FCStd")
_PORSCHE = Path("Plan/artifacts/porsche911-benchmark-20260930/scratch/pre_rb.FCStd")


def _find(relative):
    return plan_path(relative)


@unittest.skipIf(FoamApp is None, native_reason())
class ShellLimitFixtures(unittest.TestCase):
    def open_copy(self, relative):
        source = _find(relative)
        if source is None:
            self.skipTest("%s not in this checkout" % relative.name)
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        doc = FoamApp.openDocument(str(shutil.copy(source, Path(folder) / source.name)))
        self.addCleanup(FoamApp.closeDocument, doc.Name)
        doc.UndoMode = 1
        facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv())
        register_all(facade)

        def run(operation, **params):
            return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
        return doc, run

    @unittest.expectedFailure
    def test_open_shell_of_the_airliner_fuselage_takes_under_10_s(self):
        # ISSUE-31: the closed-shell-minus-opening fallback takes 25-38 s here.
        doc, run = self.open_copy(_AIRLINER)
        fuselage = doc.getObject("Fuselage").Shape
        cap = next(i for i, f in enumerate(fuselage.Faces, 1)
                   if f.Surface.TypeId == "Part::GeomPlane" and f.normalAt(0, 0).x < -0.999)
        started = time.perf_counter()
        result = run("CAD.SHELL", base="Fuselage", faces=[cap], thickness=Quantity(0.1, "mm"),
                     inward=True, name="Skin")
        took = time.perf_counter() - started
        print("MEASURED open shell: committed %s in %.1f s" % (result.succeeded, took), flush=True)
        self.assertTrue(result.succeeded, result.message)
        self.assertLess(took, 10.0)

    @unittest.expectedFailure
    def test_closed_shell_report_volume_matches_the_precise_volume(self):
        # ISSUE-45 / BUG-133: the CAD.SHELL report keeps the fast Shape.Volume,
        # which is several percent (or more) off on the Porsche skin.
        from foamcad.cad.volume import volume
        doc, run = self.open_copy(_PORSCHE)
        result = run("CAD.SHELL", base="BODY_OML_Arched", thickness=Quantity(2.0, "mm"), inward=True,
                     name="Skin")
        self.assertTrue(result.succeeded, result.message)
        reported = next(a.payload["volume_mm3"] for a in result.artifacts if a.kind == "closed_shell")
        precise = volume(doc.getObject("Skin").Shape)
        print("MEASURED closed skin volume: reported %.6g, precise %.6g mm^3" % (reported, precise), flush=True)
        self.assertAlmostEqual(reported, precise, delta=0.01 * abs(precise))

    @unittest.expectedFailure
    def test_thicken_builds_the_porsche_open_skin(self):
        # ISSUE-35: SM-25 THICKEN is no alternative; it refuses the faces as 2 pieces.
        doc, run = self.open_copy(_PORSCHE)
        body = doc.getObject("BODY_OML_Arched").Shape
        rear = min((i for i, f in enumerate(body.Faces, 1) if f.Surface.TypeId == "Part::GeomPlane"),
                   key=lambda i: body.Faces[i - 1].CenterOfMass.x)
        source = doc.addObject("Part::Feature", "BodySkinFaces")
        import Part
        source.Shape = Part.Shell([f for i, f in enumerate(body.Faces, 1) if i != rear])
        doc.recompute()
        result = run("CAD.SURFACE.THICKEN", source=source.Name, thickness=Quantity(2.0, "mm"), side="reverse",
                     name="ThickenAlt")
        print("MEASURED Porsche thicken: %s" % ("committed" if result.succeeded else result.message), flush=True)
        self.assertTrue(result.succeeded, result.message)

    def test_thicken_builds_the_airliner_open_skin(self):
        # ISSUE-31: SM-25 THICKEN failed on the fuselage ("Creation of geometry failed") until its freeform skins (T3).
        doc, run = self.open_copy(_AIRLINER)
        fuselage = doc.getObject("Fuselage").Shape
        cap = next(i for i, f in enumerate(fuselage.Faces, 1)
                   if f.Surface.TypeId == "Part::GeomPlane" and f.normalAt(0, 0).x < -0.999)
        source = doc.addObject("Part::Feature", "FuselageSkinFaces")
        import Part
        source.Shape = Part.Shell([f for i, f in enumerate(fuselage.Faces, 1) if i != cap])
        doc.recompute()
        result = run("CAD.SURFACE.THICKEN", source=source.Name, thickness=Quantity(0.1, "mm"), side="reverse",
                     name="ThickenAlt")
        print("MEASURED airliner thicken: %s" % ("committed" if result.succeeded else result.message), flush=True)
        self.assertTrue(result.succeeded, result.message)
        from foamcad.cad.volume import volume
        wall = doc.getObject("ThickenAlt").Shape
        self.assertTrue(wall.isValid())
        self.assertEqual((len(wall.Solids), len(wall.Shells)), (1, 1))
        self.assertAlmostEqual(volume(wall), 0.1 * source.Shape.Area, delta=0.02 * 0.1 * source.Shape.Area)


    @unittest.expectedFailure
    def test_boolean_tree_wall_is_the_thickness_at_a_join(self):
        # ISSUE-35: the boolean-tree rung erodes each operand, and the union of
        # eroded parts misses the core where operands meet, so the wall there is
        # thicker than asked. Two boxes butted end to end make one 30 mm bar;
        # its 2 mm inward core spans x 2..28, so the point x = 9.5 is inside it.
        import Part
        from foamcad.cad import closed_shell
        doc = FoamApp.newDocument("ShellJoin")
        self.addCleanup(FoamApp.closeDocument, doc.Name)
        a = doc.addObject("Part::Feature", "A")
        a.Shape = Part.makeBox(10, 20, 20)
        b = doc.addObject("Part::Feature", "B")
        b.Shape = Part.makeBox(21, 20, 20, FoamApp.Vector(9, 0, 0))
        fuse = doc.addObject("Part::MultiFuse", "Bar")
        fuse.Shapes = [a, b]
        doc.recompute()

        def recompute(obj):
            doc.recompute()
            if obj.Shape.isNull() or not obj.Shape.isValid():
                raise RuntimeError("invalid %s" % obj.Name)
        core = closed_shell._tree(doc, fuse, -2.0, "Skin", [], recompute)
        exact = Part.makeBox(26, 16, 16, FoamApp.Vector(2, 2, 2))
        missing = exact.cut(core.Shape).Volume
        print("MEASURED boolean-tree core: %.6g of %.6g mm^3 missing at the join"
              % (missing, exact.Volume), flush=True)
        self.assertTrue(core.Shape.isInside(FoamApp.Vector(9.5, 10, 10), 1e-6, True))
        self.assertLess(missing, 1e-3 * exact.Volume)


if __name__ == '__main__':
    unittest.main()
