# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3908 (PLAN-026 w3-walks-b, PLAN-027 audit-8 BP1 / W3e-2): Move refused a freeform, revolved, offset or torus
face only after it was picked, and nothing before the pick said it takes planar faces (a hole or boss wall moves as
the feature). The armed prompt and the tool tip now say what Move takes; the refusal after a pick is in words since
BP1.
"""
import ast
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class MoveSaysWhatItTakes(unittest.TestCase):
    def test_the_armed_prompt_names_planar_faces_and_feature_walls(self):
        prompt = dict(toolmode.TOOL_MODES)["FoamCAD_MoveFace"].prompt
        self.assertIn("planar faces", prompt)
        self.assertIn("hole or boss", prompt)

    def test_the_tool_tip_says_it_too(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "Gui" / "commands.py").read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "MoveFace")
        tip = next(ast.literal_eval(s.value) for s in cls.body if isinstance(s, ast.Assign)
                   and getattr(s.targets[0], "id", "") == "tool_tip")
        self.assertIn("planar faces", tip)
        self.assertIn("Pull or Offset Face", tip)


if __name__ == "__main__":
    unittest.main()
