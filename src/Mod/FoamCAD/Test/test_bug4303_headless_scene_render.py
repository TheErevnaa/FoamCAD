# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4303: a headless view_capture / CAD.CAMERA.RENDER honours the document's scene, and the MCP scene tools
run headless.

Before: render.py drew only a headlight with ShapeColor (None headless), so scene lights, shadows, the shadow
catcher, CAD.APPEARANCE.SET's colour and shininess changed no pixel; scene_set / scene_light / view_style(shadows)
were refused on a server with no GUI although their CAD.SCENE.* commands need no view.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import capture_headless, mcp  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.cad import camera as cam  # noqa: E402
from foamcad.cad import camera_ops, render  # noqa: E402
from foamcad.scene import fx, model  # noqa: E402


def box(x0, y0, z0, x1, y1, z1, color=(170, 180, 195), shininess=None):
    v = np.array([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], dtype=float)
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6),
             (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    mesh = (v, np.array(faces), color)
    return mesh if shininess is None else (*mesh, shininess)


GROUND = box(-100, -100, -10, 100, 100, 0)
BLOCK = box(-20, -20, 30, 20, 20, 60)
SUN = fx.Light(name="FoamCADLight", label="Sun", kind="Directional", on=True, color=(1.0, 1.0, 1.0),
               intensity=0.6, direction=fx.normalized((0.0, 0.0, -1.0)), casts=True)
TOP = cam.Camera.from_dict({"eye": [0, -1, 400], "target": [0, 0, 0], "up": [0, 1, 0], "projection": "orthographic",
                            "scale": 1.5, "width": 320, "height": 320})
ISO = cam.Camera.from_dict({"eye": [300, -300, 300], "target": [0, 0, 0], "fov": 40, "width": 240, "height": 180})


def changed(a, b) -> int:
    return int(np.any(a != b, axis=2).sum())


class RenderSceneTests(unittest.TestCase):
    def test_no_scene_is_the_plain_headlight_picture(self):
        plain = render.render([GROUND, BLOCK], ISO)
        self.assertEqual(changed(plain, render.render([GROUND, BLOCK], ISO, scene=None)), 0)

    def test_a_scene_light_changes_the_picture(self):
        plain = render.render([GROUND, BLOCK], ISO)
        lit = render.render([GROUND, BLOCK], ISO, scene={"lights": [SUN]})
        self.assertGreater(changed(plain, lit), 1000)
        off = render.render([GROUND, BLOCK], ISO, scene={"lights": [fx.Light(name="L", label="L", on=False)]})
        self.assertEqual(changed(plain, off), 0)  # a light switched off adds nothing

    def test_shininess_adds_a_highlight(self):
        plain = render.render([BLOCK], TOP)  # the top face looks straight at the camera's headlight
        shiny = render.render([box(-20, -20, 30, 20, 20, 60, shininess=0.9)], TOP)
        self.assertGreater(changed(plain, shiny), 100)

    def test_shadows_darken_the_ground_under_the_block(self):
        # a sun from -x at 45 degrees: the block's shadow lands beside it, where the top camera sees the ground
        side =fx.Light(name="S", label="S", kind="Directional", on=True, intensity=0.6, casts=True,
                        direction=fx.normalized((1.0, 0.0, -1.0)))
        lit = render.render([GROUND, BLOCK], TOP, scene={"lights": [side]})
        shadowed = render.render([GROUND, BLOCK], TOP, scene={"lights": [side], "shadows": True,
                                                              "shadow_darkness": 0.5, "map_size": 512})
        # the shadow of the block falls +x of it: world (60, 0, 0) -> pixel col 160 + 90, row 160
        self.assertLess(int(shadowed[160, 250].sum()), int(lit[160, 250].sum()) - 30)
        # ground far from the block is untouched, and so is the block's lit top
        self.assertEqual(changed(lit[10:40, 10:40], shadowed[10:40, 10:40]), 0)
        self.assertEqual(changed(lit[150:170, 150:170], shadowed[150:170, 150:170]), 0)

    def test_a_light_that_casts_no_shadow_casts_none(self):
        side = fx.Light(name="S", label="S", kind="Directional", on=True, intensity=0.6, casts=False,
                        direction=fx.normalized((1.0, 0.0, -1.0)))
        lit = render.render([GROUND, BLOCK], TOP, scene={"lights": [side]})
        self.assertEqual(changed(lit, render.render([GROUND, BLOCK], TOP, scene={"lights": [side],
                                                                                 "shadows": True})), 0)

    def test_the_shadow_catcher_darkens_the_background_under_a_floating_body(self):
        plain = render.render([BLOCK, box(-5, -5, 0, 5, 5, 1)], TOP)
        caught = render.render([BLOCK, box(-5, -5, 0, 5, 5, 1)], TOP, scene={
            "shadow_catcher": True, "catcher_direction": fx.clamp_elevation((1.0, 0.0, -1.0)),
            "shadow_darkness": 0.5, "map_size": 512})
        # background +x of the block, where its shadow lands on the ground z = 0
        self.assertLess(int(caught[160, 250].sum()), int(plain[160, 250].sum()) - 100)
        self.assertEqual(changed(plain[5:30, 5:30], caught[5:30, 5:30]), 0)


class Obj(SimpleNamespace):
    @property
    def PropertiesList(self):
        return list(vars(self))


class DocumentSceneTests(unittest.TestCase):
    def test_appearance_colour_and_shininess_are_read_headless(self):
        body = Obj(Name="Box", ViewObject=None, FoamCADColor=(1.0, 0.0, 0.0, 0.0), FoamCADShininess=0.7)
        self.assertEqual(camera_ops._color(body), (255, 0, 0))
        self.assertEqual(camera_ops._shininess(body), 0.7)
        self.assertIsNone(camera_ops._shininess(Obj(Name="Plain")))

    def test_render_scene_reads_lights_and_effects_and_names_what_it_cannot_draw(self):
        scene = Obj(Name="FoamCADScene", FoamCADSceneType=model.TYPE_SCENE, Shadows=True, ShadowCatcher=True,
                    AmbientOcclusion=True, ShadowDarkness=0.7, ShadowSoftness=0.0, ShadowQuality="Low")
        light = Obj(Name="FoamCADLight", Label="Sun", FoamCADSceneType=model.TYPE_LIGHT, Kind="Directional",
                    Visibility=True, Color=(1.0, 1.0, 1.0), Intensity=0.8, Direction=(0.0, 0.5, -1.0),
                    CastShadows=True)
        doc = SimpleNamespace(Objects=[scene, light])
        drawn, report = camera_ops.render_scene(doc, [])
        self.assertEqual([lt.name for lt in drawn["lights"]], ["FoamCADLight"])
        self.assertTrue(drawn["shadows"])
        self.assertTrue(drawn["shadow_catcher"])
        self.assertEqual(drawn["shadow_darkness"], 0.7)
        self.assertEqual(drawn["map_size"], 512)
        self.assertEqual(report["lights"], ["FoamCADLight"])
        self.assertIn("ambient_occlusion", report["not_drawn"])

    def test_a_document_without_a_scene_renders_plain(self):
        drawn, report = camera_ops.render_scene(SimpleNamespace(Objects=[]), [])
        self.assertIsNone(drawn)
        self.assertEqual(report["not_drawn"], [])


class HeadlessSceneToolTests(unittest.TestCase):
    def setUp(self):
        self.sent = []

    def command(self, operation_id, params):
        self.sent.append((operation_id, params))
        return {"ok": True, "revision": "r2", "warnings": [], "artifacts": [{"kind": "scene", "payload": {"x": 1}}]}

    def test_scene_set_and_light_become_their_commands(self):
        value = capture_headless.scene_call("scene_set", {"shadows": True}, self.command)
        self.assertEqual(self.sent[-1], ("CAD.SCENE.SET", {"shadows": True}))
        self.assertEqual((value["committed"], value["scene"]), (True, {"x": 1}))
        capture_headless.scene_call("scene_light", {"action": "add", "kind": "Directional",
                                                    "direction": [0, 0, -1]}, self.command)
        self.assertEqual(self.sent[-1][0], "CAD.SCENE.LIGHT.ADD")
        capture_headless.scene_call("view_style", {"shadows": True, "shadow_catcher": True}, self.command)
        self.assertEqual(self.sent[-1], ("CAD.SCENE.SET", {"shadows": True, "shadow_catcher": True}))

    def test_calls_that_need_the_view_are_refused_with_why(self):
        with self.assertRaisesRegex(CadApiError, "from_view"):
            capture_headless.scene_call("scene_light", {"action": "add", "from_view": True}, self.command)
        with self.assertRaisesRegex(CadApiError, "no GUI session is attached"):
            capture_headless.scene_call("view_style", {"style": "shaded", "shadows": True}, self.command)
        self.assertEqual(self.sent, [])

    def test_a_refused_command_is_reported(self):
        with self.assertRaisesRegex(CadApiError, "bad light"):
            capture_headless.scene_call("scene_set", {"shadows": True},
                                        lambda op, params: {"ok": False, "message": "bad light"})

    def test_the_unattached_server_runs_scene_set_on_its_facade(self):
        seen = []

        class Facade:
            head = "r1"

            def execute(self, command):
                seen.append((command.command_id, dict(command.params)))
                return SimpleNamespace(succeeded=True, needs_review=False, status="committed", message="",
                                       warnings=[], artifacts=[])

        server = mcp.Server(SimpleNamespace(facade=Facade()))
        server.initialized = True
        reply = server.dispatch({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                 "params": {"name": "scene_set", "arguments": {"shadows": True}}})
        self.assertNotIn("error", json.dumps(reply.get("result", {})).lower().replace('"iserror": false', ""))
        self.assertEqual(seen, [("CAD.SCENE.SET", {"shadows": True})])


if __name__ == "__main__":
    unittest.main()
