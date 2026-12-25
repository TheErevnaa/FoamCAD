# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane B run 16: drawing export and redraw cost (thin-core TechDraw changes approved by the lead).

- BUG-4434: ``LineGenerator::getAvailableLineStandards`` listed the line-standard folder for every drawn edge
  (``getLinePen`` -> ``isProportional``); the list is now kept per folder and listed again when the
  LineDefLocation preference names another folder or the folder's modification time changes.
- BUG-4431: ``PagePrinter`` print/export ended with ``DrawPage::redrawCommand()``, which recomputed every view
  (hidden-line removal again for the whole sheet); it now repaints the scene once it has left the exporting state.
- BUG-4432: with the two above, an export redraws every edge twice (exporting state, then normal) instead of three
  times plus a recompute; ``renderPage`` no longer refreshes while still exporting.
- BUG-4435: the r15 drawing check waits on ready states (pick in the box, form can commit, the apply's receipt).

The C++ parts are source contracts (they need a TechDraw/TechDrawGui build to run); the live timings are in
``Test/p27s11b_r15_drawing_gui_check.py`` (B4, B5). Plain CPython.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
_SRC = _MODULE.parents[1]  # src/
_TDG = _SRC / "Mod" / "TechDraw" / "Gui"
_TDA = _SRC / "Mod" / "TechDraw" / "App"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")


def _function(text: str, signature: str) -> str:
    start = text.index(signature)
    end = text.find("\n}\n", start)
    return text[start:end]


def _code(text: str) -> str:
    """The text without // comments (a comment may name the call it replaced)."""
    return re.sub(r"//[^\n]*", "", text)


@unittest.skipUnless(_TDA.is_dir(), "TechDraw sources not in this tree")
class LineStandardsCachedBug4434(unittest.TestCase):
    def setUp(self):
        self.text = _code(_read(_TDA / "LineGenerator.cpp"))
        self.cached = _function(self.text, "std::vector<std::string> LineGenerator::getAvailableLineStandards()")

    def test_the_folder_is_listed_only_on_a_cache_miss(self):
        self.assertEqual(self.text.count("getDirectoryContent()"), 1)
        self.assertNotIn("getDirectoryContent", self.cached)
        self.assertIn("listLineStandards(folder)", self.cached)
        lister = _function(self.text, "std::vector<std::string> listLineStandards(const std::string& folder)")
        self.assertIn("getDirectoryContent()", lister)
        self.assertIn("std::sort", lister)

    def test_the_cache_follows_the_preference_and_the_folder(self):
        self.assertIn("Preferences::lineDefinitionLocation()", self.cached)
        self.assertIn("folder == cachedFolder", self.cached)
        self.assertIn("std::filesystem::last_write_time", self.cached)
        self.assertIn("stamp != cachedStamp", self.cached)
        # the folder's stamp is looked at again at most once a second, not per edge
        self.assertIn("std::chrono::seconds(1)", self.cached)
        self.assertIn("std::lock_guard<std::mutex>", self.cached)

    def test_per_edge_callers_use_the_cached_list(self):
        pen = _function(self.text, "QPen LineGenerator::getLinePen(size_t lineNumber, double nominalLineWidth)")
        self.assertIn("isCurrentProportional()", pen)
        proportional = _function(self.text, "bool LineGenerator::isProportional(size_t standardIndex)")
        self.assertIn("getAvailableLineStandards()", proportional)


@unittest.skipUnless(_TDG.is_dir(), "TechDraw sources not in this tree")
class ExportRepaintsWithoutRecomputeBug4431(unittest.TestCase):
    def setUp(self):
        self.text = _code(_read(_TDG / "PagePrinter.cpp"))

    def test_no_export_recomputes_the_page(self):
        self.assertNotIn("redrawCommand", self.text)
        self.assertNotIn("recompute", self.text)

    def test_each_print_and_export_repaints_after_leaving_the_exporting_state(self):
        for signature in ("void PagePrinter::print(ViewProviderPage* vpPage, QPrinter* printer, bool isPreview)",
                          "void PagePrinter::printPdf(ViewProviderPage* vpPage, const std::string& file)",
                          "void PagePrinter::printAllPdf(QPrinter* printer, App::Document* doc)"):
            body = _function(self.text, signature)
            off = body.rindex("setExportingPdf(false)")
            self.assertGreater(body.rindex("refreshViews()"), off, signature)
        self.assertIn("refreshViews()", _function(self.text, "void PagePrinter::printAll(QPrinter* printer"))

    def test_render_page_draws_once_in_the_exporting_state(self):
        # BUG-4432: the refresh after the render ran while still exporting, a full redraw for nothing
        body = _function(self.text, "void PagePrinter::renderPage(ViewProviderPage* vpp, QPainter& painter")
        render = body.index("render(&painter")
        self.assertEqual(body.count("refreshViews()"), 1)
        self.assertLess(body.index("refreshViews()"), render)


class R15CheckWaitsOnReadyStateBug4435(unittest.TestCase):
    def test_base_view_waits_for_the_pick_the_gate_and_the_receipt(self):
        text = _read(_MODULE / "Test" / "p27s11b_r15_drawing_gui_check.py")
        body = text[text.index("    def base_view("):text.index("    # ====", text.index("    def base_view("))]
        self.assertNotIn("g.pump(600)", body)
        self.assertIn("_foamcad_can_commit()", body)
        self.assertIn('getattr(dock, "_foamcad_receipt"', body)  # the closed form has given it up (OD-1)
        self.assertIn("receipt = receipt_of()", body)
        self.assertIn("_settled(receipt)", body)
        self.assertIn("g.wait(answered", body)

    def test_base_view_types_no_shown_view_and_waits_for_a_steady_form(self):
        # run 17: A2 failed on every ERE-3 run (Done not taken); no letters for a View already shown, Done only
        # after the form held still on several polls, and what an untaken click met goes into the step's detail
        text = _read(_MODULE / "Test" / "p27s11b_r15_drawing_gui_check.py")
        body = text[text.index("    def base_view("):text.index("    # ====", text.index("    def base_view("))]
        self.assertIn('if str(combo.currentText()).lower() != direction:', body)
        self.assertLess(body.index("currentText()).lower() != direction"), body.index("g.pick_combo(combo"))
        self.assertIn("held[0] >= 4", body)
        self.assertLess(body.index("ready = g.wait(ready_now"), body.index("g.click(dock._foamcad_apply_button"))
        self.assertIn("before_click = diagnose(dock)", body)
        self.assertIn("def diagnose(dock):", text)


if __name__ == "__main__":
    unittest.main()
