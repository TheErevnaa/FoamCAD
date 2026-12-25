# SPDX-License-Identifier: LGPL-2.1-or-later
"""A body that could not be rebuilt has an old or unfinished shape; nobody is handed it without a word (F-11-27).

- A body in error, or made from something in error, is not publishable: the check, the package, the CFD geometry, the
  FoamMesh section refuse and write nothing; the finding names the body, the feature and its error.
- The package inside a saved .foamcad is marked as failed and holds no geometry; the save itself goes through.
- Plain exports (STEP, STL, IFC) are written with a warning that names them.
- Whatever holds it: a Pull, an open shell with its fluid, a component, a link to a component, a Body.
- After the dimension is set back, everything is handed over again.

Controls: a suppressed feature, a hidden body, a feature after the tip, a failed object nothing published is made from.

Run: Distribution/run_checks.py --filter p38_failed_rebuild_check
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p38_l25_env import Model, check, finish, is_main, mm, payloads, watchdog  # noqa: E402

from foamcad.publish import foammesh_handoff  # noqa: E402
from foamcad.publish.model_bodies import failed_rebuilds  # noqa: E402

HANDOVERS = ("PUB.PUBLISH_PACKAGE", "PUB.CFD_GEOMETRY", "PUB.GENERATE_EXACT", "PUB.GENERATE_TESSELLATION",
             "PUB.GENERATE_MANIFEST", "PUB.FOAMMESH_SECTION")


def block(model):
    model.must("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(20), width=mm(20), height=mm(20))
    return model.doc.getObject("Block")


def rounded(model, base, name="Round"):
    """A fillet that fails as soon as the edge it rounds is shorter than its radius allows."""
    fillet = model.doc.addObject("Part::Fillet", name)
    fillet.Base, fillet.Edges = base, [(1, 2.0, 2.0)]
    model.doc.recompute()
    return fillet


def named(model, body, volume=True):
    model.must("SEM.SURFACE.CREATE", name="skin_" + body.Name, role="wall", members=model.faces(body.Name))
    if volume:
        model.must("SEM.VOLUME.CREATE", name="vol_" + body.Name, role="fluid_volume", members=[body.Name])


def validation(model):
    result = model.run("PUB.VALIDATE_PACKAGE")
    return next(a.payload for a in result.artifacts if isinstance(a.payload, dict) and "publishable" in a.payload)


def handed(model, command):
    folder = tempfile.mkdtemp()
    return model.run(command, output_dir=folder), sorted(os.listdir(folder))


def refused(model, label, body, failed):
    """Nothing is handed over, and what is said names the body, the feature and the error."""
    reason = failed.getStatusString().rstrip(".")
    found = validation(model)
    rows = [row for row in found["blocking"] if row["id"] == "GEOM.REBUILD_FAILED"]
    check(label + ": not publishable, the finding names body, feature and error", not found["publishable"] and any(
        body.Label in row["why"] and failed.Label in row["why"] and reason in row["why"] for row in rows),
        found["blocking"][:2])
    for command in HANDOVERS:
        result, files = handed(model, command)
        check("%s: %s refuses and writes nothing" % (label, command), not result.succeeded and not files
              and "could not be rebuilt" in result.message, (result.succeeded, result.message[:200], files))


def accepted(model, label):
    found = validation(model)
    check(label + ": publishable", found["publishable"], found["blocking"][:2])
    for command in HANDOVERS[:2] + HANDOVERS[-1:]:
        result, files = handed(model, command)
        check("%s: %s" % (label, command), result.succeeded and files, result.message[:200])


def section(model):
    """What the saved file carries for FoamMesh: (validation, geometry files)."""
    folder = Path(model.doc.TransientDir) / foammesh_handoff.SECTION_DIR
    record = json.loads((folder / foammesh_handoff.HANDOFF_FILE).read_text(encoding="utf-8"))
    return record["validation"], record["geometry"], [p.name for p in folder.rglob("*") if p.is_file()]


def feature():
    """A fillet whose radius no longer fits: refusal, saved package, plain exports, and back."""
    model = Model("Failed")
    foammesh_handoff.install_observer()
    foammesh_handoff.remember_session(model.facade)
    body = rounded(model, block(model))
    named(model, body)
    accepted(model, "before")
    path = os.path.join(tempfile.mkdtemp(), "failed.foamcad")
    model.doc.saveAs(path)
    found, geometry, files = section(model)
    check("before: the saved package is good", found["status"] != "failed" and geometry, found)
    body.Edges = [(1, 30.0, 30.0)]
    model.doc.recompute()
    check("the fillet is in error and keeps its shape", "Invalid" in body.State and body.Shape.Solids, body.State)
    refused(model, "failed", body, body)
    model.doc.save()
    found, geometry, files = section(model)
    check("failed: the file is saved, its package is marked and holds no geometry", os.path.getsize(path) > 0
          and found["status"] == "failed" and "BODY_REBUILD_FAILED" in [f["code"] for f in found["findings"]]
          and not geometry and files == [foammesh_handoff.HANDOFF_FILE], (found, geometry, files))
    for command, name in (("DOC.EXPORT.STEP", "a.step"), ("DOC.EXPORT.STL", "a.stl"), ("DOC.EXPORT.BREP", "a.brep"),
                          ("PUB.IFC_EXPORT", "a.ifc")):
        target = os.path.join(tempfile.mkdtemp(), name)
        result = model.run(command, path=target)
        said = [w for w in result.warnings if "could not be rebuilt" in w and body.Label in w and "was written" in w]
        check("failed: %s is written with a warning" % command, os.path.isfile(target) and len(said) == 1,
              (result.message[:200], result.warnings))
    body.Edges = [(1, 2.0, 2.0)]
    model.doc.recompute()
    accepted(model, "set back")
    model.doc.save()
    found, geometry, files = section(model)
    check("set back: the saved package is good again", found["status"] != "failed" and geometry, found)
    result = model.run("DOC.EXPORT.STL", path=os.path.join(tempfile.mkdtemp(), "b.stl"))
    check("set back: an export says nothing", not [w for w in result.warnings if "rebuilt" in w], result.warnings)


def pull():
    """F-11-27: a Pull into the box that takes all of it away after the box got shorter."""
    model = Model("Pull")
    box = block(model)
    end = model.faces("Block", lambda c, f: c.x > 19.99)[0].split(".Face")[1]
    before = {o.Name for o in model.doc.Objects}
    model.must("DIRECT.PULL.PLANAR", base="Block", faces=[int(end)], distance=mm(-10))
    body = [o for o in model.doc.Objects if o.Name not in before and getattr(o, "Shape", None) and o.Shape.Solids][-1]
    named(model, body)
    accepted(model, "pulled")
    box.Width = 32
    model.doc.recompute()
    check("control: the Pull follows a wider box", body.isValid(), body.State)
    box.Length = 8
    model.doc.recompute()
    if check("the Pull is in error", "Invalid" in body.State, body.State):
        refused(model, "Pull", body, body)


def shell_and_fluid():
    """An open shell that has no room for its wall; the fluid taken from it is a copy and stays."""
    model = Model("Fluid")
    box = block(model)
    top = model.faces("Block", lambda c, f: c.z > 19.99)[0].split(".")[1]
    model.must("CAD.SHELL", base="Block", faces=[int(top[4:])], thickness=mm(2), name="Shell")
    rim = model.faces("Shell", lambda c, f: abs(c.z - 20) < 1e-6)
    model.must("CFD.EXTRACT_INTERNAL", walls=["Shell"], openings=rim[:1], name="Fluid")
    shell, fluid = model.doc.getObject("Shell"), model.doc.getObject("Fluid")
    named(model, shell, volume=False)
    named(model, fluid)
    accepted(model, "shell and fluid")
    box.Length = 3
    model.doc.recompute()
    if check("the shell is in error, the fluid is not", "Invalid" in shell.State and fluid.isValid(), shell.State):
        refused(model, "shell", shell, shell)
        rows = [(f.Name, reason) for _b, f, reason in failed_rebuilds([fluid])]
        check("the fluid alone is refused for its wall", [r[0] for r in rows] == ["Shell"], rows)


def holders():
    """Components, a link to one, and a body made from a failed one."""
    model = Model("Hold")
    base = block(model)
    body = rounded(model, base)
    held = model.doc.addObject("App::Part", "Holder")
    held.addObject(body)
    link = model.doc.addObject("App::Link", "Copy")
    link.LinkedObject = held
    link.Placement.Base.x = 100
    good = model.feature("Good", base.Shape)
    used = rounded(model, base, "Used")
    fuse = model.doc.addObject("Part::Fuse", "Joined")
    fuse.Base, fuse.Tool = used, good
    model.doc.recompute()
    check("control: nothing failed", not failed_rebuilds([body, held, link, fuse, good]))
    body.Edges = used.Edges = [(1, 30.0, 30.0)]
    model.doc.recompute()
    for obj in (body, held, link, fuse):
        found = [f.Name for _b, f, _r in failed_rebuilds([obj])]
        check("%s: the failed fillet is found" % obj.Name, found == (["Used"] if obj is fuse else ["Round"]), found)
    check("control: a body not made from it is good", not failed_rebuilds([good, base]))
    body.Visibility = False
    check("hiding the failed body changes nothing", len(failed_rebuilds([body])) == 1)
    hidden = model.feature("Hidden", base.Shape)
    hidden.Visibility = False
    check("control: a hidden good body is no error", not failed_rebuilds([hidden]))


def design_body():
    """A Body counts up to its tip; a suppressed feature is no error."""
    model = Model("Design")
    body = model.doc.addObject("PartDesign::Body", "Body")
    base = body.newObject("PartDesign::AdditiveBox", "Box")
    fillet = body.newObject("PartDesign::Fillet", "Edge")
    fillet.Base, fillet.Radius = (base, ["Edge1"]), 1
    model.doc.recompute()
    check("control: the Body is good", not failed_rebuilds([body]), body.State)
    fillet.Radius = 500
    model.doc.recompute()
    check("a failed feature of the Body is found", "Edge" in [f.Name for _b, f, _r in failed_rebuilds([body])],
          (fillet.State, body.State))
    body.Tip = base
    model.doc.recompute()
    check("a failed feature after the tip is no error", not failed_rebuilds([body]), (fillet.State, body.State))
    body.Tip = fillet
    fillet.Suppressed = True
    model.doc.recompute()
    check("a suppressed feature is no error", not failed_rebuilds([body]), (fillet.State, body.State))


if is_main("p38_failed_rebuild_check"):
    watchdog(170)
    code = finish(feature, pull, shell_and_fluid, holders, design_body)
    sys.stdout.flush()
    os._exit(code)
