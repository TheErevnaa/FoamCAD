# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-035 A4, live: the regrouped Assembly tab, driven from the ribbon with the MCP input tools.

1. The tab shows its seven groups and all 20 buttons (screenshots).
2. Insert part in a document with no assembly: Cancel makes nothing; Place makes the assembly with the part in one
   undo step; Ctrl+Z removes both, Ctrl+Y brings both back (PLAN-035 A2). BUG-4910: a single click on the ribbon
   button inserts once and the picker closes (OD-1); after a double click it stays and names the made assembly.
3. A 3-part assembly from the tab only: Insert (twice more, with a position), Mate, Fix / Float, Duplicate,
   Interference, Bill of Materials.
4. Every split button of the tab: a click on its face runs its own command and opens no menu; its arrow opens the
   drop-down with the entries the layout gives it.
5. The model-tree "Assembly actions" menu holds the four commands that left the ribbon, and Activate works there.
6. What F2, Delete, double-click, Ctrl+C and Ctrl+V do on a selected occurrence (recorded for PLAN-035 A1).
7. BUG-4729: Del on one and on two free occurrences runs CAD.ASSEMBLY.DELETE.OCCURRENCE (two: one CAD.BATCH),
   asks nothing, one undo step; one Ctrl+Z brings them back. Del on the mated BoxB and on the grounded BoxA deletes
   the part with its own joints (one CAD.BATCH, one undo step); one Ctrl+Z brings the part and its joints back.
8. P35FIX: Done held down while the mate card's inferred text grows still commits (the card waits for the release
   to grow; Done moved from under the pointer and the click was lost, "mate: the commit adds one mate").
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_live  # noqa: E402 - BUG-4533
import p24_live as L  # noqa: E402

NAME = "p35_assembly_tab_gui_check"
TREE = "FoamCADStructure"
PICKER = "FoamCADAssemblyInsertPicker"
TREE_ACTIONS = "FoamCADAssemblyTreeActions"
OFF_RIBBON = {"Rename…": "FoamCAD_AssemblyRename", "Delete occurrence…": "FoamCAD_AssemblyDeleteOccurrence",
              "Copy occurrences": "FoamCAD_AssemblyCopy", "Activate assembly": "Assembly_ActivateAssembly"}
GROUPS = ["Components", "Position", "Connect", "Check", "Present", "In context", "Large assemblies"]


def wait_for(pred, seconds=10.0, step=0.3):
    end = time.time() + seconds
    while True:
        try:
            if pred():
                return True
        except Exception:  # noqa: BLE001 - a read while the model changes
            pass
        if time.time() > end:
            return False
        time.sleep(step)


# ---------------------------------------------------------------- GUI-thread readers (never drive a tool)
def _widgets():
    from PySide6 import QtWidgets
    return QtWidgets


def find(name):
    QtWidgets = _widgets()
    for top in _qt_live.top_level_widgets():
        for widget in [top] + top.findChildren(QtWidgets.QWidget, name):
            if widget.objectName() == name and widget.isVisible():
                return widget
    return None


def state(doc):
    from Gui.assembly_context import assemblies, is_occurrence
    links, grounded, joints = [], [], 0
    for obj in doc.Objects:
        props = obj.PropertiesList
        if is_occurrence(obj):
            links.append({"name": obj.Name, "label": obj.Label,
                          "source": getattr(getattr(obj, "LinkedObject", None), "Name", None)})
        if "ObjectToGround" in props and getattr(obj, "ObjectToGround", None) is not None:
            grounded.append(obj.ObjectToGround.Name)
        elif "JointType" in props:
            joints += 1
    return {"assemblies": [a.Name for a in assemblies(doc)], "links": links, "grounded": grounded,
            "joints": joints, "objects": len(doc.Objects), "undo": len(doc.UndoNames)}


def picker(_doc):
    QtWidgets = _widgets()
    dialog = find(PICKER)
    if dialog is None:
        return None
    rows = []
    for view in dialog.findChildren(QtWidgets.QListWidget):
        rows += [view.item(i).text() for i in range(view.count())]
    labels = [w.text() for w in dialog.findChildren(QtWidgets.QLabel) if w.text().startswith("Destination")]
    buttons = [b.text() for b in dialog.findChildren(QtWidgets.QPushButton) if b.isVisible()]
    return {"title": dialog.windowTitle(), "destination": labels[:1], "rows": rows, "buttons": buttons}


def dialogs(_doc):
    """objectName -> title of every visible FoamCAD top-level dialog or card."""
    QtWidgets = _widgets()
    out = {}
    for top in _qt_live.top_level_widgets():
        for widget in [top] + top.findChildren(QtWidgets.QDialog):
            if widget.isVisible() and widget.objectName().startswith("FoamCAD") and isinstance(widget, QtWidgets.QDialog):
                out[widget.objectName()] = widget.windowTitle()
    return out


def close_new_dialogs(before):
    """Clean-up between steps: reject the FoamCAD dialogs a step left open (not part of what is checked)."""
    def run(_doc):
        QtWidgets = _widgets()
        closed = []
        for top in _qt_live.top_level_widgets():
            for widget in [top] + top.findChildren(QtWidgets.QDialog):
                if (isinstance(widget, QtWidgets.QDialog) and widget.isVisible()
                        and widget.objectName().startswith("FoamCAD") and widget.objectName() not in before):
                    closed.append(widget.objectName())
                    widget.reject()
        return closed
    return run


def texts(name, kind="QLineEdit"):
    def run(_doc):
        QtWidgets = _widgets()
        root = find(name)
        if root is None:
            return None
        return {w.objectName(): w.text() for w in root.findChildren(getattr(QtWidgets, kind)) if w.objectName()}
    return run


def button_text(card, name):
    def run(_doc):
        root = find(card)
        button = root.findChild(_widgets().QPushButton, name) if root is not None else None
        return button.text() if button is not None else None
    return run


def table_rows(name):
    def run(_doc):
        table = find(name)
        return None if table is None else table.rowCount()
    return run


def active_assembly(_doc):
    import FoamGui
    try:
        obj = FoamGui.activeDocument().activeView().getActiveObject("assembly")
    except Exception:  # noqa: BLE001
        return None
    return getattr(obj, "Name", None)


def ribbon_module():
    for name, module in list(sys.modules.items()):
        if name.endswith("ribbon") and hasattr(module, "_click_button") and hasattr(module, "_trigger_current_action"):
            return module
    raise RuntimeError("the ribbon module is not loaded")


def instrument(_doc):
    """Record the command each ribbon face click runs (read-only wrapper around the ribbon's own trigger)."""
    module = ribbon_module()
    if getattr(module, "_p35_calls", None) is None:
        original = module._trigger_current_action
        calls = []

        def recording(name, *args, **kwargs):
            calls.append(name)
            return original(name, *args, **kwargs)

        module._p35_original, module._p35_calls = original, calls
        module._trigger_current_action = recording
    del module._p35_calls[:]
    return True


def recorded(_doc):
    return list(getattr(ribbon_module(), "_p35_calls", None) or [])


def uninstrument(_doc):
    module = ribbon_module()
    if getattr(module, "_p35_original", None) is not None:
        module._trigger_current_action = module._p35_original
        module._p35_original = module._p35_calls = None
    return True


def primary_on(action):
    def run(_doc):
        module = ribbon_module()
        button = find("FoamCADRibbon_" + action)
        return None if button is None else bool(module._primary_now(button, action))
    return run


def shortcuts(_doc):
    import FoamGui
    out = {}
    for name in ("Std_Delete", "Std_Copy", "Std_Paste", "Std_Cut", "Std_Rename", "Std_DuplicateSelection",
                 "FoamCAD_AssemblyRename", "FoamCAD_AssemblyDeleteOccurrence", "FoamCAD_AssemblyCopy",
                 "FoamCAD_AssemblyPasteLinked", "FoamCAD_ContextEdit"):
        try:
            command = FoamGui.Command.get(name)
            action = command.getAction() if command is not None else None
            out[name] = None if command is None else (
                [a.shortcut().toString() for a in action if a.shortcut().toString()] if action else
                command.getInfo().get("shortcut"))
        except Exception as exc:  # noqa: BLE001
            out[name] = "error: %s" % exc
    return out


def focus_editor(_doc):
    """Is an inline editor (a line edit inside an item view) holding the focus?"""
    QtWidgets = _widgets()
    widget = QtWidgets.QApplication.focusWidget()
    inside = widget
    while inside is not None and not isinstance(inside, QtWidgets.QAbstractItemView):
        inside = inside.parentWidget()
    return {"focus": type(widget).__name__ if widget is not None else None,
            "editor": isinstance(widget, QtWidgets.QLineEdit) and inside is not None,
            "text": widget.text() if isinstance(widget, QtWidgets.QLineEdit) else None}


_KEY_HITS = []


def watch_key_actions(_doc):
    """Record when the window's Ctrl+C / Ctrl+V actions fire (an extra listener; the actions run as always)."""
    import FoamGui
    from PySide6 import QtGui
    window = FoamGui.getMainWindow()
    out = {}
    for name in ("FoamCADCopyShortcut", "FoamCADPasteShortcut"):
        action = window.findChild(QtGui.QAction, name)
        out[name] = None if action is None else action.shortcut().toString()
        if action is not None and not action.property("p35_watched"):
            action.setProperty("p35_watched", True)
            action.triggered.connect(lambda _checked=False, n=name: _KEY_HITS.append(n))
    del _KEY_HITS[:]
    return out


def selection_now(_doc):
    import FoamApp
    import FoamGui
    QtWidgets = _widgets()
    dock = find(TREE)
    trees = dock.findChildren(QtWidgets.QTreeWidget) if dock is not None else []
    gdoc = FoamGui.activeDocument()
    return {"unresolved": [(e.Object.Name, list(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx("", 0)],
            "all docs": [(e.DocumentName, e.ObjectName) for e in FoamGui.Selection.getSelectionEx("*")],
            "complete": len(FoamGui.Selection.getCompleteSelection()),
            "tree rows": [[i.text(0) for i in t.selectedItems()] for t in trees],
            "docs": (getattr(FoamApp.ActiveDocument, "Name", None),
                     getattr(getattr(gdoc, "Document", None), "Name", None))}


def key_hits(_doc):
    import FoamGui
    return {"hits": list(_KEY_HITS), "selection": [o.Name for o in FoamGui.Selection.getSelection()],
            "stock paste on": bool(FoamGui.Command.get("Std_Paste").isActive())}


def modal(_doc):
    QtWidgets = _widgets()
    widget = QtWidgets.QApplication.activeModalWidget()
    if widget is None:
        return None
    text = widget.text() if hasattr(widget, "text") else ""
    return {"name": widget.objectName(), "title": widget.windowTitle(), "text": str(text)[:300]}


# ---------------------------------------------------------------- steps
class Ctx:
    def __init__(self, live, lane):
        self.live, self.lane = live, lane
        self.asm = None
        self.links = {}  # source box -> link name

    def st(self):
        return self.live.gui(state)

    def undo_back_to(self, count, tries=6):
        for _ in range(tries):
            now = self.live.undo() or 0
            if now <= count:
                return now
            self.live.keys("Ctrl+Z", target="view", wait_ms=800)
            wait_for(lambda: (self.live.undo() or 0) < now, 6)
        return self.live.undo() or 0

    def idle(self, before=None):
        live = self.live
        if live.ui().get("menus"):
            live.keys("Escape", wait_ms=300)
        if live.gui(modal) is not None:
            live.keys("Escape", target="modal", wait_ms=500)
        live.esc_to_idle()
        closed = live.gui(close_new_dialogs(before or {}))
        if closed:
            time.sleep(0.4)
        return closed


def fixture(ctx):
    live, lane = ctx.live, ctx.lane
    for name in ("BoxA", "BoxB", "BoxC"):
        ok, reply = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=live.mm(10), width=live.mm(10),
                            height=live.mm(10))
        lane.check(ok, "fixture: %s made" % name, "" if ok else reply)
    st = ctx.st()
    lane.check(not st["assemblies"], "fixture: the document has no assembly", st["assemblies"])
    live.gui(lambda d: __import__("FoamGui").SendMsgToActiveView("ViewFit"))


def tab_shows(ctx):
    live, lane = ctx.live, ctx.lane
    from Gui import ribbon_spec
    tab = ribbon_spec.TAB_BY_LABEL["Assembly"]
    lane.check([g.label for g in tab.groups] == GROUPS, "tab: the Assembly tab has the seven PLAN-035 groups",
               [g.label for g in tab.groups])
    live.tab("Assembly")
    time.sleep(0.6)
    live.shot("assembly-tab")
    missing = []
    for group in tab.groups:
        for button in group.buttons:
            probe, err = live.c.tool("input_probe", widget="FoamCADRibbon_" + button.action)
            if err or not (probe.get("widget") or {}).get("visible", True):
                missing.append(button.action)
    lane.check(not missing, "tab: all 20 buttons of the Assembly tab are on show", missing)
    for action in OFF_RIBBON.values():
        _probe, err = live.c.tool("input_probe", widget="FoamCADRibbon_" + action)
        lane.check(bool(err), "tab: %s is off the ribbon" % action)


def insert_cancel(ctx):
    live, lane = ctx.live, ctx.lane
    undo0, st0 = live.undo() or 0, ctx.st()
    live.open_tool("FoamCAD_AssemblyInsert")
    if not lane.check(wait_for(lambda: live.gui(picker) is not None, 10),
                      "insert/cancel: Insert part opens its picker with no assembly in the document"):
        return
    seen = live.gui(picker)
    lane.note("picker with no assembly: %s" % seen)
    lane.check("New assembly" in seen["title"] and any("New assembly" in t for t in seen["destination"]),
               "insert/cancel: the picker names a new assembly as the destination", seen["title"])
    live.shot("insert-no-assembly-picker")
    live.ptr(action="click", widget=PICKER, item="Cancel", wait_ms=800)
    lane.check(wait_for(lambda: live.gui(picker) is None, 6), "insert/cancel: Cancel closes the picker")
    st = ctx.st()
    lane.check(not st["assemblies"] and not st["links"] and st["objects"] == st0["objects"],
               "insert/cancel: Cancel leaves no assembly and no object behind", st)
    lane.check((live.undo() or 0) == undo0, "insert/cancel: Cancel adds no undo step",
               "%s -> %s" % (undo0, live.undo()))


def picker_row(source):
    def run(doc):
        seen = picker(doc) or {"rows": []}
        tail = ":%s]" % source
        return next((r for r in seen["rows"] if r.rstrip().endswith(tail)), None)
    return run


def place(ctx, source, x=None, label=""):
    """Select *source* in the open picker (and type X), then click its commit button; returns the click reply."""
    live = ctx.live
    row = live.gui(picker_row(source))
    if row is None:
        return None
    live.ptr(action="click", widget=PICKER, item=row, wait_ms=600)
    if x is not None:
        live.ptr(action="click", widget="FoamCADAssemblyInsertX", wait_ms=300)
        live.keys("Ctrl+A", wait_ms=100)
        live.typ(str(x), wait_ms=100)
        live.keys("Tab", wait_ms=300)
    buttons = (live.gui(picker) or {}).get("buttons") or []
    commit = "Done" if "Done" in buttons else "Place"
    return live.ptr(action="click", widget=PICKER, item=commit, wait_ms=1500)


def insert_stays(ctx):
    """BUG-4910: opened with a double click the picker stays, and then names the assembly the first Place made."""
    live, lane = ctx.live, ctx.lane
    undo0 = live.undo() or 0
    live.tab("Assembly")
    live.ptr(action="double_click", widget="FoamCADRibbon_FoamCAD_AssemblyInsert", wait_ms=1500)
    if not lane.check(wait_for(lambda: live.gui(picker) is not None, 10), "insert/stays: a double click opens the picker"):
        return
    place(ctx, "BoxA")
    named = wait_for(lambda: ctx.st()["assemblies"] and "New assembly" not in live.gui(picker)["title"]
                     and ctx.st()["assemblies"][0] in live.gui(picker)["title"], 20)
    seen = live.gui(picker) or {}
    lane.check(named, "insert/stays: the picker stays and its title names the made assembly", seen.get("title"))
    lane.check(any("Destination:" in t and "New assembly" not in t for t in seen.get("destination", ())),
               "insert/stays: so does the destination", seen.get("destination"))
    live.shot("insert-stays")
    live.ptr(action="click", widget=PICKER, item="Close", wait_ms=800)
    lane.check(wait_for(lambda: live.gui(picker) is None, 6), "insert/stays: Close closes it")
    live.esc_to_idle()
    live.keys("Ctrl+Z", target="view", wait_ms=1000)
    lane.check(wait_for(lambda: not ctx.st()["assemblies"] and not ctx.st()["links"] and (live.undo() or 0) == undo0, 10),
               "insert/stays: one Ctrl+Z removes it all", (ctx.st(), undo0, live.undo()))


def insert_first(ctx):
    live, lane = ctx.live, ctx.lane
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_AssemblyInsert")
    if not lane.check(wait_for(lambda: live.gui(picker) is not None, 10), "insert: the picker opens again"):
        return
    out = place(ctx, "BoxA", label="first")
    lane.check(out is not None, "insert: BoxA is listed as a source", (live.gui(picker) or {}).get("rows"))
    made = wait_for(lambda: len(ctx.st()["assemblies"]) == 1 and len(ctx.st()["links"]) == 1, 20)
    st = ctx.st()
    lane.note("after the first Place: %s" % st)
    if not lane.check(made, "insert: the first Place makes the assembly with BoxA in it", st):
        return
    ctx.asm = st["assemblies"][0]
    ctx.links["BoxA"] = st["links"][0]["name"]
    lane.check(st["links"][0]["source"] == "BoxA", "insert: the occurrence links BoxA", st["links"])
    lane.check(ctx.links["BoxA"] in st["grounded"], "insert: Fix first part grounds BoxA's occurrence", st["grounded"])
    wait_for(lambda: (live.undo() or 0) >= undo0 + 1, 10)
    lane.check((live.undo() or 0) == undo0 + 1, "insert: assembly and part are one undo step",
               "%s -> %s" % (undo0, live.undo()))
    lane.check(wait_for(lambda: live.gui(picker) is None, 6),
               "insert: after a single click on the button the picker closes with the first Place (OD-1)",
               live.gui(picker))
    live.shot("insert-first-place")
    live.esc_to_idle()

    live.keys("Ctrl+Z", target="view", wait_ms=1000)
    gone = wait_for(lambda: not ctx.st()["assemblies"] and not ctx.st()["links"], 10)
    lane.check(gone, "undo: one Ctrl+Z removes the assembly and the occurrence", ctx.st())
    lane.check((live.undo() or 0) == undo0, "undo: the undo count is back", "%s -> %s" % (undo0, live.undo()))
    live.shot("insert-first-undo")
    live.keys("Ctrl+Y", target="view", wait_ms=1000)
    back = wait_for(lambda: ctx.st()["assemblies"] == [ctx.asm] and len(ctx.st()["links"]) == 1, 10)
    lane.check(back, "redo: one Ctrl+Y brings both back", ctx.st())
    live.shot("insert-first-redo")


def insert_more(ctx):
    live, lane = ctx.live, ctx.lane
    for source, x in (("BoxB", 30), ("BoxC", 60)):
        before = ctx.st()
        undo0 = live.undo() or 0
        live.esc_to_idle()
        live.select(ctx.asm)
        live.open_tool("FoamCAD_AssemblyInsert")
        if not lane.check(wait_for(lambda: live.gui(picker) is not None, 10), "insert %s: the picker opens" % source):
            return
        seen = live.gui(picker)
        lane.check(ctx.asm in seen["title"], "insert %s: the destination is the assembly" % source, seen["title"])
        place(ctx, source, x=x)
        ok = wait_for(lambda: len(ctx.st()["links"]) == len(before["links"]) + 1, 20)
        st = ctx.st()
        new = [link for link in st["links"] if link["name"] not in {x["name"] for x in before["links"]}]
        if lane.check(ok and new and new[0]["source"] == source, "insert %s: Place adds its occurrence" % source, st):
            ctx.links[source] = new[0]["name"]
        wait_for(lambda: (live.undo() or 0) >= undo0 + 1, 10)
        lane.check((live.undo() or 0) == undo0 + 1, "insert %s: one undo step" % source,
                   "%s -> %s" % (undo0, live.undo()))
        x_now = live.gui(lambda d, n=ctx.links.get(source): d.getObject(n).Placement.Base.x if n else None)
        lane.check(x_now is not None and abs(x_now - x) < 1e-6, "insert %s: placed at the typed X %s mm" % (source, x),
                   x_now)
        live.ptr(action="click", widget=PICKER, item="Close", wait_ms=800)
        wait_for(lambda: live.gui(picker) is None, 6)
    live.shot("three-parts")


def mate(ctx):
    live, lane = ctx.live, ctx.lane
    a, b = ctx.links.get("BoxA"), ctx.links.get("BoxB")
    if not (a and b):
        lane.check(False, "mate: needs the BoxA and BoxB occurrences", ctx.links)
        return
    before, undo0 = ctx.st(), live.undo() or 0
    live.esc_to_idle()
    live.select(ctx.asm)
    live.open_tool("FoamCAD_AssemblyMate")
    if not lane.check(wait_for(lambda: live.gui(lambda d: find("FoamCADAssemblyMateCard") is not None), 10),
                      "mate: Mate opens its card"):
        return
    live.select("%s.Face2" % a)
    time.sleep(0.4)
    live.select("%s.Face1" % b, clear=False)
    refs = {}

    def filled():
        refs.update(live.gui(texts("FoamCADAssemblyMateCard")) or {})
        return refs.get("FoamCADMateRef1") and refs.get("FoamCADMateRef2")
    lane.check(wait_for(filled, 8), "mate: two face picks fill both references", refs)
    live.shot("mate-card")
    ok_text = live.gui(button_text("FoamCADAssemblyMateCard", "FoamCADCardOk"))
    live.ptr(action="click", widget="FoamCADAssemblyMateCard", item=ok_text or "Done", wait_ms=1500)
    made = wait_for(lambda: ctx.st()["joints"] == before["joints"] + 1, 20)
    lane.check(made, "mate: the commit adds one mate", "%s -> %s" % (before["joints"], ctx.st()["joints"]))
    wait_for(lambda: (live.undo() or 0) >= undo0 + 1, 10)
    lane.check((live.undo() or 0) == undo0 + 1, "mate: one undo step", "%s -> %s" % (undo0, live.undo()))
    gap = live.gui(lambda d: d.getObject(b).Placement.Base.x - d.getObject(a).Placement.Base.x)
    lane.check(abs(gap - 10.0) < 1e-3, "mate: BoxB's face now touches BoxA's (X gap 10 mm)", gap)
    live.shot("mate-done")
    ctx.idle({})


def held_click(card, button_name, label_name, text):
    """Press *button_name* of *card*, set *label_name*'s text while it is held, release at the pressed screen point,
    as a person's click: Qt sends the release to the pressed button (its grab) and the button clicks only if the
    point is still on it. {"clicks", "moved while held" (px)}."""
    def run(_doc):
        from PySide6 import QtCore, QtGui
        QtWidgets = _widgets()
        root = find(card)
        button = root.findChild(QtWidgets.QAbstractButton, button_name) if root is not None else None
        label = root.findChild(QtWidgets.QLabel, label_name) if root is not None else None
        if button is None or label is None:
            return None
        clicks = []
        button.clicked.connect(lambda *_a: clicks.append(1))
        local = QtCore.QPointF(button.rect().center())
        point = QtCore.QPointF(button.mapToGlobal(button.rect().center()))
        top = button.mapToGlobal(QtCore.QPoint(0, 0)).y()
        E, Qt = QtCore.QEvent.Type, QtCore.Qt
        QtWidgets.QApplication.sendEvent(button, QtGui.QMouseEvent(
            E.MouseButtonPress, local, point, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
        label.setText(text)
        for _ in range(10):
            QtWidgets.QApplication.processEvents()
            time.sleep(0.02)
        moved = button.mapToGlobal(QtCore.QPoint(0, 0)).y() - top
        QtWidgets.QApplication.sendEvent(button, QtGui.QMouseEvent(
            E.MouseButtonRelease, QtCore.QPointF(button.mapFromGlobal(point)), point, Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        return {"clicks": len(clicks), "moved while held": moved}
    return run


def mate_held(ctx):
    """P35FIX: the inference's text arriving while Done is held must not move Done from under the pointer."""
    live, lane = ctx.live, ctx.lane
    b, c = ctx.links.get("BoxB"), ctx.links.get("BoxC")
    before, undo0 = ctx.st(), live.undo() or 0
    live.esc_to_idle()
    live.select(ctx.asm)
    live.open_tool("FoamCAD_AssemblyMate")
    if not lane.check(wait_for(lambda: live.gui(lambda d: find("FoamCADAssemblyMateCard") is not None), 10),
                      "mate held: Mate opens its card"):
        return
    live.select("%s.Face2" % b)
    time.sleep(0.4)
    live.select("%s.Face1" % c, clear=False)
    refs = {}

    def settled():
        refs.update(live.gui(texts("FoamCADAssemblyMateCard")) or {})
        hint = live.gui(lambda d: find("FoamCADMateInferred").text() if find("FoamCADMateInferred") else "")
        return refs.get("FoamCADMateRef1") and refs.get("FoamCADMateRef2") and hint.startswith("Inferred")
    # r116: the inference runs in a worker; on the release tester's loaded machine it took over 10 s
    lane.check(wait_for(settled, 30), "mate held: two face picks fill both references and the type is inferred", refs)
    time.sleep(0.6)  # the preview of the inferred type
    long_text = " ".join(["Inferred: Coincident. A hint long enough to wrap onto several lines of the card."] * 3)
    seen = live.gui(held_click("FoamCADAssemblyMateCard", "FoamCADCardOk", "FoamCADMateInferred", long_text))
    lane.note("mate held: %s" % seen)
    lane.check(seen and seen["moved while held"] == 0, "mate held: Done stays under the pointer while held", seen)
    lane.check(seen and seen["clicks"] == 1, "mate held: the release on Done clicks it", seen)
    made = wait_for(lambda: ctx.st()["joints"] == before["joints"] + 1, 20)
    lane.check(made, "mate held: the commit adds one mate", "%s -> %s" % (before["joints"], ctx.st()["joints"]))
    grown = live.gui(lambda d: find("FoamCADMateInferred").height() if find("FoamCADMateInferred") else None)
    lane.note("mate held: the hint is %s px tall after the release" % grown)
    live.shot("mate-held")
    ctx.idle({})
    ctx.undo_back_to(undo0)
    lane.check(ctx.st()["joints"] == before["joints"], "mate held: undone, the assembly is as before",
               ctx.st()["joints"])


def fix_float(ctx):
    live, lane = ctx.live, ctx.lane
    c = ctx.links.get("BoxC")
    if not c:
        lane.check(False, "fix/float: needs the BoxC occurrence", ctx.links)
        return
    for want, label in ((True, "fixes"), (False, "floats")):
        undo0 = live.undo() or 0
        live.esc_to_idle()
        live.select(c)
        live.open_tool("FoamCAD_AssemblyGround")
        ok = wait_for(lambda: (c in ctx.st()["grounded"]) == want, 15)
        lane.check(ok, "fix/float: Fix / Float %s BoxC's occurrence" % label, ctx.st()["grounded"])
        wait_for(lambda: (live.undo() or 0) >= undo0 + 1, 10)
        lane.check((live.undo() or 0) == undo0 + 1, "fix/float: one undo step (%s)" % label,
                   "%s -> %s" % (undo0, live.undo()))
    live.shot("fix-float")


def duplicate(ctx):
    live, lane = ctx.live, ctx.lane
    c = ctx.links.get("BoxC")
    before, undo0 = ctx.st(), live.undo() or 0
    live.esc_to_idle()
    live.select(c)
    live.open_tool("FoamCAD_AssemblyDuplicate")
    ok = wait_for(lambda: len(ctx.st()["links"]) == len(before["links"]) + 1, 20)
    st = ctx.st()
    lane.check(ok and sum(1 for x in st["links"] if x["source"] == "BoxC") == 2,
               "duplicate: Duplicate instance adds a second BoxC occurrence", st["links"])
    live.shot("duplicate")
    ctx.idle({})
    lane.check(len(ctx.st()["links"]) == len(before["links"]) + 1, "duplicate: Esc after it keeps the copy",
               ctx.st()["links"])
    lane.check((live.undo() or 0) == undo0 + 1, "duplicate: one undo step", "%s -> %s" % (undo0, live.undo()))


def interference(ctx):
    live, lane = ctx.live, ctx.lane
    live.esc_to_idle()
    live.select(ctx.asm)
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_AssemblyInterference")
    if not lane.check(wait_for(lambda: live.gui(lambda d: find("FoamCADAssemblyInterferenceCard") is not None), 10),
                      "interference: Assembly interference opens its card"):
        return
    live.ptr(action="click", widget="FoamCADAssemblyInterferenceCard", item="Check", wait_ms=1500)

    def summary():
        widget = live.gui(lambda d: (lambda w: w.text() if w is not None else "")(find("FoamCADInterferenceSummary")))
        return widget if widget and "Press Check" not in widget and "Checking" not in widget else None
    done = wait_for(summary, 30)
    text = summary()
    lane.note("interference summary: %s" % text)
    lane.check(done and "failed" not in (text or ""), "interference: Check reports a result", text)
    live.shot("interference")
    live.ptr(action="click", widget="FoamCADAssemblyInterferenceCard", item="Close", wait_ms=800)
    ctx.idle({})
    lane.check((live.undo() or 0) == undo0, "interference: the check changes nothing", "%s -> %s" % (undo0,
                                                                                                   live.undo()))


def bom(ctx):
    live, lane = ctx.live, ctx.lane
    live.esc_to_idle()
    live.select(ctx.asm)
    live.open_tool("FoamCAD_AssemblyBom")
    if not lane.check(wait_for(lambda: live.gui(lambda d: find("FoamCADAssemblyBomDialog") is not None), 10),
                      "bom: Bill of Materials opens its dialog"):
        return
    rows = wait_for(lambda: (live.gui(table_rows("FoamCADBomTable")) or 0) >= 3, 20)
    lane.check(rows, "bom: the table lists the parts (%s rows)" % live.gui(table_rows("FoamCADBomTable")))
    live.shot("bom")
    live.ptr(action="click", widget="FoamCADAssemblyBomDialog", item="Close", wait_ms=800)
    ctx.idle({})


AFTER = {"FoamCAD_AssemblyIsolate": "FoamCAD_AssemblyExitIsolation", "FoamCAD_ContextEdit": "FoamCAD_ContextExit"}


def split_buttons(ctx):
    live, lane = ctx.live, ctx.lane
    from Gui import ribbon_spec
    tab = ribbon_spec.TAB_BY_LABEL["Assembly"]
    splits = [(g.label, b) for g in tab.groups for b in g.buttons if b.menu]
    # M7 MD-A0355 (6c87ef23f2): Large assemblies shows its three tools as plain buttons, so 12 split buttons
    lane.check(len(splits) == 12, "split: the tab has 12 split buttons", [b.action for _g, b in splits])
    # the in-context pair last: Edit in Context changes what the rest act on
    splits.sort(key=lambda item: item[0] == "In context")
    live.gui(instrument)
    ran = 0
    try:
        for group, button in splits:
            name = "FoamCADRibbon_" + button.action
            ctx.idle({})
            live.tab("Assembly")
            live.select(ctx.links.get("BoxB") or ctx.asm)
            time.sleep(0.4)
            before_dialogs, undo0 = live.gui(dialogs), live.undo() or 0
            primary = live.gui(primary_on(button.action))
            live.gui(instrument)
            live.ptr(action="click", widget=name, wait_ms=1200)
            time.sleep(0.6)
            calls = live.gui(recorded)
            menus = live.ui().get("menus") or []
            if primary:
                ok = calls == [button.action] and not menus
                ran += ok
                lane.check(ok, "split %s: a click on its face runs %s and opens no menu" % (button.label, button.action),
                           {"ran": calls, "menus": bool(menus)})
            else:
                lane.check(bool(menus) and not calls,
                           "split %s: with %s off here, its face opens the drop-down (BUG-3071)"
                           % (button.label, button.action), {"ran": calls, "menus": bool(menus)})
            lane.note("split %s / %s: primary %s, ran %s, menus %s, dialogs %s"
                      % (group, button.action, primary, calls, bool(menus),
                         sorted(set(live.gui(dialogs)) - set(before_dialogs))))
            ctx.idle(before_dialogs)
            if button.action in AFTER and calls:
                live.open_tool(AFTER[button.action])
                ctx.idle(before_dialogs)
            ctx.undo_back_to(undo0)

            expected = [e.label for e in button.menu]
            entries, _out = live.open_menu(name, want=expected[0])
            shown = [str(e.get("text", "")).replace("&", "") for e in entries]
            lane.check(all(label in shown for label in expected),
                       "split %s: its arrow opens the drop-down with %s" % (button.label, expected), shown)
            if group in ("Components", "Connect"):
                live.shot("split-%s-menu" % button.action)
            if live.ui().get("menus"):
                live.keys("Escape", wait_ms=300)
            ctx.idle(before_dialogs)
    finally:
        live.gui(uninstrument)
    lane.note("split buttons whose face ran their own command here: %d of %d" % (ran, len(splits)))
    lane.check(ran >= 10, "split: at least 10 of the 12 faces ran their command in this 3-part assembly", ran)


def tree_menu(ctx):
    live, lane = ctx.live, ctx.lane
    live.esc_to_idle()
    live.select(ctx.links.get("BoxB") or ctx.asm)
    entries, _out = live.open_menu(TREE_ACTIONS, want="Activate assembly")
    states = {str(e.get("text", "")).replace("&", ""): e.get("enabled", True) for e in entries}
    live.shot("tree-assembly-actions")
    if live.ui().get("menus"):
        live.keys("Escape", wait_ms=300)
    for label, action in OFF_RIBBON.items():
        lane.check(label in states, "tree menu: '%s' (%s) is in Assembly actions" % (label, action), sorted(states))
    live.select(ctx.asm)
    found, clicked = live.pick(TREE_ACTIONS, "Activate assembly")
    time.sleep(1.0)
    task = live.active().get("task_dialog")
    active = live.gui(active_assembly)
    lane.note("Activate assembly from the tree menu: entry %s, task %s, active %s" % (found, task, active))
    lane.check(found is not None and (active == ctx.asm or task),
               "tree menu: Activate assembly activates the assembly (or opens its task)", {"active": active,
                                                                                            "task": task})
    ctx.idle({})


def keyboard(ctx):
    """PLAN-035 A1: what the usual keys do on a selected occurrence. Recorded; anything destructive is undone."""
    live, lane = ctx.live, ctx.lane
    b = ctx.links.get("BoxB")
    label = live.gui(lambda d: d.getObject(b).Label) if b else None
    if not label:
        lane.check(False, "keys: needs the BoxB occurrence", ctx.links)
        return
    lane.note("keys: command shortcuts %s" % live.gui(shortcuts))
    found = {}

    def select_row():
        live.esc_to_idle()
        live.gui(lambda d: __import__("FoamGui").Selection.clearSelection())
        reply = live.tree_select(label)
        time.sleep(0.3)
        first = (reply or [{}])[0]
        first = first[0] if isinstance(first, (list, tuple)) else first
        return {"selection": live.gui(selection_now), "editor": live.gui(focus_editor),
                "click": {k: (first or {}).get(k) for k in ("error", "note", "completed", "focus")}}

    # F2
    select_row()
    undo0, st0 = live.undo() or 0, ctx.st()
    reply = live.keys("F2", wait_ms=600)
    editor = live.gui(focus_editor)
    found["F2"] = {"receiver": (reply[0] or {}).get("receiver") if isinstance(reply[0], dict) else None,
                   "inline editor": editor, "modal": live.gui(modal), "active": live.active()}
    live.shot("key-f2")
    live.keys("Escape", wait_ms=400)
    ctx.idle({})
    found["F2"]["changed"] = (live.undo() or 0) != undo0

    # Delete
    picked = select_row()
    undo0, st0 = live.undo() or 0, ctx.st()
    live.keys("Delete", wait_ms=800)
    question = live.gui(modal)
    live.shot("key-delete")
    if question is not None:
        live.keys("Escape", target="modal", wait_ms=600)
    time.sleep(0.5)
    st = ctx.st()
    found["Delete"] = {"row pick": picked, "question": question, "deleted": b not in {x["name"] for x in st["links"]},
                       "undo": "%s -> %s" % (undo0, live.undo())}
    ctx.idle({})
    ctx.undo_back_to(undo0)

    # double-click
    live.esc_to_idle()
    undo0 = live.undo() or 0
    live.ptr(action="double_click", widget=TREE, item=label, wait_ms=1200)
    time.sleep(0.8)
    found["double-click"] = {"active": live.active(), "dialogs": live.gui(dialogs), "modal": live.gui(modal),
                             "active assembly": live.gui(active_assembly),
                             "undo": "%s -> %s" % (undo0, live.undo())}
    live.shot("key-double-click")
    ctx.idle({})
    ctx.undo_back_to(undo0)

    # Ctrl+C, then Ctrl+V
    picked = select_row()
    if not picked["selection"]["all docs"]:  # the first row click after the double-click selected nothing
        picked["second click"] = select_row()
        lane.note("keys, Ctrl+C / Ctrl+V, second row click: %s" % picked["second click"]["selection"])
    undo0, st0 = live.undo() or 0, ctx.st()
    actions = live.gui(watch_key_actions)
    picked["just before Ctrl+C"] = live.gui(selection_now)
    live.keys("Ctrl+C", wait_ms=500)
    after_copy, copy_seen = ctx.st(), live.gui(key_hits)
    live.keys("Ctrl+V", wait_ms=1500)
    time.sleep(0.8)
    question = live.gui(modal)
    if question is not None:
        live.shot("key-paste-question")
        live.keys("Escape", target="modal", wait_ms=600)
    wait_for(lambda: len(ctx.st()["links"]) > len(st0["links"]), 8)  # the paste runs as a job
    st = ctx.st()
    found["Ctrl+C / Ctrl+V"] = {"copy changed the model": after_copy["objects"] != st0["objects"],
                                "paste question": question,
                                "objects": "%s -> %s" % (st0["objects"], st["objects"]),
                                "links": "%s -> %s" % (len(st0["links"]), len(st["links"])),
                                "undo": "%s -> %s" % (undo0, live.undo()),
                                "window actions": actions, "after Ctrl+C": copy_seen,
                                "after Ctrl+V": live.gui(key_hits), "row pick": picked}
    live.shot("key-paste")
    ctx.idle({})
    # PLAN-035 A1 binding: Ctrl+C on occurrences copies them, Ctrl+V pastes them linked into their assembly
    lane.check(len(st["links"]) == len(st0["links"]) + 1 and (live.undo() or 0) == undo0 + 1,
               "keys: Ctrl+C, Ctrl+V on an occurrence adds one linked occurrence in one undo step",
               found["Ctrl+C / Ctrl+V"])
    ctx.undo_back_to(undo0)
    for key, what in found.items():
        lane.note("keys on a selected occurrence, %s: %s" % (key, what))
        for part in ("row pick", "after Ctrl+C", "after Ctrl+V"):
            if part in what:
                lane.note("keys, %s, %s: %s" % (key, part, what[part]))
    lane.check(len(ctx.st()["links"]) == 4, "keys: the assembly is as before after the key probes", ctx.st()["links"])


def journal_tail(since):
    """The facade journal entries of the document after the first *since* (command, status, params, deleted)."""
    def read(doc):
        from Gui.commands import session
        return [(e.command_id, e.status, dict(e.params), list(e.deleted)) for e in list(session(doc).journal)[since:]]
    return read


def journal_len(doc):
    from Gui.commands import session
    return len(session(doc).journal)


_DELETE_SEEN = []


def watch_delete(_doc):
    """Record each FoamCAD Delete run: the object in edit and the occurrence steps it found (diagnosis only)."""
    import FoamGui
    for name, module in list(sys.modules.items()):
        cls = getattr(module, "Delete", None) if name.endswith("commands_display") else None
        if cls is None or getattr(cls.Activated, "_p35_watch", False):
            continue

        def activated(self, _orig=cls.Activated, _module=module):
            edit = FoamGui.ActiveDocument.getInEdit()
            steps, rest, refusal = _module.occurrence_delete_steps(_module.selected_objects())
            _DELETE_SEEN.append({"in edit": getattr(getattr(edit, "Object", None), "Name", edit and str(edit)),
                                 "steps": [s[0] for s in steps], "rest": [o.Name for o in rest],
                                 "refusal": refusal})
            return _orig(self)
        activated._p35_watch = True
        cls.Activated = activated
    return len(_DELETE_SEEN)


def delete_seen(_doc):
    import FoamGui
    edit = FoamGui.ActiveDocument.getInEdit()
    tools = [getattr(m, "last_tool")() for n, m in list(sys.modules.items())
             if n.endswith("toolmode") and hasattr(m, "last_tool")]
    patched = [n for n, m in list(sys.modules.items()) if n.endswith("commands_display") and hasattr(m, "Delete")
               and getattr(m.Delete.Activated, "_p35_watch", False)]
    return list(_DELETE_SEEN), {"in edit": getattr(getattr(edit, "Object", None), "Name", edit and str(edit)),
                                "last tool": tools, "watched": patched}


def joints_of(name):
    """The joints of the assembly that holds occurrence *name* which reference it (its mates and ground joint)."""
    def read(doc):
        from foamcad.cad.assembly_joint_repair import joints_referencing
        obj = doc.getObject(name)
        return sorted(joint.Name for _owner, joint in joints_referencing(doc, obj)) if obj is not None else []
    return read


def delete_key(ctx):
    """BUG-4729: Del on occurrences in an assembly runs CAD.ASSEMBLY.DELETE.OCCURRENCE (several: one CAD.BATCH of
    them, BUG-4727), no question, one undo step; one Ctrl+Z brings them back."""
    live, lane = ctx.live, ctx.lane
    if not ctx.asm:
        lane.check(False, "del: needs the assembly", ctx.asm)
        return
    live.esc_to_idle()
    undo_start, st0 = live.undo() or 0, ctx.st()
    for x in (60, 90, 120):  # fixture: three unconstrained occurrences of BoxC
        ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly=ctx.asm, source_document=live.made["document"],
                            source="BoxC", position=[live.mm(x), live.mm(40), live.mm(0)])
        lane.check(ok, "del: fixture: a free BoxC occurrence at X %s" % x, "" if ok else str(reply)[:300])
    known = {x["name"] for x in st0["links"]}
    names = [x["name"] for x in ctx.st()["links"] if x["name"] not in known]
    if not lane.check(len(names) == 3, "del: fixture: three new occurrences", names):
        return
    labels = live.gui(lambda d: [d.getObject(n).Label for n in names])

    def press_delete(rows, what, gone=None):
        live.esc_to_idle()
        live.gui(lambda d: __import__("FoamGui").Selection.clearSelection())
        # r116: on a loaded machine the tree takes the cleared selection late (its rows still showed BoxBLink) and
        # a click meanwhile selected nothing three times; wait for the tree, and for each click's selection
        wait_for(lambda: not any(live.gui(selection_now)["tree rows"]), 5)
        for _attempt in range(3):  # a first row click after the key probes can select nothing (as in keys)
            live.tree_select(*rows)
            wait_for(lambda: len(live.gui(selection_now)["all docs"]) == len(rows), 3)
            picked = live.gui(selection_now)
            if len(picked["all docs"]) == len(rows):
                break
        undo0, j0, seen0 = live.undo() or 0, live.gui(journal_len), live.gui(watch_delete)
        live.keys("Delete", wait_ms=800)
        seen, state = live.gui(delete_seen)
        lane.note("del %s: FoamCAD Delete runs %s; %s" % (what, seen[seen0:], state))
        question = live.gui(modal)
        if question is not None:
            live.shot("del-%s-question" % what)
            live.keys("Escape", target="modal", wait_ms=600)
        gone = gone or rows_names(rows)
        wait_for(lambda: not set(gone) & {x["name"] for x in ctx.st()["links"]}, 10)
        live.shot("del-%s" % what)
        return picked, question, undo0, live.gui(journal_tail(j0))

    def rows_names(rows):
        return [names[labels.index(r)] for r in rows]

    # one occurrence
    picked, question, undo0, tail = press_delete([labels[0]], "one")
    left = {x["name"] for x in ctx.st()["links"]}
    lane.note("del one: selection %s; journal %s" % (picked, tail))
    lane.check(question is None, "del: Del on one occurrence asks nothing", question)
    lane.check(names[0] not in left, "del: Del removes the selected occurrence", sorted(left))
    lane.check((live.undo() or 0) == undo0 + 1, "del: one occurrence, one undo step", "%s -> %s" % (undo0, live.undo()))
    ran = [t for t in tail if t[0] == "CAD.ASSEMBLY.DELETE.OCCURRENCE" and t[2].get("target") == names[0]]
    lane.check(ran and ran[0][1] in ("COMMITTED", "committed") and len(tail) == 1,
               "del: it ran CAD.ASSEMBLY.DELETE.OCCURRENCE (the facade op, nothing else)", tail)

    # two occurrences
    picked, question, undo0, tail = press_delete(labels[1:], "two")
    left = {x["name"] for x in ctx.st()["links"]}
    lane.note("del two: selection %s; journal %s" % (picked, tail))
    lane.check(question is None, "del: Del on two occurrences asks nothing", question)
    lane.check(not set(names[1:]) & left, "del: Del removes both selected occurrences", sorted(left))
    lane.check((live.undo() or 0) == undo0 + 1, "del: two occurrences, one undo step",
               "%s -> %s" % (undo0, live.undo()))
    steps = (tail[0][2].get("steps") or []) if len(tail) == 1 and tail[0][0] == "CAD.BATCH" else []
    lane.check(len(steps) == 2 and all(s.get("operation") == "CAD.ASSEMBLY.DELETE.OCCURRENCE" for s in steps)
               and tail[0][1] in ("COMMITTED", "committed"),
               "del: it ran one CAD.BATCH of two CAD.ASSEMBLY.DELETE.OCCURRENCE (BUG-4727 admits them)", tail)

    # one Ctrl+Z brings both back
    live.keys("Ctrl+Z", target="view", wait_ms=800)
    back = wait_for(lambda: set(names[1:]) <= {x["name"] for x in ctx.st()["links"]}, 8)
    lane.check(back and (live.undo() or 0) == undo0, "del: one Ctrl+Z brings both occurrences back",
               "%s; undo %s" % (sorted(x["name"] for x in ctx.st()["links"]), live.undo()))
    ctx.idle({})
    ctx.undo_back_to(undo_start)
    lane.check(len(ctx.st()["links"]) == len(st0["links"]), "del: the assembly is as before after the Del rows",
               ctx.st()["links"])

    # BUG-4729 (no regression): Del on a mated (BoxB) or grounded (BoxA) occurrence deletes it with its own joints,
    # one CAD.ASSEMBLY.DELETE.OCCURRENCE (BUG-5008), one undo step; one Ctrl+Z brings the part and its joints back
    for source, what in (("BoxB", "mated"), ("BoxA", "grounded")):
        name = ctx.links.get(source)
        own = live.gui(joints_of(name)) if name else []
        if not lane.check(bool(own), "del %s: %s's occurrence has joints of its own" % (what, source), own):
            continue
        label = live.gui(lambda d, n=name: d.getObject(n).Label)
        picked, question, undo0, tail = press_delete([label], what, gone=[name])
        status = (live.ui().get("status_bar") or {}).get("message")
        lane.note("del %s: selection %s; joints %s; journal %s; status %r" % (what, picked, own, tail, status))
        left = {x["name"] for x in ctx.st()["links"]}
        joints_left = live.gui(lambda d, js=own: [j for j in js if d.getObject(j) is not None])
        lane.check(question is None, "del %s: Del on %s asks nothing" % (what, source), question)
        lane.check(name not in left and not joints_left,
                   "del %s: Del removes %s and its joints %s" % (what, source, own),
                   {"links": sorted(left), "joints left": joints_left, "status": status})
        lane.check((live.undo() or 0) == undo0 + 1, "del %s: one undo step" % what, "%s -> %s" % (undo0, live.undo()))
        lane.check(len(tail) == 1 and tail[0][1] in ("COMMITTED", "committed")
                   and tail[0][0] == "CAD.ASSEMBLY.DELETE.OCCURRENCE" and tail[0][2].get("target") == name,
                   "del %s: one CAD.ASSEMBLY.DELETE.OCCURRENCE" % what, tail)
        live.keys("Ctrl+Z", target="view", wait_ms=800)
        back = wait_for(lambda: name in {x["name"] for x in ctx.st()["links"]}
                        and live.gui(joints_of(name)) == own, 8)
        lane.check(back and (live.undo() or 0) == undo0,
                   "del %s: one Ctrl+Z brings %s and its joints back" % (what, source),
                   "%s; joints %s; undo %s" % (sorted(x["name"] for x in ctx.st()["links"]),
                                               live.gui(joints_of(name)), live.undo()))
        ctx.idle({})
        ctx.undo_back_to(undo0)
    lane.check(len(ctx.st()["links"]) == len(st0["links"]), "del: the assembly is whole after the mated rows",
               ctx.st()["links"])


def scenario(live, lane):
    ctx = Ctx(live, lane)
    from Gui import ribbon_spec
    lane.note("tree under test: %s" % Path(ribbon_spec.__file__).resolve().parents[1])
    live.esc_to_idle()
    fixture(ctx)
    for part in (tab_shows, insert_cancel, insert_stays, insert_first, insert_more, mate, mate_held, fix_float, duplicate,
                 interference, bom, split_buttons, tree_menu, keyboard, delete_key):
        try:
            part(ctx)
        except Exception as exc:  # noqa: BLE001 - one part's crash fails it, the others still run
            import traceback
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
        try:
            ctx.idle({})
        except Exception:  # noqa: BLE001
            pass
    lane.note("final model: %s" % ctx.st())
    lane.note("input retries: %s" % live.__dict__.get("retries"))


L.run(scenario, NAME, timeout=880)
