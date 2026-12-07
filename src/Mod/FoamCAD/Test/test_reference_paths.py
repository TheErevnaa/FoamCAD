"""BUG-2789: reference_resolve addresses assembly member paths, drawing view edges/vertices and vertices.

No FoamCAD loaded: the document, the view and the CAD kernel are stand-ins.
"""
import types
import unittest
from unittest.mock import patch

from foamcad.agent import references as R
from foamcad.agent.errors import CadApiError, ErrorCode


def vec(x, y, z=0.0):
    return types.SimpleNamespace(x=x, y=y, z=z)


class Line:  # a stand-in for a Geom curve; only its class name is read
    pass


Line.__name__ = "GeomLine"


class Edge:
    def __init__(self, a, b):
        self.a, self.b = a, b
        self.Curve = Line()
        self.Length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
        self.ParameterRange = (0.0, 1.0)

    def valueAt(self, t):
        return vec(self.a[0] + t * (self.b[0] - self.a[0]), self.a[1] + t * (self.b[1] - self.a[1]))


class View:
    TypeId = "TechDraw::DrawViewPart"
    Name = "View"
    Scale = 2.0

    def __init__(self, edges, points):
        self.edges, self.points = edges, points

    def getEdgeByIndex(self, i):
        if i >= len(self.edges):
            raise ValueError("no edge %d" % i)
        return self.edges[i]

    def getVertexByIndex(self, i):
        if i >= len(self.points):
            raise ValueError("no vertex %d" % i)
        return types.SimpleNamespace(Point=vec(*self.points[i]))


class Asm:
    TypeId = "Assembly::AssemblyObject"
    Name = "Asm"

    def __init__(self, members, asked):
        self.members, self.asked = members, asked

    def getSubObject(self, sub, retType=0):
        self.asked.append((sub, retType))
        if sub not in self.members:
            return None
        return ShapeOf([(40, 0, 0), (50, 0, 0)]) if retType == 0 else object()


class Doc:
    Name = "D"

    def __init__(self, *objects):
        self.objects = {o.Name: o for o in objects}

    def getObject(self, name):
        return self.objects.get(name)


class ShapeOf:
    def __init__(self, points):
        self.Vertexes = [types.SimpleNamespace(Point=vec(*p)) for p in points]

    def isNull(self):
        return False


class MemberPaths(unittest.TestCase):
    def setUp(self):
        self.asked = []
        measured = {"faces": [{"reference": "Face1", "surface_type": "plane", "area_mm2": 100.0,
                               "normal": [1.0, 0.0, 0.0]},
                              {"reference": "Face2", "surface_type": "plane", "area_mm2": 100.0,
                               "normal": [-1.0, 0.0, 0.0]}],
                    "edges": []}
        measure = patch.object(R, "element_descriptors", return_value=measured)
        measure.start()
        self.addCleanup(measure.stop)
        self.doc = Doc(Asm({"Sub2.LB."}, self.asked))

    def test_a_member_inside_a_sub_assembly_resolves_in_the_assembly_frame(self):
        answer = R.resolve_reference(self.doc, {"body": "Asm.Sub2.LB", "type": "face", "normal": "+x"})
        self.assertEqual((answer["body"], answer["reference"]), ("Asm.Sub2.LB", "Face1"))
        self.assertIn(("Sub2.LB.", 0), self.asked)  # getSubObject places the member in the top frame

    def test_a_member_vertex_resolves_near_a_point(self):
        answer = R.resolve_reference(self.doc, {"body": "Asm.Sub2.LB", "type": "vertex", "near": [50, 0, 0]})
        self.assertEqual(answer["reference"], "Vertex2")

    def test_a_path_the_assembly_does_not_hold_is_missing_and_named(self):
        with self.assertRaises(CadApiError) as caught:
            R.resolve_reference(self.doc, {"body": "Asm.Nope.LB", "type": "face"})
        self.assertEqual(caught.exception.code, ErrorCode.MISSING_REFERENCE)
        self.assertIn("Nope.LB", str(caught.exception))


class DrawingViews(unittest.TestCase):
    def setUp(self):
        self.doc = Doc(View([Edge((0, 0), (10, 0)), Edge((0, 0), (0, 5))], [(0, 0), (10, 0)]))

    def test_a_view_edge_resolves_in_the_page_numbering_at_sheet_scale(self):
        answer = R.resolve_reference(self.doc, {"body": "View", "type": "edge", "min_length": 15})
        self.assertEqual(answer["reference"], "Edge0")
        self.assertEqual(answer["descriptor"]["length_mm"], 20.0)

    def test_a_view_vertex_resolves_near_a_sheet_point(self):
        answer = R.resolve_reference(self.doc, {"body": "View", "type": "vertex", "near": [20, 0]})
        self.assertEqual(answer["reference"], "Vertex1")

    def test_a_view_has_no_faces(self):
        with self.assertRaises(CadApiError) as caught:
            R.resolve_reference(self.doc, {"body": "View", "type": "face"})
        self.assertEqual(caught.exception.code, ErrorCode.INVALID_INPUT)

    def test_an_unfiltered_view_edge_is_ambiguous_with_candidates(self):
        with self.assertRaises(CadApiError) as caught:
            R.resolve_reference(self.doc, {"body": "View", "type": "edge"})
        self.assertEqual(caught.exception.code, ErrorCode.AMBIGUOUS_REFERENCE)
        self.assertEqual([c["reference"] for c in caught.exception.details["candidates"]], ["Edge0", "Edge1"])


if __name__ == "__main__":
    unittest.main()
