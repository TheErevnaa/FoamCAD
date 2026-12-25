# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4640: Wireframe drew white edges on the light background.

The fan document was made on the dark background, where the automatic line colour is white, and its objects kept
white edges after the switch to the Light theme. An object whose line or point colour is still an automatic value
(white, black, the stock near-black) now follows the background; a user's own colour stays. Plain CPython.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui import theme_lines as tl  # noqa: E402


class LinesFollowBackground(unittest.TestCase):
    def test_packed_reads_view_colours(self):
        self.assertEqual(tl.packed((1.0, 1.0, 1.0, 0.0)), tl.WHITE)
        self.assertEqual(tl.packed((0.0, 0.0, 0.0)), tl.BLACK)
        self.assertEqual(tl.packed((25 / 255, 25 / 255, 25 / 255, 0.0)), tl.STOCK_LINE)

    def test_white_edges_turn_black_on_a_light_background(self):
        wanted = tl.line_colour_for([0xF7F7F7FF])
        self.assertEqual(wanted, tl.BLACK)
        self.assertTrue(tl.follows_background((1.0, 1.0, 1.0, 0.0), wanted))
        self.assertTrue(tl.follows_background((25 / 255, 25 / 255, 25 / 255, 0.0), wanted))
        self.assertFalse(tl.follows_background((0.0, 0.0, 0.0, 0.0), wanted))

    def test_a_chosen_colour_stays(self):
        self.assertFalse(tl.follows_background((0.8, 0.1, 0.1, 0.0), tl.BLACK))
        self.assertFalse(tl.follows_background((0.8, 0.1, 0.1, 0.0), tl.WHITE))

    def test_vertices_of_a_new_or_opened_document_go_with_their_edges(self):
        """BUG-5014: a new document's first objects, and those of a file made on this background, got white vertices."""
        stock, white = tl.as_tuple(tl.STOCK_LINE), tl.as_tuple(tl.WHITE)
        fits = {"LineColor": white, "PointColor": stock}
        self.assertEqual(tl.names_to_recolour(fits, tl.WHITE, edges_decide=True), [])
        self.assertEqual(tl.names_to_recolour(fits, tl.WHITE), ["PointColor"])  # the background changed
        self.assertEqual(tl.names_to_recolour(fits, tl.BLACK, edges_decide=True), ["LineColor", "PointColor"])
        self.assertEqual(tl.names_to_recolour({"LineColor": None, "PointColor": stock}, tl.WHITE, edges_decide=True), [])

    def test_round_trip(self):
        for colour in (tl.WHITE, tl.BLACK):
            self.assertEqual(tl.packed(tl.as_tuple(colour)), colour)


if __name__ == "__main__":
    unittest.main()
