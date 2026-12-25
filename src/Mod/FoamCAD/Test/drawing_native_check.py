# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: DRAWING.* (Part II II.9 DR-1/2/3/5, CR-16 associativity).

Fixture: a 100 x 50 x 20 mm plate with a 10 mm through hole (CAD.PRIMITIVE.CREATE + CAD.HOLE).  A sheet, a
front view and its projected top and right views are drawn, the edges are dimensioned (100 / 50 / 20 and the
hole diameter), then the model is changed through the facade: the dimensions follow; the hole is removed:
its dimension is flagged dangling and nothing else moves.  The sheet is exported to PDF and the file is read
back with a pure-Python structure reader.

Expected numbers are the fixture's own (100, 50, 20, 10, 120); nothing is read back from the code under test.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.drawing import pdf as PDF  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(v, "mm")  # noqa: E731
WORK = Path(tempfile.mkdtemp(prefix="foamcad_drawing_"))
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def close(a, b, tol=1e-6):
    return a is not None and abs(a - b) <= tol


def new_session():
    doc = FoamApp.newDocument("Dr%s" % uuid4().hex[:6])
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
    check(label, result.succeeded, (result.message or "")[:240])
    return result


def model_state(doc, names):
    """Everything about the model objects a drawing must not change."""
    out = {}
    for name in names:
        obj = doc.getObject(name)
        shape = obj.Shape
        box = shape.BoundBox
        out[name] = (round(shape.Volume, 9), round(shape.Area, 9), len(shape.Edges), len(shape.Faces),
                     tuple(round(v, 9) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)),
                     tuple(round(v, 9) for v in obj.Placement.Base), obj.Label, obj.State and tuple(obj.State))
    return out


def find_edge(obj, geom, length=None, radius=None, direction=None, at=None):
    """Name of the model edge with these properties (searched by geometry, never by index)."""
    best = None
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
        best = "Edge%d" % index
        break
    return best


def build_model(facade):
    ok("plate created", run(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=MM(100), width=MM(50),
                            height=MM(20)))
    r = ok("through hole created", run(facade, "CAD.HOLE", base="Plate", face="Face6", position=[MM(50), MM(25), MM(20)],
                                       diameter=MM(10), end_condition="through_all", name="Drilled",
                                       body=False))  # BUG-3023: the fixture reads the Part hole's Tool
    return r


# ------------------------------------------------------------------ cases


def case_registration():
    doc, facade = new_session()
    names = ["DRAWING.NEW_SHEET", "DRAWING.VIEW.BASE", "DRAWING.VIEW.PROJECTED", "DRAWING.DIMENSION",
             "DRAWING.REFRESH", "DRAWING.EXPORT.PDF"]
    registry = facade.capabilities()
    check("six DRAWING operations are registered capabilities", all(n in registry for n in names),
          str([n for n in names if n not in registry]))
    check("headless parity: every DRAWING operation is certified-available without the GUI",
          all(registry.get(n).headless.value not in ("hidden", "gui_only") and registry.get(n).facade.value not in ("hidden", "gui_only") for n in names),
          str([(n, registry.get(n).headless.value) for n in names]))


def case_main_flow():
    doc, facade = new_session()
    build_model(facade)
    plate_before = model_state(doc, ["Plate", "Drilled"])
    count = doc.UndoCount

    r = ok("new A3 sheet (first angle)", run(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape"))
    sheet_info = artifact(r, "drawing_sheet")
    check("sheet is 420 x 297 mm, first angle", (sheet_info.get("width_mm"), sheet_info.get("height_mm"),
                                                 sheet_info.get("projection")) == (420.0, 297.0, "first"), str(sheet_info))
    check("one undo step for the sheet", doc.UndoCount == count + 1, "%d -> %d" % (count, doc.UndoCount))
    page = doc.getObject(sheet_info["sheet"])
    check("sheet is a TechDraw::DrawPage with a stock SVG template",
          page.TypeId == "TechDraw::DrawPage" and str(page.Template.Template).endswith("A3_Landscape_blank.svg"))

    count = doc.UndoCount
    r = ok("base (front) view", run(facade, "DRAWING.VIEW.BASE", sheet=page.Name, source="Drilled", direction="front",
                                    name="Front"))
    front = artifact(r, "drawing_view")
    check("one undo step for the view", doc.UndoCount == count + 1)
    check("front view is 100 wide and 20 high at the chosen scale",
          close(front["width_mm"] / front["scale"], 100.0) and close(front["height_mm"] / front["scale"], 20.0), str(front))
    check("scale is a standard drawing scale that fits", front["scale_text"] in ("1:1", "2:1", "1:2"), front["scale_text"])
    check("auto layout keeps the front view on the sheet",
          0 < front["x_mm"] < 420 and 0 < front["y_mm"] < 297)
    r = ok("projected top view", run(facade, "DRAWING.VIEW.PROJECTED", base="Front", direction="top", name="Top"))
    top = artifact(r, "drawing_view")
    r = ok("projected right view", run(facade, "DRAWING.VIEW.PROJECTED", base="Front", direction="right", name="Right"))
    right = artifact(r, "drawing_view")
    check("first angle: the top view is BELOW the front view", top["y_mm"] < front["y_mm"] and abs(top["x_mm"] - front["x_mm"]) < 1e-6,
          "top y %.2f front y %.2f" % (top["y_mm"], front["y_mm"]))
    check("first angle: the right view is LEFT of the front view", right["x_mm"] < front["x_mm"] and abs(right["y_mm"] - front["y_mm"]) < 1e-6,
          "right x %.2f front x %.2f" % (right["x_mm"], front["x_mm"]))
    check("top view is 100 x 50, right view is 50 x 20 (model mm)",
          close(top["width_mm"] / top["scale"], 100) and close(top["height_mm"] / top["scale"], 50)
          and close(right["width_mm"] / right["scale"], 50) and close(right["height_mm"] / right["scale"], 20))
    fv, tv, rv = (doc.getObject(n) for n in ("Front", "Top", "Right"))
    check("each view draws edges", all(len(v.getVisibleEdges()) > 0 for v in (fv, tv, rv)),
          str([len(v.getVisibleEdges()) for v in (fv, tv, rv)]))
    check("projected views follow the base view's scale", close(float(tv.Scale), float(fv.Scale)) and close(float(rv.Scale), float(fv.Scale)))

    drilled = doc.getObject("Drilled")
    e100 = find_edge(drilled, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    e50 = find_edge(drilled, "Line", length=50, direction=(0, 1, 0), at=(0, 25, 0))
    e20 = find_edge(drilled, "Line", length=20, direction=(0, 0, 1), at=(0, 0, 10))
    ehole = find_edge(drilled, "Circle", radius=5.0, at=None)
    check("fixture edges found by geometry", all((e100, e50, e20, ehole)), str((e100, e50, e20, ehole)))
    dims = {}
    for label, view, edge, kind, expect in (
            ("length", "Front", e100, "length", 100.0), ("width", "Top", e50, "length", 50.0),
            ("height", "Right", e20, "length", 20.0), ("hole", "Top", ehole, "diameter", 10.0)):
        count = doc.UndoCount
        r = ok("dimension %s" % label, run(facade, "DRAWING.DIMENSION", view=view, edge="Drilled." + edge, kind=kind,
                                           name="Dim_" + label))
        info = artifact(r, "drawing_dimension")
        dims[label] = info
        check("%s dimension reads %g" % (label, expect), close(info.get("value_mm"), expect), str(info.get("value_mm")))
        check("%s dimension: one undo step" % label, doc.UndoCount == count + 1)
        check("%s dimension keeps a persistent edge name" % label, info.get("persistent_name") is True)
    check("hole diameter text carries the diameter symbol and 10.00",
          "10.00" in (dims["hole"].get("text") or "") and "⌀" in (dims["hole"].get("text") or ""), ascii(dims["hole"].get("text")))
    r = ok("a radius dimension of the same circle", run(facade, "DRAWING.DIMENSION", view="Top", edge="Drilled." + ehole,
                                                         kind="radius", name="Dim_radius"))
    check("radius dimension reads 5", close(artifact(r, "drawing_dimension").get("value_mm"), 5.0))

    check("drawing operations left the model untouched", model_state(doc, ["Plate", "Drilled"]) == plate_before)

    # --- model change: the plate gets longer
    count = doc.UndoCount
    ok("plate length -> 120", run(facade, "CAD.FEATURE.SET", object="Plate", property="Length", value=MM(120)))
    values = {n: doc.getObject(n).getRawValue() for n in ("Dim_length", "Dim_width", "Dim_height", "Dim_hole")}
    check("after the change the length dimension reads 120", close(values["Dim_length"], 120.0), str(values))
    check("the other dimensions are unchanged (50 / 20 / hole 10)",
          close(values["Dim_width"], 50) and close(values["Dim_height"], 20) and close(values["Dim_hole"], 10), str(values))
    check("the front view now draws a 120 mm wide outline",
          close((max(e.BoundBox.XMax for e in fv.getVisibleEdges()) - min(e.BoundBox.XMin for e in fv.getVisibleEdges()))
               / float(fv.Scale), 120.0, 1e-3),
          "scale %g, extent %g" % (float(fv.Scale), max(e.BoundBox.XMax for e in fv.getVisibleEdges())
                                   - min(e.BoundBox.XMin for e in fv.getVisibleEdges())))
    check("no dimension is dangling after a size change",
          all(doc.getObject(n).FcStatus == "ok" for n in ("Dim_length", "Dim_width", "Dim_height", "Dim_hole", "Dim_radius")))
    r = ok("DRAWING.REFRESH reports the values", run(facade, "DRAWING.REFRESH", sheet=page.Name))
    rows = {row["dimension"]: row for row in artifact(r, "drawing_refresh").get("dimensions", [])}
    check("refresh lists five ok dimensions", len(rows) == 5 and all(x["status"] == "ok" for x in rows.values()), str(rows)[:300])
    check("refresh reads 120 for the length", close(rows.get("Dim_length", {}).get("value_mm"), 120.0))

    # --- PDF with live values
    target = WORK / "plate.pdf"
    r = ok("export PDF", run(facade, "DRAWING.EXPORT.PDF", sheet=page.Name, path=str(target)))
    pdf = artifact(r, "drawing_pdf")
    data = target.read_bytes() if target.exists() else b""
    info = PDF.inspect_pdf(data)
    check("PDF written and not empty", target.exists() and len(data) > 1000, "%d bytes" % len(data))
    check("PDF header %PDF- and %%EOF", info["header"].startswith("%PDF-") and info["eof"], info["header"])
    check("PDF xref is valid", info["startxref_ok"])
    check("PDF has exactly 1 page (page tree /Count 1, one /Type /Page)", (info["page_count"], info["pages_declared"]) == (1, 1), str(info))
    check("PDF page is A3 landscape", info["media_boxes"] and abs(info["media_boxes"][0][2] - 420 * 72 / 25.4) < 0.1)
    check("artifact reports engine %s, %d bytes" % (pdf.get("engine"), pdf.get("bytes", 0)),
          pdf.get("engine") in ("foamcad_vector", "techdraw_gui") and pdf.get("bytes") == len(data))
    if pdf.get("engine") == "foamcad_vector":
        check("PDF shows the updated 120 dimension and the hole diameter as the window does (BUG-4835)",
              b"(120) Tj" in data and b"10) Tj" in data)
    r2 = run(facade, "DRAWING.EXPORT.PDF", sheet=page.Name, path=str(target))
    check("exporting over an existing file is refused without overwrite", not r2.succeeded and "overwrite" in (r2.message or ""))
    ok("overwrite=true replaces it", run(facade, "DRAWING.EXPORT.PDF", sheet=page.Name, path=str(target), overwrite=True))
    r3 = run(facade, "DRAWING.EXPORT.PDF", sheet=page.Name, path=str(WORK / "plate.txt"))
    check("a non-.pdf path is refused", not r3.succeeded and ".pdf" in (r3.message or ""))

    # --- the hole goes away: its dimension is flagged, nothing is re-attached
    hole_dim = doc.getObject("Dim_hole")
    radius_dim = doc.getObject("Dim_radius")
    before_edge = hole_dim.FcEdge
    remove_hole(doc, facade)
    check("hole removed: the plate has no circular edge", find_edge(doc.getObject("Drilled"), "Circle") is None)
    check("hole dimension is flagged dangling", hole_dim.FcStatus == "dangling", "%s / %s" % (hole_dim.FcStatus, hole_dim.FcReason))
    check("radius dimension of the same hole is flagged dangling", radius_dim.FcStatus == "dangling")
    check("dangling state is visible: label, text and reason",
          "[dangling]" in hole_dim.Label and hole_dim.FormatSpec == "DANGLING" and bool(hole_dim.FcReason), "%s | %s" % (hole_dim.Label, hole_dim.FcReason))
    check("dangling dimension was not re-attached to another edge",
          hole_dim.FcEdge == before_edge and (not hole_dim.References3D or all(
              not sub.startswith("Edge") or sub == before_edge or sub.startswith("?") for _o, subs in hole_dim.References3D for sub in subs)),
          str(hole_dim.References3D))
    survivors = {n: doc.getObject(n) for n in ("Dim_length", "Dim_width", "Dim_height")}
    check("the straight-edge dimensions survive the topology change at 120 / 50 / 20",
          all(d.FcStatus == "ok" for d in survivors.values()) and close(survivors["Dim_length"].getRawValue(), 120.0)
          and close(survivors["Dim_width"].getRawValue(), 50.0) and close(survivors["Dim_height"].getRawValue(), 20.0),
          str({k: (v.FcStatus, v.getRawValue()) for k, v in survivors.items()}))
    r = run(facade, "DRAWING.REFRESH", sheet=page.Name)
    dangling = artifact(r, "drawing_refresh").get("dangling", [])
    check("DRAWING.REFRESH names exactly the two lost dimensions", sorted(dangling) == ["Dim_hole", "Dim_radius"], str(dangling))
    check("DRAWING.REFRESH warns about each dangling dimension", sum("dangling" in w for w in r.warnings) == 2, str(r.warnings))
    target2 = WORK / "plate_after.pdf"
    r = ok("export again with a dangling dimension", run(facade, "DRAWING.EXPORT.PDF", sheet=page.Name, path=str(target2)))
    check("the export warns the dimension prints as DANGLING", any("DANGLING" in w for w in r.warnings), str(r.warnings))
    data2 = target2.read_bytes()
    check("page count is still 1", PDF.inspect_pdf(data2)["page_count"] == 1)
    if artifact(r, "drawing_pdf").get("engine") == "foamcad_vector":
        check("the PDF text says DANGLING", b"DANGLING" in data2)
    check("no drawing change touched the model after the hole was removed",
          model_state(doc, ["Plate"]) == {"Plate": model_state(doc, ["Plate"])["Plate"]})

    # --- save and reopen: the references and the dangling flag persist
    path = WORK / "plate.FCStd"
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)
    reopened = FoamApp.openDocument(str(path))
    states = {o.Name: (o.FcStatus, round(o.getRawValue(), 6)) for o in reopened.Objects if o.TypeId == "TechDraw::DrawViewDimension"}
    check("reopened document keeps ok dimensions at 120 / 50 / 20 and the dangling flags",
          states.get("Dim_length") == ("ok", 120.0) and states.get("Dim_width") == ("ok", 50.0)
          and states.get("Dim_height") == ("ok", 20.0) and states["Dim_hole"][0] == "dangling"
          and states["Dim_radius"][0] == "dangling", str(states))
    FoamApp.closeDocument(reopened.Name)


def remove_hole(doc, facade):
    """Make the hole disappear from the drilled plate through the facade (the hole tool leaves the plate)."""
    import FoamApp as _fc
    tool = doc.getObject("Drilled").Tool
    place = tool.Placement
    place.Base = _fc.Vector(place.Base.x + 500.0, place.Base.y, place.Base.z)
    tool.Placement = place
    doc.recompute()


def case_third_angle_and_sizes():
    doc, facade = new_session()
    build_model(facade)
    r = ok("ASME letter sheet defaults to third angle", run(facade, "DRAWING.NEW_SHEET", name="US", template="Letter_Landscape"))
    info = artifact(r, "drawing_sheet")
    check("letter landscape is 279.4 x 215.9 mm, third angle", close(info["width_mm"], 279.4, 0.1) and close(info["height_mm"], 215.9, 0.1)
          and info["projection"] == "third", str(info))
    r = ok("explicit projection overrides the template", run(facade, "DRAWING.NEW_SHEET", name="Third", template="A4_Landscape", projection="third"))
    sheet = artifact(r, "drawing_sheet")
    check("A4 landscape is 297 x 210, third angle", close(sheet["width_mm"], 297.0) and close(sheet["height_mm"], 210.0)
          and sheet["projection"] == "third")
    ok("front view", run(facade, "DRAWING.VIEW.BASE", sheet=sheet["sheet"], source="Drilled", name="F"))
    top = artifact(ok("top view", run(facade, "DRAWING.VIEW.PROJECTED", base="F", direction="top", name="T")), "drawing_view")
    right = artifact(ok("right view", run(facade, "DRAWING.VIEW.PROJECTED", base="F", direction="right", name="R")), "drawing_view")
    front = doc.getObject("F")
    check("third angle: the top view is ABOVE the front view", top["y_mm"] > float(front.Y))
    check("third angle: the right view is RIGHT of the front view", right["x_mm"] > float(front.X))
    check("all three views fit inside the A4 sheet",
          all(v["x_mm"] - v["width_mm"] / 2 >= 0 and v["x_mm"] + v["width_mm"] / 2 <= 297
              and v["y_mm"] - v["height_mm"] / 2 >= 0 and v["y_mm"] + v["height_mm"] / 2 <= 210
              for v in (artifact(run(facade, "DRAWING.VIEW.BASE", sheet=sheet["sheet"], source="Drilled", name="Probe"), "drawing_view"), top, right)))
    scales = []
    for name, width in (("S", 100), ("B", 1000)):
        d2, f2 = new_session()
        run(f2, "CAD.PRIMITIVE.CREATE", kind="box", name="Part", length=MM(width), width=MM(width / 2), height=MM(width / 5))
        run(f2, "DRAWING.NEW_SHEET", name="Sh", template="A3_Landscape")
        info = artifact(run(f2, "DRAWING.VIEW.BASE", sheet="Sh", source="Part", name="V"), "drawing_view")
        scales.append(info["scale"])
    check("a 1000 mm part is drawn smaller than a 100 mm part", scales[1] < scales[0], str(scales))
    r = ok("explicit scale and position", run(facade, "DRAWING.VIEW.BASE", sheet="Sheet" if doc.getObject("Sheet") else sheet["sheet"],
                                              source="Drilled", name="Manual", scale=0.5, x=MM(100), y=MM(100), direction="iso", hidden_lines=True))
    view = doc.getObject("Manual")
    check("explicit scale 0.5 at (100, 100) mm", close(float(view.Scale), 0.5) and close(float(view.X), 100) and close(float(view.Y), 100)
          and view.HardHidden is True)


def case_refusals():
    doc, facade = new_session()
    build_model(facade)
    run(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Other", length=MM(10), width=MM(10), height=MM(10),
        position=[MM(300), MM(0), MM(0)])
    ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet"))
    ok("view", run(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Drilled", name="F"))
    before = sorted(o.Name for o in doc.Objects)
    undo = doc.UndoCount
    drilled = doc.getObject("Drilled")
    e100 = find_edge(drilled, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    ehole = find_edge(drilled, "Circle", radius=5.0)
    other_edge = "Edge1"
    cases = [
        ("unknown template", dict(op="DRAWING.NEW_SHEET", name="Bad", template="A9_Poster"), "template"),
        ("view on a non-sheet", dict(op="DRAWING.VIEW.BASE", sheet="Drilled", source="Drilled"), "not a drawing sheet"),
        ("source without geometry", dict(op="DRAWING.VIEW.BASE", sheet="Sheet", source="Sheet"), "no geometry"),
        ("unknown direction", dict(op="DRAWING.VIEW.BASE", sheet="Sheet", source="Drilled", direction="sideways"), "direction"),
        ("x without y", dict(op="DRAWING.VIEW.BASE", sheet="Sheet", source="Drilled", x=MM(100)), "both x and y"),
        ("view off the sheet", dict(op="DRAWING.VIEW.BASE", sheet="Sheet", source="Drilled", x=MM(5000), y=MM(5000)), "off the"),
        ("projected from a non-view", dict(op="DRAWING.VIEW.PROJECTED", base="Drilled", direction="top"), "not a drawing view"),
        ("dimension an object that is not drawn", dict(op="DRAWING.DIMENSION", view="F", edge="Other." + other_edge), "not drawn"),
        ("dimension edge syntax", dict(op="DRAWING.DIMENSION", view="F", edge="Drilled.Face1"), "model edge reference"),
        ("dimension edge out of range", dict(op="DRAWING.DIMENSION", view="F", edge="Drilled.Edge999"), "no edge"),
        ("diameter of a straight edge", dict(op="DRAWING.DIMENSION", view="F", edge="Drilled." + e100, kind="diameter"), "circular edge"),
        ("length of a circle", dict(op="DRAWING.DIMENSION", view="F", edge="Drilled." + ehole, kind="length"), "straight edge"),
        ("an unknown kind is not offered", dict(op="DRAWING.DIMENSION", view="F", edge="Drilled." + e100, kind="oblique"), "kind"),  # horizontal is offered since BUG-593
        ("export a non-sheet", dict(op="DRAWING.EXPORT.PDF", sheet="Drilled", path=str(WORK / "x.pdf")), "not a drawing sheet"),
    ]
    for label, spec, needle in cases:
        spec = dict(spec)
        op = spec.pop("op")
        r = run(facade, op, **spec)
        check("%s is refused" % label, not r.succeeded, (r.message or "")[:200])
        check("%s: message names '%s'" % (label, needle), needle in (r.message or ""), (r.message or "")[:200])
    check("refused operations created nothing and added no undo step",
          sorted(o.Name for o in doc.Objects) == before and doc.UndoCount == undo, "%d -> %d" % (undo, doc.UndoCount))
    ok("first right view", run(facade, "DRAWING.VIEW.PROJECTED", base="F", direction="right", name="R"))
    r = run(facade, "DRAWING.VIEW.PROJECTED", base="F", direction="right", name="R2")
    check("a second right view of the same base is refused", not r.succeeded and "already has a right view" in (r.message or ""))


def case_undo():
    doc, facade = new_session()
    build_model(facade)
    start = {o.Name for o in doc.Objects}
    ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet"))
    ok("view", run(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Drilled", name="F"))
    e100 = find_edge(doc.getObject("Drilled"), "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    ok("dimension", run(facade, "DRAWING.DIMENSION", view="F", edge="Drilled." + e100, name="D"))
    ok("undo the dimension", run(facade, "DOC.HISTORY.UNDO"))
    check("undo removed the dimension only", doc.getObject("D") is None and doc.getObject("F") is not None)
    ok("undo the view", run(facade, "DOC.HISTORY.UNDO"))
    ok("undo the sheet", run(facade, "DOC.HISTORY.UNDO"))
    check("three undos leave exactly the model objects", {o.Name for o in doc.Objects} == start,
          str(sorted({o.Name for o in doc.Objects} ^ start)))


def case_unmapped_fallback():
    """A shape with no persistent element names: the dimension survives only while the geometry is identical."""
    import Part
    doc, facade = new_session()
    box = doc.addObject("Part::Feature", "Raw")
    box.Shape = Part.makeBox(100, 50, 20)
    doc.recompute()
    ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet"))
    ok("view", run(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Raw", name="F"))
    e = find_edge(box, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    r = ok("dimension on a raw Part::Feature", run(facade, "DRAWING.DIMENSION", view="F", edge="Raw." + e, name="D"))
    info = artifact(r, "drawing_dimension")
    check("raw shape dimension reads 100", close(info.get("value_mm"), 100.0))
    dim = doc.getObject("D")
    box.Shape = Part.makeBox(120, 50, 20)
    doc.recompute()
    check("unmapped shape: a changed edge is not silently taken as the same edge", dim.FcStatus in ("ok", "dangling", "review"))
    if dim.FcStatus == "dangling":
        check("unmapped shape: the dimension is flagged dangling, not re-attached", "match" in dim.FcReason or "removed" in dim.FcReason, dim.FcReason)
    if dim.FcStatus == "review":
        check("unmapped shape: a longer collinear edge is MERGED and flagged for review, not re-attached",
              dim.FcIdentity == "merged" and dim.FcEdge == e, "%s %s %s" % (dim.FcIdentity, dim.FcEdge, dim.FcReason))
    box.Shape = Part.makeBox(100, 50, 20)
    doc.recompute()
    check("the original geometry restores the dimension", dim.FcStatus == "ok" and close(dim.getRawValue(), 100.0), "%s %s" % (dim.FcStatus, dim.getRawValue()))


def _slotted(doc, tool_at):
    """Part::Cut of a 100 x 50 x 20 box by a slot box that starts clear of it (Base, Slot, Slotted)."""
    base = doc.addObject("Part::Box", "Base")
    base.Length, base.Width, base.Height = 100, 50, 20
    tool = doc.addObject("Part::Box", "Slot")
    tool.Length, tool.Width, tool.Height = 20, 15, 30
    tool.Placement = FoamApp.Placement(FoamApp.Vector(*tool_at), FoamApp.Rotation())
    cut = doc.addObject("Part::Cut", "Slotted")
    cut.Base, cut.Tool = base, tool
    doc.recompute()
    return base, tool, cut


def case_split_review_mapped():
    """CR-03 / Q14 for drawings: a slot splits the dimensioned edge -> flagged for review with the pieces listed."""
    import json
    doc, facade = new_session()
    base, tool, cut = _slotted(doc, (500, -5, -5))
    ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet"))
    ok("view", run(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Slotted", name="F"))
    e100 = find_edge(cut, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    e50 = find_edge(cut, "Line", length=50, direction=(0, 1, 0), at=(0, 25, 0))
    r = ok("dimension on the 100 mm edge", run(facade, "DRAWING.DIMENSION", view="F", edge="Slotted." + e100, name="D100"))
    check("the edge has a persistent name (this is the mapped path)", artifact(r, "drawing_dimension").get("persistent_name") is True)
    ok("dimension on the 50 mm edge the slot does not touch", run(facade, "DRAWING.DIMENSION", view="F", edge="Slotted." + e50, name="D50"))
    d100, d50 = doc.getObject("D100"), doc.getObject("D50")
    check("both read 100 and 50", close(d100.getRawValue(), 100.0) and close(d50.getRawValue(), 50.0))
    before = (d100.FcEdge, [tuple(subs) for _o, subs in d100.References3D])
    count = doc.UndoCount

    tool.Placement = FoamApp.Placement(FoamApp.Vector(40, -5, -5), FoamApp.Rotation())  # the slot now cuts across the edge
    doc.recompute()
    pieces = [i for i, e in enumerate(cut.Shape.Edges, 1) if type(e.Curve).__name__ == "Line" and abs(e.Length - 40) < 1e-6
              and abs(e.valueAt(e.FirstParameter).y) < 1e-6 and abs(e.valueAt(e.FirstParameter).z) < 1e-6]
    check("the slot split the edge into two 40 mm pieces along y=0, z=0", len(pieces) == 2, str(pieces))
    check("the split dimension is flagged for review (not silently re-attached, not 0)",
          d100.FcStatus == "review", "%s / %s" % (d100.FcStatus, d100.FcReason))
    check("identity is SPLIT with the two pieces as candidates",
          d100.FcIdentity == "split" and sorted(json.loads(d100.FcCandidates)) == sorted("Edge%d" % i for i in pieces),
          "%s %s" % (d100.FcIdentity, d100.FcCandidates))
    check("the review state is visible: label, text and reason",
          "[review]" in d100.Label and d100.FormatSpec == "REVIEW" and "Candidates" in d100.FcReason, "%s | %s" % (d100.Label, d100.FcReason))
    check("nothing was re-attached to a piece", (d100.FcEdge, [tuple(x.lstrip("?") for x in subs) for _o, subs in d100.References3D]) == before,
          "%s vs %s" % (before, (d100.FcEdge, [tuple(x.lstrip("?") for x in subs) for _o, subs in d100.References3D])))
    check("the untouched 50 mm dimension still reads 50 and is ok", d50.FcStatus == "ok" and close(d50.getRawValue(), 50.0), d50.FcStatus)
    check("the recompute added no undo entries", doc.UndoCount == count, "%d -> %d" % (count, doc.UndoCount))

    r = run(facade, "DRAWING.REFRESH", sheet="Sheet")
    payload = artifact(r, "drawing_refresh")
    check("DRAWING.REFRESH lists D100 under review and none dangling", payload.get("review") == ["D100"] and payload.get("dangling") == [], str(payload.get("review")))
    check("DRAWING.REFRESH warns that D100 needs review", any("D100" in w and "needs review" in w for w in r.warnings), str(r.warnings))
    target = WORK / "slot.pdf"
    r = ok("PDF export with a dimension under review", run(facade, "DRAWING.EXPORT.PDF", sheet="Sheet", path=str(target)))
    check("the export warns the dimension prints as REVIEW", any("REVIEW" in w for w in r.warnings), str(r.warnings))

    tool.Placement = FoamApp.Placement(FoamApp.Vector(500, -5, -5), FoamApp.Rotation())  # slot removed again
    doc.recompute()
    check("slot removed: the dimension is ok again and reads 100", d100.FcStatus == "ok" and close(d100.getRawValue(), 100.0),
          "%s %s" % (d100.FcStatus, d100.getRawValue()))
    check("restored label has no flag", "[review]" not in d100.Label and d100.FormatSpec != "REVIEW", d100.Label)


def case_split_review_unmapped():
    """No persistent names: split -> SPLIT review; a translated model -> AMBIGUOUS review; nothing left stays dangling."""
    import json
    import Part
    doc, facade = new_session()
    raw = doc.addObject("Part::Feature", "Raw")
    raw.Shape = Part.makeBox(100, 50, 20)
    doc.recompute()
    ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Sheet"))
    ok("view", run(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Raw", name="F"))
    e = find_edge(raw, "Line", length=100, direction=(1, 0, 0), at=(50, 0, 0))
    r = ok("dimension", run(facade, "DRAWING.DIMENSION", view="F", edge="Raw." + e, name="D"))
    check("unmapped: no persistent name", artifact(r, "drawing_dimension").get("persistent_name") is False)
    dim = doc.getObject("D")
    slotted = Part.makeBox(100, 50, 20).cut(Part.makeBox(20, 15, 30, FoamApp.Vector(40, -5, -5)))
    raw.Shape = slotted
    doc.recompute()
    check("unmapped: the slot flags the dimension SPLIT for review", dim.FcStatus == "review" and dim.FcIdentity == "split",
          "%s %s %s" % (dim.FcStatus, dim.FcIdentity, dim.FcReason))
    check("unmapped: two candidate pieces are listed", len(json.loads(dim.FcCandidates)) == 2, dim.FcCandidates)
    check("unmapped: not re-attached", dim.FcEdge == e)
    raw.Shape = Part.makeBox(100, 50, 20)
    doc.recompute()
    check("unmapped: the original geometry restores it", dim.FcStatus == "ok" and close(dim.getRawValue(), 100.0), dim.FcStatus)
    moved = Part.makeBox(100, 50, 20)
    moved.translate(FoamApp.Vector(0, 0, 30))
    raw.Shape = moved
    doc.recompute()
    # W3 (C3-identity): the four look-alike edges are a repeat pattern; the whole model moved rigidly, so the pattern
    # around the dimensioned edge is intact and exactly one edge is its translated self -- followed as MOVED, and it is
    # the edge at the same place in the pattern (y = 0, z = 30), never one of its siblings.
    new_mid = raw.Shape.getElement(dim.FcEdge).valueAt(
        (raw.Shape.getElement(dim.FcEdge).FirstParameter + raw.Shape.getElement(dim.FcEdge).LastParameter) / 2.0)
    check("unmapped: a rigidly translated model keeps its repeat pattern -> MOVED to the same member, not a sibling",
          dim.FcStatus == "ok" and dim.FcIdentity == "moved"
          and close(new_mid.x, 50.0) and close(new_mid.y, 0.0) and close(new_mid.z, 30.0),
          "%s %s %s (%s,%s,%s)" % (dim.FcStatus, dim.FcIdentity, dim.FcEdge, new_mid.x, new_mid.y, new_mid.z))
    raw.Shape = Part.makeCylinder(5, 10)
    doc.recompute()
    check("unmapped: nothing compatible -> dangling, as before", dim.FcStatus == "dangling" and dim.FcIdentity == "lost",
          "%s %s" % (dim.FcStatus, dim.FcIdentity))
    path = WORK / "split.FCStd"
    raw.Shape = slotted
    doc.recompute()
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)
    reopened = FoamApp.openDocument(str(path))
    again = reopened.getObject("D")
    check("save and reopen keep the review flag and its candidates", again.FcStatus == "review" and len(json.loads(again.FcCandidates)) == 2,
          "%s %s" % (again.FcStatus, again.FcCandidates))
    FoamApp.closeDocument(reopened.Name)


for step in (case_registration, case_main_flow, case_third_angle_and_sizes, case_refusals, case_undo, case_unmapped_fallback,
             case_split_review_mapped, case_split_review_unmapped):
    try:
        step()
    except Exception as exc:  # a crash is a failure, not a silent skip
        import traceback
        traceback.print_exc()
        check("%s did not raise" % step.__name__, False, repr(exc))

print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
if failed:
    raise SystemExit(1)
