# SPDX-License-Identifier: LGPL-2.1-or-later
"""A fluid never passes for current when its source changed, nor for out of date when it did not.

- F-11-12: fluids of caps=, openings= and Cap All after Pull and Move Face on the source: each follows the edit or is
  reported, also after undo, redo, saving and opening.
- F-16-16: drawing (tessellating) or saving does not make a fluid out of date; publishing it is not refused.
- F-11-6: the FoamMesh section names a fluid that is older than its walls, and does not say "passed".
- F-11-9, F-11-10: Cap All a second time; a cap whose normal points inward.

A row accepts both cures: the fluid follows, or it is in the list of bodies that are out of date.
Run: Distribution/run_checks.py --filter p38_stale_fluid_check
"""
import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, ends, finish, handoff, is_main, mm, name_rest, payloads, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cfd import handlers  # noqa: E402


def tube(length, bore=15):
    return Part.makeCylinder(20, length).cut(Part.makeCylinder(bore, length))


def stale(doc):
    return [row["object"] for row in handlers.stale_derived_objects(doc)]


def span(shape):
    """Lowest and highest z of the geometry itself; BoundBox moves with the display mesh."""
    box = shape.optimalBoundingBox(False, False)
    return round(box.ZMin, 2) + 0.0, round(box.ZMax, 2) + 0.0


def caps(model):
    model.must("CFD.EXTRACT_INTERNAL", walls=["Src"], caps=[
        {"centre": [0, 0, 0], "normal": [0, 0, -1], "radius": 15},
        {"centre": [0, 0, 100], "normal": [0, 0, 1], "radius": 15}])


def openings(model):
    source = model.doc.Src
    model.must("CFD.EXTRACT_INTERNAL", walls=["Src"], openings=["Src.Face%d" % i for i in ends(source, 0) + ends(source, 100)])


def cap_all(model):
    model.must("CFD.CAP_ALL_OPENINGS", walls=["Src"])


def fluid(doc):
    return doc.getObject("Fluid")


EDITS = {
    "Pull by 60": lambda m: m.must("DIRECT.PULL.PLANAR", base="Src", faces=ends(m.doc.Src, 100), distance=mm(60)),
    "Move Face by 60": lambda m: m.must("DIRECT.MOVE.FACE", base="Src", faces=ends(m.doc.Src, 100), distance=mm(60)),
}


def right_or_named(label, doc, length):
    """The fluid fills the bore over `length`, or the check names it; and a right one is not named."""
    found, named = span(fluid(doc).Shape), "Fluid" in stale(doc)
    is_right = found == (0.0, float(length))
    check(label, is_right != named, "the fluid is z %g..%g, the bore 0..%g, named out of date: %s" % (*found, length, named))


def fluids():
    """F-11-12 fluids after an edit of their source"""
    for make in (caps, openings, cap_all):
        for name, edit in EDITS.items():
            label = "F-11-12 %s, %s" % (make.__name__, name)
            model = Model("Fluid")
            model.feature("Src", tube(100))
            make(model)
            name_rest(model, "Fluid")
            doc = model.doc
            check("control: %s, fresh" % label, span(fluid(doc).Shape) == (0, 100) and not stale(doc), stale(doc))
            edit(model)
            right_or_named(label, doc, 160)
            result, section = handoff(model)
            findings = section.get("validation", {}).get("findings", [])
            named = any("STALE_FLUID" in row["code"] for row in findings) or "out of date" in str(result.message)
            check(label + ": the section is right or names it", span(fluid(doc).Shape) == (0, 160) or named,
                  (str(result.message)[:200], [row["code"] for row in findings]))
            doc.undo()
            doc.recompute()
            right_or_named(label + ", undone", doc, 100)
            doc.redo()
            doc.recompute()
            right_or_named(label + ", redone", doc, 160)
            path = os.path.join(tempfile.mkdtemp(), "saved.foamcad")
            doc.saveAs(path)
            model.close()
            doc = FoamApp.openDocument(path)
            right_or_named(label + ", saved and opened", doc, 160)
            FoamApp.closeDocument(doc.Name)


def not_stale():
    """F-16-16 drawing or saving is no change"""
    tilted = FoamApp.Placement(V(5, 7, 9), FoamApp.Rotation(V(1, 2, 3), 33))
    for label, place in (("straight", FoamApp.Placement()), ("tilted", tilted)):
        model = Model("Drawn")
        shape = tube(100)
        shape.Placement = place
        source = model.feature("Src", shape)
        cap_all(model)
        doc = model.doc
        check("control: %s fluid, fresh" % label, not stale(doc), stale(doc))
        for deviation in (1.0, 0.01):
            source.Shape.tessellate(deviation)
            check("F-16-16 %s fluid, source drawn at %g mm" % (label, deviation), not stale(doc), stale(doc))
        path = os.path.join(tempfile.mkdtemp(), "saved.foamcad")
        doc.saveAs(path)
        model.close()
        doc = FoamApp.openDocument(path)
        check("F-16-16 %s fluid, saved after drawing and opened" % label, not stale(doc), stale(doc))
        doc.Src.Shape.tessellate(1.0)
        check("F-16-16 %s fluid, opened and drawn" % label, not stale(doc), stale(doc))
        doc.Src.Shape = Part.makeCylinder(20, 100.001).cut(Part.makeCylinder(15, 100.001))
        check("control: %s fluid, source changed by a little" % label, "Fluid" in stale(doc), stale(doc))
        FoamApp.closeDocument(doc.Name)


def publishing():
    """F-16-16, F-16-17 publishing a fresh fluid"""
    model = Model("Publish")
    model.feature("Src", tube(100))
    cap_all(model)
    model.must("SEM.SURFACE.CREATE", name="pipewall", role="wall",
               members=model.faces("Fluid", lambda c, f: type(f.Surface).__name__ == "Cylinder"))
    model.must("SEM.SURFACE.CREATE", name="solid", role="wall", members=model.faces("Src"))
    for turn in ("first", "second"):
        folder = Path(tempfile.mkdtemp())
        result = model.run("PUB.PUBLISH_PACKAGE", output_dir=str(folder))
        check("F-16-16 package, %s time: not refused as out of date" % turn, "out of date" not in str(result.message),
              str(result.message)[:200])
        left = sorted(p.name for p in folder.rglob("*") if p.is_file())
        check("F-16-17 package, %s time: a refusal leaves no file" % turn, result.succeeded or not left, left)


def section():
    """F-11-6 the hand-over names a fluid that is older than its walls"""
    for changed in (False, True):
        model = Model("Older")
        source = model.feature("Src", tube(100))
        cap_all(model)
        name_rest(model, "Fluid")
        if changed:
            source.Shape = tube(160, 8)
            model.doc.recompute()
        for op in ("PUB.VALIDATE_PACKAGE", "PUB.FOAMMESH_MEASURE"):
            named = "STALE_FLUID" in payloads(model.run(op))
            check("%s %s names it" % ("control:" if op.startswith("PUB.V") or not changed else "F-11-6", op) if changed
                  else "control: %s on a fresh fluid" % op, named == changed)
        result, data = handoff(model)
        validation = data.get("validation", {})
        named = any("STALE_FLUID" in row["code"] for row in validation.get("findings", ()))
        if changed:
            check("F-11-6 the section names it and does not say passed",
                  (named or "out of date" in result.message) and validation.get("status") != "passed",
                  (validation.get("status"), [row["code"] for row in validation.get("findings", ())]))
        else:
            check("control: the section of a fresh fluid names nothing", result.succeeded and not named, result.message)
        model.close()


def capped_twice():
    """F-11-9 Cap All a second time"""
    for changed in (False, True):
        model = Model("Twice")
        source = model.feature("Src", tube(100))
        cap_all(model)
        if changed:
            source.Shape = tube(160)
            model.doc.recompute()
        result = model.run("CFD.CAP_ALL_OPENINGS", walls=["Src"])
        found = [o for o in model.doc.Objects if o.Name.startswith("Fluid") and getattr(o, "Shape", None) and o.Shape.Solids]
        length = 160 if changed else 100
        check("F-11-9 Cap All again, %s: one fluid, right" % ("walls changed" if changed else "nothing changed"),
              result.succeeded and [span(o.Shape) for o in found] == [(0, length)],
              "%s; %s" % (str(result.message)[:160], [(o.Name, span(o.Shape)) for o in found]))
        model.close()


def inward():
    """F-11-10 a cap whose normal points inward"""
    whole = math.pi * 225 * 160
    for label, low, high in (("control: both outward", -1, 1), ("F-11-10 one inward", 1, 1), ("F-11-10 both inward", 1, -1)):
        model = Model("Inward")
        model.feature("Src", tube(160))
        result = model.run("CFD.EXTRACT_INTERNAL", walls=["Src"], caps=[
            {"centre": [0, 0, 0], "normal": [0, 0, low], "radius": 15},
            {"centre": [0, 0, 160], "normal": [0, 0, high], "radius": 15}])
        body = fluid(model.doc)
        check(label + ": the whole bore, or a refusal",
              abs(body.Shape.Volume - whole) < 1 if result.succeeded else "normal" in str(result.message),
              "%s, volume %s of %d" % (str(result.message)[:120], body and round(body.Shape.Volume), whole))
        model.close()


if is_main(__name__):
    watchdog(280)
    raise SystemExit(finish(fluids, not_stale, publishing, section, capped_twice, inward))
