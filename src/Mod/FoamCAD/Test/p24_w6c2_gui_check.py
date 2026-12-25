# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 6, lane C2: the CELLS residue rows, live through the MCP input tools.

Parts (env P24_C2_PART, comma list; default all):

- close (BUG-3259): make a document over MCP, fill it (its first solid queues a deferred frame), run one op and
  close it over MCP at once, P24_C2_CYCLES times (default 6). The session surviving is the result; the frame
  trace (frame_log.txt) and the lifecycle guard's ring say what each deferred frame did.
- sketch (BUG-3256): Sketch on face from the viewport menu, then Close in the task panel with nothing drawn:
  0 undo steps left.
- edge (BUG-3260): a right-click exactly on a selected silhouette edge opens the edge's menu (Round, Chamfer),
  P24_C2_EDGE_RUNS times (default 5).
- combo (BUG-3261): the IFC class box in the IFC Export object table is set with the input tools only: a click on
  it, then Down and Return; then a click on it and item= naming a row.
- find (BUG-3262): Fit all from the viewport menu, then Find command... from it, then one Esc, P24_C2_FIND_RUNS
  times (default 20): the dialog closes on the one Esc every time. P24_C2_FIND_DEACTIVATE=1 leaves FoamCAD with no
  active window before the Esc, as another application in front does (the live find-d2 run 2 failure).

Run: python <gui_slot.py> <token> --runtime a --script Test/p24_w6c2_gui_check.py --json <out>
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

import FoamApp as App  # noqa: E402

VP_MENU = "FoamCADViewportMenu"


def wait_for(test, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.3)
    return False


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


def close_doc(live):
    return live.c.tool("document_close", document=live.made["document"], discard_unsaved=True)


def box(live, name, size=20, at=(0, 0, 0)):
    mm = live.mm
    return live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size), width=mm(size), height=mm(size),
                   position=[mm(at[0]), mm(at[1]), mm(at[2])])


def undo_count(live):
    return live.gui(lambda doc: doc.UndoCount)


def progress(live, text):
    with open(live.folder / "progress.txt", "a", encoding="utf-8") as out:  # survives a crash
        out.write("%s %s\n" % (time.strftime("%H:%M:%S"), text))


def menu_top(live):
    menus = live.ui().get("menus") or []
    top = next((m for m in menus if m.get("objectName") == VP_MENU), None)
    return (top or {}).get("entries") or []


def vp_open(live, point):
    for _attempt in range(4):
        if live.menu_entries():
            live.keys("Escape", wait_ms=200)
        live.ptr(action="click", point=point, button="right", wait_ms=900)
        entries = menu_top(live)
        if entries:
            return entries
    return []


def vp_close(live):
    for _ in range(4):
        if not live.menu_entries():
            return
        live.keys("Escape", wait_ms=300)


def texts(entries):
    return [str(e.get("text", "")).replace("&", "") for e in entries]


def find_text(entries, prefix):
    return next((t for t in texts(entries) if t.lower().startswith(prefix.lower())), None)


def vp_leaf(live, point, path):
    """Open the viewport menu at *point* and click the entries of *path* (submenus, then the leaf; each a text
    prefix). Returns the click reply of the leaf, or None when an entry was not there."""
    for _attempt in range(3):
        entries = vp_open(live, point)
        out = None
        for depth, prefix in enumerate(path):
            if depth:
                for _ in range(5):  # a submenu fills on aboutToShow, after the click reply
                    entries = live.menu_entries()
                    if find_text(entries, prefix):
                        break
                    time.sleep(0.3)
            text = find_text(entries, prefix)
            if text is None:
                break
            out = live.ptr(action="click", item=text, wait_ms=700 if depth < len(path) - 1 else 1200)
        else:
            if out is not None and not live.entry_missed(*out):
                return out
        vp_close(live)
    return None


# ---------------------------------------------------------------- BUG-3259: close right after make
def trace_frames(folder):
    """Log each deferred frame before it runs (survives a crash), with whether its document is the one it was
    queued for."""
    from Gui import native_calls
    if getattr(native_calls.frame, "_c2_trace", False):
        return
    original_frame, original_now = native_calls.frame, native_calls.frame_now

    def log(line):
        with open(folder / "frame_log.txt", "a", encoding="utf-8") as out:
            out.write("%s %s\n" % (time.strftime("%H:%M:%S"), line))
            out.flush()

    def frame(doc_name, *args, **kwargs):
        log("queued %s listed=%s" % (doc_name, doc_name in App.listDocuments()))
        return original_frame(doc_name, *args, **kwargs)

    def frame_now(doc_name, *args, **kwargs):
        try:
            import FoamGui
            gui = FoamGui.getDocument(doc_name) if doc_name in App.listDocuments() else None
            views = len(gui.mdiViewsOfType("Gui::View3DInventor")) if gui else None
            log("fires %s listed=%s views=%s active=%s closing=%s" % (
                doc_name, gui is not None, views, App.ActiveDocument.Name if App.ActiveDocument else None,
                sorted(getattr(native_calls, "_CLOSING", ()))))
        except Exception as exc:  # noqa: BLE001 - diagnosis only
            log("fires %s (trace error %r)" % (doc_name, exc))
        return original_now(doc_name, *args, **kwargs)
    frame._c2_trace = True
    native_calls.frame, native_calls.frame_now = frame, frame_now


def close_cycles(live, lane):
    cycles = int(os.environ.get("P24_C2_CYCLES", "6"))
    L.on_gui(lambda: trace_frames(live.folder))
    for i in range(cycles):
        progress(live, "close cycle %d: make" % i)
        use_doc(live, "GC2Mcp")
        box(live, "A")
        box(live, "B", at=(40, 0, 0))
        ok, _reply = box(live, "C", at=(80, 0, 0))  # the one op
        progress(live, "close cycle %d: close %s (op ok %s)" % (i, live.made["document"], ok))
        close_doc(live)
    time.sleep(3)  # every frame still queued fires now

    def stats():
        from Gui import native_calls
        ring = [r for r in native_calls.GUARD.ring if r.get("op") in ("fit_all", "frame", "close_document")]
        return {"stats": native_calls.GUARD.stats(), "ring": ring[-40:]}
    seen = L.on_gui(stats)
    (live.folder / "guard.json").write_text(json.dumps(seen, indent=1, default=str), encoding="utf-8")
    lane.note("close: guard %s" % seen["stats"])
    lane.check(True, "close: %d make/fill/op/close cycles over MCP ran without a GUI crash" % cycles)


# ---------------------------------------------------------------- BUG-3256: Sketch on face, Close, nothing drawn
DISCARDS = []


def trace_discard():
    """Record what the empty-sketch discard saw and what each facade call it made returned."""
    from Gui import commands, draw_session
    if getattr(draw_session._discard, "_traced", False):
        return
    real, real_invoke, real_begin = draw_session._discard, commands.invoke, draw_session.begin

    def begin(document, name, **kw):
        DISCARDS.append({"begin": name, **{k: str(v) for k, v in kw.items()}})
        return real_begin(document, name, **kw)

    def discard(document, name, created_revision):
        row = {"name": name, "created": str(created_revision), "calls": []}
        try:
            row["head"] = str(commands.session(document).head)
            row["undo_names"] = list(document.UndoNames)[:3]
            row["pending"] = bool(getattr(document, "HasPendingTransaction", False))
            facade = commands.session(document)
            chain, rev = [], facade._graph.get(facade.head)
            while rev is not None and str(rev.rev_id) != str(created_revision) and len(chain) < 5:
                entries = [e for e in facade.journal if e.entry_id in rev.operations]
                chain.append({"rev": str(rev.rev_id), "undo": facade._undo_steps.get(rev.rev_id),
                              "entries": [repr(e)[:600] for e in entries]})
                rev = facade._graph.get(rev.parent) if rev.parent is not None else None
            row["chain"] = chain
        except Exception as exc:  # noqa: BLE001
            row["head"] = repr(exc)

        def invoke(op, *a, **kw):
            result = real_invoke(op, *a, **kw)
            row["calls"].append([op, getattr(result, "succeeded", None), str(getattr(result, "message", ""))[:300]])
            return result
        commands.invoke = invoke
        try:
            return real(document, name, created_revision)
        finally:
            commands.invoke = real_invoke
            DISCARDS.append(row)
    discard._traced = True
    draw_session._discard, draw_session.begin = discard, begin
    from foamcad.facade import dispatch
    for meth in ("execute", "adopt_remote", "execute_precomputed", "_run"):
        real_m = getattr(dispatch.Facade, meth)

        def wrapped(self, command, *a, _real=real_m, _meth=meth, **kw):
            result = _real(self, command, *a, **kw)
            DISCARDS.append({"facade": _meth, "op": getattr(command, "operation_id", None)
                             or getattr(command, "command_id", None), "new": str(getattr(result, "new_revision", "")),
                             "ok": getattr(result, "succeeded", None), "head": str(self.head)})
            return result
        setattr(dispatch.Facade, meth, wrapped)


def sketch_close(live, lane):
    L.on_gui(trace_discard)  # the document of the part before is closed: no live.gui here
    use_doc(live, "GC2Sk")
    box(live, "A")
    live.esc_to_idle()
    live.select("A.Face6")
    time.sleep(1.0)
    u0 = undo_count(live)
    out = vp_leaf(live, [10, 10, 20], ["Sketch on face"])
    lane.check(out is not None, "sketch: Sketch on face is in the face's viewport menu and clicks")
    entered = wait_for(lambda: live.active().get("editing") or live.active().get("task_dialog"), 10)
    lane.check(entered, "sketch: the drawing opens", live.active())
    live.ptr(action="click", widget="Tasks", item="Close", wait_ms=800)
    closed = wait_for(lambda: not live.active().get("editing") and not live.active().get("task_dialog"), 10)
    time.sleep(2.0)  # the edit-finished timer (150 ms) and what it invokes
    u1 = undo_count(live)
    names = live.gui(lambda doc: [list(doc.UndoNames), [o.Name for o in doc.Objects]])
    lane.note("sketch: undo %d -> %d; undo names %s; objects %s" % (u0, u1, names[0][:4], names[1]))
    (live.folder / "discard_trace.json").write_text(json.dumps(DISCARDS, indent=1, default=str), encoding="utf-8")
    lane.note("sketch: discard trace in discard_trace.json, %d rows" % len(DISCARDS))
    lane.check(closed, "sketch: Close leaves the drawing")
    lane.check(u1 == u0, "sketch: nothing drawn, Close leaves 0 undo steps", "%d step(s)" % (u1 - u0))
    lane.check(not any(n.startswith("Sketch") for n in names[1]), "sketch: the empty sketch is gone", names[1])
    live.esc_to_idle()
    close_doc(live)


# ---------------------------------------------------------------- BUG-3260: right-click on a selected edge
EDGE_ROWS = ("Round", "Chamfer")


def edge_menu(live, lane):
    runs = int(os.environ.get("P24_C2_EDGE_RUNS", "5"))

    def edge(_doc):
        import Part
        b = Part.makeBox(20, 20, 20)
        return next(i for i, e in enumerate(b.Edges, 1) if (e.CenterOfMass - App.Vector(0, 10, 20)).Length < 1e-6)
    use_doc(live, "GC2Edge")
    box(live, "A")
    live.esc_to_idle()
    index = live.gui(edge)
    good = 0
    for run in range(runs):
        live.select("A.Edge%d" % index)
        time.sleep(0.5)
        entries = vp_open(live, [0, 10, 20])  # exactly on the silhouette line, where the face and the edge tie
        shown = texts(entries)
        sel = live.gui(lambda doc: [(s.ObjectName, list(s.SubElementNames))
                                    for s in __import__("FoamGui").Selection.getSelectionEx("", 0)])
        vp_close(live)
        ok = all(any(t.startswith(r) for t in shown) for r in EDGE_ROWS)
        good += ok
        lane.note("edge run %d: selection after %s; menu %s" % (run, sel, shown))
    lane.check(good == runs, "edge: a right-click on the selected edge's line opens the edge menu %d of %d" % (
        good, runs))
    # pre-selected, nothing selected: the menu is the highlighted element's
    live.gui(lambda doc: __import__("FoamGui").Selection.clearSelection())
    pre_good = 0
    for run in range(3):
        live.ptr(action="move", point=[0, 10, 20], wait_ms=500)
        pre = live.gui(lambda doc: str(__import__("FoamGui").Selection.getPreselection().SubElementNames))
        entries = vp_open(live, [0, 10, 20])
        shown = texts(entries)
        vp_close(live)
        is_edge = "Edge" in pre
        ok = (all(any(t.startswith(r) for t in shown) for r in EDGE_ROWS)) == is_edge
        pre_good += ok
        lane.note("edge pre-selection run %d: preselected %s; menu %s" % (run, pre, shown))
        live.gui(lambda doc: __import__("FoamGui").Selection.clearSelection())
    lane.check(pre_good == 3, "edge: with nothing selected the menu follows the pre-selected element %d of 3" % (
        pre_good))
    close_doc(live)


# ---------------------------------------------------------------- BUG-3261: combo box in a table cell
def combo_cell(live, lane):
    use_doc(live, "GC2Ifc")
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Slab", length=mm(4000), width=mm(3000), height=mm(200))
    live.esc_to_idle()
    time.sleep(1.0)
    live.tab("BIM")
    live.ptr(action="click", widget="FoamCADRibbon_FoamCAD_PublishIfc", wait_ms=2500)
    wait_for(lambda: live.active().get("options_tool"), 10)

    def at(doc):
        import FoamGui
        from PySide6 import QtWidgets
        t = FoamGui.getMainWindow().findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
        w = t.cellWidget(0, 2)
        p = w.mapTo(t, w.rect().center())
        under = t.childAt(p)
        while under is not None and under is not w and not isinstance(under, QtWidgets.QComboBox):
            under = under.parentWidget()
        return [p.x(), p.y(), under is w]

    def layout(doc):
        import FoamGui
        from PySide6 import QtWidgets
        t = FoamGui.getMainWindow().findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
        app = QtWidgets.QApplication.instance()
        return {"h": t.horizontalScrollBar().value(), "v": t.verticalScrollBar().value(),
                "cols": [(t.columnViewportPosition(c), t.columnWidth(c)) for c in range(4)],
                "table": [t.width(), t.height()], "focus": type(app.focusWidget()).__name__,
                "focus_col": next((c for c in (2, 3) if t.cellWidget(0, c) is app.focusWidget()), None),
                "popup": type(app.activePopupWidget()).__name__ if app.activePopupWidget() else None}

    EVENTS = []

    def watch(doc):
        import FoamGui
        from PySide6 import QtCore, QtWidgets
        t = FoamGui.getMainWindow().findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
        names = {id(t.cellWidget(0, 2)): "class", id(t.cellWidget(0, 3)): "storey",
                 id(t.cellWidget(0, 3).lineEdit()): "storey-edit", id(t.viewport()): "viewport"}
        kinds = {QtCore.QEvent.Type.MouseMove, QtCore.QEvent.Type.MouseButtonPress,
                 QtCore.QEvent.Type.MouseButtonRelease, QtCore.QEvent.Type.FocusIn, QtCore.QEvent.Type.Enter}

        class Watch(QtCore.QObject):
            def eventFilter(self, obj, event):
                if event.type() in kinds and len(EVENTS) < 60:
                    row = [names.get(id(obj), type(obj).__name__), event.type().name,
                           t.horizontalScrollBar().value(), bool(event.spontaneous())]
                    if event.type() == QtCore.QEvent.Type.FocusIn and len(EVENTS) < 12:
                        import traceback
                        row.append(int(event.reason().value))
                        row.append(" | ".join(" ".join(x.split()) for x in traceback.format_stack()[-10:-1]))
                    EVENTS.append(row)
                return False
        watch.keep = Watch(t)
        for w in (t.cellWidget(0, 2), t.cellWidget(0, 3), t.cellWidget(0, 3).lineEdit(), t.viewport()):
            w.installEventFilter(watch.keep)
        t.horizontalScrollBar().valueChanged.connect(lambda v: EVENTS.append(["hscroll", v]) if len(EVENTS) < 60 else None)

    def aim():
        """The class box's centre once the panel has stopped laying out (the columns resize as it fills)."""
        last = None
        for _ in range(20):
            p = live.gui(at)
            if p == last and p[2]:
                return p[:2]
            last = p
            time.sleep(0.25)
        return last[:2]

    def now(doc):
        import FoamGui
        from PySide6 import QtWidgets
        t = FoamGui.getMainWindow().findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
        return t.cellWidget(0, 2).currentText() if t is not None and t.cellWidget(0, 2) else None

    time.sleep(1.5)
    live.gui(watch)
    start = live.gui(now)
    runs = int(os.environ.get("P24_C2_COMBO_RUNS", "3"))

    def open_list(label):
        """Click the class box where it shows now; the list it opens is the popup. The first click after the
        panel opens can land on the Storey box: the table scrolls a column under the press (noted, not hidden)."""
        for attempt in range(1, 4):
            point, before = aim(), live.gui(layout)
            click = live.ptr(action="click", widget="FoamCADIfcObjects", point=point, wait_ms=600)
            after = live.gui(layout)
            if attempt == 1 and label.endswith("run 0"):
                (live.folder / "combo_events.json").write_text(json.dumps(EVENTS, indent=1), encoding="utf-8")
                lane.note("combo %s: events of the first click %s" % (label, [e[:4] for e in EVENTS[:12]]))
            if after["popup"] is not None and after["focus"] in ("QListView", "QComboBoxListView"):
                if attempt > 1:
                    lane.note("combo %s: the list opened on click %d (layout before %s)" % (label, attempt, before))
                return attempt
            lane.note("combo %s: click %d at %s opened no list: pressed %s; before %s; after %s" % (
                label, attempt, point, str(click)[:300], before, after))
        return None

    order = ["IfcColumn", "IfcBeam", "IfcMember", "IfcPlate"]
    for run in range(runs):
        # 1. click the box, then item= names the row in its open list
        target = order[run % 2 * 2]
        opened = open_list("item run %d" % run)
        pick = live.ptr(action="click", item=target, wait_ms=600) if opened else None
        item_now = live.gui(now)
        lane.check(item_now == target, "combo run %d: a click on the class box, then item=%r picks that row" % (
            run, target), "%r (list opened on click %s; %s)" % (item_now, opened, str(pick)[:200]))
        # 2. click the box, then Down and Return as a person's keyboard would: the next class
        opened = open_list("keys run %d" % run)
        down = live.keys("Down", wait_ms=300) if opened else None
        ret = live.keys("Return", wait_ms=600) if opened else None
        keys_now = live.gui(now)
        want = order[run % 2 * 2 + 1]
        lane.check(keys_now == want, "combo run %d: a click on the class box, Down, Return picks the next class"
                   % run, "%r -> %r (list opened on click %s; Down to %s; Return to %s)" % (
                       item_now, keys_now, opened, str(down)[:150], str(ret)[:150]))
    lane.note("combo: started on %r" % start)
    live.esc_to_idle()
    close_doc(live)


# ---------------------------------------------------------------- BUG-3262: Find command, one Esc
def find_esc(live, lane):
    runs = int(os.environ.get("P24_C2_FIND_RUNS", "20"))
    rows = []
    for run in range(runs):
        progress(live, "find run %d" % run)
        use_doc(live, "GC2Fit")
        box(live, "A")
        box(live, "B", at=(40, 0, 0))
        live.esc_to_idle()
        live.gui(lambda doc: [__import__("FoamGui").getDocument(doc.Name).activeView().zoomIn() for _ in range(4)])
        fit = vp_leaf(live, [24, 70], ["View", "Fit all"])
        vp_close(live)
        if os.environ.get("P24_C2_FIND_NEWDOC") == "1":  # the first variant: Find command in a new document
            close_doc(live)
            use_doc(live, "GC2Find")
            box(live, "A")
            box(live, "B", at=(40, 0, 0))
            live.esc_to_idle()
        # as the CELLS sweep did (vpall-s3): Find command right after Fit all, in the same document
        found = vp_leaf(live, [24, 70], ["Help and search", "Find command"])
        opened = wait_for(lambda: any(d.get("objectName") == "FoamCADFindCommand"
                                      for d in live.ui().get("dialogs") or []), 5)
        ui = live.ui()
        row = {"run": run, "fit": fit is not None, "opened": opened, "focus": str(ui.get("focus"))[:160],
               "active": ui.get("active_window")}
        if opened and os.environ.get("P24_C2_FIND_DEACTIVATE") == "1":
            row["deactivated"] = live.gui(lambda doc: (
                __import__("PySide6.QtWidgets", fromlist=["x"]).QApplication.setActiveWindow(None),
                __import__("PySide6.QtWidgets", fromlist=["x"]).QApplication.activeWindow() is None)[1])
        if opened:
            row["esc"] = str(live.keys("Escape", wait_ms=500))[:600]
            row["closed"] = wait_for(lambda: not any(d.get("objectName") == "FoamCADFindCommand"
                                                     for d in live.ui().get("dialogs") or []), 3)
            if not row["closed"]:
                row["menus"] = [m.get("objectName") for m in live.ui().get("menus") or []]
                row["second_esc"] = str(live.keys("Escape", wait_ms=500))[:300]
                row["closed_second"] = wait_for(lambda: not live.ui().get("dialogs"), 3)
                if live.ui().get("dialogs"):
                    live.gui(lambda doc: [w.reject() for w in _qt_live.top_level_widgets()
                                          if w.isVisible() and w.objectName() == "FoamCADFindCommand"])
        rows.append(row)
        with open(live.folder / "find_rows.jsonl", "a", encoding="utf-8") as out:
            out.write(json.dumps(row, default=str) + "\n")
        vp_close(live)
        close_doc(live)
    opened = [r for r in rows if r["opened"]]
    clean = [r for r in opened if r.get("closed")]
    lane.check(all(r["fit"] for r in rows), "find: Fit all ran from the viewport menu %d of %d" % (
        sum(1 for r in rows if r["fit"]), runs))
    lane.check(len(opened) == runs, "find: Find command opened after Fit all %d of %d" % (len(opened), runs))
    lane.check(len(clean) == len(opened), "find: one Esc closed it %d of %d" % (len(clean), len(opened)),
               [r for r in opened if not r.get("closed")][:3])


PARTS = {"close": close_cycles, "sketch": sketch_close, "edge": edge_menu, "combo": combo_cell, "find": find_esc}


def scenario(live, lane):
    only = [p for p in os.environ.get("P24_C2_PART", "").split(",") if p] or list(PARTS)
    for part in only:
        try:
            PARTS[part](live, lane)
        except Exception as exc:  # noqa: BLE001 - one part's crash is its failure, the others still run
            import traceback
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % part, "%s: %s" % (type(exc).__name__, exc))
            live.esc_to_idle()


L.run(scenario, "p24_w6c2_gui_check", timeout=880)
