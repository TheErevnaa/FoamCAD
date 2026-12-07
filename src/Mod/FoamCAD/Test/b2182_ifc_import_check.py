"""BUG-2182: stock importIFC.insert must run on ifcopenshell 0.8.x.

Run: FoamCADCmd.exe this_file.py  (needs the foamcad-src env, see CLAUDE.md).
Writes an IFC wall with ifcopenshell, imports it with the stock importer and
requires at least one object with a non-null Shape. Prints B2182> PASS/FAIL.
"""
import os
import tempfile

import FoamApp as App

fails = []


def check(name, ok, detail=""):
    print("B2182> [%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))
    if not ok:
        fails.append(name)


try:
    import ifcopenshell
    import ifcopenshell.api

    f = ifcopenshell.api.run("project.create_file")
    proj = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcProject", name="P")
    ifcopenshell.api.run("unit.assign_unit", f)
    ctx = ifcopenshell.api.run("context.add_context", f, context_type="Model")
    body = ifcopenshell.api.run(
        "context.add_context", f, context_type="Model", context_identifier="Body",
        target_view="MODEL_VIEW", parent=ctx)
    site = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcSite", name="S")
    bld = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcBuilding", name="B")
    ifcopenshell.api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
    ifcopenshell.api.run("aggregate.assign_object", f, products=[bld], relating_object=site)
    wall = ifcopenshell.api.run("root.create_entity", f, ifc_class="IfcWall", name="W1")
    ifcopenshell.api.run("spatial.assign_container", f, products=[wall], relating_structure=bld)
    rep = ifcopenshell.api.run(
        "geometry.add_wall_representation", f, context=body, length=4.0, height=3.0, thickness=0.2)
    ifcopenshell.api.run("geometry.assign_representation", f, product=wall, representation=rep)
    path = os.path.join(tempfile.mkdtemp(), "b2182.ifc")
    f.write(path)
    check("fixture written", os.path.isfile(path))

    from importers import importIFC
    importIFC.insert(path, "B2182")
    doc = App.ActiveDocument
    shaped = [o for o in doc.Objects
              if hasattr(o, "Shape") and not o.Shape.isNull() and o.Shape.Volume > 1.0]
    check("import produced shaped objects", len(shaped) >= 1,
          "objects=%d shaped=%d" % (len(doc.Objects), len(shaped)))
    if shaped:
        vol = max(o.Shape.Volume for o in shaped)
        check("wall volume ~ 4*3*0.2 m3 in mm3", abs(vol - 4.0 * 3.0 * 0.2 * 1e9) < 1e7, "vol=%g" % vol)
except Exception as exc:  # noqa
    import traceback
    traceback.print_exc()
    check("no exception", False, repr(exc))
print("B2182> RESULT", "FAIL %s" % fails if fails else "PASS")
