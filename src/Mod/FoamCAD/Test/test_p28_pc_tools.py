# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 parity lane PC: the MCP tools of the lane (`foamcad.agent.scene_pc_tools`), headless.

The tool_hooks contract (TOOLS rows, run, validate), the lane's scene_grid keys (grid, add, list, placement)
run on the stand-in document of test_scene_ops, the texture list from a folder and the CAD.APPEARANCE.SET params,
UserTextureDir in scene_pb_preferences, and the GUI-only actions refused headless with why."""

from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_scene_ops import Doc, run as run_op  # noqa: E402

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent import scene_pc_tools as tools  # noqa: E402
from foamcad.agent import scene_tools, tool_hooks  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import objects as so  # noqa: E402

#: the tools the MCP lane's hook already contributes (foamcad/p28-int): names must not clash
HOOK_TOOLS = {"param_slider", "scene_grid", "scene_preferences", "scene_gui"}


class Context:
    """A headless ToolContext over a stand-in document: commands run the scene handlers directly."""

    live = False

    def __init__(self, doc):
        self.doc, self.commands = doc, []

    def command(self, op, params):
        self.commands.append((op, params))
        if op.startswith("CAD.SCENE."):
            ctx = run_op(self.doc, op, **params)
            return {"ok": True, "operation": op, "artifacts": [a.payload for a in ctx.artifacts]}
        return {"ok": True, "operation": op}

    def read(self, fn):
        return fn(types.SimpleNamespace(document=self.doc))

    def gui(self, target, args=None):
        raise CadApiError("UNSUPPORTED_OPERATION", f"{target} needs a GUI session; this session is headless")


def call(ctx, tool, **args):
    return tool_hooks.run(ctx, tool, args)


class ContractTests(unittest.TestCase):
    def test_rows_have_the_mcp_shape_and_are_registered_once(self):
        listed = [row[0] for row in mcp.TOOLS]
        for name, description, properties, required in tools.TOOLS:
            self.assertNotIn(name, HOOK_TOOLS)
            self.assertEqual(listed.count(name), 1)
            self.assertTrue(description and isinstance(properties, dict))
            self.assertTrue(set(required) <= set(properties))
            self.assertIn("enum", properties["action"])
        self.assertTrue({tools.TEXTURES_TOOL, tools.SPACEMOUSE_TOOL} <= set(tool_hooks.names()))


class GridToolTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()
        self.ctx = Context(self.doc)

    def test_gr25_add_set_list_remove(self):
        grid = scene_tools.GRID_TOOL
        call(self.ctx, grid, size=100.0)
        call(self.ctx, grid, add=True, size=300.0, style="Compass rose")
        listed = call(self.ctx, grid, list=True)["grids"]
        self.assertEqual([g["size"] for g in listed], [100.0, 300.0])
        second = listed[1]["name"]
        call(self.ctx, grid, grid=second, dynamic=False, placement={"base": [0, 0, 25]})
        base, _q = so.read_fields(so.find_grid(self.doc, second), m.GRID_FIELDS)["placement"]
        self.assertEqual(base, (0.0, 0.0, 25.0))  # GR02: the Height of a fixed grid
        call(self.ctx, grid, grid=second, remove=True)
        self.assertEqual(len(call(self.ctx, grid, list=True)["grids"]), 1)
        self.assertEqual(self.ctx.commands[-1], (m.OP_GRID_SET, {"grid": second, "remove": True}))
        schema = next(r for r in tool_hooks.tools() if r[0] == grid)[2]
        self.assertEqual(schema["placement"]["type"], "object")

    def test_refusals(self):
        for args in ({"list": True, "grid": "G"}, {"add": True, "grid": "G"},
                     {"grid": "G", "remove": True, "fit": True}, {"add": False}, {"list": False},
                     {"grid": " ", "size": 5.0}, {"add": True, "size": -1.0}, {"placement": {"spin": 1}}):
            with self.subTest(args=args), self.assertRaises(CadApiError):
                tool_hooks.validate(scene_tools.GRID_TOOL, dict(args))


class TextureToolTests(unittest.TestCase):
    def test_tx19_list_from_a_folder_and_apply_a_label(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "darkWalnut.png")
            with open(path, "wb") as handle:
                handle.write(b"x")
            listed = call(Context(Doc()), tools.TEXTURES_TOOL, action="list", folder=folder)
            self.assertEqual(listed["choices"], [m.TEXTURE_NONE, *m.TEXTURE_GALLERY, "dark Walnut"])
            params = tools.appearance_params({"action": "apply", "objects": ["Box"], "texture": "dark Walnut",
                                              "tile_size": 20}, listed["pictures"])
            self.assertEqual(params, {"objects": ["Box"], "texture": path, "texture_scale": 20})

    def test_tx23_default_look_and_gallery_apply(self):
        ctx = Context(Doc())
        call(ctx, tools.TEXTURES_TOOL, action="default_look", objects=["Box"])
        call(ctx, tools.TEXTURES_TOOL, action="apply", objects=["Box"], texture="Wood", fit=True)
        self.assertEqual(ctx.commands, [("CAD.APPEARANCE.SET", {"objects": ["Box"], "default_look": True}),
                                        ("CAD.APPEARANCE.SET", {"objects": ["Box"], "texture": "Wood",
                                                                "texture_fit": True})])

    def test_tx19_folder_preference_and_spacemouse_need_the_gui(self):
        ctx = Context(Doc())
        for tool, args in (("scene_pb_preferences", {"action": "set", "values": {"UserTextureDir": ""}}),
                           (tools.SPACEMOUSE_TOOL, {"action": "get"})):
            with self.subTest(tool=tool), self.assertRaisesRegex(CadApiError, "GUI session"):
                call(ctx, tool, **args)
        with self.assertRaises(CadApiError):
            tool_hooks.validate("scene_pb_preferences", {"action": "set", "values": {"UserTextureDir": 3}})
        self.assertEqual(call(ctx, tools.TEXTURES_TOOL, action="list")["choices"][0], m.TEXTURE_NONE)

    def test_refusals(self):
        for args in ({"action": "apply", "objects": ["Box"]}, {"action": "apply", "texture": "Wood"},
                     {"action": "default_look", "objects": []}, {"action": "set_folder"},
                     {"action": "apply", "objects": ["Box"], "folder": "x"}):
            with self.subTest(args=args), self.assertRaises(CadApiError):
                tool_hooks.validate(tools.TEXTURES_TOOL, dict(args))


class SpaceMouseToolTests(unittest.TestCase):
    def test_values_are_checked(self):
        tool_hooks.validate(tools.SPACEMOUSE_TOOL, {"action": "set", "values": {"lock_rotation": True}})
        for args in ({"action": "set"}, {"action": "get", "values": {}}, {"action": "set", "values": {}},
                     {"action": "set", "values": {"lock_rotation": 1}}, {"action": "set", "values": {"spin": True}}):
            with self.subTest(args=args), self.assertRaises(CadApiError):
                tool_hooks.validate(tools.SPACEMOUSE_TOOL, dict(args))


if __name__ == "__main__":
    unittest.main()
