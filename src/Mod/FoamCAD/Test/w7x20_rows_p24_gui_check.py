# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X20 live check: Update Context References, the context card's sketch, Save configuration and the
ShapeString / Hatch property guard. MCP input tools only for the tools under test; fixtures through the facade.

- BUG-3494: in Edit in Context, after the sibling moved, Update Context References (ribbon) + Done brings the
  automatic reference current in one undo step, says so, and puts the datum where MCP CAD.CONTEXT.UPDATE puts it.
- T576: the reference card with "Start a sketch on it" ticked (its default) is CAD.CONTEXT.SKETCH: the same objects
  as the MCP twin of that op, sketch included; with the box cleared it is CAD.CONTEXT.REFERENCE (no sketch).
- BUG-3495: Save configuration refuses an invalid name on every path with the name's reason, never
  "no active document".
- BUG-3496: a ShapeString Size / Hatch Scale of 0 typed in the property editor is refused with a reason.

Run: run.sh <tag> (W7/X20) -> python Distribution/gui_slot.py p24-w7-x20 --runtime p24-x9 --script
Test/w7x20_rows_p24_gui_check.py --json <out>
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


def errors(reply):
    return text(reply.get("errors") if isinstance(reply, dict) else reply, 700)


# ---------------------------------------------------------------- context fixture
def ctx_fixture(live, lane, tag, x0):
    mm = live.mm
    steps = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="PA" + tag, length=mm(10), width=mm(10), height=mm(10),
                                           position=[mm(x0), mm(0), mm(0)])),
             ("CAD.PRIMITIVE.CREATE", dict(kind="box", name="PB" + tag, length=mm(20), width=mm(20), height=mm(10),
                                           position=[mm(x0), mm(40), mm(0)]))]
    bad = [(op, errors(r)) for op, p in steps for ok, r in [live.ex(op, **p)] if not ok]
    names = {}
    for key, src in (("CA", "PA"), ("CB", "PB")):
        ok, r = live.ex("CAD.COMPONENT.CREATE", label="Comp" + key + tag, objects=[src + tag])
        if not ok:
            bad.append(("COMPONENT " + key, errors(r)))
            continue
        names[key] = r["created"][0]["identifier"] if r.get("created") else None
    ok, r = live.ex("CAD.ASSEMBLY.CREATE", name="AsmX" + tag)
    asm = r["created"][0]["identifier"] if ok else None
    for key, src in (("XA", "CA"), ("XB", "CB")):
        ok, r = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source=names.get(src), name=key + tag)
        if not ok:
            bad.append(("INSERT " + key, errors(r)))
            continue
        names[key] = r["created"][0]["identifier"]
    ok, r = live.ex("CAD.ASSEMBLY.PLACE", target=names.get("XB"), position=[mm(37), mm(12), mm(4)])
    if not ok:
        bad.append(("PLACE", errors(r)))
    lane.check(not bad, "fixture %s: two components in an assembly" % tag, bad)
    names["asm"] = asm
    return names


def pick_face(live, n):
    """Select Face6 of the sibling occurrence (fixture selection; the card reads it as its pick)."""
    def f(doc):
        import FoamGui
        from Gui import context_edit as ce
        for objn, sub in ((n["asm"], "%s.Face6" % n["XB"]), (n["XB"], "Face6")):
            FoamGui.Selection.clearSelection()
            try:
                FoamGui.Selection.addSelection(doc.Name, objn, sub)
            except Exception:  # noqa: BLE001
                continue
            if ce.current_pick():
                return [objn, sub, list(ce.current_pick())]
        return None
    return live.gui(f)


def objects(live):
    return live.gui(lambda d: sorted((o.Name, o.TypeId) for o in d.Objects))


def base_of(live, name):
    return live.gui(lambda d: [round(v, 4) for v in d.getObject(name).Placement.Base] if d.getObject(name) else None)


def ctx_state(live, n):
    def f(doc):
        from Gui import context_edit as ce
        rep = ce.CE.where_used_report(ce._ctx(), doc, n["asm"])
        return [(r["link"], r["mode"], r["state"]) for r in rep["references"] if r["host"] == n["XA"]]
    return live.gui(f)


def dock_rows(_doc):
    import FoamGui
    from PySide6 import QtWidgets
    d = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADContextDock")
    if d is None:
        return None
    t = d._foamcad_table
    return {"rows": [[t.item(r, k).text() if t.item(r, k) else "" for k in range(t.columnCount())]
                     for r in range(t.rowCount())], "status": d._foamcad_status.text()}


def enter_context(live, n):
    live.esc_to_idle()
    live.select(n["XA"])
    live.open_tool("FoamCAD_ContextEdit", wait_ms=2500)
    return wait_for(lambda: live.gui(lambda d: __import__("Gui.context_edit", fromlist=["x"]).active() is not None), 8)


def card_reference(live, lane, n, sketch):
    """Open the reference card on the picked face and press Reference (sketch box as asked)."""
    picked = pick_face(live, n)
    def shown():
        return next((d for d in live.ui().get("dialogs") or []
                     if d.get("objectName") == "FoamCADContextReferenceCard"), None)
    card = None
    for _ in range(2):  # a ribbon click that lands while the ribbon re-lays out may not trigger (run5)
        live.open_tool("FoamCAD_ContextReference", wait_ms=2500)
        card = wait_for(shown, 8)
        if card:
            break
        live.__dict__.setdefault("retries", []).append("card %s: not shown, reopened" % n)
    def box_state(_d):
        from PySide6 import QtWidgets
        for top in _qt_live.top_level_widgets():
            b = top.findChild(QtWidgets.QCheckBox, "FoamCADContextSketch")
            if b is not None and b.isVisible():
                return b.isChecked()
        return None
    ticked = live.gui(box_state)
    if ticked is not None and ticked != sketch:
        live.ptr(action="click", widget="FoamCADContextSketch", point=[8, 8], wait_ms=500)
    after = live.gui(box_state)
    u0 = live.undo() or 0
    live.ptr(action="click", widget="FoamCADCardOk", wait_ms=2500)
    wait_for(lambda: (live.undo() or 0) > u0, 15)
    return {"picked": picked, "card": bool(card), "sketch_default": ticked, "sketch": after,
            "undo": (live.undo() or 0) - u0}


def leave_sketch(live):
    """Close a sketch left in edit with its Tasks panel's Close button (Esc first for an open tool or form)."""
    for _ in range(4):
        if in_edit(live) is None:
            return True
        live.keys("Escape", wait_ms=500)
        if in_edit(live) is None:
            return True
        live.ptr(action="click", widget="Tasks", item="Close", wait_ms=1500)
        time.sleep(0.5)
    return in_edit(live) is None


def exit_context(live):
    leave_sketch(live)
    live.esc_to_idle()
    live.open_tool("FoamCAD_ContextExit", wait_ms=2000)
    return wait_for(lambda: live.gui(lambda d: __import__("Gui.context_edit", fromlist=["x"]).active() is None), 8)


def in_edit(live):
    def f(_d):
        import FoamGui
        gd = FoamGui.ActiveDocument
        obj = gd.getInEdit() if gd is not None else None
        return getattr(getattr(obj, "Object", None), "Name", None) if obj is not None else None
    return live.gui(f)


def update_row(live, lane, tag="U", sketch=False):
    """BUG-3494: Update Context References Done = CAD.CONTEXT.UPDATE, one undo step, with its outcome said.
    *sketch*: the card's default (a sketch on the reference, left open in edit), the R2 G6d path."""
    n = ctx_fixture(live, lane, tag, 0)
    m = ctx_fixture(live, lane, tag + "M", 0)   # the MCP twin, same document, same geometry
    what = "BUG-3494 (%s)" % ("sketch in edit" if sketch else "no sketch")
    lane.check(bool(enter_context(live, n)), "%s: Edit in Context entered on XA" % what)
    made = card_reference(live, lane, n, sketch=sketch)
    link = "Ctx_%s_Face6" % n["XB"]
    lane.check(made["undo"] == 1 and base_of(live, link) is not None,
               "%s: the card made reference %s (automatic), one undo step" % (what, link), text(made))
    editing = in_edit(live)
    lane.note("%s: in edit after the card: %s" % (what, editing))
    if sketch:
        lane.check(bool(editing), "%s: the card's sketch is open for drawing" % what, editing)
    ok, r = live.ex("CAD.CONTEXT.REFERENCE", assembly=m["asm"], host=m["XA"], sibling=m["XB"], subelement="Face6")
    mlink = "Ctx_%s_Face6" % m["XB"]
    lane.check(ok, "%s: MCP twin reference %s" % (what, mlink), "" if ok else errors(r))
    for side in (n, m):
        live.ex("CAD.ASSEMBLY.PLACE", target=side["XB"], position=[live.mm(60), live.mm(5), live.mm(2)])
    live.gui(lambda d: d.recompute())
    live.gui(lambda d: __import__("Gui.context_edit", fromlist=["x"]).refresh())
    stale = ctx_state(live, n)
    lane.check([s for _l, _m, s in stale] == ["stale"], "%s: the reference reads stale after the sibling moved"
               % what, stale)
    before = base_of(live, link)
    ok, r = live.ex("CAD.CONTEXT.UPDATE", assembly=m["asm"], host=m["XA"])  # the twin first: Undo below is the GUI's
    twin = base_of(live, mlink)
    lane.check(ok, "%s: MCP CAD.CONTEXT.UPDATE on the twin" % what, "" if ok else errors(r))
    u0 = live.undo() or 0
    opened = live.open_tool("FoamCAD_ContextUpdate", wait_ms=3000)
    time.sleep(0.5)
    panel = live.panel()
    tool = live.active().get("options_tool")
    lane.note("%s: update panel %s tool %s fields %s open %s" % (what, panel.get("objectName"), tool,
                                                               sorted(live.field_keys(panel)), text(opened, 300)))
    lane.check(tool == "ContextUpdate" and live.has_key("names", panel) and live.has_key("force", panel),
               "%s: Update Context References opens its form (names, force) and it stays open" % what,
               "tool %s" % tool)
    res = live.done(u0)
    wait_for(lambda: (live.undo() or 0) > u0, 10)
    time.sleep(0.8)
    after = base_of(live, link)
    rows = live.gui(dock_rows)
    lane.note("%s: datum before %s after %s twin %s; dock %s; done %s"
              % (what, before, after, twin, text(rows, 400), text(res)))
    lane.check(after is not None and after != before and after == twin,
               "%s: Done moves the datum where MCP CAD.CONTEXT.UPDATE moves it" % what,
               "before %s after %s twin %s" % (before, after, twin))
    lane.check(res["undo"] == u0 + 1 and res["undo_esc"] == u0 + 1,
               "%s: Done is exactly one undo step (Esc after it adds none)" % what, text(res))
    lane.check(bool(rows) and rows["status"].startswith("Update: committed"),
               "%s: the outcome is said (panel status and report: 'Update: committed')" % what, text(rows, 400))
    lane.check(bool(rows) and rows["rows"] and all("Stale" not in row[4] for row in rows["rows"]),
               "%s: the dock row is no longer Stale" % what, text(rows, 400))
    if sketch:
        lane.check(in_edit(live) is not None, "%s: the sketch is still open for drawing after the update" % what,
                   in_edit(live))
        leave_sketch(live)
    # Undo puts the datum back in one step
    live.esc_to_idle()
    u1 = live.undo() or 0
    out = live.open_tool("Std_Undo", wait_ms=1500)
    back = wait_for(lambda: base_of(live, link) if base_of(live, link) == before else None, 8)
    lane.check(back == before, "%s: one Undo puts the datum back" % what,
               "%s vs %s; undo %s -> %s; %s" % (base_of(live, link), before, u1, live.undo(), text(out, 300)))
    exit_context(live)


def sketch_row(live, lane):
    """T576: the card's default (sketch ticked) is CAD.CONTEXT.SKETCH; cleared, CAD.CONTEXT.REFERENCE."""
    n = ctx_fixture(live, lane, "S", 400)
    m = ctx_fixture(live, lane, "T", 600)
    lane.check(bool(enter_context(live, n)), "T576: Edit in Context entered")
    o0 = set(objects(live))
    made = card_reference(live, lane, n, sketch=True)
    exit_context(live)
    gui_new = sorted(t for _n, t in set(objects(live)) - o0)
    o1 = set(objects(live))
    ok, r = live.ex("CAD.CONTEXT.SKETCH", assembly=m["asm"], host=m["XA"], sibling=m["XB"], subelement="Face6")
    mcp_new = sorted(t for _n, t in set(objects(live)) - o1)
    lane.check(made["sketch_default"] is True, "T576: 'Start a sketch on it' is ticked by default", text(made))
    lane.check(ok and made["undo"] == 1 and gui_new == mcp_new and "Sketcher::SketchObject" in gui_new,
               "T576: card with the sketch box = MCP CAD.CONTEXT.SKETCH (same new objects, sketch included), 1 undo",
               "gui %s mcp %s undo %s %s" % (gui_new, mcp_new, made["undo"], "" if ok else errors(r)))


def report_tail(_doc=None):
    import FoamGui
    from PySide6 import QtWidgets
    for dock in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget):
        if dock.objectName() == "Report view":
            for cls in (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit):
                w = dock.findChild(cls)
                if w is not None:
                    return w.toPlainText()
    return ""


def said_since(live, mark):
    panel = live.panel()
    return (live.gui(report_tail)[mark:] + " | " + text(live.ui().get("status_bar"), 600) + " | "
            + text(panel.get("status"), 400) + text(panel.get("messages"), 400))


def dialog_names(live):
    return [d.get("objectName") or d.get("title") for d in live.ui().get("dialogs") or []]


def config_paths(live, lane):
    """BUG-3495: Save configuration refuses a declined overwrite and 'Only the selected components' with nothing
    selected beside the field, never "no active document"; the form stays open."""
    mm = live.mm
    ok1, _r = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="CfgBox", length=mm(5), width=mm(5), height=mm(5),
                      position=[mm(0), mm(-60), mm(0)])
    ok2, r = live.ex("CAD.ASSEMBLY.CREATE", name="AsmCfg")
    asm = r["created"][0]["identifier"] if ok2 else "AsmCfg"
    ok3, _r = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source="CfgBox", name="CfgOcc")
    ok4, r4 = live.ex("CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm, name="Cfg1")
    lane.check(ok1 and ok2 and ok3 and ok4, "BUG-3495: fixture assembly with configuration Cfg1", errors(r4))

    def stored(_d):
        from foamcad.cad import assembly_configs
        return assembly_configs.configuration_names(_d.getObject(asm))

    # (a) a declined overwrite
    live.esc_to_idle()
    live.select(asm)
    undo0, mark = live.undo() or 0, len(live.gui(report_tail))
    live.open_tool("FoamCAD_AssemblyConfigSave", wait_ms=2500)
    live.set_field("name", "Cfg1", then=None)
    live.commit("Done", wait_ms=2500)
    asked = wait_for(lambda: [d for d in live.ui().get("dialogs") or [] if "already exists" in text(d, 2000)], 6)
    lane.note("overwrite question: %s" % text(asked, 300))
    live.keys("Escape", wait_ms=1200)  # No (the question's escape button)
    time.sleep(0.8)
    said = said_since(live, mark)
    lane.check(bool(asked) and "already exists and was not replaced" in said and "no active document" not in said
               and (live.undo() or 0) == undo0 and live.active().get("options_tool") == "AssemblyConfigSave",
               "BUG-3495: a declined overwrite is refused beside Name with the reason; the form stays, 0 undo",
               "asked %s said %s undo %s -> %s" % (bool(asked), said[-500:], undo0, live.undo()))
    live.set_field("name", "Cfg2", then=None)
    live.commit("Done", wait_ms=3000)
    lane.check(wait_for(lambda: "Cfg2" in live.gui(stored), 10),
               "BUG-3495: with another name Done saves", "%s" % live.gui(stored))
    live.esc_to_idle()

    # (b) only the selected components, with nothing but the assembly selected
    live.select(asm)
    undo0, mark = live.undo() or 0, len(live.gui(report_tail))
    live.open_tool("FoamCAD_AssemblyConfigSave", wait_ms=2500)
    live.set_field("name", "Cfg3", then=None)
    tries = []
    for _try in range(4):  # open the combo's list with a click, then Down + Enter picks the second entry
        name, f = live.scroll_to("visible")
        out, _err = live.ptr(action="click", widget=name, point=live.inside(f, live.geometry(name).get("width") or 270),
                             wait_ms=600)
        tries.append(text((out or {}).get("receiver"), 120))
        down, _err = live.keys("Down", wait_ms=300)
        if (down or {}).get("menus_closed_by_activation"):
            continue  # another window closed the list: Enter would now be the form's Done
        live.keys("Enter", wait_ms=600)
        if (live.field("visible") or {}).get("value") == "Only the selected components":
            break
    chosen = (live.field("visible") or {}).get("value")
    lane.note("combo clicks %s" % (tries[:4],))
    live.commit("Done", wait_ms=2500)
    time.sleep(0.8)
    said = said_since(live, mark)
    lane.check(chosen == "Only the selected components" and "nothing was selected" in said
               and "no active document" not in said and (live.undo() or 0) == undo0
               and live.active().get("options_tool") == "AssemblyConfigSave" and "Cfg3" not in live.gui(stored),
               "BUG-3495: 'Only the selected components' with none selected is refused with the reason; form stays",
               "chosen %r said %s undo %s -> %s" % (chosen, said[-500:], undo0, live.undo()))
    live.esc_to_idle()


# ------------------------------------------------------------------ BUG-3496
def make_sized(d):
    import glob
    import Draft
    import FoamApp
    font = next((p for p in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf") if os.path.isfile(p)),
                None)
    ss = Draft.make_shapestring("X20", font, 5)
    ss.Placement.Base = FoamApp.Vector(0, -120, 0)
    rect = Draft.make_rectangle(40, 30, placement=FoamApp.Placement(FoamApp.Vector(80, -120, 0), FoamApp.Rotation()))
    pat = next(iter(glob.glob(os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "PAT", "*.pat"))), None)
    pattern = None
    if pat:
        with open(pat, encoding="utf-8", errors="replace") as handle:
            pattern = next((ln[1:].split(",")[0].strip() for ln in handle if ln.startswith("*")), None)
    hatch = Draft.make_hatch(rect, pat, pattern, 5, 0)
    d.recompute()
    return {"shapestring": ss.Name, "hatch": hatch.Name, "font": font, "pat": pat, "pattern": pattern}


def editor_cell(prop):
    """(x, y) of the value cell of *prop* in the Data tab editor, in the editor's own coordinates (read-only)."""
    def read(_d):
        import FoamGui
        from PySide6 import QtCore, QtWidgets
        eds = [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QTreeView)
               if w.objectName() == "propertyEditorData"]
        if not eds:
            return None
        ed = eds[0]
        model = _qt_live.view_model(ed)
        ed.expandAll()
        stack = [QtCore.QModelIndex()]
        while stack:
            parent = stack.pop()
            for r in range(model.rowCount(parent)):
                idx = model.index(r, 0, parent)
                if model.data(idx, QtCore.Qt.DisplayRole) == prop:
                    cell = model.index(r, 1, parent)
                    ed.scrollTo(cell)
                    rect = ed.visualRect(cell)
                    at = ed.viewport().mapTo(ed, rect.center())
                    return {"point": [at.x(), at.y()], "visible": ed.isVisible()}
                stack.append(idx)
        return {"visible": ed.isVisible(), "point": None}
    return read


def open_editor(live, prop):
    """Click the value cell of *prop* until its spin box editor has the focus (a click another window took is
    made again). Returns the focus class."""
    focus = None
    for _try in range(4):
        cell = live.gui(editor_cell(prop))
        out, _err = live.ptr(action="click", widget="propertyEditorData", point=cell["point"], wait_ms=600)
        focus = str(((out or {}).get("focus") or {}).get("class") or "")
        if "SpinBox" in focus:
            return focus
        time.sleep(0.4)
    return focus


def prop_value(name, prop):
    return lambda d: float(getattr(getattr(d.getObject(name), prop), "Value", getattr(d.getObject(name), prop)))


def zero_property(live, lane):
    """BUG-3496: 0 typed for ShapeString Size / Hatch Scale in the property editor is refused and the value kept."""
    live.esc_to_idle()
    made = live.gui(make_sized)
    lane.note("sized fixture %s" % text(made))
    # make_hatch selects its hatch, which the stock tree shows 100 ms later; a click within that time is added to it
    time.sleep(1.0)
    for row, key, prop, label in (("BUG-3496", "shapestring", "Size", "ShapeString"),
                                  ("BUG-3496", "hatch", "Scale", "Hatch")):
        name = made.get(key)
        live.esc_to_idle()
        for _try in range(4):  # until the editor shows the row's object (the tree can scroll under the click)
            live.tree_select(name)
            time.sleep(0.8)
            cell = live.gui(editor_cell(prop))
            if cell and (cell.get("point") or not cell.get("visible")):
                break
        if not (cell and cell.get("visible")):
            live.open_tool("ui:properties", wait_ms=1500)
            time.sleep(0.8)
            cell = live.gui(editor_cell(prop))
        if not lane.check(cell and cell.get("point"), "%s: the %s row is in the property editor" % (row, prop),
                          "%s, selected %s" % (text(cell), live.gui(lambda d: [
                              o.Name for o in __import__("FoamGui").Selection.getSelection()]))):
            continue
        before = live.gui(prop_value(name, prop))
        undo0, mark = live.undo() or 0, len(live.gui(report_tail))
        sel = live.gui(lambda d: [o.Name for o in __import__("FoamGui").Selection.getSelection()])
        open_editor(live, prop)
        live.keys("Ctrl+A", wait_ms=200)
        live.typ("0", wait_ms=200)
        live.keys("Enter", wait_ms=1500)
        time.sleep(1.0)
        # When the typed 0 was applied on the keystroke, the refusal closed the editor and this Enter opened a new
        # one. FreeCAD counts that editor's open (empty) transaction in the undo count until it closes, so close it.
        if live.gui(lambda d: __import__("FoamApp").getActiveTransaction()):
            live.keys("Escape", wait_ms=800)
            live.__dict__.setdefault("retries", []).append("3496 %s: closed an editor reopened by Enter" % prop)
        live.gui(lambda d: d.recompute())
        after = live.gui(prop_value(name, prop))
        null = live.gui(lambda d: d.getObject(name).Shape.isNull())
        said = said_since(live, mark)
        live.shot("3496_%s" % key)
        lane.check(after == before and not null and "must be greater than 0" in said and prop in said,
                   "%s: %s %s 0 in the property editor is refused with the reason; %g kept, shape kept"
                   % (row, label, prop, before),
                   "value %s -> %s null %s said %s" % (before, after, null, said[-400:]))
        lane.check((live.undo() or 0) == undo0, "%s: the refused %s edit leaves no undo step" % (row, prop),
                   "undo %s -> %s" % (undo0, live.undo()))
        # a valid value still applies
        mark = len(live.gui(report_tail))
        open_editor(live, prop)
        live.keys("Ctrl+A", wait_ms=200)
        live.typ("7", wait_ms=200)
        live.keys("Enter", wait_ms=1500)
        time.sleep(1.0)
        seven = live.gui(prop_value(name, prop))
        lane.check(seven == 7.0 and (live.undo() or 0) == undo0 + 1,
                   "%s: %s %s 7 in the property editor applies, one undo step" % (row, label, prop),
                   "value %s undo %s -> %s; %s" % (seven, undo0, live.undo(), said_since(live, mark)[-300:]))
    live.esc_to_idle()


def scenario(live, lane):
    live.c.tool("view_set", camera="iso", fit="all")
    parts = (update_row, lambda lv, ln: update_row(lv, ln, "W", sketch=True), sketch_row, config_paths,
             zero_property)
    only = os.environ.get("X20_PARTS")
    if only:
        parts = [p for i, p in enumerate(parts) if str(i) in only.split(",")]
    for part in parts:
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - one part's crash is its failed check, the rest still run
            import traceback
            lane.check(False, "%s ran" % part.__name__, "%s: %s %s" % (type(exc).__name__, exc,
                                                                        traceback.format_exc()[-600:]))
    lane.note("input retries: %s" % (getattr(live, "retries", [])[:10],))


L.run(scenario, "w7x20_rows", timeout=900)
