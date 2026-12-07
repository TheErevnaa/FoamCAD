# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 fix lane R: the textured copy of a body's faces was never seen. It is drawn after the faces and the
view's depth test is GL_LESS, so at the faces' own depth (both pushed back by the same polygon offset in Flat
Lines) every pixel failed. The copy now keeps the true depth in Flat Lines (in front of the pushed-back faces, level
with the edges drawn before it) and is pulled forward in Shaded. Plain CPython with pivy."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import patch_modules  # noqa: E402

try:
    from pivy import coin
except ImportError:  # pragma: no cover - pivy is in the pixi env
    coin = None


@unittest.skipIf(coin is None, "pivy not available")
class TextureDepthTest(unittest.TestCase):
    def test_the_copy_is_pulled_forward_never_pushed_back(self):
        with patch_modules({"FoamApp": sys.modules.get("FoamApp") or types.ModuleType("FoamApp")}):
            from Gui.scene_fx import texture_view
            root = texture_view._build()
            offset = texture_view._part(root, "Offset")
        self.assertLess(offset.factor.getValue(), 0.0)
        self.assertLess(offset.units.getValue(), 0.0)


class ProjectionYieldsTest(unittest.TestCase):
    def test_the_projection_lets_the_gil_go_while_it_works(self):
        """The worker's projection held the GIL between switch intervals; the GUI thread, which takes the GIL many
        times a turn, blocked 366 ms texturing the pavilion. It now calls ``pause`` every ``every`` triangles."""
        from foamcad.scene import textures as tx

        points = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
        index = [0, 1, 2, -1] * 1000
        calls = []
        out = tx.box_projection(points, index, pause=lambda: calls.append(1), every=100)
        self.assertEqual(out[3], 1000)
        self.assertEqual(len(calls), 10)
        self.assertEqual(tx.box_projection(points, index)[:3], out[:3])


if __name__ == "__main__":
    unittest.main()
