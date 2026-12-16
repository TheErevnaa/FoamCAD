# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD's merged material library, Resources/materials (PLAN-034 R4a, D8 to D11).

The library is written by Distribution/materials_merge.py; this checks the shipped file, with no FoamFlow
on the machine. Runs without FoamCAD.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from foamcad.cad import material_names as old_table  # noqa: E402

_FOLDER = _MODULE / "Resources" / "materials"
_SIZE_LIMIT = 10 * 1024 * 1024  # D11: about 10 MB at most


class MaterialLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = json.loads((_FOLDER / "index.json").read_text(encoding="utf-8"))
        cls.materials = cls.library["materials"]
        cls.by_id = {m["id"]: m for m in cls.materials}

    def test_it_loads_and_names_its_origin(self):
        self.assertEqual(self.library["schema"], "foamcad-material-library/1")
        self.assertRegex(self.library["foamflow"]["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(self.library["state"]["T_K"], 293.15)
        self.assertEqual(self.library["state"]["p_Pa"], 101325.0)
        self.assertGreater(len(self.materials), 500)
        for m in self.materials:
            for key in ("id", "name", "aliases", "category", "origin", "licence", "density"):
                self.assertIn(key, m, m.get("id"))
            self.assertTrue(m["licence"], m["id"])

    def test_ids_are_unique_whatever_the_case(self):
        ids = [m["id"].lower() for m in self.materials]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_solid_has_a_density_with_a_source(self):
        solids = [m for m in self.materials if m["category"] == "solid"]
        self.assertGreater(len(solids), 300)
        for m in solids:
            density = m["density"]
            self.assertGreater(density["value"], 0, m["id"])
            self.assertIn(density["source"], ("foamflow", "stock", "handbook, uncited", "foamflow (class value)"), m["id"])
            self.assertTrue(density["citation"], m["id"])

    def test_a_fluid_value_is_at_the_stated_state(self):
        for m in self.materials:
            if m["category"] == "solid":
                continue
            self.assertEqual((m["density"]["T_K"], m["density"]["p_Pa"]), (293.15, 101325.0), m["id"])
            if m["fluid"] is None:
                self.assertIsNone(m["density"]["value"], m["id"])
                self.assertTrue(m["density"]["note"], m["id"])
        self.assertAlmostEqual(self.by_id["Air"]["density"]["value"], 1.2046, places=3)
        self.assertEqual(self.by_id["Air"]["fluid"]["phase"], "gas")
        self.assertAlmostEqual(self.by_id["Water"]["density"]["value"], 998.21, places=1)
        self.assertAlmostEqual(self.by_id["Water"]["fluid"]["mu"], 1.0016e-3, places=6)

    def test_foamflow_materials_keep_foamflow_ids(self):
        taken = [m for m in self.materials if m["origin"] == "foamflow"]
        for m in taken:
            if m["category"] == "solid":  # a FoamFlow solid's file is named by its id
                self.assertEqual(Path(m["foamflow_file"]).stem, m["id"])
            self.assertTrue(m["foamflow_file"].endswith(".json"), m["id"])
        for ident in ("aluminium_6061_t6", "stainless_steel_304", "stainless_steel_304l", "copper_ofhc_rrr100",
                      "metals_steel", "oak", "Water", "Air", "INCOMP_Acetone", "HumidAir"):
            self.assertEqual(self.by_id[ident]["origin"], "foamflow", ident)
        # every FoamFlow solid and fluid is in the library or listed as left out; gas species are not taken
        counts = dict(self.library["foamflow"]["counts_by_category"])
        counts.pop("species/gas")
        left = len(self.library["left_out"])
        self.assertEqual(len(taken) + left, sum(counts.values()))
        self.assertFalse({m["id"] for m in self.library["left_out"]} & set(self.by_id))

    def test_the_gaps_of_the_plan_are_filled(self):
        for ident, value in (("aluminium_6061_t6", 2700), ("stainless_steel_304", 8000), ("stainless_steel_304l", 8000),
                             ("copper_ofhc_rrr100", 8960), ("aluminum_7075_t6", 2810), ("ti_6al_4v_grade_5", 4430),
                             ("metals_iron_cast", 7500), ("abs", 1060), ("pla", 1240), ("carbon_fibre_laminate", 1600)):
            self.assertEqual(self.by_id[ident]["density"]["value"], value, ident)
        self.assertEqual(self.by_id["carbon_fibre_laminate"]["density"]["source"], "handbook, uncited")

    def test_aliases_cover_the_old_table(self):
        names = self.library["foamcad_names"]
        self.assertEqual(sorted(names), sorted(old_table.OLD_NAMES))
        self.assertEqual(len(names), 18)
        for name, ident in names.items():
            entry = self.by_id[ident]
            self.assertIn(name, [entry["name"]] + entry["aliases"], name)
            self.assertEqual(len(entry["colour_rgb"]), 3, name)

    def test_size_and_notice(self):
        files = [p for p in _FOLDER.rglob("*") if p.is_file()]
        self.assertEqual(sorted(p.name for p in files), ["NOTICE.txt", "index.json"])
        self.assertLess(sum(p.stat().st_size for p in files), _SIZE_LIMIT)
        notice = (_FOLDER / "NOTICE.txt").read_text(encoding="utf-8")
        for word in ("CoolProp", "MIT License", "Caleb Bell", "NIST", "LGPL"):
            self.assertIn(word, notice)

    def test_the_files_are_installed(self):
        cmake = (_MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        for name in ("Resources/materials/index.json", "Resources/materials/NOTICE.txt",
                     "Distribution/materials_merge.py", "Test/test_material_library.py"):
            self.assertIn(name, cmake)
        self.assertIn("install(FILES ${FoamCAD_Material_SRCS} DESTINATION Mod/FoamCAD/Resources/materials)", cmake)


if __name__ == "__main__":
    unittest.main()
