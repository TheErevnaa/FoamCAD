# SPDX-License-Identifier: LGPL-2.1-or-later
"""What FoamMesh gets of the contact of two bodies, of bodies without a name and of a moved baffle.

F-11-19: CHT Contact names the two sides and pairs them; a contact nobody paired is a warning with both names.
F-11-18: a shown solid that no region names is a warning with its name.
F-11-20: a baffle that was moved out of the fluid is a warning with its name.
Run: Distribution/run_checks.py --filter p38_contact_handover_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, handoff, is_main, mm, name_rest, watchdog  # noqa: E402

import Part  # noqa: E402


def filled(gap=0.0):
    """An air box with a cavity of 40 mm and a core in it."""
    model = Model("Contact")
    core = Part.makeBox(40 - gap, 40 - gap, 40 - gap, V(80 + gap / 2, 30 + gap / 2, 30 + gap / 2))
    model.feature("Air", Part.makeBox(200, 100, 100).cut(Part.makeBox(40, 40, 40, V(80, 30, 30))))
    model.feature("Core", core)
    model.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Air"])
    model.must("SEM.VOLUME.CREATE", name="core", role="solid_volume", members=["Core"])
    return model


def texts(data, severity="warning"):
    return [f["message"] for f in data.get("validation", {}).get("findings", ()) if f["severity"] == severity]


def paired(label, model, walls):
    result, data = handoff(model)
    if not check(label + ": handed over", bool(data), str(result.message)[:200]):
        return
    pairs = data["pairs"]
    check(label + ": one pair", len(pairs) == 1, [p.get("name") for p in pairs])
    sides = {pairs[0][k] for k in ("sideA", "sideB")} if pairs else set()
    check(label + ": 40 x 40 x 6 on each side", sorted(round(s["area"] * 1e6) for s in data["surfaces"] if s["id"] in sides)
          == [9600, 9600], [(s["name"], s.get("area")) for s in data["surfaces"]])
    names = {b["id"]: b["name"] for b in data["bodies"]}
    check(label + ": the pair joins air and core", pairs and {names.get(pairs[0][k]) for k in ("regionA", "regionB")}
          == {"air", "core"}, pairs)
    outer = {s["name"]: round(s["area"] * 1e6) for s in data["surfaces"] if s["id"] not in sides}
    check(label + ": the walls hold the other faces only", outer == walls, outer)
    check(label + ": no finding", not texts(data) and not texts(data, "blocking"), texts(data) + texts(data, "blocking"))


def cht():
    """F-11-19 CHT Contact"""
    model = filled()
    model.must("CFD.CHT_SPLIT", fluid="Air", solid="Core")
    name_rest(model, "Air", "wall")
    paired("F-11-19 walls named after", model, {"wall": 100000})
    model.must("CFD.CHT_SPLIT", fluid="Air", solid="Core")
    paired("F-11-19 CHT Contact a second time", model, {"wall": 100000})
    model.close()

    model = filled()
    name_rest(model, "Air", "wall")
    model.must("CFD.CHT_SPLIT", fluid="Air", solid="Core")
    paired("F-11-19 walls named before", model, {"wall": 100000})
    model.close()

    model = filled()
    model.must("SEM.SURFACE.CREATE", name="core_skin", role="wall", members=model.faces("Core"))
    model.must("CFD.CHT_SPLIT", fluid="Air", solid="Core")
    name_rest(model, "Air", "wall")
    paired("F-11-19 a wall of just the contact faces is the side", model, {"wall": 100000})
    names = {s["name"] for s in handoff(model)[1].get("surfaces", ())}
    check("F-11-19 and it keeps its name", "core_skin" in names and len(names) == 3, names)
    model.close()

    model = filled()  # the wall is a list of faces: a list is not changed, the clash is named
    model.must("SEM.SURFACE.CREATE", name="air_skin", role="wall", members=model.faces("Air"))
    result = model.run("CFD.CHT_SPLIT", fluid="Air", solid="Core")
    check("F-11-19 a wall that lists the contact faces: a finding with its name",
          "air_skin" in " ".join(str(f.explanation) for f in result.findings), (result.status.value, str(result.message)[:200]))
    result, data = handoff(model)
    check("F-11-19 and nothing is handed over", not data and "air_skin" in str(result.message), str(result.message)[:200])
    model.close()

    model = filled()
    model.must("PREP.SHARE_TOPOLOGY", bodies=["Air", "Core"])
    model.must("CFD.CHT_SPLIT", fluid="Air", solid="Core")
    name_rest(model, "Air", "wall")
    paired("control: Share Topology, then CHT Contact", model, {"wall": 100000})
    model.close()


def not_paired():
    """F-11-19 bodies that touch and are not paired, as in files saved before"""
    for label, gap, wanted in (("F-11-19 touching", 0.0, True), ("control: 1 mm apart", 1.0, False)):
        model = filled(gap)
        name_rest(model, "Air", "wall")
        name_rest(model, "Core", "core_wall")
        found = [t for t in texts(handoff(model)[1]) if "'air'" in t and "'core'" in t]
        check(label + ": the warning with both names " + ("is there" if wanted else "is not there"), bool(found) == wanted, found)
        model.close()


def nameless():
    """F-11-18 a shown solid without a region"""
    model = filled(1.0)
    name_rest(model, "Air", "wall")
    name_rest(model, "Core", "core_wall")
    check("control: every body has a region", not [t for t in texts(handoff(model)[1]) if "not handed over" in t])
    rib = model.feature("Rib", Part.makeBox(10, 10, 10, V(400, 0, 0)))
    found = [t for t in texts(handoff(model)[1]) if "'Rib'" in t]
    check("F-11-18 a warning with the name of the body", bool(found))
    rib.Visibility = False
    check("control: a hidden body is no warning", not [t for t in texts(handoff(model)[1]) if "'Rib'" in t])
    model.must("CFD.REFINEMENT_VOLUME", around=["Core"], level=2, name="Wake", margin=mm(5))
    check("control: a refinement volume is no warning", not [t for t in texts(handoff(model)[1]) if "Wake" in t])
    model.close()


def baffle():
    """F-11-20 a baffle that was moved"""
    model = Model("Baffle")
    model.feature("Air", Part.makeBox(200, 100, 100))
    sheet = model.feature("Sheet", Part.Face(Part.makePolygon([V(60, y, z) for y, z in ((30, 30), (70, 30), (70, 70), (30, 70), (30, 30))])))
    model.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Air"])
    model.must("CFD.BAFFLE_DEFINE", object="Sheet", name="plate")
    name_rest(model, "Air", "wall")
    for label, x, wanted in (("control: inside", 0, False), ("F-11-20 outside", 200, True), ("control: inside again", 0, False)):
        sheet.Placement.Base = V(x, 0, 0)
        model.doc.recompute()
        result, data = handoff(model)
        found = [t for t in texts(data) if "'plate'" in t]
        check(label, bool(data) and bool(found) == wanted, found or str(result.message)[:200])
    model.close()


if is_main(__name__):
    watchdog(170)
    raise SystemExit(finish(cht, not_paired, nameless, baffle))
