# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3623: a view_capture reply says how its pixels map onto the pixels input_pointer takes (a 1584 px capture
of a 1224 px view missed every pick read off it). Plain CPython; the GUI wiring is a source guard."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.agent.view_tools import pick_space  # noqa: E402


class CapturePickSpace(unittest.TestCase):
    def test_same_aspect_gives_a_scale(self):
        space = pick_space((1224, 918), (1632, 1224))
        self.assertEqual((space["width"], space["height"], space["origin"]), (1224, 918, [0, 0]))
        self.assertAlmostEqual(space["scale"], 1632 / 1224, places=5)

    def test_other_aspect_says_so(self):
        space = pick_space((1224, 700), (1584, 960))
        self.assertIsNone(space["scale"])
        self.assertIn("1224 x 700", space["note"])

    def test_window_grab_gives_the_view_origin(self):
        space = pick_space((1224, 700), (2560, 1400), (300, 180), 1.25)
        self.assertEqual((space["origin"], space["scale"]), ([300, 180], 1.25))

    def test_capture_reply_carries_it(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Gui", "agent_session.py")
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        self.assertEqual(source.count("space = pick_space((viewport.width(), viewport.height()), (width, height)"), 2)
        self.assertIn('"pick_space": space', source)


if __name__ == "__main__":
    unittest.main()
