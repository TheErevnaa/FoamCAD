# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-D (BUG-2765 Draft half, BUG-3008): stock buttons from the GUI against their new typed MCP ops, live.

Each button runs from its ribbon control in a FoamCAD window (MCP input tools only); the same change is then made
over MCP (session_execute) on a twin fixture, and the two results are compared (route_diff):

- Copy + Paste (FoamCAD_Copy / FoamCAD_Paste) vs CAD.OBJECT.COPY: one new object of the same type and shape
- Sketcher Copy + Paste (Sketcher_CopyClipboard / Sketcher_Paste) vs CAD.SKETCH.GEOMETRY.COPY: same geometry
- New Sheet (Spreadsheet_CreateSheet) vs CAD.SPREADSHEET.CREATE: one empty Spreadsheet::Sheet
- Axis (Arch_Axis) vs CAD.BIM.AXIS with the GUI axis's distances/angles/length: same Distances, Angles, Length, shape
- Axis System (Arch_AxisSystem) on two selected axes vs CAD.BIM.AXIS_SYSTEM: an AxisSystem over two axes
- Working Plane (Draft_SelectPlane: Offset typed, Front clicked) vs DRAFT.DRAW plane='XZ' plane_offset: the same
  world point for plane coordinates (10, 5)
- IFC Properties (BIM_IfcProperties): the stock dialog opens from the ribbon (registered, BUG-2876 / L6-014), then
  CAD.BIM.IFC_PROPERTIES writes a property the dialog reads back from the same encoding

Each GUI button commits one undo step where it changes the model. Buttons not driven here are listed as NOT-RUN in
the lane's hand-back with the reason (file dialogs, the Draft node drag, the annotation-style editor's form).
Run: python <gui_slot.py> <token> --runtime c --script Test/p24_4d_gui_check.py --json <out>
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import p24_live as L  # noqa: E402
from harness import route_diff as RD  # noqa: E402

TOL = 1e-6


def names(doc):
    return [o.Name for o in doc.Objects]


def undo_names(doc):
    return list(doc.UndoNames)


def steps_since(live, before):
    after = live.gui(undo_names)
    for k in range(len(after) + 1):
        tail = after[k:]
        if tail == before[:len(tail)] and (tail or not before or k == len(after)):
            return k
    return None


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()
    FoamGui.Selection.clearSelection()


def edit(name):
    def arm(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is not None:
            gdoc.resetEdit()
        gdoc.setEdit(name)
        return gdoc.getInEdit() is not None
    return arm


def paste_probe(doc):
    """Clipboard formats, Std_Paste / FoamCAD_Paste enablement, pending pastes and the selection (diagnostics)."""
    import FoamGui
    from PySide6 import QtWidgets
    try:
        from foamcad_gui import commands_display as CD  # noqa: F401
    except ImportError:
        CD = sys.modules.get("Gui.commands_display") or next(
            (m for k, m in sys.modules.items() if k.endswith("commands_display")), None)
    mime = QtWidgets.QApplication.clipboard().mimeData()
    return {"formats": list(mime.formats()) if mime else None,
            "std_paste": bool(FoamGui.Command.get("Std_Paste").isActive()),
            "foam_paste": bool(FoamGui.Command.get("FoamCAD_Paste").isActive()),
            "pending": len(getattr(CD, "_PASTES", []) or []) if CD else None,
            "selection": [o.Name for o in FoamGui.Selection.getSelection()],
            "button": [(b.isEnabled(), b.isVisible()) for b in FoamGui.getMainWindow().findChildren(
                QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Paste")],
            "active_doc": getattr(__import__("FoamApp").ActiveDocument, "Name", None), "doc": doc.Name}


def shape_of(name):
    def get(doc):
        obj = doc.getObject(name)
        return {"type": obj.TypeId, "shape": RD.shape_signature(obj.Shape) if hasattr(obj, "Shape") else None}
    return get


def sketch_geo(name):
    def get(doc):
        sk = doc.getObject(name)
        out = []
        for g in sk.Geometry:
            pts = [(round(p.x, 6), round(p.y, 6)) for p in (g.StartPoint, g.EndPoint)] if hasattr(g, "StartPoint") \
                else []
            out.append((type(g).__name__, sorted(pts)))
        return sorted(out), sorted(c.Type for c in sk.Constraints)
    return get


def visibility(name):
    """Where widget *name* is and why it is not visible (each hidden ancestor), read-only."""
    def get(_doc):
        from PySide6 import QtWidgets
        out = []
        for top in _qt_live.top_level_widgets():
            for w in [top] + top.findChildren(QtWidgets.QWidget, name):
                if w.objectName() != name:
                    continue
                chain, a = [], w
                while a is not None:
                    if not a.isVisible():
                        chain.append("%s(%s)" % (a.metaObject().className(), a.objectName()))
                    a = a.parentWidget()
                out.append(chain[:6])
        return out
    return get


def widget_point(name, top_title=None):
    """(named anchor, [x, y]) of the visible widget *name* (or the button whose text is *name* in the top-level
    window titled *top_title*), mapped to its outermost named ancestor, for an input_pointer click; read-only."""
    def get(_doc):
        from PySide6 import QtWidgets
        target = None
        for top in _qt_live.top_level_widgets():
            if not top.isVisible() or (top_title and top.windowTitle() != top_title):
                continue
            if top_title:
                target = next((b for b in top.findChildren(QtWidgets.QPushButton)
                               if b.isVisible() and b.text().replace("&", "") == name), None)
            else:
                target = next((w for w in top.findChildren(QtWidgets.QWidget, name) if w.isVisible()), None)
            if target is not None:
                break
        if target is None:
            return None
        anchor = target.parentWidget()
        while anchor is not None and not anchor.objectName():
            anchor = anchor.parentWidget()
        if anchor is None:
            return None
        while anchor.parentWidget() is not None and anchor.parentWidget().objectName() == anchor.objectName():
            anchor = anchor.parentWidget()
        centre = target.mapTo(anchor, target.rect().center())
        return anchor.objectName(), [centre.x(), centre.y()]
    return get


class Case:
    def __init__(self, live, lane, label):
        self.live, self.lane, self.label = live, lane, label

    def check(self, ok, text, detail=""):
        return self.lane.check(ok, "%s: %s" % (self.label, text), detail)

    def gui_button(self, action, select=(), wait_ms=1500):
        """Click *action*'s ribbon control with *select* selected; (new object names, undo steps)."""
        live = self.live
        live.esc_to_idle()
        before = set(live.gui(names))
        if select:
            live.select(*select)
            time.sleep(1.0)  # the ribbon re-reads its enablement on a timer
        undo0 = live.gui(undo_names)
        out, _err = live.open_tool(action, wait_ms=wait_ms)
        self.lane.note("%s: ribbon %s -> %s" % (self.label, action, str(out)[:700]))
        time.sleep(0.5)
        live.shot(self.label.replace(" ", "_"))
        return sorted(set(live.gui(names)) - before), steps_since(live, undo0)

    def mcp(self, op, **params):
        live = self.live
        before = set(live.gui(names))
        made, reply = live.ex(op, **params)
        self.check(made, "%s commits over MCP" % op, "" if made else str(reply)[:300])
        return made, sorted(set(live.gui(names)) - before), reply


def case_copy_paste(live, lane):
    c = Case(live, lane, "copy paste")
    ok = all(live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=n, length=live.mm(10), width=live.mm(20),
                     height=live.mm(30))[0] for n in ("CpG", "CpM"))
    if not c.check(ok, "fixture boxes CpG, CpM"):
        return
    _new, copy_steps = c.gui_button("FoamCAD_Copy", select=("CpG",))
    c.check(copy_steps == 0, "Copy does not change the model", copy_steps)
    lane.note("copy paste: after Copy %s" % live.gui(paste_probe))
    before = set(live.gui(names))
    undo0 = live.gui(undo_names)
    _new, _steps = c.gui_button("FoamCAD_Paste")
    new = []
    for _ in range(20):  # the paste waits for the document's running commands (BUG-2597)
        new = sorted(set(live.gui(names)) - before)
        if new:
            break
        time.sleep(0.5)
    if not new:
        st = live.ui()
        lane.note("copy paste: status %s" % str(st.get("status_bar"))[:300])
        lane.note("copy paste: after Paste %s" % live.gui(paste_probe))

        def direct(doc):  # diagnostic only: does the command itself paste when run without the ribbon?
            import FoamGui
            n0 = len(doc.Objects)
            FoamGui.runCommand("FoamCAD_Paste")
            return len(doc.Objects) - n0
        lane.note("copy paste: FoamCAD_Paste run directly adds %s" % live.gui(direct))
    if not c.check(len(new) == 1, "Paste adds one object", new):
        return
    c.check(steps_since(live, undo0) == 1, "one undo step", steps_since(live, undo0))
    made, mnew, _ = c.mcp("CAD.OBJECT.COPY", objects=["CpM"])
    if not made or len(mnew) != 1:
        c.check(False, "CAD.OBJECT.COPY adds one object", mnew)
        return
    g, m = live.gui(shape_of(new[0])), live.gui(shape_of(mnew[0]))
    diff, _box = RD.compare_shapes(g["shape"], m["shape"])
    c.check(g["type"] == m["type"] and not diff,
            "route_diff: the pasted copy and the CAD.OBJECT.COPY copy are the same type and shape",
            "GUI %s MCP %s %s" % (g["type"], m["type"], diff))


def case_sketch_copy(live, lane):
    c = Case(live, lane, "sketch copy paste")
    ok = all(live.ex("CAD.SKETCH.CREATE", name=n, plane="XY")[0] for n in ("ScA", "ScG", "ScM"))
    ok = ok and live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="ScA", geometry="line", start=[live.mm(3), live.mm(4)],
                        end=[live.mm(13), live.mm(4)])[0]
    ok = ok and live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="ScA", geometry="line", start=[live.mm(13), live.mm(4)],
                        end=[live.mm(13), live.mm(11)])[0]
    if not c.check(ok, "fixture: ScA with 2 lines, empty ScG and ScM"):
        return
    c.check(live.gui(edit("ScA")), "ScA is in edit")
    live.select("ScA.Edge1", "ScA.Edge2")
    time.sleep(1.0)
    out, _ = live.open_tool("Sketcher_CopyClipboard", wait_ms=1200)
    lane.note("sketch copy: ribbon -> %s" % str(out)[:160])
    live.gui(leave)
    c.check(live.gui(edit("ScG")), "ScG is in edit")
    undo0 = live.gui(undo_names)
    out, _ = live.open_tool("Sketcher_Paste", wait_ms=1500)
    lane.note("sketch paste: ribbon -> %s" % str(out)[:160])
    steps = steps_since(live, undo0)
    live.shot("sketch_paste")
    live.gui(leave)
    g = live.gui(sketch_geo("ScG"))
    if not c.check(len(g[0]) == 2, "Paste puts 2 lines into ScG", g):
        return
    c.check(steps == 1, "one undo step", steps)
    made, _new, _ = c.mcp("CAD.SKETCH.GEOMETRY.COPY", sketch="ScA", geometry=[0, 1], target="ScM")
    m = live.gui(sketch_geo("ScM"))
    c.check(made and g[0] == m[0],
            "route_diff: Sketcher Paste and CAD.SKETCH.GEOMETRY.COPY give the same geometry",
            "GUI %s MCP %s" % (g, m))
    lane.note("sketch copy: constraints GUI %s MCP %s" % (g[1], m[1]))


def case_sheet(live, lane):
    c = Case(live, lane, "new sheet")
    new, steps = c.gui_button("Spreadsheet_CreateSheet")
    live.esc_to_idle()
    if not c.check(len(new) == 1, "New Sheet adds one object", new):
        return
    c.check(steps == 1, "one undo step", steps)
    made, mnew, _ = c.mcp("CAD.SPREADSHEET.CREATE")

    def read(doc):
        return [(doc.getObject(n).TypeId, len(list(doc.getObject(n).getUsedCells()))) for n in (new + mnew)]
    r = live.gui(read)
    c.check(made and len(r) == 2 and r[0] == r[1] == ("Spreadsheet::Sheet", 0),
            "route_diff: both are an empty Spreadsheet::Sheet", r)


def axis_props(name):
    def get(doc):
        o = doc.getObject(name)
        return {"type": o.TypeId, "proxy": type(o.Proxy).__name__ if getattr(o, "Proxy", None) else None,
                "distances": [round(float(v), 6) for v in o.Distances],
                "angles": [round(float(v), 6) for v in o.Angles],
                "length": round(float(o.Length), 6), "shape": RD.shape_signature(o.Shape)}
    return get


def case_axis(live, lane):
    c = Case(live, lane, "axis")
    new, steps = c.gui_button("Arch_Axis")
    if not c.check(len(new) == 1, "Axis adds one object", new):
        return None, None
    c.check(steps == 1, "one undo step", steps)
    g = live.gui(axis_props(new[0]))
    made, mnew, _ = c.mcp("CAD.BIM.AXIS", distances=[live.mm(v) for v in g["distances"]],
                          angles=[live.deg(v) for v in g["angles"]], length=live.mm(g["length"]))
    if not (made and len(mnew) == 1):
        return new[0], None
    m = live.gui(axis_props(mnew[0]))
    diff, _box = RD.compare_shapes(g["shape"], m["shape"])
    same = all(g[k] == m[k] for k in ("type", "proxy", "distances", "angles", "length")) and not diff
    c.check(same, "route_diff: Arch Axis and CAD.BIM.AXIS give the same axis set",
            "GUI %s | MCP %s | %s" % ({k: g[k] for k in g if k != "shape"}, {k: m[k] for k in m if k != "shape"},
                                      diff))
    return new[0], mnew[0]


def case_axis_system(live, lane, gui_axis, mcp_axis):
    c = Case(live, lane, "axis system")
    if not (gui_axis and mcp_axis):
        c.check(False, "fixture axes from the Axis case", (gui_axis, mcp_axis))
        return
    made, extra, _ = c.mcp("CAD.BIM.AXIS", count=2, spacing=live.mm(3000), yaw=live.deg(90))
    made2, extra2, _ = c.mcp("CAD.BIM.AXIS", count=2, spacing=live.mm(3000), yaw=live.deg(90))
    if not (made and made2 and extra and extra2):
        return
    new, steps = c.gui_button("Arch_AxisSystem", select=(gui_axis, extra[0]))
    if not c.check(len(new) == 1, "Axis System adds one object", new):
        return
    c.check(steps == 1, "one undo step", steps)
    made, mnew, _ = c.mcp("CAD.BIM.AXIS_SYSTEM", axes=[mcp_axis, extra2[0]])

    def read(doc):
        out = []
        for n in new + mnew:
            o = doc.getObject(n)
            out.append((type(o.Proxy).__name__, len(o.Axes), RD.shape_signature(o.Shape)["edges"]
                        if hasattr(o, "Shape") and not o.Shape.isNull() else None))
        return out
    r = live.gui(read)
    c.check(made and len(r) == 2 and r[0] == r[1] and r[0][1] == 2,
            "route_diff: Arch Axis System and CAD.BIM.AXIS_SYSTEM give the same system over two axes", r)


def case_select_plane(live, lane):
    c = Case(live, lane, "working plane")
    live.esc_to_idle()
    live.gui(leave)  # Draft_SelectPlane with a selection aligns to it and opens no task panel
    time.sleep(1.0)
    out, _ = live.open_tool("Draft_SelectPlane", wait_ms=1500)
    lane.note("working plane: ribbon -> %s" % str(out)[:700])

    def task_probe(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        views = [w for top in _qt_live.top_level_widgets()
                 for w in top.findChildren(QtWidgets.QWidget) if w.inherits("Gui::TaskView::TaskView")]
        return {"dialog": str(FoamGui.Control.activeDialog()), "task_views": [(v.objectName(), v.isVisible())
                for v in views], "workbench": FoamGui.activeWorkbench().name(),
                "button": [(b.isEnabled(), b.isVisible(), b.toolTip()[:200]) for b in FoamGui.getMainWindow().findChildren(
                    QtWidgets.QToolButton, "FoamCADRibbon_Draft_SelectPlane")],
                "command_active": bool(FoamGui.Command.get("Draft_SelectPlane").isActive())}
    lane.note("working plane: task %s" % live.gui(task_probe))
    live.ptr(action="click", widget="fieldOffset", wait_ms=500)
    live.keys("End", wait_ms=200)
    live.keys("shift+Home", wait_ms=200)
    live.typ("7 mm", wait_ms=400)
    live.shot("working_plane_dialog")
    out, err = live.ptr(action="click", widget="buttonFront", wait_ms=1200)
    lane.note("working plane: Front -> %s" % str(out)[:160])
    if err:
        lane.note("working plane: buttonFront hidden by %s; docks %s" % (
            live.gui(visibility("buttonFront")), [d.get("objectName") for d in live.ui().get("docks") or []]))
        at = live.gui(widget_point("buttonFront"))
        if at:
            out, err = live.ptr(action="click", widget=at[0], point=at[1], wait_ms=1200)
            lane.note("working plane: Front by point -> %s" % str(out)[:160])

    def wp_point(doc):
        import FoamApp
        import WorkingPlane
        wp = WorkingPlane.get_working_plane(update=False)
        p = wp.get_global_coords(FoamApp.Vector(10, 5, 0))
        return {"axis": [round(v, 6) for v in wp.axis], "point": [round(v, 6) for v in p]}
    g = live.gui(wp_point)
    c.check(g["axis"] == [0.0, -1.0, 0.0], "Front sets Draft's working plane normal to -Y", g)
    made, new, reply = c.mcp("DRAFT.DRAW", kind="line", points=[[live.mm(0), live.mm(0)], [live.mm(10), live.mm(5)]],
                             plane="XZ", plane_offset=live.mm(7))

    def end(doc):
        o = doc.getObject(new[0])
        return [round(v, 6) for v in o.Shape.Vertexes[-1].Point]
    m = live.gui(end) if made and new else None
    c.check(made and m == g["point"],
            "route_diff: plane point (10, 5) is the same world point on the GUI plane and DRAFT.DRAW's",
            "GUI %s MCP %s" % (g["point"], m))
    live.esc_to_idle()


def case_ifc_properties(live, lane):
    c = Case(live, lane, "ifc properties")
    made, new, _ = c.mcp("CAD.BIM.WALL", start=[live.mm(0)] * 3, end=[live.mm(4000), live.mm(0), live.mm(0)],
                         label="IfcPropWall")
    if not (made and new):
        return
    wall = new[0]
    live.esc_to_idle()
    live.select(wall)
    time.sleep(1.0)
    out, err = live.open_tool("BIM_IfcProperties", wait_ms=2000)
    lane.note("ifc properties: ribbon -> %s" % str(out)[:200])
    live.shot("ifc_properties_dialog")
    titles = []
    for _ in range(10):  # the dialog is modeless and fills its tree first
        titles = [d.get("title") for d in live.ui().get("dialogs") or []]
        if "IFC Properties Manager" in titles:
            break
        time.sleep(0.5)
    opened = "IFC Properties Manager" in titles
    c.check(not err and opened, "the stock IFC Properties dialog opens from the ribbon (the command is registered)",
            "%s %s" % (str(out)[:200], titles))
    if opened:  # Cancel, never OK: the dialog's own model write is not the route under test
        at = live.gui(widget_point("Cancel", top_title="IFC Properties Manager"))
        out, _ = live.ptr(action="click", widget=at[0], point=at[1], wait_ms=800) if at else ("no Cancel", True)
        lane.note("ifc properties: Cancel -> %s" % str(out)[:160])
        titles = [d.get("title") for d in live.ui().get("dialogs") or []]
        c.check("IFC Properties Manager" not in titles, "Cancel closes the dialog", titles)
    made, _new, reply = c.mcp("CAD.BIM.IFC_PROPERTIES", objects=[wall], set=[
        {"name": "FireRating", "pset": "Pset_WallCommon", "type": "IfcLabel", "value": "REI60"}])

    def read(doc):
        o = doc.getObject(wall)
        prop = getattr(o, "IfcProperties", None)
        return dict(prop) if isinstance(prop, dict) else prop
    r = live.gui(read)
    c.check(made and r == {"FireRating;;Pset_WallCommon": "IfcLabel;;REI60"},
            "CAD.BIM.IFC_PROPERTIES writes the property in the dialog's own encoding", r)


def scenario(live, lane):
    def guarded(fn, *args):
        try:
            return fn(live, lane, *args)
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
            lane.check(False, "%s ran to its end" % fn.__name__, "%s: %s" % (type(exc).__name__, exc))
            live.esc_to_idle()
            live.gui(leave)
            return None

    guarded(case_copy_paste)
    guarded(case_sketch_copy)
    guarded(case_sheet)
    axes = guarded(case_axis) or (None, None)
    guarded(case_axis_system, *axes)
    guarded(case_select_plane)
    guarded(case_ifc_properties)


L.run(scenario, "p24_4d_gui_check", timeout=700)
