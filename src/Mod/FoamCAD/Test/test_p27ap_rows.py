# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AP rows, with plain stand-ins (runs without FoamCAD).

- BUG-3658 (R710): an empty new drawing sheet read "Part Material: Stainless steel Mat.No. 1.4301".
- BUG-3686/3687 (R727): Project Curve onto a component face was refused with "No object named 'Chamfer'".
- BUG-4109: a hang file named the stacks of an older episode in the same out file as this hang's.
- BUG-3603 (R708): a radius typed in place on a fully constrained circle said "Invalid constraint index: 3".
- BUG-3587/4105 (R717): Length 0 in the ribbon's Line (the polyline tool) was taken back with no message.
- BUG-3613 (R759): undo after a sketch edit left the view empty (see test_p27ae_rows for the source check).
"""

from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                               PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_GUI = types.ModuleType("FoamGui")
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": _GUI})
with _STUBS:
    from foamcad.cad import curves  # noqa: E402
    from foamcad.drawing import titleblock  # noqa: E402
    from Gui import commands_surface, native_stacks  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

#: The stock ISO 5457 template's part-linked texts on a new page.
_ISO = {"drawing_number": "DN", "revision_index": "AAA", "part_material": "Stainless steel Mat.No. 1.4301",
        "title": "Unnamed", "creator": "", "scale": "1:1"}


class TestNewSheetTitleBlock(unittest.TestCase):
    def test_stock_part_texts_are_cleared_and_the_title_kept(self):
        fields, changed = titleblock.cleared_stock(dict(_ISO))
        self.assertEqual(fields["part_material"], "")
        self.assertEqual(fields["drawing_number"], "")
        self.assertEqual(fields["revision_index"], "")
        self.assertEqual(fields["title"], "Unnamed")
        self.assertEqual(fields["scale"], "1:1")
        self.assertEqual(sorted(changed), ["drawing_number", "part_material", "revision_index"])

    def test_a_template_without_those_fields_is_unchanged(self):
        self.assertEqual(titleblock.cleared_stock({"title": "T"}), ({"title": "T"}, []))

    def test_new_sheet_writes_the_cleared_texts_to_the_template(self):
        source = (_MODULE / "foamcad" / "drawing" / "handlers.py").read_text(encoding="utf-8")
        start = source.index("page.Template = template")
        self.assertIn("TB.cleared_stock(", source[start:start + 400])
        self.assertIn("template.EditableTexts = fields", source[start:start + 400])


class _Link:
    Name = "BodyLink"

    def isDerivedFrom(self, kind):
        return kind == "App::Link"


class TestComponentShape(unittest.TestCase):
    def test_a_link_uses_its_linked_shape_with_placement(self):
        calls = []
        part = types.ModuleType("Part")
        part.getShape = lambda obj, sub, needSubElement, transform: calls.append((obj, sub, needSubElement,
                                                                                  transform)) or "shape"
        link = _Link()
        with patch_modules({"Part": part}):
            self.assertEqual(curves._shape(link), "shape")
        self.assertEqual(calls, [(link, "", False, True)])

    def test_an_object_with_a_shape_uses_it(self):
        obj = SimpleNamespace(Shape="own", isDerivedFrom=lambda kind: False)
        self.assertEqual(curves._shape(obj), "own")

    def test_faces_reads_the_component_shape(self):
        face = object()
        shape = SimpleNamespace(getElement=lambda s: face, Faces=[face])
        with patch.object(curves, "_shape", return_value=shape):
            self.assertEqual(curves._faces([(_Link(), ["Face1"])]), [face])


class TestComponentFrame(unittest.TestCase):
    def test_a_link_is_in_the_frame_of_its_group(self):
        from foamcad.cad import partdesign

        group = SimpleNamespace(getGlobalPlacement=lambda: "assembly frame")
        link = SimpleNamespace(Placement="own", getParentGeoFeatureGroup=lambda: group)
        self.assertEqual(partdesign.container_frame(link), "assembly frame")

    def test_a_top_level_link_is_in_the_world(self):
        from foamcad.cad import partdesign

        _APP.Placement = lambda: "world"
        try:
            link = SimpleNamespace(Placement="own", getParentGeoFeatureGroup=lambda: None)
            self.assertEqual(partdesign.container_frame(link), "world")
        finally:
            del _APP.Placement


class TestComponentPicks(unittest.TestCase):
    def _entry(self, doc, name, subs, points=()):
        obj = SimpleNamespace(Name=name, Document=SimpleNamespace(Name=doc))
        return SimpleNamespace(Object=obj, SubElementNames=subs, PickedPoints=points)

    def test_a_pick_in_another_file_is_the_component_pick_here(self):
        here = SimpleNamespace(Name="A1")
        entries = [self._entry("M6_bracket", "Chamfer", ("Face6",), ((1.0, 2.0, 3.0),))]
        selection = SimpleNamespace(getSelectionEx=lambda *a: entries if not a else ["raw"])
        seen = []

        def pick(document, home, name, sub, raw):
            seen.append((document, home, name, sub, raw))
            return "BodyLink.Face6"

        with patch.object(_APP, "ActiveDocument", here), patch.object(_GUI, "Selection", selection, create=True), \
                patch("Gui.open_part.component_pick", pick):
            self.assertEqual(commands_surface._picks(), [("BodyLink", "Face6", (1.0, 2.0, 3.0))])
        self.assertEqual(seen, [(here, "M6_bracket", "Chamfer", "Face6", ["raw"])])

    def test_a_pick_in_this_file_is_unchanged(self):
        here = SimpleNamespace(Name="A1")
        entries = [self._entry("A1", "Sketch", ()), self._entry("A1", "Pad", ("Face1", "Face2"))]
        selection = SimpleNamespace(getSelectionEx=lambda *a: entries)
        with patch.object(_APP, "ActiveDocument", here), patch.object(_GUI, "Selection", selection, create=True), \
                patch("Gui.open_part.component_pick", lambda *a: self.fail("no mapping in this file")):
            self.assertEqual(commands_surface._picks(),
                             [("Sketch", "", None), ("Pad", "Face1", None), ("Pad", "Face2", None)])


class TestHangFileHoldsOneEpisode(unittest.TestCase):
    def test_the_hang_file_has_only_this_episode(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "foamcad-stall-31860.native.txt")
            with open(out, "w", encoding="utf-8") as handle:
                handle.write("=== native stacks of pid 31860 at 20:26:55, beat 5.1 s old\n--- thread 1\n"
                             "QLabel::setText\n=== end\n")
            dump_dir = os.path.join(tmp, "D")

            def dump(pid, write):
                write("--- thread 2")
                write("Document::open")
                return 1

            with patch.object(native_stacks, "dump", dump), \
                    patch.object(native_stacks, "write_minidump", lambda *a: False), \
                    patch.object(native_stacks, "prune", lambda *a: None):
                native_stacks._episode(31860, out, 5.1, dump_dir, 3)
            (name,) = [n for n in os.listdir(dump_dir) if n.endswith(".txt")]
            with open(os.path.join(dump_dir, name), encoding="utf-8") as handle:
                text = handle.read()
            with open(out, encoding="utf-8") as handle:
                log = handle.read()
        self.assertNotIn("QLabel", text)
        self.assertNotIn("20:26:55", text)
        self.assertIn("Document::open", text)
        self.assertEqual(text.count("=== native stacks"), 1)
        self.assertTrue(text.rstrip().endswith("=== end"))
        self.assertIn("QLabel", log, "the out file still keeps every episode")
        self.assertIn("Document::open", log)


_SKETCHER_GUI = _MODULE.parent / "Sketcher" / "Gui"


def _function(source, signature):
    start = source.index(signature)
    return source[start:source.index("\n}\n", start)]


class TestInPlaceRadius3603(unittest.TestCase):
    def setUp(self):
        self.cpp = (_SKETCHER_GUI / "CommandConstraints.cpp").read_text(encoding="utf-8")

    def test_no_auto_remove_while_the_in_place_box_is_open(self):
        body = _function(self.cpp, "bool finishDatumConstraint(Gui::Command* cmd,")
        self.assertIn("inPlace = EditDatumDialog::editInPlace(sketch, ConStr.size() - 1, true);", body)
        self.assertRegex(body, r"if \(!inPlace\) \{\s*tryAutoRecompute\(sketch\);\s*\}")
        self.assertIn("return inPlace;", body)

    def test_radius_and_diameter_tools_leave_the_command_to_the_box(self):
        for name in ("CmdSketcherConstrainRadius", "CmdSketcherConstrainDiameter", "CmdSketcherConstrainRadiam"):
            body = _function(self.cpp, "void %s::applyConstraint(" % name)
            self.assertIn("bool inPlace = finishDatumConstraint(", body, name)
            self.assertRegex(body, r"if \(!inPlace\) \{\s*commitCommand\(\);\s*\}", name)
            self.assertNotRegex(body, r"clearSelection\(\);\s*commitCommand\(\);", name)


class TestPolylineZeroLength3587(unittest.TestCase):
    def test_the_refusal_is_said(self):
        header = (_SKETCHER_GUI / "DrawSketchHandlerLineSet.h").read_text(encoding="utf-8")
        body = _function(header, "void DSHLineSetControllerBase::doEnforceControlParameters(")
        start = body.index("length < Precision::Confusion() && thirdParam->hasFinishedEditing")
        block = body[start:body.index("return;", start)]
        self.assertIn("unsetOnViewParameter(thirdParam.get());", block)
        self.assertIn("The length of a line can't be 0.", block)
        self.assertIn('"foamcadRefusal"', block)
        self.assertIn("#include <Gui/MainWindow.h>", header)


if __name__ == "__main__":
    unittest.main()
