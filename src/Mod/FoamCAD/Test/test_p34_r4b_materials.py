# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 R4b (D8, D10): FoamCAD's own material library in use.

The reader (ids, search, user folder, id collisions), the D10 fluid values, the mapping of the 18 names of the
earlier table (once, with a report that names the changed densities), CAD.MATERIAL.SET / LIST / FLUID.SET,
the BOM and hand-off rows carrying the id, the Material ribbon tab, and FoamFlow's lookup by id. Plain CPython.

The FoamFlow check reads FoamFlow's released material index (read only) from
``N:/Erevnaa_AI/private/foamflow/vendor/<version>/resources`` or the folder ``FOAMCAD_FOAMFLOW_RESOURCES`` names;
it is skipped, with that reason, where neither is present.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from foamcad.cad import handlers  # noqa: E402
from foamcad.cad import material_library as ml  # noqa: E402
from foamcad.cad import material_names as mn  # noqa: E402
from foamcad.cad import material_ops as mo  # noqa: E402
from foamcad.cad import materials  # noqa: E402
from foamcad.cad import part_properties as pp  # noqa: E402

#: The densities that differ between the earlier table and the library (kg/m^3): old -> new.
CHANGED = {"Steel": (7850, 7800), "Copper": (8960, 8900), "Brass": (8500, 8400), "Cast Iron": (7200, 7500),
           "ABS": (1040, 1060), "Nylon PA6": (1140, 1150), "Oak": (750, 705), "Water": (1000, 998.207),
           "Air": (1.204, 1.20458)}


class Obj:
    """A stand-in document object: dynamic properties as FoamCAD's are listed and read."""

    def __init__(self, name, type_id="Part::Feature", **values):
        self.Name, self.Label, self.TypeId = name, name, type_id
        self.InList, self.OutList, self.PropertiesList = [], [], []
        for prop, value in values.items():
            self.PropertiesList.append(prop)
            setattr(self, prop, value)

    def addProperty(self, kind, name, group="", doc="", attr=0):  # noqa: N802 - FoamCAD API
        self.PropertiesList.append(name)
        setattr(self, name, "" if "String" in kind else 0.0 if "Float" in kind else {})
        return self

    def setPropertyStatus(self, name, status):  # noqa: N802 - FoamCAD API
        pass


class Doc:
    def __init__(self, *objects, name="Doc"):
        self.Name = self.Label = name
        self._objects = {o.Name: o for o in objects}

    @property
    def Objects(self):  # noqa: N802 - FoamCAD API
        return list(self._objects.values())

    def getObject(self, name):  # noqa: N802 - FoamCAD API
        return self._objects.get(name)

    def addObject(self, kind, name):  # noqa: N802 - FoamCAD API
        self._objects[name] = Obj(name, kind)
        return self._objects[name]


def ctx(doc, op, **params):
    return NS(command=NS(params=params, command_id=op), document=doc, artifacts=[], warnings=[], modified=[],
              created=[], dry_run=False)


def run(handler, doc, op, **params):
    """Run a handler on stand-ins; the facade's revision record and the solid volume are outside this test."""
    context = ctx(doc, op, **params)
    with mock.patch.object(handlers, "_record", lambda c, obj, created=True: c.modified.append(obj.Name)), \
            mock.patch.object(pp, "part_mass_kg", lambda part: None):
        handler(context)
    return context


class Reader(unittest.TestCase):
    def setUp(self):
        self.library = ml.Library()

    def test_loads_every_material_and_gets_by_id(self):
        self.assertEqual(len(self.library.entries), 720)
        steel = self.library.get("metals_steel")
        self.assertEqual((steel.name, steel.label, steel.kind, steel.density_kg_m3),
                         ("Metals, steel", "Steel", "solid", 7800.0))
        self.assertIs(self.library.get("METALS_STEEL"), steel)  # ids are unique whatever the case
        self.assertIsNone(self.library.get("unobtainium"))
        self.assertIsNone(self.library.get(""))

    def test_d10_fluid_values_at_20_c_and_1_atm(self):
        self.assertEqual(self.library.state["T_K"], 293.15)
        self.assertEqual(self.library.state["p_Pa"], 101325)
        air, water = self.library.get("Air"), self.library.get("Water")
        self.assertEqual(air.density_kg_m3, 1.20458)
        self.assertEqual(water.density_kg_m3, 998.207)
        self.assertEqual((air.kind, water.kind), ("fluid", "fluid"))
        self.assertEqual((air.fluid["phase"], water.fluid["phase"]), ("gas", "liquid"))
        self.assertAlmostEqual(water.fluid["mu"], 1.0016e-3, delta=1e-6)
        self.assertEqual(air.state, "20 °C, 1 atm")
        self.assertIn("at 20 °C, 1 atm", air.density_text())

    def test_every_value_shows_its_source(self):
        for ident in ("Water", "metals_steel", "aluminium_6061_t6", "oak"):
            entry = self.library.get(ident)
            lines = ml.detail_lines(entry)
            density = next(line for line in lines if line.startswith("Density:"))
            self.assertIn(entry.source_text(), density, ident)
            self.assertIn("Id: %s" % ident, lines)
        water = ml.detail_lines(self.library.get("Water"))
        for words in ("Dynamic viscosity", "Specific heat", "Thermal conductivity"):
            line = next(line for line in water if line.startswith(words))
            self.assertIn("CoolProp", line)
            self.assertIn("at 20 °C, 1 atm", line)
        self.assertIn("[metals_steel]", ml.row_text(self.library.get("metals_steel")))

    def test_search_ranks_the_earlier_name_first_and_filters_by_kind(self):
        found = self.library.search("steel")
        self.assertEqual(found[0].id, "metals_steel")
        self.assertGreater(len(found), 5)
        self.assertTrue(all(e.kind == "fluid" for e in self.library.search("", "fluid")))
        self.assertEqual(len(self.library.search("", "solid")) + len(self.library.search("", "fluid")), 720)
        self.assertEqual([e.id for e in self.library.search("water", "fluid")][0], "Water")
        self.assertEqual(self.library.search("no such material at all"), [])
        self.assertEqual(len(self.library.search("", limit=7)), 7)

    def test_resolve_takes_ids_earlier_names_and_unique_names_only(self):
        self.assertEqual(self.library.resolve("Steel").id, "metals_steel")
        self.assertEqual(self.library.resolve(" aluminium  6061 ").id, "aluminium_6061_t6")
        self.assertEqual(self.library.resolve("Metals, steel").id, "metals_steel")
        self.assertEqual(self.library.resolve("Water").id, "Water")
        self.assertIsNone(self.library.resolve("Unobtainium"))
        self.assertIsNone(self.library.resolve(""))

    def test_friendly_labels_leave_ids_and_names_alone(self):
        self.assertEqual(ml.friendly_label("Metals, steel"), "Steel")
        self.assertEqual(ml.friendly_label("Plastics, polyamide (nylon)"), "Polyamide (nylon)")
        self.assertEqual(ml.friendly_label("Glass, soda lime"), "Glass, soda lime")
        self.assertEqual(self.library.get("metals_steel").name, "Metals, steel")

    def test_the_old_module_reads_the_library(self):
        self.assertEqual(materials.names(), sorted(mn.OLD_NAMES, key=str.lower))
        self.assertEqual(materials.lookup("Steel").id, "metals_steel")
        self.assertEqual(materials.density_of("Cast Iron"), 7500.0)
        self.assertFalse(hasattr(materials, "_TABLE"))  # the table is retired


class UserFolder(unittest.TestCase):
    def test_user_materials_are_saved_in_the_user_folder_and_listed(self):
        with tempfile.TemporaryDirectory() as folder:
            record = ml.user_material_record("Shop Bronze", "solid", 8700, "supplier data sheet 12")
            path = ml.save_user_material(folder, record)
            self.assertEqual(path.parent, Path(folder))
            library = ml.Library(user_folder=folder)
            entry = library.get("user.shop_bronze")
            self.assertTrue(entry.user)
            self.assertEqual((entry.name, entry.density_kg_m3, entry.kind), ("Shop Bronze", 8700.0, "solid"))
            self.assertIn("supplier data sheet 12", entry.source_text())
            self.assertEqual(library.resolve("Shop Bronze").id, "user.shop_bronze")
            self.assertEqual(len(library.entries), 721)
            # an edit: the same name saved again replaces the file
            ml.save_user_material(folder, ml.user_material_record("Shop Bronze", "solid", 8800, "sheet 13"))
            self.assertEqual(ml.Library(user_folder=folder).get("user.shop_bronze").density_kg_m3, 8800.0)
            self.assertEqual(len(list(Path(folder).glob("*.json"))), 1)

    def test_a_user_fluid_keeps_its_values(self):
        with tempfile.TemporaryDirectory() as folder:
            ml.save_user_material(folder, ml.user_material_record(
                "Test Oil", "fluid", 870, "lab note", fluid={"mu": 0.05, "cp": 1900.0, "kappa": None}))
            entry = ml.Library(user_folder=folder).get("user.test_oil")
            self.assertEqual(entry.kind, "fluid")
            self.assertEqual((entry.fluid["rho"], entry.fluid["mu"], entry.fluid["cp"]), (870.0, 0.05, 1900.0))
            self.assertNotIn("kappa", entry.fluid)

    def test_a_user_id_never_replaces_a_shipped_material(self):
        with tempfile.TemporaryDirectory() as folder:
            # a hand-written file that takes a shipped id
            Path(folder, "steel.json").write_text(json.dumps(
                {"id": "metals_steel", "name": "My steel", "density": 1234.0}), encoding="utf-8")
            Path(folder, "broken.json").write_text("{not json", encoding="utf-8")
            library = ml.Library(user_folder=folder)
            self.assertEqual(library.get("metals_steel").density_kg_m3, 7800.0)  # the shipped one stands
            mine = library.get("user.metals_steel")
            self.assertEqual((mine.name, mine.density_kg_m3, mine.user), ("My steel", 1234.0, True))
            self.assertTrue(any("metals_steel" in note for note in library.notes), library.notes)
            self.assertTrue(any("broken.json" in note for note in library.notes), library.notes)

    def test_two_user_files_with_one_id_keep_the_first_and_say_so(self):
        with tempfile.TemporaryDirectory() as folder:
            for stem, density in (("a", 100.0), ("b", 200.0)):
                Path(folder, stem + ".json").write_text(json.dumps(
                    {"id": "user.twin", "name": "Twin " + stem, "density": density}), encoding="utf-8")
            library = ml.Library(user_folder=folder)
            self.assertEqual(library.get("user.twin").density_kg_m3, 100.0)
            self.assertTrue(any("b.json" in note for note in library.notes), library.notes)

    def test_the_kept_library_follows_the_user_folder(self):
        # BUG-4717: a material saved by one process is known to another that had read the library before
        with tempfile.TemporaryDirectory() as folder:
            first = ml.library(folder)
            self.assertIs(ml.library(folder), first)
            self.assertIsNone(first.get("user.late_alloy"))
            ml.save_user_material(folder, ml.user_material_record("Late Alloy", "solid", 4321, "note"))
            self.assertEqual(ml.library(folder).get("user.late_alloy").density_kg_m3, 4321.0)
            Path(folder, "late_alloy.json").unlink()
            self.assertIsNone(ml.library(folder).get("user.late_alloy"))
            ml._CACHE.pop(str(Path(folder)), None)

    def test_a_worker_takes_its_hosts_user_folder(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {ml.USER_FOLDER_ENV: folder}):
            self.assertEqual(ml.default_user_folder(), Path(folder))
        from Host.supervisor import WorkerSupervisor
        source = Path(WorkerSupervisor._environment.__code__.co_filename).read_text(encoding="utf-8")
        self.assertIn("environment[USER_FOLDER_ENV] = str(materials)", source)

    def test_the_operation_saves_a_user_material(self):
        # BUG-4719: User Material's route, CAD.MATERIAL.USER.SET
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {ml.USER_FOLDER_ENV: folder}):
            done = run(mo.set_user_material, Doc(), "CAD.MATERIAL.USER.SET", name="Shop Bronze", density=8700,
                       source="sheet 12")
            payload = done.artifacts[0].payload
            self.assertEqual((done.artifacts[0].kind, payload["id"], payload["replaced"], payload["saved"]),
                             ("user_material", "user.shop_bronze", False, True))
            self.assertEqual(Path(payload["path"]), Path(folder) / "shop_bronze.json")
            self.assertEqual(payload["record"]["density_kg_m3"], 8700.0)
            oil = run(mo.set_user_material, Doc(), "CAD.MATERIAL.USER.SET", name="Test Oil", kind="fluid",
                      density=870, viscosity=0.05)
            self.assertEqual(ml.library().get("user.test_oil").fluid["mu"], 0.05)
            self.assertFalse(oil.artifacts[0].payload["replaced"])
            again = run(mo.set_user_material, Doc(), "CAD.MATERIAL.USER.SET", name="Shop Bronze", density=8800)
            self.assertTrue(again.artifacts[0].payload["replaced"])
            self.assertEqual(ml.library().get("user.shop_bronze").density_kg_m3, 8800.0)
            context = ctx(Doc(), "CAD.MATERIAL.USER.SET", name="Dry", density=1.0)
            context.dry_run = True
            mo.set_user_material(context)
            self.assertEqual((context.artifacts[0].payload["saved"], context.artifacts[0].payload["path"]),
                             (False, ""))
            self.assertFalse(Path(folder, "dry.json").exists())
            for bad in (dict(name="", density=1.0), dict(name="X", density=0.0), dict(name="X"),
                        dict(name="X", density=1.0, kind="plasma")):
                with self.assertRaises(handlers.GeometryError, msg=bad):
                    run(mo.set_user_material, Doc(), "CAD.MATERIAL.USER.SET", **bad)
            ml._CACHE.pop(str(Path(folder)), None)
        from foamcad.facade import dispatch
        self.assertIn("CAD.MATERIAL.USER.SET", dispatch.READ_ONLY_OPERATIONS)

    def test_the_shipped_folder_is_never_written(self):
        record = ml.user_material_record("Nope", "solid", 1.0, "x")
        with self.assertRaises(ml.MaterialError):
            ml.save_user_material(ml.SHIPPED_FOLDER, record)
        with self.assertRaises(ml.MaterialError):
            ml.save_user_material(None, record)

    def test_values_that_cannot_be_kept_are_refused(self):
        for bad in (dict(name="", density=1.0), dict(name="X", density=0.0), dict(name="X", density=-5),
                    dict(name="X", density=True), dict(name="X", density=1.0, kind="plasma")):
            with self.assertRaises(ml.MaterialError, msg=bad):
                ml.user_material_record(bad["name"], bad.get("kind", "solid"), bad["density"], "s")


class OldNames(unittest.TestCase):
    def test_all_18_names_map_and_nine_densities_change(self):
        rows = mn.name_mapping(ml.Library())
        self.assertEqual(len(rows), 18)
        self.assertEqual([r["old_name"] for r in rows], [row[0] for row in mn.OLD_TABLE])
        changed = {r["old_name"]: (r["old_density"], r["density"]) for r in rows if r["changed"]}
        self.assertEqual(changed, {k: (float(a), float(b)) for k, (a, b) in CHANGED.items()})
        by = {r["old_name"]: r["id"] for r in rows}
        self.assertEqual((by["Steel"], by["Aluminium 6061"], by["Glass"], by["Air"]),
                         ("metals_steel", "aluminium_6061_t6", "glass_soda_lime", "Air"))

    def _doc(self):
        return Doc(
            Obj("Bracket", FoamCADMaterial="Steel", FoamCADDensity=7850.0),       # the table's density, stored
            Obj("Plate", FoamCADMaterial="aluminium 6061", FoamCADDensity=2700.0),  # same in both
            Obj("Shaft", FoamCADMaterial="Brass", FoamCADDensity=8470.0),         # typed by the user: kept
            Obj("Tank", FoamCADMaterial="Water"),                                 # no stored density
            Obj("Odd", FoamCADMaterial="Unobtainium", FoamCADDensity=1.0),        # not an earlier name
            Obj("Bare"), name="Old")

    def test_an_old_file_maps_once_and_keeps_a_typed_density(self):
        doc, library = self._doc(), ml.Library()
        rows = {r["object"]: r for r in mn.map_document(doc, library)}
        self.assertEqual(sorted(rows), ["Bracket", "Plate", "Shaft", "Tank"])
        get = doc.getObject
        self.assertEqual((get("Bracket").FoamCADMaterial, get("Bracket").FoamCADMaterialId,
                          get("Bracket").FoamCADDensity), ("Steel", "metals_steel", 7800.0))
        self.assertEqual(rows["Bracket"]["density_action"], "library")
        self.assertEqual((get("Plate").FoamCADMaterialId, get("Plate").FoamCADDensity, rows["Plate"]["density_action"]),
                         ("aluminium_6061_t6", 2700.0, "same"))
        self.assertEqual((get("Shaft").FoamCADMaterialId, get("Shaft").FoamCADDensity, rows["Shaft"]["density_action"]),
                         ("metals_brass", 8470.0, "kept"))
        self.assertEqual((get("Tank").FoamCADMaterialId, rows["Tank"]["density_action"]), ("Water", "library"))
        self.assertNotIn(mn.MATERIAL_ID_PROPERTY, get("Odd").PropertiesList)
        self.assertNotIn(mn.MATERIAL_ID_PROPERTY, get("Bare").PropertiesList)
        self.assertEqual(mn.map_document(doc, library), [])  # once: nothing left to map

    def test_the_report_names_every_part_and_the_changed_densities(self):
        doc = self._doc()
        lines = mn.report_lines("Old", mn.map_document(doc, ml.Library()))
        text = "\n".join(lines)
        self.assertIn("4 part(s)", lines[0])
        self.assertIn("2 changed density", lines[0])
        self.assertIn("mass changes", lines[0])
        self.assertIn("Bracket: material 'Steel' -> id metals_steel", text)
        self.assertIn("density 7850 -> 7800 kg/m³", text)
        self.assertIn("density 1000 -> 998.207 kg/m³ at 20 °C, 1 atm", text)
        self.assertIn("density 8470 kg/m³ kept", text)
        self.assertIn("density 2700 kg/m³ unchanged", text)
        self.assertEqual(mn.report_lines("Old", []), [])

    def test_opening_reports_to_the_user_never_silently(self):
        said = []
        observer = mn._Observer()
        with mock.patch.object(mn, "_warn", lambda text, summary="": said.append((summary, text))):
            observer.slotFinishRestoreDocument(self._doc())
            observer.slotFinishRestoreDocument(Doc(Obj("New"), name="Plain"))  # nothing to map: no report
        self.assertEqual(len(said), 1)
        self.assertIn("4 part(s)", said[0][0])
        self.assertIn("[FoamCAD]", said[0][1])
        self.assertIn("7850 -> 7800", said[0][1])
        self.assertEqual(len(mn.REPORTS["Old"]), 4)
        observer.slotDeletedDocument(NS(Name="Old"))
        self.assertNotIn("Old", mn.REPORTS)

    def test_an_opened_document_is_mapped_when_it_is_activated_after_the_read(self):
        # BUG-4715: Python observers never get slotFinishRestoreDocument; created, then activated once read
        said = []
        observer = mn._Observer()
        doc = self._doc()
        with mock.patch.object(mn, "_warn", lambda text, summary="": said.append(summary)):
            empty = Doc(name="Old")
            observer.slotCreatedDocument(empty)
            observer.slotActivateDocument(empty)  # activated when created, before its file is read
            doc.Restoring = True
            observer.slotActivateDocument(doc)  # still being read
            self.assertEqual(said, [])
            doc.Restoring = False
            for obj in doc.Objects:
                obj.State, obj.purgeTouched = [], mock.Mock()
            doc.getObject("Bracket").State = ["Touched"]
            observer.slotActivateDocument(doc)
            observer.slotActivateDocument(doc)  # once
            observer.slotRecomputedDocument(doc)
        self.assertEqual(len(said), 1)
        self.assertIn("4 part(s)", said[0])
        self.assertEqual(doc.getObject("Bracket").FoamCADMaterialId, "metals_steel")
        doc.getObject("Bracket").purgeTouched.assert_not_called()  # it was touched before the mapping
        self.assertEqual(sum(obj.purgeTouched.call_count for obj in doc.Objects), 3)
        mn.REPORTS.pop("Old", None)

    def test_a_document_that_was_not_created_here_is_not_mapped_on_activation(self):
        with mock.patch.object(mn, "_warn", lambda *a, **k: self.fail("reported")):
            mn._Observer().slotActivateDocument(self._doc())

    def test_a_replica_change_set_is_left_alone(self):
        doc = self._doc()
        doc.ApplyingChangeSet = True
        with mock.patch.object(mn, "_warn", lambda *a, **k: self.fail("reported")):
            mn._Observer().slotFinishRestoreDocument(doc)
        self.assertNotIn(mn.MATERIAL_ID_PROPERTY, doc.getObject("Bracket").PropertiesList)

    def test_a_link_is_not_mapped_through_its_part(self):
        link = Obj("Link", "App::Link")
        link.FoamCADMaterial = "Steel"  # readable through the link, but not its own property
        self.assertEqual(mn.map_document(Doc(link), ml.Library()), [])

    def test_the_mapping_document_lists_the_same_rows(self):
        plan = Path(os.environ.get("FOAMCAD_PLAN_DIR") or "N:/FoamCAD/Plan")
        doc = plan / "artifacts" / "ribbon-tabs-20261215" / "MATERIAL-NAME-MAPPING.md"
        if not doc.exists():
            self.skipTest("%s not found; set FOAMCAD_PLAN_DIR to the Plan folder" % doc)
        text = doc.read_text(encoding="utf-8")
        for row in mn.name_mapping(ml.Library()):
            self.assertIn("| %s | `%s` |" % (row["old_name"], row["id"]), text, row["old_name"])
            self.assertIn("%g" % row["density"], text)


class SetMaterial(unittest.TestCase):
    def test_a_library_id_stores_name_id_and_density(self):
        doc = Doc(Obj("Box"))
        done = run(mo.set_material, doc, "CAD.MATERIAL.SET", objects=["Box"], material="aluminium_6061_t6")
        box = doc.getObject("Box")
        self.assertEqual((box.FoamCADMaterial, box.FoamCADMaterialId, box.FoamCADDensity),
                         ("Aluminium 6061-T6", "aluminium_6061_t6", 2700.0))
        payload = done.artifacts[0].payload
        self.assertEqual((done.artifacts[0].kind, payload["id"], payload["density"]),
                         ("material", "aluminium_6061_t6", 2700.0))
        self.assertIn("2700 kg/m³", payload["density_text"])
        self.assertEqual(payload["parts"][0]["material_id"], "aluminium_6061_t6")
        self.assertEqual(done.modified, ["Box"])

    def test_an_earlier_name_is_still_accepted_and_kept_as_the_name(self):
        doc = Doc(Obj("Box"), Obj("Rod"))
        done = run(mo.set_material, doc, "CAD.MATERIAL.SET", objects=["Box", "Rod"], material="Cast Iron")
        for name in ("Box", "Rod"):
            obj = doc.getObject(name)
            self.assertEqual((obj.FoamCADMaterial, obj.FoamCADMaterialId, obj.FoamCADDensity),
                             ("Cast Iron", "metals_iron_cast", 7500.0))
        self.assertEqual(done.artifacts[0].payload["objects"], ["Box", "Rod"])

    def test_part_properties_and_mass_density_read_the_same_id(self):
        doc = Doc(Obj("Box"))
        run(mo.set_material, doc, "CAD.MATERIAL.SET", objects=["Box"], material="metals_copper")
        box = doc.getObject("Box")
        props = pp.part_properties(box)
        self.assertEqual((props["material"], props["material_id"], props["density_kg_m3"], props["library"]),
                         ("Copper", "metals_copper", 8900.0, True))
        from foamcad.cad.assembly_export import part_material
        self.assertEqual(part_material(box), {"material_id": "metals_copper", "density_kg_m3": 8900.0})

    def test_the_id_follows_a_name_written_by_another_route(self):
        box = Obj("Box", FoamCADMaterial="Steel", FoamCADMaterialId="metals_steel", FoamCADDensity=7800.0)
        self.assertEqual(pp.material_entry(box).id, "metals_steel")
        box.FoamCADMaterial = "Brass"  # CAD.PART.METADATA.SET or a configuration wrote the name
        self.assertEqual(pp.material_entry(box).id, "metals_brass")
        pp.stamp_material_id(box)
        self.assertEqual(box.FoamCADMaterialId, "metals_brass")
        box.FoamCADMaterial = "Unobtainium"
        self.assertIsNone(pp.material_entry(box))
        pp.stamp_material_id(box)
        self.assertEqual(box.FoamCADMaterialId, "")

    def test_a_fluid_can_be_a_parts_material_and_says_its_state(self):
        doc = Doc(Obj("Tank"))
        done = run(mo.set_material, doc, "CAD.MATERIAL.SET", objects=["Tank"], material="Water")
        self.assertEqual(doc.getObject("Tank").FoamCADDensity, 998.207)
        self.assertIn("at 20 °C, 1 atm", done.artifacts[0].payload["density_text"])

    def test_the_library_entry_wins_before_any_stock_card(self):
        self.assertEqual(mo.library_entry("Steel").id, "metals_steel")
        self.assertEqual(mo.library_entry("metals_steel").id, "metals_steel")
        self.assertIsNone(mo.library_entry("Steel-C15"))  # a stock card name: the card route
        self.assertIsNone(mo.library_entry("Metals, steel"))  # a library name: tried after the cards

    def test_no_objects_is_refused(self):
        with self.assertRaises(handlers.GeometryError):
            run(mo.set_material, Doc(Obj("Box")), "CAD.MATERIAL.SET", objects=[], material="Steel")

    def test_colour_needs_a_library_colour(self):
        entry = next(e for e in ml.library().entries if e.colour is None and e.kind == "solid")
        with self.assertRaises(handlers.GeometryError) as raised:
            run(mo.set_material, Doc(Obj("Box")), "CAD.MATERIAL.SET", objects=["Box"], material=entry.id,
                apply_appearance=True)
        self.assertIn("no colour", str(raised.exception))


class ListMaterials(unittest.TestCase):
    def test_search_kind_limit_and_count(self):
        done = run(mo.list_materials, Doc(), "CAD.MATERIAL.LIST", search="steel", kind="solid", limit=3)
        payload = done.artifacts[0].payload
        self.assertEqual(done.artifacts[0].kind, "materials")
        self.assertEqual(len(payload["materials"]), 3)
        self.assertGreater(payload["count"], 3)
        first = payload["materials"][0]
        self.assertEqual((first["id"], first["density_kg_m3"], first["kind"]), ("metals_steel", 7800.0, "solid"))
        self.assertTrue(first["citation"])
        self.assertEqual(payload["library"]["materials"], len(ml.library().entries))
        self.assertEqual(payload["library"]["state"]["T_K"], 293.15)
        self.assertEqual(done.modified, [])

    def test_one_material_by_id_carries_its_fluid_values(self):
        done = run(mo.list_materials, Doc(), "CAD.MATERIAL.LIST", id="Air")
        record = done.artifacts[0].payload["materials"][0]
        self.assertEqual((record["id"], record["density_kg_m3"], record["fluid"]["rho"]), ("Air", 1.20458, 1.20458))
        self.assertEqual(record["state"], "20 °C, 1 atm")

    def test_bad_requests_are_refused(self):
        for params in ({"kind": "plasma"}, {"limit": 0}, {"id": "unobtainium"}):
            with self.assertRaises(handlers.GeometryError, msg=params):
                run(mo.list_materials, Doc(), "CAD.MATERIAL.LIST", **params)

    def test_it_is_a_read_and_the_setters_are_not(self):
        from foamcad.facade import dispatch
        self.assertIn("CAD.MATERIAL.LIST", dispatch.READ_ONLY_OPERATIONS)
        self.assertNotIn("CAD.MATERIAL.SET", dispatch.READ_ONLY_OPERATIONS)
        self.assertNotIn("CAD.MATERIAL.FLUID.SET", dispatch.READ_ONLY_OPERATIONS)


class DomainFluid(unittest.TestCase):
    def test_set_by_id_or_name_stored_in_the_document(self):
        doc = Doc(Obj("Box"))
        self.assertEqual(mn.domain_fluid(doc), "")
        done = run(mo.set_domain_fluid, doc, "CAD.MATERIAL.FLUID.SET", fluid="air")
        self.assertEqual(mn.domain_fluid(doc), "Air")
        payload = done.artifacts[0].payload
        self.assertEqual((done.artifacts[0].kind, payload["fluid"], payload["previous"], payload["changed"]),
                         ("domain_fluid", "Air", "", True))
        self.assertEqual(payload["record"]["density_kg_m3"], 1.20458)
        store = doc.getObject(mn.STORE_OBJECT)
        self.assertEqual(getattr(store, mn.DOMAIN_FLUID_PROPERTY), "Air")
        again = run(mo.set_domain_fluid, doc, "CAD.MATERIAL.FLUID.SET", fluid="Water")
        self.assertEqual((mn.domain_fluid(doc), again.artifacts[0].payload["previous"]), ("Water", "Air"))
        listed = run(mo.list_materials, doc, "CAD.MATERIAL.LIST", id="Water")
        self.assertEqual(listed.artifacts[0].payload["domain_fluid"], "Water")

    def test_none_clears_it(self):
        doc = Doc()
        run(mo.set_domain_fluid, doc, "CAD.MATERIAL.FLUID.SET", fluid="Water")
        for word in ("none", ""):
            run(mo.set_domain_fluid, doc, "CAD.MATERIAL.FLUID.SET", fluid="Water")
            done = run(mo.set_domain_fluid, doc, "CAD.MATERIAL.FLUID.SET", fluid=word)
            self.assertEqual(mn.domain_fluid(doc), "")
            self.assertTrue(done.artifacts[0].payload["changed"])

    def test_a_solid_or_an_unknown_name_is_refused_and_nothing_is_stored(self):
        doc = Doc()
        for fluid, words in (("metals_steel", "is a solid"), ("unobtainium", "no library material")):
            with self.assertRaises(handlers.GeometryError) as raised:
                run(mo.set_domain_fluid, doc, "CAD.MATERIAL.FLUID.SET", fluid=fluid)
            self.assertIn(words, str(raised.exception))
        self.assertIsNone(doc.getObject(mn.STORE_OBJECT))


class Bookkeeping(unittest.TestCase):
    def test_every_list_that_hides_the_camera_store_hides_the_material_store(self):
        for path in ("foamcad/cad/browser.py", "foamcad/facade/dispatch.py", "foamcad/query/read_models.py"):
            text = (_MODULE / path).read_text(encoding="utf-8")
            self.assertIn("MATERIAL_STORE", text, path)
        self.assertIn('"%s"' % mn.STORE_OBJECT, (_MODULE / "Gui" / "commands_param.py").read_text(encoding="utf-8"))


class HandOff(unittest.TestCase):
    def test_a_region_row_carries_the_material_id(self):
        from foamcad.publish import foammesh_measure as fm
        steel = Obj("Body", FoamCADMaterial="Steel", FoamCADMaterialId="metals_steel", FoamCADDensity=7800.0)
        self.assertEqual(fm._material([Obj("Bare"), steel]),
                         {"material": "Steel", "materialId": "metals_steel", "density": 7800.0})
        self.assertEqual(fm._material([Obj("Bare")]), {"material": None, "materialId": None, "density": None})
        own = Obj("Own", FoamCADMaterial="Unobtainium", FoamCADDensity=5.0)
        self.assertEqual(fm._material([own]), {"material": "Unobtainium", "materialId": None, "density": 5.0})

    def test_the_setup_block_carries_the_domain_fluid_id(self):
        from foamcad.publish import foammesh_measure as fm
        doc = Doc()
        regions = NS(regions_for_revision=lambda rev: [])
        setup, _findings = fm.measure_setup(doc, regions, "rev")
        self.assertNotIn("domain", setup)
        run(mo.set_domain_fluid, doc, "CAD.MATERIAL.FLUID.SET", fluid="Air")
        setup, _findings = fm.measure_setup(doc, regions, "rev")
        self.assertEqual(setup["domain"], {"fluid": "Air"})
        self.assertEqual(fm.forbidden_keys(setup), [])  # ids only: no solver value is written
        self.assertEqual(fm.in_units(setup, 0.001)["domain"]["fluid"], "Air")

    def test_the_new_keys_are_not_solver_words(self):
        from foamcad.publish import foammesh_measure as fm
        self.assertEqual(fm.forbidden_keys({"regions": [{"materialId": "Air", "material": "Air", "density": 1.2}],
                                            "domain": {"fluid": "Air"}}), [])


class Bom(unittest.TestCase):
    def test_bom_rows_carry_the_id_and_density_behind_the_material_column(self):
        from foamcad.drawing import bom
        node = {"path": "Asm/Base", "leaf_part": True, "label": "Base", "type": "occurrence",
                "metadata": {"part_number": "P-1", "description": "", "material": "Steel"},
                "material": {"material_id": "metals_steel", "density_kg_m3": 7800.0},
                "source": {"document": "D", "object": "Base", "label": "Base"}}
        rows = bom.bom_rows({"nodes": [node, dict(node, path="Asm/Base2")]})
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["material"], rows[0]["material_id"], rows[0]["density_kg_m3"], rows[0]["quantity"]),
                         ("Steel", "metals_steel", 7800.0, 2))


class RibbonTab(unittest.TestCase):
    def setUp(self):
        from Gui import ribbon_spec
        self.spec = ribbon_spec
        self.tab = ribbon_spec.TAB_BY_LABEL["Material"]

    def test_the_tab_has_the_five_groups(self):
        self.assertEqual([g.label for g in self.tab.groups],
                         ["Library", "Assign", "Appearance", "Fluid", "User materials"])
        self.assertLess(self.spec.TAB_ORDER.index("Material"), self.spec.TAB_ORDER.index("Advanced"))

    def test_appearance_is_the_display_tabs_command_and_icon(self):
        display = next(b for g in self.spec.TAB_BY_LABEL["Display"].groups for b in g.buttons
                       if b.action == "FoamCAD_Appearance")
        mine = next(b for g in self.tab.groups for b in g.buttons if b.label == "Appearance")
        self.assertEqual((mine.action, mine.icon, mine.facade), (display.action, display.icon, display.facade))

    def test_each_tool_has_its_own_stock_material_icon(self):
        from Gui.icon_map import ICON_MAP
        buttons = [b for g in self.tab.groups for b in g.buttons if b.action != "FoamCAD_Appearance"]
        self.assertEqual({b.action for b in buttons}, {"FoamCAD_MaterialLibrary", "FoamCAD_MaterialAssign",
                                                       "FoamCAD_MaterialFluid", "FoamCAD_MaterialUser"})
        paths = [ICON_MAP[b.icon] for b in buttons]
        self.assertEqual(len(set(paths)), len(paths))
        for path in paths:
            self.assertTrue(path.startswith("src/Mod/Material/Gui/Resources/icons/"), path)
            self.assertTrue((_MODULE.parents[2] / path).exists(), path)
            self.assertEqual(list(ICON_MAP.values()).count(path), 1, path)  # no other tool has it

    def test_buttons_name_their_operations_and_purposes(self):
        from Gui import tool_guidance
        ops = {b.action: b.facade for g in self.tab.groups for b in g.buttons}
        self.assertEqual((ops["FoamCAD_MaterialLibrary"], ops["FoamCAD_MaterialAssign"], ops["FoamCAD_MaterialFluid"]),
                         ("CAD.MATERIAL.LIST", "CAD.MATERIAL.SET", "CAD.MATERIAL.FLUID.SET"))
        self.assertEqual(ops["FoamCAD_MaterialUser"], "CAD.MATERIAL.USER.SET")  # BUG-4719
        for action in ops:
            self.assertTrue(tool_guidance.purpose(action), action)

    def test_operations_are_declared_and_in_the_capability_matrix(self):
        from foamcad.facade import params
        matrix = (_MODULE / "Resources" / "capability-assurance-matrix.csv").read_text(encoding="utf-8")
        for op in ("CAD.MATERIAL.SET", "CAD.MATERIAL.LIST", "CAD.MATERIAL.FLUID.SET", "CAD.MATERIAL.USER.SET"):
            self.assertIn(op, params.DECLARED)
            self.assertIn("\n%s," % op, matrix)
            self.assertIn(op, mo.MATERIAL_HANDLERS)
        self.assertEqual(set(params.DECLARED["CAD.MATERIAL.SET"]), {"objects", "material", "apply_appearance"})


class FoamFlowLookup(unittest.TestCase):
    """FoamFlow finds a material by the id FoamCAD hands over (its own released index, read only)."""

    def _index(self):
        version = ml.Library().foamflow_version
        named = os.environ.get("FOAMCAD_FOAMFLOW_RESOURCES")
        folders = [Path(named)] if named else []
        folders.append(Path("N:/Erevnaa_AI/private/foamflow/vendor") / version / "resources")
        for folder in folders:
            index = folder / "material_library" / "index.json"
            if index.exists():
                return json.loads(index.read_text(encoding="utf-8"))
        self.skipTest("FoamFlow %s resources not found (%s); set FOAMCAD_FOAMFLOW_RESOURCES"
                      % (version, ", ".join(str(f) for f in folders)))

    def test_every_foamflow_material_is_found_by_its_id(self):
        theirs = {m["id"]: m for m in self._index()["materials"]}
        raw = json.loads(ml.SHIPPED_INDEX.read_text(encoding="utf-8"))["materials"]
        ours = [m for m in raw if m["origin"] == "foamflow"]
        self.assertGreater(len(ours), 600)
        for m in ours:
            self.assertIn(m["id"], theirs, m["id"])
            self.assertEqual(theirs[m["id"]]["category"], m["category"], m["id"])
            self.assertEqual(theirs[m["id"]]["file"], m["foamflow_file"], m["id"])

    def test_the_handed_over_ids_are_foamflows(self):
        theirs = {m["id"]: m for m in self._index()["materials"]}
        doc = Doc(Obj("Body"))
        run(mo.set_domain_fluid, doc, "CAD.MATERIAL.FLUID.SET", fluid="air")
        run(mo.set_material, doc, "CAD.MATERIAL.SET", objects=["Body"], material="Steel")
        from foamcad.publish import foammesh_measure as fm
        fluid = fm.measure_setup(doc, NS(regions_for_revision=lambda rev: []), "rev")[0]["domain"]["fluid"]
        solid = fm._material([doc.getObject("Body")])["materialId"]
        self.assertEqual((fluid, solid), ("Air", "metals_steel"))
        self.assertEqual(theirs[fluid]["category"], "fluid/pseudo-pure")
        self.assertEqual(theirs[solid]["category"], "solid")
        self.assertIn("gas", theirs[fluid]["phases"])


if __name__ == "__main__":
    unittest.main()
