# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 F-D BUG-1800: a pattern of a Hole (a cut feature in a Body) works, and a hole wall refuses with the way out.

Oracle: plate 100 x 40 x 10; one through hole d6 at x=30 removes pi*3^2*10 = 282.743 mm3. A linear pattern of the
Hole, 2 instances 40 mm apart along X, removes twice that: 100*40*10 - 2*282.743 = 39434.5 mm3 and the body has
two cylindrical faces of radius 3.

Run:  foamcadcmd Test/w4_n923_hole_pattern_check.py
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, Quantity, check, close, finish, mm  # noqa: E402

PLATE = 100 * 40 * 10
HOLE = math.pi * 3 ** 2 * 10

env = Env("HolePattern")
box = env.box("Plate", 100, 40, 10)
top = env.top("Plate", 10)
r = env.run("CAD.HOLE", base=box, face=top, diameter=mm(6), body=True, end_condition="through_all",
            position=(mm(30), mm(20), mm(10)))
hole = next((env.doc.getObject(c.identifier) for c in r.created
             if env.doc.getObject(c.identifier).TypeId == "PartDesign::Hole"), None)
body = next((env.doc.getObject(c.identifier) for c in r.created
             if env.doc.getObject(c.identifier).TypeId == "PartDesign::Body"), None)
if check(r.succeeded and hole is not None and body is not None, "a through hole d6 is a PartDesign::Hole in a Body"):
    check(close(body.Shape.Volume, PLATE - HOLE, 1e-6), f"one hole: volume {body.Shape.Volume:.3f} == {PLATE - HOLE:.3f}")
    r = env.run("CAD.PATTERN.LINEAR", base=hole.Name, count=2, spacing=mm(40), axis="X")
    if check(r.succeeded, "a linear pattern of the Hole feature is accepted: " + r.message[:140]):
        want = PLATE - 2 * HOLE
        check(close(body.Shape.Volume, want, 1e-6), f"two holes: volume {body.Shape.Volume:.3f} == {want:.3f}")
        cyl = [f for f in body.Shape.Faces if f.Surface.TypeId == "Part::GeomCylinder" and abs(f.Surface.Radius - 3) < 1e-6]
        check(len(cyl) == 2, f"two hole faces ({len(cyl)})")
        check(len(body.Shape.Solids) == 1 and body.Shape.isValid(), "one valid solid")


# BUG-1800 (H-4): a hole wall picked as faces resolves to the owning Hole feature and patterns it (a fresh single hole).
env = Env("HoleWallPattern")
box = env.box("Plate", 100, 40, 10)
top = env.top("Plate", 10)
r = env.run("CAD.HOLE", base=box, face=top, diameter=mm(6), body=True, end_condition="through_all",
            position=(mm(30), mm(20), mm(10)))
body = next(env.doc.getObject(c.identifier) for c in r.created if env.doc.getObject(c.identifier).TypeId == "PartDesign::Body")
wall = next((i for i, f in enumerate(body.Shape.Faces, 1)
             if f.Surface.TypeId == "Part::GeomCylinder" and abs(f.Surface.Radius - 3) < 1e-6), None)
r = env.run("CAD.PATTERN.LINEAR", base=body.Name, count=2, spacing=mm(40), axis="X", faces=[wall], quiet=True)
if check(r.succeeded, "the wall of a through hole patterns the owning Hole feature: " + r.message[:200]):
    want = PLATE - 2 * HOLE
    check(close(body.Shape.Volume, want, 1e-6), f"two holes: volume {body.Shape.Volume:.3f} == {want:.3f}")
    cyl = [f for f in body.Shape.Faces if f.Surface.TypeId == "Part::GeomCylinder" and abs(f.Surface.Radius - 3) < 1e-6]
    check(len(cyl) == 2 and len(body.Shape.Solids) == 1 and body.Shape.isValid(), f"two hole faces, one valid solid ({len(cyl)})")
    check(any("belong to" in w for w in r.warnings), "the result says which feature was patterned: " + "; ".join(r.warnings)[:140])
    check(any(o.TypeId == "PartDesign::LinearPattern" for o in env.doc.Objects), "the pattern is a live PartDesign LinearPattern")

# Faces that no Hole/Pocket/Groove cut (a plain face of the plate) are not re-targeted to a hole feature.
env = Env("PlatePattern")
box = env.box("Plate", 100, 40, 10)
top = env.top("Plate", 10)
r = env.run("CAD.HOLE", base=box, face=top, diameter=mm(6), body=True, end_condition="through_all",
            position=(mm(30), mm(20), mm(10)))
body = next(env.doc.getObject(c.identifier) for c in r.created if env.doc.getObject(c.identifier).TypeId == "PartDesign::Body")
top_face = next(i for i, f in enumerate(body.Shape.Faces, 1)
                if f.Surface.TypeId == "Part::GeomPlane" and abs(f.CenterOfMass.z - 10) < 1e-6)
r = env.run("CAD.PATTERN.LINEAR", base=body.Name, count=2, spacing=mm(10), axis="Y", faces=[top_face], quiet=True)
check(not any("belong to" in w for w in r.warnings), "a plate face is not re-targeted to a hole feature")



# ----------------------------------------------------------------------------------------------------------------
# PLAN-015 W4 R3-D BUG-1800 follow-up (oracle: Plan/artifacts/plan015-W4-20261024/R3-D/ORACLE.md, cases H1..H5)
def hole_walls(shape):
    return [(i, f) for i, f in enumerate(shape.Faces, 1)
            if f.Surface.TypeId == "Part::GeomCylinder" and abs(f.Surface.Radius - 3) < 1e-6]


def wall_at(shape, x, y=None):
    return next(i for i, f in hole_walls(shape)
                if abs(f.Surface.Center.x - x) < 1e-6 and (y is None or abs(f.Surface.Center.y - y) < 1e-6))


def pattern_result(env, r):
    """The pattern feature. ADR-DM-001 (PLAN-027): the op also creates a Pattern relation group after it, so
    r.created[-1] is the group; skip objects marked FoamCADRelation."""
    objs = [env.doc.getObject(c.identifier) for c in r.created]
    objs = [o for o in objs if o is not None and not getattr(o, "FoamCADRelation", "")]
    return objs[-1] if objs else None


def hole_plate(name, at=(0, 0, 0), position=(15, 10), body=True):
    env = Env(name)
    box = env.box("Plate", 100, 40, 10, at=at)
    top = env.top("Plate", at[2] + 10)
    r = env.run("CAD.HOLE", base=box, face=top, diameter=mm(6), body=body, end_condition="through_all",
                position=(mm(position[0]), mm(position[1]), mm(at[2] + 10)))
    made = [env.doc.getObject(c.identifier) for c in r.created]
    return env, r, next((o for o in made if o.TypeId == "PartDesign::Body"), None),         next((o for o in made if o.TypeId in ("PartDesign::Hole", "Part::Cut")), None)


# H1: pattern of a pattern in a Body (the wall of a COPY).
env, r, body, hole = hole_plate("H1PatternOfPattern")
r = env.run("CAD.PATTERN.LINEAR", base=hole.Name, count=3, spacing=mm(20), axis="X")
check(r.succeeded and close(body.Shape.Volume, PLATE - 3 * HOLE, 1e-6), "H1 setup: three holes from a LinearPattern of the Hole")
r = env.run("CAD.PATTERN.LINEAR", base=body.Name, count=2, spacing=mm(20), axis="Y",
            faces=[wall_at(body.Shape, 35)], quiet=True)
if check(r.succeeded, "H1 the wall of a pattern COPY patterns the pattern: " + r.message[:200]):
    want = PLATE - 6 * HOLE
    check(close(body.Shape.Volume, want, 1e-6), f"H1 six holes: volume {body.Shape.Volume:.3f} == {want:.3f}")
    check(len(hole_walls(body.Shape)) == 6 and len(body.Shape.Solids) == 1 and body.Shape.isValid(),
          f"H1 six hole faces, one valid solid ({len(hole_walls(body.Shape))})")
    check(any("copies made by" in w for w in r.warnings), "H1 the result says which pattern was extended: " + "; ".join(r.warnings)[:200])
    multi = [o for o in env.doc.Objects if o.TypeId == "PartDesign::MultiTransform"]
    check(len(multi) == 1 and len(multi[0].Transformations) == 2, "H1 one MultiTransform of two transformations")
    check(not any("Invalid" in o.State or "Error" in o.State for o in env.doc.Objects), "H1 no feature is in error")

# H2: a circular pattern of a linear pattern's copy. The Body is a centred plate (Pad of a sketch on XY) so that the
# Body's Z axis is the plate's centre line; a Part::Box placed at (-50,-20) would turn about its own corner.
env = Env("H2CircularOfLinear")
r = env.run("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(100), height=mm(40), plane="XY")
sk = env.doc.getObject(r.created[0].identifier)
r = env.run("CAD.PAD", profile=sk.Name, length=mm(10), name="PlatePad", body=True)
body = next(env.doc.getObject(c.identifier) for c in r.created + r.modified
            if env.doc.getObject(c.identifier) is not None and env.doc.getObject(c.identifier).TypeId == "PartDesign::Body")
top_face = next(f"Face{i}" for i, f in enumerate(body.Shape.Faces, 1)
                if abs(f.BoundBox.ZMin - 10) < 1e-6 and abs(f.BoundBox.ZMax - 10) < 1e-6)
r = env.run("CAD.HOLE", base=body.Name, face=top_face, diameter=mm(6), end_condition="through_all",
            position=(mm(20), mm(0), mm(10)), body=body.Name)
hole = next(o for o in env.doc.Objects if o.TypeId == "PartDesign::Hole")
check(close(body.Shape.Volume, PLATE - HOLE, 1e-6) and abs(body.Shape.BoundBox.XMin + 50) < 1e-6,
      f"H2 setup: a centred plate with one hole: volume {body.Shape.Volume:.3f}")
r = env.run("CAD.PATTERN.LINEAR", base=hole.Name, count=2, spacing=mm(20), axis="X")
r = env.run("CAD.PATTERN.CIRCULAR", base=body.Name, count=2, axis="Z", angle=Quantity(360.0, "deg"),
            faces=[wall_at(body.Shape, 40, 0)], quiet=True)
if check(r.succeeded, "H2 a circular pattern of a copy's wall: " + r.message[:200]):
    want = PLATE - 4 * HOLE
    check(close(body.Shape.Volume, want, 1e-6), f"H2 four holes: volume {body.Shape.Volume:.3f} == {want:.3f}")
    check(len(hole_walls(body.Shape)) == 4 and len(body.Shape.Solids) == 1 and body.Shape.isValid(), "H2 four hole faces, one valid solid")

# H3: a through hole in a non-Body solid (Part::Cut).
env, r, _body, cut = hole_plate("H3NonBody", position=(30, 20), body=False)
if check(cut is not None and cut.TypeId == "Part::Cut" and close(cut.Shape.Volume, PLATE - HOLE, 1e-6),
         "H3 setup: a through hole in a Part solid is a Part::Cut"):
    r = env.run("CAD.PATTERN.LINEAR", base=cut.Name, count=2, spacing=mm(40), axis="X",
                faces=[wall_at(cut.Shape, 30)], quiet=True)
    if check(r.succeeded, "H3 the wall of a non-Body through hole patterns: " + r.message[:200]):
        pat = pattern_result(env, r)
        want = PLATE - 2 * HOLE
        check(close(pat.Shape.Volume, want, 1e-6), f"H3 two holes: volume {pat.Shape.Volume:.3f} == {want:.3f}")
        check(len(hole_walls(pat.Shape)) == 2 and len(pat.Shape.Solids) == 1 and pat.Shape.isValid(), "H3 two hole faces, one valid solid")
        check(pat.TypeId == "Part::FeaturePython" and pat.Base.Name == cut.Name, "H3 a live feature on the Part::Cut (recorded for regenerate)")
        cut.Base.Length = 120
        env.doc.recompute()
        check(close(pat.Shape.Volume, 120 * 40 * 10 - 2 * HOLE, 1e-6), "H3 the pattern follows a later edit of the plate (regenerate)")

# H3c: the same, circular.
env, r, _body, cut = hole_plate("H3cNonBodyCircular", at=(-50, -20, 0), position=(30, 0), body=False)
r = env.run("CAD.PATTERN.CIRCULAR", base=cut.Name, count=2, axis="Z", angle=Quantity(360.0, "deg"),
            faces=[wall_at(cut.Shape, 30, 0)], quiet=True)
if check(r.succeeded, "H3c a circular pattern of a non-Body hole wall: " + r.message[:200]):
    pat = pattern_result(env, r)
    want = PLATE - 2 * HOLE
    check(close(pat.Shape.Volume, want, 1e-6) and len(hole_walls(pat.Shape)) == 2,
          f"H3c two holes: volume {pat.Shape.Volume:.3f} == {want:.3f}")

# H4: a plate face is not re-targeted to a pattern either.
env, r, body, hole = hole_plate("H4PlateFace")
r = env.run("CAD.PATTERN.LINEAR", base=hole.Name, count=3, spacing=mm(20), axis="X")
top_face = next(i for i, f in enumerate(body.Shape.Faces, 1)
                if f.Surface.TypeId == "Part::GeomPlane" and abs(f.CenterOfMass.z - 10) < 1e-6)
r = env.run("CAD.PATTERN.LINEAR", base=body.Name, count=2, spacing=mm(10), axis="Y", faces=[top_face], quiet=True)
check(not any("copies made by" in w or "belong to" in w for w in r.warnings), "H4 a plate face is not re-targeted to a hole pattern")

# H5: the wall of the ORIGINAL hole still patterns the Hole feature itself.
env, r, body, hole = hole_plate("H5OriginalWall")
r = env.run("CAD.PATTERN.LINEAR", base=hole.Name, count=3, spacing=mm(20), axis="X")
r = env.run("CAD.PATTERN.LINEAR", base=body.Name, count=2, spacing=mm(20), axis="Y",
            faces=[wall_at(body.Shape, 15)], quiet=True)
if check(r.succeeded, "H5 the wall of the original hole patterns the Hole feature: " + r.message[:200]):
    want = PLATE - 4 * HOLE
    check(close(body.Shape.Volume, want, 1e-6) and len(hole_walls(body.Shape)) == 4,
          f"H5 four holes: volume {body.Shape.Volume:.3f} == {want:.3f}")
    check(any("belong to" in w for w in r.warnings), "H5 the result names the Hole feature")

finish("W4 N923 HOLE PATTERN CHECK")
