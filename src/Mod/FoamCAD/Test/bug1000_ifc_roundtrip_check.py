# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1000: an IFC file survives PUB.IFC_IMPORT -> PUB.IFC_EXPORT -> PUB.IFC_IMPORT with its ids.

Run: FoamCADCmd.exe this_file.py (or run_checks --filter bug1000_ifc_roundtrip). Prints RT1000> PASS/FAIL lines.

Fixture (ifcopenshell, built here): the wall with a filled door opening and an empty window opening of
Test/test_ifc_import_openings.build_fixture, plus Wall B (path connection ATEND/ATSTART), a round column, a
space (aggregated under the storey) with a space boundary to Wall A, a body-less IfcBuildingElementPart
aggregated into Wall A, a body-less sensor nested under the column, an IfcRelConnectsElements between the
column and Wall B, a plaster IfcCovering on Wall B, the HVAC IfcSystem (Wall A, Wall B) and an IfcZone (the
space).

Compared, original file O against the export E1 of its import, then the import of E1 against the first:
* every product id (elements, the space, the openings) and its class (BuildingElementPart -> proxy, declared);
* every non-containment relation of every product (other end, end types, boundary types) and the GlobalId of
  every relationship entity (aggregation, nesting, connections, group assignment, coverings, space
  boundaries, voids, fills), and the group entities' ids and classes;
* no void solid is written as an element, the wall body is written uncut (its openings cut it);
* E1 passes ifcopenshell.validate; the second import counts equal the first; a second export E2 writes the
  same ids as E1; exporting only the wall (``objects``) still writes its openings with their ids.
"""
from __future__ import annotations

import json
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

TAG = "RT1000>"
fails = []
RELATIONS = ("IfcRelAggregates", "IfcRelNests", "IfcRelConnectsElements", "IfcRelConnectsPathElements",
             "IfcRelAssignsToGroup", "IfcRelCoversBldgElements", "IfcRelSpaceBoundary", "IfcRelVoidsElement",
             "IfcRelFillsElement")
#: Declared class change on export: a class outside the subset is written as a proxy.
MAPPED = {"IfcBuildingElementPart": "IfcBuildingElementProxy"}


def check(name, ok, detail=""):
    print("%s [%s] %s %s" % (TAG, "PASS" if ok else "FAIL", name, detail))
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
                                      expected_revision=graph.head, idempotency_key=f"rt1000-{tag}-{counter[0]}",
                                      params=params))

    return run


def build_model():
    import ifcopenshell.api as api

    f, wall, door = fixture.build_fixture()
    body = next(c for c in f.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    storey = f.by_type("IfcBuildingStorey")[0]

    def box(product, w, d, h, x, y, z):
        api.run("geometry.assign_representation", f, product=product, representation=api.run(
            "geometry.add_wall_representation", f, context=body, length=w, height=h, thickness=d))
        api.run("geometry.edit_object_placement", f, product=product, matrix=fixture._translate(x, y, z), is_si=True)

    def element(cls, name, contained=True):
        e = api.run("root.create_entity", f, ifc_class=cls, name=name)
        if contained:
            api.run("spatial.assign_container", f, products=[e], relating_structure=storey)
        return e

    box(door, 1.0, 0.1, 2.0, 1.0, 0.0, 0.0)
    other = element("IfcWall", "Wall B")
    box(other, 2.0, 0.2, 3.0, 0.0, 5.0, 0.0)
    api.run("geometry.connect_path", f, relating_element=wall, related_element=other,
            relating_connection="ATEND", related_connection="ATSTART")
    col = element("IfcColumn", "Round column")
    profile = f.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=250.0)
    api.run("geometry.assign_representation", f, product=col,
            representation=api.run("geometry.add_profile_representation", f, context=body, profile=profile, depth=3.0))
    api.run("geometry.edit_object_placement", f, product=col, matrix=fixture._translate(6.0, 1.0, 0.0), is_si=True)
    space = element("IfcSpace", "Hall", contained=False)
    api.run("aggregate.assign_object", f, products=[space], relating_object=storey)
    box(space, 3.0, 2.0, 2.5, 0.0, 1.0, 0.0)
    part = element("IfcBuildingElementPart", "Layer", contained=False)
    api.run("aggregate.assign_object", f, products=[part], relating_object=wall)
    sensor = element("IfcBuildingElementProxy", "Sensor", contained=False)
    api.run("nest.assign_object", f, related_objects=[sensor], relating_object=col)
    plaster = element("IfcCovering", "Plaster")
    box(plaster, 2.0, 0.01, 3.0, 0.0, 5.2, 0.0)
    guid = ifcopenshell_guid()
    f.createIfcRelCoversBldgElements(guid(), None, None, None, other, [plaster])
    f.createIfcRelConnectsElements(guid(), None, None, None, None, col, other)
    f.createIfcRelSpaceBoundary(guid(), None, "Hall boundary", None, space, wall, None, "PHYSICAL", "INTERNAL")
    system = api.run("system.add_system", f, ifc_class="IfcSystem")
    system.Name = "HVAC"
    api.run("system.assign_system", f, products=[wall, other], system=system)
    zone = api.run("root.create_entity", f, ifc_class="IfcZone", name="Zone A")
    api.run("group.assign_group", f, products=[space], group=zone)
    return f, dict(wall=wall, door=door, other=other, col=col, space=space, part=part, sensor=sensor,
                   plaster=plaster, system=system, zone=zone)


def ifcopenshell_guid():
    import ifcopenshell.guid

    return ifcopenshell.guid.new


def products(f):
    return {p.GlobalId: p.is_a() for p in f.by_type("IfcProduct")
            if not p.is_a("IfcSpatialStructureElement") or p.is_a("IfcSpace")}


def relation_ids(f):
    return {r.GlobalId: r.is_a() for cls in RELATIONS for r in f.by_type(cls)
            if not (r.is_a("IfcRelAggregates") and r.RelatingObject.is_a() in ("IfcProject", "IfcSite", "IfcBuilding"))}


def relation_sets(f):
    from foamcad.publish import ifc_import as I  # noqa: PLC0415

    out = {}
    for p in f.by_type("IfcProduct"):
        if p.is_a("IfcSpatialStructureElement") and not p.is_a("IfcSpace"):
            continue
        for key, records in I.read_relations(p).items():
            for r in records:
                if r["class"] in ("IfcBuildingStorey", "IfcBuilding", "IfcSite"):
                    continue
                out.setdefault(p.GlobalId, set()).add((key, r["guid"], r.get("rel"), r.get("own_end"),
                                                       r.get("other_end"), r.get("physical"), r.get("internal")))
    return out


def import_file(path, tag):
    doc = FoamApp.newDocument(tag)
    run = session(doc, tag)
    result = run("PUB.IFC_IMPORT", path=path)
    art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "ifc_import"), None)
    return doc, run, result, art


def raw_volume(f, guid):
    """Body volume of a product as the file states it, openings not subtracted (mm3)."""
    import ifcopenshell.geom as geom  # noqa: PLC0415
    import numpy  # noqa: PLC0415

    settings = geom.settings()
    settings.set("disable-opening-subtractions", True)
    shape = geom.create_shape(settings, f.by_guid(guid))
    v = numpy.array(shape.geometry.verts).reshape(-1, 3)
    t = numpy.array(shape.geometry.faces).reshape(-1, 3)
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    return abs(float(numpy.einsum("ij,ij->i", a, numpy.cross(b, c)).sum()) / 6.0) * 1e9


try:
    import ifcopenshell
    import ifcopenshell.validate

    tmp = tempfile.mkdtemp(prefix="rt1000_")
    model, ids = build_model()
    original = os.path.join(tmp, "original.ifc")
    model.write(original)
    O = ifcopenshell.open(original)

    doc1, run1, res1, art1 = import_file(original, "RT1000a")
    check("first import committed", res1.status is LifecycleState.COMMITTED, str(getattr(res1, "message", "")))
    c1 = art1.payload["counts"]
    e1_path = os.path.join(tmp, "export1.ifc")
    ex1 = run1("PUB.IFC_EXPORT", path=e1_path, deviation_mm=Quantity(0.5, "mm"))
    check("first export committed", ex1.status is LifecycleState.COMMITTED, str(getattr(ex1, "message", "")))
    E1 = ifcopenshell.open(e1_path)

    po, pe = products(O), products(E1)
    check("every product id is written back", sorted(po) == sorted(pe),
          "missing %s extra %s" % (sorted(set(po) - set(pe)), sorted(set(pe) - set(po))))
    wrong = {g: (po[g], pe.get(g)) for g in po if pe.get(g) != MAPPED.get(po[g], po[g])}
    check("every product keeps its class (part -> proxy declared)", not wrong, str(wrong))
    ro, re1 = relation_ids(O), relation_ids(E1)
    check("relationship count per class is the same",
          sorted(ro.values()) == sorted(re1.values()), "O %s E1 %s" % (sorted(ro.values()), sorted(re1.values())))
    check("every relationship keeps its GlobalId", sorted(ro) == sorted(re1),
          "missing %s" % sorted((g, ro[g]) for g in set(ro) - set(re1)))
    so, se = relation_sets(O), relation_sets(E1)
    diff = {g: (sorted(so.get(g, ())), sorted(se.get(g, ()))) for g in set(so) | set(se) if so.get(g) != se.get(g)}
    check("every product's relations are the same (ends, end types, boundary types, ids)", not diff,
          json.dumps(diff, default=str)[:1500])
    go = sorted((g.GlobalId, g.is_a(), g.Name) for g in O.by_type("IfcGroup"))
    ge = sorted((g.GlobalId, g.is_a(), g.Name) for g in E1.by_type("IfcGroup"))
    check("groups keep id, class and name (IfcSystem, IfcZone)", go == ge, "O %s E1 %s" % (go, ge))
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(E1, logger)
    errors = [s for s in logger.statements if s.get("level") == "error"]
    check("export passes ifcopenshell.validate", not errors, str([str(s.get("message")) + " " + str(s.get("instance"))[:120]
                                                               for s in errors[:5]]))
    n_elem = lambda f: len([e for e in f.by_type("IfcElement") if not e.is_a("IfcOpeningElement")])  # noqa: E731
    check("no void solid is written as an element", n_elem(E1) == n_elem(O), "O %d E1 %d" % (n_elem(O), n_elem(E1)))
    check("two openings, as IfcOpeningElement only", sorted(o.GlobalId for o in E1.by_type("IfcOpeningElement"))
          == sorted(o.GlobalId for o in O.by_type("IfcOpeningElement")))
    wall_guid = ids["wall"].GlobalId
    vo, ve = raw_volume(O, wall_guid), raw_volume(E1, wall_guid)
    check("the wall body is written uncut (the openings cut it)", abs(vo - ve) < 1e-3 * vo,
          "original %.6g mm3, export %.6g mm3" % (vo, ve))

    doc2, run2, res2, art2 = import_file(e1_path, "RT1000b")
    check("re-import committed", res2.status is LifecycleState.COMMITTED, str(getattr(res2, "message", "")))
    c2 = art2.payload["counts"]
    keys = ("imported", "skipped", "storeys", "openings", "void_solids", "bodyless", "relations")
    check("re-import counts equal the first import", all(c1[k] == c2[k] for k in keys),
          "first %s second %s" % ({k: c1[k] for k in keys}, {k: c2[k] for k in keys}))
    g1 = sorted(r["guid"] for r in art1.payload["objects"])
    g2 = sorted(r["guid"] for r in art2.payload["objects"])
    check("re-import object ids equal the first import", g1 == g2)
    e2_path = os.path.join(tmp, "export2.ifc")
    ex2 = run2("PUB.IFC_EXPORT", path=e2_path, deviation_mm=Quantity(0.5, "mm"))
    check("second export committed", ex2.status is LifecycleState.COMMITTED, str(getattr(ex2, "message", "")))
    E2 = ifcopenshell.open(e2_path)
    check("second export writes the same product and relationship ids",
          sorted(products(E2)) == sorted(pe) and sorted(relation_ids(E2)) == sorted(re1),
          "products %d/%d relations %d/%d" % (len(products(E2)), len(pe), len(relation_ids(E2)), len(re1)))

    wall_obj = next(o for o in doc1.Objects if getattr(o, "IfcGlobalId", None) == wall_guid)
    door_obj = next(o for o in doc1.Objects if getattr(o, "IfcGlobalId", None) == ids["door"].GlobalId)
    e3_path = os.path.join(tmp, "only_wall.ifc")
    ex3 = run1("PUB.IFC_EXPORT", path=e3_path, objects=[wall_obj.Name, door_obj.Name],
               deviation_mm=Quantity(0.5, "mm"), persist=False)
    check("export of only the wall and door committed", ex3.status is LifecycleState.COMMITTED,
          str(getattr(ex3, "message", "")))
    E3 = ifcopenshell.open(e3_path)
    voids_o = sorted((r.GlobalId, r.RelatedOpeningElement.GlobalId) for r in O.by_type("IfcRelVoidsElement"))
    voids_3 = sorted((r.GlobalId, r.RelatedOpeningElement.GlobalId) for r in E3.by_type("IfcRelVoidsElement"))
    check("exporting only the wall still writes its openings with their ids", voids_o == voids_3,
          "O %s E3 %s" % (voids_o, voids_3))
    check("and the door fills its opening with the original fill id",
          sorted(r.GlobalId for r in E3.by_type("IfcRelFillsElement"))
          == sorted(r.GlobalId for r in O.by_type("IfcRelFillsElement")))
    for d in (doc1, doc2):
        FoamApp.closeDocument(d.Name)
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check("no exception", False, repr(exc))
print(TAG, "RESULT", "FAIL %s" % fails if fails else "PASS")
