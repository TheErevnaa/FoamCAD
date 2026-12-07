# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-42: blueprint underlay helpers (`foamcad.cad.reference_image`)."""

import struct
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import reference_image as ri  # noqa: E402


def png(width, height):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def jpeg(width, height):
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


def bmp(width, height):
    return b"BM" + b"\x00" * 16 + struct.pack("<ii", width, height) + b"\x00" * 30


class ImageSizeTest(unittest.TestCase):
    def test_png(self):
        self.assertEqual(ri.image_size(png(40, 20)), (40, 20))

    def test_jpeg_skips_to_the_frame_header(self):
        self.assertEqual(ri.image_size(jpeg(640, 480)), (640, 480))

    def test_bmp_top_down_height_is_positive(self):
        self.assertEqual(ri.image_size(bmp(300, -200)), (300, 200))

    def test_unknown_or_truncated(self):
        self.assertIsNone(ri.image_size(b"GIF89a" + b"\x00" * 20))
        self.assertIsNone(ri.image_size(b"\xff\xd8\xff"))
        self.assertIsNone(ri.image_size(b""))


class FitSizeTest(unittest.TestCase):
    def test_pixels_at_one_mm(self):
        self.assertEqual(ri.fit_size((40, 20)), (40.0, 20.0))

    def test_one_side_keeps_the_aspect(self):
        self.assertEqual(ri.fit_size((40, 20), width=100.0), (100.0, 50.0))
        self.assertEqual(ri.fit_size((40, 20), height=10.0), (20.0, 10.0))

    def test_both_sides_need_no_pixels(self):
        self.assertEqual(ri.fit_size(None, 3.0, 4.0), (3.0, 4.0))

    def test_unreadable_picture_needs_both(self):
        with self.assertRaises(ValueError):
            ri.fit_size(None, width=3.0)


class ScaleAboutTest(unittest.TestCase):
    def test_first_point_stays_put(self):
        factor, base = ri.scale_about((0.0, 0.0), (10.0, 0.0), (20.0, 0.0), 1000.0)
        self.assertEqual(factor, 100.0)
        # The centre was 10 mm left of p1; it is now 1000 mm left of it.
        self.assertEqual(base, (-990.0, 0.0))

    def test_diagonal(self):
        factor, base = ri.scale_about((5.0, 5.0), (1.0, 1.0), (4.0, 5.0), 10.0)
        self.assertAlmostEqual(factor, 2.0)
        self.assertEqual(base, (9.0, 9.0))

    def test_refusals(self):
        with self.assertRaises(ValueError):
            ri.scale_about((0, 0), (1, 1), (1, 1), 5.0)
        with self.assertRaises(ValueError):
            ri.scale_about((0, 0), (0, 0), (1, 0), 0.0)


class PlanesTest(unittest.TestCase):
    def test_free_axis_is_the_one_not_in_the_plane(self):
        for plane, (_, _, free) in ri.PLANES.items():
            self.assertNotIn("XYZ"[free], plane)

    def test_yz_rotation_maps_x_to_y_and_y_to_z(self):
        # 120 deg about (1, 1, 1) cycles X -> Y -> Z.
        axis, angle, _ = ri.PLANES["YZ"]
        self.assertEqual((axis, angle), ((1, 1, 1), 120.0))


if __name__ == "__main__":
    unittest.main()
