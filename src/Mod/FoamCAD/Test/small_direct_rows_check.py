# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-2-5, F-2-6, F-2-10, F-5-7, F-5-8 and F-28-1: six small faults of direct edits and surfaces.

Headless facade (FoamCADCmd); every expected value is box or prism arithmetic.
"""
import os
import sys
import tempfile
import traceback

_here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (_here, os.path.dirname(_here)) if p not in sys.path]

import FoamApp
import Part

from foamcad.facade.envelope import Quantity
from stale_dependants_check import V, Z, box, face, mm, near, session, told

passed = failed = 0
RAW = ("Invalid shape name", "out of bound")


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""), flush=True)


def edge(shape, a, b):
    """The number of the edge with these ends."""
    ends = {tuple(round(c, 6) for c in p) for p in (a, b)}
    return next(i for i, e in enumerate(shape.Edges, 1) if {tuple(round(c, 6) for c in v.Point) for v in e.Vertexes} == ends)


def with_surface():
    """A Body 40 x 30 x 20 and a surface 10 mm out of its top front edge."""
    doc, run = session()
    body = doc.addObject("PartDesign::Body", "Body")
    b = body.newObject("PartDesign::AdditiveBox", "Block")
    b.Length, b.Width, b.Height = 40, 30, 20
    doc.recompute()
    front = edge(body.Shape, (0, 0, 20), (40, 0, 20))
    result, surface = run("CAD.SURFACE.PROFILE", profile="Body.Edge%d" % front, direction=[0, -1, 0], length=mm(10))
    check("control: the surface is made", result.succeeded and near(surface.Shape.Area, 400), told(result)[:200])
    return doc, run, body, surface


def a_round_beside_the_edge():
    for what, ends, length in (("a vertical edge at its end", ((0, 0, 0), (0, 0, 20)), 37), ("the side top edge", ((0, 0, 20), (0, 30, 20)), 37),
                               ("an edge far from it", ((0, 30, 0), (40, 30, 0)), 40)):
        for operation, size in (("CAD.FILLET", "radius"), ("CAD.CHAMFER", "distance")):
            doc, run, body, surface = with_surface()
            result, _ = run(operation, base="Body", edges=[edge(body.Shape, *ends)], **{size: mm(3)})
            check("%s on %s: made, the surface keeps to its edge" % (operation, what),
                  result.succeeded and near(surface.Shape.Area, 10 * length) and "Invalid" not in surface.State,
                  (surface.Shape.Area, surface.State, told(result)[:250]))
            doc.undo()
            doc.recompute()
            check("... undone: as before", near(surface.Shape.Area, 400) and near(body.Shape.Volume, 24000), surface.Shape.Area)
            doc.redo()
            doc.recompute()
            check("... redone", near(surface.Shape.Area, 10 * length), (surface.Shape.Area, surface.State))
    doc, run, body, surface = with_surface()
    result, _ = run("CAD.FILLET", base="Body", edges=[edge(body.Shape, (0, 0, 20), (40, 0, 20))], radius=mm(3))
    check("a round on the edge itself is refused in plain words, nothing is changed",
          not result.succeeded and "no longer has the edge" in told(result) and not any(r in told(result) for r in RAW)
          and near(body.Shape.Volume, 24000) and near(surface.Shape.Area, 400), told(result)[:400])


def a_notch_in_the_edge():
    doc, run, body, surface = with_surface()
    notch = body.newObject("PartDesign::SubtractiveBox", "Notch")
    notch.Length, notch.Width, notch.Height = 10, 5, 5
    notch.Placement.Base = V(15, 0, 15)
    doc.recompute()
    check("a notch cuts the edge in two: the surface has the two pieces", near(surface.Shape.Area, 300) and len(surface.Shape.Faces) == 2,
          (surface.Shape.Area, len(surface.Shape.Faces), surface.State, surface.getStatusString()))
    name = surface.Name
    path = os.path.join(tempfile.mkdtemp(), "notch.foamcad")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    body, surface, notch = (doc.getObject(n) for n in ("Body", name, "Notch"))
    check("saved and opened again: the same", near(surface.Shape.Area, 300) and "Invalid" not in surface.State, surface.State)
    body.Placement.Base = V(0, 0, 100)
    doc.recompute()
    check("the body moved: the surface goes with it", near(surface.Shape.Area, 300) and near(surface.Shape.BoundBox.ZMax, 120),
          (surface.Shape.Area, surface.Shape.BoundBox.ZMax, surface.State))
    notch.Placement.Base = V(15, 10, 15)
    doc.recompute()
    check("the notch moved off the edge: one whole surface", near(surface.Shape.Area, 400) and len(surface.Shape.Faces) == 1,
          (surface.Shape.Area, surface.State))


def two_outlines_of_a_sketch():
    doc, run = session()
    s = doc.addObject("Sketcher::SketchObject", "S")
    for x in (0, 50):
        s.addGeometry(Part.Circle(V(x, 0, 0), Z, 10))
    doc.recompute()
    count = len(doc.Objects)
    result, _ = run("DIRECT.PULL.SKETCH_REGION", base="S", distance=mm(10), result_policy="modify")
    said = told(result)
    check("two outlines: refused with advice that can be followed", not result.succeeded and "Result Modify" not in said
          and "one at a time" in said and len(doc.Objects) == count, said[:400])


def a_name_given_to_a_pull_stays():
    doc, run = session()
    b = box(doc, "B", 40, 30, 20)
    _, p = run("DIRECT.PULL.PLANAR", base="B", seed=face(b.Shape, Z), distance=mm(5))
    p.Label = "Housing"
    result, _ = run("DIRECT.PULL.PLANAR", base=p.Name, seed=face(p.Shape, Z), distance=mm(-5))
    shown = [o for o in doc.Objects if o.Visibility and hasattr(o, "Shape")]
    check("pulled out and back: the body on screen is still Housing", result.succeeded and [o.Label for o in shown] == ["Housing"]
          and near(shown[0].Shape.Volume, 24000), ([o.Label for o in doc.Objects], told(result)[:200]))
    _, p = run("DIRECT.PULL.PLANAR", base=shown[0].Name, seed=face(shown[0].Shape, Z), distance=mm(5))
    p.Label = "Case"
    result, p = run("DIRECT.PULL.PLANAR", base=p.Name, seed=face(p.Shape, Z), distance=mm(5))
    check("two pulls made one: the name given in between stays", [o.Label for o in doc.Objects if o.Visibility] == ["Case"],
          ([o.Label for o in doc.Objects], told(result)[:200]))


def a_mesh_put_in_place():
    import Mesh

    doc, run = session()
    m = doc.addObject("Mesh::Feature", "M")
    m.Mesh = Mesh.createBox(20, 20, 20)
    doc.recompute()
    result, s = run("CAD.CURVE.MESH_SECTION", source="M", axis="Z", stations=[mm(0)])
    check("control: a section of a box 20 wide", result.succeeded and near(s.Shape.Length, 80), told(result)[:300])
    m.Mesh = Mesh.createBox(40, 40, 40)
    doc.recompute()
    check("another mesh in its place: the section follows", near(s.Shape.Length, 160), (s.Shape.Length, s.State))
    check("and is then up to date", "Touched" not in s.State and doc.recompute() == 0, s.State)


def a_lattice_on_a_flat_surface():
    doc, run = session()
    f = doc.addObject("Part::Feature", "F")
    f.Shape = Part.makePlane(40, 40)
    doc.recompute()
    result, d = run("CAD.SURFACE.DEFORM", source="F", mode="lattice", lattice=[3, 3, 3],
                    handles=[{"index": [1, 1, 1], "offset": [mm(0), mm(0), mm(5)]}])
    # the middle point of 3 x 3 has the weight 1/2 * 1/2 at the middle
    check("the default point moves a flat surface", result.succeeded and near(d.Shape.BoundBox.ZMax, 1.25, 0.05),
          (d and d.Shape.BoundBox.ZMax, told(result)[:300]))


def a_cone_edited_to_a_point():
    doc, run = session()
    c = doc.addObject("Part::Cone", "Cone")
    c.Radius1, c.Radius2, c.Height = 20, 5, 60
    doc.recompute()
    result, s = run("CAD.SHELL", base="Cone", faces=[face(c.Shape, -Z)], thickness=mm(1))
    check("control: the cone is hollowed", result.succeeded, told(result)[:200])
    result, _ = run("CAD.FEATURE.EDIT", object="Cone", property="Radius2", value=mm(0), on_failure="refuse")
    said = told(result)
    check("its top edited to a point: plain words", not any(r in said for r in RAW) and
          (result.succeeded or "no longer on its body" in said), said[:500])


CASES = (a_round_beside_the_edge, a_notch_in_the_edge, two_outlines_of_a_sketch, a_name_given_to_a_pull_stays,
         a_mesh_put_in_place, a_lattice_on_a_flat_surface, a_cone_edited_to_a_point)


def main():
    for case in CASES:
        try:
            case()
        except Exception:  # noqa: BLE001
            check("%s ran without an exception" % case.__name__, False, traceback.format_exc()[-600:])
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
    print("%s: %d pass, %d fail" % (__name__, passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
