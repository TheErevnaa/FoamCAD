# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane RP2 (step 7): the product halves of replay packet P2's FAILs (R203, R209, R215).

Pure halves on plain doubles; each fails on the code the replay ran (1c0a7f836c). Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402


class _Material:
    def __init__(self, DiffuseColor=(0.8, 0.8, 0.8), AmbientColor=(0.2, 0.2, 0.2), SpecularColor=(0.0, 0.0, 0.0),
                 EmissiveColor=(0.0, 0.0, 0.0), Shininess=0.9, Transparency=0.0):
        self.DiffuseColor = tuple(DiffuseColor)[:3]
        self.AmbientColor, self.SpecularColor, self.EmissiveColor = AmbientColor, SpecularColor, EmissiveColor
        self.Shininess, self.Transparency = Shininess, Transparency


_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Material = _Material
_APP.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                     PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_GUI = types.ModuleType("FoamGui")
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})

with _STUBS:
    from foamcad.cad import appearance_style  # noqa: E402
    from Gui import commands  # noqa: E402
    from Gui import statusbar  # noqa: E402
    from Gui import toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _PartView:
    """Upstream 1.1's Part view provider: per-face ``ShapeAppearance`` materials, and the Python custom attribute
    ``DiffuseColor`` over them (ViewProviderPartExtPyImp), whose RGB write makes every face opaque."""

    def __init__(self, faces):
        self.ShapeAppearance = [_Material() for _ in range(faces)]

    @property
    def DiffuseColor(self):  # noqa: N802 - FoamCAD API
        return [m.DiffuseColor + (1.0 - m.Transparency,) for m in self.ShapeAppearance]

    @DiffuseColor.setter
    def DiffuseColor(self, colours):  # noqa: N802
        self.ShapeAppearance = [_Material(DiffuseColor=c[:3], Transparency=1.0 - (c[3] if len(c) > 3 else 1.0))
                                for c in colours]


class FaceTransparencyOnPartView3648(unittest.TestCase):
    """BUG-3648 / R215: per-face transparency 70 left Face3 opaque on the real view provider."""

    def test_face_transparency_reaches_the_part_view(self):
        view = _PartView(6)
        grey = (0.8, 0.8, 0.8)
        appearance_style.apply_face_colours(view, [grey] * 6, [0, 0, 70, 0, 0, 0])
        self.assertEqual([round(m.Transparency * 100) for m in view.ShapeAppearance], [0, 0, 70, 0, 0, 0])

    def test_colour_only_still_goes_through_diffuse_colour(self):
        view = _PartView(2)
        appearance_style.apply_face_colours(view, [(1.0, 0.0, 0.0), (0.0, 0.0, 1.0)])
        self.assertEqual([m.DiffuseColor for m in view.ShapeAppearance], [(1.0, 0.0, 0.0), (0.0, 0.0, 1.0)])


class _Edge:
    def __init__(self, key, seam_of=(), degenerated=False):
        self.key, self.seam_of, self.Degenerated = key, seam_of, degenerated

    def isSame(self, other):  # noqa: N802 - OCC API
        return self.key == other.key

    def isSeam(self, face):  # noqa: N802
        return face.key in self.seam_of


class _Face:
    def __init__(self, key, edges):
        self.key, self.Edges = key, edges


class ChamferOnAFace3710(unittest.TestCase):
    """BUG-3710 / R209: Chamfer with a face picked was refused ('pick the edges') instead of taking its edges."""

    def setUp(self):
        top = [_Edge("a"), _Edge("b"), _Edge("c"), _Edge("d")]
        side = [_Edge("c"), _Edge("e", seam_of=("side",)), _Edge("f"), _Edge("g", degenerated=True)]
        self.shape = types.SimpleNamespace(
            Edges=[_Edge(k) for k in "abcdefg"], Faces=[_Face("top", top), _Face("side", side)])

    def test_a_face_gives_its_edges(self):
        self.assertEqual(commands.chamfer_opening(self.shape, [], [1]), [1, 2, 3, 4])

    def test_seam_and_degenerate_edges_are_left_out(self):
        self.assertEqual(commands.chamfer_opening(self.shape, [], [1, 2]), [1, 2, 3, 4, 6])

    def test_picked_edges_win(self):
        self.assertEqual(commands.chamfer_opening(self.shape, [5], [1]), [5])
        self.assertEqual(commands.chamfer_opening(self.shape, [], []), [])

    def test_the_armed_tool_takes_a_face(self):
        mode = toolmode.TOOL_MODES["FoamCAD_Chamfer"]
        self.assertTrue(toolmode.ready(mode, ["Face6"]))
        self.assertIn("a face", mode.prompt)

    def test_activated_uses_it(self):
        source = (_MODULE / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn("edges = chamfer_opening(selection[0].Shape, edges, faces)", source)


class WarningSurvivesTheClose3727(unittest.TestCase):
    """BUG-3727/3938 / R203: a Mirror committed with its coincident-copy warning, and the form closing on that
    commit put 'Select - ...' back at once, so the warning was seen only in the Report view."""

    def test_a_closing_tool_keeps_a_warning(self):
        self.assertTrue(statusbar.keeps_notice("", False, True, "warning"))
        self.assertTrue(statusbar.keeps_notice("", False, True, "error"))

    def test_a_hint_keeps_it_and_an_opening_tool_does_not(self):
        self.assertTrue(statusbar.keeps_notice("FoamCAD_Pull", True, True, "warning"))
        self.assertFalse(statusbar.keeps_notice("FoamCAD_Pull", False, True, "warning"))

    def test_nothing_showing_or_a_plain_message_is_covered(self):
        self.assertFalse(statusbar.keeps_notice("", False, False, "warning"))
        self.assertFalse(statusbar.keeps_notice("", False, True, "message"))

    def test_set_tool_context_uses_it(self):
        source = (_MODULE / "Gui" / "statusbar.py").read_text(encoding="utf-8")
        self.assertIn("if keeps_notice(tool_id, hint, timer is not None and timer.isActive(), _NOTICE_LEVEL[0]):",
                      source)


if __name__ == "__main__":
    unittest.main()
