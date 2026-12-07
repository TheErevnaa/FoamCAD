"""BUG-3648 (owner D19): Appearance transparency applies to what is picked.

A picked face is transparent alone; a picked body is transparent as a whole. CAD.APPEARANCE.SET stores it on the
body (``FoamCADFaceColors`` ``N:#RRGGBBTT``, ``FoamCADTransparency``) and paints it on the view's per-face
``ShapeAppearance`` materials. The view stand-in follows upstream 1.1: ``ShapeColor`` and ``Transparency`` read the
first face's material, and writing them sets every face.
"""

from __future__ import annotations

try:  # BUG-2590
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.cad.assembly_operations import apply_appearance, set_appearance  # noqa: E402

try:
    from test_assembly_operations import FolderDoc, context  # noqa: E402
except ImportError:  # imported as Test.<module>
    from Test.test_assembly_operations import FolderDoc, context  # noqa: E402


class Material:
    def __init__(self, DiffuseColor=(0.8, 0.8, 0.8), AmbientColor=(0.2, 0.2, 0.2), SpecularColor=(0.0, 0.0, 0.0),
                 EmissiveColor=(0.0, 0.0, 0.0), Shininess=0.9, Transparency=0.0):
        self.DiffuseColor = tuple(DiffuseColor)[:3]
        self.AmbientColor, self.SpecularColor, self.EmissiveColor = AmbientColor, SpecularColor, EmissiveColor
        self.Shininess, self.Transparency = Shininess, Transparency


class View:
    def __init__(self):
        self.ShapeAppearance = [Material()]
        self.writes = 0

    def __setattr__(self, name, value):
        if name == "ShapeAppearance":
            self.__dict__["writes"] = self.__dict__.get("writes", 0) + 1
        object.__setattr__(self, name, value)

    @property
    def ShapeColor(self):  # noqa: N802 - FoamCAD API
        return self.ShapeAppearance[0].DiffuseColor

    @ShapeColor.setter
    def ShapeColor(self, rgb):  # noqa: N802
        for material in self.ShapeAppearance:
            material.DiffuseColor = tuple(rgb)[:3]

    @property
    def Transparency(self):  # noqa: N802
        return int(round(self.ShapeAppearance[0].Transparency * 100))

    @Transparency.setter
    def Transparency(self, percent):  # noqa: N802
        for material in self.ShapeAppearance:
            material.Transparency = percent / 100.0

    def addProperty(self, type_id, name, group, doc, attr):  # noqa: N802
        setattr(self, name, None)

    def alphas(self):
        return [round(m.Transparency * 100) for m in self.ShapeAppearance]


class FaceTransparencyTests(unittest.TestCase):
    def setUp(self):
        modules = patch_modules({"FoamApp": types.SimpleNamespace(Material=Material)})
        modules.start()
        self.addCleanup(modules.stop)
        self.doc = FolderDoc()
        self.box = self.doc.addObject("Part::Box", "Box")
        self.box.Shape = types.SimpleNamespace(Faces=[None] * 6)

        def add(type_id, name, group, doc, attr):
            setattr(self.box, name, None)
        self.box.addProperty = add
        self.box.ViewObject = self.view = View()

    def run_op(self, **params):
        ctx = context(self.doc, "CAD.APPEARANCE.SET", objects=["Box"], **params)
        set_appearance(ctx)
        return ctx

    def test_one_picked_face_alone_turns_transparent(self):
        ctx = self.run_op(faces=[3], color="#CCCCCC", transparency=70)  # what the Appearance form sends
        self.assertEqual(self.view.alphas(), [0, 0, 70, 0, 0, 0])
        self.assertEqual(self.box.FoamCADTransparency, 0)  # the body's own transparency is unchanged
        self.assertEqual(self.box.FoamCADFaceColors, ["3:#CCCCCC46"])  # saved with the document
        self.assertEqual([ref.identifier for ref in ctx.modified], ["Box"])  # one recorded change

    def test_transparency_alone_on_a_face_keeps_its_colour(self):
        self.run_op(faces=[2], color="#FF0000")
        self.run_op(faces=[2], transparency=40)
        self.assertEqual(self.view.ShapeAppearance[1].DiffuseColor, (1.0, 0.0, 0.0))
        self.assertEqual(self.view.alphas(), [0, 40, 0, 0, 0, 0])

    def test_a_transparent_first_face_is_not_read_as_a_native_change(self):
        self.run_op(faces=[1], transparency=70)
        self.assertEqual(self.view.Transparency, 70)  # upstream reads Face1's material
        self.run_op(faces=[4], color="#00FF00")
        self.assertEqual(self.box.FoamCADTransparency, 0)
        self.assertEqual(self.view.alphas(), [70, 0, 0, 0, 0, 0])

    def test_a_picked_body_turns_transparent_as_a_whole(self):
        self.run_op(faces=[3], color="#FF0000", transparency=70)
        self.run_op(transparency=50)
        self.assertEqual(self.view.alphas(), [50] * 6)
        self.assertEqual(self.view.ShapeAppearance[2].DiffuseColor, (1.0, 0.0, 0.0))  # face colour kept

    def test_a_body_at_the_first_faces_value_still_covers_every_face(self):
        self.run_op(faces=[1], transparency=70)
        self.run_op(transparency=70)  # the view's Transparency already reads 70: must not be a no-op
        self.assertEqual(self.view.alphas(), [70] * 6)

    def test_a_whole_body_colour_leaves_no_stale_face_transparency(self):
        self.run_op(faces=[5], transparency=70)
        self.run_op(color="#0000FF")
        self.assertEqual(self.view.alphas(), [0] * 6)
        self.assertEqual(self.box.FoamCADFaceColors, [])

    def test_a_reopened_document_shows_the_stored_face_transparency(self):
        del self.box.ViewObject  # authored headless
        self.run_op(faces=[6], transparency=25)
        self.box.ViewObject = view = View()
        self.assertEqual(apply_appearance([self.box]), ["Box"])
        self.assertEqual(view.alphas(), [0, 0, 0, 0, 0, 25])

    def test_faces_need_colour_or_transparency(self):
        from foamcad.cad.handlers import GeometryError
        with self.assertRaisesRegex(GeometryError, "faces needs color, transparency or material"):
            self.run_op(faces=[1], edge_color="#000000")


if __name__ == "__main__":
    unittest.main()
