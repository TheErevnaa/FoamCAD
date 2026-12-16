# SPDX-License-Identifier: LGPL-2.1-or-later
"""Build FoamCAD's own material library (PLAN-034 R4a, decisions D8 to D11).

    python -I Distribution/materials_merge.py --foamflow <FoamFlow release>/resources
           [--stock <stock Materials folder>] [--out Resources/materials] [--report-dir <evidence folder>]

Merges three sources into ``Resources/materials/index.json`` and ``NOTICE.txt``:

* FoamFlow's released material library (``material_library/``, schema ``foamflow-material/1``): solids, and
  every fluid evaluated at D10's state, 20 degC (293.15 K) and 1 atm. Gas species are not taken.
* the stock material cards (``src/Mod/Material/Resources/Materials``, folders Standard and Fluid);
* FoamCAD's table ``foamcad/cad/materials.py``.

D9, per material, in this order: (1) FoamFlow's cited value; (2) the stock card of the same material, with
its source; (3) FoamCAD's handbook value, marked "handbook, uncited". A FoamFlow solid that still has no
density takes (4) FoamFlow's cited value of its class entry, marked as a class value. A solid with no density
after that is left out and listed. A material taken from FoamFlow keeps FoamFlow's id.

The library has no run-time link to FoamFlow: run this again by hand when a later FoamFlow release is to be
merged in. With ``--report-dir`` it also writes RESOLUTION-TABLE.md and FOAMFLOW-FINDINGS.md.
Needs numpy and PyYAML (both in the pixi environment); the shipped library needs neither.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
import yaml

_MODULE = Path(__file__).resolve().parents[1]
T_STATE = 293.15
P_STATE = 101325.0
SCHEMA = "foamcad-material-library/1"
FLUID_CATEGORIES = ("fluid/pure", "fluid/pseudo-pure", "fluid/mixture", "fluid/incompressible",
                    "fluid/solution", "fluid/humid-air")
HANDBOOK = "handbook, uncited"

# FoamCAD's 18 names (materials.py) -> library id. FoamFlow ids where FoamFlow has the material.
FOAMCAD_TO_ID = {
    "Steel": "metals_steel",
    "Stainless Steel 304": "stainless_steel_304",
    "Aluminium 6061": "aluminium_6061_t6",
    "Aluminium 7075": "aluminum_7075_t6",
    "Titanium Ti-6Al-4V": "ti_6al_4v_grade_5",
    "Copper": "metals_copper",
    "Brass": "metals_brass",
    "Cast Iron": "metals_iron_cast",
    "ABS": "abs",
    "Nylon PA6": "plastics_polyamide_nylon",
    "Polycarbonate": "plastics_polycarbonates",
    "PLA": "pla",
    "Carbon Fibre Laminate": "carbon_fibre_laminate",
    "Glass": "glass_soda_lime",
    "Oak": "oak",
    "Concrete": "concrete_high_density",
    "Water": "Water",
    "Air": "Air",
}
# Stock card name -> the FoamFlow material it is the same material as (the card merges into that entry).
STOCK_TO_ID = {
    "Aluminum 6061-T6": "aluminium_6061_t6",
    "Aluminum Generic": "metals_aluminium_alloys",
    "Copper Generic": "metals_copper",
    "Steel-Generic": "metals_steel",
    "Glass": "glass_soda_lime",
    "Graphite": "carbon_graphite",
    "Invar Generic": "invar_fe36ni",
    "Concrete": "concrete_high_density",
    "Polyamide 6": "plastics_polyamide_nylon",
    "PC-Molded": "plastics_polycarbonates",
    "PMMA-Generic": "plastics_polymethylmethacrylate_pmma",
    "Polypropylene": "plastics_polypropylene",
    "PTFE": "plastics_polytetrafluoroethylene_ptfe",
    "PVC": "plastics_polyvinylchloride_pvc",
    "Air": "Air",
    "Argon": "Argon",
    "Carbon Dioxide": "CarbonDioxide",
    "Nitrogen": "Nitrogen",
    "Water": "Water",
}
# FoamFlow grades with no density that are the stock card's material (OFHC is pure copper).
STOCK_SHARED = {f"copper_ofhc_rrr{n}": "Copper Generic" for n in (50, 100, 150, 300, 500)}
# FoamFlow grades with no density and no stock card that take FoamCAD's value of the sister grade.
HANDBOOK_SHARED = {"stainless_steel_304l": "Stainless Steel 304"}
# Step 4: FoamFlow grade with no density -> FoamFlow's class entry.
CLASS_OF = {
    "stainless_steel_304": "metals_stainless_steel",   # not reached: FoamCAD has 304 (step 3); shown in the table
    "stainless_steel_304l": "metals_stainless_steel",  # as 304
    "stainless_steel_310": "metals_stainless_steel",
    "stainless_steel_316": "metals_stainless_steel",
    "nickel_steel_2_25ni": "metals_steel",
    "nickel_steel_3_25ni": "metals_steel",
    "nickel_steel_5_0ni": "metals_steel",
    "nickel_steel_9_0ni": "metals_steel",
    "aluminium_3003_f": "metals_aluminium_alloys",
    "aluminium_5083_o": "metals_aluminium_alloys",
    "nylon_polyamide": "plastics_polyamide_nylon",
    "teflon_ptfe": "plastics_polytetrafluoroethylene_ptfe",
}
# FoamFlow classic (materials.yaml) key -> FoamFlow new-library id, for the findings report only.
CLASSIC_TO_ID = {
    "air": "Air", "argon": "Argon", "benzene": "Benzene", "carbonDioxide": "CarbonDioxide",
    "carbonMonoxide": "CarbonMonoxide", "ethanol": "Ethanol", "hydrogen": "Hydrogen",
    "methane": "Methane", "methanol": "Methanol", "nitrogen": "Nitrogen", "oxygen": "Oxygen", "water": "Water",
    "aluminum": "metals_aluminium_alloys", "concrete": "concrete_high_density", "copper": "metals_copper",
    "steel": "metals_steel", "carbon": "carbon_graphite", "ash": "ash",
}
STOCK_SUBCATEGORY = {"Aggregate": "building", "Carbon": "other", "Glass": "glass", "Metal": "metal",
                     "Thermoplast": "polymer", "Wood": "wood"}
# Remarks carried into the resolution table.
REMARKS = {
    "stainless_steel_304": "FoamFlow's entry (NIST cryogenic) has no density and no stock card is named 304. "
                           "FoamCAD's own value for the grade goes before FoamFlow's class value. Also seen: stock "
                           "card X5CrNi18-10 (EN 1.4301) 7800, the rounded value all stock steel cards share.",
    "stainless_steel_304l": "As 304: the low-carbon variant, same density.",
    "metals_iron_cast": "FoamFlow has cast iron as 'Metals, iron, cast' (the first comparison's search for "
                        "'cast iron' missed it). The stock EN-GJL/GJS/GJM cards stay as their own grades at 7200.",
    "metals_aluminium_alloys": "The class entry for aluminium. Aluminium 6061-T6 and 7075-T6 are their own "
                               "entries at 2700 and 2810.",
    "Nitrogen": "The stock card's 1.2506 is the 0 degC value although the card says 20 degC.",
}


def sig(value, digits=6):
    return None if value is None else float(f"{float(value):.{digits}g}")


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


# ------------------------------------------------------------------ sources


def foamcad_table():
    """FoamCAD's earlier table as {name: (density, (r, g, b) 0-255)} (PLAN-034 R4b: kept in
    ``foamcad/cad/material_names.py`` since the library replaced it; the module is pure)."""
    import sys
    if str(_MODULE) not in sys.path:
        sys.path.insert(0, str(_MODULE))
    from foamcad.cad.material_names import OLD_TABLE
    return {name: (density, list(rgb)) for name, density, rgb, _note in OLD_TABLE}


def _find(node, key):
    if isinstance(node, dict):
        if isinstance(node.get(key), str):
            return node[key]
        for value in node.values():
            found = _find(value, key)
            if found is not None:
                return found
    return None


def stock_cards(folder: Path):
    """{card name: card} for the Standard and Fluid cards that state a density in kg/m^3."""
    cards = {}
    for sub in ("Standard", "Fluid"):
        for path in sorted((folder / sub).rglob("*.FCMat")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            general = data.get("General") or {}
            text = _find(data.get("Models") or {}, "Density")
            if not text:
                continue
            match = re.fullmatch(r"\s*([0-9.,eE+-]+)\s*kg/m\^3\s*", text)
            if not match:
                raise ValueError(f"{path}: density {text!r} is not in kg/m^3")
            density = float(match.group(1).replace(",", "."))
            if density <= 0 or path.name == "Default.FCMat":
                continue  # the "None" fluid card; the placeholder card "with density of 1"
            rel = path.relative_to(folder).as_posix()
            source = general.get("SourceURL") or general.get("ReferenceSource") or ""
            source = source.strip("'\" ")
            author = general.get("Author")
            cite = f"stock material card {rel}" + (f", author {author}" if author else "")
            cite += f"; source {source}" if source else "; the card names no source"
            name = general["Name"]
            if name in cards:
                raise ValueError(f"two stock cards are named {name!r}")
            cards[name] = {"name": name, "density": density, "file": rel, "citation": cite,
                           "licence": general.get("License") or "not stated on the card (the stock material module's licence applies)",
                           "folder": rel.split("/")[1] if sub == "Standard" else "Fluid"}
    return cards


def _interp(z, prefix, temperature):
    """rho, mu, cp, kappa at ``temperature`` on one tabulated isobar phase, or None outside it."""
    grid = z[prefix + "/T"]
    if not (grid[0] <= temperature <= grid[-1]):
        return None
    out = {}
    for field in ("rho", "mu", "cp", "kappa"):
        key = f"{prefix}/{field}"
        value = float(np.interp(temperature, grid, z[key])) if key in z.files else float("nan")
        out[field] = None if np.isnan(value) else sig(value)
    return out


def fluid_at(lib: Path, entry, temperature=T_STATE):
    """(fluid properties at ``temperature`` and 1 atm, method) from FoamFlow's tables, or (None, reason)."""
    category = entry["category"]
    if category in ("fluid/pure", "fluid/pseudo-pure", "fluid/mixture"):
        if not entry.get("models_file"):
            return None, "FoamFlow ships no 1 atm table for this fluid"
        z = np.load(lib / entry["models_file"])
        for phase in ("liquid", "gas"):
            prefix = f"isobar/101325/{phase}"
            if prefix + "/T" in z.files:
                found = _interp(z, prefix, temperature)
                if found and found["rho"] is not None:
                    return {"phase": phase, **found}, "linear interpolation in T of FoamFlow's 1 atm isobar table"
        return None, "no single-phase value in FoamFlow's 1 atm table at this temperature"
    z = np.load(lib / entry["grid_file"])
    grid = z["T"]
    if not (grid[0] <= temperature <= grid[-1]):
        return None, f"outside the fluid's range ({grid[0]:g} to {grid[-1]:g} K)"

    how = "linear interpolation in T of FoamFlow's property table"
    if category == "fluid/humid-air":  # p, T, R -> the 1 atm slab, by relative humidity
        index = int(np.argmin(np.abs(z["p"] - P_STATE)))
        if abs(z["p"][index] - P_STATE) > 1.0:
            return None, "no 1 atm slab in the humid air table"
        tables = {f: z[k][index].T for f, k in (("rho", "rho"), ("mu", "mu"), ("cp", "cp_ha"), ("kappa", "kappa"))}
        axis, label = z["R"], "relative_humidity"
    else:
        tables = {f: z[f] for f in ("rho", "mu", "cp", "kappa")}
        axis, label = (z["x"], "x") if category == "fluid/solution" else ([None], None)
    # every table has T as its last axis; a table with one axis is a single row
    values = {f: np.atleast_1d(np.apply_along_axis(lambda y: np.interp(temperature, grid, y), -1, t))
              for f, t in tables.items()}
    rows = []
    for i, x in enumerate(axis):
        item = {} if label is None else {label: sig(x)}
        for f in ("rho", "mu", "cp", "kappa"):
            item[f] = None if np.isnan(values[f][i]) else sig(values[f][i])
        if item["rho"] is not None:
            rows.append(item)
    if not rows:
        return None, "no density at this temperature"
    if label is None:
        return {"phase": "liquid", **rows[0]}, how
    fluid = {"phase": "liquid" if category == "fluid/solution" else "gas", "by_" + label: rows}
    if category == "fluid/solution":
        fluid["fraction_basis"] = (entry.get("fraction") or {}).get("basis")
    else:
        fluid["cp_basis"] = "per kg of dry air"
    return fluid, how


# ------------------------------------------------------------------ merge


def merge(foamflow: Path, stock_folder: Path, version: str):
    lib = foamflow / "material_library"
    index = json.loads((lib / "index.json").read_text(encoding="utf-8"))
    foamcad = foamcad_table()
    stock = stock_cards(stock_folder)
    classic = yaml.safe_load((foamflow / "materials.yaml").read_text(encoding="utf-8"))
    by_id = {m["id"]: m for m in index["materials"]}
    name_of_id = {v: k for k, v in FOAMCAD_TO_ID.items()}
    card_of_id = {v: k for k, v in STOCK_TO_ID.items()}
    for key in list(STOCK_TO_ID.values()) + list(CLASS_OF) + list(CLASS_OF.values()) + list(STOCK_SHARED) \
            + list(HANDBOOK_SHARED) + list(CLASSIC_TO_ID.values()):
        if key not in by_id:
            raise KeyError(f"FoamFlow {version} has no material {key!r}; the maps in this script need updating")

    materials, left_out, compare = [], [], {}
    ff_density = {}  # FoamFlow's own solid densities, for the class step

    def ff_citation(doc, entry):
        refs, src = doc.get("references") or {}, doc.get("source") or {}
        if entry["category"] == "solid":
            if refs.get("handbook"):
                return f"{refs['handbook']}, through ht {src.get('version', '')} (C. Bell)".replace("  ", " ")
            return f"NIST Cryogenic Material Properties, {src.get('url', '')}"
        eos = refs.get("eos") or refs.get("data")
        return f"CoolProp {src.get('version', '')}" + (f", {eos}" if eos else "")

    solids = [m for m in index["materials"] if m["category"] == "solid"]
    docs = {m["id"]: json.loads((lib / m["file"]).read_text(encoding="utf-8")) for m in solids}
    for m in solids:
        ff_density[m["id"]] = (docs[m["id"]].get("constants") or {}).get("rho")

    def base(entry, doc):
        if Path(entry["file"]).stem != entry["id"] and entry["category"] == "solid":
            raise ValueError(f"FoamFlow id {entry['id']} does not match its file {entry['file']}")
        return {"id": entry["id"], "name": entry["name"], "aliases": list(entry.get("aliases") or []),
                "category": entry["category"], "subcategory": entry.get("subcategory"), "origin": "foamflow",
                "foamflow_file": entry["file"], "licence": (entry.get("flags") or {}).get("licence")}

    def add_names(item):
        seen = compare.setdefault(item["id"], {})
        card = card_of_id.get(item["id"])
        if card:
            item["aliases"].append(card)
            seen["stock"] = (card, stock[card]["density"])
        name = name_of_id.get(item["id"])
        if name:
            item["aliases"].append(name)
            item["colour_rgb"] = foamcad[name][1]
            seen["foamcad"] = (name, foamcad[name][0])
        item["aliases"] = [a for a in dict.fromkeys(item["aliases"]) if a != item["name"]]

    for m in solids:
        item, doc = base(m, docs[m["id"]]), docs[m["id"]]
        add_names(item)
        seen = compare[item["id"]]
        value, card, name = ff_density[m["id"]], card_of_id.get(m["id"]), name_of_id.get(m["id"])
        card = card or STOCK_SHARED.get(m["id"])
        name = name or HANDBOOK_SHARED.get(m["id"])
        if m["id"] in STOCK_SHARED:
            seen["stock"] = (card, stock[card]["density"])
        if m["id"] in HANDBOOK_SHARED:
            seen["foamcad"] = (name, foamcad[name][0])
        parent = CLASS_OF.get(m["id"])
        if parent:
            seen["class"] = (by_id[parent]["name"], ff_density[parent])
        if value is not None:
            seen["foamflow"] = value
            note = "; ".join(doc.get("notes") or []) or None
            density = {"value": sig(value), "source": "foamflow", "citation": ff_citation(doc, m), "note": note}
        elif card:
            density = {"value": sig(stock[card]["density"]), "source": "stock", "citation": stock[card]["citation"],
                       "licence": stock[card]["licence"],
                       "note": "FoamFlow's entry has no density" + ("" if m["id"] in card_of_id else f"; value of the stock card {card}")}
        elif name:
            density = {"value": sig(foamcad[name][0]), "source": HANDBOOK,
                       "citation": "FoamCAD's earlier material table, usual handbook value",
                       "note": "FoamFlow's entry has no density and there is no stock card"
                               + ("" if m["id"] in name_of_id else f"; value of {name}")}
        elif parent and ff_density[parent] is not None:
            density = {"value": sig(ff_density[parent]), "source": "foamflow (class value)",
                       "citation": ff_citation(docs[parent], by_id[parent]),
                       "note": f"FoamFlow's entry has no density; class value of '{by_id[parent]['name']}' "
                               f"({parent}), not grade-specific"}
        else:
            left_out.append({"id": m["id"], "name": m["name"], "reason": "no density in any source"})
            compare.pop(m["id"])
            continue
        item["density"] = density
        materials.append(item)

    for m in index["materials"]:
        if m["category"] not in FLUID_CATEGORIES:
            continue
        doc = json.loads((lib / m["file"]).read_text(encoding="utf-8"))
        item = base(m, doc)
        add_names(item)
        fluid, how = fluid_at(lib, m)
        item["fluid"] = fluid
        value = None if fluid is None else fluid.get("rho")
        item["density"] = {"value": value, "T_K": T_STATE, "p_Pa": P_STATE, "source": "foamflow",
                           "citation": ff_citation(doc, m), "note": how}
        if fluid is not None and value is None:
            item["density"]["note"] = how + "; depends on " + next(k[3:] for k in fluid if k.startswith("by_")).replace("_", " ")
        if value is not None:
            compare[item["id"]]["foamflow"] = value
        materials.append(item)

    taken = {m["id"].lower() for m in materials} | {m["id"].lower() for m in left_out}
    for card in stock.values():
        if card["name"] in STOCK_TO_ID or card["folder"] == "Fluid":
            continue
        ident = slug(card["name"])
        if ident.lower() in taken:
            raise ValueError(f"stock card {card['name']!r} collides with id {ident}")
        taken.add(ident)
        item = {"id": ident, "name": card["name"], "aliases": [], "category": "solid",
                "subcategory": STOCK_SUBCATEGORY[card["folder"]], "origin": "stock", "licence": card["licence"],
                "density": {"value": sig(card["density"]), "source": "stock", "citation": card["citation"], "note": None}}
        compare[ident] = {"stock": (card["name"], card["density"])}
        add_names(item)
        materials.append(item)

    ids = {m["id"] for m in materials}
    for name, ident in FOAMCAD_TO_ID.items():
        if ident in ids:
            continue
        if ident in {m["id"] for m in left_out}:
            raise ValueError(f"{name}: {ident} has no density")
        item = {"id": ident, "name": name, "aliases": [], "category": "solid", "subcategory": "composite",
                "origin": "foamcad", "licence": "LGPL-2.1-or-later", "colour_rgb": foamcad[name][1],
                "density": {"value": sig(foamcad[name][0]), "source": HANDBOOK,
                            "citation": "FoamCAD's earlier material table, usual handbook value",
                            "note": "neither FoamFlow nor the stock cards have this material"}}
        compare[ident] = {"foamcad": (name, foamcad[name][0])}
        materials.append(item)

    for key, ident in CLASSIC_TO_ID.items():
        phase = classic[key].get("phase")
        compare.setdefault(ident, {})["classic"] = (key, (classic[key].get(phase) or {}).get("density"))

    materials.sort(key=lambda m: (m["category"], m["id"].lower()))
    if len({m["id"].lower() for m in materials}) != len(materials):
        raise ValueError("ids are not unique")
    counts = {}
    for m in materials:
        counts[m["category"]] = counts.get(m["category"], 0) + 1
    sources = {}
    for m in materials:
        if m["category"] == "solid":
            sources[m["density"]["source"]] = sources.get(m["density"]["source"], 0) + 1
    library = {
        "schema": SCHEMA,
        "state": {"T_K": T_STATE, "p_Pa": P_STATE, "label": "20 °C, 1 atm"},
        "units": {"density": "kg/m^3", "rho": "kg/m^3", "mu": "Pa s", "cp": "J/(kg K)", "kappa": "W/(m K)"},
        "rule": "PLAN-034 D9: FoamFlow's cited value, then the stock card with its source, then FoamCAD's "
                "handbook value (marked 'handbook, uncited'); a FoamFlow grade without a density then takes "
                "FoamFlow's class value. A solid's density is the source's room-temperature design value; "
                "a fluid's values are at the state above.",
        "foamflow": {"version": version, "library_schema": "foamflow-material/1",
                     "counts_by_category": index["counts_by_category"],
                     "not_taken": "species/gas (NASA Glenn gas species: no use as a part or domain material)"},
        "notice": "NOTICE.txt",
        "counts": counts,
        "solid_density_sources": sources,
        "foamcad_names": FOAMCAD_TO_ID,
        "left_out": left_out,
        "materials": materials,
    }
    return library, compare, {"stock": stock, "classic": classic, "by_id": by_id, "lib": lib, "foamcad": foamcad}


# ------------------------------------------------------------------ notice and reports


def notice_text(library, ctx, foamflow: Path):
    lic = foamflow / "material_library" / "licences"
    used = {}
    for m in library["materials"]:
        d = m["density"]
        if d["source"] == "stock":
            key = d.get("licence") or m["licence"]
            used[key] = used.get(key, 0) + 1
    lines = [
        "FoamCAD material library: sources and licences",
        "==============================================",
        "",
        f"index.json is derived data, written by Distribution/materials_merge.py from FoamFlow {library['foamflow']['version']}'s",
        "material library, the stock material cards and FoamCAD's earlier material table (PLAN-034, D8 to D11).",
        "Each material in index.json names its source, citation and licence. Nothing here is needed from those",
        "sources at run time. The values are starting points for mass and hand-off, not certified material data.",
        "",
        "1. FoamFlow material library (Erevnaa), schema foamflow-material/1",
        "   Derived data generated by FoamFlow's tools from the sources in 2 to 4. FoamFlow's ATTRIBUTION.md states",
        "   GPL-3.0; its owner grants this data to FoamCAD under FoamCAD's LGPL (2026-12-15). FoamFlow's ids are",
        "   kept. Its ATTRIBUTION.md asks that the notices below stay with the data.",
        "",
        "2. CoolProp 8.0.0 (MIT): every fluid (pure, pseudo-pure, mixture, incompressible, solution, humid air).",
        "   Bell, I. H., Wronski, J., Quoilin, S., Lemort, V. (2014). Pure and Pseudo-pure Fluid Thermophysical",
        "   Property Evaluation and the Open-Source Thermophysical Property Library CoolProp. Industrial &",
        "   Engineering Chemistry Research, 53(6), 2498-2508. doi:10.1021/ie4033999",
        "",
        (lic / "coolprop_LICENSE.txt").read_text(encoding="utf-8").strip(),
        "",
        "3. ht 1.2.0, Caleb Bell (MIT), https://github.com/CalebBell/ht: solids with design values from the",
        "   ASHRAE Handbook Fundamentals 2013, DIN EN 12524:2000 and the VDI Heat Atlas, 2nd ed. 2010.",
        "",
        (lic / "ht_LICENSE.txt").read_text(encoding="utf-8").strip(),
        "",
        "4. NIST Cryogenic Material Properties (US Government work, 17 USC 105; the NIST disclaimer applies,",
        "   https://www.nist.gov/disclaimer): the cryogenic alloy and polymer entries,",
        "   https://trc.nist.gov/cryogenics/materials/materialproperties.htm. NIST gives no warranty for the data",
        "   and does not endorse any product. These entries carry no density at NIST; the density FoamCAD shows",
        "   for them comes from the source named on the entry.",
        "",
        "5. Stock material cards (src/Mod/Material/Resources/Materials, folder Standard), each under the licence",
        "   stated on the card and named on the material's entry with the card's author:",
    ]
    lines += [f"   - {key}: {used[key]} materials" for key in sorted(used)]
    lines += [
        "",
        "6. FoamCAD's earlier material table (LGPL-2.1-or-later): usual handbook values, marked",
        "   'handbook, uncited' on the entry.",
        "",
    ]
    return "\n".join(lines)


def _fmt(value):
    return "–" if value is None else f"{value:g}"


def resolution_table(library, compare, version):
    by_id = {m["id"]: m for m in library["materials"]}
    rows = []
    for ident, seen in compare.items():
        if ident not in by_id:
            continue
        values = [v for v in (seen.get("foamflow"), (seen.get("stock") or (0, None))[1],
                              (seen.get("foamcad") or (0, None))[1], (seen.get("class") or (0, None))[1]) if v is not None]
        kept = by_id[ident]["density"]["value"]
        if len(values) < 2 or kept is None:
            continue
        spread = (max(values) - min(values)) / kept
        if spread > 0.01:
            rows.append((spread, ident, seen, kept))
    rows.sort(key=lambda r: (-r[0], r[1]))
    out = [
        "# Material library: resolution table (PLAN-034 R4a, D9)",
        "",
        f"Written by `src/Mod/FoamCAD/Distribution/materials_merge.py` from FoamFlow {version}, the stock cards and",
        "FoamCAD's `materials.py`. Density in kg/m³; fluids at 20 °C (293.15 K), 1 atm.",
        "",
        "Rule (D9), per material: (1) FoamFlow's new library, cited value; (2) the stock card of the same material;",
        "(3) FoamCAD's handbook value, marked \"handbook, uncited\"; and, for a FoamFlow grade that still has no",
        "density, (4) FoamFlow's value of its class entry, marked as a class value.",
        "",
        f"## 1. Materials where the sources disagree by more than 1 % ({len(rows)})",
        "",
        "Spread = (highest − lowest) / value kept, over FoamFlow new, stock and FoamCAD. FoamFlow classic is shown for",
        "information; it is not a D9 source (see FOAMFLOW-FINDINGS.md).",
        "",
        "| Material (id) | FoamFlow new | Stock card | FoamCAD | FoamFlow classic | Kept | Spread | Why |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for spread, ident, seen, kept in rows:
        m = by_id[ident]
        ff = _fmt(seen.get("foamflow")) if "class" not in seen else f"no density; class '{seen['class'][0]}' {_fmt(seen['class'][1])}"
        st = f"{_fmt(seen['stock'][1])} ({seen['stock'][0]})" if "stock" in seen else "–"
        fc = f"{_fmt(seen['foamcad'][1])} ({seen['foamcad'][0]})" if "foamcad" in seen else "–"
        cl = f"{_fmt(seen['classic'][1])} ({seen['classic'][0]})" if "classic" in seen else "–"
        why = {"foamflow": "D9 (1): FoamFlow's cited value",
               "stock": "D9 (2): FoamFlow has no " + ("density" if m["origin"] == "foamflow" else "such material") + "; stock card",
               HANDBOOK: "D9 (3): no FoamFlow density, no stock card; handbook, uncited",
               "foamflow (class value)": "step 4: FoamFlow class value"}[m["density"]["source"]]
        why += f" [{m['density']['citation']}]"
        if ident in REMARKS:
            why += ". " + REMARKS[ident]
        out.append(f"| {m['name']} (`{ident}`) | {ff} | {st} | {fc} | {cl} | **{_fmt(kept)}** | {spread * 100:.1f} % | {why} |")

    out += ["", "## 2. Gaps filled (FoamFlow solids with no density)", "",
            "| Material (id) | Kept | Source | Citation / note |", "|---|---|---|---|"]
    for m in library["materials"]:
        if m["origin"] == "foamflow" and m["category"] == "solid" and m["density"]["source"] != "foamflow":
            d = m["density"]
            out.append(f"| {m['name']} (`{m['id']}`) | {_fmt(d['value'])} | {d['source']} | {d['citation']}. {d['note']} |")
    out += ["", "## 3. FoamCAD's 18 names", "", "| FoamCAD name | Library id | Origin | FoamCAD value | Kept | Source |",
            "|---|---|---|---|---|---|"]
    for name, ident in library["foamcad_names"].items():
        m = by_id[ident]
        out.append(f"| {name} | `{ident}` | {m['origin']} | {_fmt(compare[ident]['foamcad'][1])} | "
                   f"{_fmt(m['density']['value'])} | {m['density']['source']} |")
    added = [m for m in library["materials"] if m["origin"] != "foamflow"]
    out += ["", f"## 4. Materials added that FoamFlow does not have ({len(added)})", "",
            "Every stock Standard card with a density that is not the same material as a FoamFlow entry, and FoamCAD's",
            "carbon fibre laminate. Ids are FoamCAD's own (the card name in lower case).", "",
            "| Id | Name | Density | Source |", "|---|---|---|---|"]
    out += [f"| `{m['id']}` | {m['name']} | {_fmt(m['density']['value'])} | {m['density']['source']} |" for m in added]
    out += ["", f"## 5. FoamFlow solids left out ({len(library['left_out'])})", "",
            "No density in FoamFlow, no stock card, no FoamCAD value, no class entry. Most are building assemblies that",
            "FoamFlow carries as a thermal resistance, where a volume density has no meaning; platinum, Kapton and G-10",
            "are real materials FoamFlow's NIST entries give no density for.", ""]
    out += [f"- `{m['id']}`: {m['name']}" for m in library["left_out"]]
    nofluid = [m for m in library["materials"] if m["category"] != "solid" and m["fluid"] is None]
    out += ["", f"## 6. Fluids with no value at 20 °C, 1 atm ({len(nofluid)})", "",
            "Kept in the library by id (for the hand-off), with no density.", ""]
    out += [f"- `{m['id']}` ({m['name']}): {m['density']['note']}" for m in nofluid]
    return "\n".join(out) + "\n"


def findings(library, compare, ctx, version):
    by_id = {m["id"]: m for m in library["materials"]}
    out = [
        f"# FoamFlow {version}: findings from the FoamCAD material merge (PLAN-034 R4a)",
        "",
        "For FoamFlow, not blockers for FoamCAD (D9). Written by `Distribution/materials_merge.py`; nothing in FoamFlow",
        "was changed. \"New\" is `material_library/` (schema `foamflow-material/1`); \"classic\" is `materials.yaml`.",
        "",
        "## 1. Classic versus new library (density, kg/m³)",
        "",
        "New-library fluid values are FoamFlow's own 1 atm tables at 20 °C and at 15 °C.",
        "",
        "| Classic key | Classic | New id | New at 20 °C | New at 15 °C | Classic vs new (20 °C) | Remark |",
        "|---|---|---|---|---|---|---|",
    ]
    remark = {
        "concrete": "3000 is above every concrete in the new library (615 to 2400) and above the stock card (2400); looks wrong",
        "ash": "same name, different material: classic is a mineral ash (solid, 2000), the new library's `ash` is the wood (642.5)",
        "carbon": "classic 'carbon' is unspecified; the new library has graphite 1550 and anthracite 1540",
        "aluminum": "classic is pure aluminium (2707); the new library has only the alloy class (2800) and three NIST grades without density",
        "steel": "classic 7850, new 'Metals, steel' 7800 (DIN EN 12524), stock card 7900",
        "copper": "classic 8954, new 'Metals, copper' 8900",
    }
    fifteen = []
    solids = [m for m in ctx["by_id"].values() if m["category"] == "solid"]
    bare = [m for m in solids if "rho" not in m["availability"].get("constants", [])]
    nist = [m for m in bare if m["flags"]["source_tool"] == "NIST-cryogenic"]
    for key, ident in CLASSIC_TO_ID.items():
        old = compare[ident]["classic"][1]
        entry = ctx["by_id"][ident]
        if entry["category"] == "solid":
            new, cold = compare[ident].get("foamflow"), None
        else:
            new = (fluid_at(ctx["lib"], entry, T_STATE)[0] or {}).get("rho")
            cold = (fluid_at(ctx["lib"], entry, 288.15)[0] or {}).get("rho")
        diff = None if not new else (old - new) / new * 100
        note = remark.get(key, "")
        if cold and abs(old - cold) / cold < 0.005 and abs(diff) > 0.05:
            note = "classic matches the 15 °C value" + ("; " + note if note else "")
            fifteen.append(key)
        out.append(f"| {key} | {_fmt(old)} | `{ident}` | {_fmt(new)} | {_fmt(cold)} | "
                   f"{'–' if diff is None else f'{diff:+.1f} %'} | {note} |")
    unmapped = sorted(set(ctx["classic"]) - set(CLASSIC_TO_ID))
    out += [
        "",
        f"Classic entries with no counterpart in the new library: {', '.join(unmapped)}.",
        "",
        "## 2. What the numbers say",
        "",
        f"- **The classic fluids are at 15 °C, unlabelled** ({', '.join(fifteen)} match the new library at 15 °C within "
        "0.5 %). FoamCAD shows 20 °C, 1 atm next to every fluid value (D10), so Air reads "
        f"{_fmt(by_id['Air']['density']['value'])} and Water {_fmt(by_id['Water']['density']['value'])} in FoamCAD against "
        "1.225 and 999.1 in FoamFlow classic. Neither is wrong; classic does not say its state.",
        "- **Concrete 3000 kg/m³ in classic** disagrees with FoamFlow's own new library (reinforced concrete 2300 to "
        "2400, high density 2400) by 25 %.",
        "- **Two materials called ash**: classic `ash` (2000) and new `ash` (wood, 642.5).",
        "",
        "## 3. Gaps in the new library that the merge had to fill",
        "",
        f"- {len(solids)} solids, of which {len(bare)} carry no density; {len(nist)} of those are NIST cryogenic "
        f"entries ({', '.join(m['name'] for m in nist)}). FoamCAD filled them from the stock cards, its handbook "
        "value or FoamFlow's class value (RESOLUTION-TABLE.md section 2); the ones with no source at all are left out "
        "(section 5 there).",
        "- **The same material under two ids**: `nylon_polyamide` (NIST, no density) and `plastics_polyamide_nylon` "
        "(DIN EN 12524, 1150); `teflon_ptfe` (NIST, no density) and `plastics_polytetrafluoroethylene_ptfe` (2200).",
        "- Not in the new library at all: Aluminium 7075, Ti-6Al-4V, ABS, PLA, carbon fibre laminate, pure iron, "
        "PEEK, PET, POM. Cast iron is there as `metals_iron_cast` (7500; the stock grey-iron cards say 7200).",
        "- The solids' design values state no reference temperature (FoamFlow's own note on each entry).",
        "- Solids category holds non-solids from DIN EN 12524: `gases_air` (1.23), `gases_argon`, `gases_carbon_dioxide`, "
        "`gases_krypton`, `gases_sulphur_hexafluoride`, `gases_xenon`, `water_at_10c`, `water_at_40c`, `water_at_80c`. "
        "FoamCAD keeps them under FoamFlow's ids; `gases_air` 1.23 sits beside the fluid `Air` "
        f"{_fmt(by_id['Air']['density']['value'])}.",
    ]
    nofluid = [m for m in library["materials"] if m["category"] != "solid" and m["fluid"] is None]
    out += ["", f"## 4. Fluids FoamFlow's tables give no value for at 20 °C, 1 atm ({len(nofluid)})", "",
            "Expected for fluids that are solid, or outside their correlation, at room temperature; listed for completeness.",
            ""]
    out += [f"- `{m['id']}`: {m['density']['note']}" for m in nofluid]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--foamflow", required=True, type=Path, help="FoamFlow release 'resources' folder")
    parser.add_argument("--foamflow-version", help="default: the name of the folder above 'resources'")
    parser.add_argument("--stock", type=Path, default=_MODULE.parents[1] / "Mod" / "Material" / "Resources" / "Materials")
    parser.add_argument("--out", type=Path, default=_MODULE / "Resources" / "materials")
    parser.add_argument("--report-dir", type=Path)
    args = parser.parse_args(argv)
    version = args.foamflow_version or args.foamflow.resolve().parent.name
    library, compare, ctx = merge(args.foamflow, args.stock, version)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "index.json").write_text(json.dumps(library, ensure_ascii=False, indent=1) + "\n",
                                         encoding="utf-8", newline="\n")
    (args.out / "NOTICE.txt").write_text(notice_text(library, ctx, args.foamflow), encoding="utf-8", newline="\n")
    if args.report_dir:
        (args.report_dir / "RESOLUTION-TABLE.md").write_text(resolution_table(library, compare, version),
                                                             encoding="utf-8", newline="\n")
        (args.report_dir / "FOAMFLOW-FINDINGS.md").write_text(findings(library, compare, ctx, version),
                                                              encoding="utf-8", newline="\n")
    print(f"{len(library['materials'])} materials {library['counts']}; solid density sources "
          f"{library['solid_density_sources']}; left out {len(library['left_out'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
