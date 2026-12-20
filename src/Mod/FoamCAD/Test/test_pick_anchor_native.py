"""Handles anchor on the picked element, not the body centre (TD-L6-010)."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
# Not a bare `import FoamApp`: a stub may be loaded. See _native.py.
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == '__main__':
    for name in tuple(sys.modules):
        if name == 'foamcad' or name.startswith('foamcad.'):
            del sys.modules[name]


def _face_index(shape, predicate):
    for index, face in enumerate(shape.Faces, 1):
        if predicate(face):
            return 'Face%d' % index
    raise AssertionError('no face matches')


@unittest.skipIf(FoamApp is None, native_reason())
class PickAnchorTests(unittest.TestCase):
    def setUp(self):
        import Part
        from foamcad.cad.pick_anchor import face_normal_at, pick_anchor
        self.Part = Part
        self.anchor = pick_anchor
        self.normal_at = face_normal_at
        V = FoamApp.Vector
        # L-shaped body: a 100x20x10 base with a 20x20x60 post at the far end.
        self.body = Part.makeBox(100, 20, 10).fuse(
            Part.makeBox(20, 20, 60, V(80, 0, 0))).removeSplitter()

    def assertOnFace(self, face, point):
        self.assertLess(face.distToShape(self.Part.Vertex(point))[0], 1e-6)

    def test_off_centre_planar_face_anchors_on_that_face(self):
        V = FoamApp.Vector
        name = _face_index(self.body, lambda f: abs(f.CenterOfMass.z - 60) < 1e-6)
        point, face = self.anchor(self.body, name)
        self.assertLess((point - V(90, 10, 60)).Length, 1e-6)
        centre = self.body.BoundBox.Center
        self.assertGreater((point - centre).Length, 30)
        self.assertOnFace(face, point)
        self.assertLess((self.normal_at(face, point) - V(0, 0, 1)).Length, 1e-6)

    def test_pick_point_on_face_is_used_and_off_face_is_ignored(self):
        V = FoamApp.Vector
        name = _face_index(self.body, lambda f: abs(f.CenterOfMass.z - 60) < 1e-6)
        point, _ = self.anchor(self.body, name, V(85, 3, 60))
        self.assertLess((point - V(85, 3, 60)).Length, 1e-6)
        # A programmatic selection reports (0,0,0), which is off this face.
        point, _ = self.anchor(self.body, name, V(0, 0, 0))
        self.assertLess((point - V(90, 10, 60)).Length, 1e-6)

    def test_annular_face_anchor_lies_on_the_ring(self):
        V = FoamApp.Vector
        washer = self.Part.makeCylinder(20, 5).cut(self.Part.makeCylinder(10, 5))
        name = _face_index(washer, lambda f: f.Surface.TypeId == 'Part::GeomPlane'
                           and abs(f.CenterOfMass.z - 5) < 1e-6)
        face = washer.getElement(name)
        # The centre of mass sits in the hole: the old anchor was off the face.
        self.assertGreater(face.distToShape(self.Part.Vertex(face.CenterOfMass))[0], 5)
        point, _ = self.anchor(washer, name)
        self.assertOnFace(face, point)
        radius = (point - V(0, 0, 5)).Length
        self.assertTrue(10 < radius < 20, radius)

    def test_cylinder_face_anchor_lies_on_the_wall_with_radial_normal(self):
        V = FoamApp.Vector
        cylinder = self.Part.makeCylinder(10, 40, V(200, 0, 0))
        name = _face_index(cylinder, lambda f: f.Surface.TypeId == 'Part::GeomCylinder')
        face = cylinder.getElement(name)
        self.assertGreater(face.distToShape(self.Part.Vertex(face.CenterOfMass))[0], 9)
        point, _ = self.anchor(cylinder, name)
        self.assertOnFace(face, point)
        self.assertAlmostEqual(point.z, 20, places=4)
        radial = V(point.x - 200, point.y, 0)
        radial.normalize()
        normal = self.normal_at(face, point)
        self.assertAlmostEqual(normal.dot(radial), 1.0, places=6)

    def test_edge_midpoint_vertex_and_whole_body(self):
        V = FoamApp.Vector
        arc = self.Part.makeCylinder(10, 5, V(0, 0, 0), V(0, 0, 1), 180)
        name = next('Edge%d' % i for i, e in enumerate(arc.Edges, 1)
                    if e.Curve.TypeId == 'Part::GeomCircle' and abs(e.CenterOfMass.z) < 1e-9)
        point, edge = self.anchor(arc, name)
        self.assertEqual(edge.ShapeType, 'Edge')
        self.assertLess(edge.distToShape(self.Part.Vertex(point))[0], 1e-6)
        self.assertAlmostEqual((point - V(0, 0, 0)).Length, 10, places=6)
        point, _ = self.anchor(self.body, 'Vertex1')
        self.assertLess((point - self.body.Vertexes[0].Point).Length, 1e-9)
        point, element = self.anchor(self.body, '')
        self.assertIsNone(element)
        self.assertLess((point - self.body.BoundBox.Center).Length, 1e-9)

    def test_edge_anchor_follows_the_click(self):
        """BUG-4629: a rim picked on its near side anchors there, not at the parametric middle across the circle."""
        V = FoamApp.Vector
        cyl = self.Part.makeCylinder(10, 20)
        name = next('Edge%d' % i for i, e in enumerate(cyl.Edges, 1)
                    if e.Curve.TypeId == 'Part::GeomCircle' and abs(e.CenterOfMass.z - 20) < 1e-9)
        near = V(0, -10.05, 20)  # a pick on the tessellated rim, slightly off the true circle
        point, _ = self.anchor(cyl, name, near)
        self.assertLess((point - V(0, -10, 20)).Length, 1e-3)
        point, _ = self.anchor(cyl, name, V(0, 0, 0))  # a tree selection's (0, 0, 0): no click
        self.assertAlmostEqual(point.z, 20, places=6)

    def test_edge_normal_bisects_the_corner(self):
        """BUG-4629: a cylinder's top rim drags out of the corner (radially out and up), not down the wall."""
        from foamcad.cad.pick_anchor import edge_normal_at
        V = FoamApp.Vector
        cyl = self.Part.makeCylinder(10, 20)
        rim = next(e for e in cyl.Edges
                   if e.Curve.TypeId == 'Part::GeomCircle' and abs(e.CenterOfMass.z - 20) < 1e-9)
        at = V(10, 0, 20)
        n = edge_normal_at(cyl, rim, at)
        self.assertAlmostEqual(n.Length, 1.0, places=6)
        self.assertAlmostEqual(n.x, 2 ** -0.5, places=4)
        self.assertAlmostEqual(n.z, 2 ** -0.5, places=4)
        box = self.Part.makeBox(10, 10, 10)
        top_front = next(e for e in box.Edges
                         if abs(e.CenterOfMass.z - 10) < 1e-9 and abs(e.CenterOfMass.y) < 1e-9)
        n = edge_normal_at(box, top_front, top_front.CenterOfMass)
        self.assertAlmostEqual(n.y, -(2 ** -0.5), places=6)
        self.assertAlmostEqual(n.z, 2 ** -0.5, places=6)
        sheet = self.Part.Face(self.Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 10, 0), V(0, 10, 0), V(0, 0, 0)]))
        edge = next(e for e in sheet.Edges if abs(e.CenterOfMass.x - 10) < 1e-9)
        n = edge_normal_at(sheet, edge, edge.CenterOfMass)
        self.assertAlmostEqual(n.x, 1.0, places=6)  # off the open sheet, across its edge
        self.assertIsNone(edge_normal_at(box, sheet.Edges[0], V(0, 0, 0)))

    def test_edge_handle_stands_across_the_edge_in_the_iso_view(self):
        """M7 O2: in the iso view a box edge's bisector projects along the edge; the handle takes a face normal."""
        from foamcad.cad.pick_anchor import edge_handle_direction
        V = FoamApp.Vector
        box = self.Part.makeBox(30, 20, 20)
        top_front = next(e for e in box.Edges
                         if abs(e.CenterOfMass.z - 20) < 1e-9 and abs(e.CenterOfMass.y) < 1e-9)
        at = top_front.CenterOfMass
        iso = V(-1, 1, -1)  # camera looking from (1, -1, 1)
        n = edge_handle_direction(box, top_front, at, iso)
        self.assertAlmostEqual(n.Length, 1.0, places=6)
        self.assertAlmostEqual(abs(n.x), 0.0, places=6)
        self.assertTrue(abs(abs(n.y) - 1) < 1e-6 or abs(abs(n.z) - 1) < 1e-6)  # -Y or +Z, out of a side face
        self.assertGreaterEqual(n.dot(V(0, -1, 1)), 0.0)  # still out of the corner
        front = edge_handle_direction(box, top_front, at, V(0, 1, 0))  # seen from the front: the bisector reads
        self.assertAlmostEqual(front.y, -(2 ** -0.5), places=6)
        self.assertAlmostEqual(front.z, 2 ** -0.5, places=6)
        self.assertAlmostEqual(edge_handle_direction(box, top_front, at, None).z, 2 ** -0.5, places=6)

    def test_a_round_face_seen_head_on_slides_to_its_silhouette(self):
        """BUG-4631: a cylinder wall picked at its front, seen from the front, anchors where the radius reads."""
        from foamcad.cad.pick_anchor import silhouette_point
        V = FoamApp.Vector
        cyl = self.Part.makeCylinder(10, 20)
        wall = next(f for f in cyl.Faces if f.Surface.TypeId == 'Part::GeomCylinder')
        front = V(0, -10, 7)  # the camera looks along +Y at it
        point, normal = silhouette_point(wall, front, V(0, 1, 0))
        self.assertAlmostEqual(point.z, 7, places=6)
        self.assertAlmostEqual(abs(point.x), 10, places=6)
        self.assertAlmostEqual(abs(normal.x), 1, places=6)
        self.assertIsNone(silhouette_point(wall, V(10, 0, 7), V(0, 1, 0)))  # already square to the view
        top = next(f for f in cyl.Faces if f.Surface.TypeId == 'Part::GeomPlane')
        self.assertIsNone(silhouette_point(top, top.CenterOfMass, V(0, 0, -1)))  # a plane cannot slide
        half = self.Part.makeCylinder(10, 20, V(0, 0, 0), V(0, 0, 1), 180)  # y >= 0 only
        wall = next(f for f in half.Faces if f.Surface.TypeId == 'Part::GeomCylinder')
        point, _ = silhouette_point(wall, V(0, 10, 7), V(0, -1, 0))
        self.assertAlmostEqual(abs(point.x), 10, places=6)
        sphere = self.Part.makeSphere(5)
        point, normal = silhouette_point(sphere.Faces[0], V(0, 0, 5), V(0, 0, -1))
        self.assertAlmostEqual(normal.z, 0, places=6)


@unittest.skipIf(FoamApp is None, native_reason())
class WholeBodyPickTests(unittest.TestCase):
    """A whole-body selection that still carries its click point (triple click)."""

    def setUp(self):
        import Part
        from foamcad.cad.pick_anchor import pick_anchor
        V = FoamApp.Vector
        self.anchor = pick_anchor
        self.Part = Part
        self.body = Part.makeBox(100, 20, 10).fuse(
            Part.makeBox(20, 20, 60, V(80, 0, 0))).removeSplitter()

    def test_body_pick_on_the_surface_anchors_there(self):
        V = FoamApp.Vector
        point, element = self.anchor(self.body, '', V(85, 3, 60))
        self.assertIsNone(element)  # still a whole-body anchor
        self.assertLess((point - V(85, 3, 60)).Length, 1e-6)

    def test_tessellation_pick_is_snapped_onto_the_body(self):
        V = FoamApp.Vector
        cylinder = self.Part.makeCylinder(10, 40)
        # A viewport pick lands on the facets, slightly inside the true wall.
        point, _ = self.anchor(cylinder, '', V(9.95, 0, 20))
        # distToShape of a solid is 0 inside it: measure to the skin.
        skin = self.Part.Compound(cylinder.Faces)
        self.assertLess(skin.distToShape(self.Part.Vertex(point))[0], 1e-6)
        self.assertAlmostEqual(point.z, 20, places=4)
        self.assertAlmostEqual(point.x, 10, places=4)

    def test_the_face_under_the_click_snaps_like_the_whole_skin(self):
        """BUG-2349: the view names the face under a whole-body click; only that face is searched."""
        V = FoamApp.Vector
        cylinder = self.Part.makeCylinder(10, 40)
        wall = _face_index(cylinder, lambda f: type(f.Surface).__name__ == 'Cylinder')
        whole, _ = self.anchor(cylinder, '', V(9.95, 0, 20))
        for near in (wall, 'Face999', 'Edge1'):  # a stale or non-face name falls back to the whole skin
            point, element = self.anchor(cylinder, '', V(9.95, 0, 20), near=near)
            self.assertIsNone(element)
            self.assertLess((point - whole).Length, 1e-6, near)
        top = _face_index(self.body, lambda f: abs(f.CenterOfMass.z - 60) < 1e-6)
        point, _ = self.anchor(self.body, '', V(500, 500, 500), near=top)  # far off that face: the box centre
        self.assertLess((point - self.body.BoundBox.Center).Length, 1e-9)

    def test_no_pick_or_pick_off_the_body_keeps_the_box_centre(self):
        V = FoamApp.Vector
        centre = self.body.BoundBox.Center
        for picked in (None, V(500, 500, 500)):
            point, element = self.anchor(self.body, '', picked)
            self.assertIsNone(element)
            self.assertLess((point - centre).Length, 1e-9, picked)


@unittest.skipIf(FoamApp is None, native_reason())
class NestedAndLinkedPickTests(unittest.TestCase):
    """BUG-2349: a whole-body click on a body inside an App::Part, or on a link, resolves the face under the click
    through the pick's sub-name path; with no face (`walk=False`, the GUI thread) nothing walks the faces."""

    def setUp(self):
        import Part
        from foamcad.cad.pick_anchor import face_from_hit, pick_anchor
        V = FoamApp.Vector
        self.V, self.Part, self.anchor, self.from_hit = V, Part, pick_anchor, face_from_hit
        self.doc = FoamApp.newDocument('PickNested')
        self.addCleanup(FoamApp.closeDocument, self.doc.Name)
        self.body = self.doc.addObject('Part::Feature', 'Body')
        self.body.Shape = Part.makeBox(100, 20, 10).fuse(Part.makeBox(20, 20, 60, V(80, 0, 0))).removeSplitter()
        self.body.Placement = FoamApp.Placement(V(5, 0, 0), FoamApp.Rotation())
        self.part = self.doc.addObject('App::Part', 'Asm')
        self.part.addObject(self.body)
        self.part.Placement = FoamApp.Placement(V(0, 300, 0), FoamApp.Rotation(V(0, 0, 1), 90))
        self.link = self.doc.addObject('App::Link', 'BodyLink')
        self.link.LinkedObject = self.body
        self.link.Placement = FoamApp.Placement(V(0, 0, 500), FoamApp.Rotation())
        self.doc.recompute()
        self.top = _face_index(self.body.Shape, lambda f: abs(f.CenterOfMass.z - 60) < 1e-6)

    def test_body_inside_a_part_resolves_through_the_path(self):
        V = self.V
        hit = {'Object': 'Body', 'Component': self.top, 'ParentObject': self.part, 'SubName': 'Body.' + self.top}
        self.assertEqual(self.from_hit(self.body, hit), self.top)          # the leaf itself: its name
        face = self.from_hit(self.part, hit)                                 # through the part: the face itself
        self.assertEqual(face.ShapeType, 'Face')
        shape = self.part.Shape
        click = self.part.Placement.multVec(self.body.Placement.multVec(V(88, 4, 60)))
        whole, _ = self.anchor(shape, '', click)
        point, element = self.anchor(shape, '', click, near=face, walk=False)
        self.assertIsNone(element)
        self.assertLess((point - whole).Length, 1e-6)
        self.assertAlmostEqual(point.z, 60, places=6)

    def test_link_resolves_to_the_linked_face(self):
        V = self.V
        hit = {'Object': 'Body', 'Component': self.top, 'ParentObject': self.link, 'SubName': self.top}
        near = self.from_hit(self.link, hit)
        self.assertEqual(near, self.top)
        import Part
        shape = Part.getShape(self.link)
        click = self.link.Placement.multVec(self.body.Placement.multVec(V(88, 4, 60)))
        point, _ = self.anchor(shape, '', click, near=near, walk=False)
        self.assertLess((point - click).Length, 1e-6)
        self.assertAlmostEqual(point.z, 560, places=6)

    def test_other_objects_and_non_faces_give_nothing(self):
        other = {'Object': 'Other', 'Component': 'Face1', 'ParentObject': self.doc.addObject('App::Part', 'P2'),
                 'SubName': 'Other.Face1'}
        self.assertIsNone(self.from_hit(self.body, other))
        self.assertIsNone(self.from_hit(self.part, other))
        self.assertIsNone(self.from_hit(self.body, {'Object': 'Body', 'Component': 'Edge1'}))
        self.assertIsNone(self.from_hit(self.part, {'Object': 'Body', 'Component': 'Face1',
                                                    'ParentObject': self.part, 'SubName': 'Gone.Face1'}))

    def test_no_face_and_no_walk_keeps_the_click_or_the_box_centre(self):
        V = self.V
        shape = self.body.Shape
        on_skin = self.body.Placement.multVec(V(88, 4, 60))
        point, element = self.anchor(shape, '', on_skin, walk=False)
        self.assertIsNone(element)
        self.assertLess((point - on_skin).Length, 1e-9)
        point, _ = self.anchor(shape, '', V(900, 900, 900), walk=False)
        self.assertLess((point - shape.BoundBox.Center).Length, 1e-9)


BOX = ((0.0, 0.0, 0.0), (100.0, 20.0, 10.0))  # centre (50, 10, 5)


class CfdHandleTests(unittest.TestCase):
    """Where a CFD-region dimension handle sits and which way it drags.

    ``cfd_handle`` returns (start, direction); the handle is drawn at
    ``start + direction * value``, so it rides on the face the value moves.
    """

    def setUp(self):
        from foamcad.cad.pick_anchor import cfd_handle
        self.handle = cfd_handle

    def assertFrame(self, got, start, direction):
        self.assertIsNotNone(got)
        s, d = got
        for a, b in zip(s, start):
            self.assertAlmostEqual(a, b, places=6, msg=(got, start, direction))
        for a, b in zip(d, direction):
            self.assertAlmostEqual(a, b, places=6, msg=(got, start, direction))

    def test_flow_relative_box_faces(self):
        values = {'shape': 'Box', 'clearance_mode': 'Flow-relative',
                  'flow_axis': '+x', 'up_axis': 'Auto'}
        h = lambda name: self.handle('Enclosure', name, values, BOX)
        self.assertFrame(h('upstream'), (0, 10, 5), (-1, 0, 0))
        self.assertFrame(h('downstream'), (100, 10, 5), (1, 0, 0))
        self.assertFrame(h('top'), (50, 10, 10), (0, 0, 1))
        # Was the +z face normal: dragging up grew the bottom clearance.
        self.assertFrame(h('bottom'), (50, 10, 0), (0, 0, -1))
        self.assertFrame(h('side'), (50, 20, 5), (0, 1, 0))

    def test_reversed_flow_and_auto_up_along_z(self):
        values = {'shape': 'Box', 'clearance_mode': 'Flow-relative',
                  'flow_axis': '-z', 'up_axis': 'Auto'}
        h = lambda name: self.handle('Enclosure', name, values, BOX)
        self.assertFrame(h('upstream'), (50, 10, 10), (0, 0, 1))
        self.assertFrame(h('downstream'), (50, 10, 0), (0, 0, -1))
        self.assertFrame(h('top'), (50, 20, 5), (0, 1, 0))  # Auto -> +y
        self.assertFrame(h('side'), (100, 10, 5), (1, 0, 0))

    def test_per_face_padding(self):
        values = {'shape': 'Box', 'clearance_mode': 'Per face'}
        h = lambda name: self.handle('Enclosure', name, values, BOX)
        self.assertFrame(h('pad_xmin'), (0, 10, 5), (-1, 0, 0))
        self.assertFrame(h('pad_ymax'), (50, 20, 5), (0, 1, 0))
        self.assertFrame(h('pad_zmin'), (50, 10, 0), (0, 0, -1))

    def test_cylinder_and_sphere_radial_clearance(self):
        corner = (10.0 ** 2 + 5.0 ** 2) ** 0.5  # cross-section half-diagonal
        values = {'shape': 'Cylinder', 'flow_axis': '+x'}
        self.assertFrame(self.handle('Enclosure', 'side', values, BOX),
                         (50, 10 + corner, 5), (0, 1, 0))
        half = (100.0 ** 2 + 20.0 ** 2 + 10.0 ** 2) ** 0.5 / 2
        values = {'shape': 'Sphere', 'flow_axis': '+x'}
        self.assertFrame(self.handle('Enclosure', 'side', values, BOX),
                         (50, 10 + half, 5), (0, 1, 0))
        self.assertFrame(self.handle('Enclosure', 'clearance', {}, BOX),
                         (50, 10 + half, 5), (0, 1, 0))

    def test_rotating_zone_cylinder(self):
        values = {'axis': '+x', 'base_x': 30.0, 'base_y': 10.0, 'base_z': 5.0,
                  'radius': 4.0, 'height': 40.0}
        for tool in ('Rotating Region', 'Porous Region'):
            h = lambda name: self.handle(tool, name, values, BOX)
            # Base fields drag along their own world axis and sit on the base.
            self.assertFrame(h('base_x'), (0, 10, 5), (1, 0, 0))
            self.assertFrame(h('base_y'), (30, 0, 5), (0, 1, 0))
            self.assertFrame(h('base_z'), (30, 10, 0), (0, 0, 1))
            # Height along the zone axis from the base; radius across it at mid-height.
            self.assertFrame(h('height'), (30, 10, 5), (1, 0, 0))
            start, direction = h('radius')
            self.assertAlmostEqual(sum(a * b for a, b in zip(direction, (1, 0, 0))), 0.0)
            self.assertAlmostEqual(start[0], 50.0)  # base + axis * height / 2

    def test_margins_sit_on_the_top_face(self):
        for tool in ('Refinement Volume', 'Overset Volume'):
            self.assertFrame(self.handle(tool, 'margin', {}, BOX), (50, 10, 10), (0, 0, 1))

    def test_other_tools_and_fields_are_not_cfd_handles(self):
        self.assertIsNone(self.handle('Pull', 'distance', {}, BOX))
        self.assertIsNone(self.handle('Enclosure', 'shape', {}, BOX))



@unittest.skipIf(FoamApp is None, native_reason())
class ShapeBoxAndFeatureWallTests(unittest.TestCase):
    """BUG-2349: Move reads its body's box and its face's feature kind without a whole-shape walk each time."""

    def setUp(self):
        import Part
        from foamcad.cad import pick_anchor
        self.Part, self.pa = Part, pick_anchor
        pick_anchor._BOXES.clear()
        self.addCleanup(pick_anchor._BOXES.clear)

    def assertBox(self, got, want):
        for key in ('XMin', 'YMin', 'ZMin', 'XMax', 'YMax', 'ZMax'):
            self.assertAlmostEqual(getattr(got, key), getattr(want, key), places=9, msg=key)

    def test_a_moved_shape_reuses_its_box_and_a_turned_one_is_read_again(self):
        V = FoamApp.Vector
        body = self.Part.makeBox(10, 20, 30)
        first = self.pa.shape_box(body)
        self.assertBox(first, body.BoundBox)
        first.move(V(1000, 0, 0))  # a caller's edit of its copy is not the remembered box
        self.assertBox(self.pa.shape_box(body), body.BoundBox)
        located = self.Part.Shape(body)  # the same TShape at another location
        located.Placement = FoamApp.Placement(V(5, -7, 2), FoamApp.Rotation())
        self.assertTrue(located.isPartner(body))
        self.assertBox(self.pa.shape_box(located), located.BoundBox)
        self.assertEqual(len(self.pa._BOXES), 1)  # answered from the remembered box
        turned = self.Part.Shape(body)
        turned.Placement = FoamApp.Placement(V(), FoamApp.Rotation(V(0, 0, 1), 30))
        self.assertBox(self.pa.shape_box(turned), turned.BoundBox)
        self.assertEqual(len(self.pa._BOXES), 2)

    def test_feature_wall_matches_feature_faces(self):
        from foamcad.direct.handlers import feature_faces, is_feature_wall
        V = FoamApp.Vector
        plate = self.Part.makeBox(40, 40, 10).cut(self.Part.makeCylinder(5, 10, V(20, 20, 0)))
        block = self.Part.makeBox(40, 40, 10)
        rounded = block.makeFillet(3, [block.Edges[0]])
        for shape in (plate, rounded):
            for index in range(1, len(shape.Faces) + 1):
                self.assertEqual(is_feature_wall(shape, index), bool(feature_faces(shape, index)),
                                 'Face%d' % index)
        self.assertTrue(any(is_feature_wall(plate, i) for i in range(1, len(plate.Faces) + 1)))


if __name__ == '__main__':
    unittest.main()
