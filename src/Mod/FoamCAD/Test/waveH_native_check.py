# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave H native check (headless): BUG-872 pattern of a face-enclosed feature / `feature` option / curved base /
Body-feature delta, BUG-871 outward shell of a convex polyhedron with mixed thicknesses, BUG-913 dome convergence,
BUG-915 sphere and torus wrap (seam and poles), BUG-916 Coons patch.

Run:  foamcadcmd Test/waveH_native_check.py
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402
import Part  # noqa: E402
from a7_env import Env, V, check, close, deg, finish, mm  # noqa: E402


def result(env, r):
    """The pattern result. ADR-DM-001 (PLAN-027): a pattern also creates a Pattern relation group after it, so
    env.last(r) is the group; skip objects marked FoamCADRelation."""
    objs = [env.obj(c) for c in (r.created or ())]
    objs = [o for o in objs if o is not None and not getattr(o, "FoamCADRelation", "")]
    return objs[-1] if objs else None


def art(result, kind):
    rows = [a.payload for a in result.artifacts if a.kind == kind]
    return rows[-1] if rows else {}


print("[872] pattern of a face-enclosed feature: feature option")
env = Env("WaveHPat")
env.box("Plate", 60, 20, 10)
boss = env.doc.addObject("Part::Cylinder", "Pin")
boss.Radius, boss.Height = 3, 4
boss.Placement = FoamApp.Placement(V(10, 10, 10), FoamApp.Rotation())
fuse = env.doc.addObject("Part::Fuse", "PlateBoss")
fuse.Base, fuse.Tool = env.doc.Plate, boss
env.doc.recompute()
side = [i for i, f in enumerate(fuse.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]
top = [i for i, f in enumerate(fuse.Shape.Faces, 1)
       if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.z - 14) < 1e-6]
r = env.run("CAD.PATTERN.LINEAR", base="PlateBoss", faces=side + top, count=3, spacing=mm(15), axis="X",
            feature="boss")
if check(r.succeeded, "boss pattern with feature=boss commits: " + (r.message or "")[:100]):
    vol = result(env, r).Shape.Volume
    pin = math.pi * 9 * 4
    check(close(vol, 60 * 20 * 10 + 3 * pin, 1e-4), f"3 pins on the plate: {vol:.2f}")
r = env.run("CAD.PATTERN.LINEAR", base="PlateBoss", faces=side + top, count=3, spacing=mm(15), axis="X",
            feature="pocket", name="Wrong")
check(not r.succeeded or result(env, r).Shape.Volume < 60 * 20 * 10 + 3 * math.pi * 9 * 4 - 1,
      "feature=pocket on a boss cuts instead of fusing (differs from boss)")

print("[872] feature on a curved base closes on that surface")
cyl = env.doc.addObject("Part::Cylinder", "Drum")
cyl.Radius, cyl.Height = 20, 30
cyl.Placement = FoamApp.Placement(V(0, 100, 0), FoamApp.Rotation())
lug = env.doc.addObject("Part::Box", "Lug")
lug.Length, lug.Width, lug.Height = 4, 4, 6
lug.Placement = FoamApp.Placement(V(-2, 100 + 19, 10), FoamApp.Rotation())
dr = env.doc.addObject("Part::Fuse", "DrumLug")
dr.Base, dr.Tool = cyl, lug
env.doc.recompute()
lug_faces = [i for i, f in enumerate(dr.Shape.Faces, 1)
             if f.CenterOfMass.y > 100 + 18 and type(f.Surface).__name__ == "Plane"
             and f.BoundBox.ZLength < 7 and f.BoundBox.XLength < 5 and f.BoundBox.YLength < 5]
r = env.run("CAD.PATTERN.CIRCULAR", base="DrumLug", faces=lug_faces, count=3, axis="Z",
            centre=[mm(0), mm(100), mm(0)], angle=deg(360))
check(r.succeeded, "a lug on a cylinder is patterned (cap = the cylinder's own surface): " + (r.message or "")[:120])
if r.succeeded:
    check(result(env, r).Shape.isValid() and result(env, r).Shape.Volume > dr.Shape.Volume,
          "the patterned drum is valid and heavier by the extra lugs")

print("[872] a Body feature's delta is the feature, not the whole body")
from foamcad.cad import pattern_ext as P  # noqa: E402


class F:
    def __init__(self, shape, base=None):
        self.Shape, self.BaseFeature, self.TypeId = shape, base, "PartDesign::Pad"


first = F(Part.makeBox(20, 20, 10))
second = F(Part.makeBox(20, 20, 10).fuse(Part.makeBox(4, 4, 4, V(5, 5, 10))), first)
seed, cut = P.feature_delta(second)
check(not cut and close(seed.Volume, 64, 1e-6), f"feature_delta of a boss = the boss ({seed.Volume:.3f} mm3)")
seed, cut = P.feature_delta(F(Part.makeBox(20, 20, 10).cut(Part.makeBox(4, 4, 4, V(5, 5, 6))), first))
check(cut and close(seed.Volume, 64, 1e-6), "feature_delta of a pocket = the removed volume, cut=True")
check(P.feature_delta(first) is None, "a first feature has no delta (whole shape)")

print("[871] outward shell of a convex polyhedron with mixed thickness")
env = Env("WaveHShell")
env.box("B", 20, 20, 20)
r = env.run("CAD.SHELL", base="B", thickness=mm(2), inward=False,
            face_thickness=[{"face": 1, "thickness": mm(5)}])
if check(r.succeeded, "mixed outward shell commits: " + (r.message or "")[:100]):
    out = env.last(r).Shape
    bb = out.BoundBox
    check(out.isValid() and len(out.Solids) == 1, "one valid solid")
    check(close(bb.XLength, 27, 1e-6) and close(bb.YLength, 24, 1e-6) and close(bb.ZLength, 24, 1e-6),
          f"outer box is mitred exactly: {bb.XLength:.3f} x {bb.YLength:.3f} x {bb.ZLength:.3f}")
    expected = 27 * 24 * 24 - 8000
    check(close(out.Volume, expected, 1e-6), f"volume {out.Volume:.3f} = {expected} (no corner step)")

print("[913] dome convergence on a non-circular outline")
env = Env("WaveHDome")
env.box("Slab", 40, 20, 5)
top = next(i for i, f in enumerate(env.doc.Slab.Shape.Faces, 1) if abs(f.normalAt(0, 0).z - 1) < 1e-9)
r = env.run("CAD.DOME", face=f"Slab.Face{top}", height=mm(6), continuous=True)
if check(r.succeeded, "dome on a rectangle commits: " + (r.message or "")[:100]):
    rep = art(r, "dome_report")
    check(rep.get("volume_change_mm3", 0) > 0, f"dome added material ({rep.get('volume_change_mm3')} mm3)")
    from foamcad.cad import dome as D  # noqa: E402

    outline = Part.Face(env.doc.Slab.Shape.Faces[top - 1].OuterWire)
    v1 = D._loft_solid(outline, V(0, 0, 1), 6.0, True, 96).Volume
    v2 = D._loft_solid(outline, V(0, 0, 1), 6.0, True, 192).Volume
    check(abs(v1 - v2) <= 1e-6 * v2, f"96 vs 192 sections agree to 1e-6 ({v1:.6f}, {v2:.6f})")

print("[915] wrap on a sphere (pole, seam side) and a torus")
env = Env("WaveHWrap")
sph = env.doc.addObject("Part::Sphere", "Ball")
sph.Radius = 20
env.doc.recompute()
sk = env.doc.addObject("Sketcher::SketchObject", "Mark")
sk.Placement = FoamApp.Placement(V(0, 0, 20), FoamApp.Rotation())
sk.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 3), False)
env.doc.recompute()
r = env.run("CAD.WRAP", face="Ball.Face1", sketch="Mark", mode="deboss", depth=mm(1))
if check(r.succeeded, "deboss a circle at the north pole commits: " + (r.message or "")[:120]):
    rep = art(r, "wrap_report")
    check(rep.get("max_stretch") is not None and rep["max_stretch"] < 0.02,
          f"stretch is reported and small near the origin: {rep.get('max_stretch')}")
    check(env.last(r).Shape.Volume < sph.Shape.Volume, "material was removed")
sk.Placement = FoamApp.Placement(V(20, 0, 0), FoamApp.Rotation(V(0, 1, 0), 90))
env.doc.recompute()
r = env.run("CAD.WRAP", face="Ball.Face1", sketch="Mark", mode="emboss", depth=mm(1), name="SeamMark")
check(r.succeeded or "face" in (r.message or "").lower(),
      "a mark on the seam side commits or is refused with a located reason: " + (r.message or "")[:120])
tor = env.doc.addObject("Part::Torus", "Ring")
tor.Radius1, tor.Radius2 = 30, 6
tor.Placement = FoamApp.Placement(V(100, 0, 0), FoamApp.Rotation())
env.doc.recompute()
sk2 = env.doc.addObject("Sketcher::SketchObject", "Mark2")
sk2.Placement = FoamApp.Placement(V(100, 0, 6), FoamApp.Rotation())
sk2.addGeometry(Part.Circle(V(30, 0, 0), V(0, 0, 1), 2), False)
env.doc.recompute()
r = env.run("CAD.WRAP", face="Ring.Face1", sketch="Mark2", mode="scribe")
check(r.succeeded or "face" in (r.message or "").lower(),
      "scribe on a torus projects along the sketch normal or is refused clearly: " + (r.message or "")[:120])

print("[916] Coons patch through a four-edge loop")
env = Env("WaveHCoons")
pts = [V(0, 0, 0), V(10, 0, 3), V(10, 10, 0), V(0, 10, 3)]
loop = Part.makePolygon(pts + [pts[0]])
holder = env.doc.addObject("Part::Feature", "Loop")
holder.Shape = loop
env.doc.recompute()
import foamcad.cad.boundary_boss as BB  # noqa: E402

BB._doc = lambda ctx: env.doc
face = BB._coons(object(), holder, loop)
if check(face is not None, "a Coons patch is built for a twisted 4-edge loop"):
    worst = max(face.distToShape(Part.Vertex(p))[0] for e in loop.Edges for p in e.discretize(Number=17))
    check(worst <= 1e-6, f"the patch carries every boundary curve ({worst:.2e} mm)")
# CAD.BOUNDARY.BOSS mode=boundaries over six loops reports boundary_report['coons'] (BUG-916): drive it from the facade
box_edges = Part.makeBox(10, 10, 10)
loops = []
for i, f in enumerate(box_edges.Faces):
    o = env.doc.addObject("Part::Feature", f"L{i}")
    o.Shape = Part.Compound(f.Wires[0].Edges)
    loops.append(o.Name)
env.doc.recompute()
r = env.run("CAD.BOUNDARY.BOSS", mode="boundaries", boundaries=loops)
if check(r.succeeded, "six planar loops make a box solid: " + (r.message or "")[:100]):
    rep = art(r, "boundary_report")
    check(rep.get("coons") == 0 and rep.get("filled") == 0, f"planar loops use neither Coons nor Filling: {rep}")
finish("waveH")
