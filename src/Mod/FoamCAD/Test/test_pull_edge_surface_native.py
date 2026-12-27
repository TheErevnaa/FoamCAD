# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 (owner): Pull on an edge of a body can make a separate surface (Action Surface).

The directions the card offers (``pick_anchor.edge_pull_directions``) lead away from the body; the request runs
through CAD.SURFACE.PROFILE, leaves the body as it is, and the surface follows its edge, in a placed Body, a turned
part and an assembly's copy as well.
"""
import sys
import types
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from foamcad.facade.envelope import Quantity  # noqa: E402 - class bodies below use it

    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest`
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp  # noqa: E402
    import Part  # noqa: E402

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for _name in tuple(sys.modules):
            if _name == 'foamcad' or _name.startswith('foamcad.'):
                del sys.modules[_name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree is loaded
    from foamcad.agent.discovery import register_families  # noqa: E402
    from foamcad.cad import pick_anchor  # noqa: E402
    from foamcad.cad.partdesign import to_world  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
    from foamcad.facade.preview import geometry_preview  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402
    from _module_stubs import ModuleStubs  # noqa: E402

    _STUBS = ModuleStubs({'FoamGui': types.ModuleType('FoamGui')})
    with _STUBS:
        from Gui import commands, manipulator, open_part  # noqa: E402,F401

    V = FoamApp.Vector
    TURNED = FoamApp.Rotation(V(1, 0, 0), 90)


def edge_at(shape, *centre):
    """The number of the edge of ``shape`` whose middle is at ``centre``."""
    found = [i for i, e in enumerate(shape.Edges, 1) if (e.CenterOfMass - V(*centre)).Length < 1e-6]
    assert len(found) == 1, found
    return found[0]


class DirectionTests(unittest.TestCase):
    def ways(self, shape, edges, view=None):
        choices, best = pick_anchor.edge_pull_directions(shape, edges, view)
        self.assertIn(best, choices)
        for way in choices.values():
            self.assertAlmostEqual(way.Length, 1.0, places=9)
        return choices, best

    def close(self, way, *expected):
        self.assertLess((way - V(*expected)).Length, 1e-6, way)

    def test_a_straight_edge_offers_its_faces_and_starts_upright(self):
        box = Part.makeBox(10, 20, 30)
        choices, best = self.ways(box, [edge_at(box, 5, 0, 30)])
        normals = [way for label, way in choices.items() if label.endswith(" normal")]
        self.assertEqual(sorted(tuple(round(c) for c in way) for way in normals), [(0, -1, 0), (0, 0, 1)])
        self.close(choices[best], 0, 0, 1)
        self.close(choices["Y"], 0, -1, 0)  # away from the body, never through it
        self.assertNotIn("X", choices)  # the edge lies along X: nothing to sweep
        choices, best = self.ways(box, [edge_at(box, 5, 0, 0)])  # the bottom edge: out of the front, not down
        self.close(choices[best], 0, -1, 0)
        self.close(choices["Z"], 0, 0, -1)

    def test_the_first_direction_is_not_along_the_view(self):
        box = Part.makeBox(10, 20, 30)
        choices, best = self.ways(box, [edge_at(box, 5, 0, 30)], V(0, 0, -1))
        self.close(choices[best], 0, -1, 0)

    def test_the_rim_of_a_cylinder_goes_along_the_axis_off_the_body(self):
        cylinder = Part.makeCylinder(5, 10)
        for z, up in ((10, 1), (0, -1)):
            choices, best = self.ways(cylinder, [edge_at(cylinder, 0, 0, z)])
            self.assertEqual(best, "Curve normal")
            self.close(choices[best], 0, 0, up)

    def test_the_edge_of_a_hole_leaves_the_plate(self):
        plate = Part.makeBox(20, 20, 5).cut(Part.makeCylinder(4, 5, V(10, 10, 0)))
        for z, up in ((5, 1), (0, -1)):
            circle = next(i for i, e in enumerate(plate.Edges, 1) if e.Curve.TypeId == "Part::GeomCircle"
                          and abs(e.CenterOfMass.z - z) < 1e-6)
            choices, best = self.ways(plate, [circle])
            self.close(choices[best], 0, 0, up)

    def test_an_inner_corner_starts_between_its_faces(self):
        step = Part.makeBox(20, 10, 20).cut(Part.makeBox(10, 10, 10, V(10, 0, 10)))
        choices, best = self.ways(step, [edge_at(step, 10, 5, 10)])
        self.assertEqual(best, "Between the faces")
        self.close(choices[best], 0.5 ** 0.5, 0, 0.5 ** 0.5)

    def test_the_border_of_a_sheet_goes_on_along_it(self):
        sheet = Part.makePlane(10, 10)
        choices, best = self.ways(sheet, [edge_at(sheet, 5, 0, 0)])
        self.assertEqual(best, "Along the face")
        self.close(choices[best], 0, -1, 0)
        self.close(choices["Face1 normal"], 0, 0, 1)

    def test_a_chain_in_a_plane_takes_the_plane_normal(self):
        box = Part.makeBox(10, 20, 30)
        choices, best = self.ways(box, [edge_at(box, 5, 0, 30), edge_at(box, 10, 10, 30)])
        self.assertEqual(best, "Curve normal")
        self.close(choices[best], 0, 0, 1)


class ModelTestCase(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("EdgeSurface" + uuid4().hex[:6])
        self.addCleanup(lambda: FoamApp.closeDocument(self.doc.Name))
        self.doc.UndoMode = 1
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                             document=self.doc)
        register_families(self.facade)

    def pull(self, obj, edges, path=None, size=10.0, **values):
        """What Done does with Action Surface: the new object, its shape in world coordinates and the way used."""
        source, shape = commands.edge_surface_source(obj, edges, path)
        self.assertIsNotNone(source)
        choices, best = pick_anchor.edge_pull_directions(shape, edges)
        vector = choices[values.pop("direction", best)]

        def dispatch(operation, **params):
            return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head, uuid4().hex,
                                               params))

        before = {o.Name for o in self.doc.Objects}
        result = commands.run_curve_pull(source, edges, dict(values, surface_distance=Quantity(size, "mm")), vector,
                                         dispatch, "surface_distance")
        self.assertTrue(result.succeeded, result.message)
        (made,) = [o for o in self.doc.Objects if o.Name not in before]
        self.assertFalse(made.Shape.Solids)
        return made, to_world(made, made.Shape), vector

    def box(self, obj, *expected):
        found = obj.BoundBox
        for a, b in zip((found.XMin, found.YMin, found.ZMin, found.XMax, found.YMax, found.ZMax), expected):
            self.assertAlmostEqual(a, b, places=5, msg=str(found))

    def padded_circle(self, placement, holder=None):
        body = self.doc.addObject("PartDesign::Body", "Body")
        if holder is not None:
            holder.addObject(body)
        body.Placement = placement
        sketch = body.newObject("Sketcher::SketchObject", "Sketch")
        sketch.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 5), False)
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile, pad.Length = sketch, 10
        self.doc.recompute()
        return body, pad


class EdgeSurfaceTests(ModelTestCase):
    def test_a_box_edge_makes_a_separate_surface_that_follows(self):
        box = self.doc.addObject("Part::Box", "Box")
        self.doc.recompute()
        edge = edge_at(box.Shape, 5, 0, 10)
        made, shape, _ = self.pull(box, [edge])
        self.box(shape, 0, 0, 10, 10, 0, 20)
        self.assertAlmostEqual(box.Shape.Volume, 1000.0, places=6)
        self.assertEqual(len(box.Shape.Faces), 6)
        box.Height = 25  # the body changes: the surface stays on its edge
        self.doc.recompute()
        self.box(made.Shape, 0, 0, 25, 10, 0, 35)

    def test_negative_and_both_sides(self):
        box = self.doc.addObject("Part::Box", "Box")
        self.doc.recompute()
        edge = edge_at(box.Shape, 5, 0, 10)
        self.box(self.pull(box, [edge], size=-4.0)[1], 0, 0, 6, 10, 0, 10)
        self.box(self.pull(box, [edge], size=4.0, symmetric=True, direction="Y")[1], 0, -4, 10, 10, 4, 10)

    def test_a_chain_makes_one_surface(self):
        box = self.doc.addObject("Part::Box", "Box")
        self.doc.recompute()
        made, shape, _ = self.pull(box, [edge_at(box.Shape, 5, 0, 10), edge_at(box.Shape, 10, 5, 10)])
        self.assertEqual((shape.ShapeType, len(shape.Faces)), ("Shell", 2))

    def test_the_rim_of_a_padded_circle(self):
        body, pad = self.padded_circle(FoamApp.Placement(V(100, 0, 0), TURNED))
        rim = edge_at(pad.Shape, 0, 0, 10)
        source, _ = commands.edge_surface_source(pad, [rim])
        self.assertIs(source, body)  # the pick resolves to the Pad; the surface is made outside the Body
        made, shape, way = self.pull(pad, [rim])
        self.assertLess((way - V(0, -1, 0)).Length, 1e-6)
        self.assertIsNone(made.getParentGeoFeatureGroup())
        self.box(shape, 95, -20, -5, 105, -10, 5)
        self.assertEqual(shape.Faces[0].Surface.TypeId, "Part::GeomCylinder")
        pad.Length = 15
        self.doc.recompute()
        self.box(made.Shape, 95, -25, -5, 105, -15, 5)

    def test_in_a_turned_part(self):
        part = self.doc.addObject("App::Part", "Part")
        part.Placement = FoamApp.Placement(V(0, 100, 0), TURNED)
        box = self.doc.addObject("Part::Box", "Box")
        part.addObject(box)
        self.doc.recompute()
        made, shape, _ = self.pull(box, [edge_at(box.Shape, 5, 0, 10)], direction="Z")
        self.assertIs(made.getParentGeoFeatureGroup(), part)
        world = to_world(box, box.Shape)
        self.box(world, 0, 90, 0, 10, 100, 10)
        self.box(shape, 0, 90, -10, 10, 90, 0)  # that edge is at the world bottom: down is away from the body

    def test_the_line_card_in_a_turned_part(self):
        """The open curve's card sent its world axis as the part's own."""
        part = self.doc.addObject("App::Part", "Part")
        part.Placement = FoamApp.Placement(V(0, 0, 0), TURNED)
        line = self.doc.addObject("Part::Feature", "Line")
        line.Shape = Part.LineSegment(V(0, 0, 0), V(30, 0, 0)).toShape()
        part.addObject(line)
        self.doc.recompute()

        def dispatch(operation, **params):
            return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head, uuid4().hex,
                                               params))

        way = commands.curve_pull_vector(line, to_world(line, line.Shape), "Z")
        result = commands.run_curve_pull(line, [], {"distance": Quantity(10.0, "mm"), "name": "Wall"}, way, dispatch)
        self.assertTrue(result.succeeded, result.message)
        wall = self.doc.getObject("Wall")
        self.box(to_world(wall, wall.Shape), 0, 0, 0, 30, 0, 10)

    def test_a_linked_copy_gets_its_surface_where_it_stands(self):
        box = self.doc.addObject("Part::Box", "Box")
        assembly = self.doc.addObject("Assembly::AssemblyObject", "Assembly")
        link = assembly.newObject("App::Link", "Link")
        link.LinkedObject = box
        link.Placement.Base = V(50, 0, 0)
        assembly.Placement = FoamApp.Placement(V(0, 0, 100), TURNED)
        self.doc.recompute()
        edge = edge_at(box.Shape, 5, 0, 10)
        made, shape, _ = self.pull(box, [edge], (assembly, "Link.Edge%d" % edge))
        self.assertIs(made.Profile[0][0], link)
        self.assertIs(made.getParentGeoFeatureGroup(), assembly)
        on = to_world(link, link.Shape).Edges[edge - 1]
        self.assertLess(shape.distToShape(on)[0], 1e-6)
        self.assertAlmostEqual(shape.common(on).Length, 10.0, places=5)

    def test_a_copy_inside_a_copy_is_refused(self):
        box = self.doc.addObject("Part::Box", "Box")
        part = self.doc.addObject("App::Part", "Part")
        inner = part.newObject("App::Link", "Inner")
        inner.LinkedObject = box
        outer = self.doc.addObject("App::Link", "Outer")
        outer.LinkedObject = part
        outer.Placement.Base = V(0, 0, 50)
        self.doc.recompute()
        self.assertEqual(commands.edge_surface_source(box, [1], (outer, "Inner.Edge1")), (None, None))


class SketchInABodyTests(ModelTestCase):
    """BUG-4987: an open sketch held in a Body, pulled as a curve: the surface stood at the origin."""

    def line(self, body_placement, part_placement=None, sketch_placement=None):
        """A Body with an open sketch: a line of 10 along the sketch's X."""
        self.body = self.doc.addObject("PartDesign::Body", "Body")
        self.part = None
        if part_placement is not None:
            self.part = self.doc.addObject("App::Part", "Part")
            self.part.Placement = part_placement
            self.part.addObject(self.body)
        self.body.Placement = body_placement
        sketch = self.body.newObject("Sketcher::SketchObject", "Sketch")
        sketch.Placement = sketch_placement or FoamApp.Placement()
        sketch.addGeometry(Part.LineSegment(V(0, 0, 0), V(10, 0, 0)), False)
        self.doc.recompute()
        return sketch

    def sweep(self, sketch, world_way):
        """The Pull card's request for the line (`commands.run_curve_pull`): the surface."""
        before = {o.Name for o in self.doc.Objects}

        def dispatch(operation, **params):
            return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head, uuid4().hex,
                                               params))

        result = commands.run_curve_pull(sketch, [], {"distance": Quantity(5.0, "mm")}, V(*world_way), dispatch)
        self.assertTrue(result.succeeded, result.message)
        (made,) = [o for o in self.doc.Objects if o.Name not in before]
        return made

    def stands(self, made, *expected):
        self.box(to_world(made, made.Shape), *expected)

    def test_it_stands_on_the_line_and_goes_with_the_body(self):
        made = self.sweep(self.line(FoamApp.Placement(V(100, 0, 0), TURNED)), (0, 0, 1))
        self.stands(made, 100, 0, 0, 110, 0, 5)
        self.body.Placement = FoamApp.Placement(V(200, 0, 0), TURNED)
        self.doc.recompute()
        self.stands(made, 200, 0, 0, 210, 0, 5)
        self.assertTrue(made.isValid())

    def test_the_sketch_plane_may_be_turned_too(self):
        made = self.sweep(self.line(FoamApp.Placement(V(100, 0, 0), FoamApp.Rotation()),
                                    sketch_placement=FoamApp.Placement(V(0, 0, 7), TURNED)), (0, 1, 0))
        self.stands(made, 100, 0, 7, 110, 5, 7)

    def test_in_a_body_of_a_moved_part_it_joins_the_part(self):
        made = self.sweep(self.line(FoamApp.Placement(V(100, 0, 0), TURNED),
                                    FoamApp.Placement(V(0, 50, 0), FoamApp.Rotation())), (0, 0, 1))
        self.assertIs(made.getParentGeoFeatureGroup(), self.part)
        self.stands(made, 100, 50, 0, 110, 50, 5)
        self.part.Placement = FoamApp.Placement(V(0, 60, 0), FoamApp.Rotation())
        self.body.Placement = FoamApp.Placement(V(200, 0, 0), TURNED)
        self.doc.recompute()
        self.stands(made, 200, 60, 0, 210, 60, 5)

    def test_a_body_at_the_origin_is_as_before(self):
        made = self.sweep(self.line(FoamApp.Placement()), (0, 0, 1))
        self.assertIsNone(made.getParentGeoFeatureGroup())
        self.stands(made, 0, 0, 0, 10, 0, 5)

    def test_a_surface_moved_by_hand_keeps_its_offset(self):
        made = self.sweep(self.line(FoamApp.Placement(V(100, 0, 0), FoamApp.Rotation())), (0, 0, 1))
        made.Placement.Base = V(100, 30, 0)
        self.doc.recompute()
        self.stands(made, 100, 30, 0, 110, 30, 5)
        self.body.Placement.Base = V(200, 0, 0)
        self.doc.recompute()
        self.stands(made, 200, 30, 0, 210, 30, 5)

    def test_a_feature_of_the_body_may_use_the_surface(self):
        made = self.sweep(self.line(FoamApp.Placement(V(100, 0, 0), FoamApp.Rotation())), (0, 0, 1))
        self.assertNotIn(self.body, made.OutListRecursive)  # a link back would close a loop

    def test_one_undo_takes_it_back(self):
        sketch = self.line(FoamApp.Placement(V(100, 0, 0), TURNED), FoamApp.Placement())
        before, undos = {o.Name for o in self.doc.Objects}, self.doc.UndoCount
        self.sweep(sketch, (0, 0, 1))
        self.assertEqual(self.doc.UndoCount, undos + 1)
        self.doc.undo()
        self.assertEqual({o.Name for o in self.doc.Objects}, before)


class PartPreviewTests(ModelTestCase):
    """BUG-4988: in an App::Part only what the command changes is drawn in the preview's colour."""

    def scene(self, kind="App::Part", nested=False):
        self.holder = holder = self.doc.addObject(kind, "Holder")
        holder.Placement = FoamApp.Placement(V(0, 0, 30), TURNED)
        if nested:
            holder = self.doc.addObject("App::Part", "Inside")
            self.holder.addObject(holder)
        a, b, hidden = (self.doc.addObject("Part::Box", n) for n in ("A", "B", "Hidden"))
        b.Placement.Base, hidden.Placement.Base = V(50, 0, 0), V(80, 0, 0)
        for obj in (a, b, hidden):
            holder.addObject(obj)
        link = holder.newObject("App::Link", "Copy")
        link.LinkedObject, link.Placement.Base = b, V(0, 50, 0)
        hidden.Visibility = False
        self.doc.recompute()
        return holder

    def drawn(self, operation, **params):
        """(names drawn in the preview's colour, names left as they are) by the preview of *operation*."""
        result = geometry_preview(self.facade, Command(operation, Actor.USER, Source.API, self.facade.head,
                                                       uuid4().hex, params))
        self.assertIn(str(result.status.value), ("PLANNED",), result.message)
        rows = [a.payload for a in result.artifacts if a.kind == "geometry-preview"]
        self.placed = {r["object"]: (round(r["placement"]["position"][2], 6), round(r["volume"], 6))  # z, volume
                       for r in rows if not r.get("unchanged")}
        return ([r["object"] for r in rows if not r.get("unchanged")],
                sorted(r["object"] for r in rows if r.get("unchanged")))

    SURFACE = dict(profile="A.Edge1", kind="extrude", direction=[1.0, 0.0, 0.0])

    def test_a_part_a_nested_part_and_an_assembly(self):
        for kind, nested in (("App::Part", False), ("App::Part", True), ("Assembly::AssemblyObject", False)):
            with self.subTest(kind=kind, nested=nested):
                self.scene(kind, nested)
                self.assertEqual(self.drawn("CAD.SURFACE.PROFILE", length=Quantity(5.0, "mm"), **self.SURFACE),
                                 (["ProfileSurface"], ["A", "B", "Copy"]))
                self.assertEqual(self.drawn("CAD.FILLET", base="A", edges=[1], radius=Quantity(1.0, "mm")),
                                 (["Fillet"], ["B", "Copy"]))
                for name in [o.Name for o in self.doc.Objects]:
                    if self.doc.getObject(name) is not None:
                        self.doc.removeObject(name)

    def test_a_copy_of_the_changed_body_is_drawn_with_it(self):
        self.scene()
        drawn, kept = self.drawn("CAD.FEATURE.SET", object="B", property="Length", value=Quantity(15.0, "mm"))
        self.assertEqual((sorted(drawn), kept), (["B", "Copy"], ["A"]))

    def test_a_hidden_part_stays_hidden(self):
        self.scene().Visibility = False
        self.assertEqual(self.drawn("CAD.FEATURE.SET", object="B", property="Length", value=Quantity(15.0, "mm")),
                         ([], []))


class LinkedCopyPreviewTests(PartPreviewTests):
    """BUG-4997: the same at the top level: a linked copy the command leaves alone keeps its look, and so does its
    source."""

    test_a_part_a_nested_part_and_an_assembly = test_a_hidden_part_stays_hidden = None

    ROUND = dict(edges=[1], radius=Quantity(1.0, "mm"))
    LONGER = dict(object="B", property="Length", value=Quantity(15.0, "mm"))

    def scene(self, copies=0):
        a, b = (self.doc.addObject("Part::Box", n) for n in ("A", "B"))
        b.Placement.Base = V(50, 0, 0)
        self.link = self.doc.addObject("App::Link", "Copy")
        self.link.LinkedObject, self.link.Placement.Base = b, V(0, 50, 0)
        self.link.ElementCount = copies
        self.doc.recompute()
        return b

    def test_an_unchanged_copy_and_its_source_keep_their_look(self):
        self.scene()
        self.assertEqual(self.drawn("CAD.FILLET", base="A", **self.ROUND), (["Fillet"], ["B", "Copy"]))
        drawn, kept = self.drawn("DIRECT.PULL.PLANAR", base="A", faces=[6], distance=Quantity(5.0, "mm"))
        self.assertEqual((drawn, kept), (["Pull"], ["A", "B", "Copy"]))

    def test_every_element_of_a_link_array(self):
        self.scene(copies=3)
        drawn, kept = self.drawn("CAD.FILLET", base="A", **self.ROUND)
        self.assertEqual((drawn, set(kept) >= {"B", "Copy"}), (["Fillet"], True), kept)

    def test_a_rounded_source_is_drawn_with_its_copy(self):
        self.scene()
        drawn, kept = self.drawn("CAD.FILLET", base="B", **self.ROUND)
        self.assertEqual((sorted(drawn), kept), (["Copy", "Fillet"], ["A"]))

    def test_a_hidden_source_is_not_drawn(self):
        self.scene().Visibility = False
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["Copy"], ["A"]))
        self.assertEqual(self.drawn("CAD.FILLET", base="A", **self.ROUND), (["Fillet"], ["Copy"]))


class HiddenPreviewTests(PartPreviewTests):
    """BUG-5004: outside a part, what is hidden stays hidden in the preview."""

    test_a_part_a_nested_part_and_an_assembly = test_a_hidden_part_stays_hidden = None
    test_a_copy_of_the_changed_body_is_drawn_with_it = None

    LONGER = dict(object="A", property="Length", value=Quantity(15.0, "mm"))

    def scene(self):
        a, b = (self.doc.addObject("Part::Box", n) for n in ("A", "B"))
        b.Placement.Base = V(5, 5, 5)
        return a, b

    def hide(self, *objects):
        self.doc.recompute()
        for obj in objects:
            obj.Visibility = False

    def test_a_hidden_copy(self):
        a, b = self.scene()
        copy = self.doc.addObject("App::Link", "Copy")
        copy.LinkedObject = a
        self.hide(copy)
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["A"], ["B"]))
        self.assertEqual(self.drawn("CAD.FILLET", base="A", edges=[1], radius=Quantity(1.0, "mm")), (["Fillet"], ["B"]))
        self.assertEqual(self.drawn("DIRECT.PULL.PLANAR", base="A", faces=[6], distance=Quantity(5.0, "mm")),
                         (["PullResult"], ["A", "B"]))  # it runs into B and joins it (BUG-5140)

    def test_a_hidden_body(self):
        a, b = self.scene()
        b.setExpression("Length", "<<A>>.Length")
        self.hide(b)
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["A"], []))
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **dict(self.LONGER, object="B", property="Height")), ([], ["A"]))
        self.assertEqual(self.drawn("CAD.ASSEMBLY.PLACE", target="B",
                                    position=[Quantity(v, "mm") for v in (0.0, 0.0, 9.0)]), ([], ["A"]))
        self.assertEqual(self.drawn("CAD.FILLET", base="B", edges=[1], radius=Quantity(1.0, "mm")),
                         (["Fillet"], ["A"]))  # the result is new and will be shown

    def test_a_hidden_result_does_not_stand_for_its_shown_inputs(self):
        a, b = self.scene()
        cut = self.doc.addObject("Part::Cut", "Cut")
        cut.Base, cut.Tool = a, b
        self.hide(cut)
        a.Visibility = b.Visibility = True
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["A"], ["B"]))

    def test_the_features_of_a_hidden_partdesign_body(self):
        body = self.doc.addObject("PartDesign::Body", "Body")
        body.newObject("PartDesign::AdditiveBox", "Block")
        self.hide(body)
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **dict(self.LONGER, object="Block")), ([], []))

    def test_a_hidden_mesh(self):
        import Mesh
        self.scene()
        mesh = self.doc.addObject("Mesh::Feature", "Mesh")
        mesh.Mesh = Mesh.createBox(5, 5, 5)
        self.hide(mesh)
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["A"], ["B"]))

    def test_a_hidden_sketch_is_drawn_by_its_own_edit_dimension(self):
        import Sketcher
        sketch = self.doc.addObject("PartDesign::Body", "Body").newObject("Sketcher::SketchObject", "Sketch")
        sketch.addGeometry(Part.LineSegment(V(0, 0, 0), V(10, 0, 0)), False)
        sketch.addConstraint(Sketcher.Constraint("Distance", 0, 10.0))
        self.hide(sketch)
        self.assertEqual(self.drawn("CAD.SKETCH.CONSTRAINT.SET", sketch="Sketch", constraint=0,
                                    value=Quantity(20.0, "mm"))[0], ["Sketch"])


class ExpressionPreviewTests(PartPreviewTests):
    """BUG-5009: a body that only takes a number from another one by an expression does not stand for it. BUG-5015:
    nor does a body that is only attached to it."""

    test_a_part_a_nested_part_and_an_assembly = test_a_hidden_part_stays_hidden = None
    test_a_copy_of_the_changed_body_is_drawn_with_it = None

    LONGER = HiddenPreviewTests.LONGER
    ROUND = dict(edges=[1], radius=Quantity(1.0, "mm"))

    def scene(self):
        a, b = (self.doc.addObject("Part::Box", n) for n in ("A", "B"))
        b.Placement.Base = V(20, 0, 0)
        b.setExpression("Length", "<<A>>.Length")
        self.doc.recompute()
        return a, b

    def test_both_bodies_stay_drawn(self):
        self.scene()
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["A", "B"], []))
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **dict(self.LONGER, object="B", property="Height")), (["B"], ["A"]))
        self.assertEqual(self.drawn("CAD.FILLET", base="B", **self.ROUND), (["Fillet"], ["A"]))
        self.assertEqual(self.drawn("DIRECT.PULL.PLANAR", base="B", faces=[6], distance=Quantity(5.0, "mm")),
                         (["Pull"], ["A", "B"]))

    def test_a_sketch_read_by_a_body_stays_drawn(self):
        a, b = self.scene()
        sketch = self.doc.addObject("Sketcher::SketchObject", "Sketch")
        sketch.addGeometry(Part.LineSegment(V(0, 0, 0), V(10, 0, 0)), False)
        b.setExpression("Width", "<<Sketch>>.Placement.Base.x + 4 mm")
        self.doc.recompute()
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["A", "B"], ["Sketch"]))

    def test_an_input_that_also_drives_a_number_is_still_replaced(self):
        a, b = self.scene()
        cut = self.doc.addObject("Part::Cut", "Cut")
        cut.Base, cut.Tool = a, b
        cut.setExpression("Placement.Base.z", "<<A>>.Height")
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["Cut"], []))
        fuse = self.doc.addObject("Part::MultiFuse", "Fuse")  # the inputs as a list
        fuse.Shapes = [self.doc.addObject("Part::Box", "C"), cut]
        fuse.setExpression("Placement.Base.z", "<<C>>.Height")
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["Fuse"], []))
        fillet = self.doc.addObject("Part::Fillet", "Round")  # a link with edges
        fillet.Base, fillet.Edges = fuse, [(1, 1.0, 1.0)]
        fillet.setExpression("Placement.Base.z", "<<Fuse>>.Placement.Base.z")
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["Round"], []))

    def attached(self):
        a, b = (self.doc.addObject("Part::Box", n) for n in ("A", "B"))
        b.AttachmentSupport, b.MapMode = [(a, "Face6")], "FlatFace"
        self.doc.recompute()
        return a, b

    def test_a_body_and_the_one_attached_to_it_stay_drawn(self):
        """BUG-5015: the attachment places B on A, it does not make B from A."""
        self.attached()
        higher = dict(self.LONGER, property="Height")
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **higher), (["A", "B"], []))
        self.assertEqual(self.placed, {"A": (0.0, 1500.0), "B": (15.0, 1000.0)})  # B goes up with A's top
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **dict(higher, object="B")), (["B"], ["A"]))
        self.assertEqual(self.drawn("CAD.FILLET", base="B", **self.ROUND), (["Fillet"], ["A"]))
        self.assertEqual(self.drawn("DIRECT.PULL.PLANAR", base="B", faces=[6], distance=Quantity(5.0, "mm")),
                         (["Pull"], ["A", "B"]))

    def test_a_body_attached_to_a_sketch_leaves_it_drawn(self):
        a, b = self.scene()
        sketch = self.doc.addObject("Sketcher::SketchObject", "Sketch")
        sketch.addGeometry(Part.LineSegment(V(0, 0, 0), V(10, 0, 0)), False)
        b.AttachmentSupport, b.MapMode = [(sketch, "")], "ObjectXY"
        self.doc.recompute()
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["A", "B"], ["Sketch"]))

    def test_an_input_that_also_carries_the_result_is_still_replaced(self):
        a, b = self.attached()
        cut = self.doc.addObject("Part::Cut", "Cut")
        cut.Base, cut.Tool = a, b
        self.doc.recompute()
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **self.LONGER), (["Cut"], []))
        body = self.doc.addObject("PartDesign::Body", "Body")
        first = body.newObject("PartDesign::AdditiveBox", "First")
        second = body.newObject("PartDesign::AdditiveBox", "Second")
        self.doc.recompute()
        second.AttachmentSupport, second.MapMode = [(first, "Face6")], "FlatFace"
        self.doc.recompute()
        self.assertEqual(self.drawn("CAD.FEATURE.SET", **dict(self.LONGER, object="First")), (["Body"], ["Cut"]))

    def test_the_features_of_a_partdesign_body(self):
        body = self.doc.addObject("PartDesign::Body", "Body")
        first = body.newObject("PartDesign::AdditiveBox", "First")
        second = body.newObject("PartDesign::AdditiveBox", "Second")
        second.setExpression("Height", "<<First>>.Height * 2")
        self.assertEqual(self.drawn("CAD.FEATURE.SET", object="First", property="Length",
                                    value=Quantity(15.0, "mm")), (["Body"], []))


class HandleTests(unittest.TestCase):
    def test_both_sides_drag_the_surface_height(self):
        sides = manipulator.handle_sides("Pull", {"mode": "Surface", "symmetric": True, "size": "surface_distance"})
        self.assertEqual(sides, (("surface_distance", 1, 1.0), ("surface_distance", -1, 1.0)))
        self.assertEqual(manipulator.handle_sides("Pull", {"mode": "Edge round", "symmetric": True,
                                                           "size": "surface_distance"}), ())


if __name__ == "__main__":
    unittest.main()
