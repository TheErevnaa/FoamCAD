# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 lane d: small checks of manual-defect fixes that need no FreeCAD."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))


class PrintRunsInTheGuiProcess(unittest.TestCase):
    """D-B076-2: 'Also print on a printer' needs the GUI's print form, which a worker does not have."""

    def test_print_is_pinned_to_the_gui_process(self):
        from foamcad.sched.scheduler import GUI_PROCESS

        self.assertIn("DRAWING.PRINT", GUI_PROCESS)


class MatchPhotoPairCount(unittest.TestCase):
    """D-B063-7: Done with too few pairs names the count to reach, as CAD.CAMERA.SOLVE counts it."""

    def test_pairs_needed(self):
        from Gui.camera_panel import pairs_needed

        self.assertEqual(pairs_needed(0.0), 6)   # field of view solved too
        self.assertEqual(pairs_needed(45.0), 4)  # known field of view


class RibbonTogglesShowTheirState(unittest.TestCase):
    """D-B062-1 / D-B065-1 / D-B065-2 / D-B066-1 / D-B068-1: toggles with no checked look on the ribbon."""

    def _ribbon(self):
        import types

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _module_stubs import ModuleStubs

        app = types.ModuleType("FoamApp")
        app.ActiveDocument = None
        app.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                            PrintMessage=lambda *_: None, PrintError=lambda *_: None)
        app.addDocumentObserver = lambda *_: None
        with ModuleStubs({"FoamApp": app, "FoamGui": types.ModuleType("FoamGui")}):
            from Gui import ribbon
        return ribbon

    def test_draw_style_follows_the_override_mode(self):
        ribbon = self._ribbon()
        self.assertIs(ribbon.draw_style_checked("Std_DrawStyleFlatLines", "Flat Lines"), True)
        self.assertIs(ribbon.draw_style_checked("Std_DrawStyleShaded", "Flat Lines"), False)
        self.assertIs(ribbon.draw_style_checked("Std_DrawStyleAsIs", ""), True)
        self.assertIs(ribbon.draw_style_checked("Std_DrawStylePoints", "Point"), True)
        self.assertIsNone(ribbon.draw_style_checked("Std_DrawStyleShaded", None))
        self.assertEqual(set(ribbon.DRAW_STYLE_MODES), set(ribbon._ACTION_ONLY_DRAW_STYLES))


class HideLeavesTheSceneAlone(unittest.TestCase):
    """D-B069-1: Select Visible then Hide must not hide the grid, the lights and the scene object."""

    def test_model_first(self):
        import types

        from foamcad.scene import model as m

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _module_stubs import ModuleStubs

        app = types.ModuleType("FoamApp")
        app.Console = types.SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                                            PrintMessage=lambda *_: None, PrintError=lambda *_: None)
        with ModuleStubs({"FoamApp": app, "FoamGui": types.ModuleType("FoamGui")}):
            from Gui.commands_display import model_first

        def scene(name, kind):
            return types.SimpleNamespace(Name=name, PropertiesList=[m.TYPE_PROPERTY], **{m.TYPE_PROPERTY: kind})

        light, grid = scene(m.LIGHT_OBJECT, m.TYPE_LIGHT), scene(m.GRID_OBJECT, m.TYPE_GRID)
        body = types.SimpleNamespace(Name="Base", PropertiesList=[])
        self.assertEqual(model_first([light, body, grid]), [body])
        self.assertEqual(model_first([light]), [light])  # a light picked on its own is still hidden
        self.assertEqual(model_first([]), [])


class ExportSaysWhatItWrote(unittest.TestCase):
    """D-B075-2 / D-B076-5 / D-B063-11: an export that leaves the model as it was names the file it wrote."""

    def test_written_file_replaces_no_change(self):
        import os
        import tempfile
        import types

        from Gui.result_text import truthful_text, written_lines

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "sheet.pdf")
            with open(path, "wb") as handle:
                handle.write(b"%PDF-1.4 ten")
            result = types.SimpleNamespace(artifacts=[types.SimpleNamespace(kind="drawing_pdf", payload={"path": path}),
                                                      types.SimpleNamespace(kind="x", payload={"path": path + "-"})])
            wrote = written_lines(result)
            self.assertEqual(wrote, ["Wrote sheet.pdf (12 bytes) in %s" % folder])
            same = ("stamp", 3)
            self.assertEqual(truthful_text("committed\nnote", "COMMITTED", same, same, wrote), wrote[0] + "\nnote")
            self.assertTrue(truthful_text("committed", "COMMITTED", same, same).startswith("No change"))
        from Gui.result_text import kept_open_text

        kept = kept_open_text("Export Drawing DXF", "Wrote a.dxf (3 bytes) in N:\\x")
        self.assertEqual(kept, "Wrote a.dxf (3 bytes) in N:\\x\nThe tool stays open for the next one.")


class DrawingTabFollowsTheSheet(unittest.TestCase):
    """D-B072-1 / D-B074-1: a document that holds a drawing sheet brings the Drawing tab forward."""

    def test_context_tabs(self):
        import types

        from Gui.layout_context import DEFAULT_HIDDEN_TABS, context_tabs, visible_tab_labels

        page = types.SimpleNamespace(TypeId="TechDraw::DrawPage")
        body = types.SimpleNamespace(TypeId="Part::Feature")
        self.assertEqual(context_tabs(types.SimpleNamespace(Objects=[body, page])), {"Drawing"})
        self.assertEqual(context_tabs(types.SimpleNamespace(Objects=[body])), frozenset())
        self.assertEqual(context_tabs(None), frozenset())
        self.assertIn("Drawing", DEFAULT_HIDDEN_TABS)
        labels = ["Design", "Measure", "Drawing"]
        self.assertIn("Drawing", visible_tab_labels(labels, "custom", {"Drawing"}, "Design"))
        self.assertNotIn("Drawing", visible_tab_labels(labels, "custom", frozenset(), "Design"))


class RefreshKeepsAnEmptySheetsTitleBlock(unittest.TestCase):
    """D-B072-6: Refresh on a sheet that draws no part cleared the title, creator and approver."""

    def test_no_sources_changes_nothing(self):
        import types
        from foamcad.drawing import titleblock as TB
        texts = {"title": "housing", "creator": "A. Nemesis", "approval_person": "B. Hecate", "sheet_number": "0 / 2"}
        page = types.SimpleNamespace(Template=types.SimpleNamespace(EditableTexts=dict(texts)), PropertiesList=[])
        self.assertEqual(TB.fill_sheet(page, [], first_only=False, today="2026-12-19"), [])
        self.assertEqual(page.Template.EditableTexts, texts)


class HiddenLineDrawsNoMeshTriangles(unittest.TestCase):
    """D-B065-4: under Hidden Line's LINES override a face set drew its display-mesh triangles."""

    def test_face_set_skips_the_lines_pass(self):
        source = MODULE.parents[1] / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.cpp"
        if not source.exists():
            self.skipTest("Part sources not in this tree")
        text = source.read_text(encoding="utf-8")
        self.assertIn("SoOverrideElement::getDrawStyleOverride(action->getState())", text)
        self.assertIn("SoDrawStyleElement::get(action->getState()) == SoDrawStyleElement::LINES", text)

    def test_hidden_line_shows_the_edges_in_a_contrasting_colour(self):
        gui = MODULE.parents[1] / "Gui" / "View3DInventorViewer.cpp"
        edges = MODULE.parents[1] / "Mod" / "Part" / "Gui" / "SoBrepEdgeSet.cpp"
        if not gui.exists() or not edges.exists():
            self.skipTest("C++ sources not in this tree")
        viewer = gui.read_text(encoding="utf-8")
        hidden = viewer[viewer.index('else if (mode == "Hidden Line") {'):]
        self.assertIn('std::string flatLines = "Flat Lines";', hidden[:hidden.index("HIDDEN_LINE")])
        text = edges.read_text(encoding="utf-8")
        self.assertIn("bool SoBrepEdgeSet::hiddenLineContrast(SoState* state)", text)
        self.assertIn("glGetFloatv(GL_COLOR_CLEAR_VALUE, clear);", text)


class ScreenshotDialogFolder(unittest.TestCase):
    """D-B069-4: the Save Image dialog opened in the bin folder and forgot the folder of the last picture."""

    def test_screenshot_uses_the_working_directory(self):
        source = MODULE.parents[1] / "Gui" / "CommandView.cpp"
        if not source.exists():
            self.skipTest("Gui sources not in this tree")
        text = source.read_text(encoding="utf-8")
        self.assertIn("fd.setDirectory(FileDialog::getWorkingDirectory());", text)
        self.assertIn("FileDialog::setWorkingDirectory(fn);", text)


class PolylinePerpendicularSegment(unittest.TestCase):
    """D-R09-1: M (perpendicular) kept free-mode suggestions, and a double click after it added a third segment."""

    def test_no_free_suggestions_and_double_click_ends(self):
        source = MODULE.parents[1] / "Mod" / "Sketcher" / "Gui" / "DrawSketchHandlerLineSet.h"
        if not source.exists():
            self.skipTest("Sketcher sources not in this tree")
        text = source.read_text(encoding="utf-8")
        self.assertIn("FoamCAD M7 D-R09-1: a tangent/perpendicular segment (M) is not sought", text)
        self.assertIn("hasSegmentPress && (onSketchPos - segmentPress).Length() <= 1e-6 * scale", text)
        self.assertIn("segmentPress = onSketchPos;", text)


class ConstraintToolNamesARefusedPick(unittest.TestCase):
    """MD-A0014: a pick the constraint tool's selection gate refuses (Block on a point) gave no notice."""

    def test_a_gate_refused_preselection_counts_as_a_pick(self):
        sketcher = MODULE.parents[1] / "Mod" / "Sketcher" / "Gui"
        if not (sketcher / "CommandConstraints.cpp").exists():
            self.skipTest("Sketcher sources not in this tree")
        text = (sketcher / "CommandConstraints.cpp").read_text(encoding="utf-8")
        self.assertIn("if (VtId >= 0 || CrvId >= 0 || CrsId >= 0 || isPreselectionBlocked()) {", text)
        view = (sketcher / "ViewProviderSketch.h").read_text(encoding="utf-8")
        self.assertIn("return preselection.blockedPreselection;", view)


class SavedViewStateIsKept(unittest.TestCase):
    """D-B070-7: a file saved from the GUI (with GuiDocument.xml) keeps every body hidden on open."""

    def test_only_a_file_with_gui_state_counts(self):
        import tempfile
        import zipfile

        import ast
        import types

        source = (MODULE / "Gui" / "onboarding.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body
                    if isinstance(n, ast.FunctionDef) and n.name == "saved_with_view_state")
        module = types.SimpleNamespace()
        exec(compile(ast.Module([node], []), "onboarding.py", "exec"), vars(module))  # noqa: S102 - the one pure function
        with tempfile.TemporaryDirectory() as folder:
            gui, headless = Path(folder) / "gui.foamcad", Path(folder) / "headless.foamcad"
            with zipfile.ZipFile(gui, "w") as archive:
                archive.writestr("Document.xml", "<Document/>")
                archive.writestr("GuiDocument.xml", "<Document/>")
            with zipfile.ZipFile(headless, "w") as archive:
                archive.writestr("Document.xml", "<Document/>")
            self.assertTrue(module.saved_with_view_state(str(gui)))
            self.assertFalse(module.saved_with_view_state(str(headless)))
            self.assertFalse(module.saved_with_view_state(""))



class TablesKeepClearOfTheTitleBlock(unittest.TestCase):
    """D-B075-3/4: the title block box the BOM and revision tables are placed around."""

    def test_title_block_of_the_default_template(self):
        import ast
        import re
        import types

        source = (MODULE / "foamcad" / "drawing" / "assembly_handlers.py").read_text(encoding="utf-8")
        node = next(n for n in ast.parse(source).body
                    if isinstance(n, ast.FunctionDef) and n.name == "title_block_rect")
        module = types.SimpleNamespace(re=re, HD=types.SimpleNamespace(_sheet_size=lambda page: (420.0, 297.0)),
                                       __package__="foamcad.drawing")  # for its own relative import
        exec(compile(ast.Module([node], []), "assembly_handlers.py", "exec"), vars(module))  # noqa: S102
        templates = MODULE.parent / "TechDraw" / "Templates" / "ISO"
        page = types.SimpleNamespace(Template=types.SimpleNamespace(
            Template=str(templates / "A3_Landscape_ISO5457_minimal.svg")))
        x0, y0, x1, y1 = module.title_block_rect(page)
        self.assertLessEqual(x0, 230.0)
        self.assertEqual((y0, x1), (10.0, 410.0))
        self.assertGreaterEqual(y1, 297.0 - 233.0)  # the projection symbol above the frame is inside
        page.Template.Template = str(templates / "A3_Landscape_blank.svg")
        self.assertIsNone(module.title_block_rect(page))

if __name__ == "__main__":
    unittest.main()
