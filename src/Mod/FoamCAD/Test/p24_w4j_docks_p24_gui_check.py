# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-J: docks, default layout, fonts and the Structure dock side tabs (live).

Rows: BUG-2814 (default layout), BUG-2861 (Display > Panels toggles), BUG-2862 (Structure dock labels), BUG-2887
(tree font), BUG-2888 (Layers tab manages layers), BUG-2889 (Views tab saves views), BUG-2897 (ribbon font sizes),
BUG-3126 (a compacted split button's middle runs its command).

The tools under test are driven only through the MCP input tools (ribbon buttons, the Structure dock's tabs, lists
and buttons). The GUI thread is only read (geometry, fonts, visibility, document objects), and the window is resized
to a 1366x768 screen's frame for the layout row, as a person with that screen would see it.
Run: python <gui_slot.py> <token> --runtime f --script Test/p24_w4j_docks_p24_gui_check.py --json <path>
"""
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

SCREEN = (1366, 768)


def _qt():
    from PySide6 import QtCore, QtWidgets
    return QtCore, QtWidgets


def window_read(_doc):
    """Window, canvas and dock geometry as drawn now."""
    import FoamGui
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    mdi = window.findChild(QtWidgets.QMdiArea)
    docks = []
    for dock in window.findChildren(QtWidgets.QDockWidget):
        if dock.isVisible() and not dock.isFloating():
            docks.append({"name": dock.objectName(), "area": int(window.dockWidgetArea(dock).value
                                                                  if hasattr(window.dockWidgetArea(dock), "value")
                                                                  else window.dockWidgetArea(dock)),
                          "geometry": [dock.x(), dock.y(), dock.width(), dock.height()]})
    frame = window.frameGeometry()
    return {"window": [window.width(), window.height()], "frame": [frame.width(), frame.height()],
            "canvas": [mdi.width(), mdi.height()] if mdi is not None else None, "docks": docks}


def resize_to_screen(_doc):
    """Show the window as it would fill a 1366x768 screen's work area (frame included)."""
    import FoamGui
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    window.showNormal()
    QtWidgets.QApplication.processEvents()
    frame, inner = window.frameGeometry(), window.geometry()
    extra_w, extra_h = frame.width() - inner.width(), frame.height() - inner.height()
    window.resize(SCREEN[0] - extra_w, SCREEN[1] - extra_h)
    window.move(0, 0)
    for _ in range(5):
        QtWidgets.QApplication.processEvents()
    return [window.width(), window.height()]


def split_faces(_doc):
    """BUG-3126: every compacted (icon-only) split button on the current ribbon page: where its drop-down strip
    starts, and whether the middle of the button is on its face (runs the command) rather than the strip."""
    import FoamGui
    QtCore, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    out = []
    for scroll in window.findChildren(QtWidgets.QScrollArea):
        if not scroll.isVisible():
            continue
        for box in getattr(scroll, "_foamcad_groups", ()):
            if not getattr(box, "_foamcad_compact", False) or not box.isVisible():
                continue
            for column in box._foamcad_columns:
                for b in column:
                    if b.menu() is None or not b.isVisible():
                        continue
                    opt = QtWidgets.QStyleOptionToolButton()
                    b.initStyleOption(opt)
                    strip = b.style().subControlRect(QtWidgets.QStyle.CC_ToolButton, opt,
                                                     QtWidgets.QStyle.SC_ToolButtonMenu, b)
                    out.append({"name": b.objectName(), "width": b.width(), "strip_x": strip.x(),
                                "centre_on_face": b.width() // 2 < strip.x()})
    return out


def settled(live, pred, timeout=8.0):
    """The Layer rows once *pred(rows)* holds (a facade command commits after the click returns), or at timeout."""
    end = time.time() + timeout
    while True:
        rows = live.gui(layers)
        if pred(rows) or time.time() > end:
            return rows
        time.sleep(0.3)


def restore_window(_doc):
    """Back to the maximised window the rest of the run uses (the ribbon compacts groups in a narrow one)."""
    import FoamGui
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    window.showMaximized()
    for _ in range(5):
        QtWidgets.QApplication.processEvents()
    return [window.width(), window.height()]


def panel_click(live, action, wait_ms=1200):
    """Click a Display > Panels control (BUG-3187: the shared open_tool names its ':' as '_')."""
    return live.open_tool(action, wait_ms=wait_ms)


def report_state(_doc):
    """Whether the one report view widget is on screen, and in which dock."""
    import FoamGui
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    view = window.findChild(QtWidgets.QTextEdit, "Report view")
    if view is None:
        return {"exists": False}
    host = view.parent()
    while host is not None and not isinstance(host, QtWidgets.QDockWidget):
        host = host.parent()
    return {"exists": True, "visible": view.isVisible(), "dock": host.objectName() if host is not None else None}


def structure_state(_doc):
    import FoamGui
    _, QtWidgets = _qt()
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    return {"exists": dock is not None, "visible": bool(dock is not None and dock.isVisible())}


def plain(text):
    return re.sub(r"<[^>]+>", " ", str(text or "")).replace("&nbsp;", " ").strip()


def panels_tips(_doc):
    import FoamGui
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    out = {}
    for action in ("ui:structure", "ui:options", "ui:properties", "ui:report-view", "ui:selection-view"):
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action.replace(":", "_"))
        out[action] = (getattr(button, "_foamcad_label", None), button.toolTip()) if button is not None else None
    return out


def fonts_read(_doc):
    """Point sizes: application, Structure tree, ribbon buttons and ribbon group captions."""
    import FoamGui
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    app_font = QtWidgets.QApplication.font()
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    tree = getattr(dock, "_foamcad_native_tree", None) if dock is not None else None
    sizes, captions = {}, {}
    for button in window.findChildren(QtWidgets.QToolButton):
        if button.objectName().startswith("FoamCADRibbon_"):
            size = round(button.font().pointSizeF(), 2)
            sizes.setdefault(size, []).append(button.objectName())
    for label in window.findChildren(QtWidgets.QLabel):
        if label.objectName().startswith("FoamCADRibbonCaption_"):
            size = round(label.font().pointSizeF(), 2)
            captions.setdefault(size, []).append(label.objectName())
    tab_bar = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    return {"app": round(app_font.pointSizeF(), 2), "app_family": app_font.family(),
            "tree": round(tree.font().pointSizeF(), 2) if tree is not None else None,
            "tree_family": tree.font().family() if tree is not None else None,
            "tree_item": round(tree.topLevelItem(0).font(0).pointSizeF(), 2)
            if tree is not None and tree.topLevelItemCount() else None,
            "buttons": {str(k): (len(v), v[:6]) for k, v in sizes.items()},
            "captions": {str(k): (len(v), v[:3]) for k, v in captions.items()},
            "tabs": round(tab_bar.tabBar().font().pointSizeF(), 2) if tab_bar is not None else None}


def side_tabs(_doc):
    """Buttons and list rows of each Structure side tab, and whether a list row is cut off."""
    import FoamGui
    QtCore, QtWidgets = _qt()
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    tabs = dock._foamcad_tabs
    out = {}
    for index in range(tabs.count()):
        key = tabs.tabBar().tabData(index) or tabs.tabText(index)
        page = tabs.widget(index)
        buttons = [(b.text(), b.objectName(), b.toolTip()) for b in page.findChildren(QtWidgets.QPushButton)]
        lists = page.findChildren(QtWidgets.QListWidget)
        rows = []
        for widget in lists:
            for row in range(widget.count()):
                item = widget.item(row)
                rect = widget.visualItemRect(item)
                rows.append({"text": item.text(), "width": rect.width(), "viewport": widget.viewport().width(),
                             "hbar": widget.horizontalScrollBar().isVisible(),
                             "fits": widget.fontMetrics().horizontalAdvance(item.text()) <= widget.viewport().width()
                             or widget.wordWrap()})
        out[str(key)] = {"buttons": buttons, "rows": rows,
                         "list": lists[0].objectName() if lists else None}
    return out


def layers(_doc):
    doc = _doc
    return sorted((o.Name, o.Label, sorted(m.Name for m in (getattr(o, "Group", None) or ())))
                  for o in doc.Objects if getattr(getattr(o, "Proxy", None), "Type", "") == "Layer")


def scenario(live, lane):
    # ---- default layout at 1366x768 (BUG-2814): first, before any panel is toggled
    size = live.gui(resize_to_screen)
    time.sleep(0.5)
    shape = live.gui(window_read)
    lane.note("layout at %s: %s" % (size, shape))
    live.shot("layout-1366x768")
    canvas = (shape.get("canvas") or [0, 0])[1]
    # ---- compacted split buttons in the 1366-wide window (BUG-3126)
    # PLAN-034 changed what each tab holds, so the tabs with split buttons are all read, not Assembly alone
    faces = []
    for label in ("Assembly", "Design", "Sketch", "Surface", "Display", "Drawing", "Drafting"):
        live.tab(label)
        time.sleep(0.3)
        faces += [dict(f, tab=label) for f in live.gui(split_faces)]
    lane.note("compact split buttons: %s" % faces)
    lane.check(faces and all(f["centre_on_face"] for f in faces),
               "BUG-3126: a compacted split button's middle runs its command (the drop-down is only its strip)",
               [f for f in faces if not f["centre_on_face"]] or faces)
    lane.note("restored window: %s" % live.gui(restore_window))
    time.sleep(0.5)
    lane.check(canvas >= 0.6 * SCREEN[1],
               "BUG-2814: the 3D canvas is at least 60%% of a 1366x768 screen's height (%d px of %d)"
               % (canvas, SCREEN[1]), shape)
    # ---- fonts (BUG-2887, BUG-2897)
    fonts = live.gui(fonts_read)
    lane.note("fonts: %s" % fonts)
    lane.check(fonts["tree"] is not None and abs(fonts["tree"] - fonts["app"]) < 0.01,
               "BUG-2887: the Structure tree uses the interface font size (%s pt, interface %s pt)"
               % (fonts["tree"], fonts["app"]))
    lane.check(len(fonts["buttons"]) == 1,
               "BUG-2897: every ribbon button has one font size", sorted(fonts["buttons"]))
    lane.check(set(fonts["captions"]) <= set(fonts["buttons"]),
               "BUG-2897: the ribbon group captions use the buttons' font size",
               {"captions": sorted(fonts["captions"]), "buttons": sorted(fonts["buttons"])})

    # ---- Display > Panels tooltips (BUG-2861)
    tips = live.gui(panels_tips)
    for action, pair in tips.items():
        label, tip = pair or (None, "")
        lane.check(pair is not None and plain(tip) and plain(tip).lower() != str(label).lower()
                   and len(plain(tip)) > len(str(label)) + 8,
                   "BUG-2861: the %s button's tooltip says what it does, not only its label" % action, plain(tip))

    # ---- Structure side tabs (BUG-2862, BUG-2888, BUG-2889)
    tabs = live.gui(side_tabs)
    lane.note("side tabs: %s" % {k: [b[0] for b in v["buttons"]] for k, v in tabs.items()})
    layer_buttons = [b[0] for b in tabs.get("Layers", {}).get("buttons", [])]
    view_buttons = [b[0] for b in tabs.get("Views", {}).get("buttons", [])]
    lane.check(not {"Toggle grid", "Toggle axes"} & set(layer_buttons),
               "BUG-2862: the grid and axes toggles are not on the Layers tab", layer_buttons)
    lane.check("Isometric" in view_buttons and "Axonometric" not in view_buttons,
               "BUG-2862: the Views tab calls the view Isometric, as the ribbon does", view_buttons)
    lane.check(all(any(word in " ".join(layer_buttons).lower() for word in alts) for alts in
                   (("new",), ("rename",), ("delete",), ("add selection", "assign"))),
               "BUG-2888: the Layers tab has New, Rename, Delete and Add-selection controls", layer_buttons)
    lane.check(any("save" in b.lower() for b in view_buttons), "BUG-2889: the Views tab has a Save view button",
               view_buttons)

    # Views tab placeholder (input tools: click the Views tab)
    live.ptr(action="click", widget="FoamCADStructureTabs", item="Views", wait_ms=600)
    tabs = live.gui(side_tabs)
    rows = tabs.get("Views", {}).get("rows", [])
    lane.note("Views rows: %s" % rows)
    lane.check(rows and all(r["fits"] and not r["hbar"] for r in rows),
               "BUG-2889: the Views placeholder is shown whole (no clipped text, no sideways scroll bar)", rows)
    hint = " ".join(r["text"] for r in rows)
    lane.check("View > Named Views" not in hint or "Display" in hint,
               "BUG-2862: the Views hint names where Save View really is", hint)

    # ---- Layers tab: create, add selection, rename, delete through its own controls (BUG-2888)
    made_box = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="LBox", length=live.mm(20), width=live.mm(20),
                       height=live.mm(10))
    lane.check(made_box[0] and live.gui(lambda d: d.getObject("LBox") is not None),
               "fixture: the body LBox is made", str(made_box[1])[:300])
    live.ptr(action="click", widget="FoamCADStructureTabs", item="Layers", wait_ms=600)
    before, undo0 = live.gui(layers), live.undo()
    out = live.ptr(action="click", widget="FoamCADStructureNewlayer", wait_ms=1500)
    panel = live.panel()
    if panel.get("fields"):
        live.set_field("name", "LayerJ", then=None)
        live.commit("Done", wait_ms=2500)
        live.wait_closed()
    after = live.gui(layers)
    made = [row for row in after if row not in before]
    lane.check(len(made) == 1 and made[0][1] == "LayerJ" and live.undo() == (undo0 or 0) + 1,
               "BUG-2888: New layer creates one layer named as typed, one undo step", "%s undo %s->%s %s"
               % (made, undo0, live.undo(), str(out)[:160]))
    if made:
        layer_name = made[0][0]
        live.select("LBox")
        live.ptr(action="click", widget="FoamCADStructureListLayers", item="LayerJ  (0)", wait_ms=500)
        undo1 = live.undo()
        live.ptr(action="click", widget="FoamCADStructureAddselection", wait_ms=1500)
        rows = settled(live, lambda rs: any(r[0] == layer_name and "LBox" in r[2] for r in rs))
        row = next((r for r in rows if r[0] == layer_name), None)
        lane.check(row is not None and "LBox" in row[2] and live.undo() == (undo1 or 0) + 1,
                   "BUG-2888: Add selection puts the selected body on the chosen layer, one undo step",
                   "%s undo %s->%s" % (row, undo1, live.undo()))
        live.ptr(action="click", widget="FoamCADStructureListLayers", item="LayerJ  (1)", wait_ms=500)
        undo2 = live.undo()
        live.ptr(action="click", widget="FoamCADStructureRename", wait_ms=800)
        live.keys("Ctrl+A", wait_ms=100)
        live.typ("Walls", wait_ms=200)
        live.keys("Return", wait_ms=1500)
        rows = settled(live, lambda rs: any(r[0] == layer_name and r[1] == "Walls" for r in rs))
        row = next((r for r in rows if r[0] == layer_name), None)
        lane.check(row is not None and row[1] == "Walls" and live.undo() == (undo2 or 0) + 1,
                   "BUG-2888: Rename renames the layer in place, one undo step",
                   "%s undo %s->%s" % (row, undo2, live.undo()))
        live.ptr(action="click", widget="FoamCADStructureListLayers", item="Walls  (1)", wait_ms=500)
        undo3 = live.undo()
        live.ptr(action="click", widget="FoamCADStructureDeletelayer", wait_ms=1500)
        rows = settled(live, lambda rs: not any(r[0] == layer_name for r in rs))
        kept = live.gui(lambda d: d.getObject("LBox") is not None)
        lane.check(not any(r[0] == layer_name for r in rows) and kept and live.undo() == (undo3 or 0) + 1,
                   "BUG-2888: Delete layer removes the layer and keeps its bodies, one undo step",
                   "%s body kept %s undo %s->%s" % (rows, kept, undo3, live.undo()))

    # ---- Views tab: Save view through its button (BUG-2889)
    live.ptr(action="click", widget="FoamCADStructureTabs", item="Views", wait_ms=600)
    live.ptr(action="click", widget="FoamCADStructureSaveview", wait_ms=1500)
    live.keys("Ctrl+A", wait_ms=100)
    live.typ("ViewJ", wait_ms=200)
    live.keys("Return", wait_ms=1500)
    end = time.time() + 8.0  # the routed CAD.CAMERA.SET commits after the dialog closes
    while True:
        rows = live.gui(side_tabs).get("Views", {}).get("rows", [])
        if any(r["text"] == "ViewJ" for r in rows) or time.time() > end:
            break
        time.sleep(0.3)
    lane.check(any(r["text"] == "ViewJ" for r in rows),
               "BUG-2889: Save view on the Views tab saves the camera and lists it", rows)

    # ---- Display > Panels toggles (BUG-2861)
    seen = [live.gui(report_state)]
    for _ in range(2):
        lane.note("report-view click: %s" % (panel_click(live, "ui:report-view"),))
        seen.append(live.gui(report_state))
    lane.note("report view: %s" % seen)
    lane.check(seen[1].get("visible") != seen[2].get("visible") and seen[1].get("visible") != seen[0].get("visible"),
               "BUG-2861: Report View toggles the report on and off", seen)
    if seen[-1].get("visible"):
        panel_click(live, "ui:report-view")
    seen = [live.gui(structure_state)]
    for _ in range(2):
        lane.note("structure click: %s" % (panel_click(live, "ui:structure"),))
        seen.append(live.gui(structure_state))
    lane.note("structure: %s" % seen)
    lane.check(seen[0]["visible"] != seen[1]["visible"] and seen[1]["visible"] != seen[2]["visible"],
               "BUG-2861: Structure toggles the dock off and on", seen)
    if not seen[-1]["visible"]:
        panel_click(live, "ui:structure")

    lane.note("input retries under load: %s" % getattr(live, "retries", []))


L.run(scenario, "p24_w4j_docks_p24_gui_check")
