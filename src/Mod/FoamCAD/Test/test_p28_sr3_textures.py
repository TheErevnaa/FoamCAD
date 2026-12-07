# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 A4 (SR-3): textures through CAD.APPEARANCE.SET, the procedural gallery and the box projection.

Runs without FoamCAD (fake document objects)."""

from __future__ import annotations

import os
import struct
import sys
import tempfile
import types
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import assembly_operations as ops  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import textures as tx  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


class Box:
    DiagonalLength = 173.2


class Shape:
    BoundBox = Box()
    Faces = [object()] * 6


class Body:
    TypeId = "Part::Feature"

    def __init__(self, name):
        self.Name = self.Label = name
        self.PropertiesList = ["Label", "Shape"]
        self.Shape = Shape()
        self.ViewObject = None
        self.InList, self.OutList = [], []

    def addProperty(self, _type, name, *_args):
        self.PropertiesList.append(name)
        setattr(self, name, "")

    def removeProperty(self, name):
        self.PropertiesList.remove(name)
        delattr(self, name)

    def setEditorMode(self, *_args):
        pass

    def isDerivedFrom(self, _type):
        return False


class Doc:
    Name = "D"

    def __init__(self, *bodies):
        self.Objects = list(bodies)

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


def run(doc, **params):
    op = "CAD.APPEARANCE.SET"
    command = Command(op, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION), op + "-t", params)
    ctx = HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                         regions=types.SimpleNamespace(), policy=types.SimpleNamespace(), document=doc)
    ops.set_appearance(ctx)
    return ctx


def decode(png: bytes):
    """(width, height, rows of RGB bytes) of a PNG written by textures._png."""
    width, height = struct.unpack(">II", png[16:24])
    at = png.index(b"IDAT")
    length = struct.unpack(">I", png[at - 4:at])[0]
    raw = zlib.decompress(png[at + 4:at + 4 + length])
    stride = width * 3 + 1
    return width, height, [raw[r * stride + 1:(r + 1) * stride] for r in range(height)]


class GalleryTests(unittest.TestCase):
    def test_every_gallery_picture_is_a_png_of_the_stated_size(self):
        for name in m.TEXTURE_GALLERY:
            png = tx.gallery_png(name, 32)
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"), name)
            width, height, rows = decode(png)
            self.assertEqual((width, height, len(rows[0])), (32, 32, 96), name)

    def test_pictures_differ_and_repeat_exactly(self):
        self.assertEqual(len({tx.gallery_png(name, 32) for name in m.TEXTURE_GALLERY}), len(m.TEXTURE_GALLERY))
        self.assertEqual(tx._draw("Wood", 32), tx._draw("Wood", 32))  # fixed seeds: the same bytes

    def test_tiles_meet_without_a_seam(self):
        """Opposite borders of each picture are close: the tile repeats without a visible edge."""
        for name in ("Wood", "Concrete", "Brushed metal", "Plastic grain"):
            _w, _h, rows = decode(tx.gallery_png(name, 64))
            top, bottom = rows[0], rows[-1]
            jump = max(abs(a - b) for a, b in zip(top, bottom))
            inner = max(abs(a - b) for a, b in zip(rows[31], rows[32]))
            self.assertLessEqual(jump, max(inner, 1) * 3 + 12, name)

    def test_names_are_forgiving(self):
        self.assertEqual(tx.gallery_name("brushed_metal"), "Brushed metal")
        self.assertEqual(tx.gallery_name("Carbon Fiber"), "Carbon fibre")
        self.assertIsNone(tx.gallery_name("Marble"))

    def test_write_gallery_writes_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = tx.write_gallery("checker", folder)
            self.assertTrue(os.path.isfile(path))
            stamp = os.stat(path).st_mtime_ns
            self.assertEqual(tx.write_gallery("Checker", folder), path)
            self.assertEqual(os.stat(path).st_mtime_ns, stamp)


class ProjectionTests(unittest.TestCase):
    def test_box_projection_uses_the_axis_each_triangle_faces(self):
        points = [(0, 0, 5), (10, 0, 5), (0, 20, 5), (3, 0, 0), (3, 7, 0), (3, 0, 9)]
        index = [0, 1, 2, -1, 3, 4, 5, -1]
        pts, normals, uv, count = tx.box_projection(points, index)
        self.assertEqual(count, 2)
        self.assertEqual(len(pts), 6)
        self.assertEqual(uv[:3], [(0, 0), (10, 0), (0, 20)])  # +Z face: (x, y) in mm
        self.assertEqual(uv[3:], [(0, 0), (7, 0), (0, 9)])  # +X face: (y, z)
        self.assertEqual(normals[0], (0.0, 0.0, 1.0))

    def test_surface_normals_choose_the_side(self):
        points = [(0, 0, 0), (0, 10, 0), (10, 0, 0)]  # clockwise seen from +Z
        _p, _n, uv, _c = tx.box_projection(points, [0, 1, 2, -1], [(0, 0, 1)] * 3)
        self.assertEqual(uv, [(0, 0), (0, 10), (10, 0)])  # mirrored back: read from +Z like the others
        _p, _n, uv, _c = tx.box_projection(points, [0, 1, 2, -1], [(0, 0, -1)] * 3)
        self.assertEqual(uv, [(0, 0), (0, 10), (-10, 0)])

    def test_limit_and_polygons(self):
        points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
        _p, _n, _uv, count = tx.box_projection(points, [0, 1, 2, 3, -1, 0, 2, 3, -1], max_triangles=1)
        self.assertEqual(count, 1)


class AppearanceTextureTests(unittest.TestCase):
    def setUp(self):
        self.box, self.other = Body("Box"), Body("Other")
        self.doc = Doc(self.box, self.other)

    def test_gallery_texture_is_embedded_with_the_default_tile(self):
        ctx = run(self.doc, objects=["Box"], texture="wood")
        self.assertTrue(os.path.isfile(self.box.TextureImage))
        self.assertEqual(tx.source_name(self.box), "Wood")
        self.assertEqual(self.box.TextureScale, 90.0)  # half of 173.2, one significant figure
        self.assertEqual(self.box.TextureRotation, 0.0)
        payload = ctx.artifacts[-1].payload
        self.assertEqual(payload["changed"], ["Box"])
        self.assertEqual(payload["texture"]["Box"]["texture"], "Wood")
        self.assertNotIn(m.TEXTURE_IMAGE, self.other.PropertiesList)

    def test_tile_size_and_rotation(self):
        run(self.doc, objects=["Box"], texture="Checker", texture_scale=25, texture_rotation=450)
        self.assertEqual((self.box.TextureScale, self.box.TextureRotation), (25.0, 90.0))
        run(self.doc, objects=["Box"], texture_rotation=30)  # the picture stays, the tile turns
        self.assertEqual((tx.source_name(self.box), self.box.TextureScale, self.box.TextureRotation),
                         ("Checker", 25.0, 30.0))
        run(self.doc, objects=["Box"], texture_fit=True)
        self.assertEqual(self.box.TextureScale, 90.0)
        run(self.doc, objects=["Box"], texture="Concrete")  # a new picture keeps the tile
        self.assertEqual((self.box.TextureScale, self.box.TextureRotation), (90.0, 30.0))

    def test_quantities_are_converted(self):
        from foamcad.facade.envelope import Quantity

        run(self.doc, objects=["Box"], texture="Wood", texture_scale=Quantity(2.0, "cm"),
            texture_rotation=Quantity(0.5, "rad"))
        self.assertAlmostEqual(self.box.TextureScale, 20.0)
        self.assertAlmostEqual(self.box.TextureRotation, 28.6478897565, places=6)

    def test_users_image(self):
        with tempfile.TemporaryDirectory() as folder:
            image = os.path.join(folder, "oak.png")
            with open(image, "wb") as handle:
                handle.write(tx.gallery_png("Wood", 8))
            run(self.doc, objects=["Box"], texture=image)
            self.assertEqual(self.box.TextureImage, image)
            self.assertEqual(tx.source_name(self.box), "oak.png")

    def test_none_and_default_look_take_it_away(self):
        run(self.doc, objects=["Box", "Other"], texture="Wood")
        ctx = run(self.doc, objects=["Box"], texture="None")
        self.assertFalse(any(name in self.box.PropertiesList for name in m.TEXTURE_FIELDS))
        self.assertEqual(ctx.artifacts[-1].payload["texture"]["Box"]["texture"], "None")
        run(self.doc, objects=["Other"], color="#ff0000", transparency=40)
        run(self.doc, objects=["Other"], default_look=True)
        self.assertFalse(tx.has_texture(self.other))
        self.assertEqual(tuple(round(c, 3) for c in self.other.FoamCADColor), (0.8, 0.8, 0.8))
        self.assertEqual(self.other.FoamCADTransparency, 0)

    def test_refusals_say_why(self):
        for params, reason in (
                ({"texture": "Marble"}, "neither a gallery name"),
                ({"texture": "C:/no/such/file.png"}, "does not exist"),
                ({"texture": os.path.abspath(__file__)}, "is not an image"),
                ({"texture": "Wood", "texture_scale": 0}, "above 0"),
                ({"texture_rotation": 10}, "has no texture"),
                ({"texture": "Wood", "default_look": True}, "cannot be given with a texture"),
                ({"texture": "Wood", "texture_fit": True, "texture_scale": 5}, "not both"),
                ({"texture_fit": "yes"}, "true or false")):
            with self.subTest(params=params), self.assertRaisesRegex(GeometryError, reason):
                run(self.doc, objects=["Box"], **params)

    def test_nothing_given_still_refused(self):
        with self.assertRaisesRegex(GeometryError, "give color"):
            run(self.doc, objects=["Box"])

    def test_schema_lists_the_texture_keys(self):
        from foamcad.facade.param_spec import SPEC

        keys = set(SPEC["CAD.APPEARANCE.SET"])
        self.assertTrue(set(tx.TEXTURE_KEYS) <= keys)


if __name__ == "__main__":
    unittest.main()
