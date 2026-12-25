# SPDX-License-Identifier: LGPL-2.1-or-later
"""The IFC file holds each body at its place, with its storey, class, properties and classification (PLAN-038).

- F-9-6: a body in a moved, turned or nested container. F-9-7: equal bodies of which one is moved (no link needed: the
  shared shape was the first one's, half a body off for the second).
- F-9-16: a level becomes a storey with its name and elevation, a building the IfcBuilding; walls stay IfcWall.
- A BIM space becomes an IfcSpace and its walls stay. F-9-18: IFC Properties and Classification arrive in the file.

Every element is read back by ifcopenshell in world coordinates and compared with a calculated box.

Run: Distribution/run_checks.py --filter p38_ifc_export_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import p38_export_cases as cases  # noqa: E402
from p38_export_cases import (  # noqa: E402
    CONTAINERS, FAR, LINKS, SHIFTED, SIZE, TURNED, Model, at, box, check, ifc_box, ifc_file, link, mm, near, place, short)


def both_placed(doc):
    box(doc, "A", FAR), box(doc, "B", TURNED)
    return {"A": place(SIZE, FAR), "B": place(SIZE, TURNED)}


def one_at_the_origin(doc):
    box(doc, "A"), box(doc, "B", FAR)
    return {"A": place(SIZE, at()), "B": place(SIZE, FAR)}


def turned_one_first(doc):
    box(doc, "B", TURNED), box(doc, "A")
    return {"A": place(SIZE, at()), "B": place(SIZE, TURNED)}


def body_and_link(doc):
    link(doc, "L", box(doc, "A"), TURNED)
    return {"A": place(SIZE, at()), "L": place(SIZE, TURNED)}


def placed_body_and_link(doc):
    link(doc, "L", box(doc, "A", SHIFTED), TURNED)
    return {"A": place(SIZE, SHIFTED), "L": place(SIZE, TURNED)}


EQUAL = {"control: equal bodies, both placed": both_placed, "F-9-7 equal bodies, one at the origin": one_at_the_origin,
         "F-9-7 equal bodies, the turned one first": turned_one_first, "F-9-7 a body and its link": body_and_link,
         "control: a placed body and its link": placed_body_and_link}


def places():
    for name, build in {**EQUAL, **CONTAINERS, **LINKS}.items():
        model = Model(build)
        result, path = model.export("ifc", objects=list(model.truth))
        elements = {e.Tag: e for e in ifc_file(path).by_type("IfcElement")} if result.succeeded else {}
        for tag, wanted in model.truth.items():
            found = ifc_box(elements[tag]) if tag in elements else None
            check("%s, body %s" % (name, tag), near(found, wanted),
                  "%s, the model shows %s %s" % (short(found), short(wanted), "" if result.succeeded else result.message))
        model.close()


def containers_of(ifc):
    """{element name: (class, the storey it is in)}"""
    where = {e.id(): r.RelatingStructure.Name for r in ifc.by_type("IfcRelContainedInSpatialStructure")
             for e in r.RelatedElements}
    return {e.Name: (e.is_a(), where.get(e.id())) for e in ifc.by_type("IfcElement")}


def levels():
    model = Model()
    model.wall(label="North")
    ifc = ifc_file(model.export("ifc")[1])
    check("control: a wall without a level is an IfcWall", containers_of(ifc) == {"North": ("IfcWall", "Level 0")},
          containers_of(ifc))
    model.close()

    for building in (False, True):
        model = Model()
        ground = model.made("CAD.BIM.LEVEL", label="Ground", elevation=mm(0))
        first = model.made("CAD.BIM.LEVEL", label="First", elevation=mm(3000))
        walls = [model.wall(label="North", level=ground.Name),
                 model.wall((0, 0, 3000), (3000, 0, 3000), label="South", level=first.Name)]
        if building:
            model.made("CAD.BIM.HIERARCHY", kind="building", members=[ground.Name, first.Name], label="House")
        label = "F-9-16 levels in a building" if building else "F-9-16 two levels"
        result, path = model.export("ifc")
        check("%s: the export runs" % label, result.succeeded, result.message)
        ifc = ifc_file(path)
        held = containers_of(ifc)
        check("%s: each wall is an IfcWall in its storey" % label,
              held == {"North": ("IfcWall", "Ground"), "South": ("IfcWall", "First")}, held)
        storeys = sorted((s.Name, s.Elevation) for s in ifc.by_type("IfcBuildingStorey"))
        check("%s: the storeys have the names and elevations of the levels" % label,
              [s[0] for s in storeys] == ["First", "Ground"] and abs(storeys[0][1] - storeys[1][1]) in (3.0, 3000.0), storeys)
        boxes = {e.Name: short(ifc_box(e)) for e in ifc.by_type("IfcElement")}
        wanted = {w.Label: short([getattr(w.Shape.BoundBox, n) for n in ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax")])
                  for w in walls}
        check("%s: the walls stand where the model shows them" % label,
              boxes.keys() == wanted.keys() and all(near(boxes[n], wanted[n]) for n in wanted), "%s, %s" % (boxes, wanted))
        if building:
            names = [b.Name for b in ifc.by_type("IfcBuilding")]
            check("%s: the IfcBuilding has its name" % label, names == ["House"], names)
        model.close()


def spaces():
    model = Model()
    corners = [(0, 0, 0), (4000, 0, 0), (4000, 3000, 0), (0, 3000, 0)]
    walls = [model.wall(a, b, label="Wall %d" % i) for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1]))]
    space = model.made("CAD.BIM.SPACE", boundaries=[w.Name for w in walls])
    for label, params in (("a space on four walls", {}), ("the space picked by itself", {"objects": [space.Name]})):
        result, path = model.export("ifc", **params)
        ifc = ifc_file(path) if result.succeeded else None
        classes = sorted(e.is_a() for e in ifc.by_type("IfcElement")) if ifc else result.message
        check("%s: the walls" % label, classes == ([] if params else ["IfcWall"] * 4), classes)
        found = [s.Name for s in ifc.by_type("IfcSpace")] if ifc else []
        check("%s: one IfcSpace" % label, found == [space.Label], found)
    model.close()


def attributes():
    import ifcopenshell.util.element as util  # noqa: PLC0415

    model = Model()
    wall = model.wall(label="North")
    result = model.run("CAD.BIM.IFC_PROPERTIES", objects=[wall.Name], set=[
        {"name": "FireRating", "pset": "Pset_WallCommon", "type": "IfcLabel", "value": "F90"},
        {"name": "IsExternal", "pset": "Pset_WallCommon", "type": "IfcBoolean", "value": "True"}])
    check("control: the properties are stored", result.succeeded, result.message)
    result = model.run("CAD.BIM.CLASSIFICATION", objects=[wall.Name], code="Uniclass Ss_25_10")
    check("control: the classification is stored", result.succeeded, result.message)
    ifc = ifc_file(model.export("ifc")[1])
    element = ifc.by_type("IfcElement")[0]
    psets = util.get_psets(element)
    check("control: FoamCAD's own property set is there", "Pset_FoamCADSource" in psets, sorted(psets))
    found = {k: v for k, v in psets.get("Pset_WallCommon", {}).items() if k != "id"}
    check("F-9-18 IFC Properties arrive with their types", found == {"FireRating": "F90", "IsExternal": True}, found)
    codes = [r.RelatingClassification.Identification for r in ifc.by_type("IfcRelAssociatesClassification")
             if element in r.RelatedObjects]
    check("F-9-18 the Classification arrives", len(codes) == 1 and "Ss_25_10" in str(codes[0]), codes)
    model.close()


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    raise SystemExit(cases.finish([places, levels, spaces, attributes]))
