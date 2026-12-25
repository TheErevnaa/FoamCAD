# SPDX-License-Identifier: LGPL-2.1-or-later
"""A fluid is out of date exactly when the bodies it came from changed after the extraction (F-16-16, F-11-12, F-11-6).

- Never by drawing, publishing, saving or opening: straight, tilted, bent and swept pipes, and a zone split from one.
- Whatever changed the bodies: an edit in place, a Pull or a hole that puts its result in a new body, a parameter, a
  suppressed feature, a configuration, a ring of holes that turned. The fluid follows, or it is named.
- Undo makes it fresh again.
- The package and the FoamMesh section say the same, name the fluid and the body, and the package in the saved file
  is marked as failed.
- Files of 1.1.6 and older, whose record holds a BoundBox.

Run: Distribution/run_checks.py --filter p38_fluid_current_check
"""
import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, ends, finish, is_main, mm, name_rest, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cfd import handlers  # noqa: E402
from foamcad.publish import foammesh_handoff  # noqa: E402


def tube(length=100, bore=15):
    return Part.makeCylinder(20, length).cut(Part.makeCylinder(bore, length))


def swept(path):
    """A pipe of radius 10, bore 8, along *path*, open at both ends."""
    wire = Part.Wire(path)
    start, along = path.valueAt(path.FirstParameter), path.tangentAt(path.FirstParameter)
    outer, inner = (wire.makePipeShell([Part.Wire(Part.makeCircle(r, start, along))], True, False) for r in (10, 8))
    return outer.cut(inner)


def pipes():
    arc = Part.Arc(V(0, 0, 0), V(60 * (1 - math.cos(0.7)), 0, 60 * math.sin(0.7)), V(60, 0, 60)).toShape()
    curve = Part.BSplineCurve()
    curve.interpolate([V(0, 0, 0), V(20, 5, 50), V(-10, 30, 110), V(30, 60, 160)])
    tilted = tube()
    tilted.Placement = FoamApp.Placement(V(5, 7, 9), FoamApp.Rotation(V(1, 2, 3), 33))
    return {"straight": tube(), "tilted": tilted, "bent": swept(arc), "swept": swept(curve.toShape())}


def stale(doc):
    return [row["object"] for row in handlers.stale_derived_objects(doc)]


def reopened(model):
    path = os.path.join(tempfile.mkdtemp(), "saved.foamcad")
    model.doc.saveAs(path)
    model.close()
    return FoamApp.openDocument(path)


def cap_all(model, wall="Src"):
    model.must("CFD.CAP_ALL_OPENINGS", walls=[wall])


def fresh():
    """Nothing but a change makes a fluid out of date"""
    for label, shape in pipes().items():
        model = Model("Fresh")
        source = model.feature("Src", shape)
        cap_all(model)
        doc = model.doc
        found = [stale(doc)]
        for deviation in (2.0, 0.05):
            source.Shape.tessellate(deviation)
            doc.Fluid.Shape.tessellate(deviation)
            found.append(stale(doc))
        model.run("PUB.VALIDATE_PACKAGE")
        found.append(stale(doc))
        doc.recompute(None, True)
        found.append(stale(doc))
        doc = reopened(model)
        found.append(stale(doc))
        doc.Src.Shape.tessellate(0.5)
        found.append(stale(doc))
        check("%s pipe: fresh when made, drawn, checked, recomputed, opened, drawn again" % label, not any(found), found)
        doc.Src.Placement = FoamApp.Placement(V(0.01, 0, 0), FoamApp.Rotation()) * doc.Src.Placement
        check("%s pipe moved by 0.01 mm: out of date" % label, stale(doc) == ["Fluid"], stale(doc))
        FoamApp.closeDocument(doc.Name)


def zone():
    """A zone split from a fluid"""
    model = Model("Zone")
    source = model.feature("Src", pipes()["swept"])
    cap_all(model)
    doc = model.doc
    model.must("CFD.ROTATING_REGION", fluid="Fluid", radius=mm(30), height=mm(20), base=[mm(0), mm(0), mm(70)])
    inside = next(o for o in doc.Objects if hasattr(o, handlers.ZONE_SPLIT_PROPERTY))
    fluid = inside.SplitFrom
    found = [stale(doc)]
    for obj in (source, fluid, inside):
        obj.Shape.tessellate(0.5)
    found.append(stale(doc))
    check("zone: fresh when made and drawn", not any(found), found)
    fluid.Shape = fluid.Shape.common(Part.makeBox(200, 200, 100, V(-100, -100, 0)))
    check("zone: its fluid changed: named", inside.Name in stale(doc), stale(doc))


def ring(angle):
    shape = tube()
    for i in range(6):
        hole = Part.makeCylinder(1, 20, V(12, 0, 50), V(1, 0, 0))
        hole.rotate(V(0, 0, 0), V(0, 0, 1), angle + 60 * i)
        shape = shape.cut(hole)
    return shape


def turned():
    """A ring of holes that turned: volume, area, box and centre stay"""
    recorded = handlers._shape_signature(ring(0))
    check("ring: the same shape", handlers._same_shape(ring(0), recorded))
    check("ring turned by 1 degree: another shape", not handlers._same_shape(ring(1), recorded))
    check("ring turned by 60 degrees: the same shape", handlers._same_shape(ring(60), recorded))


def right_or_named(label, model, volume):
    fluid = model.doc.getObject("Fluid")
    named = "Fluid" in stale(model.doc)
    is_right = abs(fluid.Shape.Volume - volume) < 1e-6 * volume
    check(label, is_right != named, "volume %.3f, the cavity %.3f, named: %s" % (fluid.Shape.Volume, volume, named))
    return named


def undone(label, model, volume):
    model.doc.undo()
    model.doc.recompute()
    fluid = model.doc.getObject("Fluid")
    check(label + ", undone: fresh", not stale(model.doc) and abs(fluid.Shape.Volume - volume) < 1e-6 * volume,
          (stale(model.doc), fluid.Shape.Volume))


def edits():
    """Whatever changes the body: the fluid follows or is named; undo makes it fresh"""
    caps = [{"centre": [0, 0, 0], "normal": [0, 0, -1], "radius": 15},
            {"centre": [0, 0, 100], "normal": [0, 0, 1], "radius": 15}]
    whole = math.pi * 225 * 100
    for how in ("caps", "cap all"):
        def tubed():
            model = Model("Edit")
            model.feature("Src", tube())
            if how == "caps":
                model.must("CFD.EXTRACT_INTERNAL", walls=["Src"], caps=caps)
            else:
                cap_all(model)
            return model

        model = tubed()
        model.must("DIRECT.PULL.PLANAR", base="Src", faces=ends(model.doc.Src, 100), distance=mm(60))
        right_or_named(how + ": Pull by 60", model, whole * 1.6)
        row = handlers.stale_derived_objects(model.doc)
        live = [o.Name for o in model.doc.Objects if o.Name not in ("Src", "Fluid") and getattr(o, "Shape", None)
                and o.Shape.Solids][-1]
        check(how + ": Pull: the text names the body that is there now", not row or live in row[0]["because"], row)
        undone(how + ": Pull", model, whole)

        model = tubed()
        model.must("CAD.HOLE", base="Src", diameter=mm(4), axis="X", position=(mm(0), mm(0), mm(50)), body=False)
        check(how + ": a hole in the wall opens the cavity: named", stale(model.doc) == ["Fluid"], stale(model.doc))
        undone(how + ": hole", model, whole)

        model = tubed()
        model.doc.openTransaction("in place")
        model.doc.Src.Shape = tube(100, 12)
        model.doc.commitTransaction()
        model.doc.recompute()
        check(how + ": changed in place: named", stale(model.doc) == ["Fluid"], stale(model.doc))
        undone(how + ": in place", model, whole)


def history():
    """A parameter, a suppressed feature and a configuration"""
    model = Model("History")
    doc = model.doc
    outer, inner = doc.addObject("Part::Cylinder", "Outer"), doc.addObject("Part::Cylinder", "Inner")
    outer.Radius, outer.Height, inner.Radius, inner.Height = 20, 100, 15, 100
    pipe = doc.addObject("Part::Cut", "Pipe")
    pipe.Base, pipe.Tool = outer, inner
    doc.recompute()
    rim = [i for i, e in enumerate(pipe.Shape.Edges, 1) if e.Closed and e.valueAt(0).z < 1
           and abs(e.Curve.Radius - 15) < 1e-6]
    model.must("CAD.FILLET", base="Pipe", edges=rim, radius=mm(3), name="Round")
    wall = next(o for o in doc.Objects if o.Label == "Round" or o.Name == "Round").Name

    def cavity():
        body = doc.getObject(wall).Shape
        return Part.makeCylinder(20, 100).cut(body).Volume

    model.must("CFD.EXTRACT_INTERNAL", walls=[wall], caps=[
        {"centre": [0, 0, 0], "normal": [0, 0, -1], "radius": 18},
        {"centre": [0, 0, 100], "normal": [0, 0, 1], "radius": 15}])
    first = cavity()
    right_or_named("control: extracted", model, first)
    model.must("PARAM.REGISTER", name="Bore", value=mm(15))
    model.must("PARAM.BIND.PROPERTY", parameter="bore", object="Inner", property="Radius")
    check("control: a parameter bound at its value changes nothing", not stale(doc), stale(doc))
    model.must("PARAM.REGENERATE", values={"bore": mm(12)})
    right_or_named("parameter", model, cavity())
    model.must("PARAM.REGENERATE", values={"bore": mm(15)})
    right_or_named("parameter set back", model, cavity())
    check("parameter set back: fresh", not stale(doc), stale(doc))
    model.must("CAD.FEATURE.SUPPRESS", object=wall, suppressed=True)
    right_or_named("suppressed", model, math.pi * 225 * 100)
    model.must("CAD.FEATURE.SUPPRESS", object=wall, suppressed=False)
    check("not suppressed any more: fresh", not stale(doc) and abs(doc.Fluid.Shape.Volume - first) < 1e-3, stale(doc))
    model.must("PARAM.CONFIG.ADD", name="Wide", values={"bore": mm(15)})
    model.must("PARAM.CONFIG.ADD", name="Narrow", values={"bore": mm(11)})
    model.must("PARAM.CONFIG.ACTIVATE", name="Narrow")
    right_or_named("configuration", model, cavity())
    model.must("PARAM.CONFIG.ACTIVATE", name="Wide")
    check("configuration set back: fresh", not stale(doc) and abs(doc.Fluid.Shape.Volume - first) < 1e-3, stale(doc))


def used_up():
    """A wall that another body had used up already when it was named is meant as it is"""
    model = Model("Used")
    model.feature("Src", tube())
    model.must("DIRECT.PULL.PLANAR", base="Src", faces=ends(model.doc.Src, 100), distance=mm(60))
    cap_all(model)
    check("fluid of the body below a Pull: fresh", not stale(model.doc), stale(model.doc))


def handed_over():
    """The package and the FoamMesh section say the same"""
    model = Model("Section")
    foammesh_handoff.install_observer()
    foammesh_handoff.remember_session(model.facade)
    source = model.feature("Src", tube())
    cap_all(model)
    name_rest(model, "Fluid")

    def saved():
        folder = Path(model.doc.TransientDir) / foammesh_handoff.SECTION_DIR
        record = json.loads((folder / foammesh_handoff.HANDOFF_FILE).read_text(encoding="utf-8"))
        return record["validation"], record["geometry"], [p.name for p in folder.rglob("*") if p.is_file()]

    model.doc.saveAs(os.path.join(tempfile.mkdtemp(), "section.foamcad"))
    found, geometry, _files = saved()
    check("fresh: the package in the file is good", found["status"] != "failed" and geometry, found)
    source.Shape = tube(100, 12)
    model.doc.recompute()
    text = handlers.stale_text(handlers.stale_derived_objects(model.doc)[0])
    check("the text names the fluid and the body", "Fluid" in text and "Src" in text, text)
    for command in ("PUB.PUBLISH_PACKAGE", "PUB.FOAMMESH_SECTION"):
        folder = tempfile.mkdtemp()
        result = model.run(command, output_dir=folder)
        check("%s refuses with that text and writes nothing" % command, not result.succeeded
              and text.split(". Next")[0] in result.message and not os.listdir(folder), result.message[:300])
    model.doc.save()
    found, geometry, files = saved()
    check("the package in the saved file is failed and holds no geometry", found["status"] == "failed" and not geometry
          and "STALE_FLUID" in [f["code"] for f in found["findings"]] and files == [foammesh_handoff.HANDOFF_FILE],
          (found, files))
    source.Shape = tube()
    model.doc.recompute()
    model.doc.save()
    found, geometry, _files = saved()
    check("set back: good again", found["status"] != "failed" and geometry, found)


def old_files():
    """A record of 1.1.6 holds a BoundBox, drawn or not"""
    for label, shape in pipes().items():
        model = Model("Old")
        source = model.feature("Src", shape)
        cap_all(model)
        fluid = model.doc.Fluid
        for state in ("not drawn", "drawn"):
            measured = source.Shape.copy(True, False)
            if state == "drawn":
                measured.tessellate(0.5)
            box = measured.BoundBox
            record = json.loads(fluid.FoamCADExtraction)
            record.pop("as_named", None)
            record["walls_signature"] = [["Src", round(measured.Volume, 6), round(measured.Area, 6),
                                          [box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax]]]
            fluid.FoamCADExtraction = json.dumps(record)
            check("%s pipe, old record, %s: fresh" % (label, state), not stale(model.doc),
                  (record["walls_signature"], str(source.Shape.optimalBoundingBox(False, False))))
        place = source.Placement
        source.Placement = FoamApp.Placement(V(0.5, 0, 0), FoamApp.Rotation()) * place
        check("%s pipe, old record, moved by 0.5 mm: named" % label, stale(model.doc) == ["Fluid"], stale(model.doc))
        model.close()


if is_main("p38_fluid_current_check"):
    watchdog(280)
    code = finish(fresh, zone, turned, edits, history, used_up, handed_over, old_files)
    sys.stdout.flush()
    os._exit(code)
