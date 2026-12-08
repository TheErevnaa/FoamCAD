# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4634: a light's badge shows, and takes a press, only while that light is selected.

Every light's sun badge stayed on screen, also on lights hidden in the tree. Plain CPython: ``pick_items`` reads
only the layer's gizmos and selection.
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.scene_fx.gizmo import GizmoLayer  # noqa: E402


def gizmo(kind="Directional"):
    return SimpleNamespace(kind=kind, values={"ShowManipulator": True}, grips={"badge": (0, 0, 0), "azimuth": (1, 0, 0)})


class SelectedOnly(unittest.TestCase):
    def test_unselected_lights_offer_nothing(self):
        layer = SimpleNamespace(gizmos={"Key": gizmo(), "Fill": gizmo()}, selected=set())
        self.assertEqual(GizmoLayer.pick_items(layer, lambda p: p), [])

    def test_the_selected_light_offers_its_badge_and_handles(self):
        layer = SimpleNamespace(gizmos={"Key": gizmo(), "Fill": gizmo()}, selected={"Key"})
        items = GizmoLayer.pick_items(layer, lambda p: p)
        self.assertEqual([(name, selected, sorted(grips)) for name, _kind, selected, grips in items],
                         [("Key", True, ["azimuth", "badge"])])


if __name__ == "__main__":
    unittest.main()
