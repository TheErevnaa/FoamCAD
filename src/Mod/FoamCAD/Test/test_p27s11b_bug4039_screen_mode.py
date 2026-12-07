# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4039 / BUG-4153 / BUG-4041: TechDraw Screen Mode and per-object edge fuzz, ported from upstream.

- Edge fuzz per object (upstream 451f1bd854, a914690183, eedb115db9): EdgeFuzz/MarkFuzz are read once when a
  drawing item is made, not on every ``shape()`` call.
- Screen Mode (upstream d8f44d4d6c, P29-204): drawing edges and vertices keep a constant on-screen size. FoamCAD
  ports it OFF by default (R7, no-regression rule), and switches it off around every print/export in PagePrinter
  (FoamCAD's exports call ``TechDrawGui.exportPageAsSvg/Pdf``, which bypass MDIViewPage).
- MCP coverage: ``view_overlay drawing_screen_mode`` sets it, every view tool's state reads it.
- BUG-4041: ``formatGeometricEdge`` replaces the line number of an edge already formatted, as upstream does.

The C++ parts are source contracts (they need a TechDraw/TechDrawGui build to run); plain CPython.
"""
from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
_SRC = _MODULE.parents[1]  # src/
_TDG = _SRC / "Mod" / "TechDraw" / "Gui"
_TDA = _SRC / "Mod" / "TechDraw" / "App"

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from foamcad.agent.view_tools import DRAWING_SCREEN_MODE_PARAM, validate  # noqa: E402


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")


def _function(text: str, signature: str) -> str:
    start = text.index(signature)
    end = text.find("\n}\n", start)
    return text[start:end]


@unittest.skipUnless(_TDG.is_dir(), "TechDraw sources not in this tree")
class EdgeFuzzPerObject(unittest.TestCase):
    def test_fuzz_is_read_once_per_item(self):
        prim = _read(_TDG / "QGIPrimPath.cpp")
        ctor = _function(prim, "QGIPrimPath::QGIPrimPath()")
        self.assertIn("PreferencesGui::edgeFuzz()", ctor)
        self.assertIn("m_edgeFuzz = m_edgeFuzzBase;", ctor)
        for name in ("QGIEdge.cpp", "QGIDimLines.cpp", "QGEPath.cpp"):
            self.assertIn("m_edgeFuzz", _read(_TDG / name), name)
        cmark = _read(_TDG / "QGICMark.cpp")
        self.assertIn("PreferencesGui::markFuzz()", _function(cmark, "QGICMark::QGICMark(int index)"))
        self.assertIn("m_markFuzz", _function(cmark, "QPainterPath QGICMark::shape() const"))

    def test_no_per_paint_lookup_is_left(self):
        for path in _TDG.glob("*.cpp"):
            text = _read(path)
            self.assertNotIn("getEdgeFuzz()", text, path.name)
            if path.name != "PreferencesGui.cpp":
                self.assertNotIn('"MarkFuzz"', text, path.name)
                self.assertNotIn('"EdgeFuzz"', text, path.name)

    def test_mark_fuzz_accessor(self):
        self.assertIn("static double      markFuzz();", _read(_TDG / "PreferencesGui.h"))
        self.assertIn('GetFloat("MarkFuzz", 5.0)', _function(_read(_TDG / "PreferencesGui.cpp"),
                                                             "double PreferencesGui::markFuzz()"))


@unittest.skipUnless(_TDG.is_dir(), "TechDraw sources not in this tree")
class ScreenModeIsOffByDefault(unittest.TestCase):
    def test_preference_default_off(self):
        text = _read(_TDG / "PreferencesGui.cpp")
        self.assertIn('GetBool("ScreenMode", false)', _function(text, "bool PreferencesGui::screenMode()"))
        self.assertNotIn('GetBool("ScreenMode", true)', text)

    def test_preferences_page_checkbox_default_off(self):
        ui = _read(_TDG / "DlgPrefsTechDrawScale.ui")
        block = ui[ui.index('name="cbScreenMode"'):ui.index("</widget>", ui.index('name="cbScreenMode"'))]
        self.assertRegex(block, r'name="checked">\s*<bool>false</bool>')
        self.assertIn("<cstring>Mod/TechDraw/View</cstring>", block)
        imp = _read(_TDG / "DlgPrefsTechDrawScaleImp.cpp")
        for widget in ("cbScreenMode", "pdsbScreenVertexSize", "pdsbScreenEdgeWidth"):
            self.assertIn(f"ui->{widget}->onSave();", imp)
            self.assertIn(f"ui->{widget}->onRestore();", imp)

    def test_off_means_no_walk_over_items(self):
        scene = _read(_TDG / "QGSPage.cpp")
        body = _function(scene, "void QGSPage::updateScreenScale()")
        self.assertLess(body.index("if (!screenMode && !m_screenScaled)"), body.index("items()"))
        self.assertIn("bool m_screenScaled{false};", _read(_TDG / "QGSPage.h"))

    def test_widths_unchanged_when_off(self):
        util = _function(_read(_TDG / "DrawGuiUtil.cpp"), "double DrawGuiUtil::screenWidth(double sceneWidth)")
        self.assertRegex(util, r"if \(!PreferencesGui::screenMode\(\)\) \{\s*return sceneWidth;")

    def test_scalable_items(self):
        header = _read(_TDG / "ScreenScalable.h")
        self.assertIn("double m_screenScale = 1.0;", header)
        self.assertIn("ScreenScalable.h", _read(_TDG / "CMakeLists.txt"))
        for name in ("QGIEdge.h", "QGIVertex.h"):
            self.assertIn("public ScreenScalable", _read(_TDG / name), name)
        self.assertIn("void setScreenScale(double scale) override;", _read(_TDG / "QGICMark.h"))

    def test_page_menu_toggles_the_preference(self):
        page = _read(_TDG / "MDIViewPage.cpp")
        self.assertIn('tr("Screen &Mode")', page)
        menu = _function(page, "void MDIViewPage::contextMenuEvent(QContextMenuEvent* event)")
        self.assertIn("menu.addAction(m_toggleScreenModeAction);", menu)
        self.assertIn("m_toggleScreenModeAction->setChecked(PreferencesGui::screenMode());", menu)
        self.assertIn("PreferencesGui::setScreenMode(!PreferencesGui::screenMode());",
                      _function(page, "void MDIViewPage::toggleScreenMode()"))
        self.assertIn("void toggleScreenMode();", _read(_TDG / "MDIViewPage.h"))

    def test_open_pages_redraw_when_the_preference_changes(self):
        qgvpage = _read(_TDG / "QGVPage.cpp")
        self.assertIn('hGrpView = Preferences::getPreferenceGroup("View");', qgvpage)
        self.assertIn('strcmp(Reason, "ScreenMode") == 0', qgvpage)
        self.assertIn("hGrpView->Detach(this);", qgvpage)

    def test_prints_and_exports_use_paper_widths(self):
        printer = _read(_TDG / "PagePrinter.cpp")
        self.assertIn("class ScreenModeOff", printer)
        for signature in ("void PagePrinter::printAll(QPrinter* printer, App::Document* doc)",
                          "void PagePrinter::printAllPdf(QPrinter* printer, App::Document* doc)",
                          "void PagePrinter::print(ViewProviderPage* vpPage, QPrinter* printer, bool isPreview)",
                          "void PagePrinter::printPdf(ViewProviderPage* vpPage, const std::string& file)",
                          "void PagePrinter::saveSVG(ViewProviderPage* vpPage, const std::string& file)"):
            self.assertIn("ScreenModeOff paperWidths;", _function(printer, signature), signature)
        guard = printer[printer.index("class ScreenModeOff"):printer.index("}  // namespace")]
        self.assertIn("if (m_wasOn)", guard)  # off: no preference write, no redraw of open pages

    def test_no_base_scope_guard_dependency(self):
        # upstream used Base::ScopeGuard, which this tree does not have
        self.assertNotIn("Base::ScopeGuard", _read(_TDG / "MDIViewPage.cpp"))


@unittest.skipUnless(_TDA.is_dir(), "TechDraw sources not in this tree")
class LineNumberApi(unittest.TestCase):
    def test_format_geometric_edge_replaces_the_line_number(self):
        text = _read(_TDA / "DrawViewPartPyImp.cpp")
        body = _function(text, "PyObject* DrawViewPartPy::formatGeometricEdge(PyObject *args)")
        self.assertIn("gf->m_format.setLineNumber(TechDraw::LineGenerator::fromQtStyle((Qt::PenStyle) style));",
                      body)
        self.assertIn('#include "LineGenerator.h"', text)

    def test_decorate_line_and_cosmetic_format_take_a_line_number(self):
        text = _read(_TDA / "DrawViewPartPyImp.cpp")
        body = _function(text, "PyObject* DrawViewPartPy::decorateLine(PyObject *args)")
        self.assertIn('"sidOp"', body)
        self.assertIn('dict.setItem("lineNumber"', _read(_TDA / "CosmeticEdgePyImp.cpp"))


class McpScreenMode(unittest.TestCase):
    def test_view_overlay_takes_drawing_screen_mode(self):
        validate("view_overlay", {"drawing_screen_mode": True})
        validate("view_overlay", {"drawing_screen_mode": False, "axes": True})
        with self.assertRaises(CadApiError) as ctx:
            validate("view_overlay", {"drawing_screen_mode": "on"})
        self.assertIn("drawing_screen_mode", str(ctx.exception))

    def test_refusal_names_the_key(self):
        with self.assertRaises(CadApiError) as ctx:
            validate("view_overlay", {})
        self.assertIn("drawing_screen_mode", str(ctx.exception))

    def test_mcp_schema_lists_it(self):
        tools = {tool[0]: tool for tool in mcp.TOOLS}
        schema = tools["view_overlay"][2]
        self.assertEqual(schema["drawing_screen_mode"]["type"], "boolean")
        self.assertIn("default", schema["drawing_screen_mode"]["description"])

    def test_param_is_the_techdraw_view_group(self):
        self.assertEqual(DRAWING_SCREEN_MODE_PARAM,
                         ("User parameter:BaseApp/Preferences/Mod/TechDraw/View", "ScreenMode"))
        # the same group and key the C++ preference and the .ui use
        if _TDG.is_dir():
            self.assertIn('getPreferenceGroup("View")->GetBool("ScreenMode"', _read(_TDG / "PreferencesGui.cpp"))

    def test_gui_reads_default_off_and_sets_it(self):
        store: dict = {}

        class _Group:
            def GetBool(self, key, default):
                return store.get(key, default)

            def SetBool(self, key, value):
                store[key] = value

        paths = []
        app = types.ModuleType("FoamApp")
        app.ParamGet = lambda path: paths.append(path) or _Group()
        with patch_modules(FoamApp=app, FoamGui=types.ModuleType("FoamGui")):
            from Gui import view_tools as gv

            self.assertFalse(gv.drawing_screen_mode())
            gv._view_overlay(None, None, {"drawing_screen_mode": True})
            self.assertTrue(gv.drawing_screen_mode())
            gv.set_drawing_screen_mode(False)
            self.assertIs(store["ScreenMode"], False)
        self.assertEqual(set(paths), {DRAWING_SCREEN_MODE_PARAM[0]})


if __name__ == "__main__":
    unittest.main()
