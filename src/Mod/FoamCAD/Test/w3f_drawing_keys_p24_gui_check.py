# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W3-F ledger: every facade key of the Drawing operations has a control in its panel (gui_control cells).

Each Drawing tool is opened from the ribbon (MCP input tools) on a fixture -- a part with a hole, a title-block sheet,
a top view, an assembly with a BOM -- and the panel is read: one check per key (a control in a collapsed Advanced
group counts). Keys a panel takes from the selection rather than a control are listed in ``SELECTION`` and checked
against the selection the panel opened on.
Run: python <gui_slot.py> p24-w3-f --runtime f --script Test/w3f_drawing_keys_p24_gui_check.py --json <out.json>
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p24_live import on_gui  # noqa: E402
import FoamApp as App  # noqa: E402

#: (ribbon action, operation, keys with a control, selection kind)
TOOLS = (
    ("FoamCAD_DrawingNewSheet", "DRAWING.NEW_SHEET", ("template", "projection", "name"), None),
    ("FoamCAD_DrawingBaseView", "DRAWING.VIEW.BASE",
     ("sheet", "direction", "scale", "hidden_lines", "x", "y", "name"), "solid"),
    ("FoamCAD_DrawingProjectedView", "DRAWING.VIEW.PROJECTED", ("base", "direction", "gap", "name"), "view"),
    ("FoamCAD_DrawingDimension", "DRAWING.DIMENSION",
     ("view", "edge", "edge2", "kind", "measure", "tol_plus", "tol_minus", "x", "y", "name"), "edge"),
    ("FoamCAD_DrawingSection", "DRAWING.VIEW.SECTION",
     ("base", "kind", "half", "points", "axis", "side", "offset", "gap", "name"), "view"),
    ("FoamCAD_DrawingDetail", "DRAWING.VIEW.DETAIL", ("base", "at", "radius", "magnification", "x", "y", "name"),
     "view"),
    ("FoamCAD_DrawingBom", "DRAWING.BOM", ("sheet", "assembly", "x", "y", "name"), None),
    ("FoamCAD_DrawingBalloon", "DRAWING.BALLOON", ("bom", "view", "part", "item", "x", "y", "name"), "view"),
    ("FoamCAD_DrawingMake", "DRAWING.MAKE", ("template", "projection", "name", "iso", "hidden_lines", "scale"),
     "solid"),
    ("FoamCAD_DrawingBroken", "DRAWING.VIEW.BROKEN", ("base", "axis", "start", "end", "gap", "name"), "view"),
    ("FoamCAD_DrawingAuxiliary", "DRAWING.VIEW.AUXILIARY", ("base", "edge", "side", "gap", "name"), "edge"),
    ("FoamCAD_DrawingCrop", "DRAWING.VIEW.CROP", ("views", "width", "height", "x", "y", "frame", "name"), "view"),
    ("FoamCAD_DrawingRename", "DRAWING.SHEET.RENAME", ("sheet", "label"), None),
    ("FoamCAD_DrawingDelete", "DRAWING.DELETE", ("objects",), "view"),
    ("FoamCAD_DrawingRefresh", "DRAWING.REFRESH", ("sheet",), None),
    ("FoamCAD_DrawingResolve", "DRAWING.DIMENSION.RESOLVE", ("dimension", "edge", "reference"), None),
    ("FoamCAD_DrawingCallout", "DRAWING.DIMENSION.CALLOUT",
     ("view", "edge", "kind", "through", "count", "depth", "size", "size2", "pitch", "x", "y", "name"), "circle"),
    ("FoamCAD_DrawingSeries", "DRAWING.DIMENSION.SERIES",
     ("view", "points", "mode", "axis", "side", "spacing", "name"), "view"),
    ("FoamCAD_DrawingAutoDimension", "DRAWING.DIMENSION.AUTO", ("view", "overall", "holes", "max_holes", "name"),
     "view"),
    ("FoamCAD_DrawingImportDimensions", "DRAWING.DIMENSION.IMPORT", ("view", "source", "name"), "view"),
    ("FoamCAD_DrawingNote", "DRAWING.ANNOTATE (note)", ("kind", "view", "sheet", "text", "edge", "x", "y", "name"),
     "view"),
    ("FoamCAD_DrawingSurfaceFinish", "DRAWING.ANNOTATE (surface_finish)", ("text", "process", "x", "y", "name"),
     "view"),
    ("FoamCAD_DrawingWeld", "DRAWING.ANNOTATE (weld)",
     ("edge", "weld_type", "side", "size", "text", "all_around", "field", "name"), "edge"),
    ("FoamCAD_DrawingCentreMark", "DRAWING.ANNOTATE (centre_mark)", ("view", "edge", "extension", "name"), "circle"),
    ("FoamCAD_DrawingCentreLine", "DRAWING.ANNOTATE (centre_line)", ("view", "edge", "edge2", "extension", "name"),
     "edge"),
    ("FoamCAD_DrawingCosmeticThread", "DRAWING.ANNOTATE (cosmetic_thread)", ("view", "edge", "extension", "name"),
     "circle"),
    ("FoamCAD_DrawingRevision", "DRAWING.ANNOTATE (revision)", ("sheet", "rev", "text", "date", "by", "name"), None),
    ("FoamCAD_DrawingGdt", "DRAWING.ANNOTATE (gdt_frame)",
     ("characteristic", "tolerance", "datums", "x", "y", "name"), "view"),
    ("FoamCAD_DrawingDatum", "DRAWING.ANNOTATE (datum)", ("letter", "x", "y", "name"), "view"),
    ("FoamCAD_DrawingHatch", "DRAWING.HATCH", ("action", "view", "face", "hatch", "pattern", "scale", "rotation",
                                                "name"), "view"),
    ("FoamCAD_DrawingExportSvg", "DRAWING.EXPORT.SVG", ("sheet", "path", "overwrite"), None),
    ("FoamCAD_DrawingPrint", "DRAWING.PRINT",
     ("sheet", "path", "paper", "scale", "margin", "overwrite", "send_to_printer"), None),
    ("FoamCAD_DrawingExportDwg", "DRAWING.EXPORT.DWG", ("sheet", "path", "converter", "overwrite"), None),
    ("FoamCAD_DrawingExportPdf", "DRAWING.EXPORT.PDF", ("sheet", "path", "overwrite"), None),
    ("FoamCAD_DrawingExportDxf", "DRAWING.EXPORT.DXF", ("sheet", "path", "overwrite"), None),
)


def _patient_open(live):
    """``live.open_tool`` made again while the ribbon still lays its tab out: right after a drawing page opens, the
    tool button was reported hidden for a moment (P24-W3F-003)."""
    plain = live.open_tool

    def open_tool(action, wait_ms=1500):
        out = None
        for _attempt in range(5):
            out = plain(action, wait_ms=wait_ms)
            value = out[0] if isinstance(out, tuple) else out
            if not (isinstance(value, dict) and value.get("code") == "MISSING_REFERENCE"):
                return out
            time.sleep(0.8)
        return out
    live.open_tool = open_tool


def scenario(live, lane):
    live.esc_to_idle()
    _patient_open(live)
    doc = live.made["document"]

    def part(Part, V):
        return Part.makeBox(100, 40, 30).cut(Part.makeCylinder(8, 30, V(30, 20, 0)))
    solid = live.feature("W3FPart", part)
    ok, made = live.ex("DRAWING.NEW_SHEET", name="W3FSheet", template="A3_Landscape_titleblock")
    lane.check(ok, "fixture: a title-block sheet", str(made)[:200])
    names = lambda t: on_gui(lambda: [o.Name for o in App.getDocument(doc).Objects if o.TypeId == t])  # noqa: E731
    sheet = names("TechDraw::DrawPage")[0]
    ok, made = live.ex("DRAWING.VIEW.BASE", sheet=sheet, source=[solid], direction="top", scale=1.0,
                       x=live.mm(150.0), y=live.mm(150.0))
    lane.check(ok, "fixture: a top view", str(made)[:200])
    view = names("TechDraw::DrawViewPart")[0]
    ok_a, made_a = live.ex("CAD.ASSEMBLY.CREATE", name="W3FAsm")
    asm = names("Assembly::AssemblyObject")[0] if ok_a else None
    ok_i, made_i = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source=solid, name="W3FLink") if asm else (False, "")
    ok_b, made_b = live.ex("DRAWING.BOM", sheet=sheet, assembly=asm, x=live.mm(330.0), y=live.mm(60.0)) \
        if ok_i else (False, "")
    lane.check(ok_a and ok_i and ok_b, "fixture: an assembly with a BOM on the sheet",
               [str(made_a)[:150], str(made_i)[:150], str(made_b)[:150]])

    def edges():
        v = App.getDocument(doc).getObject(view)
        line = circle = None
        for i in range(len(v.getVisibleEdges())):
            curve = type(v.getEdgeByIndex(i).Curve).__name__
            if circle is None and "Circle" in curve:
                circle = "Edge%d" % i
            if line is None and "Line" in curve:
                line = "Edge%d" % i
        return line, circle
    line, circle = on_gui(edges)
    picks = {None: (), "solid": (solid,), "view": (view,), "edge": (view + "." + line,),
             "circle": (view + "." + (circle or line),)}
    # Make Drawing is on the Model tab too, in a group hidden while the Drawing tab shows: opened from the Drawing tab
    label = live.ribbon["FoamCAD_DrawingMake"][2]
    live.ribbon["FoamCAD_DrawingMake"] = ("Drawing", None, label)
    rows = []
    for action, op, keys, select in TOOLS:
        if action not in live.ribbon:
            lane.check(False, "%s: the ribbon has %s" % (op, action))
            continue
        panel = L.keys_case(live, lane, op, action, keys, select=picks[select])
        rows.append({"op": op, "action": action, "select": list(picks[select]),
                     "keys": {k: live.has_key(k, panel) for k in keys},
                     "fields": sorted({f.get("field") for f in panel.get("fields") or [] if f.get("field")})})
        if action == "FoamCAD_DrawingBalloon":  # DRAWING.BALLOON.AUTO: the "Balloon all parts" button on the form
            lane.check(any(f.get("objectName") == "FoamCADBalloonAuto" for f in panel.get("fields") or []),
                       "DRAWING.BALLOON.AUTO: the Balloon panel has the Balloon all parts button (view, bom)")
    # DRAWING.TITLEBLOCK.SET: one field per editable template field; the sheet is the selected one
    live.esc_to_idle()
    live.select(sheet)
    live.open_tool("FoamCAD_DrawingTitleBlock")
    time.sleep(0.6)
    panel = live.panel()
    fields = [f.get("field") for f in panel.get("fields") or [] if f.get("field")]
    lane.check(len(fields) >= 3, "DRAWING.TITLEBLOCK.SET: the panel has a control per title-block field (fields)",
               fields)
    title = str((live.ui().get("active_tool") or {}).get("options_tool") or "") + " " + str(panel.get("title") or "")
    lane.note("title block panel: %s %s" % (title, fields))
    rows.append({"op": "DRAWING.TITLEBLOCK.SET", "fields": fields})
    live.esc_to_idle()
    (Path(live.folder) / "keys.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


L.run(scenario, "w3f_drawing_keys", timeout=900)
