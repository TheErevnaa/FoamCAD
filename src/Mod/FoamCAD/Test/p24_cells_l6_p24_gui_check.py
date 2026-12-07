# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 4, lane CELLS: the L4/L6 ledger cells the lane re-runs (open_tool_cells.csv, fix_lane W3-E) that
no earlier lane check covers.

- T646 (BIM) / T723 (Publish) IFC Export options: the panel opened from each tab has the object table (the
  ``assignments``: Export / Object / IFC class / Storey) and the storey-elevation table; a class picked in the table
  and an elevation typed in it are sent as ``assignments`` and ``storey_elevations``, and the same command over MCP
  writes the same file (route_diff of the document plus the written storeys).
- T656 Detect Openings diff: the GUI commit is read-only (no undo step) and so is the MCP call (no revision).
- T427 Measure with two bodies (BUG-2787): Done sends both bodies.
- T721 CFD Geometry diff: the manifest the GUI writes names the document, as the MCP one does (BUG-2804).

Every tool is opened from its ribbon control with the MCP input tools; harness/panel_fields.Recorder records the
facade command the GUI built and the same command is replayed over MCP.
Run: python <gui_slot.py> <token> --runtime a --script Test/p24_cells_l6_p24_gui_check.py --json <out>
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import panel_fields, route_diff  # noqa: E402
import FoamApp as App  # noqa: E402

RECORDER = panel_fields.Recorder()
ROWS = {}
UNITS = {"mm", "cm", "m", "in", "ft", "deg", "rad", "um", "km"}


def unplain(value):
    from foamcad.facade import Quantity
    if isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], (int, float)) and not isinstance(value[0], bool) \
                and value[1] in UNITS:
            return Quantity(value[0], value[1])
        return [unplain(v) for v in value]
    if isinstance(value, dict):
        return {k: unplain(v) for k, v in value.items()}
    return value


def use_doc(live, tag):
    made, err = live.c.tool("document_create", name=tag, pid=os.getpid())
    assert not err, made
    live.c.tool("session_attach", session_id=made["session_id"])
    live.made = made

    def activate(doc):
        import FoamGui
        App.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        FoamGui.Selection.clearSelection()
        return doc.Name
    live.gui(activate)
    return made["document"]


def wait_for(test, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.4)
    return False


def close_dialogs(live, presses=4):
    for _ in range(presses):
        if wait_for(lambda: not live.ui().get("dialogs"), 4):
            return True
        live.keys("Escape", wait_ms=500)
        if wait_for(lambda: not live.ui().get("dialogs"), 3):
            return True
        live.ptr(action="click", item="Cancel", wait_ms=500)
    return not live.ui().get("dialogs")


def undo_count(live):
    return live.gui(lambda doc: doc.UndoCount)


def sent(mark, op):
    return [c for c in RECORDER.commits(mark) if c["command_id"] == op]


def settle(live, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not live.active().get("options_tool"):
            return True
        time.sleep(0.5)
    return False


def options_text(_doc=None):
    """The options dock's visible label texts (target line, status), for a Done that commits nothing."""
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    if dock is None or not dock.isVisible():
        return None
    return [label.text()[:200] for label in dock.findChildren(QtWidgets.QLabel) if label.isVisible() and label.text()]


def ifc_case(live, lane, tab):
    tag = "Ifc" + tab
    out_dir = Path(tempfile.mkdtemp(prefix="p24cells-ifc-"))
    use_doc(live, "G" + tag)
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Slab", length=mm(4000), width=mm(3000), height=mm(200))
    live.esc_to_idle()
    settle(live)  # the new box's selection lands before the tool opens, as it has for a person
    live.tab(tab)
    live.ptr(action="click", widget="FoamCADRibbon_FoamCAD_PublishIfc", wait_ms=2500)
    objects = (live.c.tool("input_probe", widget="FoamCADIfcObjects")[0].get("widget") or {})
    elev = (live.c.tool("input_probe", widget="FoamCADIfcStoreyElevations")[0].get("widget") or {})
    live.shot("%s-panel" % tag)
    lane.note("%s: objects table %s; elevations table %s" % (tag, str(objects)[:300], str(elev)[:300]))
    lane.check(bool(objects.get("visible", objects)), "%s: IFC Export shows the object table (assignments)" % tag,
               objects)
    lane.check(bool(elev.get("visible", elev)), "%s: IFC Export shows the storey-elevation table" % tag, elev)
    if not objects or not elev:
        live.esc_to_idle()
        return

    # the table cells are set with the input tools: the class combo of row 0, then the elevation row 0
    def cell_rects(doc):
        import FoamGui
        from PySide6 import QtWidgets
        win = FoamGui.getMainWindow()
        t = win.findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
        e = win.findChild(QtWidgets.QTableWidget, "FoamCADIfcStoreyElevations")

        def centre(table, r, c):
            rect = table.visualRect(_qt_live.view_model(table).index(r, c))
            p = table.viewport().mapTo(table, rect.center())
            return [p.x(), p.y()]

        def widget_centre(table, r, c):  # the cell's own widget (the class box), where a person clicks
            w = table.cellWidget(r, c)
            if w is None:
                return centre(table, r, c)
            p = w.mapTo(table, w.rect().center())
            return [p.x(), p.y()]
        return {"class": widget_centre(t, 0, 2), "storey": centre(t, 0, 3), "elev_name": centre(e, 0, 0),
                "elev_mm": centre(e, 0, 1)}
    at = live.gui(cell_rects)

    def class_now(doc):
        import FoamGui
        from PySide6 import QtWidgets
        t = FoamGui.getMainWindow().findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
        w = t.cellWidget(0, 2) if t is not None else None
        return w.currentText() if w is not None else None  # None: the table is being rebuilt or is gone

    def class_focus(doc):  # is the keyboard on the class box of row 0, or on another widget?
        import FoamGui
        from PySide6 import QtWidgets
        t = FoamGui.getMainWindow().findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
        f = QtWidgets.QApplication.focusWidget()
        w = t.cellWidget(0, 2) if t is not None else None
        p = QtWidgets.QApplication.focusWidget()
        chain = []
        while p is not None and len(chain) < 4:
            chain.append("%s:%s" % (type(p).__name__, p.objectName()))
            p = p.parentWidget()
        hit = t.childAt(*at["class"]) if t is not None else None
        return "focus %s %r is class box %s; items %s; chain %s; childAt %s; class box geometry %s visible %s" % (
            type(f).__name__, f.objectName() if f else None, f is w,
            [f.itemText(i) for i in range(min(f.count(), 4))] if hasattr(f, "count") else None, chain,
            type(hit).__name__ if hit else None, w.geometry().getRect() if w else None,
            w.isVisible() if w else None)
    picks = []
    for attempt in range(3):  # not the class the label maps to, so a change is sent
        # a sent click on the cell focuses the class box but does not open its list, and the input tools do not
        # read the rows of a combo's popup list (r0..r5: MISSING_REFERENCE). A sent Down did not move it (r6), so
        # one wheel notch down on the box moves it to the next entry, IfcWall, as a person's mouse wheel does.
        # Never Esc here: it closes the tool.
        # the click opens the box's list (a sent press does not move the keyboard focus: ifc-w2..w4 found it on
        # the storey box); the keys then go to the open list, as a person's do: one row down, take it. Nothing
        # may run on the GUI thread in between, or the list closes.
        live.ptr(action="click", widget="FoamCADIfcObjects", point=at["class"], wait_ms=600)
        if attempt == 2:
            picks.append(str(live.ui().get("menus"))[:300])
        live.keys("Down", wait_ms=300)
        live.keys("Return", wait_ms=600)
        picks.append(live.gui(class_focus))
        for _ in range(6):
            now = live.gui(class_now)
            if now is not None:
                break
            time.sleep(0.5)
        picks.append(now)
        if now == "IfcWall":
            break
        if now is None:
            picks.append("active %s; dialogs %s" % (str(live.active())[:200], live.ui().get("dialogs")))
            at = live.gui(cell_rects) if live.gui(lambda doc: __import__("FoamGui").getMainWindow().findChild(
                __import__("PySide6.QtWidgets", fromlist=["QTableWidget"]).QTableWidget, "FoamCADIfcObjects")
                is not None) else at
    lane.note("%s: class pick attempts %s" % (tag, picks))
    if now != "IfcWall":
        # the input tools cannot take a row of a combo box's list inside a table cell (a sent press opens the
        # list but does not move the focus; keys to the open list do not choose a row): routed as
        # P24-W4CELLS-013. The box is set here so the rest (Done sends the box's class) is still checked.
        def set_class(doc):
            import FoamGui
            from PySide6 import QtWidgets
            t = FoamGui.getMainWindow().findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
            for c in (2, 3):
                t.cellWidget(0, c).hidePopup()
            t.cellWidget(0, 2).setCurrentText("IfcWall")
            return t.cellWidget(0, 2).currentText()
        lane.note("ROUTED P24-W4CELLS-013 %s: class box set directly, not by the input tools: %s" % (
            tag, live.gui(set_class)))
    live.ptr(action="click", widget="FoamCADIfcObjects", point=at["storey"], wait_ms=400)
    live.keys("Ctrl+A", wait_ms=100)
    live.typ("Level 1", wait_ms=200)
    live.keys("Tab", wait_ms=200)
    def elev_name(doc):
        import FoamGui
        from PySide6 import QtWidgets
        e = FoamGui.getMainWindow().findChild(QtWidgets.QTableWidget, "FoamCADIfcStoreyElevations")
        return e.item(0, 0).text() if e is not None and e.item(0, 0) else ""
    for _attempt in range(3):  # r5: the editor opened on the first typed key and kept only "L"; type again
        live.ptr(action="double_click", widget="FoamCADIfcStoreyElevations", point=at["elev_name"], wait_ms=800)
        live.keys("Ctrl+A", wait_ms=100)
        live.typ("Level 1", wait_ms=200)
        live.keys("Return", wait_ms=300)
        if live.gui(elev_name) == "Level 1":
            break
    live.ptr(action="double_click", widget="FoamCADIfcStoreyElevations", point=at["elev_mm"], wait_ms=400)
    live.typ("250", wait_ms=200)
    live.keys("Return", wait_ms=200)
    def tables(doc):
        import FoamGui
        from PySide6 import QtWidgets
        win = FoamGui.getMainWindow()
        t = win.findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
        e = win.findChild(QtWidgets.QTableWidget, "FoamCADIfcStoreyElevations")
        return {"class": t.cellWidget(0, 2).currentText(), "storey": t.cellWidget(0, 3).currentText(),
                "elevations": [[(e.item(r, c).text() if e.item(r, c) else None) for c in range(2)]
                               for r in range(e.rowCount())]}
    lane.note("%s: table before Done %s; options text %s" % (tag, live.gui(tables), live.gui(options_text)))
    path = str(out_dir / "gui.ifc")
    live.c.tool("input_keys", widget="FoamCADIfcPath", keys=["Ctrl+A"])
    live.typ(path, widget="FoamCADIfcPath", wait_ms=200)
    live.shot("%s-filled" % tag)
    u0, mark = undo_count(live), RECORDER.mark()
    live.commit("Done", wait_ms=3000)
    settle(live)
    lane.note("%s: after Done active %s; newest notice %s; options text %s" % (
        tag, str(live.active())[:400],
        live.gui(lambda doc: list(__import__("Gui.notices", fromlist=["NOTICES"]).NOTICES.items[-1:])),
        live.gui(options_text)))
    wait_for(lambda: Path(path).exists(), 40)
    live.esc_to_idle()
    cmds = sent(mark, "PUB.IFC_EXPORT")
    params = cmds[-1]["params"] if cmds else {}
    lane.note("%s: GUI sent %s" % (tag, str(params)[:600]))
    lane.check("assignments" in params and (params.get("assignments") or {}).get("Slab", {}).get("class") == "IfcWall",
               "%s: the class in the table's box is sent as assignments" % tag, str(params.get("assignments")))
    lane.check((params.get("assignments") or {}).get("Slab", {}).get("storey") == "Level 1",
               "%s: the storey typed in the table is sent as assignments" % tag, str(params.get("assignments")))
    lane.check("Level 1" in (params.get("storey_elevations") or {}),
               "%s: the typed elevation is sent as storey_elevations" % tag, str(params.get("storey_elevations")))
    lane.check(Path(path).exists(), "%s: the GUI wrote the IFC file" % tag, path)
    settle(live, 60)
    gui_cap = None
    for _attempt in range(3):  # the export's follow-up work can hold the GUI thread past one call's wait
        try:
            gui_cap = live.gui(lambda doc: route_diff.capture_document(doc, undo_steps=doc.UndoCount - u0))
            break
        except Exception as exc:  # noqa: BLE001 - queue.Empty: try again
            lane.note("%s: GUI busy after Done (%s)" % (tag, type(exc).__name__))
            time.sleep(5)
    if not params or gui_cap is None:
        return
    use_doc(live, "M" + tag)
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Slab", length=mm(4000), width=mm(3000), height=mm(200))
    mpath = str(out_dir / "mcp.ifc")
    ok, reply = live.ex("PUB.IFC_EXPORT", **dict(unplain(params), path=mpath))
    lane.check(ok, "%s: the same PUB.IFC_EXPORT over MCP commits" % tag, "" if ok else str(reply)[:300])
    mcp_cap = live.gui(lambda doc: route_diff.capture_document(doc))
    result = route_diff.compare(gui_cap, mcp_cap)
    lane.check(result["verdict"] == "PASS", "%s: route_diff GUI vs MCP (document)" % tag, route_diff.summary(result))

    def storeys(p):
        text = Path(p).read_text(encoding="utf-8", errors="replace") if Path(p).exists() else ""
        return sorted(line.split("IFCBUILDINGSTOREY(")[1].split(",")[2] for line in text.splitlines()
                      if "IFCBUILDINGSTOREY(" in line), sorted(
            line.split("=")[1].split("(")[0] for line in text.splitlines() if "=IFCSLAB(" in line)
    g, m = storeys(path), storeys(mpath)
    lane.note("%s: storeys/slabs GUI %s MCP %s" % (tag, g, m))
    lane.check(g == m and g[0], "%s: the GUI and MCP files carry the same storeys and slab class" % tag,
               "%s vs %s" % (g, m))
    ROWS[tag] = {"params": params, "diff": route_diff.summary(result), "storeys": [g, m]}


def detect_openings_diff(live, lane):
    def fixture(live):
        live.feature("Skin", lambda P, V: P.makeCylinder(5, 40, V(0, 0, 0), V(0, 0, 1)).Faces[0])
    use_doc(live, "GDetect")
    fixture(live)
    live.esc_to_idle()
    live.select("Skin")
    u0, mark = undo_count(live), RECORDER.mark()
    live.open_tool("FoamCAD_DetectOpenings")
    live.commit("Done", wait_ms=3000)
    settle(live)
    live.esc_to_idle()
    u1 = undo_count(live)
    cmds = sent(mark, "CFD.DETECT_OPENINGS")
    params = cmds[-1]["params"] if cmds else {}
    lane.note("DetectOpenings: GUI sent %s; undo %d -> %d" % (params, u0, u1))
    lane.check(bool(cmds), "Detect Openings: the GUI ran CFD.DETECT_OPENINGS")
    lane.check(u1 == u0, "Detect Openings: the GUI run adds no undo step (read-only)", "%d -> %d" % (u0, u1))
    gui_cap = live.gui(lambda doc: route_diff.capture_document(doc, undo_steps=u1 - u0))
    use_doc(live, "MDetect")
    fixture(live)
    r0 = live.revision()
    ok, reply = live.ex("CFD.DETECT_OPENINGS", **unplain(params))
    r1 = live.revision()
    lane.check(ok, "Detect Openings: the same call over MCP answers", "" if ok else str(reply)[:300])
    lane.check(r1 == r0, "Detect Openings: the MCP call leaves the revision unchanged (read-only)",
               "%s -> %s" % (r0, r1))
    report = json.dumps(reply, default=str)
    lane.check("open" in report.lower(), "Detect Openings: the MCP reply reports the openings", report[:300])
    mcp_cap = live.gui(lambda doc: route_diff.capture_document(doc))
    result = route_diff.compare(gui_cap, mcp_cap)
    lane.check(result["verdict"] == "PASS", "Detect Openings: route_diff GUI vs MCP", route_diff.summary(result))
    ROWS["DetectOpenings"] = {"params": params, "undo": [u0, u1], "revision": [r0, r1],
                              "diff": route_diff.summary(result)}


def measure_two_bodies(live, lane):
    use_doc(live, "GMeasure2")
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="BoxA", length=mm(20), width=mm(20), height=mm(20))
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="BoxB", length=mm(10), width=mm(10), height=mm(10),
            position=[mm(40), mm(0), mm(0)])
    live.esc_to_idle()
    live.tree_select("BoxA", "BoxB")
    mark = RECORDER.mark()
    live.open_tool("FoamCAD_Measure")
    live.shot("measure2-panel")
    live.commit("Done", wait_ms=3000)
    settle(live)
    live.esc_to_idle()
    cmds = [c for c in RECORDER.since(mark, via="command") if c["command_id"] == "CAD.MEASURE"]
    params = cmds[-1]["params"] if cmds else {}
    lane.note("Measure two bodies: sent %s" % str(params)[:400])
    ents = json.dumps(params.get("entities"), default=str)
    lane.check("BoxA" in ents and "BoxB" in ents, "Measure: Done with two bodies sends both (BUG-2787)", ents)
    if params:
        ok, reply = live.ex("CAD.MEASURE", **unplain(params))
        lane.check(ok, "Measure: the same CAD.MEASURE over MCP answers", "" if ok else str(reply)[:300])
    ROWS["Measure2"] = {"params": params}


def cfd_geometry_diff(live, lane):
    out_dir = Path(tempfile.mkdtemp(prefix="p24cells-cfd-"))

    def fixture(live):
        mm = live.mm
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Duct", length=mm(100), width=mm(40), height=mm(20))
        for name, role, faces in (("Inlet", "inlet", ["Duct.Face1"]), ("Outlet", "outlet", ["Duct.Face2"]),
                                  ("Walls", "wall", ["Duct.Face3", "Duct.Face4", "Duct.Face5", "Duct.Face6"])):
            ok, v = live.ex("SEM.SURFACE.CREATE", name=name, role=role, members=faces)
            lane.check(ok, "fixture: surface %s" % name, "" if ok else str(v)[:200])
        live.ex("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Duct"])
    use_doc(live, "GCfd")
    fixture(live)
    live.esc_to_idle()
    mark = RECORDER.mark()
    live.open_tool("FoamCAD_PublishCfdGeometry", wait_ms=2500)
    gdir = str(out_dir / "gui")
    live.c.tool("input_keys", widget="FoamCADCfdGeometryFolder", keys=["Ctrl+A"])
    live.typ(gdir, widget="FoamCADCfdGeometryFolder", wait_ms=200)
    live.commit("Done", wait_ms=3000)
    settle(live, 60)
    wait_for(lambda: (Path(gdir) / "cfd_geometry.json").exists(), 60)
    live.esc_to_idle()
    cmds = sent(mark, "PUB.CFD_GEOMETRY")
    params = cmds[-1]["params"] if cmds else {}
    lane.check(bool(cmds), "CFD Geometry: the GUI ran PUB.CFD_GEOMETRY", str(params)[:300])
    gdoc = live.gui(lambda doc: doc.Name)
    use_doc(live, "MCfd")
    fixture(live)
    mdir = str(out_dir / "mcp")
    ok, reply = live.ex("PUB.CFD_GEOMETRY", **dict(unplain(params), output_dir=mdir)) if params else (False, None)
    lane.check(ok, "CFD Geometry: the same call over MCP commits", "" if ok else str(reply)[:300])
    mdoc = live.gui(lambda doc: doc.Name)

    def manifest(d):
        p = Path(d) / "cfd_geometry.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    gm, mman = manifest(gdir), manifest(mdir)
    lane.note("CFD Geometry manifest document: GUI %r (doc %s) MCP %r (doc %s)" % (
        gm.get("document"), gdoc, mman.get("document"), mdoc))
    lane.check(gm.get("document") in (gdoc, live.gui(lambda d: App_label(gdoc))),
               "CFD Geometry: the GUI manifest names the document, not a worker replica (BUG-2804)",
               "%r vs %s" % (gm.get("document"), gdoc))
    lane.check(mman.get("document") in (mdoc, live.gui(lambda d: App_label(mdoc))),
               "CFD Geometry: the MCP manifest names the document", "%r vs %s" % (mman.get("document"), mdoc))
    def regions(m):
        out = []
        for r in m.get("regions") or []:
            if isinstance(r, dict):
                out.append((str(r.get("region") or r.get("name")), str(r.get("faces")),
                            round(float(r.get("area", 0) or 0), 3)))
            else:
                out.append((str(r), "", 0.0))
        return sorted(out)
    lane.check(regions(gm) == regions(mman) and regions(gm), "CFD Geometry: GUI and MCP manifests list the same regions",
               "%s vs %s" % (regions(gm), regions(mman)))
    ROWS["CfdGeometry"] = {"params": params, "gui_document": gm.get("document"), "gui_doc": gdoc,
                           "mcp_document": mman.get("document"), "mcp_doc": mdoc}


def App_label(name):  # noqa: N802
    import FoamApp
    doc = FoamApp.getDocument(name)
    return doc.Label if doc else name


CASES = {"ifc_bim": lambda live, lane: ifc_case(live, lane, "BIM"),
         "ifc_publish": lambda live, lane: ifc_case(live, lane, "Publish"),
         "detect": detect_openings_diff, "measure2": measure_two_bodies, "cfd": cfd_geometry_diff}


def scenario(live, lane):
    L.on_gui(RECORDER.install)
    only = [c for c in os.environ.get("P24_CELLS_L6", "").split(",") if c]
    try:
        for name, case in CASES.items():
            if only and name not in only:
                continue
            try:
                case(live, lane)
            except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
                import traceback
                traceback.print_exc()
                lane.check(False, "%s ran to its end" % name, "%s: %s" % (type(exc).__name__, exc))
                close_dialogs(live)
                live.esc_to_idle()
    finally:
        L.on_gui(RECORDER.uninstall)
        (live.folder / "rows.json").write_text(json.dumps(ROWS, indent=1, default=str), encoding="utf-8")


L.run(scenario, "p24_cells_l6_p24_gui_check", timeout=850)
