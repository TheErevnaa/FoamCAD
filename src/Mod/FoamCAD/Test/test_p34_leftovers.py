# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 leftovers: the pure parts.

* Weld edit-after-place (BUG-4702 follow-up): what a placed weld symbol reads back as, what its edit form sends,
  which sheet items a double-click takes to the weld panel, and how the scheduler and the parameter table know
  ``DRAWING.ANNOTATE edit``. The operation itself is checked in ``Test/drawing_ext_native_check.py``.
* The "More design tools" menu lists a button whose drop-down starts with its own command once.
* The IFC Import tool tip agrees with ``ifc_import.IMPORT_LOSSES``.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _app = types.ModuleType("FoamApp")
    _app.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None)
    _STUBS.stubs["FoamApp"] = _app
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")

with _STUBS:
    from Gui import drawing_panels_ext as E  # noqa: E402
    from Gui import ribbon  # noqa: E402
    from Gui.ribbon_spec import B, iter_buttons  # noqa: E402
    from foamcad.drawing import model_ext as X  # noqa: E402
    from foamcad.drawing import notes  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

AWS = "C:/app/Mod/TechDraw/Symbols/Welding/AWS/"
BLANK = "C:\\app\\Mod\\TechDraw\\Symbols\\Welding\\blankTile.svg"


def _tile(row, file=BLANK, left=""):
    return SimpleNamespace(TypeId=notes.TILE, TileRow=row, SymbolFile=file, LeftText=left)


def _weld(tiles, kind="fillet", **props):
    symbol = SimpleNamespace(TypeId=notes.WELD, Name="Weld", FcKind=kind, TailText="", AllAround=False,
                             FieldWeld=False, InList=list(tiles))
    for name, value in props.items():
        setattr(symbol, name, value)
    for tile in tiles:
        tile.TileParent = symbol
    return symbol


class WeldValues(unittest.TestCase):
    def test_a_placed_symbol_reads_back_as_the_panel_values(self):
        symbol = _weld([_tile(0, AWS + "filletUp.svg", "6"), _tile(-1)], AllAround=True)
        self.assertEqual(notes.weld_values(symbol), {"weld_type": "fillet", "side": "arrow", "size": "6", "text": "",
                                                     "all_around": True, "field": False})

    def test_the_side_is_the_tile_with_a_picture_not_the_blank_one(self):
        symbol = _weld([_tile(0), _tile(-1, AWS + "VDown.svg", "8")], kind="v_groove", TailText="GTAW",
                       FieldWeld=True)
        self.assertEqual(notes.weld_values(symbol), {"weld_type": "v_groove", "side": "other", "size": "8",
                                                     "text": "GTAW", "all_around": False, "field": True})

    def test_a_symbol_made_elsewhere_still_opens(self):
        # no FoamCAD record of its type, no picture on either tile: the form opens on the first choices
        values = notes.weld_values(_weld([_tile(0), _tile(-1)], kind=""))
        self.assertEqual((values["weld_type"], values["side"]), (X.WELD_TYPES[0], X.WELD_SIDES[0]))
        self.assertEqual(notes.weld_values(_weld([], kind=""))["size"], "")

    def test_annotate_edits_before_it_asks_for_a_view(self):
        source = (MODULE / "foamcad" / "drawing" / "notes.py").read_text(encoding="utf-8")
        body = source[source.index("def annotate(ctx)"):]
        self.assertLess(body.index('ctx.command.params.get("edit")'), body.index("_page_and_view(ctx, kind)"))
        edit = source[source.index("def weld_edit(ctx)"):source.index("def datum(ctx, page, view)")]
        self.assertIn("ctx.modified.append(HD._ref(obj.Name))", edit)  # changed, not created: one undo step
        self.assertNotIn("addObject", edit)

    def test_the_parameter_and_the_footprint(self):
        from foamcad.facade import footprint  # noqa: PLC0415
        from foamcad.facade.param_spec import SPEC  # noqa: PLC0415

        self.assertIn("edit", SPEC["DRAWING.ANNOTATE"])
        self.assertIn("edit", footprint.OP_TARGET_KEYS["DRAWING.ANNOTATE"])
        self.assertIn("DRAWING.ANNOTATE", footprint.CREATE_AND_MODIFY)
        found = footprint.footprint("DRAWING.ANNOTATE", {"kind": "weld", "edit": "Weld", "size": "8"})
        self.assertIn("Weld", {name.rpartition("#")[2] for name in found.writes})


class WeldPanel(unittest.TestCase):
    def test_the_edit_form_has_the_weld_fields_only(self):
        now = {"weld_type": "v_groove", "side": "other", "size": "8", "text": "GTAW", "all_around": True,
               "field": False}
        fields = E.weld_edit_fields(now)
        self.assertEqual([f["name"] for f in fields], ["weld_type", "side", "size", "text", "all_around", "field"])
        self.assertEqual({f["name"]: f["default"] for f in fields}, now)
        self.assertFalse(any(f["remember"] for f in fields))  # it opens on the symbol, not on the last weld made
        placed = {f["name"]: f for f in E.annotate_fields("weld")}
        self.assertEqual([f["label"] for f in fields], [placed[f["name"]]["label"] for f in fields])

    def test_done_sends_an_edit_of_that_symbol(self):
        values = {"weld_type": "bead", "side": "arrow", "size": "", "text": "", "all_around": False, "field": True,
                  "repeat": True}
        self.assertEqual(E.weld_edit_params("Weld001", values),
                         {"kind": "weld", "edit": "Weld001", "weld_type": "bead", "side": "arrow", "size": "",
                          "text": "", "all_around": False, "field": True})

    def test_a_double_click_on_any_part_of_the_symbol_finds_it(self):
        tile = _tile(0, AWS + "filletUp.svg")
        symbol = _weld([tile])
        leader = SimpleNamespace(TypeId="TechDraw::DrawLeaderLine", InList=[symbol])
        note_leader = SimpleNamespace(TypeId="TechDraw::DrawLeaderLine",
                                      InList=[SimpleNamespace(TypeId="TechDraw::DrawRichAnno")])
        self.assertIs(E.weld_symbol_of(symbol), symbol)
        self.assertIs(E.weld_symbol_of(tile), symbol)
        self.assertIs(E.weld_symbol_of(leader), symbol)
        self.assertIsNone(E.weld_symbol_of(note_leader))
        self.assertIsNone(E.weld_symbol_of(SimpleNamespace(TypeId="TechDraw::DrawViewPart")))

    def test_it_is_registered_for_the_tree_and_watched_on_the_sheet(self):
        source = (MODULE / "Gui" / "drawing_panels.py").read_text(encoding="utf-8")
        register = source[source.index("def register_edits()"):]
        self.assertIn('register_editor(ext.OPS["annotate"], ext.WELD_EDIT, panel=ext.open_weld_edit, '
                      'matches=_is_weld)', register)
        self.assertIn("ext.watch_sheet_double_click()", register)
        self.assertEqual(E.WELD_TYPE_ID, notes.WELD)
        watch = (MODULE / "Gui" / "drawing_panels_ext.py").read_text(encoding="utf-8")
        watch = watch[watch.index("def watch_sheet_double_click"):watch.index("def _follow_break_span")]
        self.assertIn("(QtCore.QEvent.MouseButtonDblClick,)", watch)
        self.assertIn("PAGE_VIEW_CLASS", watch)


class OverflowMenu(unittest.TestCase):
    def test_a_button_that_is_its_menus_first_entry_is_listed_once(self):
        enclosure = next(b for _tab, _group, b in iter_buttons() if b.label == "Enclosure")
        self.assertEqual(enclosure.menu[0].action, enclosure.action)  # the case
        entries = ribbon.overflow_entries(enclosure)
        self.assertEqual([e.action for e in entries], [m.action for m in enclosure.menu])
        self.assertEqual(entries[0].label, "Box (Rectangular) Enclosure")

    def test_other_buttons_keep_their_own_entry_first(self):
        plain = B("Pull", "FoamCAD_Pull", "pull")
        self.assertEqual(ribbon.overflow_entries(plain), [plain])
        variants = (B("One", "FoamCAD_One", "pull"), B("Two", "FoamCAD_Two", "pull"),
                    B("One again", "FoamCAD_One", "pull"))
        split = B("Main", "FoamCAD_Main", "pull", menu=variants)
        self.assertEqual([e.label for e in ribbon.overflow_entries(split)], ["Main", "One", "Two"])

    def test_the_menu_is_built_from_it(self):
        source = (MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        page = source[source.index("def _compact_design_page"):source.index("def _finish_assembly_edit_before_design")]
        self.assertIn("for entry in overflow_entries(button):", page)
        self.assertNotIn("(button, *button.menu)", page)


class IfcImportTip(unittest.TestCase):
    def test_the_tool_tip_says_what_the_import_reads(self):
        from foamcad.publish.ifc_import import IMPORT_LOSSES  # noqa: PLC0415

        source = (MODULE / "Gui" / "commands_bim.py").read_text(encoding="utf-8")
        command = " ".join(source[source.index("class ImportIfc"):source.index("def Activated", source.index(
            "class ImportIfc"))].replace('"', "").split())
        losses = " ".join(IMPORT_LOSSES)
        self.assertIn("one colour (the body's first surface style) and one material name per element are read", losses)
        self.assertIn("One colour and one material name per element are read", command)
        self.assertIn("textures, per-face styles and layered material sets are not", command)
        self.assertIn("triangle / polygon meshes come back faceted", losses)
        self.assertIn("Bodies the file stores as meshes come back faceted", command)
        self.assertNotIn("curved surfaces come back faceted", command)
        self.assertNotIn("kept for re-export", command)


if __name__ == "__main__":
    unittest.main()
