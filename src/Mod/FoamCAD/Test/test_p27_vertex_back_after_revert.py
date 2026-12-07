"""BUG-3846: an edit and its reversal rename the vertices of a part, so the two-vertex dimensions stayed DANGLING
although every point was back. The one vertex at the remembered point is taken again; a moved one still is not."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.drawing import handlers as H  # noqa: E402


class Point:
    def __init__(self, *xyz):
        self.x, self.y, self.z = xyz


def document(points, names):
    shape = SimpleNamespace(isNull=lambda: False, Vertexes=[SimpleNamespace(Point=Point(*p)) for p in points],
                            getElementName=lambda mapped: names.get(mapped, ""))
    source = SimpleNamespace(Name="Body", Shape=shape)
    return SimpleNamespace(getObject=lambda name: source if name == "Body" else None)


RECORD = {"source": "Body", "name": "Vertex3", "type": "Vertex", "mapped": "old;g3;V", "geom": "",
          "sig": json.dumps({"p": [15.0, 0.0, 40.0]}), "ends": ""}


class VertexBackAfterRevert(unittest.TestCase):
    def test_the_vertex_at_the_same_point_is_taken_again(self):
        info = H._resolve_vertex(document([(0, 0, 0), (15.0, 0.0, 40.0)], {}), RECORD)
        self.assertEqual((info["state"], info["edge"], info["identity"]), ("ok", "Vertex2", "same"))
        self.assertTrue(info["follow"])   # the record is renewed with the new name

    def test_a_moved_vertex_is_still_lost(self):
        info = H._resolve_vertex(document([(0, 0, 0), (16.0, 0.0, 40.0)], {}), RECORD)
        self.assertEqual(info["state"], "dangling")
        self.assertIn("removed by a model change", info["reason"])

    def test_two_vertices_at_the_point_are_not_guessed_between(self):
        info = H._resolve_vertex(document([(15.0, 0.0, 40.0), (15.0, 0.0, 40.0)], {}), RECORD)
        self.assertEqual(info["state"], "dangling")

    def test_a_living_name_is_followed_as_before(self):
        info = H._resolve_vertex(document([(16.0, 0.0, 40.0)], {"old;g3;V": "Vertex1"}), RECORD)
        self.assertEqual((info["edge"], info["identity"], info["follow"]), ("Vertex1", "moved", True))


if __name__ == "__main__":
    unittest.main()
