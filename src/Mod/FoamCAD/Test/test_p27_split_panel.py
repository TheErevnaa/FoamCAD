"""BUG-3724: armed Split Body took only whole bodies (a face of the cutter body resolved to the whole body) and
the two picks opened no panel, so Enter applied the defaults without the Cutter face / Extend / Keep options.

Split Body now accepts a face pick and, with Split Face and Imprint, opens its panel on a ready pick.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_GUI = types.ModuleType("FoamGui")
_GUI.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda: [])
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})
with _STUBS:
    from Gui import toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class SplitPanel(unittest.TestCase):
    def test_split_tools_open_their_panel_on_a_ready_pick(self):
        for command in ("FoamCAD_DirectSplitBody", "FoamCAD_DirectSplitFace", "FoamCAD_DirectImprint"):
            self.assertTrue(toolmode.opens_form(command), command)

    def test_a_cutter_face_is_a_split_body_pick(self):
        mode = toolmode.TOOL_MODES["FoamCAD_DirectSplitBody"]
        self.assertIn("Face", mode.accepts)
        self.assertIn("Body", mode.accepts)
        self.assertTrue(toolmode.ready(mode, ("", "Face3")))


if __name__ == "__main__":
    unittest.main()
