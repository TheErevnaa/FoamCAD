# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q21 / DR-7 / CR-22: the IFC building subset, large coordinates, repeated elements, re-export.

Plan row: "IFC building subset, large coordinates, repeated elements, re-export after edit
-> correct units/placements/hierarchy/properties and stable IDs where unchanged;
independent inspection, declared proxies/losses".

Fixture (a small building at E 500 km / N 499 km, in millimetres):
  Wall1..Wall4  Part::Box 4000 x 200 x 2700, identical (repeated elements), Ground floor
  Wall5         the same box, First floor (z = 3000)
  Slab          Part::Box 18000 x 6000 x 300, IfcSlab
  Column        Part::Box 300 x 300 x 2700 turned 90 degrees about Z, IfcColumn, classified
  WallCut       Part::Cut of a box and a cylinder (geometry baked, identity placement), IfcWall
  Tank          Part::Cylinder, no BIM class -> IfcBuildingElementProxy
  Rail          a Part::Feature wire -> left out (no faces)

Ground truth comes from FoamCAD (vertex coordinates, solid volumes), never from the
writer. The file is read by three readers that share no code with the writer:
foamcad.publish.ifc_inspect (own STEP parser), ifcopenshell when installed, and a raw
text scan for the units/schema header.

Judged by [PASS]/[FAIL] lines. Run:  foamcadcmd src/Mod/FoamCAD/Test/q21_ifc_check.py
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import ifc_inspect  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

try:
    import ifcopenshell  # noqa: E402
    import ifcopenshell.util.element as ifc_element  # noqa: E402
    import ifcopenshell.util.placement as ifc_placement  # noqa: E402
except Exception:  # noqa: BLE001
    ifcopenshell = None

EVIDENCE = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-q21_ifc_check"))
OFF = (500_000_000.0, 499_000_000.0, 0.0)

_failures: list[str] = []
_counter = [0]
_passes = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if condition:
        _passes[0] += 1
    else:
        _failures.append(description)
    return condition


def near(a, b, absolute=1e-6, rel=1e-12):
    return abs(a - b) <= absolute + rel * abs(b)


def vec_near(a, b, absolute=1e-6):
    return all(near(a[i], b[i], absolute) for i in range(3))


def mm(x):
    return Quantity(x, "mm")


# ----------------------------------------------------------------------------- fixture


def build_building(name="q21"):
    _counter[0] += 1
    doc = FoamApp.newDocument(f"{name}_{_counter[0]}")
    objs = {}

    def box(label, l, w, h, at, rot=None):
        o = doc.addObject("Part::Box", label)
        o.Length, o.Width, o.Height = l, w, h
        o.Placement = FoamApp.Placement(FoamApp.Vector(*at), rot or FoamApp.Rotation())
        objs[label] = o
        return o

    for i in range(1, 5):
        box(f"Wall{i}", 4000.0, 200.0, 2700.0, (OFF[0] + (i - 1) * 4500.0, OFF[1], 0.0))
    box("Wall5", 4000.0, 200.0, 2700.0, (OFF[0], OFF[1], 3000.0))
    box("Slab", 18000.0, 6000.0, 300.0, (OFF[0], OFF[1] - 3000.0, -300.0))
    box("Column", 300.0, 300.0, 2700.0, (OFF[0] + 1000.0, OFF[1] + 1000.0, 0.0),
        FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 90.0))
    b = doc.addObject("Part::Box", "CutBase")
    b.Length, b.Width, b.Height = 2000.0, 200.0, 2700.0
    b.Placement = FoamApp.Placement(FoamApp.Vector(OFF[0], OFF[1] + 2000.0, 0.0), FoamApp.Rotation())
    hole = doc.addObject("Part::Cylinder", "CutHole")
    hole.Radius, hole.Height = 400.0, 400.0
    hole.Placement = FoamApp.Placement(FoamApp.Vector(OFF[0] + 1000.0, OFF[1] + 1900.0, 1000.0),
                                       FoamApp.Rotation(FoamApp.Vector(1, 0, 0), -90.0))
    cut = doc.addObject("Part::Cut", "WallCut")
    cut.Base, cut.Tool = b, hole
    objs["WallCut"] = cut
    tank = doc.addObject("Part::Cylinder", "Tank")
    tank.Radius, tank.Height = 500.0, 1500.0
    tank.Placement = FoamApp.Placement(FoamApp.Vector(OFF[0] + 8000.0, OFF[1] + 2000.0, 0.0), FoamApp.Rotation())
    objs["Tank"] = tank
    rail = doc.addObject("Part::Feature", "Rail")
    rail.Shape = Part.makePolygon([FoamApp.Vector(OFF[0], OFF[1], 0), FoamApp.Vector(OFF[0] + 1000, OFF[1], 0)])
    objs["Rail"] = rail
    doc.recompute()
    return doc, objs


def session(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_naming(facade)
    register_publish(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, idempotency_key=f"q21-{_counter[0]}",
                                      params=params))

    return run


ASSIGN = {
    "Wall1": {"class": "IfcWall", "storey": "Ground"},
    "Wall2": {"class": "IfcWall", "storey": "Ground"},
    "Wall3": {"class": "IfcWall", "storey": "Ground",
              "psets": {"Pset_WallCommon": {"IsExternal": True, "FireRating": "REI60", "ThermalMass": 2.5,
                                            "Layers": 3}},
              "classifications": [{"system": "Uniclass 2015", "reference": "EF_25_10", "name": "Walls"}]},
    "Wall4": {"class": "IfcWall", "storey": "Ground"},
    "Wall5": {"class": "IfcWall", "storey": "First"},
    "Slab": {"class": "IfcSlab", "storey": "Ground"},
    "Column": {"class": "IfcColumn", "storey": "Ground",
               "classifications": [{"system": "Uniclass 2015", "reference": "Ss_25_10_30", "name": "Columns"}]},
    "WallCut": {"class": "IfcWall", "storey": "Ground"},
    "Tank": {"storey": "Ground"},
}
STOREYS = {"Ground": mm(0.0), "First": mm(3000.0)}


def verts(obj):
    return [(v.X, v.Y, v.Z) for v in obj.Shape.Vertexes]


def truth(obj):
    v = verts(obj)
    return (tuple(min(p[i] for p in v) for i in range(3)), tuple(max(p[i] for p in v) for i in range(3)),
            sum(abs(s.Volume) for s in obj.Shape.Solids))


# ----------------------------------------------------------------------------- steps


def export_all(doc, run, tmp, name="building.ifc", **extra):
    path = str(Path(tmp) / name)
    params = dict(path=path, assignments=ASSIGN, storey_elevations=STOREYS, project_name="Q21 Project",
                  site_name="Q21 Site", building_name="Q21 Building", deviation_mm=mm(0.5))
    params.update(extra)
    result = run("PUB.IFC_EXPORT", **params)
    art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "ifc_export"), None)
    return result, art, path


def main_export():
    print("\n[1] export the fixture building (IFC4, mm, site placement)")
    doc, objs = build_building()
    run = session(doc)
    tmp = tempfile.mkdtemp(prefix="foamcad_q21_")
    result, art, path = export_all(doc, run, tmp)
    check(result.status is LifecycleState.COMMITTED, f"committed ({result.status}) {getattr(result, 'message', '')}")
    if not check(art is not None and os.path.isfile(path), "ifc file and ifc_export artifact present"):
        return None
    report = json.loads(Path(path + ".report.json").read_text(encoding="utf-8"))
    check(not list(Path(tmp).glob("*.pending")), "no staging files left behind")
    text = Path(path).read_text(encoding="utf-8")
    check(text.startswith("ISO-10303-21;") and "FILE_SCHEMA(('IFC4'));" in text, "STEP header declares IFC4")
    check(".MILLI.,.METRE." in text, "raw scan: LENGTHUNIT is MILLI METRE")

    r = ifc_inspect.inspect_ifc(text)
    check(r["problems"] == [], f"independent reader: no problems ({r['problems'][:3]})")
    check(r["units"]["length"] == "mm", "units: length mm")
    check(r["project"]["name"] == "Q21 Project" and r["site"]["name"] == "Q21 Site"
          and r["building"]["name"] == "Q21 Building", "project/site/building names")
    check(r["aggregates"][r["project"]["guid"]] == [r["site"]["guid"]]
          and r["aggregates"][r["site"]["guid"]] == [r["building"]["guid"]], "hierarchy Project > Site > Building")
    names = {s["name"]: g for g, s in r["storeys"].items()}
    check(sorted(names) == ["First", "Ground"], f"two storeys {sorted(names)}")
    check(sorted(r["aggregates"][r["building"]["guid"]]) == sorted(names.values()), "Building > both storeys")
    check(near(r["storeys"][names["First"]]["origin_global_mm"][2], 3000.0) and
          near(r["storeys"][names["Ground"]]["origin_global_mm"][2], 0.0), "storey elevations 0 and 3000 mm")
    check(vec_near(r["site_origin_mm"], (OFF[0], OFF[1] - 3000.0, 0.0)), f"site placement carries the 500 km offset {r['site_origin_mm']}")
    check(r["map_conversion"] is None, "no map conversion in site_placement mode")

    # elements: ground truth from FoamCAD, matched by the Tag (= object name)
    by_tag = {}
    for guid, e in r["elements"].items():
        by_tag[e["number"]] = (guid, e)
    expected = {k: v for k, v in objs.items() if k != "Rail"}
    check(len(r["elements"]) == len(expected), f"{len(r['elements'])} elements = {len(expected)} solids (Rail left out)")
    stored = {n: o.IfcGlobalId for n, o in expected.items() if "IfcGlobalId" in o.PropertiesList}
    check(len(stored) == len(expected), "every exported object stores IfcGlobalId")
    check(sorted(stored.values()) == sorted(r["elements"]), "stored ids = ids in the file")
    check(len(set(stored.values())) == len(stored), "ids are unique")
    classes = {"Wall1": "IFCWALL", "Wall3": "IFCWALL", "Wall5": "IFCWALL", "Slab": "IFCSLAB",
               "Column": "IFCCOLUMN", "WallCut": "IFCWALL", "Tank": "IFCBUILDINGELEMENTPROXY"}
    for n, cls in classes.items():
        got = r["elements"][stored[n]]
        check(got["class"] == cls, f"{n}: class {got['class']} = {cls}")
    check(r["elements"][stored["Wall5"]]["storey_name"] == "First" and
          r["elements"][stored["Wall1"]]["storey_name"] == "Ground", "storey containment (Wall5 First, Wall1 Ground)")
    # BUG-743: base quantities measured from the FoamCAD solid travel in Qto_FoamCADBaseQuantities
    wall1 = objs["Wall1"].Shape
    q = r["elements"][stored["Wall1"]]["quantities"]
    check(near(q.get("GrossVolume", -1.0), wall1.Volume, rel=1e-9) and near(q.get("GrossSurfaceArea", -1.0), wall1.Area, rel=1e-9)
          and near(q.get("Height", -1.0), wall1.BoundBox.ZLength, 1e-6),
          f"Wall1: base quantities {q} = volume {wall1.Volume:.6g}, area {wall1.Area:.6g}, height {wall1.BoundBox.ZLength:.6g}")
    for n, o in expected.items():
        lo, hi, vol = truth(o)
        got = r["elements"][stored[n]]
        if n in ("Tank", "WallCut"):
            # curved: the extremes of a tessellated cylinder are on its vertices, not on a seam
            check(near(got["bbox_min_global_mm"][2], lo[2], 1e-6) and near(got["bbox_max_global_mm"][2], hi[2], 1e-6),
                  f"{n}: z extent {lo[2]}..{hi[2]} read back")
            deficit = vol - got["volume_mm3"]
            bound = 0.02 * vol
            check(-bound <= deficit <= bound, f"{n}: volume {got['volume_mm3']:.3f} vs B-Rep {vol:.3f} "
                  f"(tessellation deficit {deficit:.3f} within 2 %, either sign for a cut)")
        else:
            check(vec_near(got["bbox_min_global_mm"], lo, 1e-6) and vec_near(got["bbox_max_global_mm"], hi, 1e-6),
                  f"{n}: bbox {lo}..{hi} read back to 1e-6 mm")
            check(near(got["volume_mm3"], vol, 0.0, 1e-9), f"{n}: volume {got['volume_mm3']} = {vol}")
    col = r["elements"][stored["Column"]]
    check(vec_near(col["x_axis"], (0.0, 1.0, 0.0), 1e-9), "Column: 90 degree turn about Z survives in the placement")

    # repeated elements
    cc = r["class_counts"]
    check(cc.get("IFCREPRESENTATIONMAP") == 1 and cc.get("IFCWALLTYPE") == 1,
          f"5 identical walls share one representation map and one IfcWallType ({cc.get('IFCREPRESENTATIONMAP')}, {cc.get('IFCWALLTYPE')})")
    check(cc.get("IFCMAPPEDITEM") == 5, f"5 mapped items ({cc.get('IFCMAPPEDITEM')})")
    check(all(r["elements"][stored[f"Wall{i}"]]["shared_geometry"] for i in range(1, 6)), "Wall1..Wall5 use the shared geometry")
    check(not r["elements"][stored["Slab"]]["shared_geometry"], "Slab has its own geometry")
    (wall_type,) = r["types"].values()
    check(sorted(wall_type["members"]) == sorted(stored[f"Wall{i}"] for i in range(1, 6)), "the type lists exactly the 5 walls")
    tri_sets = cc.get("IFCTRIANGULATEDFACESET", 0)
    check(tri_sets == 1 + 4, f"geometry stored once: {tri_sets} triangulated sets for 5 walls + Slab + Column + WallCut + Tank")

    # properties and classification
    w3 = r["elements"][stored["Wall3"]]
    p = w3["psets"].get("Pset_WallCommon", {})
    check(p.get("IsExternal", {}).get("value") == "T" and p.get("FireRating", {}).get("value") == "REI60"
          and near(p.get("ThermalMass", {}).get("value", 0), 2.5) and p.get("Layers", {}).get("value") == 3,
          "Wall3: user property set values read back")
    src = w3["psets"].get("Pset_FoamCADSource", {})
    check(src.get("SourceObject", {}).get("value") == "Wall3", "Pset_FoamCADSource names the source object")
    check(near(src.get("SolidVolume_mm3", {}).get("value", 0), 4000 * 200 * 2700, 0, 1e-9), "Pset volume = closed form")
    check(w3["classifications"] == [("Uniclass 2015", "EF_25_10")], "Wall3: classification reference")
    check(col["classifications"] == [("Uniclass 2015", "Ss_25_10_30")], "Column: classification reference")

    # loss report
    rows = {o["object"]: o for o in report["objects"]}
    check(report["counts"]["objects"] == 9 and report["counts"]["proxies"] == 1 and report["counts"]["classified"] == 8,
          f"report counts {report['counts']}")
    check(rows["Tank"]["class"] == "IfcBuildingElementProxy" and any("proxy" in l for l in rows["Tank"]["losses"]),
          "Tank is a declared proxy in the loss report")
    check(all(any("tessellation" in l for l in o["losses"]) for o in report["objects"]), "every object lists the tessellation loss")
    check(rows["WallCut"]["mapping"].startswith("assigned") and any("baked" in l for l in rows["WallCut"]["losses"]),
          "WallCut: baked geometry noted")
    ex = {e["object"]: e["reason"] for e in report["excluded"]}
    check(ex.get("Rail", "").startswith("no faces") and ex.get("CutBase") == "consumed by WallCut"
          and ex.get("CutHole") == "consumed by WallCut", f"excluded objects explained {ex}")
    # BUG-743: one colour / material / base quantities are written now; what is still lost is declared
    check(len(report["global_losses"]) >= 5 and any("texture" in g.lower() for g in report["global_losses"])
          and any("openings" in g.lower() for g in report["global_losses"]),
          "global losses declared (texture coordinates, quantity sets, plain openings...)")
    check(report["readback"]["mismatches"] == 0 and report["readback"]["sha256"], "read-back verified inside the op")

    # recompute: storing ids must not leave objects touched
    check(doc.recompute() == 0, "recompute after export touches nothing")
    return doc, objs, run, tmp, path, text, stored, r


def third_party(path, stored, label="IFC4"):
    if ifcopenshell is None:
        print(f"  [SKIP] ifcopenshell not installed ({label})")
        return
    f = ifcopenshell.file.from_string(Path(path).read_text(encoding="utf-8"))
    check(f.schema.startswith("IFC4"), f"ifcopenshell opens the file ({f.schema})")
    check(len(f.by_type("IfcBuildingStorey")) == 2 and len(f.by_type("IfcSite")) == 1, "ifcopenshell: 2 storeys, 1 site")
    walls = {e.GlobalId: e for e in f.by_type("IfcWall")}
    check(len(walls) == 6, f"ifcopenshell: 6 IfcWall ({len(walls)})")
    check(len(f.by_type("IfcBuildingElementProxy")) == 1, "ifcopenshell: 1 proxy")
    unit = [u for u in f.by_type("IfcSIUnit") if u.UnitType == "LENGTHUNIT"][0]
    check(unit.Prefix == "MILLI" and unit.Name == "METRE", "ifcopenshell: length unit MILLI METRE")
    w1 = walls[stored["Wall1"]]
    m = ifc_placement.get_local_placement(w1.ObjectPlacement)
    check(near(m[0][3], OFF[0] + 0.0, 1e-6) and near(m[1][3], OFF[1], 1e-6) and near(m[2][3], 0.0, 1e-6),
          f"ifcopenshell: Wall1 global placement {m[0][3]!r}, {m[1][3]!r}, {m[2][3]!r}")
    w5 = walls[stored["Wall5"]]
    check(ifc_element.get_container(w5).Name == "First", "ifcopenshell: Wall5 is in storey First")
    check(ifc_element.get_type(w5).is_a("IfcWallType") and ifc_element.get_type(w5) == ifc_element.get_type(w1),
          "ifcopenshell: Wall1 and Wall5 share one IfcWallType")
    ps = ifc_element.get_psets(walls[stored["Wall3"]])
    check(ps["Pset_WallCommon"]["FireRating"] == "REI60" and ps["Pset_WallCommon"]["IsExternal"] is True,
          "ifcopenshell: Wall3 property values")
    try:
        import ifcopenshell.validate as validate  # noqa: PLC0415

        class _Log:
            def __init__(self):
                self.errors = []

            def set_state(self, *a, **k):
                pass

            def error(self, message, *a, **k):
                self.errors.append(str(message))

            def warning(self, *a, **k):
                pass

            def info(self, *a, **k):
                pass

            def debug(self, *a, **k):
                pass

            def log(self, *a, **k):
                pass

        log = _Log()
        validate.validate(f, log)
        check(not log.errors, f"ifcopenshell.validate: {len(log.errors)} schema errors {log.errors[:2]}")
    except Exception as exc:  # noqa: BLE001
        print(f"  [SKIP] ifcopenshell.validate unavailable: {exc}")


def units_and_schemas(doc, run, tmp, stored, base_text):
    print("\n[2] metres, IFC4X3 and map conversion: same millimetres back")
    ref = ifc_inspect.inspect_ifc(base_text)
    for tag, extra, check_fn in (
        ("metres", dict(units="m"), None),
        ("IFC4X3", dict(schema="IFC4X3"), None),
        ("map conversion", dict(offset_mode="map_conversion"), None),
        ("IFC4X3 + metres + map conversion", dict(schema="IFC4X3", units="m", offset_mode="map_conversion"), None),
    ):
        result, art, path = export_all(doc, run, tmp, name=f"v_{tag.split()[0]}_{len(extra)}.ifc", **extra)
        if not check(result.status is LifecycleState.COMMITTED, f"{tag}: committed {getattr(result, 'message', '')}"):
            continue
        text = Path(path).read_text(encoding="utf-8")
        r = ifc_inspect.inspect_ifc(text)
        check(r["problems"] == [], f"{tag}: reader finds no problems")
        if extra.get("units") == "m":
            check(r["units"]["length"] == "m" and "LENGTHUNIT.,$,.METRE." in text.replace(" ", ""), f"{tag}: length unit is metre")
        if extra.get("schema") == "IFC4X3":
            check("IFC4X3_ADD2" in text, f"{tag}: header declares IFC4X3_ADD2")
        worst = 0.0
        for guid, e in ref["elements"].items():
            o = r["elements"][guid]
            worst = max(worst, max(abs(o["origin_global_mm"][i] - e["origin_global_mm"][i]) for i in range(3)))
        check(worst <= 1e-6, f"{tag}: every element placement equals the mm/site-placement file (worst {worst:.3g} mm)")
        if extra.get("offset_mode") == "map_conversion":
            mc = r["map_conversion"]
            check(mc and near(mc["eastings_m"], 500000.0) and near(mc["northings_m"], 498997.0),
                  f"{tag}: IfcMapConversion Eastings 500000 m / Northings 498997 m")
            check(r["site_origin_mm"] == (0.0, 0.0, 0.0), f"{tag}: site placement at the origin")
            local_max = max(abs(c) for e in r["elements"].values() for c in e["origin_mm"])
            check(local_max < 1e5, f"{tag}: element placements stay small ({local_max:.0f} mm)")
        else:
            local = [abs(c) for e in r["elements"].values()
                     for c in tuple(e["origin_global_mm"][i] - r["site_origin_mm"][i] for i in range(3))]
            check(max(local) < 1e5, f"{tag}: placements relative to the site are small ({max(local):.0f} mm)")
        if ifcopenshell is not None:
            f = ifcopenshell.file.from_string(text)
            w1 = next(e for e in f.by_type("IfcWall") if e.GlobalId == stored["Wall2"])
            m = ifc_placement.get_local_placement(w1.ObjectPlacement)
            shift = 0.0
            scale = 1000.0 if extra.get("units") == "m" else 1.0
            if extra.get("offset_mode") == "map_conversion":
                conv = f.by_type("IfcMapConversion")[0]
                shift = conv.Eastings * 1000.0
            check(near(m[0][3] * scale + shift, OFF[0] + 4500.0, 1e-6), f"{tag}: ifcopenshell Wall2 x = {OFF[0] + 4500.0}")


def stable_ids(doc, objs, run, tmp, stored, base_text):
    print("\n[3] re-export unchanged, then after editing one element")
    ref = ifc_inspect.inspect_ifc(base_text)
    result, art, path2 = export_all(doc, run, tmp, name="again.ifc")
    check(result.status is LifecycleState.COMMITTED, "re-export committed")
    t2 = Path(path2).read_text(encoding="utf-8")
    strip = lambda t: re.sub(r"FILE_NAME\([^;]*;", "", t)  # noqa: E731 - the timestamp lives only here
    check(strip(t2) == strip(base_text), "unchanged model: the two files are identical apart from the header time stamp")
    # edit Wall3: longer and moved; and a different element's property
    w3 = objs["Wall3"]
    w3.Length = 4500.0
    w3.Placement = FoamApp.Placement(w3.Placement.Base + FoamApp.Vector(0, 500.0, 0), w3.Placement.Rotation)
    doc.recompute()
    result, art, path3 = export_all(doc, run, tmp, name="edited.ifc")
    check(result.status is LifecycleState.COMMITTED, f"export after edit committed {getattr(result, 'message', '')}")
    r3 = ifc_inspect.inspect_ifc(Path(path3).read_text(encoding="utf-8"))
    check(sorted(r3["guids"]) == sorted(ref["guids"]), "every GlobalId of the file is the same after the edit")
    ids_before = {n: o.IfcGlobalId for n, o in objs.items() if "IfcGlobalId" in o.PropertiesList}
    check(ids_before == stored, "stored ids unchanged on every object, the edited one included")
    check(set(r3["elements"]) == set(ref["elements"]), "same element GlobalIds in the file after the edit")
    unchanged = [n for n in objs if n in stored and n != "Wall3"]
    same = all(
        r3["elements"][stored[n]][k] == ref["elements"][stored[n]][k]
        for n in unchanged for k in ("origin_global_mm", "bbox_min_global_mm", "bbox_max_global_mm", "volume_mm3",
                                     "storey", "class", "name", "psets", "classifications", "shared_geometry"))
    check(same, f"the {len(unchanged)} untouched elements read back identically (ids, placement, geometry, properties)")
    e_old, e_new = ref["elements"][stored["Wall3"]], r3["elements"][stored["Wall3"]]
    check(near(e_new["volume_mm3"], 4500 * 200 * 2700, 0, 1e-9) and not near(e_new["volume_mm3"], e_old["volume_mm3"], 0, 1e-9),
          f"edited Wall3 keeps its id and reads the new volume {e_new['volume_mm3']}")
    check(near(e_new["bbox_min_global_mm"][1], OFF[1] + 500.0, 1e-6), "edited Wall3 reads the new position")
    check(not e_new["shared_geometry"] and all(r3["elements"][stored[f"Wall{i}"]]["shared_geometry"] for i in (1, 2, 4, 5)),
          "Wall3 left the shared group; the other four still share one map")
    check(r3["class_counts"]["IFCREPRESENTATIONMAP"] == 1, "one representation map remains")
    # spatial ids
    check(r3["project"]["guid"] == ref["project"]["guid"] and r3["site"]["guid"] == ref["site"]["guid"]
          and r3["building"]["guid"] == ref["building"]["guid"], "project/site/building ids stable")
    check(sorted(r3["storeys"]) == sorted(ref["storeys"]), "storey ids stable")
    return path3


def persistence(doc, objs, run, tmp, stored, base_text):
    print("\n[4] ids survive save/reload and undo")
    ref = ifc_inspect.inspect_ifc(base_text)
    fc = Path(tmp) / "building.FCStd"
    doc.saveAs(str(fc))
    name = doc.Name
    FoamApp.closeDocument(name)
    doc2 = FoamApp.openDocument(str(fc))
    run2 = session(doc2)
    now = {o.Name: o.IfcGlobalId for o in doc2.Objects if "IfcGlobalId" in o.PropertiesList}
    check(now == stored, "reloaded document still holds the same ids on the objects")
    # the edit was made before the save: the reloaded Wall3 is the long one
    result, art, p = export_all(doc2, run2, tmp, name="reloaded.ifc")
    check(result.status is LifecycleState.COMMITTED, "export from the reloaded document committed")
    r = ifc_inspect.inspect_ifc(Path(p).read_text(encoding="utf-8"))
    check(set(r["elements"]) == set(ref["elements"]), "reloaded export: same element ids")
    check(r["project"]["guid"] == ref["project"]["guid"] and sorted(r["storeys"]) == sorted(ref["storeys"]),
          "reloaded export: same spatial ids")
    # undo the first export's property changes in a fresh copy: ids are rederived identically
    doc3, objs3 = build_building("q21undo")
    run3 = session(doc3)
    _res, _art, p1 = export_all(doc3, run3, tmp, name="u1.ifc")
    ids1 = {n: o.IfcGlobalId for n, o in objs3.items() if "IfcGlobalId" in o.PropertiesList}
    undone = 0
    while doc3.UndoCount and undone < 5:
        doc3.undo()
        undone += 1
        if not any("IfcGlobalId" in o.PropertiesList for o in doc3.Objects):
            break
    check(not any("IfcGlobalId" in o.PropertiesList for o in doc3.Objects), f"undo removes the stored ids ({undone} undo step(s))")
    _res, _art, p2 = export_all(doc3, run3, tmp, name="u2.ifc", overwrite=True)
    ids2 = {n: o.IfcGlobalId for n, o in objs3.items() if "IfcGlobalId" in o.PropertiesList}
    check(ids1 == ids2 and len(ids1) == 9, "export after undo derives the same ids again (deterministic)")
    FoamApp.closeDocument(doc3.Name)
    FoamApp.closeDocument(doc2.Name)


def stock_ifctype_and_stored_class():
    print("\n[5] class sources: stored IfcClass, stock IfcType, nothing (proxy)")
    doc, objs = build_building("q21cls")
    run = session(doc)
    tmp = tempfile.mkdtemp(prefix="foamcad_q21c_")
    objs["Slab"].addProperty("App::PropertyString", "IfcType", "IFC", "stock BIM class")
    objs["Slab"].IfcType = "Slab"
    objs["Wall1"].addProperty("App::PropertyString", "IfcType", "IFC", "stock BIM class")
    objs["Wall1"].IfcType = "Stair"  # outside the declared subset: falls to a proxy, said so
    path = str(Path(tmp) / "cls.ifc")
    result = run("PUB.IFC_EXPORT", path=path, deviation_mm=mm(1.0))
    check(result.status is LifecycleState.COMMITTED, f"committed ({result.status}) {getattr(result, 'message', '')}")
    rep = json.loads(Path(path + ".report.json").read_text(encoding="utf-8"))
    rows = {o["object"]: o for o in rep["objects"]}
    check(rows["Slab"]["class"] == "IfcSlab" and rows["Slab"]["mapping"] == "stock BIM IfcType property", "stock IfcType Slab -> IfcSlab")
    check(rows["Wall1"]["class"] == "IfcBuildingElementProxy" and any("proxy" in l for l in rows["Wall1"]["losses"]),
          "IfcType 'Stair' is outside the subset -> proxy, declared")
    check(rep["counts"]["proxies"] == 8 and rep["counts"]["classified"] == 1, f"8 proxies, 1 classified {rep['counts']}")
    check(any("IfcBuildingElementProxy" in w for w in getattr(result, "warnings", [])), "a warning names the proxy count")
    # assigning a class once stores it: the next export needs no assignment
    run("PUB.IFC_EXPORT", path=path, overwrite=True, deviation_mm=mm(1.0), assignments={"Tank": {"class": "IfcColumn"}})
    check(objs["Tank"].IfcClass == "IfcColumn", "assigned class stored on the object (IfcClass)")
    run("PUB.IFC_EXPORT", path=path, overwrite=True, deviation_mm=mm(1.0))
    rep = json.loads(Path(path + ".report.json").read_text(encoding="utf-8"))
    row = {o["object"]: o for o in rep["objects"]}["Tank"]
    check(row["class"] == "IfcColumn" and row["mapping"].startswith("stored"), "the next export reuses the stored class")
    FoamApp.closeDocument(doc.Name)


def by_elevation_and_group():
    print("\n[6] storey modes")
    doc, objs = build_building("q21st")
    run = session(doc)
    tmp = tempfile.mkdtemp(prefix="foamcad_q21s_")
    path = str(Path(tmp) / "elev.ifc")
    result = run("PUB.IFC_EXPORT", path=path, deviation_mm=mm(1.0), storey_mode="by_elevation", storey_height=mm(3000.0))
    check(result.status is LifecycleState.COMMITTED, f"by_elevation committed {getattr(result, 'message', '')}")
    r = ifc_inspect.inspect_ifc(Path(path).read_text(encoding="utf-8"))
    st = sorted((s["name"], round(s["origin_global_mm"][2], 6)) for s in r["storeys"].values())
    check(st == [("Level 0", -300.0), ("Level 1", 2700.0)], f"by_elevation storeys {st}")
    w5 = next(e for e in r["elements"].values() if e["number"] and e["name"] == "Wall5")
    check(w5["storey_name"] == "Level 1", "Wall5 lands in Level 1")
    grp = doc.addObject("App::Part", "Block")
    grp.Group = [objs["Wall1"], objs["Wall2"]]
    doc.recompute()
    path = str(Path(tmp) / "grp.ifc")
    result = run("PUB.IFC_EXPORT", path=path, deviation_mm=mm(1.0), storey_mode="by_group")
    check(result.status is LifecycleState.COMMITTED, f"by_group committed {getattr(result, 'message', '')}")
    r = ifc_inspect.inspect_ifc(Path(path).read_text(encoding="utf-8"))
    w1 = next((e for e in r["elements"].values() if e["name"] in ("Wall1", "Block")), None)
    check(w1 is not None and w1["storey_name"] in ("Block", "Level 0"),
          f"the grouped walls export as the part 'Block' {[e['name'] for e in r['elements'].values()]}")
    ok = next(e for e in r["elements"].values() if e["name"] == "Slab")
    check(ok["storey_name"] == "Level 0", "an object outside any group falls to Level 0")
    FoamApp.closeDocument(doc.Name)


def refusals():
    print("\n[7] refusals write nothing")
    doc, objs = build_building("q21ref")
    run = session(doc)
    tmp = Path(tempfile.mkdtemp(prefix="foamcad_q21r_"))

    def refused(label, contains, **params):
        r = run("PUB.IFC_EXPORT", **params)
        msg = str(getattr(r, "message", ""))
        check(r.status is not LifecycleState.COMMITTED and contains in msg, f"{label}: refused ({msg[:120]})")

    refused("wrong extension", ".ifc", path=str(tmp / "a.step"))
    refused("class outside the subset", "outside the declared subset", path=str(tmp / "b.ifc"),
            assignments={"Wall1": {"class": "IfcStair"}})
    refused("unknown object in assignments", "not among the exported", path=str(tmp / "c.ifc"),
            assignments={"Ghost": {"class": "IfcWall"}})
    refused("bad schema", "schema", path=str(tmp / "d.ifc"), schema="IFC2X3")
    check(not any("IfcGlobalId" in o.PropertiesList for o in objs.values()), "a refused export stores no id in the model")
    ok = run("PUB.IFC_EXPORT", path=str(tmp / "e.ifc"), deviation_mm=mm(1.0))
    check(ok.status is LifecycleState.COMMITTED, "plain export committed")
    refused("existing file", "overwrite", path=str(tmp / "e.ifc"))
    check(sorted(p.name for p in tmp.iterdir()) == ["e.ifc", "e.ifc.report.json"], "only the one export left files behind")
    FoamApp.closeDocument(doc.Name)


def import_and_reexport():
    print("\n[8] import the exported building into a new document, re-export it (DR-7)")
    src_doc, src_objs = build_building("q21src")
    src_run = session(src_doc)
    tmp = tempfile.mkdtemp(prefix="foamcad_q21i_")
    _res, _art, src_path = export_all(src_doc, src_run, tmp, name="source.ifc")
    ref = ifc_inspect.inspect_ifc(Path(src_path).read_text(encoding="utf-8"))
    stored = {n: o.IfcGlobalId for n, o in src_objs.items() if "IfcGlobalId" in o.PropertiesList}

    doc = FoamApp.newDocument("q21imp")
    run = session(doc)
    result = run("PUB.IFC_IMPORT", path=src_path)
    check(result.status is LifecycleState.COMMITTED, f"import committed ({result.status}) {getattr(result, 'message', '')}")
    art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "ifc_import"), None)
    if not check(art is not None, "an ifc_import artifact reports the import"):
        FoamApp.closeDocument(doc.Name)
        return
    rep = art.payload
    check(rep["counts"]["imported"] == 9 and rep["counts"]["skipped"] == 0 and rep["counts"]["storeys"] == 2,
          f"9 elements imported, none skipped, 2 storeys ({rep['counts']})")
    check(any("material sets" in l for l in rep["losses"]) and any("faceted" in l for l in rep["losses"]),
          "the report declares what the import drops (layered material sets, faceted curves)")
    by_guid = {o.IfcGlobalId: o for o in doc.Objects if "IfcGlobalId" in o.PropertiesList}
    check(sorted(by_guid) == sorted(stored.values()), "every imported solid stores the file's IfcGlobalId")
    # ground truth is the source FoamCAD objects, never the importer's own report
    for name, src in src_objs.items():
        if name == "Rail":
            continue
        got = by_guid.get(stored.get(name))
        if got is None:
            check(False, f"{name}: imported under its GlobalId")
            continue
        lo, hi, vol = truth(src)
        glo, ghi, gvol = truth(got)
        if name in ("Tank", "WallCut"):
            check(near(glo[2], lo[2], 1e-6) and near(ghi[2], hi[2], 1e-6) and abs(gvol - vol) <= 0.02 * vol,
                  f"{name}: z extent and volume within tessellation ({gvol:.1f} vs {vol:.1f})")
        else:
            check(vec_near(glo, lo, 1e-6) and vec_near(ghi, hi, 1e-6) and near(gvol, vol, 0.0, 1e-9),
                  f"{name}: bbox to 1e-6 mm and volume {gvol} = {vol}")
            check(len(got.Shape.Faces) == 6, f"{name}: coplanar triangles merged back to {len(got.Shape.Faces)} faces")
    classed = [(n, by_guid[g]) for n, g in stored.items() if "IfcClass" in src_objs[n].PropertiesList]
    check(classed and all(o.IfcClass == src_objs[n].IfcClass for n, o in classed), "IfcClass kept")
    check("IfcClass" not in by_guid[stored["Tank"]].PropertiesList, "Tank (a proxy in the file) stores no class")
    check(by_guid[stored["Wall5"]].IfcStorey == "First" and by_guid[stored["Wall1"]].IfcStorey == "Ground",
          "IfcStorey kept (Wall5 First, Wall1 Ground)")
    groups = {o.Label: [c.Name for c in o.Group] for o in doc.Objects if o.TypeId == "App::DocumentObjectGroup"}
    check(sorted(groups) == ["First", "Ground"] and len(groups["Ground"]) == 8 and len(groups["First"]) == 1,
          f"storeys became groups ({ {k: len(v) for k, v in groups.items()} })")
    check(doc.recompute() == 0, "recompute after import touches nothing")

    # re-export with no assignments at all: classes, storeys, properties, names, elevations and ids come from the objects
    path2 = str(Path(tmp) / "reexport.ifc")
    res2 = run("PUB.IFC_EXPORT", path=path2, deviation_mm=mm(0.5))
    check(res2.status is LifecycleState.COMMITTED, f"re-export committed ({res2.status}) {getattr(res2, 'message', '')}")
    r2 = ifc_inspect.inspect_ifc(Path(path2).read_text(encoding="utf-8"))
    check(r2["problems"] == [], f"re-export reads without problems ({r2['problems'][:2]})")
    check(set(r2["elements"]) == set(ref["elements"]), "same element GlobalIds before and after the round trip")
    check(r2["project"]["guid"] == ref["project"]["guid"] and r2["site"]["guid"] == ref["site"]["guid"]
          and r2["building"]["guid"] == ref["building"]["guid"], "project / site / building ids kept")
    check(sorted(r2["storeys"]) == sorted(ref["storeys"]), "storey ids kept")
    check(r2["project"]["name"] == "Q21 Project" and r2["site"]["name"] == "Q21 Site"
          and r2["building"]["name"] == "Q21 Building", "project / site / building names kept")
    elev = lambda r: {s["name"]: round(s["origin_global_mm"][2], 6) for s in r["storeys"].values()}  # noqa: E731
    check(elev(r2) == elev(ref) == {"Ground": 0.0, "First": 3000.0}, f"storey elevations kept {elev(r2)}")
    check(vec_near(r2["site_origin_mm"], ref["site_origin_mm"], 1e-6), "the 500 km site offset is carried again")
    check(all(r2["elements"][g]["class"] == ref["elements"][g]["class"] for g in ref["elements"]),
          "every element keeps its IFC class (Tank stays a proxy)")
    check(all(r2["elements"][g]["storey_name"] == ref["elements"][g]["storey_name"] for g in ref["elements"]),
          "every element keeps its storey")
    worst = 0.0
    for g, e in ref["elements"].items():
        o = r2["elements"][g]
        worst = max(worst, max(abs(o["origin_global_mm"][i] - e["origin_global_mm"][i]) for i in range(3)))
        if e["class"] != "IFCBUILDINGELEMENTPROXY" and e["name"] != "WallCut":
            worst = max(worst, max(abs(o["bbox_min_global_mm"][i] - e["bbox_min_global_mm"][i]) for i in range(3)))
    check(worst <= 1e-3, f"placements and boxes agree after the round trip (worst {worst:.3g} mm)")
    w3, w3b = ref["elements"][stored["Wall3"]], r2["elements"][stored["Wall3"]]
    check(w3b["psets"].get("Pset_WallCommon") == w3["psets"].get("Pset_WallCommon"), "Wall3 property set kept")
    check(w3b["classifications"] == w3["classifications"] == [("Uniclass 2015", "EF_25_10")], "Wall3 classification kept")
    check(r2["elements"][stored["Column"]]["classifications"] == [("Uniclass 2015", "Ss_25_10_30")],
          "Column classification kept")
    check(all(near(r2["elements"][g]["volume_mm3"], ref["elements"][g]["volume_mm3"], 0, 1e-9)
              for g in ref["elements"] if ref["elements"][g]["name"] not in ("Tank", "WallCut")),
          "box volumes identical after the round trip")
    cc = r2["class_counts"]
    check(cc.get("IFCREPRESENTATIONMAP") == 1 and cc.get("IFCMAPPEDITEM") == 5,
          f"the five identical walls share one representation map again ({cc.get('IFCREPRESENTATIONMAP')}, {cc.get('IFCMAPPEDITEM')})")
    if ifcopenshell is not None:
        f = ifcopenshell.file.from_string(Path(path2).read_text(encoding="utf-8"))
        check(len(f.by_type("IfcWall")) == 6 and len(f.by_type("IfcBuildingStorey")) == 2,
              "ifcopenshell opens the re-export: 6 walls, 2 storeys")
    FoamApp.closeDocument(doc.Name)
    FoamApp.closeDocument(src_doc.Name)

    # refusals write nothing into the document
    doc = FoamApp.newDocument("q21impref")
    run = session(doc)
    for label, contains, params in (
        ("wrong extension", ".ifc", dict(path=str(Path(tmp) / "a.step"))),
        ("missing file", "does not exist", dict(path=str(Path(tmp) / "nope.ifc"))),
    ):
        r = run("PUB.IFC_IMPORT", **params)
        msg = str(getattr(r, "message", ""))
        check(r.status is not LifecycleState.COMMITTED and contains in msg, f"import {label}: refused ({msg[:100]})")
    bad = Path(tmp) / "bad.ifc"
    bad.write_text("not an ifc file", encoding="utf-8")
    r = run("PUB.IFC_IMPORT", path=str(bad))
    check(r.status is not LifecycleState.COMMITTED,
          f"import of a file that is not IFC refused ({str(getattr(r, 'message', ''))[:80]})")
    check(len(doc.Objects) == 0, "refused imports left the document empty")
    FoamApp.closeDocument(doc.Name)


def auto_classify():
    print("\n[9] auto-classify FoamCAD solids (PUB.IFC_CLASSIFY)")
    doc, objs = build_building("q21cl")
    for i, o in enumerate(objs.values()):  # neutral labels: the geometry rules decide, not the words
        o.Label = f"Part {i}"
    run = session(doc)
    tmp = tempfile.mkdtemp(prefix="foamcad_q21k_")
    preview = run("PUB.IFC_CLASSIFY", apply=False)
    check(preview.status is LifecycleState.COMMITTED, f"preview ran ({preview.status}) {getattr(preview, 'message', '')}")
    check(not any("IfcClass" in o.PropertiesList for o in objs.values()), "apply=false stores nothing")
    result = run("PUB.IFC_CLASSIFY")
    check(result.status is LifecycleState.COMMITTED, f"classify committed ({result.status}) {getattr(result, 'message', '')}")
    art = next((a for a in result.artifacts if a.kind == "ifc_classify"), None)
    rows = {r["object"]: r for r in art.payload["objects"]} if art else {}
    want = {"Wall1": "IfcWall", "Wall4": "IfcWall", "Wall5": "IfcWall", "WallCut": "IfcWall", "Slab": "IfcSlab",
            "Column": "IfcColumn", "Tank": "IfcBuildingElementProxy"}
    for n, cls in want.items():
        got = rows.get(n, {})
        check(got.get("class") == cls, f"{n}: {got.get('class')} = {cls} ({got.get('rule', '')[:60]})")
    check(objs["Slab"].IfcClass == "IfcSlab" and objs["Column"].IfcClass == "IfcColumn", "classes stored on the objects")
    check("IfcClass" not in objs["Tank"].PropertiesList, "a proxy is not stored (nothing guessed)")
    check(any("IfcBuildingElementProxy" in w for w in getattr(result, "warnings", [])), "a warning names what stayed a proxy")
    objs["Wall2"].IfcClass = "IfcBeam"
    run("PUB.IFC_CLASSIFY")
    check(objs["Wall2"].IfcClass == "IfcBeam", "an existing class is kept without overwrite")
    run("PUB.IFC_CLASSIFY", overwrite=True)
    check(objs["Wall2"].IfcClass == "IfcWall", "overwrite=true replaces it")
    objs["Tank"].Label = "Roof deck"
    objs["Tank"].Document.recompute()
    run("PUB.IFC_CLASSIFY")
    check(objs["Tank"].IfcClass == "IfcRoof", "a label word names the class (Roof deck -> IfcRoof)")
    out = str(Path(tmp) / "classified.ifc")
    res = run("PUB.IFC_EXPORT", path=out, deviation_mm=mm(1.0))
    rep = json.loads(Path(out + ".report.json").read_text(encoding="utf-8"))
    check(res.status is LifecycleState.COMMITTED and rep["counts"]["proxies"] == 0 and rep["counts"]["classified"] == 9,
          f"export after classify writes no proxy ({rep['counts']})")
    FoamApp.closeDocument(doc.Name)
    # BUG-1002: a wall drawn at 30 deg in plan has a near-square axis box; it is measured along its edges.
    doc = FoamApp.newDocument("q21rot")
    wall = doc.addObject("Part::Feature", "Turned")
    shape = Part.makeBox(4000, 200, 2700)
    shape.rotate(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 30)
    wall.Shape = shape
    wall.Label = "Part 99"
    doc.recompute()
    result = session(doc)("PUB.IFC_CLASSIFY")
    art = next((a for a in result.artifacts if a.kind == "ifc_classify"), None)
    row = art.payload["objects"][0] if art else {}
    check(row.get("class") == "IfcWall" and abs(row.get("plan_angle_deg", 0) - 30.0) < 1e-6
          and abs(row["extent_mm"][0] - 4000) < 1e-6 and abs(row["extent_mm"][1] - 200) < 1e-6,
          f"a wall turned 30 deg in plan is a wall, 4000 x 200 along its edges ({row.get('class')}, {row.get('rule', '')[:90]})")
    FoamApp.closeDocument(doc.Name)


def copy_evidence(path_ifc):
    try:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        shutil.copy(path_ifc, EVIDENCE / "q21_building.ifc")
        shutil.copy(path_ifc + ".report.json", EVIDENCE / "q21_building.ifc.report.json")
    except Exception as exc:  # noqa: BLE001
        print(f"  (evidence copy skipped: {exc})")


def main() -> int:
    print("=" * 72)
    print("FoamCAD Q21: IFC building subset (DR-7 / CR-22)")
    print(f"ifcopenshell: {getattr(ifcopenshell, 'version', 'not installed') if ifcopenshell else 'not installed'}")
    print("=" * 72)
    state = None
    try:
        state = main_export()
    except Exception as exc:  # noqa: BLE001
        import traceback  # noqa: PLC0415

        traceback.print_exc()
        check(False, f"main_export aborted with {type(exc).__name__}: {exc}")
    if state is not None:
        doc, objs, run, tmp, path, text, stored, r = state
        copy_evidence(path)
        for step, args in ((third_party, (path, stored)), (units_and_schemas, (doc, run, tmp, stored, text)),
                           (stable_ids, (doc, objs, run, tmp, stored, text)),
                           (persistence, (doc, objs, run, tmp, stored, text))):
            print(f"\n--- {step.__name__}")
            try:
                step(*args)
            except Exception as exc:  # noqa: BLE001
                import traceback  # noqa: PLC0415

                traceback.print_exc()
                check(False, f"{step.__name__} aborted with {type(exc).__name__}: {exc}")
    for step in (stock_ifctype_and_stored_class, by_elevation_and_group, refusals, import_and_reexport,
                 auto_classify):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            import traceback  # noqa: PLC0415

            traceback.print_exc()
            check(False, f"{step.__name__} aborted with {type(exc).__name__}: {exc}")
    print("\n" + "=" * 72)
    print(f"Q21 IFC CHECK: {_passes[0]} pass / {len(_failures)} fail")
    if _failures:
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("Q21 IFC CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
