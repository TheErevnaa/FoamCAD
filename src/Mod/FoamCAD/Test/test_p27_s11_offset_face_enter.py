# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4352 (R13-A): Enter on a ready Offset Face preview (vsmall) re-ran the preview three times without committing;
Done committed. Offset Face armed is the mode "Offset", its form is "Pull" / "Offset Face", so `toolmode.complete`
did not take the form for the armed tool's own and ran the command again, which rebuilt the form and its preview.
`is_own_form` now also takes the mode's own title (the head of its prompt), for every armed tool whose mode is
named by its family (Pull Radius, Fill Holes, Split Body, Shell Faces...).
"""
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_GUI = Path(__file__).resolve().parents[1] / "Gui"


class OffsetFaceEnter(unittest.TestCase):
    def test_the_offset_face_form_is_the_armed_offset_faces_own(self):
        mode = toolmode.TOOL_MODES["FoamCAD_OffsetFace"]
        dock = SimpleNamespace(_foamcad_tool_id="Pull", _foamcad_title="Offset Face")
        self.assertTrue(toolmode.is_own_form(dock, mode))  # was: False, Enter ran Offset Face again

    def test_every_armed_tool_owns_a_form_with_its_title(self):
        for name, mode in toolmode.TOOL_MODES.items():
            title = mode.prompt.split(" — ")[0]
            with self.subTest(name):
                self.assertTrue(toolmode.is_own_form(SimpleNamespace(_foamcad_tool_id="X", _foamcad_title=title), mode))

    def test_another_tools_form_is_not(self):
        offset = toolmode.TOOL_MODES["FoamCAD_OffsetFace"]
        self.assertFalse(toolmode.is_own_form(SimpleNamespace(_foamcad_tool_id="Pull", _foamcad_title="Pull"), offset))
        self.assertFalse(toolmode.is_own_form(
            SimpleNamespace(_foamcad_tool_id="Pull", _foamcad_title="Offset Face", _foamcad_context_summary=True),
            offset))
        self.assertFalse(toolmode.is_own_form(SimpleNamespace(), SimpleNamespace(tool_id="", prompt="")))

    def test_the_offset_face_form_carries_that_title(self):
        source = (_GUI / "commands.py").read_text(encoding="utf-8")
        body = source[source.index("class OffsetFace("):source.index("class Fill(")]
        self.assertIn('"Pull", "Offset Face", (OptionField("distance", "Offset", default=2.0),) + grow_fields(faces)',
                      body)


if __name__ == "__main__":
    unittest.main()
