# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for auto_process_sketch (automatic surface and face imprint)."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

_MODULE_DIR = Path(__file__).resolve().parents[1]
if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _layout import build_bin  # noqa: E402
_BIN_DIR = build_bin()  # BUG-239: FOAMCAD_BUILD_DIR names a build elsewhere


def setUpModule():
    """BUG-2453: the native runtime loads when these tests run, not when unit discovery imports this file, and
    its modules (and what it changes in PATH and the import machinery) leave again afterwards: the plain-CPython
    modules that run later keep their own FoamApp / Part stand-ins, also for the `import FoamApp` product code
    does in functions."""
    global FoamApp, Part, Sketcher
    before = set(sys.modules)
    # The runtime also changes the import machinery as it starts: the build's Mod folders on sys.path, an alias
    # finder on sys.meta_path, the path importer cache, and sys.excepthook.
    state = {"path": list(sys.path), "meta_path": list(sys.meta_path), "path_hooks": list(sys.path_hooks)}
    cache, hook = dict(sys.path_importer_cache), sys.excepthook

    def restore():
        for name, items in state.items():
            getattr(sys, name)[:] = items
        sys.path_importer_cache.clear()
        sys.path_importer_cache.update(cache)
        sys.excepthook = hook

    unittest.addModuleCleanup(restore)
    if _BIN_DIR.exists() and str(_BIN_DIR) not in sys.path:
        # Not at import: with the build's bin on sys.path every later `import FoamApp` (the *_native modules'
        # native_foamcad() probe) loads the native runtime into the plain-CPython suite.
        sys.path.insert(0, str(_BIN_DIR))
    environment = mock.patch.dict(os.environ)
    environment.start()
    unittest.addModuleCleanup(environment.stop)
    unittest.addModuleCleanup(lambda: [sys.modules.pop(n) for n in set(sys.modules) - before])
    # BUG-3512: starting the runtime runs FoamCAD's Init.py, which installs its document observers into whatever
    # foamcad modules are loaded (merge_observer._INSTANCE, ...). Into the suite's own copies, that left a real
    # MergeFrameObserver installed for every later plain-CPython module: test_w7x16_rows then reached
    # FoamApp.getActiveTransaction on its stand-in. The runtime starts on copies of its own, dropped afterwards.
    suite_copies = {n: m for n, m in sys.modules.items() if n == "foamcad" or n.startswith("foamcad.")}
    for name in suite_copies:
        del sys.modules[name]
    try:
        import FoamApp
        import Part
        import Sketcher
    except ImportError:
        raise unittest.SkipTest("FoamCAD native modules required")
    finally:
        for name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
            del sys.modules[name]
        sys.modules.update(suite_copies)


class TestSketchSurfaceAutoProcess(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("TestSketchSurfaceDoc")
        # The native runtime can import its staged FoamCAD copy as part of
        # FoamCAD startup.  This test qualifies the checkout under test, so
        # replace only FoamCAD modules after the native bindings are loaded.
        # Put the purged modules back afterwards: later tests patch classes
        # they imported before this one ran.
        saved = {name: module for name, module in sys.modules.items()
                 if name == "foamcad" or name.startswith("foamcad.")}
        self.addCleanup(self._restore_foamcad, saved)
        for module_name in saved:
            del sys.modules[module_name]
        module_dir = str(_MODULE_DIR)
        while module_dir in sys.path:
            sys.path.remove(module_dir)
        sys.path.insert(0, module_dir)
        from foamcad.cad.sketch_surface import auto_process_sketch
        self.auto_process = auto_process_sketch

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    @staticmethod
    def _restore_foamcad(saved):
        for name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
            del sys.modules[name]
        sys.modules.update(saved)

    def test_missing_sketch_returns_none(self):
        self.assertIsNone(self.auto_process(self.doc, "NonExistent"))

    def test_open_sketch_returns_none(self):
        sk = self.doc.addObject("Sketcher::SketchObject", "OpenSk")
        self.doc.recompute()
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(10, 0, 0)), False)
        self.doc.recompute()
        self.assertIsNone(self.auto_process(self.doc, "OpenSk"))

    def _regions(self, name, extra):
        """(areas largest first, lines left out) of a 10 mm square with `extra` lines."""
        left_out = []
        result = self.auto_process(self.doc, self._square_with(name, extra).Name, left_out)
        self.assertIsNotNone(result)
        self.assertTrue(result["object"].Shape.isValid())
        return [round(face.Area, 3) for face in result["object"].Shape.Faces], left_out

    def test_loose_lines_do_not_stop_the_closed_area(self):
        """PLAN-032 D3 (BUG-4663): the areas are made and the lines that bound none are named."""
        line = lambda a, b: Part.LineSegment(FoamApp.Vector(*a, 0), FoamApp.Vector(*b, 0))  # noqa: E731
        self.assertEqual(self._regions("StubSk", [line((10, 10), (20, 15))]), ([100.0], ["Edge5"]))
        self.assertEqual(self._regions("InsideSk", [line((10, 5), (6, 5))]), ([100.0], ["Edge5"]))
        arc = Part.ArcOfCircle(Part.Circle(FoamApp.Vector(30, 5, 0), FoamApp.Vector(0, 0, 1), 3), 0.0, 3.0)
        self.assertEqual(self._regions("ArcSk", [arc]), ([100.0], ["Edge5"]))
        self.assertEqual(self._regions("PolySk", [line((20, 0), (25, 0)), line((25, 0), (25, 5))]),
                         ([100.0], ["Edge5", "Edge6"]))

    def test_a_line_clear_of_the_loop_is_named_too(self):
        """A revolve axis beside the profile, or a line inside it that touches nothing, bounds no area."""
        line = lambda a, b: Part.LineSegment(FoamApp.Vector(*a, 0), FoamApp.Vector(*b, 0))  # noqa: E731
        self.assertEqual(self._regions("BesideSk", [line((20, 0), (20, 10))]), ([100.0], ["Edge5"]))
        self.assertEqual(self._regions("WithinSk", [line((3, 3), (6, 6))]), ([100.0], ["Edge5"]))

    def test_a_rectangle_drawn_on_a_corner_gives_both_areas(self):
        """BUG-4694: a small rectangle on a corner of the square puts lines over each other; the sketch's wire ran
        along both and crossed itself, and no surface was made."""
        line = lambda a, b: Part.LineSegment(FoamApp.Vector(*a, 0), FoamApp.Vector(*b, 0))  # noqa: E731
        corner = [line((0, 0), (2, 0)), line((2, 0), (2, 2)), line((2, 2), (0, 2)), line((0, 2), (0, 0))]
        self.assertEqual(self._regions("CornerBoxSk", corner), ([96.0, 4.0], []))

    def test_a_line_right_across_splits_the_area(self):
        line = lambda a, b: Part.LineSegment(FoamApp.Vector(*a, 0), FoamApp.Vector(*b, 0))  # noqa: E731
        self.assertEqual(self._regions("AcrossSk", [line((4, -5), (4, 15))]), ([60.0, 40.0], []))
        self.assertEqual(self._regions("CornerSk", [line((0, 0), (10, 10))]), ([50.0, 50.0], []))

    def test_crossing_line_splits_a_circle_in_a_ring(self):
        sketch = self.doc.addObject("Sketcher::SketchObject", "RingSk")
        for radius in (10, 4):
            sketch.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), radius), False)
        sketch.addGeometry(Part.LineSegment(FoamApp.Vector(-2, 0, 0), FoamApp.Vector(2, 0, 0)), False)
        sketch.addGeometry(Part.LineSegment(FoamApp.Vector(4, 0, 0), FoamApp.Vector(10, 0, 0)), False)
        sketch.Placement = FoamApp.Placement(FoamApp.Vector(5, 6, 7), FoamApp.Rotation(FoamApp.Vector(1, 1, 0), 50))
        self.doc.recompute()
        left_out = []
        result = self.auto_process(self.doc, "RingSk", left_out)
        faces = result["object"].Shape.Faces
        self.assertEqual([round(f.Area, 2) for f in faces], [263.89, 50.27])
        self.assertEqual(left_out, ["Edge3", "Edge4"])  # a line inside the disc, and one that only joins the circles
        normal = sketch.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        self.assertTrue(all(f.normalAt(0, 0).dot(normal) > 0.99 for f in faces))

    def _square_with(self, name, extra, construction=False, x0=0.0):
        sk = self.doc.addObject("Sketcher::SketchObject", name)
        corners = [(x0, 0), (x0 + 10, 0), (x0 + 10, 10), (x0, 10)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            sk.addGeometry(Part.LineSegment(FoamApp.Vector(*a, 0), FoamApp.Vector(*b, 0)), False)
        for geometry in extra:
            sk.addGeometry(geometry, construction)
        self.doc.recompute()
        return sk

    def test_axis_line_beside_the_profile_leaves_one_region(self):
        """REGION.SYNC: a revolve axis drawn next to the profile is not an open loop."""
        axis = Part.LineSegment(FoamApp.Vector(-5, -5, 0), FoamApp.Vector(-5, 20, 0))
        for construction in (False, True):
            with self.subTest(construction=construction):
                name = "AxisSk%d" % construction
                self._square_with(name, [axis], construction)
                result = self.auto_process(self.doc, name)
                self.assertIsNotNone(result)
                self.assertEqual(result["kind"], "surface")
                self.assertEqual(len(result["object"].Shape.Faces), 1)
                self.assertAlmostEqual(result["object"].Shape.Faces[0].Area, 100.0, places=3)

    def test_the_outermost_new_area_is_selected_on_a_body(self):
        """BUG-4662: with two concentric circles on a face the ring is selected, not the whole body."""
        box = self.doc.addObject("Part::Box", "PickBox")
        box.Length, box.Width, box.Height = 50.0, 40.0, 25.0
        self.doc.recompute()
        top = next(i for i, f in enumerate(box.Shape.Faces, 1) if abs(f.CenterOfMass.z - 25.0) < 1e-4)
        sketch = self.doc.addObject("Sketcher::SketchObject", "PickSk")
        sketch.AttachmentSupport = [(box, (f"Face{top}",))]
        sketch.MapMode = "FlatFace"
        for radius in (10, 4):
            sketch.addGeometry(Part.Circle(FoamApp.Vector(25, 20, 0), FoamApp.Vector(0, 0, 1), radius), False)
        self.doc.recompute()
        result = self.auto_process(self.doc, "PickSk")
        self.assertEqual(len(result["object"].Shape.Faces), 8)
        face = result["object"].Shape.getElement(result["subelement"])
        self.assertAlmostEqual(face.Area, 263.894, places=2)
        self.assertAlmostEqual(face.CenterOfMass.z, 25.0, places=4)

    def test_axis_line_beside_an_imprint_profile_is_not_imprinted(self):
        box = self.doc.addObject("Part::Box", "Box")
        box.Length, box.Width, box.Height = 50.0, 40.0, 25.0
        self.doc.recompute()
        top = next(i for i, f in enumerate(box.Shape.Faces, 1) if abs(f.CenterOfMass.z - 25.0) < 1e-4)
        sk = self.doc.addObject("Sketcher::SketchObject", "AxisFaceSk")
        sk.AttachmentSupport = [(box, (f"Face{top}",))]
        sk.MapMode = "FlatFace"
        corners = [(10, 10), (20, 10), (20, 20), (10, 20)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            sk.addGeometry(Part.LineSegment(FoamApp.Vector(*a, 0), FoamApp.Vector(*b, 0)), False)
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(30, 5, 0), FoamApp.Vector(30, 35, 0)), False)
        self.doc.recompute()
        result = self.auto_process(self.doc, "AxisFaceSk")
        self.assertIsNotNone(result)
        self.assertEqual(result["kind"], "imprint")
        self.assertEqual(len(result["object"].Shape.Faces), 7)
        self.assertEqual(len(result["object"].Shape.Edges), 16)
        self.assertAlmostEqual(result["object"].Shape.Volume, box.Shape.Volume, places=3)

    def test_standalone_closed_sketch_creates_surface(self):
        sk = self.doc.addObject("Sketcher::SketchObject", "ClosedSk")
        self.doc.recompute()
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(20, 0, 0)), False)
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(20, 0, 0), FoamApp.Vector(20, 10, 0)), False)
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(20, 10, 0), FoamApp.Vector(0, 10, 0)), False)
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(0, 10, 0), FoamApp.Vector(0, 0, 0)), False)
        self.doc.recompute()

        result = self.auto_process(self.doc, "ClosedSk")
        self.assertIsNotNone(result)
        self.assertEqual(result["kind"], "surface")
        self.assertEqual(result["object"].Name, "ClosedSk_Surface")
        self.assertEqual(result["subelement"], "Face1")
        self.assertEqual(len(result["object"].Shape.Faces), 1)
        self.assertAlmostEqual(result["object"].Shape.Faces[0].Area, 200.0, places=3)

        # A second native edit-completion notification updates the same linked
        # object; it must not create another surface in the model tree.
        repeated = self.auto_process(self.doc, "ClosedSk")
        self.assertEqual(repeated["object"].Name, result["object"].Name)
        surfaces = [obj for obj in self.doc.Objects if getattr(obj, "SourceSketch", None) == sk]
        self.assertEqual(len(surfaces), 1)
        self.assertEqual(surfaces[0].SourceSketch.Name, "ClosedSk")

        # Derived output is a native recomputable feature, not a frozen face.
        before = result["object"].Shape.CenterOfMass
        sk.Placement.Base = FoamApp.Vector(30, 0, 0)
        self.doc.recompute()
        after = result["object"].Shape.CenterOfMass
        self.assertAlmostEqual(after.x - before.x, 30.0, places=3)

    def test_supported_sketch_imprints_solid_face(self):
        box = self.doc.addObject("Part::Box", "Box")
        box.Length = 50.0
        box.Width = 40.0
        box.Height = 25.0
        self.doc.recompute()

        # Find top face (z=25)
        top_idx = None
        for i, f in enumerate(box.Shape.Faces, 1):
            if abs(f.CenterOfMass.z - 25.0) < 1e-4:
                top_idx = i
                break
        self.assertIsNotNone(top_idx)

        sk = self.doc.addObject("Sketcher::SketchObject", "FaceSk")
        sk.AttachmentSupport = [(box, (f"Face{top_idx}",))]
        sk.MapMode = "FlatFace"
        self.doc.recompute()

        # Add 10x10 closed square on the face
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(10, 10, 0), FoamApp.Vector(20, 10, 0)), False)
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(20, 10, 0), FoamApp.Vector(20, 20, 0)), False)
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(20, 20, 0), FoamApp.Vector(10, 20, 0)), False)
        sk.addGeometry(Part.LineSegment(FoamApp.Vector(10, 20, 0), FoamApp.Vector(10, 10, 0)), False)
        self.doc.recompute()

        result = self.auto_process(self.doc, "FaceSk")
        self.assertIsNotNone(result)
        self.assertEqual(result["kind"], "imprint")
        self.assertEqual(result["object"].Name, "Box_Imprint")
        self.assertTrue(result["subelement"].startswith("Face"))

        # Check that top face was split: total faces increased from 6 to 7
        self.assertEqual(len(result["object"].Shape.Faces), 7)
        self.assertAlmostEqual(result["object"].Shape.Volume, box.Shape.Volume, places=3)
        self.assertEqual(result["object"].Base.Name, "Box")
        self.assertEqual(result["object"].Tool.Name, "FaceSk")

        repeated = self.auto_process(self.doc, "FaceSk")
        self.assertEqual(repeated["object"].Name, result["object"].Name)
        imprints = [obj for obj in self.doc.Objects if getattr(obj, "SourceSketch", None) == sk]
        self.assertEqual(len(imprints), 1)

    def test_standalone_annular_sketch_preserves_hole(self):
        import math
        sk = self.doc.addObject("Sketcher::SketchObject", "AnnularSk")
        self.doc.recompute()
        sk.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 20), False)
        sk.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 10), False)
        self.doc.recompute()

        result = self.auto_process(self.doc, "AnnularSk")
        self.assertIsNotNone(result)
        self.assertEqual(result["kind"], "surface")
        face = result["object"].Shape.Faces[0]
        expected_area = math.pi * (20**2 - 10**2)
        self.assertAlmostEqual(face.Area, expected_area, places=2)
        self.assertEqual(len(face.Wires), 2)
        self.assertEqual(result["object"].SourceSketch.Name, "AnnularSk")

    def test_standalone_nested_loops_keep_the_inner_disk_region(self):
        # TI-C-006: Bullseye alone drops the disk inside the hole.
        import math
        sk = self.doc.addObject("Sketcher::SketchObject", "NestedSk")
        for start, end in (((-20, -20), (20, -20)), ((20, -20), (20, 20)),
                           ((20, 20), (-20, 20)), ((-20, 20), (-20, -20))):
            sk.addGeometry(
                Part.LineSegment(FoamApp.Vector(*start, 0), FoamApp.Vector(*end, 0)),
                False,
            )
        sk.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 10), False)
        self.doc.recompute()

        result = self.auto_process(self.doc, "NestedSk")
        faces = result["object"].Shape.Faces
        self.assertEqual(len(faces), 2)
        self.assertAlmostEqual(faces[0].Area, 1600 - math.pi * 100, places=2)
        self.assertEqual(len(faces[0].Wires), 2)
        self.assertAlmostEqual(faces[1].Area, math.pi * 100, places=2)
        self.assertGreater(faces[1].normalAt(0, 0).dot(faces[0].normalAt(0, 0)), 0.99)

    def test_crossing_loops_are_split_at_their_intersections(self):
        # BUG-3583: a plate and a circle crossing its edge gave two whole, overlapping regions.
        import math
        sk = self.doc.addObject("Sketcher::SketchObject", "CrossSk")
        for start, end in (((0, 0), (40, 0)), ((40, 0), (40, 10)), ((40, 10), (0, 10)), ((0, 10), (0, 0))):
            sk.addGeometry(Part.LineSegment(FoamApp.Vector(*start, 0), FoamApp.Vector(*end, 0)), False)
        sk.addGeometry(Part.Circle(FoamApp.Vector(40, 5, 0), FoamApp.Vector(0, 0, 1), 5), False)
        self.doc.recompute()

        faces = self.auto_process(self.doc, "CrossSk")["object"].Shape.Faces
        half = math.pi * 25 / 2
        self.assertEqual(len(faces), 3)
        self.assertAlmostEqual(faces[0].Area, 400 - half, places=2)
        self.assertAlmostEqual(faces[1].Area, half, places=2)
        self.assertAlmostEqual(faces[2].Area, half, places=2)
        self.assertAlmostEqual(sum(face.Area for face in faces), 400 + half, places=2)  # no double count
        for face in faces[1:]:
            self.assertGreater(face.normalAt(0, 0).dot(faces[0].normalAt(0, 0)), 0.99)

    def test_region_sync_is_registered_and_tracks_create_then_update(self):
        sk = self.doc.addObject("Sketcher::SketchObject", "SyncSk")
        for start, end in (((0, 0), (10, 0)), ((10, 0), (10, 10)),
                           ((10, 10), (0, 10)), ((0, 10), (0, 0))):
            sk.addGeometry(
                Part.LineSegment(FoamApp.Vector(*start, 0), FoamApp.Vector(*end, 0)),
                False,
            )
        self.doc.recompute()

        from foamcad.cad import register_all
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Actor, Command, Facade, Source
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable

        facade = Facade(
            graph=RevisionGraph(), regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(), document=self.doc,
        )
        register_all(facade)
        first = facade.execute(Command(
            command_id="CAD.SKETCH.REGION.SYNC", actor=Actor.USER,
            source=Source.GUI, expected_revision=facade.head,
            idempotency_key="sketch-region-create", params={"source": "SyncSk"},
        ))
        self.assertTrue(first.succeeded, first.message)
        self.assertEqual([item.identifier for item in first.created], ["SyncSk_Surface"])

        second = facade.execute(Command(
            command_id="CAD.SKETCH.REGION.SYNC", actor=Actor.USER,
            source=Source.GUI, expected_revision=facade.head,
            idempotency_key="sketch-region-update", params={"source": "SyncSk"},
        ))
        self.assertTrue(second.succeeded, second.message)
        # BUG-3737/3971 (R739): a sync of an unchanged sketch is a D20 no-change, so leaving a sketch with no
        # edit adds no undo step; it still names the region for the selection hand-over.
        self.assertEqual(list(second.modified), [])
        kinds = [item.kind for item in second.artifacts]
        self.assertIn("no_change", kinds)
        self.assertIn("sketch_region_sync", kinds)
        sk.addGeometry(Part.Circle(FoamApp.Vector(5, 5, 0), FoamApp.Vector(0, 0, 1), 2.0), False)  # a hole: an edit
        sk.recompute()
        third = facade.execute(Command(
            command_id="CAD.SKETCH.REGION.SYNC", actor=Actor.USER,
            source=Source.GUI, expected_revision=facade.head,
            idempotency_key="sketch-region-edit", params={"source": "SyncSk"},
        ))
        self.assertTrue(third.succeeded, third.message)
        self.assertEqual([item.identifier for item in third.modified], ["SyncSk_Surface"])

    def test_sketch_support_reference_accepts_matching_gui_payload(self):
        from foamcad.cad import register_all
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Actor, Command, Facade, Source, Quantity
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable

        facade = Facade(
            graph=RevisionGraph(), regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(), document=self.doc,
        )
        register_all(facade)
        made = facade.execute(Command(
            command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER,
            source=Source.GUI, expected_revision=facade.head,
            idempotency_key="support-reference-box",
            params={"kind": "box", "name": "Support", "length": Quantity(20, "mm"),
                    "width": Quantity(10, "mm"), "height": Quantity(5, "mm")},
        ))
        self.assertTrue(made.succeeded, made.message)
        support = self.doc.getObject(made.created[0].identifier)
        result = facade.execute(Command(
            command_id="CAD.SKETCH.CREATE", actor=Actor.USER,
            source=Source.GUI, expected_revision=facade.head,
            idempotency_key="support-reference-sketch",
            params={
                "support": support.Name,
                "support_face": 6,
                "support_ref": {
                    "schema": "foamcad.support-reference.v1",
                    "document": self.doc.Name,
                    "object": support.Name,
                    "subelement": "Face6",
                },
            },
        ))
        self.assertTrue(result.succeeded, result.message)
        sketch = self.doc.getObject(result.created[0].identifier)
        self.assertEqual(sketch.MapMode, "FlatFace")

    def test_sketch_support_reference_rejects_wrong_document_before_mutation(self):
        from foamcad.cad import register_all
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Actor, Command, Facade, Source
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable

        facade = Facade(
            graph=RevisionGraph(), regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(), document=self.doc,
        )
        register_all(facade)
        result = facade.execute(Command(
            command_id="CAD.SKETCH.CREATE", actor=Actor.USER,
            source=Source.GUI, expected_revision=facade.head,
            idempotency_key="wrong-support-document",
            params={"support_ref": {"schema": "foamcad.support-reference.v1",
                    "document": "OtherDocument", "object": "Box", "subelement": "Face1"}},
        ))
        self.assertFalse(result.succeeded)
        self.assertFalse(self.doc.Objects)

    def test_datum_support_reference_uses_the_same_resolver(self):
        from foamcad.cad import register_all
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Actor, Command, Facade, Source
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable

        plane = self.doc.addObject("Part::Plane", "SupportPlane")
        self.doc.recompute()
        facade = Facade(
            graph=RevisionGraph(), regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(), document=self.doc,
        )
        register_all(facade)
        result = facade.execute(Command(
            command_id="CAD.DATUM.CREATE", actor=Actor.USER,
            source=Source.GUI, expected_revision=facade.head,
            idempotency_key="datum-support-reference",
            params={"support_ref": {"schema": "foamcad.support-reference.v1",
                    "document": self.doc.Name, "object": plane.Name, "subelement": ""}},
        ))
        self.assertTrue(result.succeeded, result.message)
        datum = self.doc.getObject(result.created[0].identifier)
        self.assertEqual(datum.MapMode, "ObjectXY")


if __name__ == "__main__":
    unittest.main()
