# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2442: Pull on a curved face commits DIRECT.OFFSET.FACE through the facade (headless).

A freeform (BSpline) top, a sphere cap, a whole sphere, a torus and a cone are offset along their own normals:
the moved face lies the typed distance from the old one, material changes on the distance's side, the commit is
one undo step and undo restores the body. An offset the kernel cannot make is refused with the reason and leaves
the document as it was. A flat face still goes the planar-pull way. A freeform face with holes (normal and
oblique) goes the band route, keeps its holes and lands the distance away; on a face without holes the band route
and the kernel route agree in volume and face by face.

Run:  foamcadcmd Test/pull_curved_face_check.py
"""
import math
import sys
import time
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402


def bspline_block():
    points = [[V(x * 10.0, y * 10.0, 20.0 + 3.0 * math.sin(x * 0.8) * math.cos(y * 0.9)) for y in range(4)]
              for x in range(5)]
    surface = Part.BSplineSurface()
    surface.interpolate(points)
    return Part.makeBox(40, 30, 50).common(surface.toShape().extrude(V(0, 0, -40))).Solids[0]


def perforated(holes, flip=False):
    """An 80 x 60 block with a lofted BSpline top, drilled by r = 4 holes (x, y, tilt along x). ``flip`` runs the
    surface's v the other way, so its own normal points into the body and the face is stored reversed."""
    points = [[V(x * 20.0, y * 20.0, 30.0 + 4.0 * math.sin(x * 0.7) * math.cos(y * 0.8))
               for y in (range(3, -1, -1) if flip else range(4))] for x in range(5)]
    surface = Part.BSplineSurface()
    surface.interpolate(points)
    body = Part.makeBox(80, 60, 60).common(surface.toShape().extrude(V(0, 0, -50))).Solids[0]
    for x, y, tilt in holes:
        body = body.cut(Part.makeCylinder(4, 100, V(x - 20 * tilt, y, -20), V(tilt, 0, 1))).Solids[0]
    return body


HOLES = [(15, 15, 0), (40, 15, 0), (65, 15, 0), (15, 45, 0.3), (40, 45, 0.3), (65, 45, 0.3)]


def top_index(solid):
    return max((i for i, f in enumerate(solid.Faces, 1) if type(f.Surface).__name__ == "BSplineSurface"),
               key=lambda i: solid.Faces[i - 1].Area)


def worst_gap(a, b):
    """The largest distance from samples inside the faces of ``a`` to the boundary of ``b``."""
    worst = 0.0
    for face in a.Faces:
        u0, u1, v0, v1 = face.ParameterRange
        for s, t in ((0.5, 0.5), (0.3, 0.6), (0.7, 0.3)):
            point = face.valueAt(u0 + (u1 - u0) * s, v0 + (v1 - v0) * t)
            if face.isInside(point, 1e-6, True):
                worst = max(worst, min(shell.distToShape(Part.Vertex(point))[0] for shell in b.Shells))
    return worst


def fixture(env, name, solid):
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = solid
    env.doc.recompute()
    return obj


def face_of(solid, kind):
    return next(i for i, f in enumerate(solid.Faces, 1) if type(f.Surface).__name__ == kind)


def gap(old_face, new_shape, kind):
    """Distances from samples of ``old_face`` to the ``kind`` faces of ``new_shape``."""
    faces = [f for f in new_shape.Faces if type(f.Surface).__name__ in (kind, "OffsetSurface")]
    u0, u1, v0, v1 = old_face.ParameterRange
    points = [Part.Vertex(old_face.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b))
              for a, b in ((0.5, 0.5), (0.3, 0.6), (0.7, 0.3))]
    return [min(f.distToShape(p)[0] for f in faces) for p in points]


def offset_case(env, label, solid, kind, distance):
    obj = fixture(env, label, solid)
    index = face_of(obj.Shape, kind)
    before, volume, undo = obj.Shape.copy(), obj.Shape.Volume, env.doc.UndoCount
    started = time.perf_counter()
    r = env.run("DIRECT.OFFSET.FACE", base=label, faces=[index], distance=mm(distance))
    took = time.perf_counter() - started
    if not check(r.succeeded, f"{label}: offset of Face{index} ({kind}) by {distance:+g} mm commits ({took:.2f} s)"):
        return
    out = env.last(r)
    gaps = gap(before.Faces[index - 1], out.Shape, kind)
    check(all(close(g, abs(distance), 1e-4) for g in gaps),
          f"{label}: the moved face is {abs(distance):g} mm from the old one: {[round(g, 6) for g in gaps]}")
    check((out.Shape.Volume - volume) * distance > 0,
          f"{label}: material changes on the distance's side (dV {out.Shape.Volume - volume:+.3f})")
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, f"{label}: one valid solid")
    check(env.doc.UndoCount == undo + 1, f"{label}: one undo step ({undo} -> {env.doc.UndoCount})")
    edit = out.Name
    env.doc.undo()
    env.doc.recompute()
    check(env.doc.getObject(edit) is None and close(obj.Shape.Volume, volume, 1e-9) and obj.Visibility,
          f"{label}: undo removes the edit and shows the body again")


print("[1] curved faces offset along their own normals")
env = Env("PullCurved")
offset_case(env, "Freeform", bspline_block(), "BSplineSurface", 5.0)
offset_case(env, "FreeformIn", bspline_block(), "BSplineSurface", -3.0)
cap = Part.makeBox(40, 40, 20).fuse(Part.makeSphere(15, V(20, 20, 20))).removeSplitter().Solids[0]
offset_case(env, "Cap", cap, "Sphere", 2.0)
offset_case(env, "CapIn", cap, "Sphere", -2.0)
offset_case(env, "Ball", Part.makeSphere(10), "Sphere", 2.0)
offset_case(env, "Ring", Part.makeTorus(20, 5), "Toroid", 1.0)
offset_case(env, "Cone", Part.makeCone(10, 5, 20), "Cone", 2.0)

print("[2] an offset the kernel cannot make is refused, model unchanged")
env = Env("PullCurvedRefused")
ball = fixture(env, "Ball", Part.makeSphere(10))
names, undo = [o.Name for o in env.doc.Objects], env.doc.UndoCount
started = time.perf_counter()
r = env.run("DIRECT.OFFSET.FACE", base="Ball", faces=[1], distance=mm(-12), quiet=True)
took = time.perf_counter() - started
check(not r.succeeded and "Face1" in r.message, f"offsetting a 10 mm ball by -12 mm is refused ({took:.2f} s): "
      f"{r.message[:160]}")
check([o.Name for o in env.doc.Objects] == names and env.doc.UndoCount == undo and ball.Visibility,
      "the refusal leaves the document as it was")

print("[2b] a face whose tangent neighbours the kernel offsets with it is refused, model unchanged")
env = Env("PullCurvedChain")
block = Part.makeBox(20, 20, 20)
rounded = fixture(env, "Rounded", block.makeFillet(5, [e for e in block.Edges
                                                       if abs(e.CenterOfMass.z - 20) < 1e-6
                                                       and abs(e.CenterOfMass.y - 10) < 1e-6
                                                       and abs(e.CenterOfMass.x - 20) < 1e-6]))
index = face_of(rounded.Shape, "Cylinder")
names, undo = [o.Name for o in env.doc.Objects], env.doc.UndoCount
started = time.perf_counter()
r = env.run("DIRECT.OFFSET.FACE", base="Rounded", faces=[index], distance=mm(1), quiet=True)
took = time.perf_counter() - started
check(not r.succeeded and "neighbouring face" in r.message,
      f"offsetting a round tangent to its walls is refused ({took:.2f} s): {r.message[:160]}")
check([o.Name for o in env.doc.Objects] == names and env.doc.UndoCount == undo and rounded.Visibility,
      "the refusal leaves the document as it was")

print("[4] a freeform face with holes (normal and oblique) goes the band route and keeps its holes")
env = Env("PullPerforated")
from foamcad.direct import stack  # noqa: E402

for label, holes, flip in (("Perf1", HOLES[:1], False), ("Perf6", HOLES, False), ("Perf1Flip", HOLES[:1], True)):
    for distance in (3.0, -3.0):
        name = f"{label}{'Out' if distance > 0 else 'In'}"
        obj = fixture(env, name, perforated(holes, flip))
        index = top_index(obj.Shape)
        old = obj.Shape.Faces[index - 1]
        if flip:
            check(old.Orientation == "Reversed", f"{name}: the top is stored reversed ({old.Orientation})")
        check(stack._offset_route(obj.Shape, [old]) == "band", f"{name}: the route is decided up front: band")
        volume, undo = obj.Shape.Volume, env.doc.UndoCount
        started = time.perf_counter()
        r = env.run("DIRECT.OFFSET.FACE", base=name, faces=[index], distance=mm(distance))
        took = time.perf_counter() - started
        if not check(r.succeeded, f"{name}: offset of the {len(holes)}-hole top by {distance:+g} mm commits "
                                  f"({took:.2f} s)"):
            continue
        out = env.last(r).Shape
        u0, u1, v0, v1 = old.ParameterRange
        gaps = []
        for a, b in ((0.5, 0.5), (0.2, 0.8), (0.8, 0.2), (0.3, 0.3)):
            point = old.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b)
            if old.isInside(point, 1e-6, True):
                landed = point + old.normalAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b) * distance
                gaps.append(min(shell.distToShape(Part.Vertex(landed))[0] for shell in out.Shells))
        check(gaps and all(g < 1e-4 for g in gaps), f"{name}: points moved {distance:+g} mm along the normal lie on "
                                                    f"the new face: {[round(g, 6) for g in gaps]}")
        new_top = stack._skin_distance(out, landed)[1]
        check(len(new_top.Wires) - 1 == len(holes), f"{name}: the moved face keeps its {len(holes)} holes "
                                                   f"({len(new_top.Wires) - 1})")
        check(out.isValid() and len(out.Solids) == 1 and (out.Volume - volume) * distance > 0,
              f"{name}: one valid solid, material on the distance's side (dV {out.Volume - volume:+.2f})")
        check(env.doc.UndoCount == undo + 1, f"{name}: one undo step")

print("[5] band route against kernel route on a face both can offset (no holes)")
body = perforated([])
face = body.Faces[top_index(body) - 1]
for distance in (3.0, -3.0):
    started = time.perf_counter()
    kernel = stack._kernel_offset(body, [face], distance, "top")
    k_took = time.perf_counter() - started
    started = time.perf_counter()
    band = stack._band_offset(body, [face], distance, "top")
    b_took = time.perf_counter() - started
    dv = abs(band.Volume - kernel.Volume)
    there, back = worst_gap(band, kernel), worst_gap(kernel, band)
    check(kernel.isValid() and band.isValid() and dv < 1e-3 * abs(kernel.Volume - body.Volume) and max(there, back) < 1e-3,
          f"d={distance:+g}: kernel dV {kernel.Volume - body.Volume:+.4f} ({k_took:.2f} s), band dV "
          f"{band.Volume - body.Volume:+.4f} ({b_took:.2f} s); |dV| {dv:.4f}; face distance band->kernel "
          f"{there:.6f} kernel->band {back:.6f}")

print("[3] a flat face still goes the planar-pull way")
env = Env("PullCurvedFlat")
env.box("Cube", 20, 20, 20)
r = env.run("DIRECT.OFFSET.FACE", base="Cube", faces=[int(env.top("Cube")[4:])], distance=mm(5))
if check(r.succeeded, "offset of a flat top commits"):
    check(close(env.last(r).Shape.Volume, 20 * 20 * 25, 1e-6), "and adds the 20x20x5 slab")

finish("pull_curved_face_check")
