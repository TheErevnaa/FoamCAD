# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check (A9, wave A): drawing extensions -- BUG-593 dimension kinds, BUG-594/714 delete with views,
BUG-661 observer replacement, BUG-710 stretched edges, DR-2 views, DR-3 dimensions, DR-4 annotations, DR-5 export.

Fixtures are made here (a 100 x 50 x 20 plate with a 10 mm hole; a raw Part::Feature whose shape is swapped for the
unmapped-name cases); every expected number is the fixture's own, none is read back from the code under test.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
Set A9_USE_SRC=1 to run the source tree instead of the build copy (the build is what the product runs).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if os.environ.get("A9_USE_SRC") == "1":
    for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
        del sys.modules[_name]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
if os.environ.get("A9_USE_SRC") == "1":
    sys.path.remove(str(HERE))
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

# TechDraw removes a view's children with `App.getDocument(..).removeObject(..)` run in __main__; runpy swaps
# __main__ for a bare module, so give it the name FoamCAD's own console defines.
sys.modules["__main__"].App = FoamApp

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(v, "mm")  # noqa: E731
WORK = Path(tempfile.mkdtemp(prefix="foamcad_drawing_ext_"))
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def close(a, b, tol=1e-6):
    return a is not None and abs(a - b) <= tol


if os.environ.get("A9_LENIENT") == "1":  # development only: another agent's op may lack its matrix row mid-round
    from foamcad.facade import dispatch as _dispatch

    _register = _dispatch.Facade.register

    def _lenient(self, operation_id, handler, *args, **kwargs):
        try:
            return _register(self, operation_id, handler, *args, **kwargs)
        except ValueError as exc:
            if "capability matrix" not in str(exc):
                raise
            print("[lenient] skipped", operation_id, flush=True)

    _dispatch.Facade.register = _lenient


if os.environ.get("A9_TRACE") == "1":  # development only: print the traceback of a refused handler
    import traceback as _tb

    from foamcad.facade import params as _params

    _classify = _params.classify_failure

    def _traced(command_id, params, exc):
        _tb.print_exception(type(exc), exc, exc.__traceback__)
        return _classify(command_id, params, exc)

    _params.classify_failure = _traced


def new_session():
    doc = FoamApp.newDocument("Dx%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def run(facade, operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def artifact(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return {}


def ok(label, result):
    check(label, result.succeeded, (result.message or "")[:300])
    return result


def refused(label, result, fragment):
    text = (result.message or "") + " ".join(str(w) for w in (getattr(result, "warnings", ()) or ()))
    check(label, (not result.succeeded) and fragment.lower() in text.lower(), text[:300])
    return result


def find_edge(obj, geom, length=None, radius=None, direction=None, at=None):
    """Name of the model edge with these properties (searched by geometry, never by index)."""
    for index, edge in enumerate(obj.Shape.Edges, start=1):
        if type(edge.Curve).__name__ != geom:
            continue
        if length is not None and abs(edge.Length - length) > 1e-6:
            continue
        if radius is not None and abs(edge.Curve.Radius - radius) > 1e-6:
            continue
        if direction is not None:
            v = edge.valueAt(edge.LastParameter) - edge.valueAt(edge.FirstParameter)
            v.normalize()
            if max(abs(abs(v.x) - direction[0]), abs(abs(v.y) - direction[1]), abs(abs(v.z) - direction[2])) > 1e-6:
                continue
        if at is not None:
            mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
            if max(abs(mid.x - at[0]), abs(mid.y - at[1]), abs(mid.z - at[2])) > 1e-6:
                continue
        return "Edge%d" % index
    return None


def find_vertex(obj, at):
    for index, vertex in enumerate(obj.Shape.Vertexes, start=1):
        p = vertex.Point
        if max(abs(p.x - at[0]), abs(p.y - at[1]), abs(p.z - at[2])) <= 1e-6:
            return "Vertex%d" % index
    return None


def build_plate(facade):
    ok("plate created", run(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=MM(100), width=MM(50),
                            height=MM(20)))
    return ok("through hole created", run(facade, "CAD.HOLE", base="Plate", face="Face6",
                                           position=[MM(50), MM(25), MM(20)], diameter=MM(10),
                                           end_condition="through_all", name="Drilled"))


def drawing_with_front(facade, source="Drilled"):
    sheet = artifact(ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")), "drawing_sheet")
    ok("front view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet["sheet"], source=source, direction="front", name="Front"))
    return sheet["sheet"]


def raw_feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


# ------------------------------------------------------------------ cases


def case_stretch_710():
    """BUG-710: a dimensioned edge stretched along its own line stays ok and follows."""
    doc, facade = new_session()
    raw = raw_feature(doc, "Post", Part.makeBox(100, 50, 20))
    sheet = drawing_with_front(facade, "Post")
    edge = find_edge(raw, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    r = ok("dimension the 100 mm edge", run(facade, "DRAWING.DIMENSION", view="Front", edge="Post." + edge, name="Dim"))
    check("reads 100", close(artifact(r, "drawing_dimension").get("value_mm"), 100.0))
    raw.Shape = Part.makeBox(140, 50, 20)  # same edge, lengthened 40 mm along its own line
    doc.recompute()
    dim = doc.getObject("Dim")
    check("stretched edge: the recompute observer leaves it ok (not review), identity moved",
          dim.FcStatus == "ok" and dim.FcIdentity == "moved", "%s %s %s" % (dim.FcStatus, dim.FcIdentity, dim.FcReason[:100]))
    rows = artifact(ok("refresh", run(facade, "DRAWING.REFRESH", sheet=sheet)), "drawing_refresh")["dimensions"]
    check("stretched edge: the dimension reads 140", close(rows[0]["value_mm"], 140.0), str(rows[0]["value_mm"]))
    check("stretched edge: the remembered edge was updated (a second stretch follows too)",
          json.loads(dim.FcSig)["len"] == 140.0)
    raw.Shape = Part.makeBox(160, 50, 20)
    doc.recompute()
    run(facade, "DRAWING.REFRESH", sheet=sheet)
    check("second stretch also ok and reads 160", dim.FcStatus == "ok" and close(float(dim.getRawValue()), 160.0),
          "%s %s" % (dim.FcStatus, dim.getRawValue()))


def case_delete_with_views():
    """BUG-594 / BUG-714: deleting a model object a drawing draws."""
    doc, facade = new_session()
    build_plate(facade)
    sheet = drawing_with_front(facade)
    drilled = doc.getObject("Drilled")
    e100 = find_edge(drilled, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    ok("dimension", run(facade, "DRAWING.DIMENSION", view="Front", edge="Drilled." + e100, name="Dim"))
    count = doc.UndoCount
    refused("plain delete is refused and says how to proceed", run(facade, "CAD.DELETE", objects=["Drilled"]),
            "remove_from_drawings")
    check("a refusal adds no undo step", doc.UndoCount == count, "%d -> %d" % (count, doc.UndoCount))
    r = ok("delete and remove from drawings", run(facade, "CAD.DELETE", objects=["Drilled"], remove_from_drawings=True))
    check("one undo step", doc.UndoCount == count + 1, "%d -> %d" % (count, doc.UndoCount))
    check("the model object is gone", doc.getObject("Drilled") is None)
    check("the emptied view is gone, the sheet remains", doc.getObject("Front") is None and doc.getObject(sheet) is not None)
    check("the dimension went with its view (no orphan)", doc.getObject("Dim") is None)
    check("a warning names what was removed from the drawing",
          any("Front" in str(w) for w in r.warnings), str(r.warnings)[:200])
    doc.undo()
    check("undo restores the object, the view and the dimension",
          doc.getObject("Drilled") is not None and doc.getObject("Front") is not None and doc.getObject("Dim") is not None
          and len(doc.getObject("Front").Source) == 1)
    # two sources in one view: only the deleted one leaves the view; the dimension on it is flagged dangling
    doc2, facade2 = new_session()
    ok("plate A", run(facade2, "CAD.PRIMITIVE.CREATE", kind="box", name="A", length=MM(40), width=MM(40), height=MM(10)))
    ok("plate B", run(facade2, "CAD.PRIMITIVE.CREATE", kind="box", name="B", length=MM(20), width=MM(20), height=MM(10),
                      position=[MM(100), MM(0), MM(0)]))
    sheet2 = artifact(ok("sheet2", run(facade2, "DRAWING.NEW_SHEET", name="S2")), "drawing_sheet")["sheet"]
    ok("two-source view", run(facade2, "DRAWING.VIEW.BASE", sheet=sheet2, source=["A", "B"], direction="top", name="Top"))
    eb = find_edge(doc2.getObject("B"), "Line", length=20, direction=(1, 0, 0))
    ok("dimension on B", run(facade2, "DRAWING.DIMENSION", view="Top", edge="B." + eb, name="DimB"))
    ok("delete B from the drawing too", run(facade2, "CAD.DELETE", objects=["B"], remove_from_drawings=True))
    check("the view stays and draws only A", doc2.getObject("Top") is not None
          and [o.Name for o in doc2.getObject("Top").Source] == ["A"])
    dimb = doc2.getObject("DimB")
    run(facade2, "DRAWING.REFRESH", sheet=sheet2)
    check("the dimension of the deleted body is kept and flagged dangling (never re-attached)",
          dimb is not None and dimb.FcStatus == "dangling", "%s" % (dimb and dimb.FcStatus))


def case_observer_661():
    """BUG-661: a second copy of the observer module replaces the first."""
    import importlib.util

    from foamcad.drawing import observer as built

    built.install()
    first = built.active()
    path = HERE / "foamcad" / "drawing" / "observer.py"
    spec = importlib.util.spec_from_file_location("foamcad.drawing.observer_src_copy", path)
    copy = importlib.util.module_from_spec(spec)
    copy.__package__ = "foamcad.drawing"
    spec.loader.exec_module(copy)
    check("a second copy installs and becomes the active observer", copy.install() and copy.active() is not first
          and built.active() is copy.active())
    doc, facade = new_session()
    raw = raw_feature(doc, "Raw", Part.makeBox(30, 20, 10))
    drawing_with_front(facade, "Raw")
    edge = find_edge(raw, "Line", length=30, direction=(1, 0, 0), at=(15, 0, 0))
    ok("dimension", run(facade, "DRAWING.DIMENSION", view="Front", edge="Raw." + edge, name="D"))
    raw.Shape = Part.makeBox(50, 20, 10)
    doc.recompute()
    check("the replacing observer keeps dimensions honest after a recompute (no manual refresh)",
          doc.getObject("D").FcStatus == "ok" and close(float(doc.getObject("D").getRawValue()), 50.0),
          "%s %s" % (doc.getObject("D").FcStatus, doc.getObject("D").getRawValue()))
    copy.uninstall()
    built.install()


def case_dimension_kinds_593():
    """BUG-593 / DR-3: horizontal, vertical, angle and two-reference distance dimensions, tracked like the rest."""
    doc, facade = new_session()
    build_plate(facade)
    sheet = drawing_with_front(facade)
    ok("top view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Drilled", direction="top", name="Top"))
    drilled = doc.getObject("Drilled")
    e100 = find_edge(drilled, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    e20 = find_edge(drilled, "Line", length=20, direction=(0, 0, 1), at=(0, 0, 10))
    r = ok("horizontal on the 100 mm edge", run(facade, "DRAWING.DIMENSION", view="Front", edge="Drilled." + e100,
                                                kind="horizontal", name="H"))
    check("horizontal reads 100", close(artifact(r, "drawing_dimension").get("value_mm"), 100.0), str(artifact(r, "drawing_dimension")))
    r = ok("vertical on the 20 mm edge", run(facade, "DRAWING.DIMENSION", view="Front", edge="Drilled." + e20,
                                             kind="vertical", name="V"))
    check("vertical reads 20", close(artifact(r, "drawing_dimension").get("value_mm"), 20.0))
    v0, v1 = find_vertex(drilled, (0, 0, 0)), find_vertex(drilled, (100, 0, 0))
    r = ok("horizontal between two vertices", run(facade, "DRAWING.DIMENSION", view="Front", edge="Drilled." + v0,
                                                  edge2="Drilled." + v1, kind="horizontal", name="HV"))
    check("vertex pair reads 100", close(artifact(r, "drawing_dimension").get("value_mm"), 100.0))
    ya = find_edge(drilled, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 20))
    yb = find_edge(drilled, "Line", length=100, direction=(1, 0, 0), at=(50, 50, 20))
    r = ok("distance between two parallel edges (top view)", run(facade, "DRAWING.DIMENSION", view="Top", edge="Drilled." + ya,
                                                                  edge2="Drilled." + yb, kind="distance", name="Gap"))
    check("two-edge distance reads 50", close(artifact(r, "drawing_dimension").get("value_mm"), 50.0), str(artifact(r, "drawing_dimension")))
    r = ok("angle between two edges", run(facade, "DRAWING.DIMENSION", view="Front", edge="Drilled." + e100,
                                          edge2="Drilled." + e20, kind="angle", name="Ang"))
    check("angle reads 90", close(artifact(r, "drawing_dimension").get("value_mm"), 90.0), str(artifact(r, "drawing_dimension")))
    refused("angle of parallel edges is refused with advice", run(facade, "DRAWING.DIMENSION", view="Top", edge="Drilled." + ya,
                                                                  edge2="Drilled." + yb, kind="angle", name="Bad"), "parallel")
    refused("a distance needs the second reference", run(facade, "DRAWING.DIMENSION", view="Front", edge="Drilled." + e100,
                                                         kind="distance", name="Bad2"), "edge2")
    check("a refused dimension leaves nothing behind", doc.getObject("Bad") is None and doc.getObject("Bad2") is None)
    # tracked: the plate gets longer, every dimension follows; a vertex that disappears is flagged
    doc.getObject("Plate").Length = 140
    doc.recompute()
    run(facade, "DRAWING.REFRESH", sheet=sheet)
    for name, want in (("H", 140.0), ("HV", 140.0), ("Gap", 50.0), ("V", 20.0), ("Ang", 90.0)):
        dim = doc.getObject(name)
        check("%s follows the longer plate" % name, dim.FcStatus == "ok" and close(float(dim.getRawValue()), want, 1e-4),
              "%s %s %s" % (dim.FcStatus, dim.getRawValue(), dim.FcReason[:120]))
    doc2, facade2 = new_session()
    raw = raw_feature(doc2, "Raw", Part.makeBox(100, 50, 20))
    sheet2 = drawing_with_front(facade2, "Raw")
    a, b = find_vertex(raw, (0, 0, 0)), find_vertex(raw, (100, 0, 0))
    ok("tracked vertex pair", run(facade2, "DRAWING.DIMENSION", view="Front", edge="Raw." + a, edge2="Raw." + b,
                                  kind="horizontal", name="HV"))
    raw.Shape = Part.makeBox(100, 50, 20, FoamApp.Vector(10, 0, 0))  # both vertices are gone
    doc2.recompute()
    run(facade2, "DRAWING.REFRESH", sheet=sheet2)
    check("a vertex that no longer exists flags the dimension dangling (never re-attached)",
          doc2.getObject("HV").FcStatus == "dangling", doc2.getObject("HV").FcStatus)
    raw.Shape = Part.makeBox(100, 50, 20)
    doc2.recompute()
    run(facade2, "DRAWING.REFRESH", sheet=sheet2)
    check("and clears when the vertices are back", doc2.getObject("HV").FcStatus == "ok", doc2.getObject("HV").FcStatus)


def case_resolve_660():
    """BUG-660: a dimension under review is re-pointed at one candidate by DRAWING.DIMENSION.RESOLVE."""
    doc, facade = new_session()
    raw = raw_feature(doc, "Raw", Part.makeBox(100, 50, 20))
    sheet = drawing_with_front(facade, "Raw")
    e = find_edge(raw, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    ok("dimension", run(facade, "DRAWING.DIMENSION", view="Front", edge="Raw." + e, name="D"))
    dim = doc.getObject("D")
    refused("a dimension that is ok cannot be resolved", run(facade, "DRAWING.DIMENSION.RESOLVE", dimension="D", edge="Raw." + e), "not under review")
    raw.Shape = Part.makeBox(100, 50, 20).cut(Part.makeBox(20, 15, 30, FoamApp.Vector(40, -5, -5)))  # a slot splits the edge
    doc.recompute()
    check("split flags review", dim.FcStatus == "review", dim.FcStatus)
    candidates = json.loads(dim.FcCandidates)
    refused("an edge that is not a candidate is refused and the candidates are named",
            run(facade, "DRAWING.DIMENSION.RESOLVE", dimension="D", edge="Raw.Edge1"), candidates[0])
    count = doc.UndoCount
    r = ok("resolve to the first piece", run(facade, "DRAWING.DIMENSION.RESOLVE", dimension="D", edge="Raw." + candidates[0]))
    check("one undo step", doc.UndoCount == count + 1, "%d -> %d" % (count, doc.UndoCount))
    piece = raw.Shape.getElement(candidates[0]).Length
    check("the dimension is ok again and measures the picked piece", dim.FcStatus == "ok" and close(float(dim.getRawValue()), piece),
          "%s %s want %s" % (dim.FcStatus, dim.getRawValue(), piece))
    check("the artifact reports the value", close(artifact(r, "drawing_dimension_resolved").get("value_mm"), piece))
    run(facade, "DRAWING.REFRESH", sheet=sheet)
    check("a later refresh keeps the choice", dim.FcStatus == "ok" and dim.FcEdge == candidates[0], "%s %s" % (dim.FcStatus, dim.FcEdge))
    raw.Shape = Part.makeCylinder(5, 10)
    doc.recompute()
    refused("a dangling dimension cannot be resolved", run(facade, "DRAWING.DIMENSION.RESOLVE", dimension="D", edge="Raw.Edge1"), "dangling")


def view_box(view):
    """(width, height) mm on the sheet of a view's visible geometry, from the edges themselves."""
    box = None
    for edge in view.getVisibleEdges():
        b = edge.BoundBox
        box = [b.XMin, b.YMin, b.XMax, b.YMax] if box is None else [min(box[0], b.XMin), min(box[1], b.YMin),
                                                                     max(box[2], b.XMax), max(box[3], b.YMax)]
    return None if box is None else (box[2] - box[0], box[3] - box[1])


def two_hole_plate(doc, facade):
    ok("plate", run(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=MM(100), width=MM(50), height=MM(20)))
    ok("hole 1", run(facade, "CAD.HOLE", base="Plate", face="Face6", position=[MM(25), MM(25), MM(20)], diameter=MM(10),
                     end_condition="through_all", name="Drilled1"))
    # The cut renumbers the faces: pick the z = 20 top of Drilled1 (BUG-4216 refuses a centre off the picked face).
    top = next("Face%d" % i for i, f in enumerate(doc.getObject("Drilled1").Shape.Faces, start=1)
               if abs(f.BoundBox.ZMin - 20) < 1e-6 and abs(f.BoundBox.ZMax - 20) < 1e-6)
    return ok("hole 2", run(facade, "CAD.HOLE", base="Drilled1", face=top, position=[MM(75), MM(25), MM(20)],
                            diameter=MM(16), end_condition="through_all", name="Drilled2"))


def case_make_drawing():
    """DR-2: one-click drawing."""
    doc, facade = new_session()
    build_plate(facade)
    count = doc.UndoCount
    r = ok("make drawing", run(facade, "DRAWING.MAKE", source="Drilled", name="Mk"))
    made = artifact(r, "drawing_make")
    check("one undo step for the whole drawing", doc.UndoCount == count + 1, "%d -> %d" % (count, doc.UndoCount))
    check("sheet and four views", doc.getObject(made["sheet"]) is not None and len(made["views"]) == 4, str(made["views"]))
    page = doc.getObject(made["sheet"])
    check("the page holds the four views", len([v for v in page.Views if v.isDerivedFrom("TechDraw::DrawViewPart")]) == 4)
    dirs = sorted(tuple(round(c, 3) for c in doc.getObject(n).Direction) for n in made["views"])
    check("front top right and iso directions", len(set(dirs)) == 4, str(dirs))
    scales = {round(doc.getObject(n).Scale, 6) for n in made["views"][:3]}
    check("the three standard views share one standard scale", len(scales) == 1, str(scales))
    boxes = []
    for n in made["views"]:
        v = doc.getObject(n)
        w, h = view_box(v)
        boxes.append((v.X.Value - w / 2, v.Y.Value - h / 2, v.X.Value + w / 2, v.Y.Value + h / 2))
    sheet_w, sheet_h = 420.0, 297.0
    check("all views lie on the sheet", all(b[0] >= 0 and b[1] >= 0 and b[2] <= sheet_w and b[3] <= sheet_h for b in boxes), str(boxes))
    overlap = [(i, j) for i in range(4) for j in range(i + 1, 4)
               if boxes[i][0] < boxes[j][2] and boxes[j][0] < boxes[i][2] and boxes[i][1] < boxes[j][3] and boxes[j][1] < boxes[i][3]]
    check("no two views overlap", not overlap, str(overlap))
    doc.undo()
    check("undo removes the whole drawing", doc.getObject(made["sheet"]) is None and doc.getObject("Mk_Front") is None)
    refused("an empty source list is refused", run(facade, "DRAWING.MAKE", source=[]), "source")
    no_iso = artifact(ok("without iso", run(facade, "DRAWING.MAKE", source="Drilled", name="Mk2", iso=False)), "drawing_make")
    check("iso can be left out", len(no_iso["views"]) == 3)


def case_section_kinds():
    """DR-2: offset, half and aligned sections."""
    doc, facade = new_session()
    two_hole_plate(doc, facade)
    sheet = artifact(ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet")), "drawing_sheet")["sheet"]
    ok("top view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Drilled2", direction="top", name="Top"))
    plain = ok("planar section through hole 1 and 2", run(facade, "DRAWING.VIEW.SECTION", base="Top", axis="y", side="-",
                                                           offset=MM(25), name="Plain"))
    plain_edges = artifact(plain, "drawing_view")["edges"]
    refused("offset needs points", run(facade, "DRAWING.VIEW.SECTION", base="Top", kind="offset", name="Bad"), "points")
    r = ok("offset section: through hole 1 only, stepping past hole 2", run(
        facade, "DRAWING.VIEW.SECTION", base="Top", kind="offset", side="+", name="Offs",
        points=[[MM(-10), MM(25), MM(0)], [MM(50), MM(25), MM(0)], [MM(50), MM(10), MM(0)], [MM(110), MM(10), MM(0)]]))
    off = artifact(r, "drawing_view")
    view = doc.getObject("Offs")
    check("offset is a complex section on its own cutting line", view.TypeId == "TechDraw::DrawComplexSection"
          and doc.getObject(off["path"]) is not None and view.CuttingToolWireObject.Name == off["path"], str(off))
    check("the offset section drew geometry", off["edges"] > 0, str(off["edges"]))
    check("the offset section differs from the planar one (hole 2 is not cut)", off["edges"] != plain_edges,
          "planar %d offset %d" % (plain_edges, off["edges"]))
    w, h = view_box(view)
    check("the section is 100 wide and 20 high on the sheet", abs(w - 100 * view.Scale) < 1.0 and abs(h - 20 * view.Scale) < 1.0, "%s x %s scale %s" % (w, h, view.Scale))
    half = ok("half section", run(facade, "DRAWING.VIEW.SECTION", base="Top", kind="half", axis="y", side="-", offset=MM(25),
                                   half="right", name="Half"))
    hv = doc.getObject("Half")
    check("half section is a complex section with an L-shaped cutting line",
          hv.TypeId == "TechDraw::DrawComplexSection" and len(hv.CuttingToolWireObject.Shape.Vertexes) == 3, hv.TypeId)
    check("half section drew geometry", artifact(half, "drawing_view")["edges"] > 0)
    refused("a half section cannot look along the base view", run(facade, "DRAWING.VIEW.SECTION", base="Top", kind="half",
                                                                   axis="z", name="Bad2"), "plane of the base view")
    al = ok("aligned section", run(facade, "DRAWING.VIEW.SECTION", base="Top", kind="aligned", side="+", name="Aligned",
                                    points=[[MM(0), MM(25), MM(0)], [MM(50), MM(25), MM(0)], [MM(80), MM(40), MM(0)]]))
    check("aligned uses the aligned strategy", doc.getObject("Aligned").ProjectionStrategy == "Aligned")
    aligned = doc.getObject("Aligned")
    w, h = view_box(aligned)
    check("BUG-4832: headless, the aligned section is drawn, with no warning that it is not",
          not [w for w in al.warnings if "scale reduced" not in str(w)]
          and artifact(al, "drawing_view")["edges"] == len(aligned.getVisibleEdges()) > 0, str(al.warnings)[:200])
    check("its pieces are unfolded side by side at the plate's height", abs(h - 20 * aligned.Scale) < 1.0
          and w > 80 * aligned.Scale, "%s x %s scale %s" % (w, h, aligned.Scale))
    check("a failed section leaves no cutting line behind", doc.getObject("BadPath") is None and doc.getObject("Bad2Path") is None)


def case_broken_aux_crop():
    """DR-2: broken, auxiliary and crop views."""
    doc, facade = new_session()
    ok("bar", run(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Bar", length=MM(500), width=MM(50), height=MM(20)))
    sheet = artifact(ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet")), "drawing_sheet")["sheet"]
    ok("front view at 1:2", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Bar", direction="front", name="Front", scale=0.5))
    plain_w, _h = view_box(doc.getObject("Front"))
    r = ok("broken view", run(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(150), end=MM(350), gap=MM(10), name="Brk"))
    bw, bh = view_box(doc.getObject("Brk"))
    expected = (500 - 200 + 10) * 0.5
    check("the broken view is (length - removed + gap) x scale wide", abs(bw - expected) < 1.0 and abs(plain_w - 250.0) < 1.0,
          "broken %s plain %s expected %s" % (bw, plain_w, expected))
    check("it keeps the height", abs(bh - 20 * 0.5) < 0.5, str(bh))
    refused("a break outside the part is refused", run(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(400), end=MM(600)), "inside the part")
    # auxiliary: a plate turned 30 degrees about z; look square onto its long edge in the top view
    turned = raw_feature(doc, "Turned", Part.makeBox(100, 50, 20))
    turned.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 30))
    doc.recompute()
    ok("top view of the turned plate", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Turned", direction="top", name="TTop", scale=1.0, x=MM(110), y=MM(200)))
    edge = None
    for index, e in enumerate(turned.Shape.Edges, start=1):
        v = e.valueAt(e.LastParameter) - e.valueAt(e.FirstParameter)
        if abs(e.Length - 100) < 1e-6 and abs(v.z) < 1e-9:
            edge = "Edge%d" % index
            break
    a = ok("auxiliary view square onto the 100 mm edge", run(facade, "DRAWING.VIEW.AUXILIARY", base="TTop", edge="Turned." + edge, name="Aux"))
    aw, ah = view_box(doc.getObject("Aux"))
    check("the auxiliary view shows the edge at full length (100) and the 20 mm height", abs(aw - 100.0) < 0.5 and abs(ah - 20.0) < 0.5, "%s x %s" % (aw, ah))
    curved = raw_feature(doc, "Round", Part.makeCylinder(10, 20))
    ok("view of a cylinder", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Round", direction="top", name="RTop", scale=1.0, x=MM(300), y=MM(100)))
    refused("a curved edge is refused", run(facade, "DRAWING.VIEW.AUXILIARY", base="RTop", edge="Round.Edge1", name="Aux2"), "straight")
    c = ok("crop", run(facade, "DRAWING.VIEW.CROP", views=["Front"], width=MM(80), height=MM(30), name="Win"))
    clip = doc.getObject("Win")
    check("the clip holds the view and has the window size", [v.Name for v in clip.Views] == ["Front"]
          and abs(clip.Width.Value - 80) < 1e-9 and abs(clip.Height.Value - 30) < 1e-9)
    refused("a view already cropped cannot be cropped again", run(facade, "DRAWING.VIEW.CROP", views=["Front"], width=MM(10), height=MM(10)), "already cropped")


def case_sheets():
    """DR-2: multi-sheet management."""
    doc, facade = new_session()
    build_plate(facade)
    s1 = artifact(ok("sheet 1", run(facade, "DRAWING.NEW_SHEET", name="One")), "drawing_sheet")["sheet"]
    # BUG-2990: the default template has a title block now; sheet 2 is the blank one the refusal below needs
    s2 = artifact(ok("sheet 2", run(facade, "DRAWING.NEW_SHEET", name="Two", template="A3_Landscape")),
                  "drawing_sheet")["sheet"]
    ok("front on sheet 1", run(facade, "DRAWING.VIEW.BASE", sheet=s1, source="Drilled", direction="front", name="Front"))
    ok("section", run(facade, "DRAWING.VIEW.SECTION", base="Front", axis="x", name="Sec"))
    edge = find_edge(doc.getObject("Drilled"), "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    ok("a dimension", run(facade, "DRAWING.DIMENSION", view="Front", edge="Drilled." + edge, name="Dim"))
    ok("top on sheet 2", run(facade, "DRAWING.VIEW.BASE", sheet=s2, source="Drilled", direction="top", name="Top2"))
    ok("rename", run(facade, "DRAWING.SHEET.RENAME", sheet=s1, label="Plate - General"))
    check("the label changed and the name stayed", doc.getObject(s1).Label == "Plate - General" and doc.getObject(s1).Name == s1)
    refused("a duplicate label is refused", run(facade, "DRAWING.SHEET.RENAME", sheet=s2, label="Plate - General"), "already labelled")
    # PLAN-021 A5-30: typed title-block fields
    refused("a blank template has no title-block fields", run(facade, "DRAWING.TITLEBLOCK.SET", sheet=s2,
                                                              fields={"drawn_by": "KJ"}), "no editable")
    s3 = artifact(ok("sheet with a title block", run(facade, "DRAWING.NEW_SHEET", name="Three",
                                                      template="A3_Landscape_titleblock")), "drawing_sheet")["sheet"]
    texts = dict(doc.getObject(s3).Template.EditableTexts)
    typed = next((f for f in sorted(texts) if f not in ("drawing_number", "revision_index", "title", "part_material")),
                 None)
    check("the title-block template has a typed field (%s)" % sorted(texts), typed is not None)
    count = doc.UndoCount
    ok("type a title-block field", run(facade, "DRAWING.TITLEBLOCK.SET", sheet=s3, fields={typed: "KJ 2026"}))
    check("the field holds the typed text and it is one undo step",
          doc.getObject(s3).Template.EditableTexts.get(typed) == "KJ 2026" and doc.UndoCount == count + 1)
    refused("an unknown field is refused", run(facade, "DRAWING.TITLEBLOCK.SET", sheet=s3, fields={"nope": "x"}),
            "has no field")
    refused("a model object is not a drawing object", run(facade, "DRAWING.DELETE", objects=["Drilled"]), "CAD.DELETE")
    count = doc.UndoCount
    ok("delete the base view", run(facade, "DRAWING.DELETE", objects=["Front"]))
    check("one undo step", doc.UndoCount == count + 1)
    check("the view, its section and its dimension are gone, sheet 1 stays",
          all(doc.getObject(n) is None for n in ("Front", "Sec", "Dim")) and doc.getObject(s1) is not None)
    check("the model is untouched", doc.getObject("Drilled") is not None)
    doc.undo()
    check("undo restores them", all(doc.getObject(n) is not None for n in ("Front", "Sec", "Dim")))
    ok("delete sheet 1", run(facade, "DRAWING.DELETE", objects=[s1]))
    check("the sheet, its views and its template are gone; sheet 2 stays",
          all(doc.getObject(n) is None for n in (s1, "Front", "Sec", "Dim", s1 + "Template")) and doc.getObject(s2) is not None
          and doc.getObject("Top2") is not None)


def hole_rim(obj, z):
    """Name of the full circle of radius 5 whose centre height is z (the rim of the fixture's hole)."""
    for index, edge in enumerate(obj.Shape.Edges, start=1):
        if type(edge.Curve).__name__ == "Circle" and abs(edge.Curve.Radius - 5.0) < 1e-6 and abs(edge.Curve.Center.z - z) < 1e-6:
            return "Edge%d" % index
    return None


def stepped(doc, name="Step"):
    """A raw 100 x 50 stepped block: 10 high everywhere, 20 high over x 0..40 (vertices at x 0, 40, 100)."""
    return raw_feature(doc, name, Part.makeBox(100, 50, 10).fuse(Part.makeBox(40, 50, 20)).removeSplitter())


def case_callouts():
    """DR-3: hole, thread and chamfer callouts with a leader; they follow the model edge and flag it when it goes."""
    doc, facade = new_session()
    build_plate(facade)
    sheet = drawing_with_front(facade)
    ok("top view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Drilled", direction="top", name="Top"))
    drilled = doc.getObject("Drilled")
    rim = "Drilled." + hole_rim(drilled, 20.0)
    r = ok("through-hole callout", run(facade, "DRAWING.DIMENSION.CALLOUT", view="Top", edge=rim, kind="hole", through=True,
                                       name="C1"))
    p = artifact(r, "drawing_callout")
    check("hole text reads the circle's own diameter and THRU", p.get("text") == "Ø10 THRU", str(p))
    check("a leader and a rich annotation exist", doc.getObject(p["leader"]) is not None
          and doc.getObject(p["callout"]).TypeId == "TechDraw::DrawRichAnno")
    check("the leader tip is on the rim, not at the label", p["tip_mm"] != p["label_mm"], str(p))
    check("count and depth text", artifact(ok("counted", run(facade, "DRAWING.DIMENSION.CALLOUT", view="Top", edge=rim,
                                                             kind="hole", count=4, depth=MM(15), name="C2")),
                                           "drawing_callout").get("text") == "4X Ø10 x 15 DEEP")
    check("thread text", artifact(ok("thread", run(facade, "DRAWING.DIMENSION.CALLOUT", view="Top", edge=rim, kind="thread",
                                                   size=MM(10), pitch=MM(1.5), name="C3")),
                                  "drawing_callout").get("text") == "M10x1.5")
    refused("a hole callout on a straight edge is refused with advice",
            run(facade, "DRAWING.DIMENSION.CALLOUT", view="Top", edge="Drilled." + find_edge(drilled, "Line", length=100),
                kind="hole", name="Bad"), "circle")
    check("a refused callout leaves nothing behind", doc.getObject("Bad") is None and doc.getObject("BadLeader") is None)
    # chamfer: a 2 mm equal-leg chamfer on a raw block, seen from the front
    block = Part.makeBox(100, 50, 20)
    edge = [e for e in block.Edges if abs(e.Length - 100) < 1e-6 and abs(e.CenterOfMass.y) < 1e-6 and abs(e.CenterOfMass.z - 20) < 1e-6][0]
    raw = raw_feature(doc, "Chamf", block.makeChamfer(2.0, [edge]))
    ok("front view of the chamfered block", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Chamf", direction="right",
                                               name="FrontC"))
    slant = find_edge(raw, "Line", length=2 * 2 ** 0.5)
    check("fixture has the slanted chamfer edge", slant is not None)
    p = artifact(ok("chamfer callout", run(facade, "DRAWING.DIMENSION.CALLOUT", view="FrontC", edge="Chamf." + slant,
                                           kind="chamfer", name="CC")), "drawing_callout")
    check("equal legs read C2", p.get("text") == "C2", str(p))
    refused("a chamfer callout on a circle is refused", run(facade, "DRAWING.DIMENSION.CALLOUT", view="Top", edge=rim,
                                                           kind="chamfer", name="Bad3"), "straight")
    # follows / flags
    doc.getObject("Plate").Length = 140
    doc.recompute()
    run(facade, "DRAWING.REFRESH", sheet=sheet)
    check("the callout stays ok after the model changes", doc.getObject("C1").FcStatus == "ok", doc.getObject("C1").FcStatus)
    raw.Shape = Part.makeBox(100, 50, 20)  # the chamfer is gone
    doc.recompute()
    run(facade, "DRAWING.REFRESH", sheet=sheet)
    cc = doc.getObject("CC")
    check("a callout whose edge vanished is flagged dangling, never re-attached", cc.FcStatus == "dangling", cc.FcStatus)
    check("and its text says so", "DANGLING" in cc.AnnoText, cc.AnnoText)
    ok("delete the callout and its leader", run(facade, "DRAWING.DELETE", objects=["CC", "CCLeader"]))
    check("both are gone", doc.getObject("CC") is None and doc.getObject("CCLeader") is None)


def case_series_auto_import():
    """DR-3: baseline / chain / ordinate series, automatic dimensioning, sketch-dimension import."""
    doc, facade = new_session()
    step = stepped(doc)
    sheet = artifact(ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")), "drawing_sheet")["sheet"]
    ok("front view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Step", direction="front", name="Front"))
    a, b, c = (find_vertex(step, p) for p in ((0, 0, 0), (40, 0, 20), (100, 0, 0)))
    pts = ["Step." + n for n in (a, b, c)]
    r = ok("chain", run(facade, "DRAWING.DIMENSION.SERIES", view="Front", mode="chain", axis="horizontal", points=pts, name="Ch"))
    check("chain reads the gaps 40 and 60", sorted(round(v, 6) for v in artifact(r, "drawing_series")["values_mm"]) == [40.0, 60.0],
          str(artifact(r, "drawing_series")))
    r = ok("baseline", run(facade, "DRAWING.DIMENSION.SERIES", view="Front", mode="baseline", axis="horizontal", points=pts,
                           name="Bl"))
    check("baseline reads 40 and 100 from the first vertex", sorted(round(v, 6) for v in artifact(r, "drawing_series")["values_mm"])
          == [40.0, 100.0], str(artifact(r, "drawing_series")))
    ys = [doc.getObject(n).Y.Value if hasattr(doc.getObject(n).Y, "Value") else float(doc.getObject(n).Y)
          for n in artifact(r, "drawing_series")["dimensions"]]
    check("baseline rows are stacked, not on top of each other", len(set(round(y, 3) for y in ys)) == 2, str(ys))
    r = ok("ordinate", run(facade, "DRAWING.DIMENSION.SERIES", view="Front", mode="ordinate", axis="horizontal", points=pts,
                           name="Or"))
    check("ordinate reads 40 and 100", sorted(round(v, 6) for v in artifact(r, "drawing_series")["values_mm"]) == [40.0, 100.0])
    refused("a series needs two vertices", run(facade, "DRAWING.DIMENSION.SERIES", view="Front", mode="chain", axis="horizontal",
                                               points=pts[:1], name="Bad"), "points")
    step.Shape = Part.makeBox(120, 50, 10).fuse(Part.makeBox(40, 50, 20)).removeSplitter()
    doc.recompute()
    run(facade, "DRAWING.REFRESH", sheet=sheet)
    check("series dimensions follow the model (the 100 baseline is now 120)",
          close(float(doc.getObject("Bl2").getRawValue()), 120.0, 1e-4) or close(float(doc.getObject("Bl1").getRawValue()), 120.0, 1e-4))
    # automatic
    doc2, facade2 = new_session()
    build_plate(facade2)
    sheet2 = drawing_with_front(facade2)
    ok("top view", run(facade2, "DRAWING.VIEW.BASE", sheet=sheet2, source="Drilled", direction="top", name="Top"))
    p = artifact(ok("auto dimension", run(facade2, "DRAWING.DIMENSION.AUTO", view="Top", name="Au")), "drawing_auto_dimension")
    values = sorted(round(v, 6) for v in p["values_mm"])
    check("overall 50 x 100 and the 10 mm hole", values == [10.0, 50.0, 100.0], str(p))
    check("kinds are horizontal, vertical and diameter", sorted(p["kinds"]) == ["diameter", "horizontal", "vertical"], str(p["kinds"]))
    r = run(facade2, "DRAWING.DIMENSION.AUTO", view="Top", name="Au2")
    check("a second run adds nothing", r.succeeded and artifact(r, "drawing_auto_dimension")["created"] == [],
          str(artifact(r, "drawing_auto_dimension")))
    # import of driving sketch dimensions
    import Sketcher  # noqa: PLC0415
    doc3, facade3 = new_session()
    sk = doc3.addObject("Sketcher::SketchObject", "Sk")
    pts4 = [FoamApp.Vector(0, 0, 0), FoamApp.Vector(60, 0, 0), FoamApp.Vector(60, 30, 0), FoamApp.Vector(0, 30, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts4[i], pts4[(i + 1) % 4]), False)
    for i in range(4):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 2))
    sk.addConstraint(Sketcher.Constraint("Vertical", 1))
    sk.addConstraint(Sketcher.Constraint("Vertical", 3))
    sk.addConstraint(Sketcher.Constraint("Distance", 0, 60.0))
    sk.renameConstraint(sk.ConstraintCount - 1, "Width")
    sk.addConstraint(Sketcher.Constraint("Distance", 1, 30.0))
    sk.renameConstraint(sk.ConstraintCount - 1, "Depth")
    sk.addGeometry(Part.Circle(FoamApp.Vector(30, 15, 0), FoamApp.Vector(0, 0, 1), 4.0), False)
    sk.addConstraint(Sketcher.Constraint("Diameter", 4, 8.0))
    sk.renameConstraint(sk.ConstraintCount - 1, "Bore")
    doc3.recompute()
    ext = doc3.addObject("Part::Extrusion", "Block")
    ext.Base = sk
    ext.DirMode = "Normal"
    ext.LengthFwd = 10
    ext.Solid = True
    doc3.recompute()
    sheet3 = artifact(ok("sheet", run(facade3, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")), "drawing_sheet")["sheet"]
    ok("top view", run(facade3, "DRAWING.VIEW.BASE", sheet=sheet3, source="Block", direction="top", name="Top"))
    p = artifact(ok("import sketch dimensions", run(facade3, "DRAWING.DIMENSION.IMPORT", view="Top", name="Im")), "drawing_import")
    got = sorted(round(doc3.getObject(n).getRawValue(), 6) for n in p["created"])
    check("width 60, depth 30 and bore 8 were imported", got == [8.0, 30.0, 60.0], "%s %s" % (got, p))
    check("a driving sketch dimension is tracked like any other dimension",
          all(doc3.getObject(n).FcStatus == "ok" for n in p["created"]))
    raw4 = raw_feature(new_session()[0], "NoSketch", Part.makeBox(5, 5, 5))
    doc4, facade4 = new_session()
    raw_feature(doc4, "NoSketch", Part.makeBox(5, 5, 5))
    sh4 = artifact(ok("sheet", run(facade4, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")), "drawing_sheet")["sheet"]
    ok("view", run(facade4, "DRAWING.VIEW.BASE", sheet=sh4, source="NoSketch", direction="front", name="V"))
    refused("import without a sketch is refused with advice", run(facade4, "DRAWING.DIMENSION.IMPORT", view="V"), "sketch")


def case_annotations():
    """DR-4: every annotation kind, centre marks that follow the model, hatch add / edit / remove."""
    doc, facade = new_session()
    build_plate(facade)
    sheet = drawing_with_front(facade)
    ok("top view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Drilled", direction="top", name="Top"))
    drilled = doc.getObject("Drilled")
    rim = "Drilled." + hole_rim(drilled, 20.0)
    line = "Drilled." + find_edge(drilled, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 20))
    p = artifact(ok("note", run(facade, "DRAWING.ANNOTATE", kind="note", view="Top", text="BREAK ALL EDGES 0.5", x=MM(60), y=MM(40),
                                name="N1")), "drawing_annotation")
    check("note is a rich annotation carrying the text", doc.getObject("N1").TypeId == "TechDraw::DrawRichAnno"
          and "BREAK ALL EDGES 0.5" in doc.getObject("N1").AnnoText, str(p))
    ok("note with a leader to an edge", run(facade, "DRAWING.ANNOTATE", kind="note", view="Top", text="DEBURR", edge=line,
                                            name="N2"))
    ok("surface finish", run(facade, "DRAWING.ANNOTATE", kind="surface_finish", view="Top", text="Ra 1.6", process="machined",
                             x=MM(70), y=MM(40), name="SF"))
    check("surface finish is a symbol view", doc.getObject("SF").TypeId == "TechDraw::DrawViewSymbol")
    ok("weld symbol", run(facade, "DRAWING.ANNOTATE", kind="weld", view="Top", edge=line, weld_type="fillet", size="6",
                          side="arrow", all_around=True, name="W1"))
    check("weld symbol object exists", doc.getObject("W1") is not None and doc.getObject("W1").TypeId == "TechDraw::DrawWeldSymbol")
    # BUG-4702: the symbol is on the sheet, its picture is on the tile TechDraw draws, the leader has a knee
    weld_sym, weld_leader = doc.getObject("W1"), doc.getObject("W1Leader")
    check("weld symbol is one of the sheet's views", weld_sym in doc.getObject(sheet).Views)
    tiles = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawTileWeld" and o.TileParent == weld_sym]
    arrow = [t for t in tiles if t.TileRow == 0]
    check("weld symbol has TechDraw's two tiles and no third", len(tiles) == 2 and len(arrow) == 1,
          str([(t.Name, t.TileRow) for t in tiles]))
    check("arrow-side tile carries the fillet symbol and the size",
          bool(arrow) and arrow[0].SymbolFile.replace("\\", "/").endswith("AWS/filletUp.svg") and arrow[0].LeftText == "6",
          str([(t.SymbolFile, t.LeftText) for t in arrow]))
    way = [(round(v.x, 6), round(v.y, 6)) for v in weld_leader.WayPoints]
    check("weld leader rises from the edge to a knee, then runs level", len(way) == 3 and way[0] == (0.0, 0.0)
          and way[1][1] != 0.0 and way[2][1] == way[1][1] and abs(way[2][0]) > abs(way[1][0]), str(way))
    ok("weld on the other side", run(facade, "DRAWING.ANNOTATE", kind="weld", view="Top", edge=line, weld_type="v_groove",
                                     side="other", name="W2"))
    other = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawTileWeld" and o.TileParent == doc.getObject("W2")
             and o.TileRow == -1]
    ok("weld on an edge picked on the sheet, the panel's view being another one",
       run(facade, "DRAWING.ANNOTATE", kind="weld", view="Front", edge="Top.Edge0", weld_type="fillet", name="W3"))
    check("the weld belongs to the view its edge was picked on", doc.getObject("W3Leader") is not None
          and doc.getObject("W3Leader").LeaderParent.Name == "Top" and doc.getObject("W3").FcView == "Top")
    check("other-side tile carries the V symbol", len(other) == 1
          and other[0].SymbolFile.replace("\\", "/").endswith("AWS/VDown.svg"), str([t.SymbolFile for t in other]))
    # BUG-4702 follow-up: a placed weld symbol is edited where it stands (the panel's double-click route)
    from foamcad.drawing.notes import weld_values  # noqa: PLC0415

    check("a placed weld symbol reads back as the panel's values",
          weld_values(weld_sym) == {"weld_type": "fillet", "side": "arrow", "size": "6", "text": "",
                                    "all_around": True, "field": False}, str(weld_values(weld_sym)))
    count, objects = doc.UndoCount, len(doc.Objects)
    ok("weld symbol edited where it stands",
       run(facade, "DRAWING.ANNOTATE", kind="weld", edit="W1", weld_type="v_groove", side="other", size="8",
           text="GTAW", all_around=False, field=True))
    check("the weld edit is one undo step and makes no object", doc.UndoCount == count + 1
          and len(doc.Objects) == objects, "undo %d -> %d, objects %d -> %d"
          % (count, doc.UndoCount, objects, len(doc.Objects)))
    check("the edited weld shows the new values",
          weld_values(weld_sym) == {"weld_type": "v_groove", "side": "other", "size": "8", "text": "GTAW",
                                    "all_around": False, "field": True}, str(weld_values(weld_sym)))
    shown = {int(t.TileRow): (t.SymbolFile.replace("\\", "/").rpartition("/")[2], t.LeftText) for t in tiles}
    check("the picture moved to the other-side tile; the arrow-side tile is blank",
          shown == {-1: ("VDown.svg", "8"), 0: ("blankTile.svg", "")}, str(shown))
    check("the weld leader stays as placed",
          [(round(v.x, 6), round(v.y, 6)) for v in weld_leader.WayPoints] == way)
    ok("a weld edit of one value keeps the rest", run(facade, "DRAWING.ANNOTATE", kind="weld", edit="W1", size="10"))
    check("only the size changed", weld_values(weld_sym) == {"weld_type": "v_groove", "side": "other", "size": "10",
                                                             "text": "GTAW", "all_around": False, "field": True},
          str(weld_values(weld_sym)))
    refused("edit takes a weld symbol", run(facade, "DRAWING.ANNOTATE", kind="weld", edit="N1"), "weld symbol")
    refused("edit is for a weld", run(facade, "DRAWING.ANNOTATE", kind="note", edit="W1", text="x"), "weld")
    ok("GD&T frame", run(facade, "DRAWING.ANNOTATE", kind="gdt_frame", view="Top", characteristic="flatness", tolerance="0.05",
                         datums=["A"], x=MM(80), y=MM(40), name="G1"))
    ok("datum", run(facade, "DRAWING.ANNOTATE", kind="datum", view="Top", letter="A", edge=line, name="D1"))
    refused("a frame needs a characteristic", run(facade, "DRAWING.ANNOTATE", kind="gdt_frame", view="Top", tolerance="0.05",
                                                  name="Bad"), "characteristic")
    refused("a weld needs an edge", run(facade, "DRAWING.ANNOTATE", kind="weld", view="Top", name="Bad2"), "edge")
    refused("a note needs text", run(facade, "DRAWING.ANNOTATE", kind="note", view="Top", name="Bad3"), "text")
    check("refused annotations leave nothing behind", all(doc.getObject(n) is None for n in ("Bad", "Bad2", "Bad3")))
    # centre marks follow the model
    top = doc.getObject("Top")
    before = len(top.CosmeticEdges)
    p = artifact(ok("centre mark", run(facade, "DRAWING.ANNOTATE", kind="centre_mark", view="Top", edge=rim)), "drawing_annotation")
    check("a centre mark adds cosmetic lines to the view", len(top.CosmeticEdges) == before + p["items"] and p["items"] >= 2,
          "%s -> %s %s" % (before, len(top.CosmeticEdges), p))
    ok("cosmetic thread", run(facade, "DRAWING.ANNOTATE", kind="cosmetic_thread", view="Top", edge=rim))
    ok("centre line between two parallel edges", run(facade, "DRAWING.ANNOTATE", kind="centre_line", view="Top", edge=line,
                                                     edge2="Drilled." + find_edge(drilled, "Line", length=100, direction=(1, 0, 0), at=(50, 50, 20))))
    run(facade, "DRAWING.REFRESH", sheet=sheet)
    marks = json.loads(top.FcMarks)
    check("marks are tracked and ok", len(marks) == 3 and all(m["status"] == "ok" for m in marks), str([m["status"] for m in marks]))
    doc.getObject("Plate").Length = 140
    doc.recompute()
    run(facade, "DRAWING.REFRESH", sheet=sheet)
    marks = json.loads(top.FcMarks)
    check("marks survive a model change", all(m["status"] == "ok" for m in marks), str([(m["status"], m["reason"]) for m in marks]))
    # BUG-892: one mark deleted on the sheet (TechDraw's own cosmetic delete) stays deleted; the others stay
    gone = marks[0]
    for tag in gone["tags"]:
        top.removeCosmeticEdge(tag)
    r = run(facade, "DRAWING.REFRESH", sheet=sheet)
    left = json.loads(top.FcMarks)
    tags = {c.Tag for c in top.CosmeticEdges}
    check("a mark whose edges were deleted is forgotten, the other two stay ok",
          [m["id"] for m in left] == [m["id"] for m in marks[1:]] and all(m["status"] == "ok" for m in left),
          str([(m["id"], m["status"]) for m in left]))
    check("the deleted mark is not redrawn", not (set(gone["tags"]) & tags) and len(tags) == sum(len(m["tags"]) for m in left)
          + before, "%d edges" % len(tags))
    # revision table
    ok("revision row 1", run(facade, "DRAWING.ANNOTATE", kind="revision", sheet=sheet, rev="A", text="First issue", by="KJ",
                             date="2026-10-20", name="Rev"))
    ok("revision row 2", run(facade, "DRAWING.ANNOTATE", kind="revision", sheet=sheet, rev="B", text="Hole moved", by="KJ",
                             date="2026-10-21", name="Rev"))
    table = [o for o in doc.Objects if o.isDerivedFrom("Spreadsheet::Sheet")]
    check("one revision sheet holds both rows", len(table) == 1 and table[0].getContents("A2") != "" and table[0].getContents("A3") != "",
          str([(t.Name, t.getContents("A2"), t.getContents("A3")) for t in table]))
    # hatch
    r = ok("hatch the top view's face", run(facade, "DRAWING.HATCH", action="add", view="Top", face="Face0", pattern="crosshatch",
                                            scale=2.0, name="Ht"))
    h = artifact(r, "drawing_hatch")
    check("hatch uses the stock pattern", h["pattern_name"] == "Diamond2" and close(h["scale"], 2.0), str(h))
    r = ok("edit the hatch", run(facade, "DRAWING.HATCH", action="edit", hatch="Ht", pattern="diagonal", rotation=Quantity(30.0, "deg")))
    h = artifact(r, "drawing_hatch")
    check("edited pattern and rotation", h["pattern_name"] == "Diagonal4" and close(h["rotation"], 30.0), str(h))
    ok("remove the hatch", run(facade, "DRAWING.HATCH", action="remove", hatch="Ht"))
    check("hatch removed", doc.getObject("Ht") is None)
    refused("edit needs a hatch", run(facade, "DRAWING.HATCH", action="edit"), "hatch")
    # BUG-4704: a hatch on a face the view does not have is refused, not reported done
    refused("a hatch needs a face of the view", run(facade, "DRAWING.HATCH", action="add", view="Top", face="Face7",
                                                    name="HtBad"), "Face7")
    check("the refused hatch leaves nothing behind", doc.getObject("HtBad") is None)


def case_export_ext():
    """DR-5 / BUG-592: SVG export, print to scale, DWG refusal and hand-off, and a fallback PDF that is not simplified."""
    doc, facade = new_session()
    build_plate(facade)
    sheet = artifact(ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape_titleblock")), "drawing_sheet")["sheet"]
    ok("front view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Drilled", direction="front", name="Front"))
    ok("top view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Drilled", direction="top", name="Top"))
    ok("note", run(facade, "DRAWING.ANNOTATE", kind="note", view="Top", text="HELLO NOTE", x=MM(60), y=MM(40), name="N"))
    svg = str(WORK / "sheet.svg")
    r = ok("export SVG", run(facade, "DRAWING.EXPORT.SVG", sheet=sheet, path=svg))
    p = artifact(r, "drawing_svg")
    check("SVG is a 420 x 297 mm document with geometry and text", close(p["width_mm"], 420.0, 1e-3) and close(p["height_mm"], 297.0, 1e-3)
          and p["polylines"] > 40 and p["texts"] > 5, str(p))
    text = open(svg, encoding="utf-8").read()
    check("the SVG carries the title block artwork and the note", "HELLO NOTE" in text and "<svg" in text, text[:200])
    refused("SVG export refuses a wrong extension", run(facade, "DRAWING.EXPORT.SVG", sheet=sheet, path=str(WORK / "s.png")), ".svg")
    refused("SVG export will not overwrite silently", run(facade, "DRAWING.EXPORT.SVG", sheet=sheet, path=svg), "overwrite")
    ok("SVG export may overwrite when told", run(facade, "DRAWING.EXPORT.SVG", sheet=sheet, path=svg, overwrite=True))
    # print
    pdf = str(WORK / "print.pdf")
    r = ok("print to A4 at fit", run(facade, "DRAWING.PRINT", sheet=sheet, path=pdf, paper="A4", scale="fit"))
    p = artifact(r, "drawing_print")
    check("media box is A4 landscape", close(p["media_mm"][0], 297.0, 0.1) and close(p["media_mm"][1], 210.0, 0.1), str(p))
    check("fit scale shrinks the A3 sheet to A4 width or less", 0.5 < p["print_scale"] <= 297.0 / 420.0 + 1e-6, str(p))
    r = ok("print 1:1 on the sheet's own paper", run(facade, "DRAWING.PRINT", sheet=sheet, path=str(WORK / "p11.pdf")))
    p = artifact(r, "drawing_print")
    check("1:1 keeps the sheet's size and the view scales", close(p["print_scale"], 1.0) and close(p["media_mm"][0], 420.0, 0.1), str(p))
    refused("1:1 on A4 does not fit and says so", run(facade, "DRAWING.PRINT", sheet=sheet, path=str(WORK / "p2.pdf"), paper="A4",
                                                       scale="1:1"), "fit")
    # fallback PDF now has artwork (BUG-592)
    pdf_path = str(WORK / "fallback.pdf")
    r = ok("fallback PDF", run(facade, "DRAWING.EXPORT.PDF", sheet=sheet, path=pdf_path))
    raw = open(pdf_path, "rb").read()
    check("the fallback PDF carries the template's strokes (more than a bare outline) and its text",
          raw.count(b" l\n") > 100 and raw.count(b" Tj") > 20, "%d line ops, %d texts" % (raw.count(b" l\n"), raw.count(b" Tj")))
    check("and the note", b"HELLO NOTE" in raw)
    # DWG
    dwg = str(WORK / "sheet.dwg")
    saved = os.environ.pop("FOAMCAD_DWG_CONVERTER", None)
    try:
        r = refused("DWG without a converter is refused with advice", run(facade, "DRAWING.EXPORT.DWG", sheet=sheet, path=dwg,
                                                                          converter=str(WORK / "nope.exe")), "converter")
        fake = WORK / "ODAFileConverter.exe"
        fake.write_text("x")
        r = ok("DWG with a converter present writes the DXF and the command", run(facade, "DRAWING.EXPORT.DWG", sheet=sheet, path=dwg,
                                                                                converter=str(fake), overwrite=True))
        p = artifact(r, "drawing_dwg")
        check("the DXF exists, the DWG is honestly not claimed", os.path.exists(p["dxf_path"]) and p["converted"] is False
              and not os.path.exists(dwg), str(p))
        check("the hand-off command names the converter", str(fake) in " ".join(p["command"]), str(p["command"]))
    finally:
        if saved is not None:
            os.environ["FOAMCAD_DWG_CONVERTER"] = saved


def case_fallback_hatch():
    """BUG-592: a section view's cut face is hatched in the fallback PDF."""
    doc, facade = new_session()
    build_plate(facade)
    sheet = artifact(ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")), "drawing_sheet")["sheet"]
    ok("front view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Drilled", direction="front", name="Front"))
    ok("top view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Drilled", direction="top", name="Top"))
    bare = str(WORK / "bare.pdf")
    ok("pdf without a section", run(facade, "DRAWING.EXPORT.PDF", sheet=sheet, path=bare))
    n_bare = open(bare, "rb").read().count(b" l\n")
    ok("section", run(facade, "DRAWING.VIEW.SECTION", base="Top", axis="y", side="-", offset=MM(25), name="Sec"))
    hatched = str(WORK / "hatch.pdf")
    ok("pdf", run(facade, "DRAWING.EXPORT.PDF", sheet=sheet, path=hatched))
    n_with = open(hatched, "rb").read().count(b" l\n")
    check("the hatched section adds many stroke segments over the bare outlines", n_with > 60, str(n_with))
def case_fallback_hatch_faces_892():
    """BUG-892: the fallback PDF hatches the named face, not only Face0: Face1 of the drilled plate's top view is the
    hole, so its hatch is a few short strokes, far fewer than the outline's."""
    doc, facade = new_session()
    build_plate(facade)
    sheet = artifact(ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape")), "drawing_sheet")["sheet"]
    ok("top view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Drilled", direction="top", name="Top"))

    def strokes(tag):
        path = str(WORK / ("faces_%s.pdf" % tag))
        ok("pdf %s" % tag, run(facade, "DRAWING.EXPORT.PDF", sheet=sheet, path=path))
        return open(path, "rb").read().count(b" l\n")

    bare = strokes("bare")
    ok("hatch Face1", run(facade, "DRAWING.HATCH", action="add", view="Top", face="Face1", pattern="crosshatch",
                          scale=0.5, name="Hole"))
    hole = strokes("face1") - bare
    run(facade, "DRAWING.HATCH", action="edit", hatch="Hole", face="Face0")
    outline = strokes("face0") - bare
    check("Face1 (the hole) is hatched in the fallback PDF", hole > 4, "bare %d, +%d" % (bare, hole))
    check("Face1's hatch is local: far fewer strokes than the outline's", outline > 5 * hole, "face1 +%d, face0 +%d" % (hole, outline))


def case_dangling_591():
    """BUG-591 mitigation: a dimension whose edge is lost is flagged, and every output says so (never reads 0 silently)."""
    doc, facade = new_session()
    raw = raw_feature(doc, "Raw", Part.makeBox(100, 50, 20))
    sheet = drawing_with_front(facade, "Raw")
    a, b = find_vertex(raw, (0, 0, 0)), find_vertex(raw, (100, 0, 0))
    ok("tracked dimension", run(facade, "DRAWING.DIMENSION", view="Front", edge="Raw." + a, edge2="Raw." + b, kind="horizontal", name="Hd"))
    raw.Shape = Part.makeBox(100, 50, 20, FoamApp.Vector(10, 0, 0))
    doc.recompute()
    run(facade, "DRAWING.REFRESH", sheet=sheet)
    dim = doc.getObject("Hd")
    check("the lost dimension is flagged dangling", dim.FcStatus == "dangling", dim.FcStatus)
    check("its label and text say so", "dangling" in dim.Label.lower() and dim.FormatSpec == "DANGLING", "%s / %s" % (dim.Label, dim.FormatSpec))
    for label, op, extra in (("SVG", "DRAWING.EXPORT.SVG", dict(path=str(WORK / "d.svg"))),
                             ("print", "DRAWING.PRINT", dict(path=str(WORK / "d.pdf"), paper="A4", scale="fit")),
                             ("PDF", "DRAWING.EXPORT.PDF", dict(path=str(WORK / "d2.pdf")))):
        r = run(facade, op, sheet=sheet, **extra)
        text = " ".join(str(w) for w in r.warnings)
        check("%s export succeeds and warns about the dangling dimension" % label, r.succeeded and "dangling" in text.lower(), text[:200])
    svg = open(str(WORK / "d.svg"), encoding="utf-8").read()
    check("the SVG prints DANGLING instead of a number", "DANGLING" in svg)


CASES = (case_stretch_710, case_delete_with_views, case_observer_661, case_dimension_kinds_593, case_resolve_660,
         case_make_drawing, case_section_kinds, case_broken_aux_crop, case_sheets,
         case_callouts, case_series_auto_import, case_annotations, case_export_ext, case_fallback_hatch,
         case_fallback_hatch_faces_892, case_dangling_591)


def main():
    for step in CASES:
        try:
            step()
        except Exception as exc:  # a crash is a failure, not a silent skip
            import traceback
            traceback.print_exc()
            check("%s did not raise" % step.__name__, False, repr(exc))
    print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
    if failed or not passed:
        raise SystemExit(1)


main()
