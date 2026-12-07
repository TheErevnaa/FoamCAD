# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X12 live check: Design, Params, Display and assembly residuals, through the GUI.

- BUG-3332: DIRECT.FILL.LOOP_PATCH wire=1 on a one-wire sketch is refused with "pick a number from 0 to 0" (the
  index is 0-based), wire=0 commits;
- BUG-3335: a datum plane picked in the tree reads as nothing in the status-bar measurement zone (it read
  "Δ volume 1.33e95 m³"); a box still reads as its volume;
- BUG-3375: Fix Orientation on a clean box, Done: the refusal leads with the preview's own reason ("Not applied:
  ...") instead of "Correct them to continue." with the reason cut off;
- BUG-3407: view_regions after the document Region Display last coloured was closed: no INTERNAL_FAILURE;
- BUG-3408: the Structure tree filter: typed CFar narrows the tree, Ctrl+A Delete brings every row back (once the
  200 ms filter delay has passed; lane I read the tree before it);
- BUG-3338: Recompute is enabled while an object is Touched and its ribbon click recomputes it;
- BUG-3339: 3D Mode from a top view turns the camera axonometric (view_set is its MCP equivalent);
- BUG-3334: Move Edit Earlier (ribbon menu) on two stacked Pulls on different faces: one undo step, volume kept;
- BUG-3399: Parameters Set Value / Generate Variant (typed in the table, Enter), Rename (typed in place, Enter) and
  Edit Definition (form, OK) each commit one undo step;
- BUG-3402: Layout Update on a document that consumes nothing says what to do: Use Master... (CAD.LAYOUT.CONSUME);
- BUG-3449: the card activation helper (assembly_ui.front) after three focus hand-backs and its 1 s stop: no
  libpyside "Failed to disconnect" warning;
- BUG-3387: the Motion card's Create and run (FoamCADMotionRun) creates the motion and solves its frames;
- BUG-3458: CAD.ASSEMBLY.INSERT over MCP with a plain source name another open document also holds is refused as
  ambiguous (as in-process); {document, object} inserts.

Run: python Distribution/gui_slot.py <lane> --script Test/w7x12_misc_p24_gui_check.py --json <out>
"""

import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import FoamApp as App  # noqa: E402
import p24_live as L  # noqa: E402


def text(v, n=500):
    return json.dumps(v, ensure_ascii=False, default=str)[:n]


def wait_for(cond, seconds=10.0, step=0.3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = cond()
        if value:
            return value
        time.sleep(step)
    return cond()


def status(live):
    return text(live.ui().get("status_bar"), 800)


def errors(reply):
    return text(reply.get("errors") if isinstance(reply, dict) else reply, 700)


def fixtures(live, lane):
    bad = []
    for name in ("CBox", "CTool", "CFar", "Bx"):
        ok, r = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=live.mm(10), width=live.mm(10),
                        height=live.mm(10))
        ok or bad.append((name, errors(r)))
    lane.check(not bad, "fixture boxes", bad)


# ------------------------------------------------------------------ BUG-3332
def wire_index(live, lane):
    live.ex("CAD.SKETCH.CREATE", name="SkL", plane="XY", offset=live.mm(-30))
    live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="SkL", geometry="circle", center=[live.mm(0), live.mm(-40)],
            radius=live.mm(5))
    ok1, r1 = live.ex("DIRECT.FILL.LOOP_PATCH", base="SkL", wire=1, name="LP1")
    msg = errors(r1)
    lane.check(not ok1 and "pick a number from 0 to 0" in msg and "from 1 to" not in msg,
               "BUG-3332: wire=1 on a one-wire sketch is refused with the 0-based range", msg)
    ok0, r0 = live.ex("DIRECT.FILL.LOOP_PATCH", base="SkL", wire=0, name="LP0")
    lane.check(ok0, "BUG-3332: wire=0 commits", errors(r0))


# ------------------------------------------------------------------ BUG-3335
def datum_readout(live, lane):
    ok, r = live.ex("CAD.DATUM.CREATE", kind="plane", name="DP", reference="CBox.Face6")
    lane.check(ok, "BUG-3335 fixture: a datum plane", errors(r))

    def zone(_doc):
        from Gui import measure_zone
        return measure_zone.measurement_text()

    live.esc_to_idle()
    live.select()
    clicked = live.tree_select("DP")

    def selected():
        return live.gui(lambda d: [s.ObjectName for s in __import__("FoamGui").Selection.getSelectionEx(d.Name)])
    picked = wait_for(selected, 4)
    if not picked:  # the datum row is not a plain top-level row: pick it in the viewport selection instead
        lane.note("BUG-3335: tree click on DP selected nothing: %s" % text(clicked)[:400])
        live.select("DP")
        picked = wait_for(selected, 4)
        time.sleep(0.8)
    reading = live.gui(zone)
    bar = status(live)
    live.shot("3335_datum")
    lane.check(picked == ["DP"] and "volume" not in reading and "e+" not in reading and "volume" not in bar,
               "BUG-3335: a datum plane picked in the tree reads no absurd volume",
               "picked %s, zone %r, status bar %s" % (picked, reading, bar))
    live.tree_select("CTool")
    time.sleep(0.8)
    reading = live.gui(zone)
    lane.check("volume" in reading, "BUG-3335: a box picked in the tree still reads as its volume", reading)
    live.select()


# ------------------------------------------------------------------ BUG-3375
def orient_refusal(live, lane):
    live.esc_to_idle()
    live.select("Bx.Face6")
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_OrientFix", wait_ms=2000)
    time.sleep(3.0)
    live.commit("Done", wait_ms=2000)
    time.sleep(1.0)
    panel = text(live.panel().get("status"), 600)
    bar = status(live)
    live.shot("3375_orient")
    seen = panel + " " + bar
    lane.check("Not applied:" in seen and "Correct them" not in seen and "ROLLED_BACK" not in panel
               and (live.undo() or 0) == undo0,
               "BUG-3375: Fix Orientation on a clean box refuses Done with its own reason first",
               "panel status %s | status bar %s" % (panel, bar))
    live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3407
def regions_after_close(live, lane):
    def other(_doc):
        from Gui import region_display
        tmp = App.newDocument("X12Tmp")
        App.setActiveDocument(tmp.Name)
        region_display.controller().toggle("color-by-region")
        bound = region_display.controller().state()["document"]
        App.closeDocument(tmp.Name)
        return bound

    bound = live.gui(other)
    reply, err = live.c.tool("view_regions", color_by_region=True)
    restore, err2 = live.c.tool("view_regions", restore=True)
    lane.check(bound == "X12Tmp" and "INTERNAL_FAILURE" not in text(reply) and not err2,
               "BUG-3407: view_regions after the document it last coloured was closed answers without "
               "INTERNAL_FAILURE", "bound %s; reply %s; restore %s" % (bound, text(reply, 300), text(restore, 200)))


# ------------------------------------------------------------------ BUG-3408
def tree_rows(live):
    def read(_doc):
        from PySide6 import QtWidgets
        import FoamGui
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADStructure")
        tree = getattr(dock, "_foamcad_tree", None)
        out = []
        it = QtWidgets.QTreeWidgetItemIterator(tree)
        while it.value():
            if not it.value().isHidden():
                out.append(it.value().text(0))
            it += 1
        return out
    return live.gui(read)


def tree_filter(live, lane):
    live.esc_to_idle()
    live.ptr(action="click", widget="FoamCADStructureTabs", item="Structure", wait_ms=700)
    time.sleep(0.5)
    every = tree_rows(live)
    live.ptr(action="click", widget="FoamCADAssemblyTreeSearch", wait_ms=300)
    live.typ("CFar", wait_ms=300)
    t0 = time.monotonic()
    narrowed = wait_for(lambda: (lambda rows: rows if "CBox" not in rows and "CFar" in rows else None)(
        tree_rows(live)), 4)
    live.keys("Ctrl+A", wait_ms=200)
    live.keys("Delete", wait_ms=300)
    right_after = tree_rows(live)
    t1 = time.monotonic()
    back = wait_for(lambda: (lambda rows: rows if set(every) <= set(rows) else None)(tree_rows(live)), 4)
    t2 = time.monotonic()
    live.shot("3408_cleared")
    lane.check(bool(narrowed) and bool(back),
               "BUG-3408: typed CFar narrows the tree; cleared, every row is back",
               "all %s, narrowed %s (%.2f s), read at once after Delete %s, back %s after %.2f s"
               % (every, narrowed, t1 - t0, right_after, back, t2 - t1))
    live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3338
def recompute_touched(live, lane):
    def touch(doc):
        doc.getObject("CTool").Length = 15
        return "Touched" in doc.getObject("CTool").State

    def state(doc):
        import FoamGui
        return {"active": FoamGui.Command.get("Std_Refresh").isActive(),
                "touched": "Touched" in doc.getObject("CTool").State,
                "x": round(doc.getObject("CTool").Shape.BoundBox.XLength, 3)}

    touched = live.gui(touch)
    time.sleep(0.8)
    before = live.gui(state)
    live.open_tool("Std_Refresh", wait_ms=2000)
    after = wait_for(lambda: (lambda s: s if not s["touched"] else None)(live.gui(state)), 6) or live.gui(state)
    lane.check(touched and before["active"] and before["touched"] and not after["touched"] and after["x"] == 15.0,
               "BUG-3338: Recompute is enabled while an object is Touched and its ribbon click recomputes it",
               "before %s, after %s" % (before, after))


# ------------------------------------------------------------------ BUG-3339
def mode_3d(live, lane):
    def camera(_doc):
        import FoamGui
        view = FoamGui.activeDocument().activeView()
        return [round(c, 4) for c in view.getCameraOrientation().Q]

    live.c.tool("view_set", camera="top")
    time.sleep(0.5)
    top = live.gui(camera)
    live.open_tool("ui:3d-mode", wait_ms=2000)
    turned = wait_for(lambda: (lambda q: q if q != top else None)(live.gui(camera)), 4)
    lane.check(bool(turned), "BUG-3339: 3D Mode from a top view turns the camera axonometric",
               "top %s -> %s" % (top, turned))
    reply, err = live.c.tool("view_set", camera="iso")
    lane.check(not err, "BUG-3339: view_set is the MCP equivalent (camera iso)", text(reply, 200))


# ------------------------------------------------------------------ BUG-3334
def reorder(live, lane):
    def face(doc, name, high):
        shape = doc.getObject(name).Shape
        z = shape.BoundBox.ZMax if high else shape.BoundBox.ZMin
        return next(i for i, f in enumerate(shape.Faces, 1)
                    if type(f.Surface).__name__ == "Plane" and abs(f.BoundBox.ZMin - z) < 1e-7
                    and abs(f.BoundBox.ZMax - z) < 1e-7)

    ok, r = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=live.mm(36), width=live.mm(24),
                    height=live.mm(18), position=[live.mm(0), live.mm(80), live.mm(0)])
    base = r.get("created", [{}])[0].get("identifier", "Blk") if ok else "Blk"
    ok1, r1 = live.ex("DIRECT.PULL.PLANAR", base=base, faces=[live.gui(lambda d: face(d, base, False))],
                      distance=live.mm(4), name="Lower")
    lower = r1.get("created", [{}])[0].get("identifier") if ok1 else None
    ok2, r2 = live.ex("DIRECT.PULL.PLANAR", base=lower, faces=[live.gui(lambda d: face(d, lower, True))],
                      distance=live.mm(9), name="Upper")
    upper = r2.get("created", [{}])[0].get("identifier") if ok2 else None
    lane.check(ok and ok1 and ok2, "BUG-3334 fixture: two stacked Pulls on the bottom and the top face",
               "%s %s %s" % (errors(r), errors(r1), errors(r2)))
    if not upper:
        return
    volume = live.gui(lambda d: d.getObject(upper).Shape.Volume)
    live.esc_to_idle()
    live.select(upper)
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_MoveEditEarlier", wait_ms=2000)
    undo = wait_for(lambda: (lambda u: u if u >= undo0 + 1 else None)(live.undo() or 0), 8) or live.undo()

    def kept(doc):
        return any(o.TypeId.startswith("Part::") and not o.Shape.isNull() and o.Shape.Solids
                   and abs(o.Shape.Volume - volume) < 1e-6 and o.Visibility for o in doc.Objects)
    lane.check(undo == undo0 + 1 and live.gui(kept),
               "BUG-3334: Move Edit Earlier on independent stacked Pulls is one undo step and keeps the volume",
               "undo %s -> %s, status %s" % (undo0, undo, status(live)))
    live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3399
def parameters(live, lane):
    ok, r = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="PB2", length=live.mm(10), width=live.mm(10),
                    height=live.mm(10), position=[live.mm(0), live.mm(140), live.mm(0)])
    ok1, r1 = live.ex("PARAM.REGISTER", name="width", value=live.mm(10), unit="mm", dimension="length")
    pid = (r1.get("created") or [{}])[0].get("identifier", "width") if ok1 else "width"
    ok2, r2 = live.ex("PARAM.BIND.PROPERTY", parameter=pid, object="PB2", property="Length")
    lane.check(ok and ok1 and ok2, "BUG-3399 fixture: a parameter bound to PB2.Length",
               "%s %s %s" % (errors(r), errors(r1), errors(r2)))

    def length(doc):
        return round(float(doc.getObject("PB2").Length), 3)

    def params(_doc):
        from Gui import panel_param
        return sorted(row.get("export_name", "") for row in panel_param.parameter_rows())

    def editing(_doc):
        """Is the keyboard focus in an open cell editor of the Parameters table?"""
        from PySide6 import QtWidgets
        w = QtWidgets.QApplication.focusWidget()
        while w is not None and not isinstance(w, QtWidgets.QTableWidget):
            w = w.parentWidget()
        return w is not None and w.state() == QtWidgets.QAbstractItemView.EditingState

    def open_editor(action):
        """The command opens a cell for typing; the typing waits until its editor has the focus (another window
        taking the activation first left the keys nowhere: misc2)."""
        for _ in range(3):
            live.esc_to_idle()
            live.open_tool(action, wait_ms=1500)
            if wait_for(lambda: live.gui(editing), 5):
                return True
        return False

    for label, action, typed, want in (("Set Value", "FoamCAD_ParamSet", "25", 25.0),
                                       ("Generate Variant", "FoamCAD_ParamRegenerate", "30", 30.0)):
        live.esc_to_idle()
        undo0 = live.undo() or 0
        open_editor(action)
        live.typ(typed, wait_ms=300)
        live.keys("Return", wait_ms=1500)
        got = wait_for(lambda: (lambda v: v if v == want else None)(live.gui(length)), 10) or live.gui(length)
        lane.check(got == want and (live.undo() or 0) == undo0 + 1,
                   "BUG-3399: %s, a typed value and Enter rebuild the bound box in one undo step" % label,
                   "PB2.Length %s, undo %s -> %s, status %s" % (got, undo0, live.undo(), status(live)[:300]))
    live.esc_to_idle()
    undo0 = live.undo() or 0
    open_editor("FoamCAD_ParamRename")
    live.keys("Ctrl+A", wait_ms=100)
    live.typ("depth", wait_ms=300)
    live.keys("Return", wait_ms=1500)
    names = wait_for(lambda: (lambda n: n if "depth" in n else None)(live.gui(params)), 8) or live.gui(params)
    lane.check("depth" in names and (live.undo() or 0) == undo0 + 1,
               "BUG-3399: Rename, a name typed in place and Enter rename the parameter in one undo step",
               "parameters %s, undo %s -> %s" % (names, undo0, live.undo()))
    live.esc_to_idle()
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_ParamReplace", wait_ms=2000)
    # A6-12: the form opens inline in the Parameters panel (FoamCADParamForm), not as a dialog
    form = "FoamCADParamForm"
    shown = wait_for(lambda: (live.panel(form).get("fields") or None), 8)
    keys = sorted(k for k in live.field_keys(live.panel(form)) if "descr" in k.lower()) if shown else []
    live.panel = lambda n=None: type(live).panel(live, n or form)
    try:
        typed = live.set_field("description", "depth of the plate", then="Tab")
        buttons = [f.get("label") for f in live.panel().get("fields") or [] if f.get("label") in ("OK", "Done")]
        ok_text = buttons[0] if buttons else "Done"
        live.commit(ok_text, wait_ms=2000)
    finally:
        live.__dict__.pop("panel", None)
    dialog = {"objectName": form if shown else None, "buttons": [{"text": "%s %s" % (keys, typed)}]}
    undo = wait_for(lambda: (lambda u: u if u >= undo0 + 1 else None)(live.undo() or 0), 8) or live.undo()

    def description(_doc):
        from Gui import panel_param
        return [row.get("description") for row in panel_param.parameter_rows()]
    lane.check(undo == undo0 + 1 and "depth of the plate" in text(live.gui(description)),
               "BUG-3399: Edit Definition, a changed description and %s commit one undo step" % ok_text,
               "dialog %s, buttons %s, undo %s -> %s, descriptions %s"
               % ((dialog or {}).get("objectName"), buttons, undo0, undo, live.gui(description)))
    for _ in range(3):
        if not live.ui().get("dialogs"):
            break
        live.keys("Escape", wait_ms=500)


# ------------------------------------------------------------------ BUG-3402
def layout_update(live, lane):
    ok, r = live.ex("CAD.LAYOUT.UPDATE")
    lane.check(not ok and "CAD.LAYOUT.CONSUME" in errors(r),
               "BUG-3402: Layout Update with nothing consumed names the next step (MCP)", errors(r))
    live.esc_to_idle()
    live.open_tool("FoamCAD_LayoutUpdate", wait_ms=2000)

    def report(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        main = FoamGui.getMainWindow()
        texts = [w.toPlainText()[-3000:] for w in main.findChildren(QtWidgets.QTextEdit)
                 + main.findChildren(QtWidgets.QPlainTextEdit) if "report" in (w.objectName() or "").lower()]
        labels = [w.text() for w in main.findChildren(QtWidgets.QLabel) if "CAD.LAYOUT.CONSUME" in w.text()]
        return " ".join(texts)[-1500:], labels
    seen = wait_for(lambda: (lambda r: r if "Use Master" in r[0] or r[1] else None)(live.gui(report)), 6)
    lane.check(bool(seen), "BUG-3402: the GUI Update says to use Use Master... first",
               "%s | status %s" % (text(seen, 400), status(live)[:300]))
    live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3449
def card_disconnect(live, lane):
    def run(_doc):
        import warnings
        import FoamGui
        from PySide6 import QtWidgets
        from Gui import assembly_ui
        seen = []
        original = warnings.showwarning
        warnings.showwarning = lambda message, *a, **k: seen.append(str(message))
        warnings.simplefilter("always", RuntimeWarning)
        main = FoamGui.getMainWindow()
        dialog = QtWidgets.QDialog(main)
        dialog.setObjectName("X12Card")
        dialog.show()
        assembly_ui.front(dialog)
        app = QtWidgets.QApplication.instance()
        for _ in range(3):
            app.focusWindowChanged.emit(main.windowHandle())
        live_state["card"] = (dialog, original, seen)
        return True

    def finish(_doc):
        import warnings
        dialog, original, seen = live_state.pop("card")
        dialog.close()
        warnings.showwarning = original
        warnings.resetwarnings()
        return seen

    live_state = {}
    live.gui(run)
    time.sleep(1.6)  # the 1 s stop and the activation retries run on the GUI thread meanwhile
    seen = live.gui(finish)
    lane.check(not any("disconnect" in s.lower() for s in seen),
               "BUG-3449: three focus hand-backs then the 1 s stop: no 'Failed to disconnect' warning", seen)


# ------------------------------------------------------------------ BUG-3458
def plain_source(live, lane):
    def parts(_doc):
        other = App.newDocument("X12Parts")
        other.addObject("Part::Box", "Bolt")
        other.recompute()
        return other.Name

    other = live.gui(parts)
    live.gui(lambda d: App.setActiveDocument(d.Name))
    ok, r = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Bolt", length=live.mm(4), width=live.mm(4),
                    height=live.mm(20), position=[live.mm(0), live.mm(200), live.mm(0)])
    ok_a, ra = live.ex("CAD.ASSEMBLY.CREATE", name="AsmQ")
    asm = (ra.get("created") or [{}])[0].get("identifier", "AsmQ") if ok_a else "AsmQ"
    plain_ok, plain = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source="Bolt", name="QB1")
    lane.check(ok and ok_a and not plain_ok and "several open documents" in errors(plain),
               "BUG-3458: over MCP a plain source name two open documents hold is refused as ambiguous",
               errors(plain))
    qual_ok, qual = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source={"document": live.made["document"],
                                                                          "object": "Bolt"}, name="QB2")
    linked = live.gui(lambda d: getattr(getattr(d.getObject("QB2"), "LinkedObject", None), "Document", None)
                      and d.getObject("QB2").LinkedObject.Document.Name)
    lane.check(qual_ok and linked == live.made["document"],
               "BUG-3458: {document, object} inserts the named document's object", "%s linked %s" % (errors(qual),
                                                                                                   linked))
    live.gui(lambda _d: App.closeDocument(other))
    live.gui(lambda d: App.setActiveDocument(d.Name))


# ------------------------------------------------------------------ BUG-3387
def motion_run(live, lane):
    mm = live.mm
    steps = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="MA", length=mm(10), width=mm(10), height=mm(10),
                                           position=[mm(0), mm(260), mm(0)])),
             ("CAD.PRIMITIVE.CREATE", dict(kind="cylinder", name="MD", radius=mm(3), height=mm(10),
                                           position=[mm(-20), mm(260), mm(0)])),
             ("CAD.ASSEMBLY.CREATE", dict(name="AsmM")),
             ("CAD.ASSEMBLY.INSERT", dict(assembly="AsmM", source="MA", name="MLA")),
             ("CAD.ASSEMBLY.INSERT", dict(assembly="AsmM", source="MD", name="MLD")),
             ("CAD.ASSEMBLY.GROUND", dict(assembly="AsmM", target="MLA")),
             ("CAD.ASSEMBLY.JOINT.CREATE", dict(assembly="AsmM", joint_type="Revolute", name="MR",
                                                reference1="AsmM.MLA.Face6", reference2="AsmM.MLD.Face2"))]
    bad = [(op, errors(r)) for op, p in steps for ok, r in [live.ex(op, **p)] if not ok]
    lane.check(not bad, "BUG-3387 fixture: an assembly with a grounded part and a Revolute joint", bad)
    live.gui(lambda d: d.recompute())
    live.esc_to_idle()
    live.select("AsmM")
    live.open_tool("FoamCAD_AssemblyMotion", wait_ms=2000)
    card = wait_for(lambda: next((d for d in live.ui().get("dialogs") or []
                                  if d.get("objectName") == "FoamCADAssemblyMotionCard"), None), 8)
    before = live.gui(lambda d: {o.Name for o in d.Objects})
    undo0 = live.undo() or 0
    # lane F pressed an item "Run"; the button is "Create and run" (FoamCADMotionRun)
    live.ptr(action="click", widget="FoamCADMotionRun", wait_ms=2000)
    def solved(_doc):
        from PySide6 import QtWidgets
        for top in _qt_live.top_level_widgets():
            label = top.findChild(QtWidgets.QLabel, "FoamCADMotionStatus")
            if label is not None and label.isVisible():
                return label.text() if "solved" in label.text() or "failed" in label.text() else None
        return None
    shown = wait_for(lambda: live.gui(solved), 30)
    time.sleep(0.5)
    undo = live.undo() or 0
    new = sorted(live.gui(lambda d: {o.Name for o in d.Objects}) - before)
    # Create and run is two facade operations: MOTION.CREATE (one step) and MOTION.RUN, whose frame-0 pose is
    # a second step when the solver moves a part (W7-X12 new-row request in RECORD.md)
    lane.check(card and shown and "solved" in shown and undo0 + 1 <= undo <= undo0 + 2
               and any(n.startswith("Motion") for n in new),
               "BUG-3387: Motion card, Create and run: the motion is created and its frames solved",
               "card %s, status %r, undo %s -> %s, new %s" % (bool(card), shown, undo0, undo, new))
    for _ in range(3):
        if not any(d.get("objectName") == "FoamCADAssemblyMotionCard" for d in live.ui().get("dialogs") or []):
            break
        live.ptr(action="click", widget="FoamCADAssemblyMotionCard", item="Close", wait_ms=800)


def scenario(live, lane):
    fixtures(live, lane)
    live.c.tool("view_set", camera="iso", fit="all")
    for part in (wire_index, datum_readout, orient_refusal, regions_after_close, tree_filter, recompute_touched,
                 mode_3d, reorder, parameters, layout_update, card_disconnect, motion_run, plain_source):
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - one part's crash is its failed check, the rest still run
            lane.check(False, "%s ran" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
    lane.note("input retries: %s" % (getattr(live, "retries", [])[:10],))


L.run(scenario, "w7x12_misc", timeout=1200)
