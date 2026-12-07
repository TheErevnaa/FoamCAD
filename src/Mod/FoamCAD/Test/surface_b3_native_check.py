"""Headless native check: B3 surface creation and editing (SF-3, SF-5, SF-6), through the Facade.

- CAD.SURFACE.RULED / PLANAR / PROFILE (extrude, revolve, sweep of an open profile);
- CAD.SURFACE.BOUNDARY: G0 patch within the boundary tolerance; G1 patch between two support planes
  with the tangent angle measured, and a refusal that names the edge when a support leans the wrong way
  (the CR-10 spike result is printed as 'SPIKE');
- CAD.SURFACE.EXTEND: tangent / curvature / auto strips, extend to a face, extend to a point, whole boundary;
- CAD.SURFACE.TRIM mutual, CAD.SURFACE.OFFSET per-face distances;
- CAD.SURFACE.UNTRIM (holes, one loop), DELETE_FACE with a G1 boundary patch, TO_NURBS, ORIENT, REBUILD;
- CAD.SURFACE.EDIT remove_knot and reduce_degree.
"""

from __future__ import annotations

import math
import sys
import traceback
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
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def add(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def line(a, b):
    return Part.makeLine(V(*a), V(*b))


def area(doc, name):
    return doc.getObject(name).Shape.Area


def wall(x, y0, y1, z0, z1):
    """A planar face in the plane X = x."""
    pts = [V(x, y0, z0), V(x, y1, z0), V(x, y1, z1), V(x, y0, z1), V(x, y0, z0)]
    return Part.Face(Part.makePolygon(pts))


def edge_index(shape, a, b):
    """1-based index of the straight edge from a to b (either direction)."""
    for i, e in enumerate(shape.Edges, 1):
        p, q = e.Vertexes[0].Point, e.Vertexes[-1].Point
        if ((p - V(*a)).Length < 1e-6 and (q - V(*b)).Length < 1e-6) or \
                ((p - V(*b)).Length < 1e-6 and (q - V(*a)).Length < 1e-6):
            return i
    raise AssertionError(f"no edge {a}-{b}")


def face_index_at(shape, point):
    for i, f in enumerate(shape.Faces, 1):
        if f.distToShape(Part.Vertex(V(*point)))[0] < 1e-6:
            return i
    raise AssertionError(f"no face at {point}")


def step(label, fn, *args):
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - a failing step must not hide the others
        check(f"{label} raised {type(exc).__name__}: {exc}", False)
        traceback.print_exc()


def create_checks(doc, run):
    add(doc, "L1", line((0, 0, 0), (10, 0, 0)))
    add(doc, "L2", line((0, 10, 5), (10, 10, 5)))
    ok(run("CAD.SURFACE.RULED", curves=["L1", "L2"], name="Ruled"), "a ruled surface between two lines")
    check("ruled area is 10 x sqrt(10^2+5^2)", abs(area(doc, "Ruled") - 10 * math.hypot(10, 5)) < 1e-6)
    refused(run("CAD.SURFACE.RULED", curves=["L1"], name="Bad"), "a ruled surface from one curve")

    box = add(doc, "PlanarWire", Part.makePolygon([V(0, 0, 3), V(20, 0, 3), V(20, 10, 3), V(0, 10, 3), V(0, 0, 3)]))
    ok(run("CAD.SURFACE.PLANAR", boundary=["PlanarWire"], name="Planar"), "a planar surface from a closed polygon")
    check("planar area is 200", abs(area(doc, "Planar") - 200) < 1e-6)
    skew = add(doc, "SkewWire", Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 10, 4), V(0, 10, 0), V(0, 0, 0)]))
    refused(run("CAD.SURFACE.PLANAR", boundary=["SkewWire"], name="BadPlanar"), "a planar surface from a skew polygon")

    add(doc, "Open", Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 5, 0)]))
    ok(run("CAD.SURFACE.PROFILE", profile="Open", kind="extrude", length=mm(20), direction="Z", name="Ex"),
       "extrude an open profile to a surface")
    check("extrude area is 15 x 20", abs(area(doc, "Ex") - 15 * 20) < 1e-6)
    add(doc, "Gen", line((5, 0, 0), (8, 0, 10)))
    r = ok(run("CAD.SURFACE.PROFILE", profile="Gen", kind="revolve", axis="Z", name="Rev"), "revolve a line into a cone")
    check("revolved cone area matches pi r (r1+r2)... frustum", abs(area(doc, "Rev") - math.pi * (5 + 8) * math.hypot(3, 10)) < 1e-3)
    add(doc, "SweepPath", Part.makePolygon([V(0, 0, 0), V(0, 0, 30)]))
    add(doc, "SweepProf", line((0, 0, 0), (6, 0, 0)))
    ok(run("CAD.SURFACE.PROFILE", profile="SweepProf", kind="sweep", path="SweepPath", name="Sw"),
       "sweep an open profile along a path")
    check("sweep area is 6 x 30", abs(area(doc, "Sw") - 180) < 1e-3)
    refused(run("CAD.SURFACE.PROFILE", profile="Open", kind="extrude", name="NoLen"), "an extrude without length")
    refused(run("CAD.SURFACE.PROFILE", profile="Open", kind="extrude", length=mm(5), axis="Z"),
            "an extrude with a revolve parameter")


def boundary_checks(doc, run):
    # G0: four curves of a warped quad
    pts = [(0, 0, 0), (10, 0, 1), (10, 10, 0), (0, 10, 1)]
    for i in range(4):
        add(doc, f"B{i}", line(pts[i], pts[(i + 1) % 4]))
    r = ok(run("CAD.SURFACE.BOUNDARY", boundary=["B0.Edge1", "B1.Edge1", "B2.Edge1", "B3.Edge1"], name="Bd0"),
           "a G0 boundary patch over four lines")
    rep = artifact(r, "boundary_report") or {}
    check(f"G0 boundary gap {rep.get('boundary_gap_mm')} mm is within 0.01 mm", rep.get("boundary_gap_mm", 9) <= 0.01)

    # G1 between two flat supports: bottom support z=0 for y<0, top support z=4 for y>10
    sup0 = add(doc, "Sup0", Part.makePlane(10, 10, V(0, -10, 0), V(0, 0, 1)))
    sup1 = add(doc, "Sup1", Part.makePlane(10, 10, V(0, 10, 4), V(0, 0, 1)))
    for name, x in (("SideL", 0), ("SideR", 10)):  # S-curves that leave both supports flat
        curve = Part.BSplineCurve()
        # three flat poles at each end: tangent AND curvature-continuous with a flat support (G2 needs both)
        curve.buildFromPoles([V(x, y, z) for y, z in ((0, 0), (2, 0), (4, 0), (6, 4), (8, 4), (10, 4))])
        add(doc, name, curve.toShape())
    e0 = edge_index(sup0.Shape, (0, 0, 0), (10, 0, 0))
    e1 = edge_index(sup1.Shape, (0, 10, 4), (10, 10, 4))
    r = run("CAD.SURFACE.BOUNDARY", name="Bd1", poles=20, boundary=[
        {"edge": f"Sup0.Edge{e0}", "continuity": "G1", "support": "Sup0.Face1"},
        "SideR.Edge1",
        {"edge": f"Sup1.Edge{e1}", "continuity": "G1", "support": "Sup1.Face1"},
        "SideL.Edge1"])
    ok(r, "a G1 boundary patch between two flat supports")
    rep = artifact(r, "boundary_report") or {}
    rows = rep.get("continuity") or []
    worst = max((row["angle_deg"] for row in rows), default=99)
    check(f"G1 tangent angle {worst:.3f} deg is within 1 deg on {len(rows)} constrained sides", rows and worst <= 1.0)
    check(f"G1 boundary gap {rep.get('boundary_gap_mm')} mm is within 0.01 mm", rep.get("boundary_gap_mm", 9) <= 0.01)
    print(f"SPIKE boundary patch (CR-10): G0 gap and G1 angle measured as above; report={rep}", flush=True)
    r = run("CAD.SURFACE.BOUNDARY", name="Bd2", poles=40, boundary=[
        {"edge": f"Sup0.Edge{e0}", "continuity": "G2", "support": "Sup0.Face1"},
        "SideR.Edge1",
        {"edge": f"Sup1.Edge{e1}", "continuity": "G2", "support": "Sup1.Face1"},
        "SideL.Edge1"])
    ok(r, "a G2 boundary patch between two flat supports")
    rows = (artifact(r, "boundary_report") or {}).get("continuity") or []
    check(f"G2 curvature excess at the supports is zero ({[round(x.get('curvature_excess', 9), 6) for x in rows]})",
          rows and all(x.get("curvature_excess", 9) == 0 for x in rows))
    back = add(doc, "SupBack", Part.makePlane(10, 10, V(0, 0, 4)))
    e_back = edge_index(back.Shape, (0, 10, 4), (10, 10, 4))
    refused(run("CAD.SURFACE.BOUNDARY", name="BdLean", boundary=[
        {"edge": f"Sup0.Edge{e0}", "continuity": "G1", "support": "Sup0.Face1"}, "SideR.Edge1",
        {"edge": f"SupBack.Edge{e_back}", "continuity": "G1", "support": "SupBack.Face1"}, "SideL.Edge1"]),
        "a G1 support that lies on the patch side", "leans")
    refused(run("CAD.SURFACE.BOUNDARY", name="BdBad", boundary=[
        {"edge": f"Sup0.Edge{e0}", "continuity": "G1"}, "SideR.Edge1", "B2.Edge1", "SideL.Edge1"]),
        "a G1 edge without a support face", "support")
    refused(run("CAD.SURFACE.BOUNDARY", name="BdBad2", boundary=["B0.Edge1", "B1.Edge1", "B2.Edge1"]),
            "a boundary patch from three edges")


def extend_checks(doc, run):
    add(doc, "Pl", Part.makePlane(10, 10))
    pl = doc.getObject("Pl").Shape
    ex = edge_index(pl, (10, 0, 0), (10, 10, 0))
    r = ok(run("CAD.SURFACE.EXTEND", edge=f"Pl.Edge{ex}", face="Pl.Face1", length=mm(5), mode="tangent", name="ExT"),
           "a tangent extension")
    check("tangent extension adds 5 x 10 of area", abs(area(doc, "ExT") - 150) < 0.5)
    ok(run("CAD.SURFACE.EXTEND", edge=f"Pl.Edge{ex}", face="Pl.Face1", length=mm(5), mode="curvature", name="ExC"),
       "a curvature extension")
    check("curvature extension adds 5 x 10 of area", abs(area(doc, "ExC") - 150) < 0.5)
    ok(run("CAD.SURFACE.EXTEND", edge=f"Pl.Edge{ex}", face="Pl.Face1", length=mm(5), mode="auto", name="ExA"),
       "an auto extension")
    add(doc, "Wall", wall(22, -10, 20, -10, 20))
    r = ok(run("CAD.SURFACE.EXTEND", edge=f"Pl.Edge{ex}", face="Pl.Face1", to_face="Wall.Face1", name="ExF"),
           "an extension to a face")
    check("extension to the wall at x = 22 reaches it (area 220)", abs(area(doc, "ExF") - 220) < 1.0)
    r = ok(run("CAD.SURFACE.EXTEND", edge=f"Pl.Edge{ex}", face="Pl.Face1", to_point=[mm(18), mm(5), mm(0)], name="ExP"),
           "an extension to a point")
    check("extension to x = 18 reaches it (area 180)", abs(area(doc, "ExP") - 180) < 1.0)
    ok(run("CAD.SURFACE.EXTEND", face="Pl.Face1", length=mm(2), whole_boundary=True, name="ExW"),
       "a whole-boundary extension")
    check("whole boundary adds 2 mm all round (area 196)", abs(area(doc, "ExW") - 196) < 0.5)
    refused(run("CAD.SURFACE.EXTEND", edge=f"Pl.Edge{ex}", face="Pl.Face1", mode="tangent"),
            "an extension without length or target", "length")
    refused(run("CAD.SURFACE.EXTEND", edge=f"Pl.Edge{ex}", face="Pl.Face1", length=mm(2), to_face="Wall.Face1"),
            "an extension with length and a target")


def trim_offset_checks(doc, run):
    add(doc, "TA", Part.makePlane(20, 20, V(-10, -10, 0)))
    add(doc, "TB", wall(0, -10, 10, -10, 10))
    r = run("CAD.SURFACE.TRIM", target="TA", tool="TB", mutual=True, keep=[[mm(5), mm(0), mm(0)], [mm(0), mm(0), mm(5)]],
            name="Mut")
    ok(r, "a mutual trim keeping one piece of each surface")
    rep = artifact(r, "trim_report") or {}
    check(f"mutual trim keeps one piece from each ({rep.get('kept_from_target')}/{rep.get('kept_from_tool')})",
          rep.get("kept_from_target") == 1 and rep.get("kept_from_tool") == 1)

    two = Part.Compound([Part.makePlane(10, 10), Part.makePlane(10, 10, V(0, 0, 30))])
    add(doc, "Two", two)
    r = run("CAD.SURFACE.OFFSET", source="Two", distance=mm(2), face_distances={"Two.Face2": 5}, name="OffPF")
    ok(r, "an offset with a per-face distance")
    rep = artifact(r, "offset_report") or {}
    groups = sorted(g["distance_mm"] for g in rep.get("groups", []))
    check(f"two distance groups {groups}", groups == [2.0, 5.0])
    refused(run("CAD.SURFACE.OFFSET", source="Two", distance=mm(2), face_distances={"Two.Face9": 5}),
            "an offset naming a face that is not in the source", "face")


def rework_checks(doc, run):
    outer = Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 20, 0), V(0, 20, 0), V(0, 0, 0)])
    hole = Part.makePolygon([V(5, 5, 0), V(15, 5, 0), V(15, 15, 0), V(5, 15, 0), V(5, 5, 0)])
    holed = add(doc, "Holed", Part.Face([outer, hole]))
    he = [i for i, e in enumerate(holed.Shape.Edges, 1) if e.CenterOfMass.x in (5, 15) or e.CenterOfMass.y in (5, 15)
          and 4 < e.CenterOfMass.x < 16 and 4 < e.CenterOfMass.y < 16]
    inner_edge = next(i for i, e in enumerate(holed.Shape.Edges, 1)
                      if abs(e.CenterOfMass.x - 5) < 1e-6 and abs(e.CenterOfMass.y - 10) < 1e-6)
    r = ok(run("CAD.SURFACE.UNTRIM", source="Holed.Face1", mode="loop", loop=f"Holed.Edge{inner_edge}", name="UnL"),
           "untrim one loop")
    check("untrim loop restores the 20 x 20 face", abs(area(doc, "UnL") - 400) < 1e-6)
    ok(run("CAD.SURFACE.UNTRIM", source="Holed.Face1", mode="holes", name="UnH"), "untrim all holes")
    check("untrim holes restores the 20 x 20 face", abs(area(doc, "UnH") - 400) < 1e-6)
    refused(run("CAD.SURFACE.UNTRIM", source="Holed.Face1", mode="all", loop="Holed.Edge1"),
            "a loop given with mode all", "loop")

    # delete the centre of a 3 x 3 flat sheet and patch with G1
    faces = [Part.makePlane(10, 10, V(10 * i, 10 * j, 0)) for i in range(3) for j in range(3)]
    sheet = Part.Compound(faces)
    sheet.sewShape(1e-6)
    add(doc, "Sheet", sheet)
    fi = face_index_at(sheet, (15, 15, 0))
    r = ok(run("CAD.SURFACE.DELETE_FACE", delete=[f"Sheet.Face{fi}"], patch="boundary", name="Del"),
           "delete the centre face and patch it G1")
    rep = artifact(r, "delete_face_report") or {}
    check(f"the opening was patched ({rep.get('patches')})", rep.get("openings") == 1 and rep.get("patches"))
    check("the patched sheet has its original area 900", abs(area(doc, "Del") - 900) < 0.5)
    refused(run("CAD.SURFACE.DELETE_FACE", delete=["Sheet.Face1", "Sheet.Face2"], patch="bogus"),
            "an unknown patch mode", "patch")

    plane = add(doc, "PlaneF", Part.makePlane(10, 10))
    ok(run("CAD.SURFACE.TO_NURBS", source="PlaneF", name="Nb"), "convert a plane to NURBS")
    check("the converted face is a B-spline surface", "BSpline" in type(doc.getObject("Nb").Shape.Faces[0].Surface).__name__)
    check("area is unchanged", abs(area(doc, "Nb") - 100) < 1e-6)
    refused(run("CAD.SURFACE.TO_NURBS", source="Nb"), "converting a B-spline face again", "already")

    n0 = plane.Shape.Faces[0].normalAt(0.5, 0.5)
    ok(run("CAD.SURFACE.ORIENT", source="PlaneF", action="flip", name="Fl"), "flip a face")
    n1 = doc.getObject("Fl").Shape.Faces[0].normalAt(0.5, 0.5)
    check("flip reverses the normal", n0.dot(n1) < -0.99)
    box = Part.makeBox(10, 10, 10)
    fs = list(box.Faces)
    fs[0] = fs[0].copy()
    fs[0].reverse()
    shell = Part.Shell(fs)
    add(doc, "Shell", shell)
    ok(run("CAD.SURFACE.ORIENT", source="Shell", action="unify", name="Un"), "unify a shell with one flipped face")

    grid = [[V(i * 4, j * 4, 1.5 * math.sin(i * 0.9) * math.cos(j * 0.7)) for j in range(7)] for i in range(7)]
    bs = Part.BSplineSurface()
    bs.interpolate(grid)
    add(doc, "Wavy", bs.toShape())
    r = ok(run("CAD.SURFACE.REBUILD", source="Wavy.Face1", u_poles=6, v_poles=6, u_degree=3, v_degree=3,
               tolerance=mm(1.0), name="Rb"), "rebuild a wavy surface to 6 x 6 poles")
    rep = artifact(r, "rebuild_report") or {}
    check(f"rebuild reports its deviation (max {rep.get('deviation_max_mm')} mm, 1.0 allowed)",
          rep.get("deviation_max_mm") is not None and rep["deviation_max_mm"] <= 1.0)
    refused(run("CAD.SURFACE.REBUILD", source="Wavy.Face1", u_poles=4, v_poles=4, tolerance=mm(0.0001), name="RbBad"),
            "a rebuild past its tolerance", "tolerance")


def edit_checks(doc, run):
    grid = [[V(i * 4, j * 4, 1.5 * math.sin(i * 0.9) * math.cos(j * 0.7)) for j in range(6)] for i in range(6)]
    bs = Part.BSplineSurface()
    bs.interpolate(grid)
    add(doc, "EdSurf", bs.toShape())
    ok(run("CAD.SURFACE.EDIT", target="EdSurf.Face1", action="insert_knot", direction="u", parameter=0.5, name="Ed"),
       "insert a knot")
    knots = doc.getObject("Ed").Shape.Faces[0].Surface.getUKnots()
    u0, u1 = knots[0], knots[-1]
    index = 1 + min(range(len(knots)), key=lambda i: abs(knots[i] - (u0 + u1) / 2))
    check(f"the inserted knot is at index {index} of {len(knots)} distinct u knots", 2 <= index < len(knots))
    r = ok(run("CAD.SURFACE.EDIT", target="Ed", action="remove_knot", direction="u", knot=index, tolerance=mm(0.01)),
           "remove the inserted knot")
    ok(run("CAD.SURFACE.EDIT", target="Ed", action="raise_degree", u_degree=5), "raise the u degree")
    ok(run("CAD.SURFACE.EDIT", target="Ed", action="reduce_degree", u_degree=4, tolerance=mm(0.01)),
       "reduce the u degree back by one")
    refused(run("CAD.SURFACE.EDIT", target="Ed", action="remove_knot", direction="u", knot=99), "a knot index out of range")
    refused(run("CAD.SURFACE.EDIT", target="Ed", action="reduce_degree", u_degree=9), "reducing to a higher degree")


def main():
    doc = FoamApp.newDocument("B3")
    facade, run = bind(doc)
    for label, fn in (("create", create_checks), ("boundary", boundary_checks), ("extend", extend_checks),
                      ("trim_offset", trim_offset_checks), ("rework", rework_checks), ("edit", edit_checks)):
        step(label, fn, doc, run)
    print(f"surface_b3_native_check: {passed} passed, {failed} failed", flush=True)
    FoamApp.closeDocument(doc.Name)
    return failed


failures = main()
if failures:
    raise SystemExit(1)
