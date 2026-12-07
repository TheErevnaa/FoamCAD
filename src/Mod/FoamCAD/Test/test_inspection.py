"""document_inspect must survive every edge and face OCCT can produce."""

import types
import unittest

from foamcad.agent.inspection import inspect_document


class _Degenerated:
    """A sphere-pole edge: Part raises TypeError('undefined curve type') on .Curve."""

    Length = 0.0

    @property
    def Curve(self):
        raise TypeError("undefined curve type")


class _Shape:
    Faces = ()
    Edges = (_Degenerated(),)
    Solids = (object(),)
    Volume = Area = 1.0
    BoundBox = None

    def isNull(self):
        return False

    def isValid(self):
        return True


class InspectionTests(unittest.TestCase):
    def test_degenerated_edge_is_reported_not_raised(self):
        """BUG-066: one bearing ball (sphere) made document_inspect fail for the whole document."""
        ball = types.SimpleNamespace(TypeId="Part::Sphere", Name="Ball", Label="Ball", Shape=_Shape())
        doc = types.SimpleNamespace(Name="Doc", Objects=[ball])
        entry = inspect_document(doc)["objects"][0]
        self.assertEqual(entry["edges"], [{"reference": "Edge1", "curve_type": "other", "length_mm": 0.0}])

    def test_face_normal_is_read_at_surface_parameters(self):
        """BUG-071: normalAt(u, v) was fed the centre of mass x/y, so curved faces reported a wrong normal."""
        calls = []

        class Face:
            Surface = None
            Area = 1.0
            CenterOfMass = types.SimpleNamespace(x=50.0, y=40.0, z=10.0)
            ParameterRange = (0.0, 6.0, 0.0, 20.0)

            def normalAt(self, u, v):
                calls.append((u, v))
                return types.SimpleNamespace(x=1.0, y=0.0, z=0.0)

        shape = _Shape()
        shape.Faces, shape.Edges = (Face(),), ()
        obj = types.SimpleNamespace(TypeId="Part::Feature", Name="Cyl", Label="Cyl", Shape=shape)
        entry = inspect_document(types.SimpleNamespace(Name="Doc", Objects=[obj]))["objects"][0]
        self.assertEqual(calls, [(3.0, 10.0)])
        self.assertEqual(entry["faces"][0]["normal"], [1.0, 0.0, 0.0])

    def test_visible_is_the_object_visibility_without_a_view(self):
        """BUG-2504: headless (no ViewObject) a hidden Boolean tool was reported visible: true."""
        hidden = types.SimpleNamespace(TypeId="Part::Box", Name="Tool", Label="Tool", Visibility=False)
        shown = types.SimpleNamespace(TypeId="Part::Box", Name="Base", Label="Base", Visibility=True,
                                      ViewObject=types.SimpleNamespace(Visibility=False))
        entries = inspect_document(types.SimpleNamespace(Name="Doc", Objects=[hidden, shown]))["objects"]
        self.assertEqual([e["visible"] for e in entries], [False, False])  # a view provider, when there is one, wins


if __name__ == "__main__":
    unittest.main()
