# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 fix lane R: light gizmos stay out of "fit all". A sun's badge sits 1.55 model radii from the model on
the light's side; while it counted in the view's bounding box, View Fit framed the badge too and pushed the model
off centre (the SR-2 capture check's tall capture lost the shadow). Gizmos now sit under a skip-bounding group, as
the shadow catcher's quad and the AO quad do. Plain CPython with pivy."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from pivy import coin
except ImportError:  # pragma: no cover - pivy is in the pixi env
    coin = None


@unittest.skipIf(coin is None, "pivy not available")
class GizmoFitTest(unittest.TestCase):
    def test_gizmos_sit_under_a_skip_bounding_group(self):
        from Gui.scene_fx import gizmo, nodes

        skip = coin.SoGroup()
        skip.setName("SkipBounding")
        with mock.patch.object(nodes, "skip_bounding_group", return_value=skip):
            layer = gizmo.GizmoLayer(display=None)
        self.assertEqual(layer.root.getNumChildren(), 1)
        self.assertEqual(layer.root.getChild(0).getName().getString(), "SkipBounding")
        children = [skip.getChild(i) for i in range(skip.getNumChildren())]
        self.assertTrue(any(c == layer.top for c in children))
        self.assertTrue(any(c == layer.depth for c in children))


if __name__ == "__main__":
    unittest.main()
