# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q12 qualification subset: assembly drawing with section/detail, tolerances, BOM and balloons (CR-16).

Plan III.7, Q12: "20-part assembly drawing with section/detail, tolerances, BOM and balloons -> correct
views/values/quantities after geometry/config edit; dangling annotations flagged; PDF/DXF independently
reopened".  Headless half; everything is built through the facade on the native Assembly workbench.

Fixture (Test/q12_assembly_fixture.py): 20 occurrences of 5 parts -- 1 Base, 4 Post, 8 Bolt, 4 Cap, 3 Pin.
Expected numbers are the fixture's own (quantities 1/8/4/3/4, Post height 40 then 60, base length 120...);
nothing is read back from the code under test.  The PDF is re-read with a pure-Python structure/text reader and
the DXF with ``foamcad.cad.dxf_parse``, neither of which knows how the file was written.

Declared subset / [KNOWN-GAP]:
  * the PDF text check reads the FoamCAD vector rendition (headless engine); the stock TechDraw PDF writer needs
    the GUI and compresses its text, so a GUI run checks its page count only (q12_assembly_drawing_gui_check);
  * the BOM is derived from the assembly structure and the active configuration; there is no per-configuration
    part list beyond which occurrences a configuration hides.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402

import q12_assembly_fixture as FIX  # noqa: E402
from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import dxf_parse  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.drawing import dxf as DXF  # noqa: E402
from foamcad.drawing import pdf as PDF  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(v, "mm")  # noqa: E731
WORK = Path(tempfile.mkdtemp(prefix="foamcad_q12_"))
passed = failed = 0
numbers: dict = {}


def printed(texts, *row):
    """Whether ``row`` stands in the sheet's texts one after the other (BUG-4894: a value, then its two tolerances)."""
    return any(tuple(texts[k:k + len(row)]) == row for k in range(len(texts)))


def one_step(doc, names):
    """One undo removes every object in ``names`` and one redo brings them back (the stack is capped at 20,
    so counting UndoCount past that proves nothing)."""
    doc.undo()
    gone = all(doc.getObject(n) is None for n in names)
    doc.redo()
    back = all(doc.getObject(n) is not None for n in names)
    return gone and back


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    line = "[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else "")
    print(line.encode("ascii", "backslashreplace").decode("ascii"), flush=True)
    return bool(condition)


def close(a, b, tol=1e-6):
    return a is not None and abs(a - b) <= tol


def new_facade(doc):
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return facade


def run(facade, operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def ok(label, result):
    check(label, result.succeeded, (result.message or "")[:300])
    return result


def artifact(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return {}


def find_edge(obj, geom, length=None, direction=None, radius=None):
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
        return "Edge%d" % index
    return None


def bom_of(doc, view="BOM"):
    return {r["source_object"]: r["quantity"] for r in json.loads(doc.getObject(view).FcBomRows)}


def cells_of(doc, data="BOMData"):
    sheet = doc.getObject(data)
    return {addr: sheet.getContents(addr).lstrip("'") for addr in ("A2", "B2", "E2", "B3", "E3", "B4", "E4", "B5", "E5", "B6", "E6",
                                                          "B7", "E7") if sheet.getContents(addr)}


def view_box(view):
    box = None
    for edge in view.getVisibleEdges():
        b = edge.BoundBox
        box = [b.XMin, b.YMin, b.XMax, b.YMax] if box is None else [
            min(box[0], b.XMin), min(box[1], b.YMin), max(box[2], b.XMax), max(box[3], b.YMax)]
    return box


def size_of(view):
    box = view_box(view)
    return (round(box[2] - box[0], 3), round(box[3] - box[1], 3)) if box else (0, 0)


def model_state(doc, names):
    out = {}
    for name in names:
        obj = doc.getObject(name)
        shape = obj.Shape
        b = shape.BoundBox
        out[name] = (round(shape.Volume, 9), len(shape.Edges), tuple(round(v, 9) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)))
    return out


PARTS = ("Base", "Post", "Bolt", "Cap", "Pin")


def main():
    doc = FoamApp.newDocument("Q12")
    doc.UndoMode = 1
    facade = new_facade(doc)

    # ------------------------------------------------------------ fixture
    t0 = time.perf_counter()
    asm, links = FIX.build(facade, MM, run, ok=lambda label, r: r)
    numbers["fixture_build_s"] = round(time.perf_counter() - t0, 2)
    check("fixture: 20 occurrences of 5 parts", sum(len(v) for v in links.values()) == FIX.TOTAL == 20,
          str({k: len(v) for k, v in links.items()}))
    before = model_state(doc, PARTS)

    # ------------------------------------------------------------ sheet and views
    sheet = artifact(ok("sheet", run(facade, "DRAWING.NEW_SHEET", name="Assy", template="A3_Landscape")), "drawing_sheet")["sheet"]
    r = ok("base view of the assembly", run(facade, "DRAWING.VIEW.BASE", sheet=sheet, assembly=asm, direction="front", name="Front"))
    base = artifact(r, "drawing_view")
    front = doc.getObject("Front")
    check("base view draws all 20 occurrences", len(front.Source) == 20 and front.FcAssembly == asm, "%d" % len(front.Source))
    check("base view has geometry and a standard scale", len(front.getVisibleEdges()) > 0 and base["scale"] in (1.0, 0.5, 2.0),
          "scale %s" % base["scale"])
    w, h = size_of(front)
    check("front view is 120 x 54 model mm (base 120 wide, posts+caps to 54)", close(w, 120.0, 1e-3) and close(h, 54.0, 1e-3), "%s x %s" % (w, h))
    # BUG-890: the on-sheet extent used by layout is model size x view scale, applied once. At scale 1 a double
    # multiply is invisible, so measure at a custom scale of 2 and put the view back.
    from foamcad.drawing.assembly_handlers import _extent  # noqa: PLC0415
    kept = (front.ScaleType, front.Scale)
    front.ScaleType, front.Scale = "Custom", 2.0
    doc.recompute()
    ew, eh = _extent(front)
    check("BUG-890: at view scale 2 the sheet extent is 240 x 108 mm (scale applied once)",
          close(ew, 240.0, 1e-3) and close(eh, 108.0, 1e-3), "%s x %s" % (ew, eh))
    front.ScaleType, front.Scale = kept
    doc.recompute()
    ok("top view", run(facade, "DRAWING.VIEW.PROJECTED", base="Front", direction="top", name="Top"))
    check("projected view follows the assembly", doc.getObject("Top").FcAssembly == asm)

    # section: cut at z=30 looking from below keeps z>30 (no base, no bolts), from above keeps z<30.
    undo = doc.UndoCount
    r = ok("section z=30 from above (+)", run(facade, "DRAWING.VIEW.SECTION", base="Front", axis="z", side="+", offset=MM(30), name="SecUp"))
    check("section is one undo step", one_step(doc, ["SecUp"]))
    sec_up = artifact(r, "drawing_view")
    w, h = size_of(doc.getObject("SecUp"))
    check("section from above (z<30 kept) is the full 120 x 80 plan", close(w, 120.0, 1e-3) and close(h, 80.0, 1e-3), "%s x %s" % (w, h))
    ok("section z=30 from below (-)", run(facade, "DRAWING.VIEW.SECTION", base="Front", axis="z", side="-", offset=MM(30), name="SecDown"))
    w, h = size_of(doc.getObject("SecDown"))
    check("section from below (z>30 kept) is 96 x 56: posts and caps only, no base or bolts",
          close(w, 96.0, 1e-3) and close(h, 56.0, 1e-3), "%s x %s" % (w, h))
    check("sections get symbols A and B", (doc.getObject("SecUp").SectionSymbol, doc.getObject("SecDown").SectionSymbol) == ("A", "B"),
          "%s %s" % (doc.getObject("SecUp").SectionSymbol, doc.getObject("SecDown").SectionSymbol))
    check("section plane recorded", close(float(doc.getObject("SecUp").FcOffset), 30.0) and doc.getObject("SecUp").SectionOrigin.z == 30.0)
    # a section whose plane misses the model is refused with advice and adds nothing
    undo, objs = doc.UndoCount, len(doc.Objects)
    res = run(facade, "DRAWING.VIEW.SECTION", base="Front", axis="x", offset=MM(900), name="Bad")
    check("section plane missing the model is refused", not res.succeeded and "misses the model" in (res.message or ""), (res.message or "")[:120])
    check("refusal adds no undo step and no object", doc.UndoCount == undo and len(doc.Objects) == objs)
    # side cut for the page: x=40 from the right
    ok("section x=40 (side cut)", run(facade, "DRAWING.VIEW.SECTION", base="Front", axis="x", side="-", offset=MM(40), name="SecX"))
    w, h = size_of(doc.getObject("SecX"))
    check("side section is 80 wide (y) x 54 high (z)", close(w, 80.0, 1e-3) and close(h, 54.0, 1e-3), "%s x %s" % (w, h))

    # detail of the first cap's corner, 4x
    undo = doc.UndoCount
    cap1 = doc.getObject(links["Cap"][0])
    box = cap1.Shape.BoundBox
    centre = [(box.XMin + box.XMax) / 2.0, (box.YMin + box.YMax) / 2.0, (box.ZMin + box.ZMax) / 2.0]
    r = ok("detail on the first cap", run(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(v) for v in centre], radius=MM(15), name="Det"))
    det = artifact(r, "drawing_view")
    check("detail is one undo step", one_step(doc, ["Det"]))
    check("detail magnifies 4x the base scale", close(det["scale"], 4.0 * base["scale"]) and det["edges"] > 0, "%s edges %s" % (det["scale"], det["edges"]))
    dw, dh = size_of(doc.getObject("Det"))
    limit = 2 * 15.0 * det["scale"]  # the circle's diameter on the sheet
    check("detail geometry fits its 15 mm circle on the sheet", 0 < dw <= limit + 1e-6 and 0 < dh <= limit + 1e-6,
          "%s x %s, circle %.1f" % (dw, dh, limit))
    res = run(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(v) for v in centre], radius=MM(0), name="Bad2")
    check("detail with radius 0 is refused", not res.succeeded)
    r2 = ok("detail with a typed magnification of 2.0 (a bare float is allowed: it is a ratio)",
            run(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(v) for v in centre], radius=MM(15), magnification=2.0, name="Det2"))
    check("detail magnification 2.0 doubles the base scale", close(artifact(r2, "drawing_view")["scale"], 2.0 * base["scale"]))

    # BUG-2021: a new detail stores its model point and re-anchors from it; a legacy detail (saved before
    # FcAnchorModel existed) is left as it is, never re-anchored by a guess (the documented legacy limit).
    from foamcad.drawing import assembly_handlers as AH  # noqa: PLC0415

    ok("legacy-detail fixture", run(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(v) for v in centre],
                                    radius=MM(15), name="DetLegacy"))
    legacy = doc.getObject("DetLegacy")
    stored = json.loads(legacy.FcAnchorModel) if legacy is not None and "FcAnchorModel" in legacy.PropertiesList else []
    check("BUG-2021: a new detail stores its model point (FcAnchorModel = the picked point)",
          len(stored) == 3 and all(close(a, b, 1e-6) for a, b in zip(stored, centre)), "%s vs %s" % (stored, centre))
    check("BUG-2021: refreshing an up-to-date anchored detail changes nothing",
          legacy is not None and AH.refresh_detail_anchor(legacy) is False)
    if legacy is not None:
        legacy.removeProperty("FcAnchorModel")  # as saved before the fix
        anchor = tuple(legacy.AnchorPoint)
        changed = AH.refresh_detail_anchor(legacy)
        check("BUG-2021 (legacy limit): a detail with no stored model point is not re-anchored by a guess",
              changed is False and tuple(legacy.AnchorPoint) == anchor, "%s %s" % (changed, tuple(legacy.AnchorPoint)))
        doc.removeObject("DetLegacy")
        doc.recompute()

    # ------------------------------------------------------------ BOM and balloons
    undo = doc.UndoCount
    r = ok("BOM table", run(facade, "DRAWING.BOM", sheet=sheet, assembly=asm, name="BOM"))
    bom = artifact(r, "drawing_bom")
    check("BOM is one undo step (data sheet + view)", one_step(doc, ["BOM", "BOMData"]))
    check("BOM quantities are the fixture's repeated-part counts", bom_of(doc) == FIX.QUANTITIES, str(bom_of(doc)))
    check("BOM total is 20", bom["total"] == 20 and doc.getObject("BOM").FcBomTotal == "20")
    cells = cells_of(doc)
    check("BOM spreadsheet cells carry the rows (item 1 Base qty 1, item 2 Bolt qty 8, item 5 Post qty 4)",
          (cells.get("B2"), cells.get("E2"), cells.get("B3"), cells.get("E3"), cells.get("B6"), cells.get("E6"))
          == ("Base", "1", "Bolt", "8", "Post", "4") and cells.get("B7") == "Total" and cells.get("E7") == "20", str(cells))
    res = run(facade, "DRAWING.BOM", sheet=sheet, assembly="Base", name="NoBOM")
    check("BOM of a non-assembly is refused", not res.succeeded and "not an Assembly" in (res.message or ""), (res.message or "")[:100])
    ok("balloon on Post (by part)", run(facade, "DRAWING.BALLOON", view="Front", bom="BOM", part="Post", name="BalPost"))
    ok("balloon on Bolt (by item 2)", run(facade, "DRAWING.BALLOON", view="Front", bom="BOM", item=2, name="BalBolt"))
    ok("balloon on Pin", run(facade, "DRAWING.BALLOON", view="Front", bom="BOM", part="Pin", name="BalPin"))
    check("balloons show their BOM items (Post 5, Bolt 2, Pin 4)",
          (doc.getObject("BalPost").Text, doc.getObject("BalBolt").Text, doc.getObject("BalPin").Text) == ("5", "2", "4"),
          "%s %s %s" % (doc.getObject("BalPost").Text, doc.getObject("BalBolt").Text, doc.getObject("BalPin").Text))
    # BUG-4848: with the view turned by 180 the balloon's arrow is at the mirrored place, on the same part, and the
    # balloon itself stays where it was put
    from foamcad.drawing import handlers as HD  # noqa: PLC0415

    def balloon_drawn():
        lines, texts = [], []
        HD._assembly_content(doc.getObject("BalPin"), lines, texts)
        return lines[-1][0][1], texts[-1][:2]

    front = doc.getObject("Front")
    (tip, label), middle = balloon_drawn(), (float(front.X), float(front.Y))
    front.Rotation = 180
    doc.recompute()
    turned_tip, turned_label = balloon_drawn()
    front.Rotation = 0
    doc.recompute()
    check("BUG-4848: a balloon's arrow turns with its view, its circle does not",
          all(close(a + b, 2 * m, 1e-6) for a, b, m in zip(tip, turned_tip, middle)) and tip != turned_tip
          and turned_label == label, "%s %s about %s" % (tip, turned_tip, middle))
    res = run(facade, "DRAWING.BALLOON", view="Front", bom="BOM", part="Nonexistent", name="BalBad")
    check("balloon on a part outside the BOM is refused", not res.succeeded and "not in the BOM" in (res.message or ""), (res.message or "")[:100])
    res = run(facade, "DRAWING.BALLOON", view="Front", bom="BOM", item=9, name="BalBad2")
    check("balloon on a missing item is refused", not res.succeeded)
    # PLAN-021 A5-25: DRAWING.BALLOON.AUTO balloons the drawn parts that have none, in one undo step
    def balloons():
        return {o.Name for o in doc.Objects if o.TypeId == "TechDraw::DrawViewBalloon"}

    had = balloons()
    ok("auto-balloon on Front (BOM found from the view)", run(facade, "DRAWING.BALLOON.AUTO", view="Front"))
    added = sorted(balloons() - had)
    texts = sorted(doc.getObject(n).Text for n in added)
    check("auto-balloon adds the two drawn parts without a balloon (items 1 and 3)", texts == ["1", "3"], str(texts))
    res = run(facade, "DRAWING.BALLOON.AUTO", view="Front")
    check("auto-balloon with nothing left is refused", not res.succeeded and "left to balloon" in (res.message or ""),
          (res.message or "")[:120])
    if added:
        doc.undo()  # the later checks expect the three balloons only
    check("auto-balloon is one undo step: one undo removes every balloon it added", added and balloons() == had,
          "%s -> %s" % (sorted(had), sorted(balloons())))

    # ------------------------------------------------------------ dimensions with tolerances
    post1, base1, pin1 = (doc.getObject(links[n][0]) for n in ("Post", "Base", "Pin"))
    pin_name = pin1.Name
    e_post = find_edge(post1, "Line", length=40.0, direction=(0, 0, 1))
    e_base = find_edge(base1, "Line", length=120.0, direction=(1, 0, 0))
    e_pin = find_edge(pin1, "Circle", radius=1.5)
    undo = doc.UndoCount
    r = ok("Post height with +0.1/-0.05", run(facade, "DRAWING.DIMENSION", view="Front", edge="%s.%s" % (post1.Name, e_post), kind="length",
                                            tol_plus=MM(0.1), tol_minus=MM(0.05), name="DimPost"))
    check("dimension with tolerance is one undo step", one_step(doc, ["DimPost"]))
    pa = artifact(r, "drawing_dimension")
    check("Post height dimension reads 40", close(pa["value_mm"], 40.0), str(pa["value_mm"]))
    ok("Base length +-0.1", run(facade, "DRAWING.DIMENSION", view="Front", edge="%s.%s" % (base1.Name, e_base), kind="length",
                                 tol_plus=MM(0.1), tol_minus=MM(0.1), name="DimBase"))
    ok("Pin diameter", run(facade, "DRAWING.DIMENSION", view="Front", edge="%s.%s" % (pin1.Name, e_pin), kind="diameter", name="DimPin"))
    dp, db = doc.getObject("DimPost"), doc.getObject("DimBase")
    check("asymmetric tolerance stored as +0.1 / -0.05", (dp.EqualTolerance, close(dp.OverTolerance.Value, 0.1), close(dp.UnderTolerance.Value, -0.05))
          == (False, True, True), "%s %s %s" % (dp.EqualTolerance, dp.OverTolerance, dp.UnderTolerance))
    check("symmetric tolerance stored as +-0.1", db.EqualTolerance and close(db.OverTolerance.Value, 0.1))
    check("Base length dimension reads 120", close(db.getRawValue(), 120.0), str(db.getRawValue()))
    res = run(facade, "DRAWING.DIMENSION", view="Front", edge="%s.%s" % (base1.Name, e_base), kind="length", tol_plus=MM(-0.1), name="DimBad")
    check("negative tolerance is refused", not res.succeeded, (res.message or "")[:100])

    # ------------------------------------------------------------ first export (pre-edit)
    pdf_path, dxf_path = WORK / "assy_before.pdf", WORK / "assy_before.dxf"
    r = ok("export PDF", run(facade, "DRAWING.EXPORT.PDF", sheet=sheet, path=str(pdf_path)))
    pinfo = PDF.inspect_pdf(str(pdf_path))
    ptexts = PDF.extract_texts(str(pdf_path))
    check("PDF reopened: 1 page, header and xref valid", pinfo["page_count"] == 1 and pinfo["startxref_ok"] and pinfo["eof"], str(pinfo)[:140])
    check("PDF text contains the BOM entries and quantities",
          all(t in ptexts for t in ("Base", "Bolt", "Cap", "Pin", "Post", "Total", "20", "Item", "Qty")) and ptexts.count("8") >= 1,
          str(ptexts)[:200])
    check("PDF text carries the balloon numbers, the Post tolerance and the section title",
          "5" in ptexts and printed(ptexts, "40", "+0.1", "-0.05") and any(t.startswith("SECTION A-A") for t in ptexts) and
          any("±0.1" in t for t in ptexts), str([t for t in ptexts if len(t) > 4])[:240])
    undo = doc.UndoCount
    r = ok("export DXF", run(facade, "DRAWING.EXPORT.DXF", sheet=sheet, path=str(dxf_path)))
    dpay = artifact(r, "drawing_dxf")
    check("DXF export adds no undo step", doc.UndoCount == undo)
    drawing = dxf_parse.parse_dxf(dxf_path.read_bytes())
    info = DXF.inspect_dxf(str(dxf_path))
    check("DXF reopened by dxf_parse: AC1009, mm units, geometry entities > 0",
          drawing.version == "AC1009" and drawing.insunits == 4 and len(drawing.prims) > 0 and info["entities"].get("LINE", 0) > 0,
          "%s prims, %s" % (len(drawing.prims), info["entities"]))
    check("DXF reopened: layers VISIBLE/THIN/TEXT present, TEXT entities > 0",
          {"VISIBLE", "THIN", "TEXT"} <= set(info["layers"]) and info["entities"].get("TEXT", 0) > 0, str(info["layers"]))
    check("DXF text contains the BOM entries", all(t in info["texts"] for t in ("Base", "Bolt", "Cap", "Pin", "Post", "Total", "20")),
          str([t for t in info["texts"] if len(t) > 2])[:200])
    check("DXF text carries the tolerance and diameter signs", any("±0.1" in t for t in info["texts"]) and any("⌀" in t for t in info["texts"]),
          str([t for t in info["texts"] if len(t) > 4])[:200])
    check("DXF drawing has more geometry than text (views drawn, not only annotation)", dpay["entities"].get("LINE", 0) > 50, str(dpay["entities"]))
    res = run(facade, "DRAWING.EXPORT.DXF", sheet=sheet, path=str(dxf_path))
    check("existing DXF is not overwritten without overwrite=true", not res.succeeded)
    numbers["dxf_lines"] = dpay["entities"].get("LINE", 0)

    # ------------------------------------------------------------ save and reopen: tolerances survive
    path = WORK / "q12.FCStd"
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(str(path))
    doc.UndoMode = 1
    facade = new_facade(doc)
    dp, db, dpin = doc.getObject("DimPost"), doc.getObject("DimBase"), doc.getObject("DimPin")
    check("reopen: asymmetric tolerance survives", (dp.EqualTolerance, close(dp.OverTolerance.Value, 0.1), close(dp.UnderTolerance.Value, -0.05))
          == (False, True, True) and dp.FcTolerance == "0.1,-0.05", "%s %s %s" % (dp.EqualTolerance, dp.OverTolerance, dp.UnderTolerance))
    check("reopen: symmetric tolerance survives", db.EqualTolerance and close(db.OverTolerance.Value, 0.1) and db.FcTolerance == "0.1,-0.1",
          "%s %s %s" % (db.EqualTolerance, db.OverTolerance, db.FcTolerance))
    check("reopen: BOM rows, balloons and sources survive", bom_of(doc) == FIX.QUANTITIES and doc.getObject("BalPost").Text == "5"
          and len(doc.getObject("Front").Source) == 20 and doc.getObject("Front").FcAssembly == asm)
    rows = artifact(ok("refresh after reopen", run(facade, "DRAWING.REFRESH", sheet=sheet)), "drawing_refresh")
    check("reopen: refresh finds nothing dangling", not rows["dangling"] and not rows["dangling_balloons"] and
          all(b["status"] == "ok" for b in rows["boms"]), str(rows["dangling"]))
    vals = {d["dimension"]: d["value_mm"] for d in rows["dimensions"]}
    check("reopen: dimension values are 40 / 120 / 3", close(vals["DimPost"], 40.0) and close(vals["DimBase"], 120.0) and close(vals["DimPin"], 3.0), str(vals))

    # ------------------------------------------------------------ geometry edit
    pdf0 = doc.getObject("Front")
    h0 = size_of(pdf0)
    undo = doc.UndoCount
    ok("Post height 40 -> 60 (facade)", run(facade, "CAD.FEATURE.SET", object="Post", property="Height", value=MM(60)))
    dp = doc.getObject("DimPost")
    check("geometry edit: Post height dimension now reads 60", close(dp.getRawValue(), 60.0), str(dp.getRawValue()))
    check("geometry edit: front view grew to 70 mm high (post to z=70)", close(size_of(doc.getObject("Front"))[1], 70.0, 1e-3),
          "%s -> %s" % (h0, size_of(doc.getObject("Front"))))
    check("geometry edit: BOM quantities unchanged", bom_of(doc) == FIX.QUANTITIES)
    dstate = {n: (doc.getObject(n).FcStatus, doc.getObject(n).FcReason[:60]) for n in ("DimPost", "DimBase", "DimPin")}
    # BUG-710: the identity resolver reads the stretched Post edge (40 -> 60, same line) as a MERGE of the old edge into a
    # longer one, so DimPost goes to "review" (follows the new edge, value 60, tolerance kept) instead of staying "ok".
    check("geometry edit: no dimension went dangling (DimPost is under review, BUG-710; Base, Pin ok)",
          dstate["DimBase"][0] == "ok" and dstate["DimPin"][0] == "ok" and dstate["DimPost"][0] in ("ok", "review"), str(dstate))
    check("geometry edit: tolerance kept", close(dp.OverTolerance.Value, 0.1) and close(dp.UnderTolerance.Value, -0.05))
    w, h = size_of(doc.getObject("SecX"))
    check("geometry edit: side section is now 70 high", close(h, 70.0, 1e-3), "%s x %s" % (w, h))

    # ------------------------------------------------------------ structural edit: a ninth bolt
    ok("insert a 9th bolt", run(facade, "CAD.ASSEMBLY.INSERT", assembly=asm, source="Bolt", name="Bolt_9",
                                position=[MM(110), MM(40), MM(10)]))
    check("structural edit: BOM Bolt quantity is 9 and the total 21 (no manual refresh)",
          bom_of(doc).get("Bolt") == 9 and doc.getObject("BOM").FcBomTotal == "21", str(bom_of(doc)))
    check("structural edit: the BOM spreadsheet follows", doc.getObject("BOMData").getContents("E3") == "9" and doc.getObject("BOMData").getContents("E7") == "21",
          str(cells_of(doc)))
    check("structural edit: the base view draws 21 occurrences", len(doc.getObject("Front").Source) == 21)

    # ------------------------------------------------------------ configuration edit: hide the bolts
    allv = [n for ns in links.values() for n in ns] + ["Bolt_9"]
    nobolt = [n for n in allv if not n.startswith("Bolt")]
    ok("save configuration 'All'", run(facade, "CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="All", visible=allv))
    ok("save configuration 'NoBolts'", run(facade, "CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="NoBolts", visible=nobolt))
    ok("apply 'NoBolts'", run(facade, "CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm, name="NoBolts"))
    rows = artifact(ok("refresh after configuration", run(facade, "DRAWING.REFRESH", sheet=sheet)), "drawing_refresh")
    check("config edit: Bolt leaves the BOM; other quantities unchanged", "Bolt" not in bom_of(doc) and bom_of(doc).get("Post") == 4
          and doc.getObject("BOM").FcBomTotal == "12", str(bom_of(doc)))
    check("config edit: Post is now item 4 and its balloon follows (Cap 2, Pin 3, Post 4)",
          doc.getObject("BalPost").Text == "4" and doc.getObject("BalPin").Text == "3", "%s %s" % (doc.getObject("BalPost").Text, doc.getObject("BalPin").Text))
    check("config edit: the Bolt balloon is flagged dangling (state, label, text) and names the part",
          doc.getObject("BalBolt").FcStatus == "dangling" and "[dangling]" in doc.getObject("BalBolt").Label and doc.getObject("BalBolt").Text == "?"
          and "Bolt" in doc.getObject("BalBolt").FcReason, doc.getObject("BalBolt").FcReason[:80])
    check("config edit: the facade query lists it", rows["dangling_balloons"] == ["BalBolt"], str(rows["dangling_balloons"]))
    check("config edit: the base view draws the 12 shown occurrences", len(doc.getObject("Front").Source) == 12 and
          all(not o.Name.startswith("Bolt") for o in doc.getObject("Front").Source), "%d" % len(doc.getObject("Front").Source))
    check("config edit: the table is one row shorter", cells_of(doc).get("B3") == "Cap" and cells_of(doc).get("B6") == "Total" and cells_of(doc).get("E6") == "12",
          str(cells_of(doc)))
    ok("apply 'All'", run(facade, "CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm, name="All"))
    rows = artifact(ok("refresh after restoring", run(facade, "DRAWING.REFRESH", sheet=sheet)), "drawing_refresh")
    check("config restored: Bolt is back with 9, and the balloon is ok again with its item number",
          bom_of(doc).get("Bolt") == 9 and doc.getObject("BalBolt").FcStatus == "ok" and doc.getObject("BalBolt").Text == "2"
          and doc.getObject("BalBolt").Label == "BalBolt", "%s %s" % (bom_of(doc), doc.getObject("BalBolt").Text))
    check("config restored: nothing dangling", not rows["dangling_balloons"] and not rows["dangling"], str(rows["dangling_balloons"]))

    # ------------------------------------------------------------ the pins disappear
    # CAD.DELETE refuses a part the drawing still draws ("used by ... Delete those first"), so the pins leave the
    # assembly's shown set through a configuration, the way an engineer drops a part from a variant.
    nopins = [n for n in allv if not n.startswith("Pin")]
    ok("save configuration 'NoPins'", run(facade, "CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="NoPins", visible=nopins))
    ok("apply 'NoPins'", run(facade, "CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm, name="NoPins"))
    rows = artifact(ok("refresh after deleting", run(facade, "DRAWING.REFRESH", sheet=sheet)), "drawing_refresh")
    check("deleting parts: Pin leaves the BOM, total 18", "Pin" not in bom_of(doc) and doc.getObject("BOM").FcBomTotal == "18", str(bom_of(doc)))
    check("deleting parts: the Pin balloon and the Pin diameter dimension are flagged dangling, never re-attached",
          doc.getObject("BalPin").FcStatus == "dangling" and doc.getObject("DimPin").FcStatus == "dangling" and
          pin_name not in [o.Name for o in doc.getObject("Front").Source] and doc.getObject("DimPin").FcSource == pin_name,
          "%s %s" % (doc.getObject("BalPin").FcStatus, doc.getObject("DimPin").FcStatus))
    check("deleting parts: the facade query lists the dangling annotations",
          rows["dangling"] == ["DimPin"] and rows["dangling_balloons"] == ["BalPin"], "%s %s" % (rows["dangling"], rows["dangling_balloons"]))
    check("deleting parts: Post/Bolt annotations are still ok",
          doc.getObject("DimPost").FcStatus in ("ok", "review") and doc.getObject("BalPost").FcStatus == "ok" and doc.getObject("BalBolt").FcStatus == "ok")

    # ------------------------------------------------------------ second export after the edits
    pdf2, dxf2 = WORK / "assy_after.pdf", WORK / "assy_after.dxf"
    r = ok("export PDF after edits", run(facade, "DRAWING.EXPORT.PDF", sheet=sheet, path=str(pdf2)))
    t = PDF.extract_texts(str(pdf2))
    check("PDF after edits: page count 1; BOM shows Bolt 9, Total 18, no Pin row",
          PDF.inspect_pdf(str(pdf2))["page_count"] == 1 and "9" in t and "18" in t and "Pin" not in t, str([x for x in t if len(x) < 8])[:200])
    check("PDF after edits: dangling annotations print DANGLING / ?", any(x.startswith("DANGLING") for x in t) and "?" in t, str([x for x in t if "DANGL" in x]))
    # BUG-710 fixed (A9): the stretched Post edge is MOVED, so DimPost stays ok and prints its new value 60; were it under
    # review it would print REVIEW.  Either way the PDF never shows the stale 40.
    post_review = doc.getObject("DimPost").FcStatus == "review"
    check("PDF after edits: the Post dimension prints its current value (60) or REVIEW, never a stale 40",
          (any(x.startswith("REVIEW") for x in t) if post_review else printed(t, "60", "+0.1", "-0.05"))
          and not printed(t, "40", "+0.1", "-0.05"), str([x for x in t if "REVIEW" in x or "+0.1" in x]))
    ok("export DXF after edits", run(facade, "DRAWING.EXPORT.DXF", sheet=sheet, path=str(dxf2)))
    info = DXF.inspect_dxf(str(dxf2))
    check("DXF after edits reopened: Total 18, Bolt 9, no Pin, DANGLING flagged", "18" in info["texts"] and "9" in info["texts"] and "Pin" not in info["texts"]
          and any(x.startswith("DANGLING") for x in info["texts"]) and len(dxf_parse.parse_dxf(dxf2.read_bytes()).prims) > 0, str([x for x in info["texts"] if len(x) < 10])[:200])

    # ------------------------------------------------------------ the model never changed (except by the declared edits)
    after = model_state(doc, PARTS)
    check("drawing steps never touched the model: Base/Bolt/Cap/Pin unchanged", all(after[n] == before[n] for n in ("Base", "Bolt", "Cap", "Pin")))
    check("only the Post edit changed Post (volume x1.5)", abs(after["Post"][0] / before["Post"][0] - 1.5) < 1e-9)

    # ------------------------------------------------------------ undo of a drawing op removes only its objects
    count = doc.UndoCount
    ok("undo the DXF/PDF-free state: one more section then undo", run(facade, "DRAWING.VIEW.SECTION", base="Front", axis="y", side="+", offset=MM(40), name="SecY"))
    ok("undo it", run(facade, "DOC.HISTORY.UNDO"))
    check("undo removed the section only", doc.getObject("SecY") is None and doc.getObject("Front") is not None and doc.getObject("BOM") is not None)
    FoamApp.closeDocument(doc.Name)


try:
    main()
except Exception as exc:  # a crash is a failure, not a silent skip
    import traceback
    traceback.print_exc()
    check("q12 check did not raise", False, repr(exc))

print("numbers: %s" % json.dumps(numbers), flush=True)
print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
if failed:
    raise SystemExit(1)
