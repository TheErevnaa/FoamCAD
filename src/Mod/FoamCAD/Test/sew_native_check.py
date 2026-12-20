"""Headless native check: CAD.SURFACE.SEW to a watertight solid (SM-26).

Fixtures follow the SM-26a spike (Plan/artifacts/surface-modeling-20261001/sm26a):

- an exact box, a box with one face pulled 0.005 mm off, a reversed face, all
  faces inward, a missing face, a cylinder with a 0.005 mm lid gap, a T of
  three faces on one edge, a designed 0.05 mm slot, and 0.003 mm edge /
  0.005 mm sliver faces for healing;
- every closure is checked independently (prep.diagnose free edges, isClosed,
  analytic volumes, an outside point), every gap the report measures is
  compared with the fixture's built gap, deviation is re-sampled;
- refusals (solid on an open or non-manifold shell, bad tolerance/flags, a
  non-face reference) leave the revision and the document unchanged;
- the feature is parametric (moving a source re-sews; past the tolerance it
  fails and recovers), survives save/reopen, and one undo removes it.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.prep.diagnose import _free_edges  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
SEW = "CAD.SURFACE.SEW"


def mm(v):
    return Quantity(float(v), "mm")


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def report_of(result, kind="sew_report"):
    found = [a.payload for a in result.artifacts if a.kind == kind]
    return found[0] if found else {}


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


# ------------------------------------------------------------------ fixtures


def box_faces(dx=0.0, flip=False, inward=False, drop=None):
    faces = [f.copy() for f in Part.makeBox(20, 20, 20).Faces]
    if dx:
        faces[1].translate(V(dx, 0, 0))  # the x=20 face pulled off by dx
    if flip:
        faces[2].reverse()
    if inward:
        for f in faces:
            f.reverse()
    if drop is not None:
        del faces[drop]
    return faces


def cyl_faces(gap):
    faces = [f.copy() for f in Part.makeCylinder(10, 30).Faces]
    for f in faces:
        if f.Surface.TypeId.endswith("Plane") and f.CenterOfMass.z > 15:
            f.translate(V(0, 0, gap))
    return faces


def tee_faces():
    return [Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 20, 0), V(0, 20, 0), V(0, 0, 0)]),
            Part.makePolygon([V(0, 0, 0), V(0, -20, 0), V(20, -20, 0), V(20, 0, 0), V(0, 0, 0)]),
            Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 0, -20), V(0, 0, -20), V(0, 0, 0)])]


def tiny_edge_prism():
    poly = Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 20, 0), V(0, 20, 0), V(0, 0.003, 0), V(0, 0, 0)])
    return [f.copy() for f in Part.Face(poly).extrude(V(0, 0, 10)).Faces]


def sliver_box(w):
    faces = [f.copy() for f in Part.makeBox(20, 20, 20).Faces]
    faces = [f for f in faces if abs(f.CenterOfMass.z - 20) > 1e-9]
    return faces + [Part.makePlane(20, 20 - w, V(0, 0, 20)).Faces[0],
                    Part.makePlane(20, w, V(0, 20 - w, 20)).Faces[0]]


def samples(face, n=6):
    u0, u1, v0, v1 = face.ParameterRange
    pts = []
    for i in range(n):
        for j in range(n):
            u, v = u0 + (u1 - u0) * (i + .5) / n, v0 + (v1 - v0) * (j + .5) / n
            if face.isPartOfDomain(u, v):
                pts.append(face.Surface.value(u, v))
    return pts


def resampled_deviation(src_faces, shape):
    a, b = Part.Compound(src_faces), Part.Compound(shape.Faces)
    worst = 0.0
    for faces, other in ((src_faces, b), (shape.Faces, a)):
        for f in faces:
            for p in samples(f):
                worst = max(worst, other.distToShape(Part.Vertex(p))[0])
    return worst


def outward(shape):
    box = shape.BoundBox
    far = V(box.XMax + box.DiagonalLength + 1, box.Center.y, box.Center.z)
    return shape.Volume > 0 and shape.isInside(box.Center, 1e-6, True) and not shape.isInside(far, 1e-6, True)


def watertight(shape):
    return shape.isClosed() and not _free_edges(shape) and shape.isValid()


# ------------------------------------------------------------------ cases


def sew_checks():
    doc, graph, run = session("SewCases")
    try:
        fixtures = {"Box": box_faces(), "Gap": box_faces(dx=0.005), "Flip": box_faces(flip=True),
                    "Inward": box_faces(inward=True), "Open": box_faces(drop=5), "CylGap": cyl_faces(0.005),
                    "Tee": [Part.Face(w) for w in tee_faces()],
                    "Slot": [Part.makePlane(20, 20).Faces[0], Part.makePlane(20, 20, V(20.05, 0, 0)).Faces[0]],
                    "Tiny": tiny_edge_prism(), "Sliver": sliver_box(0.005)}
        for name, faces in fixtures.items():
            feature(doc, name, Part.Compound(faces))
        doc.recompute()

        def sew(label, **params):
            r = run(SEW, name=label, **params)
            return r, made(doc, r), report_of(r)

        r, o, rep = sew("BoxSolid", sources=["Box"], solid=True)
        check("exact box -> solid: V %.4f, deviation %g, bridged %d, free %d, tol %g"
              % (o.Shape.Volume if o else -1, rep.get("deviation_mm", -1), rep.get("bridged_count", -1),
                 rep.get("free_edge_count", -1), rep.get("max_tolerance_after_mm", -1)),
              o is not None and watertight(o.Shape) and o.Shape.ShapeType == "Solid"
              and abs(o.Shape.Volume - 8000) < 1e-6 and rep["deviation_mm"] == 0 and rep["bridged_count"] == 0
              and rep["free_edge_count"] == 0 and rep["closed"] and outward(o.Shape))

        r, o, rep = sew("GapOpen", sources=["Gap"], tolerance=mm(1e-6))
        gaps = [e["gap_mm"] for e in rep.get("free_edges", [])]
        faces = {e["face"] for e in rep.get("free_edges", [])}
        check("0.005 gap at 1e-6 stays open, located: %d free edges, gaps %s, faces %s, warning %s"
              % (rep.get("free_edge_count", -1), sorted({round(g, 6) for g in gaps}), sorted(faces),
                 bool(r.warnings)),
              o is not None and not rep["closed"] and rep["free_edge_count"] == 8
              and all(abs(g - 0.005) < 1e-6 for g in gaps) and "Gap.Face2" in faces
              and len(_free_edges(o.Shape)) == 8 and any("open shell" in w for w in r.warnings))

        r, o, rep = sew("GapSolid", sources=["Gap"], tolerance=mm(0.01), solid=True)
        bridged = rep.get("bridged", [])
        check("0.005 gap at 0.01 -> solid: bridged %d, measured gaps %s, edge tol <= %.6g, deviation %g, "
              "re-sampled %g, V %.4f, warning names the gap"
              % (rep.get("bridged_count", -1), sorted({round(b["gap_mm"], 7) for b in bridged}),
                 max([b["edge_tolerance_mm"] for b in bridged] or [-1]), rep.get("deviation_mm", -1),
                 resampled_deviation(fixtures["Gap"], o.Shape) if o else -1, o.Shape.Volume if o else -1),
              o is not None and watertight(o.Shape) and outward(o.Shape) and rep["bridged_count"] == 4
              and all(abs(b["gap_mm"] - 0.005) < 1e-6 and b["edge_tolerance_mm"] <= 0.01 for b in bridged)
              and rep["max_tolerance_after_mm"] <= 0.01 and rep["deviation_mm"] <= 1e-9
              and resampled_deviation(fixtures["Gap"], o.Shape) <= 1e-9
              and any("designed gap" in w for w in r.warnings))

        r, o, rep = sew("FlipSolid", sources=["Flip"], solid=True)
        check("reversed face reoriented: %d, V %.4f, outward" % (rep.get("reoriented_faces", -1),
                                                             o.Shape.Volume if o else -1),
              o is not None and rep["reoriented_faces"] == 1 and watertight(o.Shape)
              and abs(o.Shape.Volume - 8000) < 1e-6 and outward(o.Shape))

        r, o, rep = sew("InwardSolid", sources=["Inward"], solid=True)
        check("all-inward faces -> outward solid: reversed %s, V %.4f"
              % (rep.get("reversed_solids"), o.Shape.Volume if o else -1),
              o is not None and watertight(o.Shape) and abs(o.Shape.Volume - 8000) < 1e-6 and outward(o.Shape))

        r, o, rep = sew("OpenShell", sources=["Open"])
        gaps = [e["gap_mm"] for e in rep.get("free_edges", [])]
        check("missing face: open, 4 free edges located with gaps %s (an opening, not a gap)"
              % sorted(round(g, 3) for g in gaps),
              o is not None and rep["free_edge_count"] == 4 and all(g > 5 for g in gaps)
              and len(_free_edges(o.Shape)) == 4)

        r, o, rep = sew("CylSolid", sources=["CylGap"], tolerance=mm(0.01), solid=True)
        check("cylinder with a 0.005 lid gap -> solid: V %.3f (pi r^2 h 9424.778..9426.349), bridged %d, gap %s"
              % (o.Shape.Volume if o else -1, rep.get("bridged_count", -1),
                 sorted({round(b["gap_mm"], 7) for b in rep.get("bridged", [])})),
              o is not None and watertight(o.Shape) and outward(o.Shape)
              and 9424.7 < o.Shape.Volume < 9426.4 and rep["bridged_count"] >= 1
              and all(abs(b["gap_mm"] - 0.005) < 1e-6 for b in rep["bridged"]))

        r, o, rep = sew("TeeShell", sources=["Tee"])
        nm = rep.get("non_manifold", [])
        check("T of three faces: %d non-manifold located at %s on %s"
              % (rep.get("non_manifold_count", -1), [e["at"] for e in nm], [e["face"] for e in nm]),
              o is not None and rep["non_manifold_count"] == 1 and nm[0]["at"] == [10.0, 0.0, 0.0]
              and abs(nm[0]["length_mm"] - 20) < 1e-9 and not rep["closed"])

        r, o, rep = sew("SlotSewn", sources=["Slot"], tolerance=mm(0.1))
        check("designed 0.05 slot at 0.1 is closed and reported: bridged %s, warning %s"
              % ([(b["at"], round(b["gap_mm"], 7)) for b in rep.get("bridged", [])],
                 [w for w in r.warnings if "designed" in w][:1]),
              o is not None and rep["bridged_count"] == 1 and abs(rep["bridged"][0]["gap_mm"] - 0.05) < 1e-6
              and any("designed gap" in w and "lower the tolerance" in w for w in r.warnings))
        r, o, rep = sew("SlotKept", sources=["Slot"], tolerance=mm(0.01))
        check("the same slot at 0.01 is kept: bridged %d, free %d, nearest gap %s"
              % (rep.get("bridged_count", -1), rep.get("free_edge_count", -1),
                 rep.get("free_edges", [{}])[0].get("gap_mm")),
              o is not None and rep["bridged_count"] == 0 and rep["free_edge_count"] == 8
              and abs(rep["free_edges"][0]["gap_mm"] - 0.05) < 1e-6)

        for name, size, expected in (("Tiny", 0.003, 4000.0), ("Sliver", 0.005, 8000.0)):
            r, o, rep = sew(name + "Kept", sources=[name], tolerance=mm(0.01), solid=True)
            check("%s %g mm feature without heal is kept: faces %d -> %d"
                  % (name, size, rep.get("input_faces", -1), rep.get("output_faces", -1)),
                  o is not None and rep["output_faces"] == rep["input_faces"] and watertight(o.Shape))
            r, o, rep = sew(name + "Healed", sources=[name], tolerance=mm(0.01), solid=True, heal=True)
            healed = rep.get("healed") or {}
            dev = resampled_deviation(fixtures[name], o.Shape) if o else -1
            check("%s heal at 0.01: faces removed %s, edges removed %s, deviation %.6g (re-sampled %.6g), "
                  "tol %.6g, V %.4f (was %.0f)"
                  % (name, healed.get("faces_removed"), healed.get("edges_removed"), rep.get("deviation_mm", -1),
                     dev, rep.get("max_tolerance_after_mm", -1), o.Shape.Volume if o else -1, expected),
                  o is not None and healed.get("faces_removed") == 1 and watertight(o.Shape) and outward(o.Shape)
                  and size * 0.5 < rep["deviation_mm"] <= 0.01 and dev <= 0.01
                  and rep["max_tolerance_after_mm"] <= 0.01 and abs(o.Shape.Volume - expected) < 1.0
                  and any("healing removed" in w for w in r.warnings))
            r, o, rep = sew(name + "Fine", sources=[name], tolerance=mm(0.001), solid=True, heal=True)
            check("%s heal at 0.001 removes nothing (feature above the cap): faces removed %s"
                  % (name, (rep.get("healed") or {}).get("faces_removed")),
                  o is not None and rep["healed"]["faces_removed"] == 0 and rep["output_faces"] == rep["input_faces"])

        r, o, rep = sew("Picked", sources=["Box.Face1", "Box.Face3", "Box.Face5"])
        check("Obj.FaceN sources: 3 faces sewn, free edges name only picked faces %s"
              % sorted({e["face"] for e in rep.get("free_edges", [])}),
              o is not None and rep["input_faces"] == 3
              and {e["face"] for e in rep["free_edges"]} <= {"Box.Face1", "Box.Face3", "Box.Face5"})

        r, o, rep = sew("Default", sources=["Box"])
        check("tolerance defaults to 1e-4 mm (OD-10) and the closed box stays a shell: %s %s"
              % (rep.get("tolerance_mm"), o.Shape.ShapeType if o else None),
              o is not None and rep["tolerance_mm"] == 1e-4 and o.Shape.ShapeType == "Shell" and rep["closed"])
    finally:
        FoamApp.closeDocument(doc.Name)


def parametric_checks():
    doc, graph, run = session("SewParam")
    try:
        cup = box_faces(drop=5)
        lid = box_faces()[5]
        feature(doc, "Cup", Part.Compound(cup))
        feature(doc, "Lid", lid)
        doc.recompute()
        r = run(SEW, name="Closed", sources=["Cup", "Lid"], tolerance=mm(0.01), solid=True)
        o = made(doc, r)
        check("cup + lid from two objects -> solid V %.4f (%s)" % (o.Shape.Volume if o else -1, r.message or "ok"),
              o is not None and watertight(o.Shape) and abs(o.Shape.Volume - 8000) < 1e-6)
        lid_obj = doc.getObject("Lid")
        lid_obj.Placement.Base = V(0, 0, 0.005)
        doc.recompute()
        check("lid moved 0.005: re-sews within 0.01 (V %.4f, valid %s)" % (o.Shape.Volume, o.isValid()),
              o.isValid() and watertight(o.Shape) and o.Shape.Volume > 8000)
        lid_obj.Placement.Base = V(0, 0, 0.5)
        doc.recompute()
        check("lid moved 0.5: the solid cannot close, the feature fails (%s)" % o.State,
              not o.isValid())
        lid_obj.Placement.Base = V(0, 0, 0)
        doc.recompute()
        check("lid moved back: the feature recovers (V %.4f)" % o.Shape.Volume,
              o.isValid() and abs(o.Shape.Volume - 8000) < 1e-6)
        path = os.path.join(tempfile.mkdtemp(), "sew.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        o = doc.getObject("Closed")
        o.touch()
        doc.recompute()
        check("reopened: re-sews to the same solid (V %.6f, links %s)"
              % (o.Shape.Volume, sorted(x.Name for x, _ in o.Source)),
              o.isValid() and abs(o.Shape.Volume - 8000) < 1e-6
              and sorted(x.Name for x, _ in o.Source) == ["Cup", "Lid"] and abs(float(o.Tolerance) - 0.01) < 1e-12
              and o.Solid and not o.Heal)
    finally:
        FoamApp.closeDocument(doc.Name)


def refusal_checks():
    doc, graph, run = session("SewRefuse")
    try:
        feature(doc, "Gap", Part.Compound(box_faces(dx=0.005)))
        feature(doc, "Open", Part.Compound(box_faces(drop=5)))
        feature(doc, "Tee", Part.Compound([Part.Face(w) for w in tee_faces()]))
        doc.recompute()
        cases = [
            ("solid on a gap wider than the tolerance", dict(sources=["Gap"], solid=True), "gap 0.005"),
            ("solid on an opening", dict(sources=["Open"], solid=True), "CAD.SURFACE.FILL"),
            ("solid on a non-manifold T", dict(sources=["Tee"], solid=True), "non-manifold"),
            ("zero tolerance", dict(sources=["Gap"], tolerance=mm(0)), "positive"),
            ("unit-bare tolerance", dict(sources=["Gap"], tolerance=0.01), "Quantity"),
            ("non-boolean heal", dict(sources=["Gap"], heal="yes"), "true or false"),
            ("non-boolean solid", dict(sources=["Gap"], solid=1), "true or false"),
            ("an edge reference", dict(sources=["Gap.Edge1"]), "not a face"),
            ("no sources", dict(sources=[]), "sources"),
        ]
        for label, params, needle in cases:
            before, n = graph.head, len(doc.Objects)
            r = run(SEW, **params)
            check("refuses %s: %s" % (label, (r.message or "")[:220]),
                  not r.succeeded and needle in (r.message or "") and graph.head == before and len(doc.Objects) == n)
    finally:
        FoamApp.closeDocument(doc.Name)


def meshed_check():
    """BUG-177: the GUI tessellates faces for display, and a face's BoundBox then
    follows the mesh, which lies inside a convex surface. Sewing must not lose
    the face a sample point is on."""
    from foamcad.cad import sew as kernel
    import math
    cyl = Part.makeCylinder(10, 20).Faces[0].Surface
    faces = [cyl.toShape(0, math.pi, 0, 20), cyl.toShape(math.pi, 2 * math.pi, 0, 20)]
    for face in faces:
        face.tessellate(2.0)
    try:
        shape, rep = kernel.sew(faces, ["A", "B"], 1e-4)
        ok, note = rep["deviation_mm"] < 1e-9 and len(shape.Faces) == 2, "deviation %g" % rep["deviation_mm"]
    except kernel.SewError as exc:
        ok, note = False, str(exc)
    check("tessellated cylinder halves sew at 1e-4 (mesh box y max %.5f): %s"
          % (faces[0].BoundBox.YMax, note), ok)


def undo_check():
    doc, graph, run = session("SewUndo")
    try:
        feature(doc, "Box", Part.Compound(box_faces()))
        doc.recompute()
        n = len(doc.Objects)
        r = run(SEW, name="Undone", sources=["Box"], solid=True)
        doc.undo()
        check("one undo removes %s (%s)" % (SEW, r.message or "ok"),
              r.succeeded and len(doc.Objects) == n and doc.getObject("Undone") is None)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    sew_checks()
    parametric_checks()
    refusal_checks()
    meshed_check()
    undo_check()
    print("SEW: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
