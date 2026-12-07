# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-22 part B (Q02 + Q04): native bracket, driven through the GUI, read back after each step.

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh N9-22 gui Test/w4_n9_22_b_bracket_gui_check.py b_bracket
The oracle is declared in Plan/artifacts/plan015-W4-20261024/N9-22/ORACLE.md before the run.

Journey: Sized Rectangle sketch -> Pad -> face sketch + Pocket slot -> Hole -> linear pattern of the hole ->
corner Fillet -> Edit Dimension on the plate width (the earliest dimension) -> break the fillet and repair it with
Fix Feature -> save/reopen -> STEP export. A step that cannot be driven by GUI input is recorded as a failed step
with its repro, then the journey continues from a facade fallback (route "headless facade (fallback)") so the
later steps still meet the oracle.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import sys
import tempfile
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

import w4_n9_22_lib as L
from w4_n9_22_lib import Invalid, Q, close, mm, record, run_step, wait, wait_for

PLATE_W, PLATE_H, PLATE_T = 60.0, 40.0, 6.0
SLOT_W, SLOT_H = 20.0, 10.0
HOLE_D, HOLE_X = 6.0, 22.0
FILLET_R = 4.0
GUI = "GUI real input (ribbon click, typed fields, Done click; selection via API) + document read-back"
FALLBACK = "headless facade (fallback after the GUI step failed)"


def expected(width, holes=2, fillet=True, slot=True):
    v = width * PLATE_H * PLATE_T
    if slot:
        v -= SLOT_W * SLOT_H * PLATE_T
    v -= holes * math.pi * (HOLE_D / 2) ** 2 * PLATE_T
    if fillet:
        v -= 4 * (1 - math.pi / 4) * FILLET_R ** 2 * PLATE_T
    return v


def solid_of(doc):
    found = L.bodies(doc)
    return found[-1] if found else None


def tip_volume(doc):
    b = solid_of(doc)
    return b.Shape.Volume if b is not None else -1.0


def corner_edges(shape, width):
    out = []
    for i, e in enumerate(shape.Edges, 1):
        bb = e.BoundBox
        if (abs(bb.XLength) < 1e-6 and abs(bb.YLength) < 1e-6 and abs(bb.ZLength - PLATE_T) < 1e-6
                and abs(abs(bb.XMin) - width / 2) < 1e-6 and abs(abs(bb.YMin) - PLATE_H / 2) < 1e-6):
            out.append(i)
    return out


def sketches(doc):
    return [o for o in doc.Objects if o.TypeId == "Sketcher::SketchObject"]


def sized_rectangle_panel(width, height, plane="XY"):
    """Ribbon > Sized Rectangle, typed width/height, a real click on Create. Returns the new sketch name."""
    L.click_ribbon("FoamCAD_SketchConstrain")
    dock = L.panel_module._find_dock("FoamCADSketchConstrain")
    if dock is None or not dock.isVisible():
        raise Invalid("Sized Rectangle did not open its dock")
    L.type_number(dock._foamcad_fields["width"], width)
    L.type_number(dock._foamcad_fields["height"], height)
    create = next(b for b in dock.findChildren(QtWidgets.QPushButton) if b.text() == "Create")
    QtTest.QTest.mouseClick(create, Q.LeftButton)
    wait(500)
    text = dock._foamcad_status.text()
    return dock, text


def in_edit(doc):
    return FoamGui.getDocument(doc.Name).getInEdit() is not None


def leave_sketch(doc):
    L.close_tool()
    gd = FoamGui.getDocument(doc.Name)
    if gd.getInEdit() is not None:
        try:
            button = L.ribbon_button("Sketcher_LeaveSketch")
            QtTest.QTest.mouseClick(button, Q.LeftButton)
            wait(900)
        except Invalid:
            pass
    if gd.getInEdit() is not None:
        gd.resetEdit()
        wait(500)
        return False
    return True


def main():
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    doc = L.new_doc("W4N922Bracket")
    ctx = {}

    # ---------------------------------------------------------------- B1 plate sketch
    def b1():
        before = {o.Name for o in doc.Objects}
        dock, text = sized_rectangle_panel(PLATE_W, PLATE_H)
        new = [o for o in sketches(doc) if o.Name not in before]
        ok = len(new) == 1
        if ok:
            sk = new[0]
            bb = sk.Shape.BoundBox
            ok = (close(bb.XLength, PLATE_W) and close(bb.YLength, PLATE_H) and sk.FullyConstrained)
            ctx["plate"] = sk.Name
            ev = "sketch %s bbox %.4f x %.4f, fully constrained %s, panel says %r" % (
                sk.Name, bb.XLength, bb.YLength, sk.FullyConstrained, text)
        else:
            ev = "no new sketch; panel says %r" % text
        dock.close()
        record("B1 plate sketch 60 x 40", GUI, "one sketch, bbox 60 x 40, fully constrained", ok, ev)
        if not ok:
            raise L.Fallback()

    try:
        run_step("B1", b1)
    finally:
        if "plate" not in ctx:
            ctx["plate"] = invoke_sketch(60, 40, "PlateSk")
            record("B1 fallback", FALLBACK, "sketch exists to continue", True, ctx["plate"], "route downgraded")

    # ---------------------------------------------------------------- B2 pad
    def b2():
        L.select(doc, ctx["plate"])
        dock = L.open_tool("FoamCAD_Pad")
        L.type_number(L.field(dock, "length"), PLATE_T)
        n = L.commit(doc)
        v = tip_volume(doc)
        want = PLATE_W * PLATE_H * PLATE_T
        record("B2 pad 6 mm", GUI, "volume %.3f, one undo step" % want, close(v, want) and n == 1,
               "volume %.6f, undo steps %d, body %s" % (v, n, solid_of(doc).Name if solid_of(doc) else None))
        if not close(v, want):
            raise L.Fallback()
        ctx["pad_ok"] = True

    try:
        run_step("B2", b2)
    finally:
        if not ctx.get("pad_ok"):
            L.close_tool()
            r = _settled(L.invoke("CAD.PAD", profile=ctx["plate"], length=mm(PLATE_T), name="PlatePad", body=True))
            record("B2 fallback", FALLBACK, "pad exists", r.succeeded, r.message)

    body = solid_of(doc)

    # ---------------------------------------------------------------- B3 slot sketch on the top face + pocket
    def b3():
        top = L.face_at_z(body.Shape, PLATE_T)
        L.select(doc, (body.Name, "Face%d" % top, (-25.0, 15.0, PLATE_T)))
        before = {o.Name for o in doc.Objects}
        L.click_ribbon("FoamCAD_CreateSketch")
        wait(800)
        new = [o for o in sketches(doc) if o.Name not in before]
        if len(new) != 1 or not in_edit(doc):
            raise Invalid("face sketch not made/opened (new=%s, in edit=%s)" % ([o.Name for o in new], in_edit(doc)))
        slot = new[0]
        ctx["slot"] = slot.Name
        dock, text = sized_rectangle_panel(SLOT_W, SLOT_H)
        dock.close()
        leave_sketch(doc)
        bb = slot.Shape.BoundBox
        gp = slot.getGlobalPlacement().Base
        ok = close(bb.XLength, SLOT_W) and close(bb.YLength, SLOT_H) and abs(gp.z - PLATE_T) < 1e-6
        record("B3a slot sketch on top face", GUI,
               "20 x 10 rectangle on the plane z = 6, left edit mode", ok and not in_edit(doc),
               "sketch %s bbox %.3f x %.3f at z=%.3f, panel %r" % (slot.Name, bb.XLength, bb.YLength, gp.z, text))
        if not ok:
            raise L.Fallback()

    try:
        run_step("B3a", b3)
    finally:
        if "slot" not in ctx:
            L.close_tool()
            r = _settled(L.invoke("CAD.SKETCH.CONSTRAIN", name="SlotSk", width=mm(SLOT_W), height=mm(SLOT_H), plane="XY",
                         offset=mm(PLATE_T)))
            ctx["slot"] = r.created[0].identifier
            record("B3a fallback", FALLBACK, "slot sketch exists", r.succeeded, ctx["slot"])
        if in_edit(doc):
            leave_sketch(doc)

    def b3b():
        L.select(doc, body.Name, ctx["slot"])
        dock = L.open_tool("FoamCAD_Pocket")
        L.type_number(L.field(dock, "depth"), PLATE_T)
        n = L.commit(doc)
        v = tip_volume(doc)
        want = PLATE_W * PLATE_H * PLATE_T - SLOT_W * SLOT_H * PLATE_T
        record("B3b pocket slot through", GUI, "volume %.3f, one undo step" % want, close(v, want) and n == 1,
               "volume %.6f, undo steps %d" % (v, n))
        if not close(v, want):
            raise L.Fallback()
        ctx["pocket_ok"] = True

    try:
        run_step("B3b", b3b)
    finally:
        if not ctx.get("pocket_ok"):
            L.close_tool()
            r = _settled(L.invoke("CAD.POCKET", base=body.Name, profile=ctx["slot"], depth=mm(PLATE_T), body=body.Name))
            record("B3b fallback", FALLBACK, "pocket exists", r.succeeded, r.message)

    # ---------------------------------------------------------------- B4 hole at x = -22
    def b4():
        body_now = solid_of(doc)
        top = L.face_at_z(body_now.Shape, PLATE_T)
        L.select(doc, (body_now.Name, "Face%d" % top, (-HOLE_X, 0.0, PLATE_T)))
        dock = L.open_tool("FoamCAD_Hole")
        L.type_number(L.field(dock, "diameter"), HOLE_D)
        n = L.commit(doc)
        v = tip_volume(doc)
        want = expected(PLATE_W, holes=1, fillet=False)
        record("B4 hole d6 at x=-22", GUI, "volume %.3f, one undo step" % want, close(v, want) and n == 1,
               "volume %.6f, undo steps %d" % (v, n))
        if not close(v, want):
            raise L.Fallback()
        ctx["hole_ok"] = True

    try:
        run_step("B4", b4)
    finally:
        if not ctx.get("hole_ok"):
            L.close_tool()
            b = solid_of(doc)
            r = _settled(L.invoke("CAD.HOLE", base=b.Name, face="Face%d" % L.face_at_z(b.Shape, PLATE_T), diameter=mm(HOLE_D),
                         end_condition="through_all", position=(mm(-HOLE_X), mm(0), mm(PLATE_T)), body=b.Name))
            record("B4 fallback", FALLBACK, "hole exists", r.succeeded, r.message)

    # ---------------------------------------------------------------- B5 pattern of the hole
    def b5():
        b = solid_of(doc)
        faces = [i for i, f in enumerate(b.Shape.Faces, 1)
                 if f.Surface.__class__.__name__ == "Cylinder" and abs(f.Surface.Radius - HOLE_D / 2) < 1e-6]
        if not faces:
            raise Invalid("no hole face to pattern")
        L.select(doc, (b.Name, "Face%d" % faces[0], (-HOLE_X + HOLE_D / 2, 0.0, PLATE_T / 2)))
        dock = L.open_tool("FoamCAD_PatternLinear")
        L.tick(L.field(dock, "pattern_faces"), True)
        L.type_number(L.field(dock, "count"), 2)
        L.type_number(L.field(dock, "spacing"), 2 * HOLE_X)
        n = L.commit(doc)
        b2_ = solid_of(doc)
        v = b2_.Shape.Volume
        want = expected(PLATE_W, holes=2, fillet=False)
        cyl = L.cylinder_faces(b2_.Shape, HOLE_D / 2)
        record("B5 linear pattern of the hole, 2 x 44 mm", GUI,
               "volume %.3f, 2 hole faces, one undo step" % want, close(v, want) and cyl == 2 and n == 1,
               "volume %.6f, hole faces %d, undo steps %d, status %r" % (v, cyl, n, L.status_text()))
        if not (close(v, want) and cyl == 2):
            raise L.Fallback()
        ctx["pattern_ok"] = True

    def b5b():
        holes = [o for o in doc.Objects if o.TypeId == "PartDesign::Hole"]
        if not holes:
            raise Invalid("no Hole feature object in the tree")
        L.select(doc, holes[0].Name)
        dock = L.open_tool("FoamCAD_PatternLinear")
        names = sorted(dock._foamcad_fields)
        L.type_number(L.field(dock, "count"), 2)
        L.type_number(L.field(dock, "spacing"), 2 * HOLE_X)
        n = L.commit(doc)
        b2_ = solid_of(doc)
        v = b2_.Shape.Volume
        want = expected(PLATE_W, holes=2, fillet=False)
        cyl = L.cylinder_faces(b2_.Shape, HOLE_D / 2)
        pats = [o.TypeId for o in doc.Objects if "Pattern" in o.TypeId]
        record("B5b linear pattern with the Hole feature selected, 2 x 44 mm", GUI,
               "volume %.3f, 2 hole faces, one undo step, no extra solids" % want,
               close(v, want) and cyl == 2 and n == 1 and len(b2_.Shape.Solids) == 1,
               "volume %.6f, hole faces %d, solids %d, undo steps %d, pattern objects %s, status %r" % (
                   v, cyl, len(b2_.Shape.Solids), n, pats, L.status_text()[:160]))
        if close(v, want) and cyl == 2:
            ctx["pattern_ok"] = True

    try:
        run_step("B5", b5)
        if not ctx.get("pattern_ok"):
            run_step("B5b", b5b)
    finally:
        if not ctx.get("pattern_ok"):
            L.close_tool()
            b = solid_of(doc)
            cur = L.cylinder_faces(b.Shape, HOLE_D / 2)
            r = None
            if cur < 2:
                r = _settled(L.invoke("CAD.HOLE", base=b.Name, face="Face%d" % L.face_at_z(b.Shape, PLATE_T),
                             diameter=mm(HOLE_D), end_condition="through_all",
                             position=(mm(HOLE_X), mm(0), mm(PLATE_T)), body=b.Name))
            record("B5 fallback", FALLBACK, "two holes exist", L.cylinder_faces(solid_of(doc).Shape, 3.0) == 2,
                   r.message if r is not None else "pattern had produced extra geometry; see B5")

    # ---------------------------------------------------------------- B6 corner fillet
    def b6():
        b = solid_of(doc)
        edges = corner_edges(b.Shape, PLATE_W)
        if len(edges) != 4:
            raise Invalid("expected 4 corner edges, found %s" % edges)
        FoamGui.Selection.clearSelection()
        for e in edges:
            FoamGui.Selection.addSelection(doc.Name, b.Name, "Edge%d" % e)
        L.pump(10)
        dock = L.open_tool("FoamCAD_Fillet")
        L.type_number(L.field(dock, "radius"), FILLET_R)
        n = L.commit(doc)
        fillet = [o for o in doc.Objects if o.TypeId == "PartDesign::Fillet"]
        v = tip_volume(doc)
        want = expected(PLATE_W)
        ctx["fillet"] = fillet[-1].Name if fillet else None
        record("B6 fillet r4 on four corners", GUI, "volume %.3f, one valid solid, one undo step" % want,
               close(v, want, 1e-5) and n == 1 and solid_of(doc).Shape.isValid(),
               "volume %.6f, undo steps %d, fillet feature %s" % (v, n, ctx["fillet"]))
        if not close(v, want, 1e-5):
            raise L.Fallback()
        ctx["fillet_ok"] = True

    try:
        run_step("B6", b6)
    finally:
        if not ctx.get("fillet_ok"):
            L.close_tool()
            b = solid_of(doc)
            r = _settled(L.invoke("CAD.FILLET", base=b.Name, edges=corner_edges(b.Shape, PLATE_W), radius=mm(FILLET_R),
                         name="CornerFillet"))
            ctx["fillet"] = "CornerFillet"
            record("B6 fallback", FALLBACK, "fillet exists", r.succeeded, r.message)

    # ---------------------------------------------------------------- B7 change the earliest dimension
    def b7():
        sk = doc.getObject(ctx["plate"])
        idx = next((i for i, c in enumerate(sk.Constraints)
                    if c.Type in ("DistanceX", "Distance") and close(abs(c.Value), PLATE_W)), None)
        if idx is None:
            raise Invalid("no 60 mm dimension in %s: %s" % (sk.Name, [(c.Type, c.Value) for c in sk.Constraints]))
        from Gui import draw_session
        FoamGui.Selection.clearSelection()
        draw_session.begin(doc, sk.Name)
        wait(900)
        if not in_edit(doc):
            raise Invalid("plate sketch did not open for edit")
        L.select(doc, "%s.Constraint%d" % (sk.Name, idx + 1))
        route = {"how": L.trigger_action("FoamCAD_SketchEditDimension")}
        if not wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 5.0):
            raise Invalid("Edit Dimension did not open its card (%s); selection %s" % (
                route["how"], [(e.ObjectName, e.SubElementNames) for e in FoamGui.Selection.getSelectionEx()]))
        dock = L.options_dock()
        L.type_number(L.field(dock, "value"), 80.0)
        n = L.commit(doc)
        left = leave_sketch(doc)
        wait(500)
        L.info("B7: left sketch edit mode cleanly: %s; edit state now %s" % (left, in_edit(doc)))
        bb = sk.Shape.BoundBox
        v = tip_volume(doc)
        want = expected(80.0)
        holes = L.cylinder_faces(solid_of(doc).Shape, HOLE_D / 2)
        record("B7 early dimension 60 -> 80 mm", GUI + "; Edit Dimension via " + route["how"],
               "sketch 80 wide; later features follow: volume %.3f, 2 hole faces, valid solid" % want,
               close(bb.XLength, 80.0) and close(v, want, 1e-5) and holes == 2 and solid_of(doc).Shape.isValid(),
               "sketch width %.4f, volume %.6f, hole faces %d, undo steps %d" % (bb.XLength, v, holes, n))
        ctx["dim_done"] = close(bb.XLength, 80.0)

    run_step("B7", b7)
    if in_edit(doc):
        leave_sketch(doc)

    # ---------------------------------------------------------------- B8 break the fillet, repair with Fix Feature
    def b8():
        name = ctx.get("fillet")
        if not name or doc.getObject(name) is None:
            raise Invalid("no fillet feature to break")
        good = tip_volume(doc)
        # setup (not the step under test): an unreachable radius makes the fillet fail
        r = _settled(L.invoke("CAD.FEATURE.EDIT", feature=name, property="Radius", value=mm(30.0))) \
            if False else None
        doc.openTransaction("break fillet")  # H-6: an undoable user edit (outside a transaction Undo has no state to return to)
        doc.getObject(name).Radius = 30.0
        doc.recompute()
        doc.commitTransaction()
        wait(300)
        state = list(doc.getObject(name).State)
        failed_state = any(s in ("Invalid", "Error") for s in state) or "Invalid" in str(state)
        record("B8a fillet breaks visibly", "document property edit (setup) + document read-back",
               "feature state Invalid/Error after radius 30 mm", failed_state, "state %s" % state)
        L.select(doc, name)
        answered = {}

        def responder():
            dialog = L.app.activeModalWidget()
            if dialog is None:
                QtCore.QTimer.singleShot(80, responder)
                return
            spin = dialog.findChild(QtWidgets.QDoubleSpinBox)
            combo = dialog.findChild(QtWidgets.QComboBox)
            if spin is not None:
                answered["value"] = True
                edit = spin.lineEdit()
                QtTest.QTest.keyClick(edit, Q.Key_A, Q.ControlModifier)
                QtTest.QTest.keyClicks(edit, "4")
                QtTest.QTest.keyClick(edit, Q.Key_Return)
            elif combo is not None:
                answered["items"] = [combo.itemText(i) for i in range(combo.count())]
                # H-6: choose the Radius parameter (index 0 is the stock panel, which this step never committed)
                combo.setCurrentIndex(next((i for i, t in enumerate(answered["items"]) if t.startswith("Radius")), 0))
                QtTest.QTest.keyClick(combo, Q.Key_Return)
                QtCore.QTimer.singleShot(150, responder)

        QtCore.QTimer.singleShot(200, responder)
        undo = doc.UndoCount
        L.info("B8: in sketch edit %s; selection %s" % (in_edit(doc), [(e.ObjectName, e.SubElementNames)
                                                         for e in FoamGui.Selection.getSelectionEx()]))
        route = L.trigger_action("FoamCAD_FixFeature") + ", dialogs answered with typed keys"
        wait(1200)
        v = tip_volume(doc)
        want = expected(80.0 if ctx.get("dim_done") else 60.0)
        record("B8b Fix Feature repairs the fillet", route,
               "radius back to 4, volume %.3f, one undo step" % want,
               close(v, want, 1e-5) and doc.UndoCount - undo == 1
               and close(float(getattr(doc.getObject(name).Radius, "Value", doc.getObject(name).Radius)), 4.0),
               "volume %.6f (before the break %.6f), undo steps %d, dialogs answered %s" % (
                   v, good, doc.UndoCount - undo, answered))

    run_step("B8", b8)

    # ---------------------------------------------------------------- B9 undo / redo chain
    def b9():
        name = ctx.get("fillet")
        fil = doc.getObject(name)
        r0, v0 = fil.Radius.Value if hasattr(fil.Radius, "Value") else fil.Radius, tip_volume(doc)
        QtTest.QTest.mouseClick(L.ribbon_button("Std_Undo"), Q.LeftButton)
        wait(700)
        r1 = fil.Radius.Value if hasattr(fil.Radius, "Value") else fil.Radius
        v1 = tip_volume(doc)
        st1 = list(fil.State)
        QtTest.QTest.mouseClick(L.ribbon_button("Std_Redo"), Q.LeftButton)
        wait(700)
        r2 = fil.Radius.Value if hasattr(fil.Radius, "Value") else fil.Radius
        v2 = tip_volume(doc)
        record("B9 ribbon Undo then Redo of the Fix Feature step", GUI + " (Std_Undo / Std_Redo ribbon clicks)",
               "undo returns the broken radius 30 (fillet Invalid); redo returns radius 4 and the identical volume",
               close(r0, 4.0) and close(r1, 30.0) and close(r2, 4.0) and close(v2, v0, 1e-9),
               "radius %.3f -> %.3f -> %.3f, volume %.6f -> %.6f -> %.6f, state after undo %s" % (
                   r0, r1, r2, v0, v1, v2, st1))

    run_step("B9", b9)

    # ---------------------------------------------------------------- B10 save / reopen
    def b10():
        folder = Path(tempfile.mkdtemp(prefix="w4n922_"))
        path = folder / "bracket.FCStd"
        want_v = tip_volume(doc)
        want_names = sorted(o.Name for o in doc.Objects)
        doc.saveAs(str(path))
        FoamApp.closeDocument(doc.Name)
        wait(300)
        again = FoamApp.openDocument(str(path))
        again.recompute()
        v = [o for o in again.Objects if o.TypeId == "PartDesign::Body"][-1].Shape.Volume
        names = sorted(o.Name for o in again.Objects)
        record("B10 save and reopen", "API doc.saveAs/openDocument (OS file dialogs cannot be driven) + read-back",
               "same objects, same tip volume %.6f" % want_v, names == want_names and close(v, want_v, 1e-9),
               "objects %d -> %d, volume %.6f" % (len(want_names), len(names), v))
        ctx["path"] = path
        ctx["again"] = again

    run_step("B10", b10)

    # ---------------------------------------------------------------- B11 STEP export
    def b11():
        again = ctx.get("again")
        if again is None:
            raise Invalid("no reopened document")
        FoamApp.setActiveDocument(again.Name)
        out = ctx["path"].with_suffix(".step")
        QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(out), ""))
        b = [o for o in again.Objects if o.TypeId == "PartDesign::Body"][-1]
        L.select(again, b.Name)
        FoamGui.runCommand("FoamCAD_Export", 0)
        wait(900)
        dock = L.options_dock()
        if dock is not None and dock.isVisible():
            L.click_done(dock)
            wait(1500)
        if not out.exists():
            raise Invalid("no STEP file written (dock %s)" % (dock is not None))
        import Part
        shape = Part.Shape()
        shape.read(str(out))
        text = out.read_text(errors="replace")
        solids = text.count("MANIFOLD_SOLID_BREP")
        cyl = text.count("CYLINDRICAL_SURFACE")
        want = b.Shape.Volume
        record("B11 STEP export of the bracket", "GUI Export (file dialog patched, Done clicked) + independent STEP text parse",
               "one solid, volume %.4f, header says MILLI METRE, cylindrical surfaces >= 4" % want,
               close(shape.Volume, want, 1e-6) and solids == 1 and "SI_UNIT(.MILLI.,.METRE.)" in text.replace(" ", "")
               and cyl >= 4,
               "re-read volume %.4f, MANIFOLD_SOLID_BREP %d, CYLINDRICAL_SURFACE %d, bytes %d" % (
                   shape.Volume, solids, cyl, out.stat().st_size))

    run_step("B11", b11)
    prefs.SetBool("BackgroundPreview", background)


def invoke_sketch(w, h, name):
    return _settled(L.invoke("CAD.SKETCH.CONSTRAIN", name=name, width=mm(w), height=mm(h), plane="XY")).created[0].identifier


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    L.check("journey B ran to the end", False)
finally:
    L.finish("w4_n9_22_b_bracket")
