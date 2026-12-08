# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4638: Three-point / Studio / Sun added their lights on top of every light already there.

Owner 2026-12-08: a preset replaces the scene's lighting. After Three-point the scene has its three lights and
nothing else; after Sun, one. Earlier lights (a rig's or added by hand) are deleted with their empty folders;
more lights are added on purpose with Add light. Plain CPython (the scene ops' stand-in document).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_scene_ops import Doc, payload, run  # noqa: E402

from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import objects as so  # noqa: E402


def labels(doc):
    return sorted(light.Label for light in so.lights_of(doc))


def folders(doc):
    return sorted(folder.Label for folder in so.objects_of(doc, m.TYPE_FOLDER))


class PresetReplacesLights(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()

    def test_each_preset_leaves_only_its_own_lights(self):
        run(self.doc, m.OP_RIG, rig=m.RIG_THREE_POINT)
        self.assertEqual(labels(self.doc), ["Fill light", "Key light", "Rim light"])
        out = payload(run(self.doc, m.OP_RIG, rig=m.RIG_STUDIO))
        self.assertEqual(labels(self.doc), ["Left light", "Right light", "Top light"])
        self.assertEqual(len(out["removed"]), 3)
        self.assertEqual(folders(self.doc), ["Studio lights"], "the emptied rig folder goes too")
        run(self.doc, m.OP_RIG, rig=m.RIG_SUN)
        self.assertEqual(labels(self.doc), ["Sun"])
        self.assertEqual(folders(self.doc), [])

    def test_the_same_preset_twice_does_not_pile_up(self):
        run(self.doc, m.OP_RIG, rig=m.RIG_THREE_POINT)
        run(self.doc, m.OP_RIG, rig=m.RIG_THREE_POINT)
        self.assertEqual(labels(self.doc), ["Fill light", "Key light", "Rim light"])
        self.assertEqual(folders(self.doc), ["Three-point lights"])
        run(self.doc, m.OP_RIG, rig=m.RIG_SUN)
        run(self.doc, m.OP_RIG, rig=m.RIG_SUN)
        self.assertEqual(labels(self.doc), ["Sun"])

    def test_a_light_added_by_hand_is_replaced_too(self):
        run(self.doc, m.OP_ENSURE)
        so.make_light(self.doc, so.scene_of(self.doc), m.KIND_POINT, {}, "Desk lamp")
        run(self.doc, m.OP_RIG, rig=m.RIG_SUN)
        self.assertEqual(labels(self.doc), ["Sun"])

    def test_every_rig_light_is_on(self):
        run(self.doc, m.OP_RIG, rig=m.RIG_STUDIO)
        self.assertTrue(all(so.light_on(light) for light in so.lights_of(self.doc)))


if __name__ == "__main__":
    unittest.main()
