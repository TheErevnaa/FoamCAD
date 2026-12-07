# SPDX-License-Identifier: LGPL-2.1-or-later
"""geometry_render_outline maths: pinhole convention, analytic box projection, contours (plain CPython + numpy)."""

from __future__ import annotations

import base64
import json
import struct
import sys
import unittest
import zlib
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import camera as cam  # noqa: E402
from foamcad.cad import outline  # noqa: E402

BOX = ((0.0, 0.0, 0.0), (100.0, 60.0, 40.0))  # 100 x 60 x 40 mm
SIZE = 1024


def box_mesh(low, high):
    (x0, y0, z0), (x1, y1, z1) = low, high
    v = np.array([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], dtype=float)
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6),
             (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return v, np.array(faces)


def look(direction, up, centre, distance, focal, size=SIZE, cx=None, cy=None):
    """A pinhole camera `distance` mm from `centre`, looking along `direction` with `up` upward on screen."""
    z = np.asarray(direction, float) / np.linalg.norm(direction)
    y = -np.asarray(up, float)
    y = y - z * (y @ z)
    y /= np.linalg.norm(y)
    x = np.cross(y, z)
    R = np.array([x, y, z])
    eye = np.asarray(centre, float) - z * distance
    t = -R @ eye
    K = [[focal, 0.0, (size - 1) / 2.0 if cx is None else cx], [0.0, focal, (size - 1) / 2.0 if cy is None else cy],
         [0.0, 0.0, 1.0]]
    return {"K": K, "R": R.tolist(), "t": t.tolist(), "width": size, "height": size}


AXIS_VIEWS = {"+x": ((1, 0, 0), (0, 0, 1)), "-x": ((-1, 0, 0), (0, 0, 1)), "+y": ((0, 1, 0), (0, 0, 1)),
              "-y": ((0, -1, 0), (0, 0, 1)), "+z": ((0, 0, 1), (0, 1, 0)), "-z": ((0, 0, -1), (0, 1, 0))}


def png_pixels(data: bytes):
    """Decode an 8-bit greyscale, filter-0 PNG as written by render.encode_png."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height, depth, colour = struct.unpack(">IIBB", data[16:26])
    pos, idat = 8, b""
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        if data[pos + 4:pos + 8] == b"IDAT":
            idat += data[pos + 8:pos + 8 + length]
        pos += 12 + length
    raw = zlib.decompress(idat)
    rows = [raw[r * (width + 1) + 1:(r + 1) * (width + 1)] for r in range(height)]
    return colour, np.array([list(row) for row in rows], dtype=np.uint8)


class TestPinholeConvention(unittest.TestCase):
    def test_camera_looks_along_plus_z_and_image_y_is_down(self):
        camera = cam.PinholeCamera.from_dict({"K": [[100, 0, 50], [0, 100, 40], [0, 0, 1]],
                                              "R": np.eye(3).tolist(), "t": [0, 0, 0], "width": 101,
                                              "height": 81})
        u, v, z = camera.project([[0, 0, 10], [1, 0, 10], [0, 1, 10], [0, 0, -10]])
        self.assertEqual((u[0], v[0], z[0]), (50, 40, 10))  # on the axis: the principal point
        self.assertGreater(u[1], 50)  # +x camera is right
        self.assertGreater(v[2], 40)  # +y camera is down in the image
        self.assertTrue(np.isnan(u[3]))  # behind the camera

    def test_world_up_is_up_in_the_image(self):
        data = look((0, 1, 0), (0, 0, 1), (0, 0, 0), 500.0, 800.0, size=200)
        camera = cam.PinholeCamera.from_dict(data)
        _u, v, _z = camera.project([[0, 0, 0], [0, 0, 50]])
        self.assertLess(v[1], v[0])

    def test_matches_the_eye_target_camera(self):
        camera = cam.Camera.from_dict({"eye": [300, -400, 250], "target": [10, 20, 5], "fov": 35,
                                       "width": 640, "height": 480})
        pinhole = cam.PinholeCamera.from_camera(camera)
        for point in ([0, 0, 0], [50, -20, 30], [-40, 60, 10]):
            x, y, _d = camera.project(point)
            u, v, _z = pinhole.project([point])
            self.assertAlmostEqual(u[0], x - 0.5, places=6)  # Camera centres pixels at i + 0.5
            self.assertAlmostEqual(v[0], y - 0.5, places=6)

    def test_invalid_cameras_name_the_field(self):
        good = look((0, 0, 1), (0, 1, 0), (0, 0, 0), 100, 100, size=64)
        cases = {"K": {**good, "K": [[1, 0], [0, 1]]}, "R must be a rotation": {**good, "R": [[2, 0, 0], [0, 1, 0],
                                                                                              [0, 0, 1]]},
                 "determinant": {**good, "R": [[-1, 0, 0], [0, 1, 0], [0, 0, 1]]}, "t": {**good, "t": [0, 0]},
                 "width": {**good, "width": 0}, "unknown": {**good, "fov": 3}, "needs": {"K": good["K"]}}
        for text, data in cases.items():
            with self.assertRaises(outline.OutlineError) as caught:
                outline.parse_cameras([data])
            self.assertIn(text, str(caught.exception))
        with self.assertRaises(outline.OutlineError):
            outline.parse_cameras([])
        with self.assertRaises(outline.OutlineError):
            outline.parse_tessellation({"linear": -1})


class TestBoxFromSixAxisCameras(unittest.TestCase):
    """Acceptance: a 100 x 60 x 40 mm box from six axis cameras matches the analytic projection within 1 px."""

    def test_rectangles_match_the_analytic_projection(self):
        vertices, triangles = box_mesh(*BOX)
        centre = (np.array(BOX[0]) + np.array(BOX[1])) / 2.0
        corners = vertices
        cameras = [look(d, up, centre, 400.0, 1800.0) for d, up in AXIS_VIEWS.values()]
        views = outline.render_views(vertices, triangles, outline.parse_cameras(cameras), output="both")
        json.dumps(views)  # plain JSON types only (an MCP result)
        for (name, _), data, view in zip(AXIS_VIEWS.items(), cameras, views):
            u, v, _z = cam.PinholeCamera.from_dict(data).project(corners)
            analytic = (u.min(), v.min(), u.max(), v.max())  # the near face: the convex hull of the corners
            xmin, ymin, xmax, ymax = view["bbox_px"]
            with self.subTest(view=name):
                # filled pixels are those whose centre is inside: ceil(low) .. floor(high)
                for got, want in ((xmin, analytic[0]), (ymin, analytic[1]), (xmax, analytic[2]),
                                  (ymax, analytic[3])):
                    self.assertLessEqual(abs(got - want), 1.0)
                self.assertLessEqual(abs((xmax - xmin + 1) - (analytic[2] - analytic[0])), 1.0)
                self.assertLessEqual(abs((ymax - ymin + 1) - (analytic[3] - analytic[1])), 1.0)
                self.assertGreater(analytic[2] - analytic[0], 300)  # a large picture, not a trivial one
                area = (analytic[2] - analytic[0]) * (analytic[3] - analytic[1])
                perimeter = 2 * ((analytic[2] - analytic[0]) + (analytic[3] - analytic[1]))
                self.assertLessEqual(abs(view["area_px"] - area), perimeter)
                outer = [c for c in view["contours"] if not c["hole"]]
                self.assertEqual(len(view["contours"]), 1)
                points = np.array(outer[0]["points"])
                for got, want in zip((points[:, 0].min(), points[:, 1].min(), points[:, 0].max(),
                                      points[:, 1].max()), analytic):
                    self.assertLessEqual(abs(got - want), 1.0)

    def test_the_six_views_differ_as_the_faces_do(self):
        vertices, triangles = box_mesh(*BOX)
        centre = (np.array(BOX[0]) + np.array(BOX[1])) / 2.0
        views = outline.render_views(vertices, triangles, outline.parse_cameras(
            [look(d, up, centre, 400.0, 1800.0) for d, up in AXIS_VIEWS.values()]), output="mask")
        sizes = {name: (v["bbox_px"][2] - v["bbox_px"][0], v["bbox_px"][3] - v["bbox_px"][1])
                 for name, v in zip(AXIS_VIEWS, views)}
        # along x the face is 60 (y) x 40 (z); along y 100 x 40; along z 100 x 60: widths order as the mm do
        self.assertLess(sizes["+x"][0], sizes["+y"][0])
        self.assertLess(sizes["+y"][1], sizes["+z"][1])

    def test_mask_png_depth_and_normals(self):
        vertices, triangles = box_mesh(*BOX)
        centre = (np.array(BOX[0]) + np.array(BOX[1])) / 2.0
        camera = look((0, 1, 0), (0, 0, 1), centre, 400.0, 600.0, size=256)  # looks at the y = 0 face
        view = outline.render_views(vertices, triangles, outline.parse_cameras([camera]), output="mask",
                                    depth=True, normals=True)[0]
        colour, pixels = png_pixels(base64.b64decode(view["mask"]["data"]))
        self.assertEqual(colour, 0)
        self.assertEqual(int((pixels == 255).sum()), view["area_px"])
        self.assertEqual(set(np.unique(pixels)), {0, 255})
        depth = np.frombuffer(base64.b64decode(view["depth"]["data"]), dtype="<f4").reshape(view["depth"]["shape"])
        self.assertAlmostEqual(float(depth[128, 128]), 400.0 - 30.0, places=2)  # centre to the near face
        self.assertTrue(np.isnan(depth[0, 0]))
        normals = np.frombuffer(base64.b64decode(view["normals"]["data"]), dtype="<f4").reshape(256, 256, 3)
        np.testing.assert_allclose(normals[128, 128], (0, 0, -1), atol=1e-6)  # faces the camera
        self.assertNotIn("contours", view)

    def test_files_instead_of_inline_data(self):
        vertices, triangles = box_mesh(*BOX)
        written = []
        view = outline.render_views(vertices, triangles, outline.parse_cameras(
            [look((0, 0, -1), (0, 1, 0), (50, 30, 20), 300, 300, size=64)]), output="mask", depth=True,
            write=lambda i, kind, payload: written.append(kind) or f"/x/camera{i}_{kind}")[0]
        self.assertEqual(written, ["mask", "depth"])
        self.assertEqual(view["mask"]["path"], "/x/camera0_mask")
        self.assertNotIn("data", view["mask"])


class TestRasterizer(unittest.TestCase):
    def test_scanline_fill_matches_a_per_pixel_reference(self):
        from foamcad.cad import render

        rng = np.random.default_rng(7)
        width, height, count = 48, 40, 60
        sx, sy = rng.uniform(-5, width + 5, 3 * count), rng.uniform(-5, height + 5, 3 * count)
        depth = rng.uniform(1.0, 10.0, 3 * count)
        tris = np.arange(3 * count).reshape(-1, 3)
        zbuf, seen = render.rasterize(sx, sy, depth, tris, width, height, perspective=True)
        ref_z = np.full((height, width), np.inf)
        px, py = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
        for (i0, i1, i2) in tris:
            (x0, x1, x2), (y0, y1, y2) = sx[[i0, i1, i2]], sy[[i0, i1, i2]]
            area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
            w0 = ((x1 - px) * (y2 - py) - (x2 - px) * (y1 - py)) / area
            w1 = ((x2 - px) * (y0 - py) - (x0 - px) * (y2 - py)) / area
            w2 = 1 - w0 - w1
            inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
            z = 1.0 / (w0 / depth[i0] + w1 / depth[i1] + w2 / depth[i2])
            ref_z = np.where(inside & (z < ref_z), z, ref_z)
        np.testing.assert_array_equal(np.isfinite(zbuf), np.isfinite(ref_z))
        np.testing.assert_allclose(zbuf[np.isfinite(zbuf)], ref_z[np.isfinite(ref_z)], rtol=1e-9)
        self.assertTrue(((seen >= 0) == np.isfinite(zbuf)).all())


class TestContours(unittest.TestCase):
    def test_rectangle_outline_is_half_a_pixel_outside_the_pixels(self):
        mask = np.zeros((20, 30), bool)
        mask[5:11, 4:20] = True  # pixels x 4..19, y 5..10
        (only,) = outline.contours(mask)
        points = np.array(only["points"])
        self.assertFalse(only["hole"])
        self.assertEqual((points[:, 0].min(), points[:, 0].max()), (3.5, 19.5))
        self.assertEqual((points[:, 1].min(), points[:, 1].max()), (4.5, 10.5))
        self.assertEqual(len(points), 8)  # four sides, corners cut at 45 degrees
        area2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, np.roll(points, -1, axis=0)))
        self.assertGreater(area2, 0)  # clockwise on screen (y down): the set pixels on the right

    def test_hole_and_separate_parts(self):
        mask = np.zeros((20, 20), bool)
        mask[2:12, 2:12] = True
        mask[5:8, 5:8] = False  # a hole
        mask[15, 15] = True  # a lone pixel
        found = outline.contours(mask)
        self.assertEqual(sorted(c["hole"] for c in found), [False, False, True])
        hole = next(c for c in found if c["hole"])
        points = np.array(hole["points"])
        self.assertEqual((points[:, 0].min(), points[:, 0].max()), (4.5, 7.5))

    def test_diagonal_pixels_are_separate_outlines(self):
        mask = np.zeros((4, 4), bool)
        mask[1, 1] = mask[2, 2] = True
        self.assertEqual(len(outline.contours(mask)), 2)

    def test_empty_mask(self):
        mask = np.zeros((8, 8), bool)
        self.assertEqual(outline.contours(mask), [])
        self.assertIsNone(outline.bbox(mask))


if __name__ == "__main__":
    unittest.main()
