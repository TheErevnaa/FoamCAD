# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 R1-R3: the Ribbon tabs page rules, the D1 tab defaults, the D5 migration and the D3/D4 switches.

Pure rules run on a bare interpreter; the core switches are read back from the sources of this tree
(skipped on a copy that holds only ``src/Mod/FoamCAD``).
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import layout_context as lc  # noqa: E402
from Gui import ribbon_tabs_page as page  # noqa: E402
from Gui.ribbon_spec import TAB_ORDER  # noqa: E402

PRIMARY = {"File", "Design", "Sketch", "Assembly", "Prepare", "Regions"}
#: D1 as the plan lists it (Material since step R4b).
D1_SHOWN = PRIMARY | {"Display", "Measure", "Surface", "Repair", "Parameters", "Publish", "Material"}
D1_HIDDEN = {"Drafting", "BIM", "Drawing", "Advanced"}
EXT = "ext:org.example.scan/Scan"
LABELS = (*TAB_ORDER, EXT)
SRC = MODULE.parents[1]  # .../src


def prefs(values):
    return SimpleNamespace(
        GetInt=lambda key, default=0: values.get(key, default),
        SetInt=lambda key, value: values.update({key: value}),
        GetString=lambda key, default="": values.get(key, default),
        SetString=lambda key, value: values.update({key: value}),
        GetBool=lambda key, default=False: values.get(key, default),
        SetBool=lambda key, value: values.update({key: value}))


def custom(labels=TAB_ORDER, shown="", pinned=(), current=None, developer=False):
    return lc.visible_tab_labels(labels, "custom", pinned, current, developer, *lc.parse_shown(shown))


class VisibleTabLabels(unittest.TestCase):
    def test_d1_default_tab_set(self):
        self.assertEqual(set(TAB_ORDER), D1_SHOWN | D1_HIDDEN)  # a new built-in tab must be placed by D1
        self.assertEqual(custom(), D1_SHOWN)
        self.assertEqual(lc.DEFAULT_PRESET, "custom")
        self.assertEqual(lc.DEFAULT_HIDDEN_TABS, {"Drafting", "BIM", "Drawing"})
        self.assertFalse(lc.DEFAULT_HIDDEN_TABS & lc.PRIMARY_TABS)

    def test_a_later_tab_joins_the_defaults(self):
        # the hook for the Material tab (R4b): a tab that is not hidden by default shows with nothing stored
        self.assertIn("Material", custom((*TAB_ORDER, "Material")))
        self.assertIn("Material", page.TAB_LINES)

    def test_every_preset(self):
        self.assertEqual(lc.PRESETS, ("all", "compact", "simple", "custom"))
        self.assertEqual(lc.visible_tab_labels(LABELS, "all"), set(LABELS))
        self.assertEqual(lc.visible_tab_labels(LABELS, "all", developer=False), set(LABELS) - {"Advanced"})
        self.assertEqual(lc.visible_tab_labels(LABELS, "compact"), PRIMARY)
        self.assertEqual(lc.visible_tab_labels(LABELS, "simple"), set(lc.SIMPLE_TABS))
        self.assertEqual(custom(LABELS), D1_SHOWN | {EXT})

    def test_custom_ticks(self):
        self.assertEqual(custom(shown="Drafting"), D1_SHOWN | {"Drafting"})
        self.assertEqual(custom(shown="-Display,-Measure"), D1_SHOWN - {"Display", "Measure"})
        self.assertEqual(custom(shown="BIM,-Surface, Drawing"), (D1_SHOWN | {"BIM", "Drawing"}) - {"Surface"})
        for primary in PRIMARY:  # a primary tab cannot be unticked
            self.assertIn(primary, custom(shown="-" + primary))
        # the other presets ignore ShownTabs
        self.assertEqual(lc.visible_tab_labels(TAB_ORDER, "compact", shown={"BIM"}, hidden={"Design"}), PRIMARY)

    def test_parse_and_serialize(self):
        self.assertEqual(lc.parse_shown(""), (frozenset(), frozenset()))
        self.assertEqual(lc.parse_shown("A,-B, ,-,C"), ({"A", "C"}, {"B"}))
        self.assertEqual(lc.parse_shown("A,-A"), ({"A"}, frozenset()))
        text = lc.serialize_shown({"Display": True, "BIM": False, EXT: False})
        self.assertEqual(lc.parse_shown(text), ({"Display"}, {"BIM", EXT}))

    def test_pins_and_the_current_tab(self):
        self.assertEqual(custom(pinned={"Drafting"}), D1_SHOWN | {"Drafting"})
        self.assertEqual(custom(shown="-Drafting", pinned={"Drafting"}), D1_SHOWN | {"Drafting"})
        # Drawing is hidden by default and still comes forward on Make Drawing (it becomes the current tab)
        self.assertEqual(custom(current="Drawing"), D1_SHOWN | {"Drawing"})
        self.assertEqual(lc.visible_tab_labels(TAB_ORDER, "compact", pinned={"BIM"}, current="Drawing"),
                         PRIMARY | {"BIM", "Drawing"})
        self.assertEqual(lc.visible_tab_labels(TAB_ORDER, "simple", pinned={"BIM"}, current="Drawing"),
                         set(lc.SIMPLE_TABS))

    def test_extension_tab(self):
        self.assertIn(EXT, custom(LABELS))                      # shown by default, like a built-in optional tab
        self.assertNotIn(EXT, custom(LABELS, shown="-" + EXT))  # and hidden by its tick (D14 "Show tab")
        self.assertIn(EXT, custom(LABELS, shown="-" + EXT, pinned={EXT}))
        self.assertNotIn(EXT, lc.visible_tab_labels(LABELS, "compact"))
        self.assertIn(EXT, lc.visible_tab_labels(LABELS, "compact", current=EXT))

    def test_advanced_rule(self):
        for mode in lc.PRESETS:
            hidden = lc.visible_tab_labels(TAB_ORDER, mode, {"Advanced"}, "Advanced", False, {"Advanced"})
            self.assertNotIn("Advanced", hidden, mode)
        self.assertIn("Advanced", lc.visible_tab_labels(TAB_ORDER, "custom", developer=True))
        self.assertIn("Advanced", lc.visible_tab_labels(TAB_ORDER, "all", developer=True))
        self.assertNotIn("Advanced", lc.visible_tab_labels(TAB_ORDER, "compact", developer=True))

    def test_measure_drawing_group_rule_is_unchanged(self):
        # BUG-1094: the Measure tab's Drawing group shows while the Drawing tab is hidden, never beside it
        self.assertEqual(lc.auto_hidden_groups(custom(current="Measure")), frozenset())
        self.assertEqual(lc.auto_hidden_groups(custom(shown="Drawing")), {"Measure/Drawing"})
        self.assertEqual(lc.auto_hidden_groups(custom(current="Drawing")), {"Measure/Drawing"})


class OnePlaceToChoose(unittest.TestCase):
    """H3: the page's ticks and the More tools pins change the same settings and agree."""

    def kept(self, mode, pinned, shown, labels=LABELS):
        return lc.visible_tab_labels(labels, mode, pinned, None, False, *lc.parse_shown(shown))

    def test_a_tick_makes_the_choice_custom_and_keeps_the_rest(self):
        for mode in lc.PRESETS:
            before = self.kept(mode, (), "")
            for key in ("Drafting", "Display", EXT):
                show = key not in before
                state = lc.set_tab_shown(LABELS, key, show, mode, (), "", False)
                self.assertEqual(state[0], "custom", (mode, key))
                after = self.kept(*state)
                expected = (before | {key} if show else before - {key}) | PRIMARY
                self.assertEqual(after, expected, (mode, key))

    def test_a_tick_that_changes_nothing_keeps_the_preset(self):
        self.assertEqual(lc.set_tab_shown(LABELS, "Display", True, "all", (), "", False), ("all", frozenset(), ""))
        self.assertEqual(lc.set_tab_shown(LABELS, "BIM", False, "compact", (), "", False),
                         ("compact", frozenset(), ""))
        for locked in ("Design", "Advanced", "No such tab"):
            self.assertEqual(lc.set_tab_shown(LABELS, locked, False, "all", (), "", False), ("all", frozenset(), ""))

    def test_unticking_a_pinned_tab_unpins_it(self):
        mode, pinned, shown = lc.set_tab_shown(LABELS, "BIM", False, "custom", {"BIM", "Drafting"}, "", False)
        self.assertEqual(pinned, {"Drafting"})
        self.assertNotIn("BIM", self.kept(mode, pinned, shown))
        self.assertIn("Drafting", self.kept(mode, pinned, shown))

    def test_a_remembered_choice_for_an_absent_tab_is_kept(self):
        # an add-on that is disabled now: its tab is not on the ribbon, its tick is still stored
        _mode, _pinned, shown = lc.set_tab_shown(TAB_ORDER, "BIM", True, "custom", (), "-" + EXT, False)
        self.assertIn(EXT, lc.parse_shown(shown)[1])

    def test_a_pin_shows_the_tab_in_every_preset(self):
        for mode in lc.PRESETS:
            state = lc.pin_tab(LABELS, "Drafting", True, mode, (), "", False)
            self.assertIn("Drafting", state[1], mode)
            self.assertIn("Drafting", self.kept(*state), mode)
        # as before in Compact and All: the pin alone, the preset stays
        self.assertEqual(lc.pin_tab(LABELS, "Drafting", True, "compact", (), "", False),
                         ("compact", frozenset({"Drafting"}), ""))
        self.assertEqual(lc.pin_tab(LABELS, "Drafting", True, "all", (), "", False)[0], "all")
        self.assertEqual(lc.pin_tab(LABELS, "Drafting", True, "custom", (), "", False),
                         ("custom", frozenset({"Drafting"}), ""))

    def test_an_unpin_hides_the_tab_in_every_preset(self):
        for mode in lc.PRESETS:
            for shown in ("", "Drafting"):
                state = lc.pin_tab(LABELS, "Drafting", False, mode, {"Drafting"}, shown, False)
                self.assertNotIn("Drafting", state[1], mode)
                self.assertNotIn("Drafting", self.kept(*state), (mode, shown))
        self.assertEqual(lc.pin_tab(LABELS, "Drafting", False, "compact", {"Drafting"}, "", False),
                         ("compact", frozenset(), ""))

    def test_page_rows_and_menu_agree(self):
        entries = [(label, label) for label in LABELS]
        choice = page.DEFAULT_CHOICE
        for key, show in (("Drafting", True), ("Display", False), (EXT, False), ("BIM", True), ("Drafting", False)):
            choice = page.tick(entries, choice, key, show)
            ticks = {row.key for row in page.rows(entries, choice) if row.ticked}
            self.assertEqual(ticks, self.kept(choice.preset, choice.pinned, choice.shown))
        mode, pinned, shown = lc.pin_tab(LABELS, "Drawing", True, choice.preset, choice.pinned, choice.shown, False)
        choice = page.TabChoice(mode, pinned, shown)
        self.assertTrue(next(row for row in page.rows(entries, choice) if row.key == "Drawing").ticked)


class PageRules(unittest.TestCase):
    ENTRIES = [(label, label) for label in LABELS]

    def row(self, key, choice=page.DEFAULT_CHOICE, mode="standard"):
        return next(row for row in page.rows(self.ENTRIES, choice, mode) if row.key == key)

    def test_default_rows(self):
        rows = page.rows(self.ENTRIES, page.DEFAULT_CHOICE)
        self.assertEqual([row.key for row in rows], list(LABELS))  # ribbon order, extension tab last
        self.assertEqual({row.key for row in rows if row.ticked}, D1_SHOWN | {EXT})
        self.assertEqual({row.key for row in rows if row.locked}, PRIMARY)
        self.assertEqual(page.DEFAULT_CHOICE, page.TabChoice("custom", frozenset(), "", False))

    def test_every_tab_has_one_short_line_and_a_tip(self):
        for label in TAB_ORDER:
            line, tip = page.tab_line(label)
            self.assertTrue(line and tip, label)
            self.assertLessEqual(len(line.split()), 6, label)   # D16: one visible line, the rest on hover
            self.assertNotIn(".", line, label)
            self.assertGreater(len(tip), len(line), label)
        self.assertEqual(page.tab_line(EXT), page.EXTENSION_LINE)
        self.assertIn("Add-ons", page.EXTENSION_LINE[1])
        self.assertEqual(page.tab_line("Unknown"), ("", ""))

    def test_simple_preset_locks_no_tab(self):  # D-B092-2: it shows its five tabs only
        rows = page.rows(self.ENTRIES, page.TabChoice("simple"))
        self.assertFalse({row.key for row in rows if row.locked})
        self.assertFalse(self.row("File", page.TabChoice("simple")).ticked)
        self.assertTrue(self.row("File", page.TabChoice("compact")).locked)

    def test_extension_tab_row(self):
        row = self.row(EXT)
        self.assertTrue(row.ticked)
        self.assertFalse(row.locked)
        self.assertFalse(row.groups)   # Groups… is the built-in customiser; built-in tabs only
        self.assertTrue(self.row("Display").groups)
        self.assertFalse(self.row(EXT, page.tick(self.ENTRIES, page.DEFAULT_CHOICE, EXT, False)).ticked)

    def test_advanced_row_is_its_own_setting(self):
        self.assertFalse(self.row("Advanced").ticked)
        self.assertFalse(self.row("Advanced").locked)
        choice = page.tick(self.ENTRIES, page.DEFAULT_CHOICE, "Advanced", True)
        self.assertEqual(choice, page.TabChoice(advanced=True))   # ShowAdvancedTab only, the preset stays
        self.assertTrue(self.row("Advanced", choice).ticked)
        for mode in ("advanced", "developer"):   # always shown there
            row = self.row("Advanced", page.DEFAULT_CHOICE, mode)
            self.assertTrue(row.ticked and row.locked, mode)

    def test_presets_on_the_page(self):
        self.assertEqual(set(page.PRESET_TEXT), set(lc.PRESETS))
        for preset in lc.PRESETS:
            choice = page.TabChoice(preset)
            ticks = {row.key for row in page.rows(self.ENTRIES, choice) if row.ticked}
            self.assertEqual(ticks, lc.visible_tab_labels(LABELS, preset, developer=False), preset)

    def test_optional_modules_note_is_the_h1_wording(self):
        for words in ("Drafting uses Draft", "Material uses the material library", "Mesh tools use Mesh",
                      "modules stay installed", "MCP keeps them"):
            self.assertIn(words, page.OPTIONAL_MODULES_NOTE)

    def test_load_and_save_use_the_shared_settings(self):
        layout, root = {}, {}
        self.assertEqual(page.load_choice(prefs(layout), prefs(root)), page.DEFAULT_CHOICE)
        choice = page.TabChoice("custom", frozenset({"BIM"}), "-Display,Drafting", True)
        page.save_choice(prefs(layout), prefs(root), choice)
        self.assertEqual(layout, {"Preset": "custom", "PinnedTabs": "BIM", "ShownTabs": "-Display,Drafting"})
        self.assertEqual(root, {"ShowAdvancedTab": True})
        self.assertEqual(page.load_choice(prefs(layout), prefs(root)), choice)
        self.assertEqual(page.load_choice(prefs({"Preset": "nonsense"}), prefs({})).preset, "custom")


class Migration(unittest.TestCase):
    """D5: a profile at layout version 3 moves to the new defaults once and keeps its pins."""

    def test_a_fresh_profile_starts_on_the_d1_set(self):
        values = {}
        self.assertEqual(lc.reference_layout_preset(prefs(values)), "custom")
        self.assertEqual(values, {"Preset": "custom", "ReferenceLayoutVersion": 4})
        self.assertEqual(custom(shown=values.get("ShownTabs", "")), D1_SHOWN)

    def test_a_version_3_profile_moves_once_and_keeps_its_pins(self):
        values = {"Preset": "all", "ReferenceLayoutVersion": 3, "PinnedTabs": "BIM,Display"}
        self.assertEqual(lc.reference_layout_preset(prefs(values)), "custom")
        self.assertEqual(values, {"Preset": "custom", "ReferenceLayoutVersion": 4, "PinnedTabs": "BIM,Display"})
        pinned = frozenset(values["PinnedTabs"].split(","))
        self.assertEqual(custom(pinned=pinned), D1_SHOWN | {"BIM"})   # the pinned BIM tab still shows
        values["Preset"] = "all"                                       # a choice made after the move stays
        self.assertEqual(lc.reference_layout_preset(prefs(values)), "all")
        self.assertEqual(values["ReferenceLayoutVersion"], 4)

    def test_an_unset_version_3_preset_moves_too(self):
        values = {"ReferenceLayoutVersion": 3}
        self.assertEqual(lc.reference_layout_preset(prefs(values)), "custom")

    def test_a_compact_or_simple_choice_is_kept(self):
        for chosen in ("compact", "simple"):
            values = {"Preset": chosen, "ReferenceLayoutVersion": 3, "PinnedTabs": "Drafting"}
            self.assertEqual(lc.reference_layout_preset(prefs(values)), chosen)
            self.assertEqual(values, {"Preset": chosen, "ReferenceLayoutVersion": 4, "PinnedTabs": "Drafting"})

    def test_the_gui_check_profile_keeps_its_full_ribbon(self):
        # The versioned profile of the GUI evidence runs is pinned to All at the new version, so the
        # existing checks see the ribbon they were written against.
        text = (MODULE / "Distribution" / "gui_profile" / "user.cfg").read_text(encoding="utf-8")
        self.assertIn('<FCText Name="Preset">all</FCText>', text)
        self.assertIn('<FCInt Name="ReferenceLayoutVersion" Value="4"/>', text)


class WiringAndRules(unittest.TestCase):
    def source(self, name):
        return (MODULE / "Gui" / name).read_text(encoding="utf-8")

    def test_the_menu_and_the_page_share_the_rules(self):
        menu = self.source("layout_context.py")
        self.assertIn("pin_tab(", menu[menu.index("def install_layout_menu("):])
        self.assertIn("preferences.SetString('ShownTabs', shown)", menu)
        self.assertIn("parse_shown(preferences.GetString('ShownTabs', ''))", menu)
        self.assertIn("showPreferencesByName('FoamCAD', 'RibbonTabsPage')", menu)
        self.assertIn("from .ribbon_tabs_page import install as install_tabs_page", menu)
        # the full Design page is the default look: only Compact and Simple swap it
        self.assertIn("compact_design.setCurrentIndex(1 if mode in ('compact', 'simple') else 0)", menu)
        text = self.source("ribbon_tabs_page.py")
        self.assertIn("lc.set_tab_shown(", text)
        self.assertIn('FoamGui.addPreferencePage(RibbonTabsPage, "FoamCAD")', text)
        self.assertIn("ribbon_customize.build_dialog(", text)
        self.assertEqual(page.RibbonTabsPage.__name__, "RibbonTabsPage")

    def test_h1_the_kernel_knows_nothing_of_tab_state(self):
        # Hiding is GUI only: nothing under foamcad/ reads the tab settings, so no facade
        # operation or MCP tool can depend on what the ribbon shows.
        words = ("ShownTabs", "PinnedTabs", "HiddenGroups", "ReferenceLayoutVersion", "ribbon_tabs_page",
                 "visible_tab_labels")
        for path in sorted((MODULE / "foamcad").rglob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            for word in words:
                self.assertNotIn(word, text, f"{path.relative_to(MODULE)} reads {word}")

    def test_h4_the_page_does_not_touch_dxf_import(self):
        for name in ("ribbon_tabs_page.py", "layout_context.py"):
            self.assertNotIn("dxf", self.source(name).lower(), name)

    def test_new_files_are_in_cmake(self):
        cmake = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        for name in ("Gui/ribbon_tabs_page.py", "Test/test_p34_r123_ribbon_tabs.py",
                     "Test/p34_r123_ribbon_tabs_gui_check.py"):
            self.assertIn(name, cmake)


@unittest.skipUnless((SRC / "Gui" / "resource.cpp").is_file(), "core sources are not in this copy")
class CoreSwitches(unittest.TestCase):
    def test_d3_available_workbenches_follows_the_operating_mode(self):
        text = (SRC / "Gui" / "resource.cpp").read_text(encoding="utf-8")
        self.assertIn("class WorkbenchesPageSwitch", text)
        self.assertIn('"User parameter:BaseApp/Preferences/Mod/FoamCAD"', text)
        self.assertIn('GetASCII("OperatingMode", "standard") != "standard"', text)
        self.assertIn('DlgPreferencesImp::removePage(page, "Workbenches")', text)
        self.assertIn('DlgPreferencesImp::addPage(page, "Workbenches")', text)
        self.assertIn("Reason for the core change", text)
        # the page class stays registered: Developer mode can still create it
        self.assertIn("new PrefPageProducer<DlgSettingsWorkbenchesImp>", text)
        self.assertLess(text.index("new PrefPageProducer<DlgSettingsWorkbenchesImp>"),
                        text.index("new WorkbenchesPageSwitch;"))

    def test_d4_default_workbench_is_foamcad_model(self):
        text = (SRC / "Main" / "MainGui.cpp").read_text(encoding="utf-8")
        self.assertIn('Config()["StartWorkbench"] = "FoamCADModel";', text)
        self.assertNotIn('Config()["StartWorkbench"] = "PartDesignWorkbench"', text)
        from foamcad.support.defaults import DEFAULTS

        seed = next(setting for setting in DEFAULTS if setting.name == "AutoloadModule")
        self.assertEqual((seed.value, seed.replaces), ("FoamCADModel", "PartDesignWorkbench"))
        init = (MODULE / "InitGui.py").read_text(encoding="utf-8")
        self.assertIn("class FoamCADModel(_FoamCADWorkbench):", init)
        self.assertIn('MenuText = "FoamCAD Model"', init)

    def test_add_on_wording_points_to_foamcads_page(self):
        note = (SRC / "Gui" / "PreferencePages" / "DlgSettingsWorkbenches.ui").read_text(encoding="utf-8")
        self.assertNotIn("addon manager", note.lower())
        self.assertIn("Preferences &gt; FoamCAD &gt; Add-ons", note)
        packs = (SRC / "Gui" / "Dialogs" / "DlgPreferencePackManagementImp.cpp").read_text(encoding="utf-8")
        self.assertIn("Preferences > FoamCAD > Add-ons", packs)


if __name__ == "__main__":
    unittest.main()
