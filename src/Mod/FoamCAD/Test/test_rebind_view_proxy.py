"""BUG-2236: an object adopted from a worker change set gets the stock view provider (ViewObject.Proxy = 0)."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.sched.executors import rebind_proxies  # noqa: E402


class _Doc:
    def __init__(self, objects):
        self.objects = {o.Name: o for o in objects}

    def changedSince(self, since):  # noqa: N802 - kernel API name
        return {"changed": [(0, name) for name in self.objects]}

    def getObject(self, name):  # noqa: N802
        return self.objects.get(name)


class RebindViewProxy(unittest.TestCase):
    def test_adopted_object_without_a_view_proxy_gets_the_stock_one(self):
        loft = SimpleNamespace(Name="Loft", Proxy=object(), ViewObject=SimpleNamespace(Proxy=None))
        rebind_proxies(_Doc([loft]), 0)
        self.assertEqual(loft.ViewObject.Proxy, 0)

    def test_an_existing_view_proxy_is_kept(self):
        custom = object()
        arr = SimpleNamespace(Name="Array", Proxy=object(), ViewObject=SimpleNamespace(Proxy=custom))
        rebind_proxies(_Doc([arr]), 0)
        self.assertIs(arr.ViewObject.Proxy, custom)

    def test_headless_objects_have_no_view(self):
        obj = SimpleNamespace(Name="Cut", Proxy=object())
        self.assertEqual(rebind_proxies(_Doc([obj]), 0), 1)


class FileColoursAfterMerge(unittest.TestCase):  # BUG-2444: a routed import's file colours reach the view
    def _doc(self, rows, objects):
        doc = _Doc(objects)
        doc.changedSince = lambda since: {"changed": rows}
        return doc

    def test_a_merged_file_colour_is_shown(self):
        wall = SimpleNamespace(Name="Wall", FileColours=[(0.447, 0.475, 0.502, 0.0)] * 6,
                               ViewObject=SimpleNamespace(ShapeColor=(0.8, 0.8, 0.8)))
        rebind_proxies(self._doc([(1, "Wall", ["Shape", "FileColours"])], [wall]), 0)
        self.assertEqual(wall.ViewObject.ShapeColor, (0.447, 0.475, 0.502))

    def test_per_face_colours_and_untouched_objects(self):
        red, blue = (1.0, 0.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0)
        part = SimpleNamespace(Name="Part", FileColours=[red, blue],
                               ViewObject=SimpleNamespace(ShapeColor=None, DiffuseColor=[]))
        mine = SimpleNamespace(Name="Mine", FileColours=[red], ViewObject=SimpleNamespace(ShapeColor=(0, 1, 0)))
        rebind_proxies(self._doc([(1, "Part", ["FileColours"]), (2, "Mine", ["Placement"])], [part, mine]), 0)
        self.assertEqual(part.ViewObject.DiffuseColor, [(1.0, 0.0, 0.0), (0.0, 0.0, 1.0)])
        self.assertEqual(mine.ViewObject.ShapeColor, (0, 1, 0))  # its file colours were not in this merge

    def test_headless_merge_keeps_the_colours_as_data_only(self):
        wall = SimpleNamespace(Name="Wall", FileColours=[(0.5, 0.5, 0.5, 0.0)])
        self.assertEqual(rebind_proxies(self._doc([(1, "Wall", ["FileColours"])], [wall]), 0), 0)


class StoredColourAfterMerge(unittest.TestCase):  # BUG-3550/3575/3770 (R505): a Fillet/Pull result made in a worker
    def _doc(self, rows, objects):
        doc = _Doc(objects)
        doc.changedSince = lambda since: {"changed": rows}
        return doc

    def test_a_carried_colour_is_shown_on_the_master_view(self):
        # carry_appearance set FoamCADColor on the new Fillet in the worker, where there is no view to show it
        fillet = SimpleNamespace(Name="Fillet", FoamCADColor=(1.0, 0.0, 0.0, 0.0), FoamCADTransparency=0,
                                 ViewObject=SimpleNamespace(ShapeColor=(0.8, 0.8, 0.8), Transparency=0))
        rebind_proxies(self._doc([(1, "Fillet", ["Base", "FoamCADColor", "FoamCADTransparency", "Shape"])],
                                 [fillet]), 0)
        self.assertEqual(fillet.ViewObject.ShapeColor, (1.0, 0.0, 0.0))

    def test_a_merge_that_left_the_colour_alone_leaves_the_view_alone(self):
        box = SimpleNamespace(Name="Box", FoamCADColor=(1.0, 0.0, 0.0, 0.0), FoamCADTransparency=0,
                              ViewObject=SimpleNamespace(ShapeColor=(0.0, 1.0, 0.0), Transparency=0))
        rebind_proxies(self._doc([(1, "Box", ["Placement", "Shape"])], [box]), 0)
        self.assertEqual(box.ViewObject.ShapeColor, (0.0, 1.0, 0.0))  # a native Set Appearance since then stays

    def test_assigning_the_view_proxy_keeps_the_painted_colour(self):
        # BUG-3550 (PLAN-027 AK): on the merged build the Pull result went grey again, because a Part FeaturePython
        # view resets ShapeAppearance to the default when its Proxy is assigned (rebind_proxies, then the GUI's
        # ViewProviderDirectEdit); the look shown before the assignment is put back
        grey, red = ["grey"], ["red"]

        class _View:
            ShapeAppearance = grey
            _proxy = None

            @property
            def Proxy(self):  # noqa: N802 - kernel API name
                return self._proxy

            @Proxy.setter
            def Proxy(self, value):  # noqa: N802
                self._proxy, self.ShapeAppearance = value, grey

            @property
            def ShapeColor(self):  # noqa: N802
                return (1.0, 0.0, 0.0) if self.ShapeAppearance == red else (0.8, 0.8, 0.8)

            @ShapeColor.setter
            def ShapeColor(self, value):  # noqa: N802
                self.ShapeAppearance = red if tuple(value) == (1.0, 0.0, 0.0) else grey

        pull = SimpleNamespace(Name="Pull", Proxy=object(), FoamCADColor=(1.0, 0.0, 0.0, 0.0), FoamCADTransparency=0,
                               ViewObject=_View())
        pull.ViewObject.Transparency = 0
        rebind_proxies(self._doc([(1, "Pull", ["FoamCADColor", "Proxy", "Shape"])], [pull]), 0)
        self.assertEqual(pull.ViewObject.Proxy, 0)
        self.assertEqual(pull.ViewObject.ShapeColor, (1.0, 0.0, 0.0))
        from foamcad.cad.appearance_style import set_view_proxy
        custom = object()
        set_view_proxy(pull.ViewObject, custom)  # the GUI's ViewProviderDirectEdit, after the merge
        self.assertIs(pull.ViewObject.Proxy, custom)
        self.assertEqual(pull.ViewObject.ShapeColor, (1.0, 0.0, 0.0))

    def test_a_scaled_result_takes_the_colour_of_the_body_it_replaces(self):
        # BUG-3770 (PLAN-027 AK): a Scale result is a replayed feature with no Base or Source; the one body it
        # consumed (its Params record) is where its colour comes from
        import json
        from foamcad.cad.assembly_operations import appearance_source
        body = SimpleNamespace(Name="Pull", TypeId="Part::FeaturePython")
        doc = SimpleNamespace(getObject=lambda name: body if name == "Pull" else None)
        scaled = SimpleNamespace(Name="Pull_Scaled", Document=doc, Params=json.dumps({"consumed": ["Pull"]}))
        self.assertIs(appearance_source(scaled), body)
        copy = SimpleNamespace(Name="Pull_Scaled", Document=doc, Params=json.dumps({"consumed": []}))
        self.assertIsNone(appearance_source(copy))
        self.assertIsNone(appearance_source(SimpleNamespace(Name="Box", Document=doc)))

    def test_a_scale_copy_takes_the_colour_of_the_body_it_was_made_from(self):
        # BUG-3770 (PLAN-027 AK): a copy consumes nothing; Scale names its source to carry_appearance
        from unittest import mock
        from foamcad.cad import assembly_operations as ops
        source = SimpleNamespace(Name="Pull", TypeId="Part::FeaturePython", FoamCADColor=(1.0, 0.0, 0.0, 0.0),
                                 FoamCADTransparency=0)

        class _Copy(SimpleNamespace):
            def addProperty(self, kind, name, *args):  # noqa: N802 - kernel API name
                setattr(self, name, None)

        copy = _Copy(Name="ScaledCopy", Document=None)
        with mock.patch.object(ops, "apply_appearance", lambda objects, force=False: []):
            self.assertTrue(ops.carry_appearance(copy, source))
        self.assertEqual(tuple(copy.FoamCADColor), (1.0, 0.0, 0.0))
        source_text = (Path(ops.__file__).parent / "scale_feature.py").read_text(encoding="utf-8")
        self.assertIn("carry_appearance(made, obj)", source_text)


if __name__ == "__main__":
    unittest.main()


class _Sketch(SimpleNamespace):
    def solve(self):
        self.solved = getattr(self, "solved", 0) + 1
        return 0


def _sketch(name, in_edit_name):
    sketch = _Sketch(Name=name, TypeId="Sketcher::SketchObject")
    gui_doc = SimpleNamespace(getInEdit=lambda: SimpleNamespace(Object=SimpleNamespace(Name=in_edit_name))
                              if in_edit_name else None)
    sketch.ViewObject = SimpleNamespace(Document=gui_doc, Proxy=0)
    return sketch


class EditedSketchSolvedAfterMerge(unittest.TestCase):
    """BUG-4202: a routed Sketch Fillet arrived as data (no solve), so the sketch in edit kept its old solver and its
    canvas showed the sharp corner while the Elements list had the arc. The merge solves a sketch it changed while
    that sketch is in edit (the solver update redraws it), as undo does."""

    def _doc(self, rows, objects):
        doc = _Doc(objects)
        doc.changedSince = lambda since: {"changed": rows}
        return doc

    def test_the_sketch_in_edit_is_solved_once(self):
        sketch = _sketch("Sketch", "Sketch")
        rebind_proxies(self._doc([(1, "Sketch", ["Geometry", "Constraints", "Shape"])], [sketch]), 0)
        self.assertEqual(getattr(sketch, "solved", 0), 1)

    def test_other_sketches_and_other_properties_are_left_alone(self):
        closed = _sketch("Closed", None)
        other = _sketch("Other", "Sketch")
        placed = _sketch("Sketch", "Sketch")
        rebind_proxies(self._doc([(1, "Closed", ["Geometry"]), (2, "Other", ["Constraints"]),
                                  (3, "Sketch", ["Placement"])], [closed, other, placed]), 0)
        self.assertEqual([getattr(s, "solved", 0) for s in (closed, other, placed)], [0, 0, 0])

    def test_headless_sketch_has_no_view(self):
        from foamcad.sched.executors import resolve_edited_sketch

        self.assertFalse(resolve_edited_sketch(_Sketch(Name="S", TypeId="Sketcher::SketchObject")))
        self.assertFalse(resolve_edited_sketch(SimpleNamespace(Name="Box", TypeId="Part::Box")))
