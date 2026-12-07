# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 N9-M1R, BUG-1480: an export reads the model; it is not an undo step.

Native (FoamCADCmd), API route: facade edit, DOC.SAVE_AS, then DOC.EXPORT.* over a small document, in the order
the q19 workload runs them.  N9-07 saw the document's undo list grow after an export on the Porsche and
quadcopter fixtures, so "undo the heal and the edit" (two Ctrl+Z) stopped one step short.
Run: run.sh N9-M1R checks w2_m1r_export_undo <out>
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, finish, mm  # noqa: E402

import FoamApp  # noqa: E402

env = Env("M1RExport")
from foamcad.prep.handlers import register_all as register_prep  # noqa: E402
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
register_publish(env.facade)
register_prep(env.facade)
env.doc.UndoMode = 1
env.box("Block", 20, 30, 10)
out = Path(tempfile.mkdtemp(prefix="m1r-export-"))

edit = env.run("CAD.PRIMITIVE.CREATE", kind="box", length=mm(7), width=mm(7), height=mm(7))
check(edit.succeeded, "an edit commits (the step an undo must reach)")
saved = env.run("DOC.SAVE_AS", path=str(out / "m1r.FCStd"), overwrite=True)
check(saved.succeeded, f"DOC.SAVE_AS ({(saved.message or '')[:80]})")
print("undo after save:", list(env.doc.UndoNames)[-3:])
want = list(env.doc.UndoNames)

for command, suffix, extra in (("DOC.EXPORT.STEP", ".step", {}), ("DOC.EXPORT.STEP", ".step", {"objects": ["Block"]}),
                               ("DOC.EXPORT.BREP", ".brep", {}), ("DOC.EXPORT.STL", ".stl", {})):
    redo = list(env.doc.RedoNames)
    objects = sorted(o.Name for o in env.doc.Objects)
    path = out / ("m1r" + suffix)
    r = env.run(command, quiet=True, path=str(path), overwrite=True, **extra)
    label = f"{command}{' ' + str(extra) if extra else ''}"
    check(r.succeeded, f"{label}: exported ({(r.message or '')[:80]})")
    check(path.exists() and path.stat().st_size > 0, f"{label}: file written")
    check(list(env.doc.UndoNames) == want, f"{label}: no undo step added (now {list(env.doc.UndoNames)[-3:]})")
    check(list(env.doc.RedoNames) == redo, f"{label}: redo list untouched")
    check(sorted(o.Name for o in env.doc.Objects) == objects, f"{label}: object list untouched")

# The Porsche / quadcopter case: a body with an OffsetSurface face is written as a B-spline copy that is put
# into the object for the duration of the write and taken out again (BUG-671). Those two shape assignments
# were recorded in the open transaction. A box stands in for such a body: the detector is replaced, the
# swap itself (`toNurbs`, assign, restore) is the real code.
import foamcad.publish.handlers as publish  # noqa: E402

real_owners = publish._offset_surface_owners
publish._offset_surface_owners = lambda objects: [
    o for o in objects if getattr(o, "Shape", None) is not None and not o.Shape.isNull() and o.Shape.Solids]
try:
    volumes = {o.Name: round(o.Shape.Volume, 6) for o in env.doc.Objects}
    path = out / "m1r-offset.step"
    r = env.run("DOC.EXPORT.STEP", quiet=True, path=str(path), overwrite=True)
    check(r.succeeded and "offset_surfaces_as_bsplines" in str(r.artifacts) + str(r.message) + repr(r.__dict__),
          f"offset-surface body exported through the B-spline swap ({(r.message or '')[:80]})")
    check(list(env.doc.UndoNames) == want, f"offset-surface export: no undo step added (now {list(env.doc.UndoNames)[-3:]})")
    check({o.Name: round(o.Shape.Volume, 6) for o in env.doc.Objects} == volumes, "the model's own shapes are back")
    env.doc.undo()
    check("Block" in [o.Name for o in env.doc.Objects] and len(env.doc.Objects) == 1,
          "one Ctrl+Z after the export undoes the edit, not the export")
finally:
    publish._offset_surface_owners = real_owners

FoamApp.closeDocument(env.doc.Name)
finish("W2 M1R EXPORT UNDO CHECK")
