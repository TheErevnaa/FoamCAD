# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-7): per-face colour, stock material and edge style for CAD.APPEARANCE.SET."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.cad import appearance_style as style  # noqa: E402


class TestFaceColours(unittest.TestCase):
    def test_encode_and_decode_round_trip(self):
        self.assertEqual(style.encode_face_colours({3: (1.0, 0.0, 0.0), 1: (0.0, 0.0, 1.0)}),
                         ["1:#0000FF", "3:#FF0000"])
        self.assertEqual(style.decode_face_colours(["1:#0000FF", "3:#FF0000"]),
                         {1: (0.0, 0.0, 1.0), 3: (1.0, 0.0, 0.0)})

    def test_decode_skips_malformed_entries(self):
        self.assertEqual(style.decode_face_colours(["x", "2:#12", "4:#00FF00", ""]), {4: (0.0, 1.0, 0.0)})

    def test_merge_overrides_only_the_named_faces(self):
        merged = style.merge_face_colours(["1:#0000FF", "2:#00FF00"], [2, 5], (1.0, 0.0, 0.0))
        self.assertEqual(merged, ["1:#0000FF", "2:#FF0000", "5:#FF0000"])

    def test_merge_drops_faces_past_the_face_count(self):
        merged = style.merge_face_colours(["9:#0000FF", "1:#00FF00"], [2], (1.0, 0.0, 0.0), face_count=4)
        self.assertEqual(merged, ["1:#00FF00", "2:#FF0000"])

    def test_faces_are_validated(self):
        self.assertEqual(style.check_faces([3, 1, 3], 6), [1, 3])
        for bad in ([0], [7], ["a"], [True], [], "1"):
            with self.assertRaises(ValueError):
                style.check_faces(bad, 6)

    def test_faces_for_a_whole_body_appearance_per_face_list(self):
        listing = style.face_list((0.8, 0.8, 0.8), ["2:#FF0000"], 3)
        self.assertEqual(listing, [(0.8, 0.8, 0.8), (1.0, 0.0, 0.0), (0.8, 0.8, 0.8)])


class TestFaceTransparency(unittest.TestCase):
    """Wave V (F1, gate G-FT): a face entry may carry its transparency as a two-digit hex percent."""

    def test_an_opaque_face_keeps_the_short_form_and_old_entries_read_as_opaque(self):
        self.assertEqual(style.encode_face_appearance({1: ((0.0, 0.0, 1.0), 0)}), ["1:#0000FF"])
        self.assertEqual(style.decode_face_appearance(["1:#0000FF"]), {1: ((0.0, 0.0, 1.0), 0)})

    def test_transparency_round_trips_exactly(self):
        for percent in (1, 30, 70, 99, 100):
            items = style.encode_face_appearance({4: ((1.0, 0.0, 0.0), percent)})
            self.assertEqual(style.decode_face_appearance(items), {4: ((1.0, 0.0, 0.0), percent)})
        self.assertEqual(style.encode_face_appearance({4: ((1.0, 0.0, 0.0), 70)}), ["4:#FF000046"])

    def test_colour_only_readers_ignore_the_suffix(self):
        self.assertEqual(style.decode_face_colours(["4:#FF000046"]), {4: (1.0, 0.0, 0.0)})

    def test_transparency_merge_keeps_colour_and_a_colour_merge_keeps_transparency(self):
        merged = style.merge_face_appearance(["1:#0000FF"], [1, 2], transparency=70, base=(0.5, 0.5, 0.5))
        self.assertEqual(merged, ["1:#0000FF46", "2:#80808046"])
        self.assertEqual(style.merge_face_colours(merged, [1], (1.0, 0.0, 0.0)), ["1:#FF000046", "2:#80808046"])
        self.assertEqual(style.merge_face_appearance(merged, [1], transparency=0), ["1:#0000FF", "2:#80808046"])

    def test_new_face_entry_starts_from_what_the_body_shows(self):
        merged = style.merge_face_appearance([], [2], rgb=(1.0, 0.0, 0.0), base_transparency=30)
        self.assertEqual(merged, ["2:#FF00001E"])

    def test_rgba_list_has_opacity_as_alpha(self):
        listing = style.face_rgba((0.5, 0.5, 0.5), ["2:#FF000046"], 3)
        self.assertEqual(listing, [(0.5, 0.5, 0.5, 1.0), (1.0, 0.0, 0.0, 0.3), (0.5, 0.5, 0.5, 1.0)])
        self.assertEqual(style.face_rgba((0.5, 0.5, 0.5), [], 2, base_transparency=50)[0][3], 0.5)

    def test_transparency_is_validated(self):
        self.assertEqual(style.check_transparency(0), 0)
        for bad in (-1, 101, 70.5, "70", True, None):
            with self.assertRaises(ValueError):
                style.check_transparency(bad)

    def test_faces_past_the_face_count_are_dropped_with_their_transparency(self):
        merged = style.merge_face_appearance(["9:#0000FF46", "1:#00FF00"], [2], transparency=10, face_count=4)
        self.assertEqual(merged, ["1:#00FF00", "2:#CCCCCC0A"])


class TestEdgeStyle(unittest.TestCase):
    def test_line_width_is_a_positive_number_up_to_ten(self):
        self.assertEqual(style.check_line_width(2), 2.0)
        self.assertEqual(style.check_line_width(0.5), 0.5)
        for bad in (0, -1, 10.5, "2", True, None):
            with self.assertRaises(ValueError):
                style.check_line_width(bad)


class TestMaterialLookup(unittest.TestCase):
    LIBRARY = {"Steel": ((0.5, 0.5, 0.55), 0), "Glass": ((0.8, 0.9, 1.0), 70)}

    def test_lookup_is_case_insensitive(self):
        self.assertEqual(style.material_appearance("glass", self.LIBRARY), ((0.8, 0.9, 1.0), 70))

    def test_unknown_material_lists_the_choices(self):
        with self.assertRaises(ValueError) as caught:
            style.material_appearance("Unobtainium", self.LIBRARY)
        self.assertIn("Glass", str(caught.exception))
        self.assertIn("Steel", str(caught.exception))

    def test_stock_library_parses_colour_strings(self):
        self.assertEqual(style.parse_colour_string("(0.5, 0.25, 1.0, 1.0)"), (0.5, 0.25, 1.0))
        self.assertIsNone(style.parse_colour_string("nonsense"))


if __name__ == "__main__":
    unittest.main()
