# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-23 (drawing half): an assembly drawing built through the Drawing panels, a model change, update,
PDF/DXF export, Save-As elsewhere and reopen.

Run with ``Distribution/gui_evidence.py --script Test/w4_n923_draw_gui_check.py``. The oracle is declared in
``Plan/artifacts/plan015-W4-20261024/N9-23/ORACLE.md`` before the run. The exported files are read afterwards by
``w4_n923_reader.py`` in a separate Python (ezdxf, PyMuPDF, zipfile); nothing in this script reads them back.
Routes: GUI = QTest events on real widgets; SETUP = facade call (fixture, model edit, fallback); READ = in-session.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from w4_n923_common import EVIDENCE, Kit, Recorder
    from Gui.commands import invoke
    from foamcad.facade import Quantity
    import q12_assembly_fixture as FIX

    rec = Recorder("draw")
    g = Kit()
    Q = g.Q
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    exports = EVIDENCE / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    docs = EVIDENCE / "docs"
    docs.mkdir(parents=True, exist_ok=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, getattr(result, "message", "no result")))
        return result

    def notice():
        from Gui import statusbar
        return statusbar._LAST_NOTICE[0] or ""

    doc = FoamApp.newDocument("N923Draw")
    FoamApp.setActiveDocument(doc.Name)
    g.FoamGui.setActiveDocument(doc.Name)
    g.settle()
    doc.saveAs(str(docs / "n923_draw.FCStd"))

    # ------------------------------------------------------------------ option dock helpers
    def option_dock():
        return g.window.findChild(g.QtWidgets.QDockWidget, "FoamCADOptions")

    def field(name):
        return option_dock()._foamcad_fields[name][0]

    def status():
        label = g.window.findChild(g.QtWidgets.QLabel, "FoamCADOptionsStatus")
        return label.text() if label is not None else ""

    def done():
        g.click(option_dock()._foamcad_apply_button, 500)
        g.settle()

    def open_panel(command):
        how = g.press_ribbon(command)
        g.pump(300)
        return how if option_dock() is not None and option_dock().isVisible() else None

    def names():
        return [o.Name for o in doc.Objects]

    def new_since(before, type_id=None):
        return [o for o in doc.Objects if o.Name not in before and (type_id is None or o.TypeId == type_id)]

    def views():
        return [o for o in doc.Objects if o.TypeId.startswith("TechDraw::DrawView") and hasattr(o, "Source")
                and o.TypeId in ("TechDraw::DrawViewPart", "TechDraw::DrawViewSection", "TechDraw::DrawViewDetail")]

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

    def bom_rows(view_name):
        return {r["source_object"]: r["quantity"] for r in json.loads(doc.getObject(view_name).FcBomRows)}

    def export(command, sheet, path):
        how = open_panel(command)
        if how is None:
            return False, "panel did not open"
        g.pick_combo(field("sheet"), sheet)
        g.type_into(field("path"), str(path))
        if Path(path).exists():
            Path(path).unlink()
        done()
        return Path(path).exists() and Path(path).stat().st_size > 0, status() or notice()

    # ================================================================== fixture (SETUP)
    asm, links = FIX.build(None, mm, lambda facade, op, **kw: run(op, **kw))
    g.settle()
    rec.step("B0 fixture: 20 occurrences of 5 parts", "SETUP facade", "Base 1, Post 4, Cap 4, Bolt 8, Pin 3 = 20",
             {k: len(v) for k, v in links.items()} == FIX.QUANTITIES and sum(len(v) for v in links.values()) == 20,
             str({k: len(v) for k, v in links.items()}))
    model_before = {n: (round(doc.getObject(n).Shape.Volume, 6)) for n in FIX.QUANTITIES}

    # ================================================================== B1 sheet
    before = set(names())
    how = open_panel("FoamCAD_DrawingNewSheet")
    ok_panel = how is not None
    if ok_panel:
        g.type_into(field("name"), "Assy")
        template = field("template").currentText()
        done()
    sheets = new_since(before, "TechDraw::DrawPage")
    rec.step("B1 New Drawing Sheet panel makes sheet Assy", "GUI ribbon + typed name + Done; READ",
             "one TechDraw page named Assy, A3 landscape template",
             ok_panel and len(sheets) == 1 and sheets[0].Name == "Assy" and "A3" in template,
             "%s template=%s" % ([s.Name for s in sheets], template if ok_panel else ""))
    sheet = "Assy"

    # ================================================================== B2 base view of the assembly from the panel
    before = set(names())
    g.FoamGui.Selection.clearSelection()
    g.FoamGui.Selection.addSelection(doc.Name, asm)
    how = open_panel("FoamCAD_DrawingBaseView")
    gui_view = None
    detail = "panel did not open"
    if how is not None:
        g.pick_combo(field("direction"), "front")
        g.pick_combo(field("scale"), "1:2")
        done()
        made = new_since(before, "TechDraw::DrawViewPart")
        gui_view = made[0] if made else None
        detail = "views=%s status=%r" % ([m.Name for m in made], status()[:120])
    assoc = (gui_view is not None and getattr(gui_view, "FcAssembly", "") == asm and len(gui_view.Source) == FIX.TOTAL)
    gui_view_name = gui_view.Name if gui_view is not None else None
    if gui_view is not None:
        detail += " FcAssembly=%r sources=%d %s drawn=%s" % (
            getattr(gui_view, "FcAssembly", None), len(gui_view.Source),
            [getattr(x, "Name", x) for x in gui_view.Source][:3], size_of(gui_view))
    rec.step("B2 Base View panel with the assembly selected draws a view that follows the assembly",
             "GUI ribbon + keyboard combo picks + Done; assembly picked by API selection (L3); READ",
             "view with FcAssembly=%s and 20 drawn occurrences (plan: assembly drawings follow the assembly)" % asm,
             assoc, detail)
    kept_gui = gui_view_name if (gui_view is not None and not assoc) else None
    if kept_gui:
        edges_gui0 = len(gui_view.getVisibleEdges())
        rec.note("kept the unassociated GUI view %s to see whether it follows later changes" % kept_gui)
    if assoc:
        front = gui_view.Name
    else:
        run("DRAWING.VIEW.BASE", sheet=sheet, assembly=asm, direction="front", scale=0.5, name="Front")
        front = "Front"
        rec.note("continuing with the facade base view 'Front' (SETUP, declared)")
    g.settle()
    fv = doc.getObject(front)
    w, h = size_of(fv)
    rec.step("B2b Front view extents at 1:2", "READ", "120 x 54 model mm -> 60 x 27 sheet mm",
             abs(w - 60) < 0.01 and abs(h - 27) < 0.01 and abs(fv.Scale - 0.5) < 1e-9, "%s x %s scale %s" % (w, h, fv.Scale))

    edges_front0 = len(doc.getObject(front).getVisibleEdges())

    # ================================================================== B3 projected top view
    before = set(names())
    how = open_panel("FoamCAD_DrawingProjectedView")
    picked3 = None
    if how is not None:
        picked3 = (g.pick_combo(field("base"), front), g.pick_combo(field("direction"), "top"),
                   field("base").currentText(), field("direction").currentText())
        done()
        status3 = status()
        # BUG-4420: since BUG-4262 a drawing commit waits in the job queue while TechDraw still draws a view of the
        # document (at most drawing_ready.HOLD_LIMIT_S); wait for the new view rather than reading it at once
        g.wait(lambda: bool(new_since(before, "TechDraw::DrawViewPart")), 130.0)
    top = new_since(before, "TechDraw::DrawViewPart")
    rec.step("B3 Projected View panel adds the top view", "GUI ribbon + Done; READ",
             "one new view that follows the same assembly", how is not None and len(top) == 1
             and getattr(top[0], "FcAssembly", "") == asm, "%s %s opened=%s picked=%s status=%r notice=%r" % (
                 [t.Name for t in top], [getattr(t, "FcAssembly", None) for t in top], how is not None, picked3,
                 (status3 if how is not None else "")[:120], notice()[:160]))

    # ================================================================== B4 section z=30 from below
    before = set(names())
    how = open_panel("FoamCAD_DrawingSection")
    if how is not None:
        g.pick_combo(field("base"), front)
        g.pick_combo(field("axis"), "z")
        g.pick_combo(field("side"), "-")
        if not field("use_offset").isChecked():
            g.click(field("use_offset"))
        g.type_into(field("offset"), "30")
        done()
    sec = new_since(before, "TechDraw::DrawViewSection")
    sw, sh = size_of(sec[0]) if sec else (0, 0)
    rec.step("B4 Section panel: plane z=30 looking from below keeps posts and caps",
             "GUI ribbon + typed offset + Done; READ", "96 x 56 model mm = 48 x 28 sheet mm at 1:2",
             how is not None and len(sec) == 1 and abs(sw - 48) < 0.01 and abs(sh - 28) < 0.01,
             "%s %s x %s status=%r" % ([s.Name for s in sec], sw, sh, status()[:80]))

    # ================================================================== B5 detail of the first cap
    cap = doc.getObject(links["Cap"][0])
    bb = cap.Shape.BoundBox
    before = set(names())
    how = open_panel("FoamCAD_DrawingDetail")
    if how is not None:
        g.pick_combo(field("base"), front)
        g.type_into(field("at_x"), "%.4f" % bb.Center.x)
        g.type_into(field("at_y"), "%.4f" % bb.Center.y)
        g.type_into(field("at_z"), "%.4f" % bb.Center.z)
        g.type_into(field("radius"), "15")
        done()
    det = new_since(before, "TechDraw::DrawViewDetail")
    if det:  # G-N923-DRAW: TechDraw may draw the detail's lines after Done returns; give it time before reading them
        g.wait(lambda: len(det[0].getVisibleEdges()) > 0, 15.0)
    rec.step("B5 Detail panel magnifies the first cap 4x", "GUI ribbon + typed centre/radius + Done; READ",
             "detail view with scale 4 x 0.5 = 2.0 and geometry", how is not None and len(det) == 1
             and abs(det[0].Scale - 2.0) < 1e-9 and len(det[0].getVisibleEdges()) > 0,
             "%s scale=%s" % ([d.Name for d in det], det[0].Scale if det else None))

    # ================================================================== B6 dimensions with tolerances
    post1, base1, pin1 = (doc.getObject(links[n][0]) for n in ("Post", "Base", "Pin"))
    e_post = find_edge(post1, "Line", length=40.0, direction=(0, 0, 1))
    e_base = find_edge(base1, "Line", length=120.0, direction=(1, 0, 0))
    e_pin = find_edge(pin1, "Circle", radius=1.5)
    rec.step("B6.0 edges for the dimensions found by geometry", "READ", "post 40 line, base 120 line, pin r1.5 circle",
             all((e_post, e_base, e_pin)), "%s %s %s" % (e_post, e_base, e_pin))

    def dimension(obj, edge, kind, plus=None, minus=None, keep=False):
        before = set(names())
        # G-N923-DRAW: Edge is a pick field (PLAN-021 A5-20, a read-only box filled by a pick); typing into it does
        # nothing. Pick the model edge first (API selection, L3), as a user selects it before pressing the tool.
        g.FoamGui.Selection.clearSelection()
        g.FoamGui.Selection.addSelection(doc.Name, obj.Name, edge)
        g.settle()
        how = open_panel("FoamCAD_DrawingDimension")
        if how is None:
            return None, "panel did not open"
        g.pick_combo(field("view"), front)
        picked = field("edge").text()
        if picked != "%s.%s" % (obj.Name, edge):
            rec.note("the Edge box read %r for the picked %s.%s" % (picked, obj.Name, edge))
        g.pick_combo(field("kind"), kind)
        if plus is not None:
            g.type_into(field("tol_plus"), str(plus))
        if minus is not None:
            g.type_into(field("tol_minus"), str(minus))
        if keep:
            option_dock()._foamcad_keep_box.setChecked(True)  # Keep tool open, unticked since OD-1 (owner 2026-12-19)
        done()
        made = new_since(before, "TechDraw::DrawViewDimension")
        return (made[0] if made else None), status()

    dim_post, msg = dimension(post1, e_post, "auto", 0.1, 0.05)
    dim_base, msg2 = dimension(base1, e_base, "auto", 0.1, 0.1)
    dim_pin, msg3 = dimension(pin1, e_pin, "auto", keep=True)
    rec.step("B6.1 Post height dimension 40 with +0.1/-0.05", "GUI panel typed edge/tolerances + Done; READ",
             "value 40, asymmetric tolerance +0.1/-0.05",
             dim_post is not None and abs(dim_post.getRawValue() - 40.0) < 1e-6 and not dim_post.EqualTolerance
             and abs(dim_post.OverTolerance.Value - 0.1) < 1e-9 and abs(dim_post.UnderTolerance.Value + 0.05) < 1e-9,
             "%s | %s" % (None if dim_post is None else (dim_post.getRawValue(), dim_post.OverTolerance, dim_post.UnderTolerance), msg))
    rec.step("B6.2 Base length dimension 120 with +-0.1", "GUI panel; READ", "value 120, symmetric 0.1",
             dim_base is not None and abs(dim_base.getRawValue() - 120.0) < 1e-6 and dim_base.EqualTolerance
             and abs(dim_base.OverTolerance.Value - 0.1) < 1e-9, "%s | %s" % (None if dim_base is None else dim_base.getRawValue(), msg2))
    rec.step("B6.3 Pin diameter dimension 3", "GUI panel; READ", "value 3 (diameter of r=1.5)",
             dim_pin is not None and abs(dim_pin.getRawValue() - 3.0) < 1e-6,
             "%s | %s" % (None if dim_pin is None else dim_pin.getRawValue(), msg3))

    # ================================================================== B6.4 next sheet pick after Done (BUG-4424)
    # R24 owed this by hand: the panel stays open after B6.3's Done (Keep tool open), the dimensioned edge must not
    # come back into the Edge box, and the next edge picked on the sheet is the one dimensioned. The pick is the
    # Front view's drawing of the Base's 10 mm left side (a model line, so the sheet pick maps to a model edge; a
    # cylinder outline would be refused, BUG-4259). Undone afterwards so B12c/B13 still see three dimensions.
    from foamcad.drawing import sheet_refs
    fv = doc.getObject(front)
    target = None
    for index in range(len(fv.getVisibleEdges())):
        try:
            ref = sheet_refs.resolve(fv, "Edge", index)
        except Exception:  # noqa: BLE001 - a silhouette or an edge of another part
            continue
        src, sub = ref.split(".", 1)
        if src == base1.Name:
            model_edge = base1.Shape.getElement(sub)
            if type(model_edge.Curve).__name__ == "Line" and abs(model_edge.Length - 10.0) < 1e-6:
                target = (index, ref)
                break
    dock = option_dock()
    kept = bool(dock is not None and dock.isVisible() and "edge" in getattr(dock, "_foamcad_fields", {}))
    g.pump(1000)  # BUG-4424: the form's 200 ms selection poll runs several times before the next pick
    left = field("edge").text() if kept else None
    before = set(names())
    boxed, dim_next, msg4 = None, None, ""
    if kept and target is not None:
        g.FoamGui.Selection.clearSelection()
        g.FoamGui.Selection.addSelection(doc.Name, front, "Edge%d" % target[0])  # the sheet click's selection
        g.pump(500)
        boxed = field("edge").text()
        done()
        made = new_since(before, "TechDraw::DrawViewDimension")
        dim_next, msg4 = (made[0] if made else None), status()
    refs = [(o.Name, s) for o, s in dim_next.References3D] if dim_next is not None else []
    rec.step("B6.4 with the panel kept open after Done, the next sheet pick is the edge dimensioned (BUG-4424)",
             "GUI panel kept open; sheet pick %s.Edge%s (draws %s) as selection; Done; READ" % (
                 front, target[0] if target else None, target[1] if target else None),
             "Edge box empty 1 s after Done; the pick fills it; one new dimension 10 on the Base",
             kept and target is not None and left == "" and boxed in ("%s.Edge%d" % (front, target[0]), target[1])
             and dim_next is not None and abs(dim_next.getRawValue() - 10.0) < 1e-6
             and [r[0] for r in refs] == [base1.Name],
             "kept=%s target=%s left=%r boxed=%r dim=%s refs=%s | %s" % (
                 kept, target, left, boxed, None if dim_next is None else round(dim_next.getRawValue(), 6), refs,
                 msg4[:120]))
    if dim_next is not None:
        next_name = dim_next.Name
        option_dock()._foamcad_close()
        g.settle()
        g.FoamGui.runCommand("Std_Undo")
        g.settle()
        g.wait(lambda: doc.getObject(next_name) is None, 10.0)
    rec.step("B6.5 Undo removes that dimension; the three B6 dimensions stay", "Std_Undo; READ",
             "three DrawViewDimension objects (post, base, pin)",
             sorted(o.Name for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDimension")
             == sorted(d.Name for d in (dim_post, dim_base, dim_pin) if d is not None),
             str([o.Name for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDimension"]))

    # ================================================================== B7 BOM, B8 balloons
    before = set(names())
    how = open_panel("FoamCAD_DrawingBom")
    if how is not None:
        done()
    boms = [o for o in doc.Objects if "FcBomRows" in o.PropertiesList]
    bom_name = boms[0].Name if boms else None
    rows = bom_rows(bom_name) if bom_name else {}
    rec.step("B7 BOM panel adds the table with the repeated-part quantities", "GUI ribbon + Done; READ rows",
             "Base 1, Bolt 8, Cap 4, Pin 3, Post 4, total 20",
             how is not None and rows == FIX.QUANTITIES and doc.getObject(bom_name).FcBomTotal == "20",
             "%s total=%s" % (rows, doc.getObject(bom_name).FcBomTotal if bom_name else None))

    def balloon(part):
        before = set(names())
        how = open_panel("FoamCAD_DrawingBalloon")
        if how is None:
            return None
        g.pick_combo(field("view"), front)
        g.type_into(field("part"), part)
        done()
        made = new_since(before, "TechDraw::DrawViewBalloon")
        return made[0] if made else None

    bal_post, bal_bolt = balloon("Post"), balloon("Bolt")
    rec.step("B8 Balloon panel: Post shows item 5, Bolt item 2", "GUI ribbon + typed part + Done; READ",
             "balloon text 5 and 2", bal_post is not None and bal_bolt is not None and bal_post.Text == "5" and bal_bolt.Text == "2",
             "%s %s" % (None if bal_post is None else bal_post.Text, None if bal_bolt is None else bal_bolt.Text))

    # ================================================================== probe sheet (1:1 front view for the geometry oracle)
    before = set(names())
    how = open_panel("FoamCAD_DrawingNewSheet")
    if how is not None:
        g.type_into(field("name"), "Probe")
        done()
    probe_sheet = "Probe" if doc.getObject("Probe") is not None else None
    rec.step("B9 New sheet Probe", "GUI ribbon + typed name + Done; READ", "TechDraw page Probe", probe_sheet is not None,
             str([o.Name for o in new_since(before, "TechDraw::DrawPage")]))
    probe_view = None
    if probe_sheet:
        before = set(names())
        g.FoamGui.Selection.clearSelection()
        g.FoamGui.Selection.addSelection(doc.Name, asm)
        how = open_panel("FoamCAD_DrawingBaseView")
        if how is not None:
            g.pick_combo(field("sheet"), "Probe")
            g.pick_combo(field("direction"), "front")
            g.pick_combo(field("scale"), "1:1")
            done()
        made = new_since(before, "TechDraw::DrawViewPart")
        if made and getattr(made[0], "FcAssembly", "") == asm:
            probe_view = made[0].Name
        else:
            if made:
                g.ctrl(doc, Q.Key_Z)
            run("DRAWING.VIEW.BASE", sheet="Probe", assembly=asm, direction="front", scale=1.0, name="ProbeFront")
            probe_view = "ProbeFront"
        w, h = size_of(doc.getObject(probe_view))
        rec.step("B9b Probe front view 1:1 extents", "READ", "120 x 54 sheet mm", abs(w - 120) < 0.01 and abs(h - 54) < 0.01,
                 "%s x %s via %s" % (w, h, probe_view))

    # ================================================================== B10 first export set
    results = {}
    for label, command, sheet_name, fname in (
            ("assy_pdf", "FoamCAD_DrawingExportPdf", "Assy", "pre_assy.pdf"),
            ("assy_dxf", "FoamCAD_DrawingExportDxf", "Assy", "pre_assy.dxf"),
            ("probe_pdf", "FoamCAD_DrawingExportPdf", "Probe", "pre_probe.pdf"),
            ("probe_dxf", "FoamCAD_DrawingExportDxf", "Probe", "pre_probe.dxf")):
        results[label] = export(command, sheet_name, exports / fname)
    rec.step("B10 export PDF and DXF of both sheets before the model change", "GUI export panels (typed path, Done); files read later by w4_n923_reader.py",
             "four non-empty files written", all(v[0] for v in results.values()), str(results))

    # ================================================================== B11 model change and update
    undo_before = doc.UndoCount
    run("CAD.FEATURE.SET", object="Post", property="Height", value=mm(60))
    g.settle()
    rec.step("B11 model change Post.Height 40 -> 60", "SETUP facade", "Post volume x1.5",
             abs(doc.getObject("Post").Shape.Volume / model_before["Post"] - 1.5) < 1e-9, "")
    # The recompute observer updates the drawing; the Refresh Drawing panel is the user's explicit check.
    how = open_panel("FoamCAD_DrawingRefresh")
    if how is not None:
        done()
    notice_text = notice()
    fv = doc.getObject(front)
    w, h = size_of(fv)
    rec.step("B11b front view grew to 70 model mm high", "READ", "60 x 35 sheet mm at 1:2", abs(w - 60) < 0.01 and abs(h - 35) < 0.01,
             "%s x %s" % (w, h))
    rec.step("B11c Post dimension follows to 60 and keeps its tolerance", "READ",
             "value 60, +0.1/-0.05, status ok", dim_post.getRawValue() > 59.999999 and abs(dim_post.getRawValue() - 60.0) < 1e-6
             and abs(dim_post.OverTolerance.Value - 0.1) < 1e-9 and dim_post.FcStatus in ("ok", "review"),
             "value=%s status=%s reason=%r notice=%r" % (dim_post.getRawValue(), dim_post.FcStatus, dim_post.FcReason[:60], notice_text[:100]))
    rec.step("B11d BOM unchanged after the geometry edit", "READ", "same rows, total 20", bom_rows(bom_name) == FIX.QUANTITIES
             and doc.getObject(bom_name).FcBomTotal == "20", str(bom_rows(bom_name)))
    for label, command, sheet_name, fname in (
            ("assy_pdf", "FoamCAD_DrawingExportPdf", "Assy", "edit_assy.pdf"),
            ("assy_dxf", "FoamCAD_DrawingExportDxf", "Assy", "edit_assy.dxf"),
            ("probe_pdf", "FoamCAD_DrawingExportPdf", "Probe", "edit_probe.pdf"),
            ("probe_dxf", "FoamCAD_DrawingExportDxf", "Probe", "edit_probe.dxf")):
        results[label + "_edit"] = export(command, sheet_name, exports / fname)
    rec.step("B11e export after the model change", "GUI export panels; files read later", "four non-empty files",
             all(results[k][0] for k in results if k.endswith("_edit")), str({k: v for k, v in results.items() if k.endswith("_edit")}))

    # ================================================================== B12 configuration NoPins applied through the Assembly dialog
    allv = [n for ns in links.values() for n in ns]
    nopins = [n for n in allv if not n.startswith("Pin")]
    run("CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="All", visible=allv)
    run("CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="NoPins", visible=nopins)
    # G-N923-DRAW: Apply configuration lists the stored names in the Options form (PLAN-021 A5-10), not a
    # QInputDialog; the list comes from a CONFIG.LIST job, so wait for the form, pick NoPins, press Done.
    rec.trace("reach: apply configuration form")
    how = "Gui.runCommand (same command the ribbon button runs)"
    g.FoamGui.runCommand("FoamCAD_AssemblyConfigApply")
    opened = g.wait(lambda: option_dock() is not None and option_dock().isVisible()
                    and "name" in option_dock()._foamcad_fields, 10.0)
    picked = None
    if opened:
        g.pick_combo(field("name"), "NoPins")
        picked = field("name").currentText()
        done()
        g.wait(lambda: all(doc.getObject(n).Visibility is False for n in links["Pin"]), 10.0)
    g.pump(500)
    hidden = [n for n in links["Pin"] if doc.getObject(n).Visibility is False]
    rec.step("B12 Apply configuration NoPins through the Assembly form", "command dispatch (%s) + Options form "
             "combo picked by key + Done; ribbon click not used" % how,
             "form offers NoPins, 3 Pin occurrences no longer shown",
             bool(opened) and picked == "NoPins" and len(hidden) == len(links["Pin"]) == 3,
             "opened=%s picked=%r hidden=%s" % (opened, picked, hidden))
    how = open_panel("FoamCAD_DrawingRefresh")
    if how is not None:
        done()
    refresh_notice = notice()
    bom2 = bom_rows(bom_name)
    dims = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDimension"]
    balloons = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewBalloon"]
    status_of = {d.Name: d.FcStatus for d in dims}
    if kept_gui:
        gv = doc.getObject(kept_gui)
        edges_front1, edges_gui1 = len(doc.getObject(front).getVisibleEdges()), len(gv.getVisibleEdges())
        rec.step("B12f the GUI-made assembly view follows the configuration like the associated view",
                 "READ visible edge counts after NoPins + Refresh Drawing",
                 "both views lose the Pin edges (counts drop); %s before=%d" % (kept_gui, edges_gui0),
                 edges_gui1 < edges_gui0, "gui view %d -> %d edges; associated view %d -> %d (FcAssembly=%r)" % (
                     edges_gui0, edges_gui1, edges_front0, edges_front1, getattr(gv, "FcAssembly", None)))
    rec.step("B12b NoPins: Pin leaves the BOM, total 17", "READ", "no Pin row, others unchanged, total 17",
             "Pin" not in bom2 and bom2.get("Post") == 4 and bom2.get("Bolt") == 8 and doc.getObject(bom_name).FcBomTotal == "17",
             "%s total=%s" % (bom2, doc.getObject(bom_name).FcBomTotal))
    rec.step("B12c Pin dimension is marked dangling and is not re-attached; Post and Base are not dangling",
             "READ", "Pin dim dangling, Pin balloon n/a, Post/Base dims ok or review",
             status_of.get(dim_pin.Name) == "dangling" and status_of.get(dim_post.Name) in ("ok", "review")
             and status_of.get(dim_base.Name) == "ok", "%s notice=%r" % (status_of, refresh_notice[:160]))
    rec.step("B12d balloons: Post follows its new item number, none dangling", "READ", "Post balloon text 4 (Cap 2, Pin gone), status ok",
             bal_post.Text == "4" and bal_post.FcStatus == "ok" and bal_bolt.FcStatus == "ok",
             "post=%s/%s bolt=%s/%s" % (bal_post.Text, bal_post.FcStatus, bal_bolt.Text, bal_bolt.FcStatus))
    for label, command, sheet_name, fname in (
            ("assy_pdf", "FoamCAD_DrawingExportPdf", "Assy", "final_assy.pdf"),
            ("assy_dxf", "FoamCAD_DrawingExportDxf", "Assy", "final_assy.dxf")):
        results[label + "_final"] = export(command, sheet_name, exports / fname)
    rec.step("B12e export after the configuration change", "GUI export panels; files read later", "two non-empty files",
             all(results[k][0] for k in results if k.endswith("_final")), str({k: v for k, v in results.items() if k.endswith("_final")}))

    # ================================================================== B13 Save-As elsewhere, reopen, update again
    moved_dir = docs / "elsewhere"
    moved_dir.mkdir(parents=True, exist_ok=True)
    moved = moved_dir / "n923_draw_moved.FCStd"
    if moved.exists():
        moved.unlink()
    doc.saveAs(str(moved))
    FoamApp.closeDocument(doc.Name)
    g.settle()
    doc = FoamApp.openDocument(str(moved))
    FoamApp.setActiveDocument(doc.Name)
    g.FoamGui.setActiveDocument(doc.Name)
    g.settle()
    dims = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDimension"]
    rec.step("B13 reopened copy keeps tolerances, dangling marks and BOM", "READ after Save-As + reopen",
             "3 dimensions, Pin dim dangling, BOM total 17, front view draws 17 occurrences",
             len(dims) == 3 and sorted(d.FcStatus for d in dims).count("dangling") == 1
             and doc.getObject(bom_name).FcBomTotal == "17" and len(doc.getObject(front).Source) == 17,
             "%s total=%s sources=%d" % ([(d.Name, d.FcStatus, str(d.OverTolerance)) for d in dims],
                                        doc.getObject(bom_name).FcBomTotal, len(doc.getObject(front).Source)))
    how = open_panel("FoamCAD_DrawingRefresh")
    if how is not None:
        done()
    rec.step("B13b Refresh Drawing after reopen reports the dangling Pin dimension", "GUI ribbon + Done; READ notice",
             "notice names the dangling item", "dangling" in notice().lower() or any(d.Name in notice() for d in dims),
             notice()[:200])
    rec.step("B13c model untouched by every drawing step (except the declared Post edit)", "READ",
             "Base/Bolt/Cap/Pin volumes unchanged, Post x1.5",
             all(abs(doc.getObject(n).Shape.Volume - model_before[n]) < 1e-6 for n in ("Base", "Bolt", "Cap", "Pin"))
             and abs(doc.getObject("Post").Shape.Volume / model_before["Post"] - 1.5) < 1e-9, "")
    if option_dock() is not None:
        option_dock()._foamcad_close()
    doc.save()
    FoamApp.closeDocument(doc.Name)
    rec.note("typed-text mismatches: %s" % g.lost)
    (EVIDENCE / "exports" / "exports_manifest.json").write_text(json.dumps(
        {k: [bool(v[0]), str(v[1])[:200]] for k, v in results.items()}, indent=1), encoding="utf-8")
    rec.dump()
    return 1 if rec.failed else 0


try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    print("[FAIL] w4_n923_draw_gui_check raised %s" % traceback.format_exc().splitlines()[-1], flush=True)
    raise
