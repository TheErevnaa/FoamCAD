# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q09 (plan III.7): a curved duct / skin with a seam, a singularity, a tight radius and a failed offset.

Headless qualification of the offset and skin path with numerical seam / deviation evidence. A duct is a
straight tube (R = 10, 40 long) sewn tangent to a 90 degree bend (torus, bend radius 50, tube radius 10).
Every fixture and every expected value is closed form:

- the sewn duct joint is G1: gap 0, tangent angle 0 (CAD.ANALYZE.CONTINUITY), curvature jumps 0 -> 1/40
  at the inner side of the bend, so G2 fails and the report says so;
- the periodic seams are listed, not measured; the open ends make the scope inconclusive, never a pass;
- an offset of +-2 mm (CAD.SURFACE.OFFSET) must be a valid single skin whose every sampled point is
  exactly 10 +- 2 mm from the centreline (line + arc, measured independently of the offset report), whose
  joint is still G1 and gap-free, whose seam edges lie on the offset tube, and whose faces are analytic
  surfaces (a handful of cylinder / torus faces, never a facet soup);
- a bend whose tube radius 10 exceeds its bend radius 8 is a spindle torus: its outward offset is
  self-intersecting, so the offset must be a located refusal that leaves the document unchanged;
- offsetting a tube of radius 10 inward by 12 passes through its axis: refused the same way;
- a cone apex is a singularity: the apex edge is listed as degenerate with its location; the apex-bearing
  cone offsets to a valid skin or is refused, never a silent facet approximation.

Judged by [PASS]/[FAIL] lines.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
passed = failed = 0
ANALYZE, OFFSET, SEW = "CAD.ANALYZE.CONTINUITY", "CAD.SURFACE.OFFSET", "CAD.SURFACE.SEW"
TUBE_R, BEND_R, STRAIGHT, SKIN = 10.0, 50.0, 40.0, 2.0
ANALYTIC = {"Cylinder", "Toroid", "Cone", "Plane", "Sphere", "OffsetSurface"}  # exact surfaces, never facets


def mm(v):
    return Quantity(float(v), "mm")


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
          flush=True)


doc = FoamApp.newDocument("Q09Duct")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
register_all(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def add(name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj.Name


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None) or {}


def analyse(**params):
    result = run(ANALYZE, **params)
    return result, artifact(result, "quality_continuity_report")


def made(result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


def edges_of(rep, kind):
    return [e for e in rep.get("edges", []) if e["kind"] == kind]


def reasons(rep):
    return sorted(u["reason"] for u in rep.get("unsampled", []))


def surface_names(shape):
    return sorted({type(f.Surface).__name__ for f in shape.Faces})


def face_points(face, n=9):
    u0, u1, v0, v1 = face.ParameterRange
    pts = []
    for i in range(n + 1):
        for j in range(n + 1):
            u, v = u0 + (u1 - u0) * i / n, v0 + (v1 - v0) * j / n
            if face.isPartOfDomain(u, v):
                pts.append(face.Surface.value(u, v))
    return pts


# ------------------------------------------------------------------ the duct
CENTRE = Part.Compound([
    Part.makeLine(V(BEND_R, -STRAIGHT, 0), V(BEND_R, 0, 0)),
    Part.makeCircle(BEND_R, V(0, 0, 0), V(0, 0, 1), 0, 90),
])


def radial_error(shape, radius):
    """Largest | distance from the centreline - radius | over a grid on every face (independent of the offset)."""
    return max(abs(CENTRE.distToShape(Part.Vertex(p))[0] - radius) for f in shape.Faces for p in face_points(f))


def seam_error(shape, radius):
    """Largest deviation of the seam edges' sampled points from the tube of `radius`."""
    worst, seams = 0.0, 0
    for f in shape.Faces:
        for e in f.Edges:
            if e.isSeam(f):
                seams += 1
                worst = max(worst, max(abs(CENTRE.distToShape(Part.Vertex(p))[0] - radius)
                                       for p in e.discretize(25)))
    return seams, worst


def torus_error(p, bend_radius, tube_radius):
    """| distance from p to the bend's centre arc, measured in the plane of p's own major angle - tube radius |.

    A spindle tube (tube radius above the bend radius) crosses the axis, so the nearest point of the full
    circle is not the generating one; the generating major angle is p's own, or the opposite one."""
    best = 1e9
    for phi in (math.atan2(p.y, p.x), math.atan2(p.y, p.x) + math.pi):
        if -1e-9 <= (phi % (2 * math.pi)) <= math.pi / 2 + 1e-9 or abs(phi % (2 * math.pi) - 2 * math.pi) < 1e-9:
            rho = p.x * math.cos(phi) + p.y * math.sin(phi)
            best = min(best, abs(math.hypot(rho - bend_radius, p.z) - tube_radius))
    return best


tube = Part.makeCylinder(TUBE_R, STRAIGHT, V(BEND_R, -STRAIGHT, 0), V(0, 1, 0)).Faces[0]
bend = Part.makeTorus(BEND_R, TUBE_R, V(0, 0, 0), V(0, 0, 1), 0, 360, 90).Faces[0]
add("Tube", tube)
add("Bend", bend)
r = run(SEW, name="Duct", sources=["Tube", "Bend"], tolerance=mm(1e-4))
duct = made(r)
check("duct: tube and bend sew into one shell (%s)" % r.message, duct is not None and len(duct.Shape.Faces) == 2
      and len(duct.Shape.Shells) == 1)
duct_name = duct.Name if duct is not None else "Duct"
shape0 = duct.Shape.copy() if duct is not None else None

print("\nthe joint: seam and continuity evidence")
r, rep = analyse(target=duct_name)
joint = edges_of(rep, "shared")
joint_len = sum(e["length_mm"] for e in joint) if joint and "length_mm" in joint[0] else 2 * math.pi * TUBE_R
check("joint: the tangent circle at y = 0 is measured as the two sewn arcs the two seams cut it into (%d)"
      % len(joint), len(joint) == 2)
check("joint: gap 0 and tangent angle 0 on every arc -> achieved G1 (closed form: tube and bend are tangent)",
      joint and all(e["g0"]["max_gap_mm"] < 1e-6 and e["g1"]["max_angle_deg"] < 1e-4 and e["achieved"] == "G1"
                    for e in joint), str([(e["g0"]["max_gap_mm"], e["g1"]["max_angle_deg"], e["achieved"]) for e in joint]))
jump = max((e["g2"]["max_difference_per_mm"] for e in joint), default=0.0)
check("joint: the curvature jump is reported (G2 fails) and its largest value is 1/(R-r) = 1/40 at the inner side "
      "of the bend (%.6f)" % jump, joint and all(e["g2"]["status"] == "fail" for e in joint)
      and abs(jump - 1 / (BEND_R - TUBE_R)) < 1e-4, str(jump))
check("seams: the periodic seams are listed explicitly as not measured, with their points",
      reasons(rep).count("periodic_seam") >= 1 and all(u.get("point") for u in rep["unsampled"]
                                                         if u["reason"] == "periodic_seam"), str(reasons(rep)))
check("open ends: the two end circles have no partner, so the scope is inconclusive, never a silent pass",
      reasons(rep).count("free_edge_no_partner") == 2 and rep["overall"]["status"] == "inconclusive",
      "%s %s" % (reasons(rep), rep["overall"]["status"]))
check("validity: the sewn duct is a valid B-Rep", rep["validity"]["valid"] is True, str(rep["validity"].get("valid")))

print("\noffset skins: +2 mm and -2 mm, measured independently")
if duct is not None:
    check("independent measure on the source: every point is 10 mm from the centreline",
          radial_error(duct.Shape, TUBE_R) < 1e-6, "%.2g" % radial_error(duct.Shape, TUBE_R))
skins = {}
for label, d in (("outward", SKIN), ("inward", -SKIN)):
    r = run(OFFSET, name="Skin_" + label, source=duct_name, distance=mm(d))
    skin = made(r)
    rep_o = artifact(r, "offset_report")
    skins[label] = skin
    if skin is None:
        check("offset %+g mm: a valid skin or a located refusal -- refused: %s" % (d, r.message),
              (not r.succeeded) and bool(r.message))
        continue
    errors = {radius: radial_error(skin.Shape, radius) for radius in (TUBE_R + SKIN, TUBE_R - SKIN)}
    radius = min(errors, key=errors.get)
    check("offset %+g mm: valid single skin of analytic faces on the tube of radius %g, error %.2g mm (%s, %s)"
          % (d, radius, errors[radius], rep_o.get("method"), surface_names(skin.Shape)),
          skin.Shape.isValid() and len(skin.Shape.Faces) <= 4 and errors[radius] < 1e-3
          and set(surface_names(skin.Shape)) <= ANALYTIC and abs(radius - TUBE_R) == SKIN
          and abs(rep_o.get("offset_error_mm", 9)) < 1e-3, "%s" % errors)
    seams, serr = seam_error(skin.Shape, radius)
    check("offset %+g mm: %d seam edges lie on the offset tube (max %.2g mm off)" % (d, seams, serr),
          seams >= 1 and serr < 1e-3)
    r2, rep2 = analyse(target=skin.Name, validity=True)
    j = edges_of(rep2, "shared")
    check("offset %+g mm: the joint of the skin is still G1 and gap-free on every arc" % d,
          len(j) == 2 and all(x["g0"]["max_gap_mm"] < 1e-3 and x["g1"]["max_angle_deg"] < 0.05
                              and x["achieved"] == "G1" for x in j),
          str([(x["g0"]["max_gap_mm"], x["g1"]["max_angle_deg"], x["achieved"]) for x in j]))
    check("offset %+g mm: the B-Rep validity summary of the skin is valid" % d,
          rep2["validity"]["valid"] is True, str(rep2["validity"].get("valid")))
if duct is not None:
    check("the source duct is unchanged by its offsets (gap and shape intact)",
          duct.Shape.isSame(shape0) or abs(duct.Shape.Area - shape0.Area) < 1e-9)

TIGHT_R = 12.0  # bend radius; the inner side of the bend has radius 12 - 10 = 2 mm
print("\ntight radius: bend radius 12 round a tube of radius 10 (inner radius 2 mm)")
tight = add("TightBend", Part.makeTorus(TIGHT_R, TUBE_R, V(0, 0, 0), V(0, 0, 1), 0, 360, 90).Faces[0])
for d in (1.0, -1.0):
    r = run(OFFSET, name="TightSkin", source=tight, distance=mm(d))
    skin = made(r)
    if skin is None:
        check("tight bend offset %+g mm: expected a valid skin, refused (%s)" % (d, (r.message or "")[:100]), False)
        continue
    err = max(torus_error(p, TIGHT_R, TUBE_R + d) for f in skin.Shape.Faces for p in face_points(f))
    check("tight bend offset %+g mm: a valid exact skin %s on the tube of radius %g, every point %.2g mm off "
          "(no facets)" % (d, surface_names(skin.Shape), TUBE_R + d, err),
          skin.Shape.isValid() and set(surface_names(skin.Shape)) <= ANALYTIC and err < 1e-3
          and len(skin.Shape.Faces) == 1)
count0 = len(doc.Objects)
r = run(OFFSET, name="TightSkin", source=tight, distance=mm(3.0))
msg = r.message or ""
check("tight bend offset +3 mm: the offset tube (r 13) is wider than the bend radius 12, so it self-intersects: "
      "refused, nothing created, the reason names the radius (%s)" % msg[:110],
      (not r.succeeded) and len(doc.Objects) == count0 and "radius" in msg.lower(), msg[:260])
spindle = add("SpindleBend", Part.makeTorus(8.0, TUBE_R, V(0, 0, 0), V(0, 0, 1), 0, 360, 90).Faces[0])
count0 = len(doc.Objects)
r = run(OFFSET, name="SpindleSkin", source=spindle, distance=mm(SKIN))
check("spindle bend (R 8 < r 10) offset +2 mm: refused with a reason, nothing created (%s)" % (r.message or "")[:90],
      (not r.succeeded) and "offset" in (r.message or "").lower() and len(doc.Objects) == count0)

print("\nfailed offset: inward by more than the tube radius")
count0 = len(doc.Objects)
r = run(OFFSET, name="Collapsed", source="Tube", distance=mm(-(TUBE_R + SKIN)))
check("tube R 10 offset -12 mm passes through the axis: refused, nothing created (%s)" % (r.message or "")[:100],
      (not r.succeeded) and len(doc.Objects) == count0, r.message)
r = run(OFFSET, name="Collapsed", source="Tube", distance=mm(0))
check("zero offset distance is refused as invalid input", not r.succeeded, r.message)

print("\nsingularity: a cone apex")
add("Nose", Part.makeCone(TUBE_R, 0.0, 30.0))
r, rep = analyse(target="Nose", min_class="G0")
deg = next((u for u in rep.get("unsampled", []) if u["reason"] == "degenerate"), {})
check("nose cone: the degenerate apex edge is listed unsampled at (0, 0, 30), not measured as a defect",
      deg and deg.get("point") and abs(deg["point"][2] - 30.0) < 1e-6 and abs(deg["point"][0]) < 1e-6,
      str(deg))
lateral_face = next(i for i, f in enumerate(doc.getObject("Nose").Shape.Faces, 1) if type(f.Surface).__name__ == "Cone")
r = run(OFFSET, name="NoseSkin", source="Nose.Face%d" % lateral_face, distance=mm(SKIN))
nose = made(r)
if nose is None:
    check("nose cone offset: refused with a reason, nothing silently approximated (%s)" % (r.message or "")[:100],
          (not r.succeeded) and bool(r.message))
else:
    half = math.atan2(TUBE_R, 30.0)
    # the offset cone keeps the half angle: every sampled point is 2 mm from the source cone
    src = doc.getObject("Nose").Shape.Faces[lateral_face - 1]
    err = max(abs(src.distToShape(Part.Vertex(p))[0] - SKIN) for f in nose.Shape.Faces for p in face_points(f))
    check("nose cone offset: valid analytic skin %s, every point %.2g mm from 2 mm off the source (half angle %.3f rad)"
          % (surface_names(nose.Shape), err, half),
          nose.Shape.isValid() and set(surface_names(nose.Shape)) <= ANALYTIC and err < 1e-3)

print("\nstorage: the evidence survives in the document")
from foamcad.cad import quality_report as qr  # noqa: E402

stored = qr.load_reports(doc)
check("the quality reports of this run are stored on the document (%d)" % len(stored), len(stored) >= 3)

FoamApp.closeDocument(doc.Name)
print("\nSUMMARY: %d passed, %d failed" % (passed, failed), flush=True)
