# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check, BUG-4879 and BUG-4886: a dimension lies on the lines the view draws.

A dimension measures a model edge. BUG-4879: on a view turned by its Rotation its points were not turned, so it lay
off the drawn edge and its horizontal and vertical were those of the unturned view. BUG-4886: on a broken view its
points were those of the unbroken part. A dimension on a plain view must stay where it was.

Every expected number is computed from the fixture's own coordinates.
Run: python Distribution/run_checks.py --filter bug4879_turned_broken_dimension_native_check --no-units
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

for extra in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

sys.modules["__main__"].App = FoamApp  # TechDraw removes a view's children with a line run in __main__

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
SCALE = 2.0
CENTRE = V(30, 10, 15)
FRONT, BACK = (V(1, 0, 0), V(0, 0, 1)), (V(-1, 0, 0), V(0, 0, 1))  # to the right and up on the sheet
passed = failed = 0
lines = []


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    lines.append("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % (detail,)) if detail != "" else ""))


def session():
    doc = FoamApp.newDocument("Td%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def must(facade, operation, **params):
    result = facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
    if not result.succeeded:
        raise RuntimeError("%s: %s" % (operation, result.message))
    return result


def part(doc):
    """60 x 20 x 30 with a slope at the top right and a round hole at x 50, z 6."""
    outline = [V(0, 0, 0), V(60, 0, 0), V(60, 0, 12), V(40, 0, 30), V(0, 0, 30)]
    solid = Part.Face(Part.makePolygon(outline + outline[:1])).extrude(V(0, 20, 0))
    obj = doc.addObject("Part::Feature", "Step")
    obj.Shape = solid.cut(Part.makeCylinder(3, 20, V(50, 0, 6), V(0, 1, 0)))
    doc.recompute()
    return obj


def edge_between(obj, a, b):
    for number, edge in enumerate(obj.Shape.Edges, 1):
        ends = [v.Point for v in edge.Vertexes]
        if len(ends) == 2 and any((p - a).Length < 1e-6 and (q - b).Length < 1e-6 for p, q in (ends, ends[::-1])):
            return "%s.Edge%d" % (obj.Name, number)
    raise RuntimeError("no edge %s %s" % (a, b))


def hole(obj):
    return next("%s.Edge%d" % (obj.Name, n) for n, e in enumerate(obj.Shape.Edges, 1)
                if e.Closed and abs(e.Length - 6 * math.pi) < 1e-6)


def on_paper(point, axes, rotation):
    """Where the view draws the model point: scaled, y down, turned counter-clockwise by the rotation."""
    p, a = point - CENTRE, math.radians(rotation)
    u, v = p.dot(axes[0]), p.dot(axes[1])
    return SCALE * (u * math.cos(a) - v * math.sin(a)), -SCALE * (u * math.sin(a) + v * math.cos(a))


def near(got, want, tol=1e-3):
    return abs(got[0] - want[0]) < tol and abs(got[1] - want[1]) < tol


def same_pair(points, wanted):
    return any(near(points[0], a) and near(points[1], b) for a, b in (wanted, wanted[::-1]))


def drawn_ends(view):
    out = []
    for index in range(200):
        try:
            edge = view.getEdgeByIndex(index)
        except Exception:  # noqa: BLE001 - past the last edge
            break
        out += [(SCALE * v.X, -SCALE * v.Y) for v in edge.Vertexes]
    return out


def dimension(doc, facade, view, name, kind, *edges):
    more = {"edge2": edges[1]} if len(edges) > 1 else {}
    must(facade, "DRAWING.DIMENSION", view=view.Name, edge=edges[0], kind=kind, name=name, **more)
    return doc.getObject(name)


def rounded(points):
    return [(round(p[0], 3), round(p[1], 3)) for p in points]


def linear(label, view, dim, wanted, value):
    points = dim.getLinearPoints()
    check("%s: its ends are those of the edge" % label, same_pair(points, wanted), (rounded(points), rounded(wanted)))
    ends = drawn_ends(view)
    check("%s: the view draws a line end at both" % label, all(any(near(p, e) for e in ends) for p in points),
          rounded(points))
    check("%s: it reads %.3f" % (label, value), abs(dim.getRawValue() - value) < 1e-3, dim.getRawValue())


def case_turned():
    doc, facade = session()
    step = part(doc)
    must(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")
    must(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Step", direction="front", name="Front", scale=SCALE,
         x=MM(200), y=MM(150))
    view = doc.getObject("Front")
    a, b, c, d = V(0, 0, 0), V(60, 0, 0), V(60, 0, 12), V(40, 0, 30)
    bottom, slope = edge_between(step, a, b), edge_between(step, c, d)
    for rotation in (0, 30, 90, 180):
        view.Rotation = rotation
        doc.recompute()
        tag = "4879: turned %d" % rotation
        ends = [on_paper(p, FRONT, rotation) for p in (a, b)]
        sizes = {"length": 60.0, "horizontal": abs(ends[0][0] - ends[1][0]) / SCALE,
                 "vertical": abs(ends[0][1] - ends[1][1]) / SCALE}
        for kind, value in sizes.items():
            if value > 1e-6:  # a dimension that would read 0 is refused
                dim = dimension(doc, facade, view, "D%s%d" % (kind, rotation), kind, bottom)
                linear("%s, %s" % (tag, kind), view, dim, ends, value)
        dim = dimension(doc, facade, view, "Dia%d" % rotation, "diameter", hole(step))
        points = dim.getArcPoints()
        want = on_paper(V(50, 0, 6), FRONT, rotation)
        check("%s, diameter: centred on the hole" % tag, near(points[0], want), (rounded(points[:1]), rounded([want])))
        check("%s, diameter: its line ends on the circle" % tag,
              all(abs((p - points[0]).Length - 3 * SCALE) < 1e-3 for p in points[1:3]), rounded(points))
        check("%s, diameter: it reads 6" % tag, abs(dim.getRawValue() - 6) < 1e-3, dim.getRawValue())
        dim = dimension(doc, facade, view, "Ang%d" % rotation, "angle", edge_between(step, b, c), slope)
        points = dim.getAnglePoints()
        want = [on_paper(p, FRONT, rotation) for p in (b, d, c)]
        check("%s, angle: legs and corner on the drawn lines" % tag,
              same_pair(points[:2], want[:2]) and near(points[2], want[2]), (rounded(points), rounded(want)))
        check("%s, angle: it reads the model angle" % tag,
              abs(dim.getRawValue() - math.degrees(math.atan2(20, 18))) < 1e-3, dim.getRawValue())
    return doc


def case_reopened(doc):
    """A stored file with turned views: opened again, its dimensions lie on the lines and read the same."""
    view = doc.getObject("Front")
    view.Rotation = 30
    doc.recompute()
    before = doc.getObject("Dlength0").getLinearPoints()
    path = os.path.join(tempfile.mkdtemp(), "turned.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    again = FoamApp.openDocument(path)
    for obj in again.Objects:
        obj.touch()
    again.recompute()
    linear("4879: stored and opened again, turned 30", again.getObject("Front"), again.getObject("Dlength0"),
           [on_paper(p, FRONT, 30) for p in (V(0, 0, 0), V(60, 0, 0))], 60.0)
    check("4879: opened again it lies where it was", same_pair(again.getObject("Dlength0").getLinearPoints(), before))


def case_detail():
    doc, facade = session()
    step = part(doc)
    must(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")
    must(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Step", direction="front", name="Front", scale=SCALE,
         x=MM(120), y=MM(150))
    front = doc.getObject("Front")
    must(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(50), MM(0), MM(6)], radius=MM(12), name="Det")
    view = doc.getObject("Det")
    view.setExpression("Scale", None)  # F-8-12: a detail goes along with the scale of its base view
    view.ScaleType = "Custom"
    view.Scale = SCALE
    view.FcAnchorModel = ""  # the anchor is set by hand below; the tracked one does not know the Rotation
    for rotation in (0, 90, 30):
        front.Rotation = rotation
        x, y = on_paper(V(50, 0, 6), FRONT, rotation)
        view.AnchorPoint = V(x / SCALE, -y / SCALE, 0)  # the detail circle stays over the hole of the turned view
        doc.recompute()
        dim = dimension(doc, facade, view, "DetDia%d" % rotation, "diameter", hole(step))
        points = dim.getArcPoints()
        circles = [e.Curve.Center for e in filter(None, (edge_at(view, i) for i in range(40)))
                   if hasattr(e.Curve, "Center") and abs(e.Curve.Radius - 3) < 1e-3]
        check("4879: detail of a view turned %d: the diameter lies on the drawn hole" % rotation,
              any(near(points[0], (SCALE * c.x, -SCALE * c.y)) for c in circles),
              (rounded(points[:1]), [(SCALE * c.x, -SCALE * c.y) for c in circles]))


def case_section():
    doc, facade = session()
    step = part(doc)
    must(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")
    must(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Step", direction="front", name="Front", scale=SCALE,
         x=MM(120), y=MM(150))
    must(facade, "DRAWING.VIEW.SECTION", base="Front", axis="y", side="+", offset=MM(5), name="Sec")
    view = doc.getObject("Sec")
    bottom = edge_between(step, V(0, 20, 0), V(60, 20, 0))
    for rotation in (0, 30):
        view.Rotation = rotation
        doc.recompute()
        dim = dimension(doc, facade, view, "SecL%d" % rotation, "length", bottom)
        points, ends = dim.getLinearPoints(), drawn_ends(view)
        check("4879: section turned %d: the length lies on the drawn edge" % rotation,
              all(any(near(p, e) for e in ends) for p in points), (rounded(points), rounded(ends)))


def edge_at(view, index):
    try:
        return view.getEdgeByIndex(index)
    except Exception:  # noqa: BLE001 - past the last edge
        return None


def broken_at(x, breaks, gap=2.0):
    """The part's x on the view with the material right of each break in place (the front view's own way)."""
    shift = 0.0
    for low, high in breaks:
        if x <= low:
            shift += high - low - gap
        elif x < high:
            shift += (high - x) * (1 - gap / (high - low))
    return x + shift


def case_broken():
    for direction, axes in (("front", FRONT), ("back", BACK)):
        doc, facade = session()
        step = part(doc)
        must(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")
        must(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Step", direction=direction, name="Front", scale=SCALE,
             x=MM(100), y=MM(150))
        # start and end count from the left of the view: x 10 to 30 of the part either way
        start = 10 if direction == "front" else 30
        must(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(start), end=MM(start + 20), gap=MM(2), name="Brk")
        view = doc.getObject("Brk")
        far = -1 if direction == "back" else 1  # the back view keeps the material on the other side in place
        # the shortened part is 42 long and the middle of the view is its middle
        for x, want in ((0, -21), (10, -11), (20, -10), (25, -9.5), (30, -9), (45, 6), (60, 21)):
            got = view.mapPoint3dToView(V(x, 0, 15))
            check("4886: %s: x %g is drawn at %g" % (direction, x, far * want), abs(got.x - far * want) < 1e-3, got.x)
        a, b, c, d = V(0, 0, 0), V(60, 0, 0), V(60, 0, 12), V(40, 0, 30)
        for rotation in (0, 90, 30):
            view.Rotation = rotation
            doc.recompute()
            tag = "4886: %s broken, turned %d" % (direction, rotation)

            def at(p):
                return on_paper(V(30 + broken_at(p.x, [(10, 30)]) - 39, p.y, p.z), axes, rotation)

            ends = [at(a), at(b)]
            linear("%s, length over the break" % tag, view,
                   dimension(doc, facade, view, "L%d" % rotation, "length", edge_between(step, a, b)), ends, 60.0)
            level = math.radians(rotation)
            if rotation != 90:
                linear("%s, horizontal over the break" % tag, view,
                       dimension(doc, facade, view, "H%d" % rotation, "horizontal", edge_between(step, a, b)), ends,
                       60.0 * math.cos(level))
            if rotation:
                linear("%s, vertical over the break" % tag, view,
                       dimension(doc, facade, view, "W%d" % rotation, "vertical", edge_between(step, a, b)), ends,
                       60.0 * math.sin(level))
            linear("%s, length beside the break" % tag, view,
                   dimension(doc, facade, view, "S%d" % rotation, "length", edge_between(step, c, d)), [at(c), at(d)],
                   math.hypot(20, 18))
            dim = dimension(doc, facade, view, "O%d" % rotation, "diameter", hole(step))
            check("%s, diameter: on the hole" % tag,
                  near(dim.getArcPoints()[0], at(V(50, 0, 6))) and abs(dim.getRawValue() - 6) < 1e-3,
                  (rounded(dim.getArcPoints()[:1]), rounded([at(V(50, 0, 6))]), dim.getRawValue()))
            dim = dimension(doc, facade, view, "N%d" % rotation, "angle", edge_between(step, a, b), edge_between(step, b, c))
            check("%s, angle: 90 at the corner" % tag,
                  near(dim.getAnglePoints()[2], at(b)) and abs(dim.getRawValue() - 90) < 1e-3,
                  (rounded(dim.getAnglePoints()), rounded([at(b)]), dim.getRawValue()))


def main():
    try:
        doc = case_turned()
        case_reopened(doc)
    except Exception as exc:  # noqa: BLE001 - recorded as a failed line
        check("4879: turned views", False, repr(exc)[:400])
    for case in (case_detail, case_section, case_broken):
        try:
            case()
        except Exception as exc:  # noqa: BLE001
            check(case.__name__, False, repr(exc)[:400])
    print("\n".join(lines))
    print("\n".join(line for line in lines if line.startswith("[FAIL")))  # last, so that a cut record has them
    print("%d passed, %d failed" % (passed, failed))
    if failed:
        raise SystemExit(1)


main()
