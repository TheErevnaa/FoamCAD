# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-D: Delete Face next to an opening (BUG-2776), Fix All's pointer to Fill All Holes (BUG-2775) and a
genuinely inexact body for Fix Inexact Edges (the A4-asmsurf `diff` cell).

- Delete Face of a side face of an open 5-face box shell: the opening it leaves runs into the existing one, so its
  new free edges are no loop of their own; one patch would have to close the existing opening too (a plate over
  that L-shaped loop bulges 5 mm out of a 10 mm box, or covers the neighbouring face on a flat sheet). It is refused
  with that reason (no longer "not a closed loop"), and patch=none deletes it. A side face of a closed 6-face shell
  still gets the 4-edge boundary patch.
- Fix All on a box missing one face: the refusal names Repair > Fill All Holes, and Fill All Holes closes it.
- Fix Inexact Edges on a box whose edges and vertices carry 5 mm tolerances: commits, tolerances drop, volume kept.

Run: python Distribution/run_checks.py --filter p24_w1d_rework_repair_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, close, finish  # noqa: E402
import Part  # noqa: E402
from foamcad.prep.handlers import register_all as register_prep  # noqa: E402


def prep_env(name):
    env = Env(name)
    register_prep(env.facade)
    return env


def feature(env, name, shape):
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = shape
    env.doc.recompute()
    return obj


def side_face(shape, x):
    """1-based index of the face of *shape* lying in the plane x = *x*."""
    for i, f in enumerate(shape.Faces, 1):
        bb = f.BoundBox
        if abs(bb.XMin - x) < 1e-9 and abs(bb.XMax - x) < 1e-9:
            return i
    raise AssertionError(f"no face at x={x}")


box = Part.makeBox(10, 10, 10)
open_box = Part.Shell([f for f in box.Faces if not (f.BoundBox.ZMin > 9.999)])  # the top face removed

print("[1] Delete Face: a side face of an open 5-face box is refused with the true reason")
env = Env("P24W1DDelOpen")
src = feature(env, "OpenBox", open_box)
idx = side_face(src.Shape, 0.0)
r = env.run("CAD.SURFACE.DELETE_FACE", quiet=True, delete=[f"OpenBox.Face{idx}"], name="DelSide")
msg = str(r.message)
print("    ->", "committed" if r.succeeded else msg[:400])
check(not r.succeeded and "already has" in msg and "patch='none'" in msg and "not a closed loop" not in msg,
      f"refused: the opening runs into the existing one, and patch='none' is named: {msg[:300]}")
check(env.doc.getObject("DelSide") is None and len(env.doc.Objects) == 1, "nothing left behind")

print("[2] Delete Face with patch=none next to the opening deletes without patching")
env = Env("P24W1DDelNone")
src = feature(env, "OpenBox", open_box)
idx = side_face(src.Shape, 0.0)
r = env.run("CAD.SURFACE.DELETE_FACE", quiet=True, delete=[f"OpenBox.Face{idx}"], patch="none", name="DelNone")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "patch=none commits"):
    check(len(env.last(r).Shape.Faces) == 4, f"4 faces left (got {len(env.last(r).Shape.Faces)})")

print("[3] Delete Face: a side face of a closed 6-face shell still gets a 4-edge boundary patch")
env = Env("P24W1DDelClosed")
src = feature(env, "Closed", Part.Shell(box.Faces))
idx = side_face(src.Shape, 0.0)
r = env.run("CAD.SURFACE.DELETE_FACE", quiet=True, delete=[f"Closed.Face{idx}"], name="DelClosed")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "deleting a face of a closed shell commits"):
    s = env.last(r).Shape
    check(len(s.Faces) == 6 and close(s.Area, 600.0, 1e-3), f"6 faces, area 600 (faces={len(s.Faces)} area={s.Area:.4f})")
    check(not any("existing opening" in w for w in r.warnings), f"no merged-opening warning: {r.warnings}")

print("[4] Delete Face with patch=none on the open box follows an edit of the source")
env = Env("P24W1DDelEdit")
src = feature(env, "OpenBox", open_box)
idx = side_face(src.Shape, 0.0)
r = env.run("CAD.SURFACE.DELETE_FACE", quiet=True, delete=[f"OpenBox.Face{idx}"], patch="none", name="DelEdit")
if check(r.succeeded, "commits"):
    tall = Part.makeBox(10, 10, 20)
    src.Shape = Part.Shell([f for f in tall.Faces if not (f.BoundBox.ZMin > 19.999)])
    env.doc.recompute()
    o = env.last(r)
    check("Invalid" not in o.State and len(o.Shape.Faces) == 4 and abs(o.Shape.BoundBox.ZMax - 20) < 1e-9,
          f"recomputes on the taller box (state {o.State}, faces {len(o.Shape.Faces)}, zmax {o.Shape.BoundBox.ZMax:.3f})")

print("[5] Fix All on a box missing one face names the tool that closes it")
env = prep_env("P24W1DFixAll")
feature(env, "Open", open_box)
r = env.run("PREP.FIX", quiet=True, target="Open", refuse_unchanged=True)
msg = str(r.message)
print("    ->", "committed" if r.succeeded else msg[:400])
if not r.succeeded:
    check("Fill All Holes" in msg and "PREP.FILL_HOLES" in msg, f"the refusal points to Repair > Fill All Holes: {msg[:400]}")
else:
    check(len(env.last(r).Shape.Solids) == 1, "Fix All closed the body itself")
r = env.run("PREP.FILL_HOLES", quiet=True, target="Open")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "Fill All Holes commits on the same body"):
    s = env.last(r).Shape
    free = [e for e in s.Edges if len(s.ancestorsOfType(e, Part.Face)) == 1]
    check(not free and len(s.Faces) == 6, f"closed: 6 faces, no free edge (faces={len(s.Faces)} free={len(free)})")

print("[6] Fix All on a body with nothing open says nothing about Fill All Holes")
env = prep_env("P24W1DFixAllClean")
feature(env, "Solid", Part.makeBox(10, 10, 10))
r = env.run("PREP.FIX", quiet=True, target="Solid", refuse_unchanged=True)
check(r.succeeded or "Fill All Holes" not in str(r.message), f"no misleading pointer: {str(r.message)[:300]}")

print("[7] Fix Inexact Edges on a box stamped with 5 mm tolerances")
env = prep_env("P24W1DInexact")
inflated = Part.makeBox(100, 60, 40)
limits = Part.ShapeFix.ShapeTolerance()
for e in inflated.Edges:
    limits.setTolerance(e, 5.0)
for v in inflated.Vertexes:
    limits.setTolerance(v, 5.0)
check(inflated.getTolerance(1) >= 5.0, f"fixture: largest tolerance 5 mm (got {inflated.getTolerance(1):g})")
feature(env, "Inflated", inflated)
r = env.run("PREP.FIX_INEXACT_EDGES", quiet=True, target="Inflated")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "Fix Inexact Edges commits on a genuinely inexact body"):
    s = env.last(r).Shape
    check(s.getTolerance(1) < 1e-6 and close(s.Volume, 240000.0, 1e-6) and s.isValid(),
          f"tolerance {s.getTolerance(1):.2e}, volume {s.Volume:.4f}, valid {s.isValid()}")
finish("p24_w1d_rework_repair_check")
