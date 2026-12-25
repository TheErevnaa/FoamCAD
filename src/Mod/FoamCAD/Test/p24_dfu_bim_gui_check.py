# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-D FU, live: the stock Layer Manager and BIM dialogs from the GUI against their typed MCP ops.

Each dialog opens from its ribbon button in a FoamCAD window and is driven with the MCP input tools only (clicks on
its rows and buttons, typed text); the same change is then made over MCP (session_execute) on a twin object, and the
two results are compared (route_diff on the properties the dialog writes):

- Layer Manager (Draft_LayerManager; the stock dialog hosted modeless in the Options dock, PLAN-021 A3-13): New,
  rename the row, untick its visibility, OK -> one undo step, one
  layer; DRAFT.LAYER create + set with the same name, visibility and the row's styles gives the same layer. Then the
  row's line width, draw style and transparency edited in the dialog against DRAFT.LAYER action 'set'.
- Levels & Views (BIM_Views): the dock opens; its context menu "New Level" adds one Building Storey in one undo
  step; CAD.BIM.LEVEL gives the same type and IFC type at the same elevation.
- Classification (BIM_Classification): with one wall selected the dialog edits its classification; a class picked
  from the system tree and OK set StandardCode in one undo step; CAD.BIM.CLASSIFICATION with that code sets the twin.
  The isolated profile has no classification system, so the check writes a two-class system file into the profile's
  BIM/Classification folder first (fixture; the stock dialog reads it).
- IFC Elements (BIM_IfcElements): a wall row's IFC type cell double-clicked, Column typed into its combo editor and
  Return, OK -> one undo step; CAD.BIM.IFC_ELEMENTS with ifc_type Column gives the twin the same IfcType.
- IFC Export panel (FoamCAD_PublishIfc): every PUB.IFC_EXPORT key has a control (fields, the object table for
  objects / assignments class and storey, the storey elevation table, the file field for path).

Run: python <gui_slot.py> <token> --runtime c --script Test/p24_dfu_bim_gui_check.py --json <out>
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import p24_live as L  # noqa: E402

SYSTEM = "DfuTest"
CLASS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Classification>
<Item>
<ID>Pr_20</ID>
<Name>Structural products</Name>
<Item>
<ID>Pr_20_93</ID>
<Name>Unit structure products</Name>
</Item>
</Item>
<Item>
<ID>Pr_25</ID>
<Name>Wall products</Name>
</Item>
</Classification>
"""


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


def dialog_titles(live):
    return [d.get("title") for d in live.ui().get("dialogs") or []]


def wait_dialog(live, title_part, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        hit = next((t for t in dialog_titles(live) if t and title_part.lower() in t.lower()), None)
        if hit:
            return hit
        time.sleep(0.4)
    return None


def wait_gone(live, title, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if title not in dialog_titles(live):
            return True
        time.sleep(0.4)
    return False


def button_point(text, title):
    """(named anchor, [x, y]) of the visible QPushButton *text* in the top-level window titled *title*."""
    def get(_doc):
        from PySide6 import QtWidgets
        for top in _qt_live.top_level_widgets():
            if not top.isVisible() or top.windowTitle() != title:
                continue
            for b in top.findChildren(QtWidgets.QAbstractButton):
                if b.isVisible() and b.text().replace("&", "") == text:
                    anchor = b
                    while anchor is not None and not anchor.objectName():
                        anchor = anchor.parentWidget()
                    if anchor is None:
                        return None
                    c = b.mapTo(anchor, b.rect().center()) if anchor is not b else b.rect().center()
                    return anchor.objectName(), [c.x(), c.y()]
        return None
    return get


def click_button(live, lane, text, title, wait_ms=1200):
    """Click button *text* of dialog *title*: by item (a modal dialog's buttons), else by its point."""
    out, err = live.ptr(action="click", item=text, wait_ms=wait_ms)
    if not err:
        return out, err
    at = live.gui(button_point(text, title))
    lane.note("button %s of %s by item: %s; by point %s" % (text, title, str(out)[:160], at))
    if not at:
        return out, err
    return live.ptr(action="click", widget=at[0], point=at[1], wait_ms=wait_ms)


def cell_point(view_name, row, column, title=None, left=None):
    """(viewport anchor objectName, [x, y]) of cell (row, column) of the visible item view *view_name*."""
    def get(_doc):
        from PySide6 import QtWidgets
        tops = _qt_live.top_level_widgets()
        if title == HOST:  # the stock dialog hosted in the Options dock (A3-13)
            tops = [w for w in QtWidgets.QApplication.allWidgets() if w.objectName() == HOST]
        for top in tops:
            if not top.isVisible() or (title and title != HOST and top.windowTitle() != title):
                continue
            view = next((v for v in top.findChildren(QtWidgets.QAbstractItemView, view_name) if v.isVisible()), None)
            if view is None:
                continue
            model = _qt_live.view_model(view)
            parent = None
            index = model.index(row, column)
            view.scrollTo(index)  # PLAN-038 F-19-6: the list is as wide as the panel and scrolls by itself
            rect = view.visualRect(index)
            if not rect.isValid():
                return None
            anchor = view
            centre = rect.center()
            if left is not None:  # a check indicator sits at the cell's left edge
                centre.setX(rect.left() + left)
            point = view.viewport().mapTo(anchor, centre)
            return anchor.objectName(), [point.x(), point.y()], parent
        return None
    return get


def layer_props(name):
    def get(doc):
        o = doc.getObject(name)
        v = o.ViewObject
        group = [p.Name for p in o.InList if getattr(p, "Proxy", None) is not None
                 and type(p.Proxy).__name__ == "LayerContainer"]
        return {"type": o.TypeId, "proxy": type(o.Proxy).__name__, "label": o.Label,
                "visible": bool(v.Visibility), "line_width": round(float(v.LineWidth), 6),
                "draw_style": str(v.DrawStyle), "transparency": int(v.Transparency),
                "line_color": [round(c, 4) for c in v.LineColor[:3]],
                "shape_color": [round(c, 4) for c in v.ShapeColor[:3]],
                "line_print_color": [round(c, 4) for c in v.LinePrintColor[:3]] if hasattr(v, "LinePrintColor")
                else None, "container": bool(group)}
    return get


def new_layers(doc):
    return [o.Name for o in doc.Objects if getattr(o, "Proxy", None) is not None
            and type(o.Proxy).__name__ == "Layer"]


def same(lane, label, g, m, keys):
    diff = {k: (g.get(k), m.get(k)) for k in keys if g.get(k) != m.get(k)}
    return lane.check(not diff, label, diff or "")


# ---------------------------------------------------------------------------------------------- Layer Manager


HOST = "FoamCADOptions"


def layer_panel_open(live):
    return (live.ui().get("panel") or {}).get("tool_id") == "LayerManager"


def wait_layer_panel(live, open_, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if layer_panel_open(live) == open_:
            return True
        time.sleep(0.4)
    return False


def open_layer_manager(live, lane):
    """The stock Layer Manager, hosted modeless in the Options dock (PLAN-021 A3-13/A3-22): HOST when it shows."""
    live.esc_to_idle()
    out, err = live.open_tool("Draft_LayerManager", wait_ms=1500)
    shown = wait_layer_panel(live, True, 60.0)  # the first open imports the Draft GUI modules (~30 s)
    lane.note("layer manager: ribbon -> %s; hosted %s" % (str(out)[:160], shown))
    return HOST if shown else None


def layer_button(live, name, wait_ms=1000):
    return live.ptr(action="click", widget=name, wait_ms=wait_ms)


def editor_open(view_name, title):
    """Whether the item view *view_name* has a cell editor with the keyboard focus."""
    def get(_doc):
        from PySide6 import QtWidgets
        focus = QtWidgets.QApplication.focusWidget()
        parent = focus
        while parent is not None:
            if isinstance(parent, QtWidgets.QAbstractItemView) and parent.objectName() == view_name:
                return focus is not parent
            parent = parent.parentWidget()
        return False
    return get


def cell_value(view_name, row, column, title):
    def get(_doc):
        from PySide6 import QtWidgets
        tops = [w for w in QtWidgets.QApplication.allWidgets() if w.objectName() == HOST] if title == HOST else             [w for w in _qt_live.top_level_widgets() if w.windowTitle() == title]
        for top in tops:
            view = next((v for v in top.findChildren(QtWidgets.QAbstractItemView, view_name) if v.isVisible()), None)
            if view is not None:
                return str(_qt_live.view_model(view).index(row, column).data())
        return None
    return get


def type_in_cell(live, lane, title, row, column, text, tries=3):
    """Double-click cell (row, column), wait for its editor, select all, type *text*, Return; the cell must then
    show *text*. A try whose editor did not open (the second click of the double-click arrived before the view
    was ready) is made again and noted."""
    for attempt in range(1, tries + 1):
        at = live.gui(cell_point("tree", row, column, title))
        if not at:
            lane.note("layer manager: no cell (%d, %d)" % (row, column))
            return False
        live.ptr(action="double_click", widget=at[0], point=at[1], wait_ms=600)
        end = time.monotonic() + 4.0
        while not live.gui(editor_open("tree", title)) and time.monotonic() < end:
            time.sleep(0.2)
        live.keys("Ctrl+A", wait_ms=200)
        live.typ(text, wait_ms=300)
        live.keys("Return", wait_ms=500)
        shown = live.gui(cell_value("tree", row, column, title))
        if shown is not None and shown.split(".")[0] == text:
            if attempt > 1:
                lane.note("cell (%d, %d): typed on try %d" % (row, column, attempt))
            return True
        lane.note("cell (%d, %d) try %d shows %r, not %r" % (row, column, attempt, shown, text))
    return False


def case_layer_manager(live, lane):
    before = set(live.gui(new_layers))
    undo0 = live.gui(undo_names)
    title = open_layer_manager(live, lane)
    if not lane.check(title is not None, "Layer Manager: the stock dialog opens from the ribbon (Options dock)",
                      (live.ui().get("panel") or {}).get("title")):
        return
    live.shot("layer_manager_open")
    layer_button(live, "buttonNew", wait_ms=800)
    ok = type_in_cell(live, lane, title, 0, 1, "GuiLayer")
    # visibility tick (column 0): one click toggles the check state
    at = live.gui(cell_point("tree", 0, 0, title, left=10))
    if at:
        live.ptr(action="click", widget=at[0], point=at[1], wait_ms=500)
    live.shot("layer_manager_row")
    layer_button(live, "buttonOK", wait_ms=1500)
    closed = wait_layer_panel(live, False, 10.0)
    lane.check(ok and closed, "Layer Manager: row named and OK closes the dialog",
               (live.ui().get("panel") or {}).get("title"))
    new = sorted(set(live.gui(new_layers)) - before)
    if not lane.check(len(new) == 1, "Layer Manager: New + OK adds one layer", new):
        return
    lane.check(steps_since(live, undo0) == 1, "Layer Manager: one undo step", steps_since(live, undo0))
    g = live.gui(layer_props(new[0]))
    lane.note("layer manager: GUI layer %s" % g)
    lane.check(g["label"] == "GuiLayer" and g["visible"] is False, "Layer Manager: the layer has the typed name and "
               "the unticked visibility", g)
    before = set(live.gui(new_layers))
    ok, reply = live.ex("DRAFT.LAYER", action="create", name="McpLayer", line_color=g["line_color"],
                        shape_color=g["shape_color"], line_width=g["line_width"], draw_style=g["draw_style"],
                        transparency=g["transparency"], visible=False)
    mnew = sorted(set(live.gui(new_layers)) - before)
    if not lane.check(ok and len(mnew) == 1, "DRAFT.LAYER create with the row's values commits one layer",
                      str(reply)[:300]):
        return
    m = live.gui(layer_props(mnew[0]))
    same(lane, "route_diff: Layer Manager New and DRAFT.LAYER create give the same layer", g, m,
         ("type", "proxy", "visible", "line_width", "draw_style", "transparency", "line_color", "shape_color",
          "line_print_color", "container"))

    # edit the existing row: width, draw style, transparency, label
    title = open_layer_manager(live, lane)
    if not title:
        lane.check(False, "Layer Manager: reopens")
        return
    row = live.gui(lambda d: [o.Label for o in d.Objects if getattr(o, "Proxy", None) is not None
                              and type(o.Proxy).__name__ == "Layer"])
    lane.note("layer manager rows (document order): %s" % row)

    def row_of(_doc):
        from PySide6 import QtWidgets
        for top in QtWidgets.QApplication.allWidgets():
            if top.objectName() == HOST and top.isVisible():
                view = next(v for v in top.findChildren(QtWidgets.QAbstractItemView, "tree") if v.isVisible())
                model = _qt_live.view_model(view)
                return [model.item(r, 1).text() for r in range(model.rowCount())]
        return []
    labels = live.gui(row_of)
    r = labels.index("GuiLayer") if "GuiLayer" in labels else None
    if not lane.check(r is not None, "Layer Manager: the GUI layer is a row", labels):
        layer_button(live, "buttonCancel")
        return
    undo0 = live.gui(undo_names)
    type_in_cell(live, lane, title, r, 1, "GuiLayer2")
    type_in_cell(live, lane, title, r, 2, "4")
    type_in_cell(live, lane, title, r, 6, "40")
    # draw style: a combo editor; double-click opens it, then pick "Dashed" from its list
    at = live.gui(cell_point("tree", r, 3, title))
    if at:
        live.ptr(action="double_click", widget=at[0], point=at[1], wait_ms=600)
        out, err = live.typ("Dashed", wait_ms=500)  # the closed combo editor's keyboard search
        lane.note("layer manager: draw style typed -> %s / %s" % (str(out)[:160], str(err)[:160]))
        live.keys("Return", wait_ms=400)
    live.shot("layer_manager_edit")
    layer_button(live, "buttonOK", wait_ms=1500)
    wait_layer_panel(live, False, 10.0)
    lane.check(steps_since(live, undo0) == 1, "Layer Manager edit: one undo step", steps_since(live, undo0))
    g2 = live.gui(layer_props(new[0]))
    lane.note("layer manager: edited GUI layer %s" % g2)
    lane.check(g2["label"] == "GuiLayer2" and g2["line_width"] == 4.0 and g2["transparency"] == 40,
               "Layer Manager edit: label, width and transparency are written", g2)
    ok, reply = live.ex("DRAFT.LAYER", action="set", layer=mnew[0], name="McpLayer2", line_width=g2["line_width"],
                        draw_style=g2["draw_style"], transparency=g2["transparency"])
    lane.check(ok, "DRAFT.LAYER set commits", str(reply)[:300])
    m2 = live.gui(layer_props(mnew[0]))
    lane.check(m2["label"] == "McpLayer2", "DRAFT.LAYER set renames the layer", m2)
    same(lane, "route_diff: Layer Manager edit and DRAFT.LAYER set give the same layer", g2, m2,
         ("visible", "line_width", "draw_style", "transparency", "line_color", "shape_color", "container"))


# ---------------------------------------------------------------------------------------------- BIM Views


def storeys(doc):
    return [o.Name for o in doc.Objects if getattr(o, "IfcType", "") == "Building Storey"]


def storey_props(name):
    def get(doc):
        o = doc.getObject(name)
        return {"type": o.TypeId, "proxy": type(o.Proxy).__name__ if getattr(o, "Proxy", None) else None,
                "ifc_type": getattr(o, "IfcType", None), "z": round(float(o.Placement.Base.z), 6)}
    return get


def case_bim_views(live, lane):
    live.esc_to_idle()
    out, err = live.open_tool("BIM_Views", wait_ms=2000)
    docks = []
    for _ in range(10):
        docks = [d.get("objectName") for d in live.ui().get("docks") or []]
        if "BIM Views Manager" in docks:
            break
        time.sleep(0.5)
    lane.note("bim views: ribbon -> %s; docks %s" % (str(out)[:160], docks))
    if not lane.check("BIM Views Manager" in docks, "Levels & Views: the stock BIM Views dock opens from the ribbon",
                      docks):
        return
    live.shot("bim_views_dock")
    before = set(live.gui(storeys))
    undo0 = live.gui(undo_names)

    def tree_point(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "BIM Views Manager")
        tree = dock.findChild(QtWidgets.QTreeWidget, "tree")
        r = tree.viewport().rect()
        p = tree.viewport().mapTo(dock, r.center())
        return [p.x(), r.bottom() - 4 + tree.viewport().mapTo(dock, r.topLeft()).y() - r.top()]
    at = live.gui(tree_point)
    found, clicked = None, None
    for _attempt in range(4):
        out, err = live.ptr(action="click", button="right", widget="BIM Views Manager", point=at, wait_ms=400)
        entries = live.menu_entries()
        found = live.entry(entries, "New Level")
        if found:
            clicked = live.ptr(action="click", item=found.get("text"), wait_ms=1500)
            if not live.entry_missed(*clicked):
                break
        time.sleep(0.6)
    lane.note("bim views: menu entry %s -> %s" % (found, str(clicked)[:200]))
    new = []
    for _ in range(10):
        new = sorted(set(live.gui(storeys)) - before)
        if new:
            break
        time.sleep(0.4)
    if not lane.check(len(new) == 1, "Levels & Views: New Level adds one Building Storey", new):
        return
    lane.check(steps_since(live, undo0) == 1, "Levels & Views: one undo step", steps_since(live, undo0))
    g = live.gui(storey_props(new[0]))
    before = set(live.gui(storeys))
    ok, reply = live.ex("CAD.BIM.LEVEL", elevation=live.mm(g["z"]))
    mnew = sorted(set(live.gui(storeys)) - before)
    if not lane.check(ok and len(mnew) == 1, "CAD.BIM.LEVEL commits one level", str(reply)[:300]):
        return
    m = live.gui(storey_props(mnew[0]))
    same(lane, "route_diff: BIM Views New Level and CAD.BIM.LEVEL give the same level", g, m,
         ("type", "proxy", "ifc_type", "z"))

    def close_dock(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "BIM Views Manager")
        if dock is not None:
            dock.hide()
    live.gui(close_dock)


# ---------------------------------------------------------------------------------------------- Classification


def write_system(_doc):
    import FoamApp
    folder = Path(FoamApp.getUserAppDataDir()) / "BIM" / "Classification"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (SYSTEM + ".xml")
    path.write_text(CLASS_XML, encoding="utf-8")
    FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Arch").SetString("DefaultClassificationSystem", SYSTEM)
    return str(path)


def walls(live, *labels):
    out = []
    for i, label in enumerate(labels):
        before = set(live.gui(names))
        ok, reply = live.ex("CAD.BIM.WALL", start=[live.mm(0), live.mm(3000 * i), live.mm(0)],
                            end=[live.mm(4000), live.mm(3000 * i), live.mm(0)], label=label)
        made = sorted(set(live.gui(names)) - before)
        made = [n for n in made if live.gui(lambda d, n=n: d.getObject(n).Label) == label] or made
        out.append(made[0] if ok and made else None)
    return out


def case_classification(live, lane):
    path = live.gui(write_system)
    lane.note("classification: system file %s" % path)
    gw, mw = walls(live, "ClassWallG", "ClassWallM")
    if not lane.check(gw and mw, "Classification: fixture walls", (gw, mw)):
        return
    live.esc_to_idle()
    live.select(gw)
    time.sleep(1.0)
    undo0 = live.gui(undo_names)
    out, err = live.open_tool("BIM_Classification", wait_ms=2000)
    title = wait_dialog(live, "Editing") or wait_dialog(live, "Classification", 2)
    lane.note("classification: ribbon -> %s; dialog %s" % (str(out)[:160], title))
    if not lane.check(title is not None, "Classification: the stock dialog opens from the ribbon",
                      dialog_titles(live)):
        return
    live.shot("classification_open")
    code_text = "Pr_25 Wall products"
    out, err = live.ptr(action="click", widget="treeClass", item=code_text, wait_ms=600)
    lane.note("classification: class row -> %s" % str(out)[:200])
    click_button(live, lane, "OK", title, wait_ms=1500)
    wait_gone(live, title)
    code = live.gui(lambda d: d.getObject(gw).StandardCode)
    want = SYSTEM + " " + code_text
    lane.check(code == want, "Classification: OK writes the picked class as the wall's code", code)
    lane.check(steps_since(live, undo0) == 1, "Classification: one undo step", steps_since(live, undo0))
    ok, reply = live.ex("CAD.BIM.CLASSIFICATION", objects=[mw], code=code or want)
    m = live.gui(lambda d: d.getObject(mw).StandardCode)
    lane.check(ok and m == code, "route_diff: Classification dialog and CAD.BIM.CLASSIFICATION give the same code",
               "GUI %r MCP %r %s" % (code, m, "" if ok else str(reply)[:200]))


# ---------------------------------------------------------------------------------------------- IFC Elements


def case_ifc_elements(live, lane):
    gw, mw = walls(live, "ElemWallG", "ElemWallM")
    if not lane.check(gw and mw, "IFC Elements: fixture walls", (gw, mw)):
        return
    live.esc_to_idle()
    live.gui(lambda d: __import__("FoamGui").Selection.clearSelection())
    undo0 = live.gui(undo_names)
    out, err = live.open_tool("BIM_IfcElements", wait_ms=2000)
    title = wait_dialog(live, "IFC")
    lane.note("ifc elements: ribbon -> %s; dialog %s" % (str(out)[:160], title))
    if not lane.check(title is not None, "IFC Elements: the stock dialog opens from the ribbon", dialog_titles(live)):
        return
    live.shot("ifc_elements_open")
    out, err = live.ptr(action="click", widget="tree", item="ElemWallG", wait_ms=600)
    lane.note("ifc elements: row -> %s" % str(out)[:200])
    # the row's IFC type cell (the dialog's "Double-click the IFC type to change"): its combo editor takes the
    # keyboard search and Return commits it once. The "Change type" combo above applies every intermediate
    # entry of a keyboard search and its rebuild drops the row selection, and an item click in its 130-entry
    # list fails in the input tool (proposed_rows P24-DFU-003), so the cell editor is the route a person uses.
    def row_index(_doc):
        from PySide6 import QtWidgets
        for top in _qt_live.top_level_widgets():
            if top.isVisible() and top.windowTitle() == title:
                view = next(v for v in top.findChildren(QtWidgets.QAbstractItemView, "tree") if v.isVisible())
                model = _qt_live.view_model(view)
                return next((r for r in range(model.rowCount()) if model.index(r, 0).data() == "ElemWallG"), None)
        return None

    def cell_text(_doc):
        from PySide6 import QtWidgets
        for top in _qt_live.top_level_widgets():
            if top.isVisible() and top.windowTitle() == title:
                view = next(v for v in top.findChildren(QtWidgets.QAbstractItemView, "tree") if v.isVisible())
                model = _qt_live.view_model(view)
                r = next((r for r in range(model.rowCount()) if model.index(r, 0).data() == "ElemWallG"), None)
                return None if r is None else model.index(r, 1).data()
        return None

    picked = None
    for _attempt in range(3):
        r = live.gui(row_index)
        at = live.gui(cell_point("tree", r, 1, title)) if r is not None else None
        if not at:
            lane.note("ifc elements: no IFC type cell for ElemWallG (row %s)" % r)
            break
        live.ptr(action="double_click", widget=at[0], point=at[1], wait_ms=700)
        out, err = live.typ("Column", wait_ms=500)
        lane.note("ifc elements: Column typed -> %s / %s" % (str(out)[:160], str(err)[:200]))
        live.keys("Return", wait_ms=700)
        picked = live.gui(cell_text)
        if picked == "Column":
            break
    lane.note("ifc elements: Column pick -> %s" % str(picked)[:200])
    live.shot("ifc_elements_row")
    click_button(live, lane, "OK", title, wait_ms=1500)
    wait_gone(live, title)
    g = live.gui(lambda d: d.getObject(gw).IfcType)
    lane.check(g == "Column", "IFC Elements: OK writes the picked type", g)
    lane.check(steps_since(live, undo0) == 1, "IFC Elements: one undo step", steps_since(live, undo0))
    ok, reply = live.ex("CAD.BIM.IFC_ELEMENTS", elements=[{"object": mw, "ifc_type": g or "Column"}])
    m = live.gui(lambda d: d.getObject(mw).IfcType)
    lane.check(ok and m == g, "route_diff: IFC Elements dialog and CAD.BIM.IFC_ELEMENTS give the same type",
               "GUI %r MCP %r %s" % (g, m, "" if ok else str(reply)[:200]))


# ---------------------------------------------------------------------------------------------- IFC Export panel


IFC_TABLES = {"path": "FoamCADIfcPath", "objects": "FoamCADIfcObjects", "assignments": "FoamCADIfcObjects",
              "storey_elevations": "FoamCADIfcStoreyElevations", "site_offset": "site_offset_x"}


def case_ifc_panel(live, lane):
    from foamcad.facade.params import DECLARED
    keys = sorted(DECLARED["PUB.IFC_EXPORT"])
    ok, _reply = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="IfcBox", length=live.mm(10), width=live.mm(10),
                         height=live.mm(10))
    live.esc_to_idle()
    live.open_tool("FoamCAD_PublishIfc", wait_ms=1500)
    panel = live.panel()
    live.shot("ifc_export_panel")
    if not lane.check(panel.get("tool_id") == "PublishIfc" or "IFC" in str(panel.get("title")),
                      "IFC Export: the panel opens", panel.get("title")):
        return

    def visible(name):
        def get(_doc):
            import FoamGui
            from PySide6 import QtWidgets
            dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            w = dock.findChild(QtWidgets.QWidget, name) if dock is not None else None
            return w is not None
        return get
    for key in keys:
        has = live.has_key(key, panel) or (key in IFC_TABLES and live.gui(visible(IFC_TABLES[key])))
        lane.check(has, "IFC Export: the panel has a control for '%s'" % key)
    live.esc_to_idle()


def scenario(live, lane):
    def guarded(fn, *args):
        try:
            return fn(live, lane, *args)
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
            import traceback
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % fn.__name__, "%s: %s" % (type(exc).__name__, exc))
            for t in dialog_titles(live):
                live.keys("Escape", wait_ms=400)
            live.esc_to_idle()
            return None

    only = [c for c in os.environ.get("P24_DFU_CASES", "").split(",") if c]
    for name, fn in (("layer", case_layer_manager), ("views", case_bim_views), ("class", case_classification),
                     ("elements", case_ifc_elements), ("ifc", case_ifc_panel)):
        if not only or name in only:
            guarded(fn)
    lane.note("input retries: %s" % live.__dict__.get("retries", []))


L.run(scenario, "p24_dfu_bim_gui_check", timeout=800)
