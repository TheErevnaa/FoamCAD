# SPDX-License-Identifier: LGPL-2.1-or-later
"""A7 FT-11 / FT-12 patterns and mirror scope (headless).

Run:  foamcadcmd Test/a7_pattern_check.py
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402
import Part  # noqa: E402
from a7_env import Env, V, check, close, deg, finish, mm  # noqa: E402


def feat(env, name):
    return env.doc.getObject(name)


def result(env, r):
    """The pattern / mirror result. ADR-DM-001 (PLAN-027): the op also creates a Symmetry / Pattern relation
    group after it, so the last created object is the group; skip objects marked FoamCADRelation."""
    objs = [env.obj(c) for c in (r.created or ())]
    objs = [o for o in objs if o is not None and not getattr(o, "FoamCADRelation", "")]
    return objs[-1] if objs else None


print("[1] linear: second direction, skip, variable spacing, up-to")
env = Env("A7PatLinear")
env.box("Seed", 10, 10, 5)
r = env.run("CAD.PATTERN.LINEAR", base="Seed", axis="X", count=3, spacing=mm(20), axis2="Y", count2=2, spacing2=mm(25))
if check(r.succeeded, "a 3 x 2 grid succeeds: " + r.message[:80]):
    out = result(env, r)
    check(close(out.Shape.Volume, 6 * 500, 1e-6) and len(out.Shape.Solids) == 6, f"six separate seeds (V {out.Shape.Volume:.0f})")
    bb = out.Shape.BoundBox
    check(close(bb.XLength, 50) and close(bb.YLength, 35), f"grid spans 50 x 35 (got {bb.XLength:.1f} x {bb.YLength:.1f})")
    out.Count = 4
    env.doc.recompute()
    check(len(out.Shape.Solids) == 8, "Count is live: 4 x 2 = 8 instances")
env = Env("A7PatSkip")
env.box("Seed", 10, 10, 5)
r = env.run("CAD.PATTERN.LINEAR", base="Seed", axis="X", count=3, spacing=mm(20), axis2="Y", count2=2, spacing2=mm(25), skip="1, 4")
check(r.succeeded and len(result(env, r).Shape.Solids) == 4, "skip '1, 4' leaves 4 of 6 instances: " + r.message[:60])
r = env.run("CAD.PATTERN.LINEAR", base="Seed", axis="X", count=3, spacing=mm(20), skip="0", quiet=True, name="Bad")
check(not r.succeeded and "seed" in r.message, "skipping the seed is refused: " + r.message[:70])
r = env.run("CAD.PATTERN.LINEAR", base="Seed", axis="X", count=3, spacing=mm(20), skip=[7], quiet=True, name="Bad2")
check(not r.succeeded and "outside" in r.message, "a skip beyond the last instance is refused: " + r.message[:70])
r = env.run("CAD.PATTERN.LINEAR", base="Seed", axis="X", count=3, spacing=mm(20), axis2="X", count2=2, spacing2=mm(5), quiet=True, name="Bad3")
check(not r.succeeded and "parallel" in r.message, "parallel second direction refused: " + r.message[:70])
env = Env("A7PatVar")
env.box("Seed", 10, 10, 5)
r = env.run("CAD.PATTERN.LINEAR", base="Seed", axis="X", spacings=[mm(15), mm(30)], spacing=mm(15))
if check(r.succeeded, "variable spacing 15 then 30 succeeds: " + r.message[:80]):
    out = result(env, r)
    xs = sorted(round(s.BoundBox.XMin, 3) for s in out.Shape.Solids)
    check(xs == [0.0, 15.0, 45.0], f"instances at x = {xs}")
env = Env("A7PatUpTo")
env.box("Seed", 10, 10, 5)
env.box("Stop", 5, 30, 30, at=(70, -10, -10))
stop = feat(env, "Stop")
face = next(i for i, f in enumerate(stop.Shape.Faces, 1) if abs(f.normalAt(0, 0).x + 1) < 1e-9)
r = env.run("CAD.PATTERN.LINEAR", base="Seed", axis="X", spacing=mm(20), up_to=f"Stop.Face{face}")
if check(r.succeeded, "up to the Stop face succeeds: " + r.message[:80]):
    out = result(env, r)
    check(len(out.Shape.Solids) == 4, f"4 instances fit before x=70 ({len(out.Shape.Solids)})")
    stop.Placement = FoamApp.Placement(V(110, -10, -10), FoamApp.Rotation())
    env.doc.recompute()
    check(len(out.Shape.Solids) == 6, f"moving the reference live gives 6 ({len(out.Shape.Solids)})")
env.box("Back", 5, 30, 30, at=(-50, -10, -10))
back = feat(env, "Back")
bface = next(i for i, f in enumerate(back.Shape.Faces, 1) if abs(f.normalAt(0, 0).x - 1) < 1e-9)
r = env.run("CAD.PATTERN.LINEAR", base="Seed", axis="X", spacing=mm(20), up_to=f"Back.Face{bface}", quiet=True, name="Bad")
check(not r.succeeded and "ahead" in r.message, "a reference behind the direction is refused: " + r.message[:80])

print("[2] circular skip")
env = Env("A7PatCirc")
env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Spoke", radius=mm(2), height=mm(10), position=(mm(20), mm(0), mm(0)))
r = env.run("CAD.PATTERN.CIRCULAR", base="Spoke", count=6, angle=deg(360), axis="Z", skip="2,4")
if check(r.succeeded, "6 spokes skipping 2 and 4 succeeds: " + r.message[:70]):
    out = result(env, r)
    check(len(out.Shape.Solids) == 4 and close(out.Shape.Volume, 4 * math.pi * 40, 1e-6), f"4 spokes remain (V {out.Shape.Volume:.1f})")

print("[3] driven patterns")
env = Env("A7PatDriven")
env.box("Seed", 10, 10, 5)
line = env.doc.addObject("Part::Feature", "Rail")
line.Shape = Part.makeLine(V(0, 0, 0), V(100, 0, 0))
env.doc.recompute()
r = env.run("CAD.PATTERN.DRIVEN", base="Seed", driver="curve", reference="Rail", count=5)
if check(r.succeeded, "5 instances along a line succeeds: " + r.message[:80]):
    out = result(env, r)
    xs = sorted(round(s.BoundBox.XMin, 3) for s in out.Shape.Solids)
    check(xs == [0.0, 25.0, 50.0, 75.0, 100.0], f"instances along the curve at x = {xs}")
arc = env.doc.addObject("Part::Feature", "Arc")
arc.Shape = Part.makeCircle(30, V(0, 0, 0), V(0, 0, 1), 0, 180)
env.doc.recompute()
env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Fin", length=mm(2), width=mm(8), height=mm(5), position=(mm(28), mm(-4), mm(0)))
r = env.run("CAD.PATTERN.DRIVEN", base="Fin", driver="curve", reference="Arc", count=3, align=True, name="Fins")
if check(r.succeeded, "aligned instances along an arc succeed: " + r.message[:80]):
    out = result(env, r)
    check(len(out.Shape.Solids) == 3, "three fins")
    top = max(out.Shape.Solids, key=lambda s: s.CenterOfMass.y)
    check(abs(top.CenterOfMass.x) < 0.5 and top.BoundBox.XLength > top.BoundBox.YLength,
          f"the fin at the top of the arc is turned to the tangent (box {top.BoundBox.XLength:.1f} x {top.BoundBox.YLength:.1f})")
pts = env.doc.addObject("Part::Feature", "Pts")
pts.Shape = Part.Compound([Part.Vertex(V(50, 0, 0)), Part.Vertex(V(0, 50, 0)), Part.Vertex(V(50, 50, 0))])
env.doc.recompute()
r = env.run("CAD.PATTERN.DRIVEN", base="Seed", driver="points", reference="Pts", name="AtPoints")
if check(r.succeeded, "instances at the points of an object succeed: " + r.message[:80]):
    out = result(env, r)
    check(len(out.Shape.Solids) == 4, f"seed + 3 points (4 solids, got {len(out.Shape.Solids)})")
    cs = sorted((round(s.CenterOfMass.x), round(s.CenterOfMass.y)) for s in out.Shape.Solids)
    check((50, 50) in cs and (50, 0) in cs and (0, 50) in cs,
          f"the seed's centre lands on each point {cs}")
r = env.run("CAD.PATTERN.DRIVEN", base="Seed", driver="points", points=[(mm(40), mm(0), mm(0)), (mm(0), mm(40), mm(0))], name="AtList")
check(r.succeeded and len(result(env, r).Shape.Solids) == 3, "an explicit points list works: " + r.message[:60])
r = env.run("CAD.PATTERN.DRIVEN", base="Seed", driver="table", table=[[mm(30), mm(0), mm(0)], [mm(60), mm(0), mm(0), deg(45)]], name="Tab")
if check(r.succeeded, "a table of offsets (one rotated) succeeds: " + r.message[:80]):
    out = result(env, r)
    check(len(out.Shape.Solids) == 3 and close(out.Shape.Volume, 1500, 1e-6), "seed + 2 table rows, volumes intact")
    rotated = max(out.Shape.Solids, key=lambda s: s.BoundBox.XMin)
    check(rotated.BoundBox.XLength > 11, f"the second row is turned 45 degrees (X span {rotated.BoundBox.XLength:.1f})")
r = env.run("CAD.PATTERN.DRIVEN", base="Seed", driver="bogus", quiet=True, name="Bad")
check(not r.succeeded and "driver" in r.message, "an unknown driver is refused")
r = env.run("CAD.PATTERN.DRIVEN", base="Seed", driver="curve", count=3, quiet=True, name="Bad2")
check(not r.succeeded and "reference" in r.message, "a curve driver without a curve is refused: " + r.message[:70])

print("[4] fill")
env = Env("A7PatFill")
env.box("Plate", 100, 60, 5)
env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Pin", radius=mm(2), height=mm(10), position=(mm(10), mm(10), mm(5)))
plate = feat(env, "Plate")
topface = next(i for i, f in enumerate(plate.Shape.Faces, 1) if abs(f.normalAt(0, 0).z - 1) < 1e-9)
r = env.run("CAD.PATTERN.DRIVEN", base="Pin", driver="fill", reference=f"Plate.Face{topface}", spacing=mm(20), margin=mm(8))
if check(r.succeeded, "a square fill succeeds: " + r.message[:80]):
    out = result(env, r)
    check(len(out.Shape.Solids) == 15, f"5 x 3 pins ({len(out.Shape.Solids)})")
    inside = all(8 - 1e-6 <= s.CenterOfMass.x <= 92 + 1e-6 and 8 - 1e-6 <= s.CenterOfMass.y <= 52 + 1e-6 for s in out.Shape.Solids)
    check(inside, "every pin is inside the 8 mm margin")
    check(all(abs(s.CenterOfMass.z - 10) < 1e-6 for s in out.Shape.Solids), "pins keep their height on the face")
r = env.run("CAD.PATTERN.DRIVEN", base="Pin", driver="fill", reference=f"Plate.Face{topface}", spacing=mm(20), margin=mm(8),
            layout="hex", name="Hex")
if check(r.succeeded, "a hex fill succeeds: " + r.message[:80]):
    out = result(env, r)
    ys = sorted({round(s.CenterOfMass.y, 2) for s in out.Shape.Solids if abs(s.CenterOfMass.y - 10) > 0.01})  # not the seed
    check(len(ys) == 3 and abs((ys[1] - ys[0]) - 20 * math.sqrt(3) / 2) < 0.01, f"hex rows are 17.32 apart ({ys})")
r = env.run("CAD.PATTERN.DRIVEN", base="Pin", driver="fill", reference=f"Plate.Face{topface}", spacing=mm(20), margin=mm(40), quiet=True, name="Bad")
check(not r.succeeded, "a margin that leaves no room is refused: " + r.message[:80])

print("[5] pattern of faces")
env = Env("A7PatFaces")
env.box("Block", 60, 40, 10)
env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Peg", radius=mm(4), height=mm(6), position=(mm(10), mm(10), mm(10)))
r = env.run("CAD.BOOLEAN.FUSE", base="Block", tool="Peg", name="Boss")
if not check(r.succeeded, "boss fixture fused: " + r.message[:80]):
    r = None
boss = feat(env, "Boss")
peg_faces = [i for i, f in enumerate(boss.Shape.Faces, 1)
             if (type(f.Surface).__name__ == "Cylinder") or (abs(f.CenterOfMass.z - 16) < 1e-6 and abs(f.normalAt(0, 0).z - 1) < 1e-9)]
check(len(peg_faces) == 2, f"found the boss side and top faces {peg_faces}")
r = env.run("CAD.PATTERN.LINEAR", base="Boss", axis="X", count=3, spacing=mm(20), faces=peg_faces, name="BossPat")
if check(r.succeeded, "a pattern of the boss faces succeeds: " + r.message[:90]):
    out = result(env, r)
    want = 24000 + 3 * math.pi * 16 * 6
    check(close(out.Shape.Volume, want, 1e-4), f"V {out.Shape.Volume:.1f} == block + 3 pegs ({want:.1f})")
    check(len(out.Shape.Solids) == 1 and out.Shape.isValid(), "one valid solid")
env = Env("A7PatPocket")
env.box("Block", 60, 40, 10)
env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Bore", radius=mm(3), height=mm(5), position=(mm(20), mm(20), mm(5)))
env.run("CAD.BOOLEAN.CUT", base="Block", tool="Bore", name="Pocketed")
pk = feat(env, "Pocketed")
pk_faces = [i for i, f in enumerate(pk.Shape.Faces, 1)
            if (type(f.Surface).__name__ == "Cylinder") or (abs(f.CenterOfMass.z - 5) < 1e-6 and abs(f.normalAt(0, 0).z - 1) < 1e-9)]
r = env.run("CAD.PATTERN.LINEAR", base="Pocketed", axis="X", count=3, spacing=mm(15), faces=pk_faces, name="PocketPat")
if check(r.succeeded, "a pattern of the pocket faces succeeds: " + r.message[:90]):
    out = result(env, r)
    want = 24000 - 3 * math.pi * 9 * 5
    check(close(out.Shape.Volume, want, 1e-4), f"V {out.Shape.Volume:.1f} == block - 3 pockets ({want:.1f})")
r = env.run("CAD.PATTERN.CIRCULAR", base="Pocketed", count=4, axis="Z", centre=(mm(30), mm(20), mm(0)), faces=pk_faces, skip=[2], name="PocketRing")
if check(r.succeeded, "a circular pattern of the pocket faces with a skipped instance succeeds: " + r.message[:90]):
    check(close(result(env, r).Shape.Volume, 24000 - 3 * math.pi * 9 * 5, 1e-4), "3 pockets (4 minus the skipped one) are cut")
r = env.run("CAD.PATTERN.LINEAR", base="Pocketed", axis="X", count=3, spacing=mm(20), faces=[1], quiet=True, name="Bad")
check(not r.succeeded, "a face that cannot close onto a feature is refused: " + r.message[:90])

print("[6] mirror scope")
env = Env("A7Mirror")
pdbox = env.box("PdBox", 10, 10, 10, at=(200, 0, 0))
sk = env.run("CAD.SKETCH.CONSTRAIN", name="BossSk", width=mm(4), height=mm(4), support=pdbox, support_face=6).created[0].identifier
r = env.run("CAD.PAD", base=pdbox, profile=sk, length=mm(5))
if check(r.succeeded, "a boss is padded onto the box"):
    boss, body = env.obj(r.created[0]), env.obj(r.created[1])
    # BUG-3624 (ADR-DM-001): a whole Body mirrors to a separate body unless "Fuse with original" (fuse=True),
    # which keeps PartDesign's Whole-shape Mirrored inside the Body.
    r = env.run("CAD.MIRROR", base=boss.Name, plane="YZ", scope="bodies", fuse=True)
    if check(r.succeeded, "scope=bodies with fuse mirrors the whole Body into it: " + r.message[:80]):
        check(close(body.Shape.Volume, 1080 + 1000, 1e-6) and close(body.Shape.BoundBox.XMin, 190),
              f"the whole box is mirrored across x=200 (V {body.Shape.Volume:.0f} == 2080; the boss straddles the plane and overlaps its mirror)")
        check(result(env, r).TransformMode == "Whole shape", "TransformMode is Whole shape")
env = Env("A7MirrorSeparate")
pdbox = env.box("PdBox", 10, 10, 10, at=(200, 0, 0))
sk = env.run("CAD.SKETCH.CONSTRAIN", name="BossSk", width=mm(4), height=mm(4), support=pdbox, support_face=6).created[0].identifier
r = env.run("CAD.PAD", base=pdbox, profile=sk, length=mm(5))
if check(r.succeeded, "a boss is padded onto the box (separate-body case)"):
    boss, body = env.obj(r.created[0]), env.obj(r.created[1])
    r = env.run("CAD.MIRROR", base=boss.Name, plane="YZ", scope="bodies")
    if check(r.succeeded, "scope=bodies without fuse mirrors the whole Body: " + r.message[:80]):
        copy = result(env, r)
        check(close(body.Shape.Volume, 1080, 1e-6), f"BUG-3624: the source Body is unchanged (V {body.Shape.Volume:.0f} == 1080)")
        check(copy is not None and copy.TypeId == "Part::Mirroring" and copy.Source == body
              and close(copy.Shape.Volume, 1080, 1e-6),
              f"BUG-3624: the copy is a separate Part::Mirroring of the Body (V {copy.Shape.Volume if copy else 0:.0f} == 1080)")
        groups = [env.obj(c) for c in r.created if getattr(env.obj(c), "FoamCADRelation", "") == "mirror"]
        check(len(groups) == 1 and body in groups[0].Group and copy in groups[0].Group,
              "ADR-DM-001: the Body and its mirror sit in one Symmetry group")
env = Env("A7MirrorFeat")
env.box("Loose", 10, 10, 10)
r = env.run("CAD.MIRROR", base="Loose", plane="YZ", scope="features", quiet=True)
check(not r.succeeded and "Body" in r.message, "scope=features on a solid outside a Body is refused: " + r.message[:90])
r = env.run("CAD.MIRROR", base="Loose", plane="YZ", scope="sideways", quiet=True, name="Bad")
check(not r.succeeded and "scope" in r.message, "an unknown scope is refused")
r = env.run("CAD.MIRROR", base="Loose", plane="YZ", scope="bodies")
check(r.succeeded, "scope=bodies on a loose solid mirrors it: " + r.message[:60])

finish("A7 PATTERN CHECK")
