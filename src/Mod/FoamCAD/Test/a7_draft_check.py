# SPDX-License-Identifier: LGPL-2.1-or-later
"""A7 FT-10 CAD.DRAFT: parting-line, step, face propagation, non-planar neutral, body reuse (headless).

Run:  foamcadcmd Test/a7_draft_check.py
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402
import Part  # noqa: E402
from a7_env import Env, V, check, close, deg, finish, mm  # noqa: E402

T = math.tan(math.radians(5))


def faces_with_normal(obj, nx, ny, nz):
    return [i for i, f in enumerate(obj.Shape.Faces, 1)
            if abs(f.normalAt(0, 0).x - nx) + abs(f.normalAt(0, 0).y - ny) + abs(f.normalAt(0, 0).z - nz) < 1e-9]


def sides(obj):
    return [i for i, f in enumerate(obj.Shape.Faces, 1) if abs(f.normalAt(0, 0).z) < 1e-9]


def stacked(env, name="Stack"):
    """Two 40x40x10 boxes fused without refine: side faces are split at z=10."""
    a = env.doc.addObject("Part::Box", name + "A")
    a.Length = a.Width = 40
    a.Height = 10
    b = env.doc.addObject("Part::Box", name + "B")
    b.Length = b.Width = 40
    b.Height = 10
    b.Placement = FoamApp.Placement(V(0, 0, 10), FoamApp.Rotation())
    fuse = env.doc.addObject("Part::MultiFuse", name)
    fuse.Shapes = [a, b]
    fuse.Refine = False
    env.doc.recompute()
    return fuse


print("[1] neutral draft still works (regression)")
env = Env("A7DraftBasic")
env.box("Block", 40, 40, 20)
blk = env.doc.Block
r = env.run("CAD.DRAFT", base="Block", faces=sides(blk), neutral_face=faces_with_normal(blk, 0, 0, -1)[0], angle=deg(5))
if check(r.succeeded, "four sides drafted about the bottom"):
    out = env.last(r)
    # integral of (40 - 2 z t)^2 over z in [0, 20]
    exp = 1600 * 20 - 160 * T * 200 + 4 * T * T * 8000 / 3
    check(close(out.Shape.Volume, exp, 1e-3), f"volume {out.Shape.Volume:.1f} = analytic {exp:.1f}")
check(not [o for o in env.doc.Objects if o.TypeId == "PartDesign::Body"], "BUG-870: a Part base makes no Body")

print("[2] a second draft chains on the first (Part level)")
first = env.last(r)
r = env.run("CAD.DRAFT", base=first.Name, faces=[1], neutral_face=faces_with_normal(first, 0, 0, -1)[0],
            angle=deg(2), name="Draft2", quiet=True)
check(r.succeeded, "drafting the drafted solid again succeeds: " + r.message[:80])
check(not [o for o in env.doc.Objects if o.TypeId == "PartDesign::Body"], "still no Body")

print("[3] propagation")
env = Env("A7DraftProp")
env.box("Block", 40, 40, 20)
blk = env.doc.Block
bottom = faces_with_normal(blk, 0, 0, -1)[0]
r = env.run("CAD.DRAFT", base="Block", faces=[faces_with_normal(blk, 1, 0, 0)[0]], neutral_face=bottom,
            angle=deg(5), propagation="all")
if check(r.succeeded, "propagation=all succeeds"):
    d = env.doc.Draft
    check(len(d.FaceCentres) == 4, f"all four sides drafted ({len(d.FaceCentres)} faces)")
env = Env("A7DraftTangent")
env.box("Block", 40, 40, 20)
fil = env.doc.addObject("Part::Fillet", "Fil")
fil.Base = env.doc.Block
edge = next(i for i, e in enumerate(env.doc.Block.Shape.Edges, 1)
            if abs(e.Vertexes[0].Z - e.Vertexes[-1].Z) > 1 and abs(e.Vertexes[0].X) < 1e-6 and abs(e.Vertexes[0].Y) < 1e-6)
fil.Edges = [(edge, 4.0, 4.0)]
env.doc.recompute()
fshape = env.doc.Fil
cyl = next(i for i, f in enumerate(fshape.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
bottom = faces_with_normal(fshape, 0, 0, -1)[0]
r = env.run("CAD.DRAFT", base="Fil", faces=[cyl], neutral_face=bottom, angle=deg(3), propagation="tangent")
if check(r.succeeded, "tangent propagation from the fillet cylinder succeeds: " + r.message[:80]):
    check(len(env.doc.Draft.FaceCentres) == 3, f"fillet + its two tangent flats drafted ({len(env.doc.Draft.FaceCentres)} faces)")
r = env.run("CAD.DRAFT", base="Fil", faces=[cyl], neutral_face=bottom, angle=deg(3), propagation="none", name="DraftOne")
check(r.succeeded and len(env.doc.DraftOne.FaceCentres) == 1, "propagation=none drafts just the picked face")

print("[4] parting-line draft")
env = Env("A7DraftParting")
fuse = stacked(env)
r = env.run("CAD.DRAFT", base="Stack", faces=sides(fuse), angle=deg(5), draft_mode="parting_line",
            pull_direction="Z", parting_height=mm(10))
if check(r.succeeded, "parting-line draft at z=10 succeeds: " + r.message[:100]):
    out = env.last(r)
    exp = 2 * (1600 * 10 - 160 * T * 50 + 4 * T * T * 1000 / 3)
    check(close(out.Shape.Volume, exp, 1e-3), f"volume {out.Shape.Volume:.1f} = analytic {exp:.1f} (both halves narrow away from the plane)")
    bb = out.Shape.BoundBox
    check(close(bb.XLength, 40, 1e-6) and close(bb.ZLength, 20, 1e-6), "the section at the parting plane keeps its 40 mm size")
    mid = out.Shape.slice(FoamApp.Vector(0, 0, 1), 10.0)
    top = out.Shape.slice(FoamApp.Vector(0, 0, 1), 19.9)
    check(mid and close(Part.Face(Part.Wire(mid[0])).Area, 1600, 1e-3), "area at z=10 is 1600")
    check(top and Part.Face(Part.Wire(top[0])).Area < 1600 - 100, "area near the top is smaller")
env = Env("A7DraftPartingDown")
fuse = stacked(env)
# pull -Z flips which half is 'above': the result must be the same symmetric part
r = env.run("CAD.DRAFT", base="Stack", faces=sides(fuse), angle=deg(5), draft_mode="parting_line",
            pull_direction="-Z", parting_height=mm(-10), quiet=True)
check(r.succeeded and close(env.last(r).Shape.Volume, 2 * (1600 * 10 - 160 * T * 50 + 4 * T * T * 1000 / 3), 1e-3),
      "pull -Z gives the same parted solid")
env = Env("A7DraftPartingRefuse")
fuse = stacked(env)
r = env.run("CAD.DRAFT", base="Stack", faces=sides(fuse), angle=deg(5), draft_mode="parting_line", quiet=True)
check(not r.succeeded and "pull_direction" in r.message, "no pull direction is refused: " + r.message[:80])
r = env.run("CAD.DRAFT", base="Stack", faces=sides(fuse), angle=deg(5), draft_mode="parting_line",
            pull_direction="Z", parting_height=mm(5), quiet=True)
check(not r.succeeded and "crosses the parting plane" in r.message and "Split" in r.message,
      "a face crossing the parting plane is refused with the fix: " + r.message[:80])

print("[5] non-planar neutral face")
env = Env("A7DraftCurved")
env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(10), height=mm(20))
env.box("Blk", 40, 40, 20, at=(100, 0, 0))
blk = env.doc.Blk
cyl = env.doc.Cyl
ci = next(i for i, f in enumerate(cyl.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
r = env.run("CAD.DRAFT", base="Blk", faces=[faces_with_normal(blk, 1, 0, 0)[0]], neutral_face=ci, angle=deg(3), quiet=True)
check(not r.succeeded, "a cylinder neutral face is still refused without pull_direction")
r = env.run("CAD.DRAFT", base="Cyl", faces=[ci], neutral_face=next(i for i, f in enumerate(cyl.Shape.Faces, 1) if abs(f.normalAt(0, 0).z + 1) < 1e-9),
            angle=deg(3), quiet=True)
check(r.succeeded, "drafting a cylindrical side about its bottom (a cone) works")
r2 = env.run("CAD.DRAFT", base="Blk", faces=[faces_with_normal(blk, 1, 0, 0)[0]], neutral_face=faces_with_normal(blk, 0, 0, -1)[0],
             angle=deg(3), pull_direction="Z", name="DraftPull", quiet=True)
check(r2.succeeded, "an explicit pull_direction with a planar neutral works: " + r2.message[:80])

env = Env("A7DraftCurvedNeutral")
bx = env.doc.addObject("Part::Box", "Bx")
bx.Length = bx.Width = 40
bx.Height = 20
cy = env.doc.addObject("Part::Cylinder", "Cy")
cy.Radius = 5
cy.Height = 20
cy.Placement = FoamApp.Placement(V(20, 20, 0), FoamApp.Rotation())
cut = env.doc.addObject("Part::Cut", "Holed")
cut.Base, cut.Tool = bx, cy
env.doc.recompute()
h = env.doc.Holed
wall = next(i for i, f in enumerate(h.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
r = env.run("CAD.DRAFT", base="Holed", faces=faces_with_normal(h, 1, 0, 0), neutral_face=wall, angle=deg(3),
            pull_direction="Z", quiet=True)
if check(r.succeeded, "a cylinder wall as neutral face with pull_direction=Z succeeds: " + r.message[:80]):
    out = env.last(r)
    tilted = [f for f in out.Shape.Faces if abs(f.normalAt(0, 0).x) > 0.9 and abs(f.normalAt(0, 0).z) > 0.04]
    check(out.Shape.isValid() and len(tilted) == 1, "the +X face tilted about the cylinder's mid-height plane")

print("[6] step draft")
env = Env("A7DraftStep")
lo = env.doc.addObject("Part::Box", "Lo")
lo.Length = lo.Width = 40
lo.Height = 10
hi = env.doc.addObject("Part::Box", "Hi")
hi.Length = hi.Width = 20
hi.Height = 10
hi.Placement = FoamApp.Placement(V(10, 10, 10), FoamApp.Rotation())
fuse = env.doc.addObject("Part::MultiFuse", "Stack")
fuse.Shapes = [lo, hi]
env.doc.recompute()
f = env.doc.Stack
lower_sides = [i for i in sides(f) if f.Shape.Faces[i - 1].CenterOfMass.z < 10]
upper_sides = [i for i in sides(f) if f.Shape.Faces[i - 1].CenterOfMass.z > 10]
bottom = faces_with_normal(f, 0, 0, -1)[0]
ledge = next(i for i in faces_with_normal(f, 0, 0, 1) if abs(f.Shape.Faces[i - 1].CenterOfMass.z - 10) < 1e-6)
r = env.run("CAD.DRAFT", base="Stack", angle=deg(5), draft_mode="step",
            steps=[{"faces": lower_sides, "neutral_face": bottom}, {"faces": upper_sides, "neutral_face": ledge}], quiet=True)
if check(r.succeeded, "two steps, each about its own neutral face: " + r.message[:100]):
    out = env.last(r)
    exp = (1600 * 10 - 160 * T * 50 + 4 * T * T * 1000 / 3) + (400 * 10 - 80 * T * 50 + 4 * T * T * 1000 / 3)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    check(close(out.Shape.Volume, exp, 1e-3), f"volume {out.Shape.Volume:.1f} = analytic {exp:.1f}")
r = env.run("CAD.DRAFT", base="Stack", angle=deg(5), draft_mode="step", steps=[], quiet=True)
check(not r.succeeded and "steps" in r.message, "step mode without steps is refused")

finish("A7 DRAFT CHECK")
