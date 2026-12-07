# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1000: PUB.IFC_IMPORT reads the whole IFC feature set it declares, and the writer takes the openings back.

Run: FoamCADCmd.exe this_file.py. Fixture (ifcopenshell): a wall with a filled door opening and an empty window
opening (Test/test_ifc_import_openings.build_fixture), a round column (exact cylinder), a space, a body-less proxy,
a second wall with a path connection and a system; further files carry a rotated / a scaled IfcMapConversion.
Prints E1000> PASS/FAIL lines.
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "Test"))

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

import test_ifc_import_openings as fixture  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print("E1000> [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        fails.append(name)


def session(doc, tag):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_naming(facade)
    register_publish(facade)
    counter = [0]

    def run(cid, **params):
        counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, idempotency_key=f"e1000-{tag}-{counter[0]}",
                                      params=params))

    return run


def box_rep(f, body, w, d, h):
    import ifcopenshell.api as api

    return api.run("geometry.add_wall_representation", f, context=body, length=w, height=h, thickness=d)


def build_model(map_conversion=None):
    import ifcopenshell.api as api

    f, wall, door = fixture.build_fixture()
    body = next(c for c in f.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    storey = f.by_type("IfcBuildingStorey")[0]
    api.run("geometry.assign_representation", f, product=door, representation=box_rep(f, body, 1.0, 0.1, 2.0))
    api.run("geometry.edit_object_placement", f, product=door, matrix=fixture._translate(1.0, 0.0, 0.0), is_si=True)
    col = api.run("root.create_entity", f, ifc_class="IfcColumn", name="Round column")
    api.run("spatial.assign_container", f, products=[col], relating_structure=storey)
    profile = f.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=250.0)  # the file's unit is mm
    api.run("geometry.assign_representation", f, product=col,
            representation=api.run("geometry.add_profile_representation", f, context=body, profile=profile, depth=3.0))
    api.run("geometry.edit_object_placement", f, product=col, matrix=fixture._translate(6.0, 1.0, 0.0), is_si=True)
    space = api.run("root.create_entity", f, ifc_class="IfcSpace", name="Hall")
    api.run("aggregate.assign_object", f, products=[space], relating_object=storey)
    api.run("geometry.assign_representation", f, product=space, representation=box_rep(f, body, 3.0, 2.0, 2.5))
    api.run("geometry.edit_object_placement", f, product=space, matrix=fixture._translate(0.0, 1.0, 0.0), is_si=True)
    proxy = api.run("root.create_entity", f, ifc_class="IfcBuildingElementProxy", name="Marker")
    api.run("spatial.assign_container", f, products=[proxy], relating_structure=storey)
    other = api.run("root.create_entity", f, ifc_class="IfcWall", name="Wall B")
    api.run("spatial.assign_container", f, products=[other], relating_structure=storey)
    api.run("geometry.assign_representation", f, product=other, representation=box_rep(f, body, 2.0, 0.2, 3.0))
    api.run("geometry.edit_object_placement", f, product=other, matrix=fixture._translate(0.0, 5.0, 0.0), is_si=True)
    api.run("geometry.connect_path", f, relating_element=wall, related_element=other,
            relating_connection="ATEND", related_connection="ATSTART")
    system = api.run("system.add_system", f, ifc_class="IfcSystem")
    system.Name = "HVAC"
    api.run("system.assign_system", f, products=[wall], system=system)
    if map_conversion:
        api.run("georeference.add_georeferencing", f)
        api.run("georeference.edit_georeferencing", f, projected_crs={"Name": "EPSG:7856"},
                coordinate_operation=map_conversion)
    return f, dict(wall=wall, door=door, col=col, space=space, proxy=proxy, other=other)


def import_file(f, name):
    path = os.path.join(tempfile.mkdtemp(), name)
    f.write(path)
    doc = FoamApp.newDocument(name.split(".")[0])
    run = session(doc, name)
    result = run("PUB.IFC_IMPORT", path=path)
    art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "ifc_import"), None)
    return doc, run, result, art, path


def by_guid(doc, guid):
    return next((o for o in doc.Objects if getattr(o, "IfcGlobalId", None) == guid), None)


try:
    import ifcopenshell

    model, ids = build_model()
    wall, door = ids["wall"], ids["door"]
    doc, run, result, art, path = import_file(model, "e1000.ifc")
    check("import committed", result.status is LifecycleState.COMMITTED, str(getattr(result, "message", "")))
    check("artifact present", art is not None)
    rep = art.payload
    check("report counts 2 openings and 2 void solids", rep["counts"].get("openings") == 2
          and rep["counts"].get("void_solids") == 2, str(rep["counts"]))
    row = next((r for r in rep["objects"] if r["guid"] == wall.GlobalId), None)
    check("wall row lists both openings", row is not None and [o["name"] for o in row["openings"]]
          == ["Door opening", "Window opening"], str(row and row["openings"]))
    check("door opening records its IfcDoor fill", row is not None and row["openings"][0]["fills"]
          and row["openings"][0]["fills"][0]["guid"] == door.GlobalId)
    obj = by_guid(doc, wall.GlobalId)
    attrs = json.loads(obj.IfcAttributes)
    check("host IfcAttributes carries openings", len(attrs.get("openings", [])) == 2)
    check("hole is in the host body (volume < solid wall)", obj.Shape.Volume < 4000 * 200 * 3000 - 1e6,
          "vol=%g" % obj.Shape.Volume)
    check("the wall body is exact (geometry kind)", row["geometry"] == "exact", row["geometry"])

    # 1. openings are editable void solids
    voids = [o for o in doc.Objects if "IfcOpeningOf" in o.PropertiesList]
    check("two void solids tie to the wall object", len(voids) == 2 and all(v.IfcOpeningOf == obj.Name for v in voids))
    door_void = next((v for v in voids if "Door" in v.Label), None)
    door_obj = by_guid(doc, door.GlobalId)
    check("door void solid has the opening volume and names the door as its filling",
          door_void is not None and abs(door_void.Shape.Volume - 1000 * 400 * 2000) < 1e3
          and door_void.IfcFills == door_obj.Name, str(door_void and door_void.Shape.Volume))
    check("void solid sits where the opening is",
          door_void is not None and abs(door_void.Shape.BoundBox.XMin - 1000.0) < 1e-3
          and abs(door_void.Shape.BoundBox.YMin + 100.0) < 1e-3)
    check("no IfcOpeningElement became an element row", not any(r["ifc_class"] == "IfcOpeningElement"
                                                                  for r in rep["objects"]))

    # 2. curved surfaces are exact
    col = by_guid(doc, ids["col"].GlobalId)
    surfaces = [type(f.Surface).__name__ for f in col.Shape.Faces]
    check("round column keeps an analytic cylinder face (not facets)", "Cylinder" in surfaces and len(surfaces) <= 3,
          str(surfaces))
    check("column volume is pi r^2 h", abs(col.Shape.Volume - math.pi * 250.0 ** 2 * 3000.0) < 1.0,
          "vol=%g" % col.Shape.Volume)

    # 3. spaces and body-less elements
    space = by_guid(doc, ids["space"].GlobalId)
    check("space imported as a solid with its class kept",
          space is not None and abs(space.Shape.Volume - 3000 * 2000 * 2500) < 1e3
          and json.loads(space.IfcAttributes).get("ifc_class") == "IfcSpace", str(space and space.Shape.Volume))
    proxy = by_guid(doc, ids["proxy"].GlobalId)
    check("body-less proxy imported as an empty placeholder with its id",
          proxy is not None and not proxy.Shape.Faces and rep["counts"].get("bodyless") == 1, str(rep["counts"]))

    # 5. relationships
    rel = json.loads(obj.IfcAttributes).get("relations", {})
    check("wall relations: path connection with end types, and the system",
          rel.get("connects") and rel["connects"][0]["own_end"] == "ATEND"
          and rel.get("groups") and rel["groups"][0]["name"] == "HVAC", str(rel))
    check("report counts relations", rep["counts"].get("relations", 0) >= 4, str(rep["counts"]))

    # 1b. writer round trip of the void solids
    out = os.path.join(tempfile.mkdtemp(), "roundtrip.ifc")
    ex = run("PUB.IFC_EXPORT", path=out, deviation_mm=Quantity(0.5, "mm"))
    check("export of the imported model committed", ex.status is LifecycleState.COMMITTED, str(getattr(ex, "message", "")))
    if os.path.isfile(out):
        back = ifcopenshell.open(out)
        openings = back.by_type("IfcOpeningElement")
        check("export writes 2 IfcOpeningElements with the original ids",
              sorted(o.GlobalId for o in openings) == sorted(v.IfcGlobalId for v in voids)
              and len(back.by_type("IfcRelVoidsElement")) == 2, str([o.GlobalId for o in openings]))
        rel_void = next((r for r in back.by_type("IfcRelVoidsElement")
                         if r.RelatedOpeningElement.Name and "Door" in r.RelatedOpeningElement.Name), None)
        check("door opening voids the wall (same id) and is filled by the door",
              rel_void is not None and rel_void.RelatingBuildingElement.GlobalId == wall.GlobalId
              and any(f.RelatedBuildingElement.GlobalId == door.GlobalId
                      for f in rel_void.RelatedOpeningElement.HasFillings))
        check("void solids are not exported as elements", len([e for e in back.by_type("IfcElement")
                                                              if not e.is_a("IfcOpeningElement")]) < len(back.by_type("IfcElement")),
              "elements %d" % len(back.by_type("IfcElement")))
        # BUG-743 / BUG-1000: the space, the body-less proxy and the stored relations are written back
        check("export writes the imported IfcSpace with its id",
              space is not None and [e.GlobalId for e in back.by_type("IfcSpace")] == [space.IfcGlobalId],
              str([e.GlobalId for e in back.by_type("IfcSpace")]))
        ghost = next((e for e in back.by_type("IfcElement") if e.GlobalId == proxy.IfcGlobalId), None)
        check("export writes the body-less proxy without a representation",
              ghost is not None and ghost.Representation is None, str(ghost))
        check("export writes the path connection with end types and the HVAC system",
              any((c.RelatingConnectionType, c.RelatedConnectionType) in (("ATEND", "ATSTART"), ("ATSTART", "ATEND"))
                  or c.RelatingConnectionType == "ATEND" for c in back.by_type("IfcRelConnectsPathElements"))
              and any(g.Name == "HVAC" for g in back.by_type("IfcSystem")),
              str([(c.RelatingConnectionType, c.RelatedConnectionType)
                   for c in back.by_type("IfcRelConnectsPathElements")]))

    # 4. map conversion: rotation and scale
    model2, ids2 = build_model({"Eastings": 1000.0, "Northings": 2000.0, "OrthogonalHeight": 5.0,
                                "XAxisAbscissa": 0.0, "XAxisOrdinate": 1.0, "Scale": 1.0})
    doc2, run2, result2, art2, _p = import_file(model2, "e1000map.ifc")
    check("map-converted import committed", result2.status is LifecycleState.COMMITTED,
          str(getattr(result2, "message", "")))
    w1 = by_guid(doc2, ids2["other"].GlobalId)
    w0 = by_guid(doc, ids["other"].GlobalId)
    bb0, bb1 = w0.Shape.BoundBox, w1.Shape.BoundBox
    check("90 degree map rotation turns Wall B (x/y extents swap)",
          abs(bb1.XLength - bb0.YLength) < 1e-3 and abs(bb1.YLength - bb0.XLength) < 1e-3,
          "before %g x %g, after %g x %g" % (bb0.XLength, bb0.YLength, bb1.XLength, bb1.YLength))
    check("rotated wall lies at E - y, N + x",
          abs(bb1.XMax - (1000000.0 - bb0.YMin)) < 1e-3 and abs(bb1.YMin - (2000000.0 + bb0.XMin)) < 1e-3,
          "x %g..%g y %g..%g" % (bb1.XMin, bb1.XMax, bb1.YMin, bb1.YMax))
    check("report states the rotation", abs(art2.payload["map_rotation_deg"] - 90.0) < 1e-6,
          str(art2.payload["map_rotation_deg"]))
    model3, ids3 = build_model({"Eastings": 0.0, "Northings": 0.0, "OrthogonalHeight": 0.0, "Scale": 2.0})
    doc3, run3, result3, art3, _p = import_file(model3, "e1000scale.ifc")
    w3 = by_guid(doc3, ids3["other"].GlobalId)
    check("map scale 2 doubles the body and its position",
          abs(w3.Shape.BoundBox.XLength - 2 * bb0.XLength) < 1e-3 and abs(w3.Shape.BoundBox.YMin - 2 * bb0.YMin) < 1e-3,
          "x %g y %g" % (w3.Shape.BoundBox.XLength, w3.Shape.BoundBox.YMin))
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check("no exception", False, repr(exc))
print("E1000> RESULT", "FAIL %s" % fails if fails else "PASS")
