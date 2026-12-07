"""BUG-3552: view_set fit=all framed 1410 mm for 700 mm of shown model.

The stock fitAll frames the bounding sphere of every scene node (overlays and covered bodies too). A fit-all of
view_set and view_capture now frames the shown objects' tight box, as fit=objects does; a shown mesh or point
cloud (no shape to measure) keeps the stock fit.

Replay R610 (build 1cdc81ad5e): the fit still took the origin's axes and planes and a datum plane, whose shapes
are +-1e100, so the camera position could not be set. Datums and unbounded shapes are skipped now, and a group
hidden at any depth hides what it holds.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.agent_session import _visible_fit_names  # noqa: E402


class _Box:
    def __init__(self, size):
        self.XMin = self.YMin = self.ZMin = -size
        self.XMax = self.YMax = self.ZMax = size

    def isValid(self):  # noqa: N802 - FoamCAD API
        return True


class _Shape:
    def __init__(self, null=False, size=10.0):
        self.null = null
        self.BoundBox = _Box(size)

    def isNull(self):  # noqa: N802 - FoamCAD API
        return self.null


# The datum types in FoamCAD's type tree, child -> parents (App/Datums.cpp, Part/App/Datums.cpp, PartDesign).
_BASES = {"App::Line": ("App::DatumElement",), "App::Plane": ("App::DatumElement",),
          "App::Point": ("App::DatumElement",), "App::Origin": ("App::LocalCoordinateSystem",),
          "PartDesign::Plane": ("Part::Datum", "Part::Feature"), "Part::DatumPlane": ("App::Plane",
                                                                                       "App::DatumElement")}


class _Obj(SimpleNamespace):
    def isDerivedFrom(self, kind):  # noqa: N802 - FoamCAD API
        return kind == self.TypeId or kind in _BASES.get(self.TypeId, ())


def _obj(name, visible=True, shape=True, type_id="Part::Feature", parents=(), size=10.0):
    return _Obj(Name=name, Visibility=visible, ViewObject=object(), TypeId=type_id,
                Shape=_Shape(size=size) if shape else None, InList=list(parents))


class FitAllShown(unittest.TestCase):
    def test_only_shown_objects_with_geometry(self):
        hidden_group = SimpleNamespace(Visibility=False, Group=[])
        inner = _obj("Inner", parents=[hidden_group])
        hidden_group.Group.append(inner)
        doc = SimpleNamespace(Objects=[_obj("Body"), _obj("Hidden", visible=False), _obj("Empty", shape=False),
                                       inner, _Obj(Name="Null", Visibility=True, ViewObject=object(),
                                                   TypeId="Part::Feature", Shape=_Shape(True), InList=[])])
        self.assertEqual(_visible_fit_names(doc), ["Body"])

    def test_origin_datums_and_unbounded_shapes_are_skipped(self):
        """R610: a body with its origin, a datum plane and a hidden body frames the shown body only."""
        infinite = 1e100
        doc = SimpleNamespace(Objects=[
            _obj("Body"), _obj("Origin", shape=False, type_id="App::Origin"),
            _obj("X_Axis", type_id="App::Line", size=infinite), _obj("XY_Plane", type_id="App::Plane", size=infinite),
            _obj("Origin001", type_id="App::Point", size=0.0),
            _obj("DatumPlane", type_id="PartDesign::Plane", size=infinite),
            _obj("PartPlane", type_id="Part::DatumPlane", size=infinite),
            _obj("HiddenBody", visible=False), _obj("Unbounded", size=infinite)])
        self.assertEqual(_visible_fit_names(doc), ["Body"])

    def test_a_group_hidden_further_up_hides_its_contents(self):
        part = SimpleNamespace(Visibility=False, Group=[], InList=[])
        body = _obj("Body", parents=[part])
        tip = _obj("Pad", parents=[body])
        body.Group = [tip]
        part.Group.append(body)
        doc = SimpleNamespace(Objects=[_obj("Shown"), body, tip])
        self.assertEqual(_visible_fit_names(doc), ["Shown"])

    def test_an_exact_camera_fit_uses_the_tight_fit(self):
        text = (Path(__file__).resolve().parents[1] / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        branch = text[text.index('if definition.get("exact"):'):text.index('if definition.get("direction")')]
        self.assertNotIn("view.fitAll()", branch)
        self.assertIn('_apply_camera(view, document, {"view": "current", "fit": True}', branch)

    def test_a_shown_mesh_keeps_the_stock_fit(self):
        doc = SimpleNamespace(Objects=[_obj("Body"), _obj("Scan", shape=False, type_id="Mesh::Feature")])
        self.assertIsNone(_visible_fit_names(doc))

    def test_nothing_shown_keeps_the_stock_fit(self):
        self.assertIsNone(_visible_fit_names(SimpleNamespace(Objects=[_obj("Hidden", visible=False)])))

    def test_view_set_fit_all_goes_through_the_tight_fit(self):
        text = (Path(__file__).resolve().parents[1] / "Gui" / "view_tools.py").read_text(encoding="utf-8")
        branch = text[text.index('if fit == "all":'):text.index('elif fit == "selection":')]
        self.assertIn('_apply_camera(view, document, {"view": "current", "fit": True}', branch)
        self.assertNotIn("view.fitAll()", branch)


if __name__ == "__main__":
    unittest.main()
