# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-10 / F-10-11 (FoamCADCmd): a user material never replaces a different one, materials saved before keep
their ids, and a domain fluid that this machine does not have, or has as something else, is not handed off in silence."""
import json
import os
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from uuid import uuid4

threading.Timer(170, lambda: os._exit(9)).start()
import FoamApp

sys.modules["__main__"].App = FoamApp
from foamcad.agent.discovery import register_families
from foamcad.cad import material_library as ml
from foamcad.capability import CapabilityRegistry
from foamcad.facade import Actor, Command, Facade, Source
from foamcad.publish import foammesh_measure as fm
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable

LINES = []


def check(label, ok, detail=""):
    LINES.append(("[PASS] " if ok else "[FAIL] ") + label + (" -- " + ascii(detail) if detail != "" else ""))


def main():
    folder = Path(tempfile.mkdtemp(prefix="p38-mat-"))
    os.environ["FOAMCAD_USER_MATERIALS"] = str(folder)
    assert Path(ml.default_user_folder()) == folder  # never the user's own
    doc = FoamApp.newDocument("Mat38")
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_families(facade)

    def run(op, **params):
        return facade.execute(Command(op, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    def save(name, density, **params):
        return run("CAD.MATERIAL.USER.SET", name=name, density=density, **params)

    def users():
        return {e.name: e for e in ml.library(reload=True).entries if e.user}

    def clear():
        for path in folder.glob("*.json"):
            path.unlink()

    def write(name, data):
        (folder / name).write_text(json.dumps(data), encoding="utf-8")

    for one, two in (("Al 6061", "St 37"), ("Öl", "Äl"), ("Сталь 20", "Медь 20"), ("钢 304", "铝 304"),
                     ("Λάδι 1", "Νερό 1"), ("PP+", "PP"), ("PA 6", "PA-6")):
        clear()
        done = save(one, 1000).succeeded and save(two, 2000).succeeded
        u = users()
        check("%s and %s are two materials" % (ascii(one), ascii(two)),
              done and one in u and two in u and u[one].density_kg_m3 == 1000 and u[two].density_kg_m3 == 2000,
              sorted((e.id, n) for n, e in u.items()))
    for name in ("钢", "Нерж", "水", "Ö"):
        clear()
        r = save(name, 1000)
        found = ml.library(reload=True).resolve(name)
        check("%s can be saved and is found by its name" % ascii(name), r.succeeded and found is not None, r.message[:110])
    clear()
    save("Al 6061", 2700)
    save("Al 6061", 2710)
    u = users()
    check("control: the same name again changes the material, not a second one",
          len(u) == 1 and u["Al 6061"].density_kg_m3 == 2710)

    # saved by 1.1.6: the id lost its first letter and must go on working, also after an edit
    clear()
    write("l.json", {"schema": ml.USER_SCHEMA, "id": "user.l", "name": "Öl", "category": "fluid/user", "origin": "user",
                     "density": {"value": 870.0, "source": "user"}, "fluid": {"phase": "", "rho": 870.0}})
    e = ml.library(reload=True).get("user.l")
    check("control: a material saved before is found by its id", e is not None and e.name == "Öl")
    save("Öl", 875, kind="fluid")
    save("Äl", 2700)
    e = ml.library(reload=True).get("user.l")
    check("a changed old material keeps its id, and a new one does not take it",
          e is not None and e.name == "Öl" and e.density_kg_m3 == 875 and "Äl" in users(),
          sorted((x.id, n) for n, x in users().items()))
    clear()
    write("shop_steel.json", [{"id": "a%d" % k, "name": "Alloy %d" % k, "density": k, "category": "solid"}
                              for k in (1, 2, 3)])
    save("Shop steel", 7850)
    check("a hand-made file with several materials is not written over",
          {"Alloy 1", "Alloy 2", "Alloy 3", "Shop steel"} <= set(users()), sorted(users()))

    e = ml.library().resolve("Alloy 2")
    r = save("Alloy 2", 9) if e else None
    check("a material of such a file is not changed: the refusal names the file",
          e is not None and not r.succeeded and "shop_steel.json" in r.message and len(users()) == 4,
          r and r.message[:160])

    clear()
    save("Al 6061", 2700)
    r = run("CAD.MATERIAL.USER.SET", name="Al 6061 T6", density=2710, id="user.al_6061")
    u = users()
    check("a new name for a material picked by its id renames it", r.succeeded and list(u) == ["Al 6061 T6"]
          and u["Al 6061 T6"].id == "user.al_6061" and any("Al 6061 T6" in w for w in r.warnings), (sorted(u), r.warnings))
    save("Other", 5)
    r = run("CAD.MATERIAL.USER.SET", name="Other", density=2710, id="user.al_6061")
    check("a name that another material has is refused", not r.succeeded and len(users()) == 2, r.message[:120])
    r = run("CAD.MATERIAL.USER.SET", name="New", density=1, id="user.nobody")
    check("an id that is not there is refused", not r.succeeded and len(users()) == 2, r.message[:120])
    r = save("OTHER", 6)
    check("upper case only is the same material, and it is said", len(users()) == 2 and users()["OTHER"].density_kg_m3 == 6
          and any("OTHER" in w for w in r.warnings), r.warnings)
    write("by_hand.json", {"id": "user.x-1 a", "name": "By hand", "density": 3, "aliases": ["BH"], "colour_rgb": [1, 2, 3],
                           "remark": "mine"})
    save("by  hand", 4)
    raw = json.loads((folder / "by_hand.json").read_text(encoding="utf-8"))
    check("a hand-made file keeps its id and all else it holds", len(users()) == 3 and (
        raw["id"], raw["density"]["value"], raw["aliases"], raw["colour_rgb"], raw["remark"]) ==
        ("user.x-1 a", 4, ["BH"], [1, 2, 3], "mine"), raw)
    check("no other file is left behind", len(list(folder.iterdir())) == 3, [p.name for p in folder.iterdir()])

    clear()
    r = save("Steel", 1234)
    check("a name of a library material is saved and it is said", r.succeeded and "Steel" in users()
          and any("library material" in w for w in r.warnings), r.warnings)
    doc.addObject("Part::Box", "Part1")
    doc.recompute()
    run("CAD.MATERIAL.SET", objects=["Part1"], material="user.steel")
    from foamcad.cad.part_properties import part_properties
    check("control: the part has the user's material", part_properties(doc.Part1)["material_id"] == "user.steel")
    clear()
    p = part_properties(doc.Part1)
    check("its file is gone: the part does not become the library's Steel", (p["material_id"], p["density_kg_m3"]) ==
          ("", 1234.0), p)

    clear()
    save("Shop gas", 2, kind="fluid")
    done = run("CAD.MATERIAL.FLUID.SET", fluid="Shop gas").succeeded
    check("control: the domain fluid is known here", done and getattr(fm._domain_fluid(doc), "name", "") == "Shop gas")
    clear()
    write("shop_gas.json", {"id": "user.shop_gas", "name": "Shop-Gas", "density": 7000, "category": "solid"})
    e = fm._domain_fluid(doc)
    check("another material, a solid, under the fluid's id is not handed off as the fluid",
          e is None or e.kind == "fluid", getattr(e, "name", None))
    write("shop_gas.json", {"id": "user.shop_gas", "name": "Shop-Gas", "density": 3, "category": "fluid/user"})
    said = " ".join(f["message"] for f in fm.domain_fluid_findings(doc)) if hasattr(fm, "domain_fluid_findings") else ""
    check("nor is another fluid under that id, and both names are said", fm._domain_fluid(doc) is None
          and "'Shop gas'" in said and "'Shop-Gas'" in said, said)
    doc.FoamCADMaterials.FoamCADDomainFluidName = ""
    check("control: a document with the id alone takes the fluid", getattr(fm._domain_fluid(doc), "name", "") == "Shop-Gas")
    clear()
    findings = getattr(fm, "domain_fluid_findings", None)
    check("a domain fluid missing on this machine gives a finding", bool(findings and findings(doc)),
          "there is no such finding" if findings is None else "")

    # F-32-1: two bodies whose names differ only in letters a patch name cannot hold are two patches of the file
    pair = []
    for index, label in enumerate(("Öl", "Äl")):
        made = doc.addObject("Part::Box", f"Tank{index}")
        made.Label, made.Placement.Base.x = label, 50 * index
        pair.append(made.Name)
    doc.recompute()
    for ext, word in (("stl", "solid "), ("obj", "g ")):
        path = folder / f"pair.{ext}"
        done = run(f"DOC.EXPORT.{ext.upper()}", path=str(path), objects=pair, **({"binary": False} if ext == "stl" else {}))
        text = path.read_text(encoding="utf-8", errors="replace") if done.succeeded else ""
        names = {line[len(word):].strip() for line in text.splitlines() if line.startswith(word)}
        check(f"{ext}: two bodies are two patches", len(names) == 2, sorted(names) or done.message)
        check(f"{ext}: the answer names both", any("'Öl'" in str(w) and "'Äl'" in str(w) for w in done.warnings or ()),
              [str(w) for w in done.warnings or ()])

    # F-10-9: the unit schemas of the application itself, for the texts that pick one fixed unit
    from Gui import measure_zone, result_text

    texts = {"tolerance": lambda: result_text._tolerance({"max_edge_mm": 1e-7, "max_gap_mm": 0.254, "limit_mm": 25.4})[0],
             "comparison": lambda: result_text._comparison({"volume": {"added": 2 * 25.4 ** 3}})[0],
             "moments": lambda: result_text.mass_lines({"mass_kg": 1, "principal_moments_kg_mm2": [0.45359237 * 25.4 ** 2]})[-1],
             "legend": lambda: result_text.quality_legend("curvature", {"faces": [{"max_curvature": 2 / 25.4, "samples": 9}]}),
             "inertia": lambda: measure_zone.inertia_text({"inertia_about_mm5": 25.4 ** 5})}
    schema = FoamApp.Units.getSchema()
    for number, name, wanted in (
            (0, "mm", ("largest tolerance 1e-07 mm, largest gap 0.254 mm (limit 25.4 mm)", "added 32774 mm3",
                       "292.6397 kg*mm^2", "Red: 0.07874 1/mm", " mm⁵")),
            (3, "inch", ("largest tolerance 3.94e-09 in, largest gap 0.01 in (limit 1 in)", "added 2 in³",
                         "1 lb*in^2", "Red: 2 1/in", "1.00 in⁵"))):
        FoamApp.Units.setSchema(number)
        measure_zone._use_user_units()
        for (what, make), text in zip(texts.items(), wanted):
            check(f"{what} in the {name} system", text in make(), make())
    FoamApp.Units.setSchema(schema)


try:
    main()
except Exception:
    check("runs to its end", False, traceback.format_exc()[-700:])
bad = sum(line.startswith("[FAIL]") for line in LINES)
sys.__stdout__.write("\n=====OUT\n%s\nP38 USER MATERIALS: %d pass, %d fail\n=====END\n"
                     % ("\n".join(LINES), len(LINES) - bad, bad))
sys.__stdout__.flush()
os._exit(1 if bad else 0)
