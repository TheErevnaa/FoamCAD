# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-7 (C2): the BIM tab, the IFC export panel's new controls, import and auto-classify rules.

Plain CPython: no FoamCAD, Qt or IFC file. The kernel round trip (import then re-export) is
Test/q21_ifc_check.py; the live Qt run is Test/c2_bim_gui_check.py.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Test.test_gui_publish import _STUBS  # noqa: E402  BUG-2453: its FoamApp / FoamGui stand-ins, while this runs

setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

from Gui import icon_map, ribbon_spec  # noqa: E402
from foamcad.facade.params import DECLARED  # noqa: E402
from foamcad.publish import ifc_classify as C  # noqa: E402

REPO = MODULE.parents[2]
BIM_SOURCE = REPO / "src" / "Mod" / "BIM"


def bim_tab():
    return ribbon_spec.TAB_BY_LABEL["BIM"]


def bim_buttons():
    out = []

    def walk(buttons):
        for b in buttons:
            out.append(b)
            walk(b.menu)

    for group in bim_tab().groups:
        walk(group.buttons)
    return out


class TestClassifyRules(unittest.TestCase):
    def test_wall_slab_column_beam_footing(self):
        self.assertEqual(C.classify_dimensions(4000, 200, 2700)[0], "IfcWall")
        self.assertEqual(C.classify_dimensions(200, 4000, 2700)[0], "IfcWall")
        self.assertEqual(C.classify_dimensions(18000, 6000, 300)[0], "IfcSlab")
        self.assertEqual(C.classify_dimensions(300, 300, 2700)[0], "IfcColumn")
        self.assertEqual(C.classify_dimensions(6000, 300, 500)[0], "IfcBeam")
        self.assertEqual(C.classify_dimensions(2000, 2000, 600)[0], "IfcFooting")

    def test_nothing_is_guessed(self):
        # a cube, a 1 x 1.5 m drum, a long thin rod lying flat on the ground
        for dims in ((1000, 1000, 1000), (1000, 1000, 1500), (0, 0, 0)):
            with self.subTest(dims=dims):
                self.assertEqual(C.classify_dimensions(*dims)[0], "IfcBuildingElementProxy")

    def test_every_class_is_in_the_export_subset(self):
        from foamcad.publish.ifc_writer import CLASSES, PROXY  # noqa: PLC0415

        for _word, ifc_class in C.LABEL_WORDS:
            self.assertIn(ifc_class, CLASSES)
        self.assertIn(PROXY, CLASSES)

    def test_label_words(self):
        self.assertEqual(C.classify_label("Wall 3"), "IfcWall")
        self.assertEqual(C.classify_label("ground-slab_2"), "IfcSlab")
        self.assertEqual(C.classify_label("Column C4"), "IfcColumn")
        self.assertEqual(C.classify_label("Roof deck"), "IfcRoof")
        self.assertIsNone(C.classify_label("Part 7"))
        self.assertIsNone(C.classify_label("Body"))

    def test_plan_extents_follow_a_turned_wall(self):
        """BUG-1002: a 4000 x 200 wall turned 30 deg has a ~3564 x 2173 axis box (no class); along its
        own edge direction it measures 4000 x 200 again."""
        import math  # noqa: PLC0415

        a = math.radians(30)
        corners = [(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a))
                   for x, y in ((0, 0), (4000, 0), (4000, 200), (0, 200))]
        axis = C.plan_extents(corners)
        self.assertEqual(C.classify_dimensions(axis[0], axis[1], 2700)[0], "IfcBuildingElementProxy")
        dx, dy, angle = C.plan_extents(corners, [a, a + math.pi / 2, a + math.pi])
        self.assertAlmostEqual(dx, 4000, 6)
        self.assertAlmostEqual(dy, 200, 6)
        self.assertAlmostEqual(angle, 30, 6)
        self.assertEqual(C.classify_dimensions(dx, dy, 2700)[0], "IfcWall")

    def test_plan_extents_are_the_per_point_python_extents_bit_for_bit(self):
        """BUG-2626: the numpy projections give exactly what the per-point Python loop gave (same floats, same types)."""
        import math  # noqa: PLC0415
        import random  # noqa: PLC0415

        def per_point(points, angles=()):   # plan_extents before BUG-2626
            best = None
            for angle in sorted({0.0, *(round(a % (math.pi / 2.0), 12) for a in angles)}):
                c, s = math.cos(angle), math.sin(angle)
                us = [x * c + y * s for x, y in points]
                vs = [-x * s + y * c for x, y in points]
                dx, dy = max(us) - min(us), max(vs) - min(vs)
                if best is None or dx * dy < best[0] * best[1] - 1e-6:
                    best = (dx, dy, math.degrees(angle))
            return best if best is not None else (0.0, 0.0, 0.0)

        rng = random.Random(2626)
        for _ in range(200):
            off = rng.choice((0.0, 1e3, 5e8))
            points = [(off + rng.uniform(-1e4, 1e4), rng.uniform(-1e3, 1e3)) for _ in range(rng.choice((1, 3, 60)))]
            angles = [rng.uniform(-7, 7) for _ in range(rng.choice((0, 1, 30)))]
            got, want = C.plan_extents(points, angles), per_point(points, angles)
            self.assertEqual(got, want)
            self.assertEqual([type(v) for v in got], [float] * 3)

    def test_label_beats_geometry_and_stored_beats_label(self):
        dims = (4000, 200, 2700)  # wall proportions
        self.assertEqual(C.suggest("Column", dims)["class"], "IfcColumn")
        self.assertEqual(C.suggest("Column", dims)["source"], "label")
        self.assertEqual(C.suggest("Part", dims)["source"], "geometry")
        kept = C.suggest("Column", dims, stored="IfcBeam")
        self.assertEqual((kept["class"], kept["source"]), ("IfcBeam", "stored"))
        self.assertEqual(C.suggest("Part", (1000, 1000, 1000))["source"], "none")


class TestPanelHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from Gui import commands_bim, commands_publish_ifc  # noqa: PLC0415

        cls.ifc = commands_publish_ifc
        cls.bim = commands_bim

    base = {"schema": "IFC4", "units": "mm", "storey_mode": "single", "offset_mode": "site_placement",
            "deviation_mm": 0.5, "persist": True, "overwrite": True, "storey_height": 3000.0}
    rows = [{"name": "Wall1", "include": True, "ifc_class": "(no class: proxy)", "storey": "",
             "default_class": "(no class: proxy)", "default_storey": ""}]

    def test_ifc_import_asks_for_the_file_once(self):  # PLAN-021 A5-36, PLAN-024 W3-H (BUG-2873)
        from pathlib import Path  # noqa: PLC0415

        source = Path(self.bim.__file__).read_text(encoding="utf-8")
        activated = source[source.index("class ImportIfc"):source.index("class IfcClassify")]
        self.assertIn("show_import_panel()", activated)   # the panel, whose path field is the one file dialog
        self.assertNotIn("file_dialog", activated)
        panel = source[source.index("def show_import_panel"):source.index("def show_classify_panel")]
        self.assertIn('OptionField("path", "IFC file", "path"', panel)
        self.assertIn('filters="IFC (*.ifc)"', panel)
        self.assertIn('SetBool("GroupByStorey"', panel)     # the panel's choice is remembered
        self.assertIn("group_by_storey()", panel)
        self.assertNotIn("def import_now", source)          # the file-dialog-only import path is gone

    def test_ifc_export_storeys_come_from_the_model_levels(self):  # PLAN-021 A5-37
        levels = [("First", 3000.0), ("Ground", 0.0)]
        names = self.ifc.storey_choices(["Roof", "Ground"], {"Cellar": -2500.0}, levels)
        self.assertEqual(names, ["Ground", "First", "Cellar", "Roof"])
        rows = self.ifc.elevation_rows(names, {"Cellar": -2500.0, "First": 3200.0}, levels)
        self.assertEqual(rows, [("Ground", "0"), ("First", "3200"), ("Cellar", "-2500"), ("Roof", "")])
        text = self.ifc.elevations_text(rows + [("", ""), ("Attic", " ")])
        self.assertEqual(self.ifc.parse_storey_elevations(text),
                         {"Ground": 0.0, "First": 3200.0, "Cellar": -2500.0})   # blank rows are computed
        from pathlib import Path  # noqa: PLC0415

        source = Path(self.ifc.__file__).read_text(encoding="utf-8")
        self.assertNotIn('OptionField("storey_elevations"', source)
        self.assertIn("FoamCADIfcStoreyElevations", source)

    def test_elevation_text_round_trips(self):
        parsed = self.ifc.parse_storey_elevations("Ground=0; First=3000\nRoof = 6 m, Cellar=-2500 mm")
        self.assertEqual(parsed, {"Ground": 0.0, "First": 3000.0, "Roof": 6000.0, "Cellar": -2500.0})
        self.assertEqual(self.ifc.parse_storey_elevations(self.ifc.format_storey_elevations(parsed)), parsed)
        self.assertEqual(self.ifc.parse_storey_elevations(""), {})

    def test_bad_elevation_text_says_how_to_write_it(self):
        for text in ("Ground", "=3000", "Ground=high", "Ground=0; First"):
            with self.subTest(text=text), self.assertRaises(ValueError) as caught:
                self.ifc.parse_storey_elevations(text)
            self.assertIn("Name=millimetres", str(caught.exception))

    def test_untouched_panel_adds_no_new_keys(self):
        params = self.ifc.export_params(dict(self.base, project_name="", site_name=" ", building_name="",
                                             crs_name="", custom_site_offset=False, site_offset_x=7.0,
                                             storey_elevations=""), "C:/out/a", self.rows)
        for key in ("project_name", "site_name", "building_name", "crs_name", "site_offset", "storey_elevations"):
            self.assertNotIn(key, params)
        self.assertTrue(params["path"].endswith("a.ifc"))

    def test_all_six_option_gaps_reach_the_operation(self):
        values = dict(self.base, project_name="Hall", site_name="Plot 4", building_name="Block A", crs_name="EPSG:27700",
                      custom_site_offset=True, site_offset_x=500000000.0, site_offset_y=499000000.0,
                      site_offset_z=0.0, storey_elevations="Ground=0; First=3000")
        params = self.ifc.export_params(values, "C:/out/a.ifc", self.rows)
        self.assertEqual((params["project_name"], params["site_name"], params["building_name"], params["crs_name"]),
                         ("Hall", "Plot 4", "Block A", "EPSG:27700"))
        from foamcad.facade import Quantity  # noqa: PLC0415

        self.assertEqual(params["site_offset"], [Quantity(v, "mm") for v in (500000000.0, 499000000.0, 0.0)])
        self.assertEqual(params["storey_elevations"], {"Ground": Quantity(0.0, "mm"), "First": Quantity(3000.0, "mm")})
        declared = DECLARED["PUB.IFC_EXPORT"]
        self.assertTrue({"project_name", "site_name", "building_name", "crs_name", "site_offset",
                         "storey_elevations"} <= set(declared))

    def test_stored_names_and_elevations_prefill(self):
        class Doc:
            IfcSpatialIds = ('{"names": {"project": "P", "site": "S", "building": "B"}, '
                             '"elevations": {"First": 3000, "Ground": 0.0}, "project": "x"}')

        names, elevations = self.ifc.stored_spatial(Doc())
        self.assertEqual(names, {"project": "P", "site": "S", "building": "B"})
        self.assertEqual(self.ifc.format_storey_elevations(elevations), "Ground=0; First=3000")
        self.assertEqual(self.ifc.stored_spatial(object()), ({}, {}))

    def test_a_cleared_class_and_storey_are_sent(self):
        """BUG-4760: over what the object stores; a row left as it was adds nothing."""
        row = {"name": "A", "include": True, "ifc_class": self.ifc.PROXY_CHOICE, "storey": " ",
               "default_class": "IfcWall", "default_storey": "Level 1"}
        same = dict(row, name="B", ifc_class="IfcWall", storey="Level 1")
        params = self.ifc.export_params(dict(self.base), "C:/out/a.ifc", [row, same])
        self.assertEqual(params["assignments"], {"A": {"class": "IfcBuildingElementProxy", "storey": ""}})

    def test_the_class_list_has_every_class_the_export_writes(self):
        from foamcad.publish.ifc_writer import CLASSES  # noqa: PLC0415

        self.assertEqual(set(self.ifc.CLASS_CHOICES), set(CLASSES) | {self.ifc.PROXY_CHOICE})

    def test_suggested_classes_only_fill_proxy_rows(self):
        rows = [{"name": "A", "ifc_class": "(no class: proxy)"}, {"name": "B", "ifc_class": "IfcSlab"},
                {"name": "C", "ifc_class": "(no class: proxy)"}]
        report = {"objects": [{"object": "A", "class": "IfcWall"}, {"object": "B", "class": "IfcWall"},
                              {"object": "C", "class": "IfcBuildingElementProxy"}]}
        self.assertEqual(self.ifc.suggested_classes(report, rows), {"A": "IfcWall"})
        self.assertEqual(self.ifc.suggested_classes(None, rows), {})

    def test_import_params(self):
        p = self.bim.import_params({"group_by_storey": False}, "C:/m/x.IFC")
        self.assertEqual(p, {"path": "C:/m/x.IFC", "group_by_storey": False})
        for bad in ("", "C:/m/x.step"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.bim.import_params({}, bad)

    def test_classify_params(self):
        self.assertEqual(self.bim.classify_params({"overwrite": True, "selected_only": True}, ["Wall1"]),
                         {"apply": True, "overwrite": True, "objects": ["Wall1"]})
        self.assertNotIn("objects", self.bim.classify_params({"selected_only": True}, []))
        self.assertNotIn("objects", self.bim.classify_params({"selected_only": False}, ["Wall1"]))

    def test_summaries(self):
        text = self.bim.import_summary({"counts": {"imported": 9, "skipped": 1, "storeys": 2, "outside_subset": 3}})
        self.assertIn("9 elements imported", text)
        self.assertIn("1 skipped", text)
        self.assertIn("3 outside", text)
        report = {"counts": {"IfcWall": 5, "IfcBuildingElementProxy": 1}, "changed": 5,
                  "objects": [{"source": "geometry"}] * 5 + [{"source": "stored"}]}
        text = self.bim.classify_summary(report)
        self.assertIn("6 objects classified", text)
        self.assertIn("5 stored", text)
        self.assertIn("1 kept", text)


class TestBimTab(unittest.TestCase):
    def test_tab_is_present_and_has_the_planned_groups(self):
        self.assertIn("BIM", ribbon_spec.TAB_ORDER)
        groups = [g.label for g in bim_tab().groups]
        self.assertEqual(groups, ["Building", "Grids", "Elements", "Spaces", "IFC"])

    def test_one_button_per_element_and_it_is_the_facade_one(self):
        """PLAN-021 A5-32 / BUG-1001: no stock twin beside a facade element button."""
        actions = [b.action for b in bim_buttons()]
        for twin in ("Arch_Level", "BIM_Project", "Arch_Site", "Arch_Building", "Arch_Grid", "Arch_Wall",
                     "Arch_Structure", "BIM_Column", "BIM_Beam", "BIM_Slab", "Arch_Roof", "Arch_Stairs",
                     "Arch_Window", "BIM_Door", "Arch_Space", "Arch_SectionPlane"):
            self.assertNotIn(twin, actions)
        labels = [b.label for b in bim_buttons()]
        self.assertEqual(len(labels), len(set(labels)), "each element has one button")

    def test_plan_row_dr7_tools_are_all_there(self):
        actions = {b.action for b in bim_buttons()}
        for needed in ("FoamCAD_BimLevel", "Arch_Axis", "FoamCAD_BimGrid", "FoamCAD_BimWall", "FoamCAD_BimColumn",
                       "FoamCAD_BimBeam", "FoamCAD_BimSlab", "FoamCAD_BimRoof", "FoamCAD_BimStairs",
                       "FoamCAD_BimWindow", "FoamCAD_BimDoor", "FoamCAD_BimSpace", "FoamCAD_BimSectionPlane",
                       "FoamCAD_BimSite", "FoamCAD_BimBuilding", "FoamCAD_BimProject",
                       "FoamCAD_ImportIfc", "FoamCAD_PublishIfc", "FoamCAD_IfcClassify"):
            self.assertIn(needed, actions)

    def test_every_button_is_routed(self):
        from Gui import commands_bim, commands_bim_ops, commands_publish_ifc  # noqa: PLC0415

        ours = {**commands_bim.COMMANDS, **commands_publish_ifc.COMMANDS, **commands_bim_ops.COMMANDS}
        for b in bim_buttons():
            with self.subTest(action=b.action):
                if b.action.startswith(("Arch_", "BIM_")):
                    self.assertEqual(b.status, "native")
                    self.assertEqual(b.facade, "")
                else:
                    self.assertIn(b.action, ours)
                    self.assertTrue(b.facade, "a FoamCAD button names its facade operation")
                    self.assertIn(b.facade, DECLARED)
                    self.assertEqual(ours[b.action].operation_id, b.facade)

    def test_stock_commands_exist_in_the_bim_workbench_source(self):
        if not BIM_SOURCE.is_dir():
            self.skipTest("no BIM workbench source tree")
        text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in BIM_SOURCE.rglob("*.py"))
        for b in bim_buttons():
            if b.action.startswith(("Arch_", "BIM_")):
                with self.subTest(action=b.action):
                    self.assertRegex(text, r"""["']%s["']""" % re.escape(b.action))

    def test_icons_are_stock_bim_files(self):
        for b in bim_buttons():
            with self.subTest(action=b.action):
                self.assertIn(b.icon, icon_map.ICON_MAP)
                path = icon_map.ICON_MAP[b.icon]
                if b.action.startswith(("Arch_", "BIM_")):
                    self.assertTrue(path.startswith("src/Mod/BIM/Resources/icons/"), path)
                if (REPO / "src" / "Gui" / "Icons").is_dir():
                    self.assertTrue((REPO / path).is_file(), path)

    def test_no_new_artwork_was_added(self):
        for icon in ("ifcimport", "ifcclassify"):
            self.assertTrue(icon_map.ICON_MAP[icon].startswith("src/Mod/BIM/Resources/icons/"))

    def test_adapter_lists_the_tabs_stock_commands(self):
        from Gui import bim_adapter  # noqa: PLC0415

        names = bim_adapter.tab_commands()
        self.assertEqual(sorted(names), sorted({b.action for b in bim_buttons()
                                                if b.action.startswith(bim_adapter.STOCK_PREFIXES)}))
        self.assertGreaterEqual(len(names), 6)  # A5-32: only tools without a facade operation stay stock

    def test_adopted_arch_elements_get_their_view_provider(self):  # BUG-2874
        import types

        from Gui import bim_adapter  # noqa: PLC0415

        module = types.ModuleType("ArchFake")

        class _Site:  # the stock naming: proxy _<Name>, view provider _ViewProvider<Name> in the same module
            pass

        class _ViewProviderSite:
            def __init__(self, vobj):
                vobj.Proxy = self  # over Proxy 0 this does not call attach (BUG-2350)

            def attach(self, vobj):
                self.Object = vobj

        class BuildingPart:
            pass

        class ViewProviderBuildingPart(_ViewProviderSite):
            pass

        for cls in (_Site, _ViewProviderSite, BuildingPart, ViewProviderBuildingPart):
            cls.__module__ = "ArchFake"
            setattr(module, cls.__name__, cls)
        sys.modules["ArchFake"] = module
        self.addCleanup(sys.modules.pop, "ArchFake", None)

        def obj(name, proxy):
            return types.SimpleNamespace(Name=name, Proxy=proxy, ViewObject=types.SimpleNamespace(Proxy=0))

        site, part, other = obj("Site", _Site()), obj("Level", BuildingPart()), obj("Box", object())
        self.assertIs(bim_adapter.arch_view_provider(site), _ViewProviderSite)
        self.assertIs(bim_adapter.arch_view_provider(part), ViewProviderBuildingPart)
        self.assertIsNone(bim_adapter.arch_view_provider(other))  # not an Arch element: left alone
        objects = {o.Name: o for o in (site, part, other)}
        doc = types.SimpleNamespace(getObject=objects.get)
        ref = lambda name: types.SimpleNamespace(identifier=name, kind="object")  # noqa: E731
        result = types.SimpleNamespace(created=(ref("Site"), ref("Box")), modified=(ref("Level"),))
        facade = types.SimpleNamespace(_document=doc)
        self.assertEqual(bim_adapter.attach_arch_views(facade, None, result), ["Site", "Level"])
        self.assertIsInstance(site.ViewObject.Proxy, _ViewProviderSite)
        self.assertIs(site.ViewObject.Proxy.Object, site.ViewObject)  # attached, as Arch's providers need
        self.assertEqual(other.ViewObject.Proxy, 0)
        self.assertEqual(bim_adapter.attach_arch_views(facade, None, result), [])  # once

        class _Wall:
            pass

        class _ViewProviderWall(_ViewProviderSite):
            pass

        for cls in (_Wall, _ViewProviderWall):
            cls.__module__ = "ArchFake"
            setattr(module, cls.__name__, cls)
        wall = obj("Wall", _Wall())  # its provider reads ViewObject.DiffuseColor, which this view object lacks
        self.assertIsNone(bim_adapter.arch_view_provider(wall))
        wall.ViewObject.DiffuseColor = []
        self.assertIs(bim_adapter.arch_view_provider(wall), _ViewProviderWall)

    def test_bim_adapter_installs_at_start_up(self):  # BUG-2876 / BUG-2874
        source = (MODULE / "Gui" / "commands_bim.py").read_text(encoding="utf-8")
        self.assertIn("bim_adapter.install()", source)  # commands_bim is imported when FoamCAD registers commands
        adapter = (MODULE / "Gui" / "bim_adapter.py").read_text(encoding="utf-8")
        self.assertIn("POST_APPLY.append(attach_arch_views)", adapter)
        self.assertIn("when_usable(ensure_bim_commands)", adapter)  # BUG-4908: once the window can be used

    def test_new_operations_are_declared_and_registered(self):
        from foamcad.publish.handlers import HANDLERS  # noqa: PLC0415

        for op in ("PUB.IFC_IMPORT", "PUB.IFC_CLASSIFY"):
            self.assertIn(op, DECLARED)
            self.assertIn(op, HANDLERS)

    def test_new_sources_are_in_cmake(self):
        text = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        for name in ("foamcad/publish/ifc_import.py", "foamcad/publish/ifc_classify.py", "Gui/commands_bim.py",
                     "Gui/bim_adapter.py", "Test/test_bim_tab.py", "Test/c2_bim_gui_check.py"):
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()
