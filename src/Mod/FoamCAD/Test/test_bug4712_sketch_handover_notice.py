# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4712 (plain CPython): Helix chosen while a sketch was open ignored the first Done. The hand-over's notice
("Finished Sketch to start Helix.") was a console warning, which also raises the stock notification bubble along
the window's bottom edge; in a 1280 px window the bubble lay over the Options panel's Done, and a press on the
bubble only closes it. The notice is still a warning in the status-bar prompt, and a plain message in the Report
view, which raises no bubble."""
import ast
import sys
import types
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(MODULE))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import draw_session  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class SketchHandoverNotice(unittest.TestCase):
    def test_a_prompt_warning_and_a_report_message(self):
        said = []
        draw_session.said_tool_started("[FoamCAD] Finished Sketch to start Helix.\n",
                                       lambda text: said.append(("report", text)),
                                       lambda text, level: said.append(("prompt", text, level)))
        self.assertEqual(said, [("report", "[FoamCAD] Finished Sketch to start Helix.\n"),
                                ("prompt", "[FoamCAD] Finished Sketch to start Helix.\n", "warning")])

    def test_finish_then_writes_no_console_warning(self):
        tree = ast.parse((MODULE / "Gui" / "draw_session.py").read_text(encoding="utf-8"))
        function = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "finish_then")
        calls = [ast.unparse(n.func) for n in ast.walk(function) if isinstance(n, ast.Call)]
        self.assertIn("said_tool_started", calls)
        self.assertNotIn("user_warning", calls)                      # it raises the bubble
        text = ast.unparse(function)
        self.assertIn("FoamApp.Console.PrintMessage", text)
        self.assertNotIn("PrintWarning", text)


if __name__ == "__main__":
    unittest.main()
