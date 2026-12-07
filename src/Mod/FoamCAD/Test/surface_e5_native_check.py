# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check for wave E5 (surfaces): the kernel side of the E5 register rows.

Through the Facade, on real FoamCAD geometry:

- BUG-1063: ``CAD.SURFACE.TOLERANCE`` measures real gaps (3D curve against its curves on the faces, vertex to
  edge ends, open seams between free edges), not only the stored tolerance;
- BUG-944: ``CAD.SURFACE.DEFORM`` re-sews the deformed faces of a connected selection into one shell;
- BUG-942: a ``CAD.SURFACE.TRANSFORM`` copy follows its source; a per-axis scale keeps planar faces planes;
- BUG-933: per-face offsets of one side are joined into one skin;
- BUG-931: whole-boundary extend of a trimmed (non-rectangular) face.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if os.environ.get("E5_USE_SRC") == "1":  # develop against src/ instead of the build copy
    for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
        del sys.modules[_name]
    HERE = Path(os.environ.get("E5_ROOT") or r"N:\FoamCAD\foamcad-src\src\Mod\FoamCAD")
    if str(HERE) in sys.path:
        sys.path.remove(str(HERE))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def bind(doc):
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return facade, run


def ok(result, label):
    check(f"{label} succeeds" + ("" if result.succeeded else f" -- {result.message}"), result.succeeded)
    return result


def refused(result, label, fragment=""):
    good = (not result.succeeded) and fragment.lower() in (result.message or "").lower()
    check(f"{label} is refused" + (f" ({fragment!r})" if fragment else "") + f" -- {result.message}", good)


def artifact(result, kind):
    for a in getattr(result, "artifacts", ()) or ():
        if getattr(a, "kind", None) == kind:
            return a.payload
    return None


def valid(shape):
    """isValid() that reads a null shape (a failed op) as not valid instead of raising."""
    return (not shape.isNull()) and shape.isValid()


def feat(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def square(x0, y0, size=10.0, z=0.0):
    return Part.Face(Part.makePolygon([V(x0, y0, z), V(x0 + size, y0, z), V(x0 + size, y0 + size, z),
                                       V(x0, y0 + size, z), V(x0, y0, z)]))


# ---------------------------------------------------------------- BUG-1063


def tolerance_gap_checks(doc, run):
    """The report measures gaps: a loose stored tolerance on a clean box is not a gap; an open seam is."""
    loose = Part.makeBox(10, 10, 10)
    loose.fixTolerance(0.5)
    box = feat(doc, "LooseBox", loose)
    rep = artifact(ok(run("CAD.SURFACE.TOLERANCE", target=box.Name), "Tolerance report of a loose-tolerance box"),
                   "surface_tolerance_report") or {}
    check("gap: stored tolerance is the loose 0.5 mm (max_edge_mm %s)" % rep.get("max_edge_mm"),
          (rep.get("max_edge_mm") or 0) >= 0.5 - 1e-9)
    check("gap: the measured edge gap of the clean box is ~0 (max_gap_mm %s)" % rep.get("max_gap_mm"),
          rep.get("max_gap_mm") is not None and rep["max_gap_mm"] < 1e-6)
    check("gap: every edge of the box bounds two faces, no open seams (free %s, open %s)"
          % (rep.get("free_edges"), rep.get("open_gaps")), rep.get("free_edges") == 0 and rep.get("open_gaps") == [])
    check("gap: the worst-gap list carries the stored tolerance beside the measured gap",
          all(abs(w["tolerance_mm"] - 0.5) < 1e-9 for w in rep.get("gap_worst", [])) and rep.get("gap_worst"))

    a, b = square(0, 0), square(10.05, 0)
    pair = feat(doc, "OpenPair", Part.Compound([a, b]))
    rep = artifact(ok(run("CAD.SURFACE.TOLERANCE", target=pair.Name), "Tolerance report of an unsewn pair"),
                   "surface_tolerance_report") or {}
    gaps = rep.get("open_gaps") or []
    first = gaps[0]["gap_mm"] if gaps else None
    check("gap: the 0.05 mm open seam between the two faces is found and measured (%s)" % first,
          first is not None and abs(first - 0.05) < 1e-6)
    check("gap: the open seam is over the 0.01 mm limit and fails the report (%s, passed %s)"
          % (rep.get("open_gaps_over_limit"), rep.get("passed")),
          rep.get("open_gaps_over_limit", 0) >= 1 and rep.get("passed") is False)
    check("gap: the stored tolerances of the unsewn faces still read clean (max_edge_mm %s)" % rep.get("max_edge_mm"),
          (rep.get("max_edge_mm") or 1) <= 1e-6)

    c, d = square(0, 20), square(10.02, 20)
    result = ok(run("CAD.SURFACE.SEW", sources=[feat(doc, "SewC", c).Name, feat(doc, "SewD", d).Name],
                    tolerance=mm(0.1), solid=False, heal=False), "Sew across a 0.02 mm gap")
    sewn = doc.Objects[-1]
    rep = artifact(run("CAD.SURFACE.TOLERANCE", target=sewn.Name), "surface_tolerance_report") or {}
    shared = [w for w in rep.get("gap_worst", []) if w["faces"] == 2]
    check("gap: the sewn seam's measured gap is real and within its stored tolerance (%s)"
          % [(round(w["gap_mm"], 5), round(w["tolerance_mm"], 5)) for w in shared],
          bool(shared) and all(1e-4 < w["gap_mm"] <= w["tolerance_mm"] + 1e-9 for w in shared))
    check("gap: no open seam remains after the sew (%s)" % rep.get("open_gaps"), rep.get("open_gaps") == [])
    del result


# ---------------------------------------------------------------- BUG-944


def cubic_patch(p00, p10, p01, p11, n=4):
    """A degree-3 untrimmed B-spline patch, bilinear through four corners (n x n poles)."""
    def at(a, b):
        return p00 * ((1 - a) * (1 - b)) + p10 * (a * (1 - b)) + p01 * ((1 - a) * b) + p11 * (a * b)
    poles = [[at(i / (n - 1), j / (n - 1)) for j in range(n)] for i in range(n)]
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, [4] + [1] * (n - 4) + [4], [4] + [1] * (n - 4) + [4],
                               [k / (n - 3) for k in range(n - 2)], [k / (n - 3) for k in range(n - 2)],
                               False, False, 3, 3)
    return s.toShape()


def sewn(faces, tol=1e-6):
    shape = Part.Compound(faces)
    shape.sewShape(tol)
    return shape


def seams(shape):
    return sum(1 for e in shape.Edges if len(shape.ancestorsOfType(e, Part.Face)) >= 2)


def deform_resew_checks(doc, run):
    a = cubic_patch(V(0, -20, 0), V(50, -20, 0), V(0, 20, 0), V(50, 20, 0))
    b = cubic_patch(V(50, -20, 0), V(100, -20, 0), V(50, 20, 0), V(100, 20, 0))
    strip = feat(doc, "Strip", sewn([a, b]).Shells[0])
    check("deform fixture: two B-spline faces sewn along one seam (%d)" % seams(strip.Shape), seams(strip.Shape) == 1)
    r = ok(run("CAD.SURFACE.DEFORM", source=["Strip.Face1", "Strip.Face2"], mode="bend", angle=Quantity(90, "deg"),
               length=mm(100), axis=[0, 1, 0], direction=[1, 0, 0], tolerance=mm(0.01), name="Bent"),
           "Bend two joined faces")
    rep = artifact(r, "deform_report") or {}
    bent = doc.getObject("Bent")
    shape = bent.Shape if bent else Part.Shape()
    check("deform: the bent faces are one sewn shell again (%s, seams %d, report %s)"
          % (shape.ShapeType, seams(shape), rep.get("sewing")),
          shape.ShapeType == "Shell" and seams(shape) == 1 and (rep.get("sewing") or {}).get("resewn") is True)
    check("deform: the re-sewn shell is valid with no edge tolerance above 2 x the deform tolerance",
          valid(shape) and max((e.Tolerance for e in shape.Edges), default=1) <= 0.0201)

    corners = [V(x, y, z) for z in (0, 20) for y in (0, 20) for x in (0, 20)]
    c = lambda i: corners[i]  # noqa: E731
    sides = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 4, 5), (2, 3, 6, 7), (0, 2, 4, 6), (1, 3, 5, 7)]
    cube = sewn([cubic_patch(c(p), c(q), c(r_), c(s)) for p, q, r_, s in sides])
    cage = feat(doc, "Cage", Part.Solid(cube.Shells[0]))
    check("deform fixture: a closed cube of six B-spline faces (%s, valid %s)" % (cage.Shape.ShapeType,
                                                                               cage.Shape.isValid()),
          cage.Shape.ShapeType == "Solid" and cage.Shape.isValid())
    r = ok(run("CAD.SURFACE.DEFORM", source=["Cage.Face%d" % k for k in range(1, 7)], mode="twist",
               angle=Quantity(30, "deg"), length=mm(20), axis=[0, 0, 1], tolerance=mm(0.01), name="Twisted"),
           "Twist a closed six-face body")
    tw = doc.getObject("Twisted")
    shape = tw.Shape if tw else Part.Shape()
    check("deform: the twisted closed body is a valid solid again (%s, valid %s, volume %.4g)"
          % (shape.ShapeType, valid(shape), shape.Volume if shape.ShapeType == "Solid" else 0),
          shape.ShapeType == "Solid" and valid(shape) and abs(shape.Volume - 8000) < 80)
    single = ok(run("CAD.SURFACE.DEFORM", source="Strip.Face1", mode="twist", angle=Quantity(10, "deg"),
                    length=mm(50), axis=[1, 0, 0], tolerance=mm(0.01), name="OneFace"), "Twist one face")
    check("deform: one face stays one face", doc.getObject("OneFace") is not None
          and doc.getObject("OneFace").Shape.ShapeType == "Face")
    del single


# ---------------------------------------------------------------- BUG-942


def transform_checks(doc, run):
    box = doc.addObject("Part::Box", "LinkBox")
    doc.recompute()
    r = ok(run("CAD.SURFACE.TRANSFORM", source=["LinkBox"], mode="move", offset=[mm(30), mm(0), mm(0)], copy=True,
               name="MovedCopy"), "Move a copy of a box")
    copy = doc.getObject("MovedCopy")
    check("transform: the copy keeps the source visible and sits 30 mm along X (%s)" % copy.Shape.BoundBox,
          abs(copy.Shape.BoundBox.XMin - 30) < 1e-9)
    box.Length = 25
    doc.recompute()
    check("transform: editing the source's Length updates the linked copy (XMax %.4g, expect 55)"
          % copy.Shape.BoundBox.XMax, abs(copy.Shape.BoundBox.XMax - 55) < 1e-9)
    check("transform: the copy links its source (Source = %s)" % [s[0].Name for s in copy.Source],
          [s[0].Name for s in copy.Source] == ["LinkBox"])

    body = Part.makeBox(10, 10, 10).fuse(Part.makeCylinder(3, 10, V(5, 5, 10))).removeSplitter()
    feat(doc, "Boss", body)
    r = ok(run("CAD.SURFACE.TRANSFORM", source=["Boss"], mode="scale", factor=[2, 1, 1.5], name="Stretched"),
           "Per-axis scale of a box with a cylinder boss")
    rep = artifact(r, "transform_report") or {}
    out = doc.getObject("Stretched").Shape
    kinds = [f.Surface.__class__.__name__ for f in out.Faces]
    check("transform: the per-axis scale keeps every planar face a plane (%s; report planes_kept %s, nurbs_faces %s)"
          % (kinds, rep.get("planes_kept"), rep.get("nurbs_faces")),
          kinds.count("Plane") == 7 and rep.get("planes_kept") == 7 and rep.get("nurbs_faces") == 1)
    expected = 3000.0 + 3.14159265 * 9 * 10 * 3
    check("transform: the scaled body is one valid solid of the scaled volume (%.5g, expect %.5g)"
          % (out.Volume, expected), valid(out) and len(out.Solids) == 1 and abs(out.Volume - expected) < 0.01 * expected)
    tight = out.optimalBoundingBox()
    check("transform: the tight bounding box is the scaled one (%s)" % tight,
          abs(tight.XLength - 20) < 1e-4 and abs(tight.YLength - 10) < 1e-4 and abs(tight.ZLength - 30) < 1e-4)


# ---------------------------------------------------------------- BUG-933


def offset_join_checks(doc, run):
    floor = square(0, 0, 20)
    wall = Part.Face(Part.makePolygon([V(20, 0, 0), V(20, 20, 0), V(20, 20, 20), V(20, 0, 20), V(20, 0, 0)]))
    bend = feat(doc, "Bend", sewn([floor, wall]).Shells[0])
    names = {round(f.CenterOfMass.x, 3): "Face%d" % k for k, f in enumerate(bend.Shape.Faces, 1)}
    fl, wl = names[10.0], names[20.0]
    r = ok(run("CAD.SURFACE.OFFSET", source=["Bend.%s" % fl, "Bend.%s" % wl], distance=mm(2),
               face_distances={"Bend.%s" % wl: 4}, name="BendOffset"), "Offset an L-bend at 2 mm and 4 mm per face")
    rep = artifact(r, "offset_report") or {}
    skin = doc.getObject("BendOffset").Shape if doc.getObject("BendOffset") else Part.Shape()
    shells = skin.Shells
    check("offset: the two per-face distances give ONE joined shell (%d shells, joined %s, method %s)"
          % (len(shells), rep.get("joined"), rep.get("method")),
          len(shells) == 1 and rep.get("joined") is True and valid(skin))
    check("offset: the joined skin's faces sit at the asked distances (error %s mm)" % rep.get("offset_error_mm"),
          rep.get("offset_error_mm") is not None and rep["offset_error_mm"] <= 0.01)

    left, right = square(0, 40, 10), square(10, 40, 10)
    flat = feat(doc, "Flat", sewn([left, right]).Shells[0])
    names = {round(f.CenterOfMass.x, 3): "Face%d" % k for k, f in enumerate(flat.Shape.Faces, 1)}
    r = ok(run("CAD.SURFACE.OFFSET", source=["Flat.%s" % names[5.0], "Flat.%s" % names[15.0]], distance=mm(1),
               face_distances={"Flat.%s" % names[15.0]: 3}, name="StepOffset"),
           "Offset two coplanar faces at 1 mm and 3 mm")
    rep = artifact(r, "offset_report") or {}
    skin = doc.getObject("StepOffset").Shape if doc.getObject("StepOffset") else Part.Shape()
    check("offset: coplanar faces at different distances join through a step wall (%d shells, step walls %s)"
          % (len(skin.Shells), rep.get("step_walls")),
          len(skin.Shells) == 1 and (rep.get("step_walls") or 0) >= 1 and valid(skin))
    r = ok(run("CAD.SURFACE.OFFSET", source=["Flat.%s" % names[5.0], "Flat.%s" % names[15.0]], distance=mm(1),
               face_distances={"Flat.%s" % names[15.0]: -1}, name="BothSides"),
           "Offset two faces to opposite sides")
    rep = artifact(r, "offset_report") or {}
    skin = doc.getObject("BothSides").Shape if doc.getObject("BothSides") else Part.Shape()
    # BUG-933: faces offset to opposite sides are bridged by a ruled wall across their seam into one shell
    check("offset: opposite sides join into one skin through a wall (%s, %d shells, walls %s)"
          % (rep.get("method"), len(skin.Shells), rep.get("walls")),
          rep.get("joined") is True and rep.get("method") == "per_face_two_sided" and len(skin.Shells) == 1
          and (rep.get("walls") or 0) >= 1 and valid(skin))

    # BUG-1150: the per-face thicken verifier took one of two equally near faces at a corner, so the same L-bend
    # passed or failed by where it sat (x = 0 vs 50) and which face had the larger distance
    for x in (0.0, 50.0):
        wall = Part.Face(Part.makePolygon([V(x + 20, 0, 50), V(x + 20, 20, 50), V(x + 20, 20, 70), V(x + 20, 0, 70),
                                           V(x + 20, 0, 50)]))
        name = "Corner%d" % x
        corner = feat(doc, name, sewn([square(x, 0, 20, 50), wall]).Shells[0])
        ids = {round(f.CenterOfMass.x - x, 3): "%s.Face%d" % (name, k) for k, f in enumerate(corner.Shape.Faces, 1)}
        for big in (10.0, 20.0):
            small = 30.0 - big
            r = run("CAD.SURFACE.OFFSET", source=[ids[10.0], ids[20.0]], distance=mm(2),
                    face_distances={ids[big]: 4, ids[small]: 2}, name="%sOff%d" % (name, big))
            rep = artifact(r, "offset_report") or {}
            check("offset: an L-bend at x=%g with the %s face at 4 mm joins (method %s, %s)"
                  % (x, "floor" if big == 10.0 else "wall", rep.get("method"), rep.get("not_joined_because")),
                  rep.get("method") == "per_face_joined")


# ---------------------------------------------------------------- BUG-931


def extend_whole_checks(doc, run):
    outline = Part.makePolygon([V(0, 0, 0), V(30, 0, 0), V(30, 10, 0), V(10, 10, 0), V(10, 30, 0), V(0, 30, 0),
                                V(0, 0, 0)])
    plate = Part.Face(outline).cut(Part.makeCylinder(2, 10, V(5, 5, -5))).Faces[0]
    feat(doc, "LPlate", plate)
    r = ok(run("CAD.SURFACE.EXTEND", face="LPlate.Face1", length=mm(2), whole_boundary=True, name="LGrown"),
           "Whole-boundary extend of an L-shaped plate with a hole")
    rep = artifact(r, "extend_report") or {}
    out = doc.getObject("LGrown").Shape if doc.getObject("LGrown") else Part.Shape()
    check("extend: the L plate grew 2 mm across every edge (widths %s..%s, method %s)"
          % (rep.get("width_min_mm"), rep.get("width_max_mm"), rep.get("method")),
          rep.get("method") == "planar_offset" and abs((rep.get("width_min_mm") or 0) - 2) < 1e-6
          and abs((rep.get("width_max_mm") or 0) - 2) < 1e-6)
    expected = plate.Area + 2 * (30 + 10 + 20 + 20 + 10 + 30) + 2 * 2 * (5 - 1)  # strips + 5 convex - 1 concave corner
    check("extend: one valid face, hole kept, area %.4f (expect %.4f)" % (0 if out.isNull() else out.Area, expected),
          valid(out) and len(out.Faces) == 1 and len(out.Faces[0].Wires) == 2 and abs(out.Area - expected) < 1e-6)

    lateral = Part.makeCylinder(10, 40).Faces[0]
    patch = lateral.common(Part.makeCylinder(5, 30, V(0, -20, 20), V(0, 1, 0))).Faces
    patch = [f for f in patch if f.Area > 1][0]
    feat(doc, "CylPatch", patch)
    r = ok(run("CAD.SURFACE.EXTEND", face="CylPatch.Face1", length=mm(2), whole_boundary=True, name="CylGrown"),
           "Whole-boundary extend of a round patch trimmed on a cylinder")
    rep = artifact(r, "extend_report") or {}
    out = doc.getObject("CylGrown").Shape if doc.getObject("CylGrown") else Part.Shape()
    check("extend: the cylinder patch stays on the cylinder (%s) and grew ~2 mm all round (widths %s..%s)"
          % (rep.get("surface"), rep.get("width_min_mm"), rep.get("width_max_mm")),
          rep.get("surface") == "Cylinder" and rep.get("width_min_mm") is not None
          and abs(rep["width_min_mm"] - 2) < 0.1 and abs(rep["width_max_mm"] - 2) < 0.1)
    check("extend: the grown patch is valid and contains the original (deviation %s)" % rep.get("original_deviation_mm"),
          valid(out) and rep.get("original_deviation_mm", 1) < 1e-6 and not out.isNull() and out.Area > patch.Area)


# ---------------------------------------------------------------- BUG-943


def rough_surface(n=8, weights=None):
    import math
    poles = [[V(10.0 * i, 10.0 * j, 0.8 * math.sin(2.3 * i + 1.7 * j) + 0.4 * math.cos(3.1 * i * j))
              for j in range(n)] for i in range(n)]
    s = Part.BSplineSurface()
    knots = [k / (n - 3) for k in range(n - 2)]
    mults = [4] + [1] * (n - 4) + [4]
    if weights:
        s.buildFromPolesMultsKnots(poles, mults, mults, knots, knots, False, False, 3, 3,
                                   [[weights(i, j) for j in range(n)] for i in range(n)])
    else:
        s.buildFromPolesMultsKnots(poles, mults, mults, knots, knots, False, False, 3, 3)
    return s


def fair_checks(doc, run):
    rational = rough_surface(weights=lambda i, j: 1.0 + 0.5 * ((i + j) % 2))
    feat(doc, "RatPlate", rational.toShape())
    r = ok(run("CAD.SURFACE.FAIR", source="RatPlate.Face1", max_deviation=mm(0.3), hold="G1", name="RatFair"),
           "Fair a rational B-spline face")
    rep = artifact(r, "fair_report") or {}
    row = (rep.get("faces") or [{}])[0]
    out = doc.getObject("RatFair").Shape.Faces[0].Surface if doc.getObject("RatFair") else None
    check("fair: the rational face is smoother within the bound (energy ratio %s, deviation %s, rational %s)"
          % (row.get("energy_ratio"), row.get("max_deviation_mm"), row.get("rational")),
          row.get("rational") is True and (row.get("energy_ratio") or 1) < 1 and row.get("max_deviation_mm", 1) <= 0.3)
    check("fair: the weights are kept", out is not None and out.getWeights() == rational.getWeights())

    base = rough_surface().toShape()
    holed = base.cut(Part.makeCylinder(8, 20, V(35, 35, -10))).Faces[0]
    trimmed = holed.common(Part.makeCylinder(30, 20, V(35, 35, -10))).Faces[0]
    feat(doc, "TrimPlate", trimmed)
    r = ok(run("CAD.SURFACE.FAIR", source="TrimPlate.Face1", max_deviation=mm(0.3), hold="G0", name="TrimFair"),
           "Fair a trimmed face with a hole")
    rep = artifact(r, "fair_report") or {}
    row = (rep.get("faces") or [{}])[0]
    obj = doc.getObject("TrimFair")
    shape = obj.Shape if obj else Part.Shape()
    check("fair: the trimmed face is faired and cut back to its outline with the hole (trimmed %s, wires %d, "
          "area %.5g vs %.5g, trim shift %s mm)" % (row.get("trimmed"), len(shape.Faces[0].Wires) if shape.Faces else 0,
                                                    shape.Area if shape.Faces else 0, trimmed.Area,
                                                    row.get("trim_boundary_shift_mm")),
          row.get("trimmed") is True and valid(shape) and len(shape.Faces) == 1 and len(shape.Faces[0].Wires) == 2
          and abs(shape.Area - trimmed.Area) < 0.02 * trimmed.Area and row.get("trim_boundary_shift_mm", 1) <= 0.3)
    check("fair: the trimmed face is smoother (energy ratio %s)" % row.get("energy_ratio"),
          (row.get("energy_ratio") or 1) < 1)


def main():
    doc = FoamApp.newDocument("E5Native")
    _, run = bind(doc)
    try:
        tolerance_gap_checks(doc, run)
        deform_resew_checks(doc, run)
        transform_checks(doc, run)
        offset_join_checks(doc, run)
        extend_whole_checks(doc, run)
        fair_checks(doc, run)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("SURFACE E5 NATIVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
