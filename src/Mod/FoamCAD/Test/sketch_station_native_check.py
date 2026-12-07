# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.SKETCH.CREATE station= (SM-43).

Expected frames are written out, not read back from the kernel:

- station X / Y / Z at offset d: origin d along the axis, normal +axis, the
  sketch axes (Y, Z), (Z, X), (X, Y);
- a Part datum line through (5, 6, 7) along (1, 1, 0): origin at
  (5, 6, 7) + d (1, 1, 0)/sqrt 2, normal along the line;
- a PartDesign datum line in a Body, the Body's X origin axis and a box's
  straight edge give the same rule (origin at the line's origin / the edge's
  start);
- the attached station follows its datum line when the line moves;
- origin axes keep their own directions after a Part datum line is shaped
  (BUG-142, a core Part::Feature::getShape cache);
- a curved edge, a non-line object, an unknown station key, and station
  combined with plane / offset / support are refused with no sketch left
  behind;
- a sketch made at a station takes geometry and pads into a solid at that
  station.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(v, "mm")  # noqa: E731
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
          flush=True)


doc = FoamApp.newDocument("SketchStation")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_all(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def sketch(label, **params):
    before = {o.Name for o in doc.Objects}
    result = run("CAD.SKETCH.CREATE", **params)
    if not result.succeeded:
        check(label, False, result.message[:200])
        return None
    new = [o for o in doc.Objects if o.Name not in before and o.TypeId == "Sketcher::SketchObject"]
    return new[0] if new else None


def same(a, b, tol=1e-9):
    return (a - b).Length <= tol


def frame_check(label, obj, origin, normal, x=None):
    if obj is None:
        check(label, False, "no sketch")
        return
    place = obj.getGlobalPlacement()
    got_n = place.Rotation.multVec(V(0, 0, 1))
    got_x = place.Rotation.multVec(V(1, 0, 0))
    ok = same(place.Base, origin) and same(got_n, normal) and (x is None or same(got_x, x))
    check(label, ok, "origin %s normal %s x %s" % (place.Base, got_n, got_x))


def check_axes():
    for axis, normal, x in (("X", V(1, 0, 0), V(0, 1, 0)), ("Y", V(0, 1, 0), V(0, 0, 1)),
                            ("Z", V(0, 0, 1), V(1, 0, 0))):
        obj = sketch("station %s" % axis, name="St" + axis, station={"axis": axis, "offset": MM(25)})
        frame_check("station %s 25 mm: origin 25 %s, normal +%s, sketch x %s" % (axis, axis, axis, x),
                    obj, normal * 25, normal, x)
    obj = sketch("station x lower case, no offset", name="StX0", station={"axis": "x"})
    frame_check("station x with no offset: at the origin", obj, V(), V(1, 0, 0))
    obj = sketch("negative station", name="StZneg", station={"axis": "Z", "offset": MM(-12.5)})
    frame_check("station Z -12.5 mm", obj, V(0, 0, -12.5), V(0, 0, 1))
    obj = sketch("station in cm", name="StYcm", station={"axis": "Y", "offset": Quantity(3, "cm")})
    frame_check("station Y 3 cm = 30 mm", obj, V(0, 30, 0), V(0, 1, 0))


def check_lines():
    line = doc.addObject("Part::DatumLine", "Axis1")
    direction = V(1, 1, 0).normalize()
    line.Placement = FoamApp.Placement(V(5, 6, 7), FoamApp.Rotation(V(0, 0, 1), direction))
    doc.recompute()
    obj = sketch("datum line station", name="StLine", station={"axis": "Axis1", "offset": MM(10)})
    frame_check("Part datum line: origin + 10 along the line, normal along it", obj,
                V(5, 6, 7) + direction * 10, direction)
    check("datum line station is attached NormalToEdge",
          obj is not None and obj.MapMode == "NormalToEdge" and obj.AttachmentSupport[0][0] is line,
          obj and "%s %s" % (obj.MapMode, obj.AttachmentSupport))

    line.Placement = FoamApp.Placement(V(0, 0, 50), FoamApp.Rotation(V(0, 0, 1), V(0, 0, 1)))
    doc.recompute()
    frame_check("moving the datum line moves the station with it", obj, V(0, 0, 60), V(0, 0, 1))

    body = doc.addObject("PartDesign::Body", "Body")
    doc.recompute()
    pd = doc.addObject("PartDesign::Line", "PDAxis")
    body.addObject(pd)
    pd.Placement = FoamApp.Placement(V(1, 2, 3), FoamApp.Rotation(V(0, 0, 1), V(0, 1, 0)))
    doc.recompute()
    obj = sketch("PartDesign line station", name="StPD", station={"axis": "PDAxis", "offset": MM(4)})
    frame_check("PartDesign datum line: (1, 2+4, 3), normal +Y", obj, V(1, 6, 3), V(0, 1, 0))

    # BUG-142: Part::Feature::getShape cached ONE static edge for every
    # App::Line, so after a Part::DatumLine (base Z) was shaped, origin axes
    # (base X) came back along Z too, and vice versa.
    directions = {o.Role: o.Shape.Edges[0].Curve.Direction for o in body.Origin.OriginFeatures
                  if o.TypeId == "App::Line"}
    check("BUG-142: origin axes keep their own direction after a datum line was shaped",
          same(directions["X_Axis"], V(1, 0, 0)) and same(directions["Y_Axis"], V(0, 1, 0))
          and same(directions["Z_Axis"], V(0, 0, 1)) and same(line.Shape.Edges[0].Curve.Direction, V(0, 0, 1)),
          str(directions))
    x_axis = next(o for o in body.Origin.OriginFeatures if o.TypeId == "App::Line" and o.Role == "X_Axis")
    obj = sketch("origin axis station", name="StOrigin", station={"axis": x_axis.Name, "offset": MM(7)})
    frame_check("Body X origin axis: (7, 0, 0), normal +X", obj, V(7, 0, 0), V(1, 0, 0))

    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 20, 10
    doc.recompute()
    # Part::Box's bottom front edge runs (40,0,0) -> (0,0,0) in parameter
    # order, so its start is the far corner and "along it" is -X.
    index = next(i for i, e in enumerate(box.Shape.Edges, 1)
                 if {tuple(v.Point) for v in e.Vertexes} == {(0.0, 0.0, 0.0), (40.0, 0.0, 0.0)})
    edge = box.Shape.Edges[index - 1]
    start, direction = edge.valueAt(edge.FirstParameter), edge.tangentAt(edge.FirstParameter)
    obj = sketch("box edge station", name="StEdge", station={"axis": "Box.Edge%d" % index, "offset": MM(15)})
    frame_check("box edge: 15 mm from its start %s along %s" % (start, direction), obj,
                start + direction * 15, direction)
    check("box edge fixture is the x-axis edge", abs(abs(direction.x) - 1) < 1e-12, str(direction))


def refused(label, needle, **params):
    before = sorted(o.Name for o in doc.Objects)
    result = run("CAD.SKETCH.CREATE", **params)
    after = sorted(o.Name for o in doc.Objects)
    check(label, not result.succeeded and needle in result.message and before == after,
          "%s | objects %s" % (result.message[:160], "unchanged" if before == after else after))


def check_refusals():
    cyl = doc.addObject("Part::Cylinder", "Cyl")
    doc.recompute()
    curved = next(i for i, e in enumerate(cyl.Shape.Edges, 1) if type(e.Curve).__name__ == "Circle")
    refused("curved edge refused", "not a straight edge", station={"axis": "Cyl.Edge%d" % curved})
    refused("solid as an axis refused", "not a datum line", station={"axis": "Cyl"})
    refused("missing object refused", "Nope", station={"axis": "Nope"})
    refused("unknown station key refused", "station must be", station={"axis": "X", "angle": 3})
    refused("station without axis refused", "station must be", station={"offset": MM(3)})
    refused("station + plane refused", "drop plane", station={"axis": "X"}, plane="XY")
    refused("station + offset refused", "drop offset", station={"axis": "X"}, offset=MM(3))
    refused("station + support refused", "drop support", station={"axis": "X"}, support="Cyl", support_face=1)
    refused("bare offset number refused", "Quantity", station={"axis": "X", "offset": 3})


def check_pad():
    obj = sketch("pad fixture station", name="StPad", station={"axis": "X", "offset": MM(100)})
    if obj is None:
        return
    lines = [((0, 0), (10, 0)), ((10, 0), (10, 5)), ((10, 5), (0, 5)), ((0, 5), (0, 0))]
    for a, b in lines:
        obj.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)))
    doc.recompute()
    result = run("CAD.PAD", profile=obj.Name, length=MM(8), name="StationPad")
    pad = doc.getObject("StationPad")
    box = pad.Shape.BoundBox if pad is not None and result.succeeded else None
    expect = (100, 108, 0, 10, 0, 5)
    got = box and (box.XMin, box.XMax, box.YMin, box.YMax, box.ZMin, box.ZMax)
    check("pad from the X=100 station: x 100..108, y 0..10, z 0..5",
          got is not None and all(abs(g - e) < 1e-6 for g, e in zip(got, expect)),
          result.message[:160] if not result.succeeded else str(got))


def main():
    for step in (check_axes, check_lines, check_refusals, check_pad):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            import traceback  # noqa: PLC0415
            traceback.print_exc()
            check("%s raised" % step.__name__, False, repr(exc))
    print("\n%d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
