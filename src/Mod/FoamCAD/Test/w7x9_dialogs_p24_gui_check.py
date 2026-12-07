# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X9 live check: file dialogs and controls the MCP input tools could not reach, driven through the GUI.

- BUG-3415 the selection minibar appears at a face the input tools clicked, and its first action runs from it;
- BUG-3414 the ribbon's More tools button is reached by objectName; Named views restores a view through its named
  list and Restore button; Appearance sets 40 % transparency through its named fields and OK (one undo step);
- BUG-3413 Start Agent Session and What's This answer on the status line (Esc leaves What's This); Dependency Graph
  draws the document's objects (when Graphviz is installed);
- BUG-3457 with Find Command left open, one Esc closes the Check for updates message;
- BUG-3348 Import DXF and Export DXF (Browse), BUG-3370 Mesh to Solid, BUG-3385 assembly STEP + BOM export,
  BUG-3403 Import / Export CSV: each opens FoamCAD's Qt file dialog (FoamCADFileDialog, not a native one); a full
  path typed into it and Enter completes the tool (file written, or one undo step); Esc cancels a dialog in one press.

The DontUseNativeDialog preference is NOT set: the window's input opt-in alone must give the Qt dialog. On a build
without the fix a native dialog opens; the check records the failure and closes that dialog itself (WM_CLOSE, the
BUG-2640 recipe), so the session ends normally.

Run: python Distribution/gui_slot.py <lane> --runtime <rt> --script Test/w7x9_dialogs_p24_gui_check.py --json <out>
"""

import ctypes
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import FoamApp as App  # noqa: E402
import p24_live as L  # noqa: E402

FILE_DIALOG = "FoamCADFileDialog"


def wait_for(cond, seconds=15.0, step=0.4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = cond()
        if value:
            return value
        time.sleep(step)
    return cond()


def native_dialogs():
    """Visible native dialog windows (class #32770) of this process (BUG-2640), as [(hwnd, title)]."""
    if os.name != "nt":
        return []
    user32, pid, found = ctypes.windll.user32, os.getpid(), []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def each(hwnd, _lparam):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(ctypes.c_void_p(hwnd), name, 64)
            if name.value == "#32770":
                title = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(ctypes.c_void_p(hwnd), title, 256)
                found.append((hwnd, title.value))
        return True

    user32.EnumWindows(proto(each), None)
    return found


def close_natives():
    """Cancel any native dialog (a build without the fix): WM_CLOSE, then wait until it is gone."""
    seen = native_dialogs()
    for hwnd, _title in seen:
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, None, None)
    wait_for(lambda: not native_dialogs(), 10)
    return [t for _h, t in seen]


def dialogs(live):
    return live.ui().get("dialogs") or []


def file_dialog_state(live, seconds=10):
    """'qt' (FoamCADFileDialog open, not native), 'native' (an OS dialog: cancelled here) or None."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if native_dialogs():
            return "native"
        found = [d for d in dialogs(live) if d.get("objectName") == FILE_DIALOG]
        if found:
            return "native" if found[0].get("native") else "qt"
        time.sleep(0.4)
    return None


def fd_accept(live, path):
    """Type the full *path* into the Qt file dialog's file name field and press Enter."""
    live.ptr(action="click", widget="fileNameEdit", wait_ms=400)
    live.keys("Ctrl+A", widget="fileNameEdit", wait_ms=200)
    live.typ(str(path), widget="fileNameEdit", wait_ms=600)
    live.keys("Return", widget="fileNameEdit", wait_ms=1500)
    return wait_for(lambda: not any(d.get("objectName") == FILE_DIALOG for d in dialogs(live)), 8)


def esc_dialogs(live, limit=4):
    for n in range(limit + 1):
        if not dialogs(live):
            return n
        if n < limit:
            live.keys("Escape", wait_ms=800)
    return None


def status(live):
    return json.dumps(live.ui().get("status_bar"), ensure_ascii=False)


def report(live, needle):
    def read(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        main = FoamGui.getMainWindow()
        for w in main.findChildren(QtWidgets.QTextEdit) + main.findChildren(QtWidgets.QPlainTextEdit):
            if "report" in (w.objectName() or "").lower() or "Report" in type(w).__name__:
                if needle in w.toPlainText()[-8000:]:
                    return True
        return False
    return live.gui(read)


def seen(live, needle, seconds=6):
    return wait_for(lambda: needle in status(live) or report(live, needle), seconds=seconds)


def names(live):
    return live.gui(lambda d: sorted(o.Name for o in d.Objects))


def text(reply):
    return json.dumps(reply, ensure_ascii=False, default=str)


def dialog_step(live, lane, label, action, path, accept=True):
    """Open *action*; its file dialog must be FoamCAD's Qt one; Esc cancels it in one press; open it again and
    accept *path*. Returns True when the path was accepted in the Qt dialog."""
    live.esc_to_idle()
    live.open_tool(action, wait_ms=2500)
    state = file_dialog_state(live)
    if state != "qt":
        closed = close_natives() if state == "native" else []
        lane.check(False, "%s: opens FoamCAD's Qt file dialog" % label, "state=%s closed=%s" % (state, closed))
        esc_dialogs(live)
        return False
    lane.check(True, "%s: opens FoamCAD's Qt file dialog" % label)
    live.shot("%s_dialog" % label.replace(" ", "_"))
    live.keys("Escape", wait_ms=1000)
    gone = wait_for(lambda: not any(d.get("objectName") == FILE_DIALOG for d in dialogs(live)), 5)
    lane.check(bool(gone), "%s: one Esc cancels the file dialog" % label)
    live.esc_to_idle()
    if not accept:
        return True
    live.open_tool(action, wait_ms=2500)
    if file_dialog_state(live) != "qt":
        lane.check(False, "%s: the dialog opens again" % label)
        close_natives()
        return False
    accepted = fd_accept(live, path)
    lane.check(bool(accepted), "%s: a typed full path and Enter accept the dialog" % label, str(path))
    return bool(accepted)


# ------------------------------------------------------------------------------------------------ fixtures


def write_dxf(path):
    ents = []
    pts = [(0, 0), (40, 0), (40, 25), (0, 25)]
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        ents += ["0", "LINE", "8", "0", "10", str(a[0]), "20", str(a[1]), "30", "0", "11", str(b[0]), "21",
                 str(b[1]), "31", "0"]
    body = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC", "0", "SECTION", "2",
            "ENTITIES"] + ents + ["0", "ENDSEC", "0", "EOF"]
    with open(path, "w", encoding="ascii") as handle:
        handle.write("\n".join(body) + "\n")


def write_stl(path, size=20.0):
    """A closed ASCII STL cube (12 triangles, outward normals)."""
    s = size
    v = [(0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0), (0, 0, s), (s, 0, s), (s, s, s), (0, s, s)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
             (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    lines = ["solid cube"]
    for a, b, c in faces:
        lines += ["facet normal 0 0 0", " outer loop"] + [" vertex %g %g %g" % v[i] for i in (a, b, c)] + \
                 [" endloop", "endfacet"]
    lines.append("endsolid cube")
    with open(path, "w", encoding="ascii") as handle:
        handle.write("\n".join(lines) + "\n")


def fresh(path):
    if os.path.exists(path):
        os.remove(path)
    return path


# ------------------------------------------------------------------------------------------------ rows


def created_id(reply):
    """The first object a session_execute reply's ``created`` lists."""
    found = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "created" and isinstance(v, list):
                    found.extend(e.get("identifier") if isinstance(e, dict) else e for e in v)
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(reply)
    return found[0] if found else None


def run_gui_command(live, command):
    """Fixture housekeeping on the GUI thread (closing a view the row opened), not the tool under test."""
    live.gui(lambda d: __import__("FoamGui").runCommand(command))
    time.sleep(1.0)


def box(live, lane, name, size):
    ok, made = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=live.mm(size), width=live.mm(size),
                       height=live.mm(size))
    lane.check(ok, "fixture box %s" % name, "" if ok else text(made)[:300])
    return created_id(made) if ok else None


def open_collapsed(live, lane, tab, group, label, wait_ms=1500):
    """Run button *label* of *group* on ribbon *tab*: through the button when the tab shows it, else through Find
    Command (the Standard mode hides the Advanced tab; its commands stay reachable there by design): the label is
    typed into FoamCADFindCommandQuery and Enter runs the first match."""
    action = {"Start Agent Session": "FoamCAD_StartAgentSession", "What's This": "Std_WhatsThis",
              "Dependency Graph": "FoamCAD_DependencyGraph"}[label]
    if live._tab_shows(tab, "FoamCADRibbon_" + action, clicks=1):
        return live.ptr(action="click", widget="FoamCADRibbon_" + action, wait_ms=wait_ms)
    live.open_tool("FoamCAD_CommandSearch", wait_ms=1500)
    if not wait_for(lambda: any(d.get("objectName") == "FoamCADFindCommand" for d in dialogs(live)), 6):
        return {"error": "Find Command did not open"}, True
    live.keys("Ctrl+A", widget="FoamCADFindCommandQuery", wait_ms=200)
    live.typ(label, widget="FoamCADFindCommandQuery", wait_ms=600)
    return live.keys("Return", widget="FoamCADFindCommandQuery", wait_ms=wait_ms)


def minibar(live, lane):
    """BUG-3415: the minibar shows at a face the input tools clicked."""
    def bar(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        toolbar = FoamGui.getMainWindow().findChild(QtWidgets.QToolBar, "FoamCADMiniBar")
        if toolbar is None:
            return {"exists": False}
        return {"exists": True, "visible": toolbar.isVisible(), "pos": [toolbar.x(), toolbar.y()],
                "actions": [a.text() for a in toolbar.actions() if a.text()]}

    live.esc_to_idle()
    box(live, lane, "XMB", 30)

    def view(_doc):
        import FoamGui
        FoamGui.ActiveDocument.ActiveView.viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
    live.gui(view)
    live.select()
    time.sleep(0.8)
    live.ptr(action="click", button="left", point=[15, 15, 30], wait_ms=1200)
    state = wait_for(lambda: (lambda b: b if b.get("visible") else None)(live.gui(bar)), 6) or live.gui(bar)
    picked = live.gui(lambda d: [s for e in __import__("FoamGui").Selection.getSelectionEx() for s in
                                 e.SubElementNames])
    live.shot("minibar")
    lane.check(bool(state.get("visible")), "BUG-3415 the minibar shows after the input tools click a face",
               "%s picked=%s" % (state, picked))
    actions = state.get("actions") or []
    if state.get("visible") and actions:
        choice = next((a for a in actions if a.replace("&", "") in ("Pull", "Move")),
                      next((a for a in actions if a.replace("&", "") != "Draw"), actions[0]))
        out, err = live.ptr(action="click", widget="FoamCADMiniBar", item=choice.replace("&", ""), wait_ms=2000)
        tool = wait_for(lambda: (lambda t: t.get("options_tool") or t.get("armed") or t.get("task_dialog"))(
            live.active()), 6)
        lane.check(bool(tool) and not err, "BUG-3415 the minibar's %s action runs from it" % choice,
                   "%s %s" % (text(out)[:200], tool))
    live.esc_to_idle()
    live.select()


def more_tools(live, lane):
    """BUG-3414: the ribbon's More tools button by objectName."""
    probe, err = live.c.tool("input_probe", widget="FoamCADMoreTools")
    lane.check(not err, "BUG-3414 More tools is found by objectName FoamCADMoreTools", text(probe)[:200])
    if err:
        return
    entries, _out = live.open_menu("FoamCADMoreTools", want="Find command…")
    lane.check(bool(live.entry(entries, "Find command…")), "BUG-3414 More tools opens its menu by objectName",
               [e.get("text") for e in entries][:8])
    live.keys("Escape", wait_ms=500)


def named_views(live, lane):
    """BUG-3414: Named views is driven through its named list and Restore button."""
    def camera(_doc):
        import FoamGui
        cam = FoamGui.ActiveDocument.ActiveView.getCameraNode()
        return [round(c, 3) for c in cam.orientation.getValue().getValue()]

    def named_dialog():
        return next((d for d in dialogs(live) if d.get("objectName") == "FoamCADNamedViews"), None)

    live.esc_to_idle()
    ok, made = live.ex("CAD.CAMERA.SET", name="XTopView", eye=[0.0, 0.0, 300.0], target=[0.0, 0.0, 0.0],
                       up=[0.0, 1.0, 0.0])
    lane.check(ok, "Named views fixture: view XTopView saved", "" if ok else text(made)[:300])
    live.gui(lambda d: __import__("FoamGui").ActiveDocument.ActiveView.viewIsometric())
    before = live.gui(camera)
    live.open_tool("FoamCAD_NamedViews", wait_ms=2000)
    opened = wait_for(named_dialog, 6)
    lane.check(bool(opened), "Named views opens", [d.get("objectName") for d in dialogs(live)])
    if not opened:
        return
    live.ptr(action="click", widget="FoamCADNamedViewsList", item="XTopView", wait_ms=500)
    out, err = live.ptr(action="click", widget="FoamCADNamedViewsRestore", wait_ms=1500)
    note = wait_for(lambda: "Restored" in str((named_dialog() or {}).get("text")) and named_dialog().get("text"), 4)
    after = live.gui(camera)
    lane.check(not err and after != before, "BUG-3414 Restore (FoamCADNamedViewsRestore) applies the saved view",
               "before=%s after=%s note=%r out=%s" % (before, after, note, text(out)[:160]))
    live.shot("named_views")
    live.ptr(action="click", widget="FoamCADNamedViewsClose", wait_ms=800)
    lane.check(bool(wait_for(lambda: named_dialog() is None, 4)),
               "BUG-3414 Close (FoamCADNamedViewsClose) closes Named views")


def appearance(live, lane):
    """BUG-3414: Appearance's transparency through its named field and OK: one undo step."""
    def appearance_dialog():
        return next((d for d in dialogs(live) if d.get("objectName") == "FoamCADAppearanceDialog"), None)

    live.esc_to_idle()
    name = box(live, lane, "XAP", 10)
    if name is None:
        return
    live.select(name)  # fixture selection (the Structure rows are not the subject here)
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_Appearance", wait_ms=2000)
    opened = wait_for(appearance_dialog, 6)
    fields = (live.ui(panel="FoamCADAppearanceDialog").get("panel") or {}).get("fields") or [] if opened else []
    lane.check(any(f.get("objectName") == "FoamCADAppearanceTransparency" for f in fields),
               "BUG-3414 ui_state lists Appearance's named fields", [f.get("objectName") for f in fields][:12])
    if not opened:
        return
    live.ptr(action="click", widget="FoamCADAppearanceTransparency", wait_ms=300)
    live.keys("Ctrl+A", widget="FoamCADAppearanceTransparency", wait_ms=200)
    live.typ("40", widget="FoamCADAppearanceTransparency", wait_ms=400)
    out, err = live.ptr(action="click", widget="FoamCADAppearanceButtons", item="OK", wait_ms=2000)
    wait_for(lambda: appearance_dialog() is None and (live.undo() or 0) > undo0, 8)
    value = live.gui(lambda d: d.getObject(name).ViewObject.Transparency)
    undo = live.undo() or 0
    lane.check(value == 40 and undo == undo0 + 1,
               "BUG-3414 Appearance: 40 typed in FoamCADAppearanceTransparency and OK set it in one undo step",
               "transparency=%s undo %s->%s ok=%s" % (value, undo0, undo, text(out)[:120]))
    esc_dialogs(live)
    live.select()


def feedback(live, lane):
    """BUG-3413: Start Agent Session and What's This answer on the status line; Dependency Graph draws."""
    def whats_this(_doc):
        from PySide6 import QtWidgets
        return QtWidgets.QWhatsThis.inWhatsThisMode()

    live.esc_to_idle()
    out = open_collapsed(live, lane, "Advanced", "Governance", "Start Agent Session")
    lane.note("Start Agent Session click: %s" % text(out)[:200])
    lane.check(bool(seen(live, "Agent session running for")),
               "BUG-3413 Start Agent Session says so on the status line", status(live)[:300])
    out = open_collapsed(live, lane, "Advanced", "Governance", "What's This", wait_ms=1000)
    lane.note("What's This click: %s" % text(out)[:200])
    mode = live.gui(whats_this)
    lane.check(bool(mode) and bool(seen(live, "What's This: click any control")),
               "BUG-3413 What's This enters its mode and the status line says how to use it",
               "mode=%s %s" % (mode, status(live)[:300]))
    live.keys("Escape", wait_ms=800)
    mode = live.gui(whats_this)
    if mode:
        live.gui(lambda d: __import__("PySide6.QtWidgets", fromlist=["QWhatsThis"]).QWhatsThis.leaveWhatsThisMode())
    lane.check(not mode, "BUG-3413 one Esc leaves What's This", "mode=%s" % mode)

    def graphviz(_doc):
        from Gui.commands_display import graphviz_available
        return graphviz_available()

    def graph_items(_doc):
        """Items in the visible graphics scene of the Dependency Graph view, and its window title."""
        import FoamGui
        from PySide6 import QtWidgets
        area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
        sub = area.currentSubWindow() if area is not None else None  # activeSubWindow: None while inactive
        title = sub.windowTitle() if sub is not None else None
        items, size = 0, [0, 0]
        for view in QtWidgets.QApplication.allWidgets():
            if isinstance(view, QtWidgets.QGraphicsView) and view.isVisible() and view.scene() is not None:
                items += len(view.scene().items())
                rect = view.scene().itemsBoundingRect()
                size = [max(size[0], round(rect.width())), max(size[1], round(rect.height()))]
        # the rendered SVG of the graph has a size; an empty render (the blank canvas) has none
        return {"title": title, "items": items, "size": size} if items and min(size) > 20 else None

    available = live.gui(graphviz)
    if not available:
        lane.note("Dependency Graph: Graphviz is not installed here (graphviz_available() = %r)" % (available,))
        return
    out = open_collapsed(live, lane, "Advanced", "Developer", "Dependency Graph", wait_ms=2000)
    lane.note("Dependency Graph click: %s" % text(out)[:200])
    items = wait_for(lambda: live.gui(graph_items), 20)
    live.shot("dependency_graph")
    lane.check(bool(items) and "Dependency" in str(items.get("title")),
               "BUG-3413 Dependency Graph draws the document's objects", "graph=%s" % items)
    if items:
        run_gui_command(live, "Std_CloseActiveWindow")


def find_then_updates(live, lane):
    """BUG-3457: with Find Command left open, one Esc closes the Check for updates message."""
    def updates():
        return [d for d in dialogs(live) if d.get("title") == "Check for updates"]

    live.esc_to_idle()
    live.open_tool("FoamCAD_CommandSearch", wait_ms=2000)
    found = wait_for(lambda: any(d.get("objectName") == "FoamCADFindCommand" for d in dialogs(live)), 6)
    lane.check(bool(found), "Find Command opens (left open)")
    live.open_tool("FoamCAD_CheckForUpdates", wait_ms=2500)
    message = wait_for(updates, 25)
    lane.check(bool(message), "Check for updates shows its message", [d.get("title") for d in dialogs(live)])
    live.shot("updates_with_find")
    live.keys("Escape", wait_ms=1000)
    gone = wait_for(lambda: not updates(), 4)
    lane.check(bool(gone), "BUG-3457 one Esc closes the update message while Find Command is open",
               [d.get("title") for d in dialogs(live)])
    esc_dialogs(live)


def dxf_rows(live, lane):
    folder = str(live.folder)
    source = os.path.join(folder, "w7x9_square.dxf")
    write_dxf(source)
    live.select()
    before = set(names(live))
    undo0 = live.undo() or 0
    sketch = None
    if dialog_step(live, lane, "Import DXF", "FoamCAD_ImportDxf", source):
        panel = wait_for(lambda: live.active().get("options_tool"), 8)
        lane.check(bool(panel), "Import DXF: the options panel opens for the chosen file", panel)
        if panel:
            result = live.done(undo0)
            made = sorted(set(names(live)) - before)
            sketch = next(iter(live.gui(lambda d: [n for n in made if d.getObject(n).TypeId.startswith(
                "Sketcher::")])), None)
            lane.check(bool(sketch) and result["undo"] == undo0 + 1,
                       "BUG-3348 Import DXF through the GUI makes the sketch in one undo step",
                       "%s %s undo0=%s" % (made, result, undo0))
        live.esc_to_idle()
    if sketch is None:
        ok, made = live.ex("SKETCH.IMPORT.DXF", path=source)
        sketch = created_id(made) if ok else None
    if sketch is None:
        lane.check(False, "Export DXF fixture: a sketch")
        return
    target = fresh(os.path.join(folder, "w7x9_export.dxf"))
    live.select(sketch)
    live.esc_to_idle()
    live.open_tool("FoamCAD_ExportDxf", wait_ms=2000)
    opened = wait_for(lambda: not live.c.tool("input_probe", widget="FoamCADExportDxfBrowse")[1], 6)
    lane.check(bool(opened), "Export DXF opens its form", [d.get("title") for d in dialogs(live)])
    if not opened:
        esc_dialogs(live)
        return
    live.ptr(action="click", widget="FoamCADExportDxfBrowse", wait_ms=2000)
    state = file_dialog_state(live)
    if state != "qt":
        lane.check(False, "Export DXF: Browse opens FoamCAD's Qt file dialog", "state=%s closed=%s"
                   % (state, close_natives()))
    else:
        lane.check(True, "Export DXF: Browse opens FoamCAD's Qt file dialog")
        fd_accept(live, target)
        field = live.c.tool("input_probe", widget="FoamCADExportDxfFile")[0]
        lane.note("Export DXF file field after the dialog: %s" % text(field)[:300])
        live.ptr(action="click", widget="FoamCADExportDxfButtons", item="OK", wait_ms=2000)
        written = wait_for(lambda: os.path.exists(target) and os.path.getsize(target) > 0, 15)
        lane.check(bool(written), "BUG-3348 Export DXF through Browse writes the file", target)
    esc_dialogs(live)
    live.esc_to_idle()
    live.select()


def mesh_to_solid(live, lane):
    stl = os.path.join(str(live.folder), "w7x9_cube.stl")
    write_stl(stl)
    live.select()
    before = set(names(live))
    undo0 = live.undo() or 0
    if not dialog_step(live, lane, "Mesh to Solid", "FoamCAD_MeshToSolid", stl):
        return
    panel = wait_for(lambda: live.active().get("options_tool"), 8)
    lane.check(bool(panel), "Mesh to Solid: the options panel opens for the chosen file", panel)
    if not panel:
        return
    result = live.done(undo0, seconds=60)
    made = wait_for(lambda: sorted(set(names(live)) - before), 30) or []
    volume = live.gui(lambda d: [round(d.getObject(n).Shape.Volume, 1) for n in made
                                 if hasattr(d.getObject(n), "Shape")])
    lane.check(any(abs(v - 8000.0) < 1.0 for v in volume) and result["undo"] == undo0 + 1,
               "BUG-3370 Mesh to Solid through the GUI builds the 20 mm cube in one undo step",
               "%s volumes=%s %s undo0=%s" % (made, volume, result, undo0))
    live.esc_to_idle()


def assembly_export(live, lane):
    def complete():
        return [d for d in dialogs(live) if d.get("title") == "Assembly export complete"]

    live.esc_to_idle()
    part = box(live, lane, "XPartA", 10)
    ok, made = live.ex("CAD.ASSEMBLY.CREATE", name="XAsm")
    asm = created_id(made) if ok else None
    ok2, made2 = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source=part, name="XLinkA") if asm and part else \
        (False, None)
    lane.check(bool(asm) and ok2, "assembly fixture (XAsm with one part)", "" if ok2 else text(made2 or made)[:300])
    if not (asm and ok2):
        return
    step = fresh(os.path.join(str(live.folder), "w7x9_asm.step"))
    for extra in (".assembly.json", ".bom.csv"):
        fresh(step[:-5] + extra)
    live.select(asm)
    if not dialog_step(live, lane, "Assembly export", "FoamCAD_AssemblyExport", step):
        return
    box_shown = wait_for(complete, 40)
    written = [os.path.basename(p) for p in (step, step[:-5] + ".bom.csv", step[:-5] + ".assembly.json")
               if os.path.exists(p) and os.path.getsize(p) > 0]
    live.shot("assembly_export_done")
    lane.check(len(written) == 3 and bool(box_shown),
               "BUG-3385 the assembly STEP + BOM export through the GUI writes STEP, BOM and manifest", written)
    live.keys("Escape", wait_ms=800)
    lane.check(bool(wait_for(lambda: not complete(), 4)), "Assembly export: one Esc closes its report")
    esc_dialogs(live)
    live.select()


def spreadsheet(live, lane):
    folder = str(live.folder)
    source = os.path.join(folder, "w7x9_in.csv")
    with open(source, "w", encoding="utf-8") as handle:
        handle.write("a\tb\n1\t2\n")
    live.select()
    before = set(names(live))
    undo0 = live.undo() or 0
    if dialog_step(live, lane, "Import CSV", "Spreadsheet_Import", source):
        made = wait_for(lambda: sorted(set(names(live)) - before), 10) or []
        cell = live.gui(lambda d: str(d.getObject(made[0]).get("B2")) if made else None)
        undo = wait_for(lambda: (live.undo() or 0) > undo0 and live.undo(), 5) or live.undo()
        lane.check(bool(made) and cell in ("2", "2.0") and undo == undo0 + 1,
                   "BUG-3403 Import CSV through the GUI makes a sheet in one undo step",
                   "%s B2=%r undo %s->%s" % (made, cell, undo0, undo))
    ok, made = live.ex("CAD.SPREADSHEET.CREATE", cells={"A1": "7", "B1": "8"})
    sheet = created_id(made) if ok else None
    lane.check(bool(sheet), "Export CSV fixture: a sheet with A1=7, B1=8", "" if ok else text(made)[:200])
    if not sheet:
        return
    live.gui(lambda d: __import__("FoamGui").ActiveDocument.setEdit(sheet))  # fixture: open the sheet's view
    time.sleep(1.5)
    lane.note("active view for Export CSV: %s" % live.gui(lambda d: type(__import__("FoamGui").activeView()).__name__))
    target = fresh(os.path.join(folder, "w7x9_out.csv"))
    if dialog_step(live, lane, "Export CSV", "Spreadsheet_Export", target):
        written = wait_for(lambda: os.path.exists(target) and os.path.getsize(target) > 0, 10)
        body = open(target, encoding="utf-8").read() if written else ""
        lane.check(bool(written) and "7" in body and "8" in body,
                   "BUG-3403 Export CSV through the GUI writes the sheet", "%s %r" % (sheet, body[:80]))
    esc_dialogs(live)

    def close_sheet(_doc):
        import FoamGui
        view = FoamGui.activeView()
        if view is not None and hasattr(view, "getSheet"):
            FoamGui.runCommand("Std_CloseActiveWindow")
    live.gui(close_sheet)
    time.sleep(1.0)


def scenario(live, lane):
    preference = App.ParamGet("User parameter:BaseApp/Preferences/Dialog").GetBool("DontUseNativeDialog", False)
    lane.note("DontUseNativeDialog preference: %s (not set by this check)" % preference)
    live.esc_to_idle()
    for row in (minibar, more_tools, named_views, appearance, feedback, find_then_updates, dxf_rows,
                mesh_to_solid, assembly_export, spreadsheet):
        try:
            row(live, lane)
        except Exception as exc:  # noqa: BLE001 - one row's crash is its failure; the others still run
            lane.check(False, "%s ran to its end" % row.__name__, "%s: %s" % (type(exc).__name__, exc))
            close_natives()
            esc_dialogs(live)
    lane.check(not native_dialogs(), "no native dialog left open")


L.run(scenario, "w7x9_dialogs", timeout=840)
