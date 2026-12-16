# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 2-C r2, live: the model tree's menus and the ribbon's split buttons, driven with the MCP input tools.

BUG-2958  Assembly actions in a document with no assembly: only Insert part (PLAN-035 A2: it makes the assembly
          when the first part is placed) and Part properties are on; every other entry is off and says why. With an
          assembly, the entries come on.
BUG-2953  Select All Instances (Structure context menu) puts the object and every link to it into the selection
          (Gui::Selection), the same list document_inspect reports as ``instances`` (route diff GUI vs MCP).
BUG-2955  Insert Feature Here from the Structure menu: one undo step; Ctrl+Z restores, Ctrl+Y redoes; the inserted
          Chamfer's visibility matches the MCP insert (CAD.HISTORY.INSERT) on a twin fixture.
BUG-2931  A centre click on the Dimension split button (sketch edit) runs the tool and opens no menu, in a
          1366x768 window and maximised; every split button on that page has its middle on its face.

Run: ``Distribution/gui_evidence.py --script Test/r2_tree_ribbon_p24_gui_check.py``.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

TREE = "FoamCADStructure"
SCREEN = (1366, 768)


def wait_for(pred, seconds=8.0, step=0.3):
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


def entry_states(entries):
    return {str(e.get("text", "")).replace("&", ""): e.get("enabled", True) for e in entries}


# ------------------------------------------------------------------ BUG-2958
def assembly_actions(live, lane, tag):
    entries, out = live.open_menu("FoamCADAssemblyTreeActions", want="Part properties…")
    if not entries:
        entries, out = live.open_menu("FoamCADAssemblyTreeActions", point=[20, 10])
    states = entry_states(entries)
    live.shot("assembly-actions-" + tag)
    if live.ui().get("menus"):
        live.keys("Escape", wait_ms=300)
    lane.note("Assembly actions (%s): %s" % (tag, states))
    return states


def bug2958(live, lane):
    live.esc_to_idle()
    states = assembly_actions(live, lane, "no-assembly")
    if not lane.check(len(states) >= 20, "BUG-2958: the Assembly actions menu opens (%d entries)" % len(states)):
        return
    on = sorted(k for k, v in states.items() if v)
    lane.check(on == ["Insert part…", "Part properties…"],  # PLAN-035 A2: Insert makes the assembly on Place
               "BUG-2958: with no assembly only Insert part and Part properties are enabled", on)
    ok, v = live.ex("CAD.ASSEMBLY.CREATE", name="AsmR2")
    if not lane.check(ok, "BUG-2958: fixture assembly AsmR2", v):
        return
    states = assembly_actions(live, lane, "with-assembly")
    lane.check(states.get("Insert part…") is True and sum(1 for v in states.values() if v) >= 10,
               "BUG-2958: with an assembly the entries come on (Insert part… %s, %d on)"
               % (states.get("Insert part…"), sum(1 for v in states.values() if v)))


# ------------------------------------------------------------------ BUG-2953
def selection(_doc):
    import FoamGui
    out = set()
    for sel in FoamGui.Selection.getSelectionEx("", 0):
        subs = [s for s in sel.SubElementNames if s] or [""]
        for sub in subs:
            out.add((sel.Object.Name, sub))
    return sorted(out)


def clear_selection(_doc):
    import FoamGui
    FoamGui.Selection.clearSelection()


def bug2953(live, lane):
    live.esc_to_idle()
    mm = live.mm
    ok = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Bolt", length=mm(6), width=mm(6), height=mm(20))[0]
    ok = ok and live.ex("CAD.ASSEMBLY.CREATE", name="AsmI")[0]
    ok = ok and live.ex("CAD.ASSEMBLY.INSERT", assembly="AsmI", source="Bolt", name="BoltA")[0]
    ok = ok and live.ex("CAD.ASSEMBLY.INSERT", assembly="AsmI", source="Bolt", name="BoltB",
                        position=[mm(30), mm(0), mm(0)])[0]
    if not lane.check(ok, "BUG-2953: fixture Bolt with two occurrences BoltA, BoltB in AsmI"):
        return
    inspect = live.c.tool("document_inspect")[0]
    rows = {o.get("id"): o for o in (inspect.get("objects") or []) + (inspect.get("components") or [])}
    mcp = sorted((r["top"], r["subname"]) for r in (rows.get("BoltA") or {}).get("instances") or [])
    lane.check(len(mcp) == 3, "BUG-2953: document_inspect lists the three instances of BoltA (MCP route)", mcp)
    found, picked = None, None
    for _attempt in range(3):
        live.gui(clear_selection)
        live.tree_select("BoltA")
        live.ptr(action="click", button="right", widget=TREE, item="BoltA", wait_ms=500)
        entries = live.menu_entries()
        texts = [str(e.get("text", "")).replace("&", "") for e in entries]
        found = texts.count("Select All Instances")
        if found:
            picked = live.ptr(action="click", item="Select All Instances", wait_ms=800)
            if not live.entry_missed(*picked):
                break
        if live.ui().get("menus"):
            live.keys("Escape", wait_ms=300)
    lane.check(found == 1, "BUG-2953: the Structure menu has one Select All Instances entry (%s)" % found)
    gui = []
    wait_for(lambda: len(live.gui(selection)) >= 3, 5)
    gui = live.gui(selection)
    live.shot("select-all-instances")
    lane.check(len(gui) == 3, "BUG-2953: Select All Instances fills Gui::Selection with the three instances", gui)
    lane.check(gui == mcp, "BUG-2953: route diff: the GUI selection is the MCP instances list", {"gui": gui, "mcp": mcp})
    live.gui(clear_selection)


# ------------------------------------------------------------------ BUG-2955
def build_cuts(live, prefix):
    mm = live.mm
    ok = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=prefix + "BoxA", length=mm(40), width=mm(40),
                 height=mm(40), position=[mm(0), mm(0 if not prefix else 80), mm(0)])[0]
    ok = ok and live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=prefix + "BoxB", length=mm(20), width=mm(20),
                        height=mm(20), position=[mm(30), mm(10 + (0 if not prefix else 80)), mm(10)])[0]
    ok = ok and live.ex("CAD.PRIMITIVE.CREATE", kind="cylinder", name=prefix + "Cyl", radius=mm(5), height=mm(50),
                        position=[mm(10), mm(10 + (0 if not prefix else 80)), mm(-5)])[0]
    ok = ok and live.ex("CAD.BOOLEAN.CUT", base=prefix + "BoxA", tool=prefix + "BoxB", name=prefix + "Cut1")[0]
    ok = ok and live.ex("CAD.BOOLEAN.CUT", base=prefix + "Cut1", tool=prefix + "Cyl", name=prefix + "Cut2")[0]
    return ok


def model(doc):
    """{name: (visible, base names it is built on, volume)} and the undo/redo counts."""
    out = {}
    for o in doc.Objects:
        vo = getattr(o, "ViewObject", None)
        links = sorted(x.Name for x in o.OutList)
        vol = round(o.Shape.Volume, 3) if hasattr(o, "Shape") and not o.Shape.isNull() else None
        out[o.Name] = (bool(vo.Visibility) if vo is not None else None, links, vol)
    return {"objects": out, "undo": doc.UndoCount, "redo": doc.RedoCount}


def chamfer_after(snapshot, cut1):
    """The chamfer built on *cut1* in a model snapshot, as (name, visible, its dependants' visibility)."""
    objs = snapshot["objects"]
    prefix = cut1[:-len("Cut1")]
    for name, (vis, links, _vol) in objs.items():
        # the inserted feature is whatever now stands on Cut1 other than the cut that followed it
        if cut1 in links and name not in (cut1, prefix + "Cut2"):
            users = {n: v[0] for n, v in objs.items() if name in v[1]}
            return name, vis, users
    return None


def key_until(live, key, pred, tries=4):
    """input_keys *key* on the 3D view until *pred()* holds (BUG-3055: a Ctrl+Y can be dropped); returns presses."""
    for n in range(1, tries + 1):
        live.keys(key, target="view", wait_ms=600)
        if wait_for(pred, 4):
            return n
    return None


def bug2955(live, lane):
    live.esc_to_idle()
    if not lane.check(build_cuts(live, "T") and build_cuts(live, ""), "BUG-2955: twin Cut1/Cut2 fixtures (T* GUI, plain MCP)"):
        return
    live.gui(lambda doc: doc.recompute())
    before = live.gui(model)
    opened = False
    for _attempt in range(3):
        live.gui(clear_selection)
        live.tree_select("TCut1")
        live.ptr(action="click", button="right", widget=TREE, item="TCut1", wait_ms=500)
        entries = [str(e.get("text", "")) for e in live.menu_entries()]
        if not any("Insert Feature Here" in t for t in entries):
            lane.note("context menu on TCut1 without Insert Feature Here: selection %s, entries %s"
                      % (live.gui(selection), entries))
        out = live.ptr(action="click", item="Insert Feature Here...", wait_ms=1500)
        if wait_for(lambda: any(d.get("objectName") == "FoamCADInsertAtBar" for d in live.ui().get("dialogs") or []), 5):
            opened = True
            break
        if live.ui().get("menus"):
            live.keys("Escape", wait_ms=300)
    if not lane.check(opened, "BUG-2955: Insert Feature Here opens its dialog from the Structure menu", out):
        return
    st = live.ui(panel="FoamCADInsertAtBar")
    after_value = next((f.get("value") for f in (st.get("panel") or {}).get("fields") or []
                        if f.get("objectName") == "FoamCADInsert_after"), None)
    lane.note("insert dialog: after=%s" % after_value)
    if after_value != "TCut1":
        live.ptr(action="click", widget="FoamCADInsert_after", wait_ms=500)
        live.ptr(action="click", item="TCut1", wait_ms=500)
    live.ptr(action="click", widget="FoamCADInsert_params", wait_ms=300)
    for _ in range(4):
        if (live.ui().get("focus") or {}).get("objectName") == "FoamCADInsert_params":
            break
        live.keys("Tab", wait_ms=200)
    live.keys("Ctrl+A", wait_ms=100)
    live.typ("distance=2 mm, edges=[1]", wait_ms=300)
    live.shot("insert-typed")
    live.keys("Return", wait_ms=1500)
    wait_for(lambda: not any(d.get("objectName") == "FoamCADInsertAtBar" for d in live.ui().get("dialogs") or []), 10)
    wait_for(lambda: live.gui(model)["undo"] > before["undo"], 20)
    after = live.gui(model)
    lane.check(after["undo"] == before["undo"] + 1, "BUG-2955: Insert commits one undo step (%d -> %d)"
               % (before["undo"], after["undo"]))
    gui_chamfer = chamfer_after(after, "TCut1")
    lane.check(gui_chamfer is not None, "BUG-2955: the GUI insert built a Chamfer on TCut1",
               gui_chamfer or {k: v for k, v in after["objects"].items() if k not in before["objects"] or k.startswith("T")})
    live.shot("insert-done")
    if gui_chamfer is None:
        return
    name = gui_chamfer[0]
    lane.check(after["objects"]["TCut2"][1] == sorted([name, "TCyl"]),
               "BUG-2955: TCut2 is rebuilt on the inserted Chamfer", after["objects"]["TCut2"])
    # undo / redo with the keyboard
    n = key_until(live, "Ctrl+Z", lambda: live.gui(model)["undo"] == after["undo"] - 1)
    undone = live.gui(model)
    lane.check(n is not None and name not in undone["objects"]
               and undone["objects"]["TCut2"][1] == before["objects"]["TCut2"][1],
               "BUG-2955: Ctrl+Z removes the insert and TCut2 is on TCut1 again (presses %s)" % n,
               {k: v for k, v in undone["objects"].items() if k.startswith("T")})
    n = key_until(live, "Ctrl+Y", lambda: live.gui(model)["undo"] == after["undo"])
    redone = live.gui(model)
    lane.check(n is not None and redone["objects"] == after["objects"],
               "BUG-2955: Ctrl+Y redoes the insert, the same model as after Done (presses %s)" % n,
               {k: (after["objects"].get(k), redone["objects"].get(k)) for k in set(after["objects"]) | set(redone["objects"])
                if after["objects"].get(k) != redone["objects"].get(k)})
    # the MCP route on the twin
    ok, v = live.ex("CAD.HISTORY.INSERT", operation="CAD.CHAMFER", after="Cut1",
                    params={"edges": [1], "distance": live.mm(2)})
    mcp = live.gui(model)
    mcp_chamfer = chamfer_after(mcp, "Cut1")
    lane.check(ok and mcp_chamfer is not None, "BUG-2955: the MCP insert built a Chamfer on Cut1", v if not ok else mcp_chamfer)
    if mcp_chamfer is not None:
        gui_now = chamfer_after(mcp, "TCut1")
        lane.check(gui_now is not None and gui_now[1] == mcp_chamfer[1],
                   "BUG-2955: route diff: the GUI and MCP Chamfers have the same visibility (GUI %s, MCP %s)"
                   % (gui_now and gui_now[1], mcp_chamfer[1]), {"gui": gui_now, "mcp": mcp_chamfer})
        lane.check(mcp["objects"][gui_now[0]][2] == mcp["objects"][mcp_chamfer[0]][2],
                   "BUG-2955: route diff: same Chamfer volume", [mcp["objects"][gui_now[0]][2],
                                                                 mcp["objects"][mcp_chamfer[0]][2]])
        lane.check(mcp["objects"]["TCut2"][0] == mcp["objects"]["Cut2"][0] is True,
                   "BUG-2955: route diff: Cut2 shown on both routes")


# ------------------------------------------------------------------ BUG-2931
def _qt():
    from PySide6 import QtCore, QtWidgets
    return QtCore, QtWidgets


def resize_to_screen(_doc):
    import FoamGui
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    window.showNormal()
    QtWidgets.QApplication.processEvents()
    frame, inner = window.frameGeometry(), window.geometry()
    window.resize(SCREEN[0] - (frame.width() - inner.width()), SCREEN[1] - (frame.height() - inner.height()))
    window.move(0, 0)
    for _ in range(5):
        QtWidgets.QApplication.processEvents()
    return [window.width(), window.height()]


def maximise(_doc):
    import FoamGui
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    window.showMaximized()
    for _ in range(5):
        QtWidgets.QApplication.processEvents()
    return [window.width(), window.height()]


def split_buttons(_doc):
    """Every visible split button (a face plus a drop-down strip) on the current ribbon page: is its middle on the
    face (runs the command) rather than on the strip (opens the menu)?"""
    import FoamGui
    _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    page = tabs.currentWidget()
    out = []
    for b in page.findChildren(QtWidgets.QToolButton):
        if b.menu() is None or not b.isVisible() or b.popupMode() != QtWidgets.QToolButton.MenuButtonPopup:
            continue
        opt = QtWidgets.QStyleOptionToolButton()
        b.initStyleOption(opt)
        strip = b.style().subControlRect(QtWidgets.QStyle.CC_ToolButton, opt, QtWidgets.QStyle.SC_ToolButtonMenu, b)
        centre = b.rect().center()
        out.append({"name": b.objectName(), "width": b.width(), "strip": [strip.x(), strip.y(), strip.width(),
                                                                          strip.height()],
                    "centre_on_face": not strip.contains(centre)})
    return out


def sketch_edit(name):
    def arm(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is not None:
            gdoc.resetEdit()
        gdoc.setEdit(name)
        return gdoc.getInEdit() is not None
    return arm


def leave_edit(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def status_hints(_doc):
    """The texts of the status bar's labels (the sketcher's input hints, e.g. Dimension's 'pick point or edge')."""
    import FoamGui
    _, QtWidgets = _qt()
    bar = FoamGui.getMainWindow().statusBar()
    return sorted({w.text() for w in bar.findChildren(QtWidgets.QLabel) if w.isVisible() and w.text()})


def running_command(_doc):
    """The sketcher's active draw/constraint handler, if any (its name), read from the edit view provider."""
    import FoamGui
    gdoc = FoamGui.ActiveDocument
    vp = gdoc.getInEdit() if gdoc is not None else None
    if vp is None:
        return None
    try:
        return bool(vp.isToolActive()) if hasattr(vp, "isToolActive") else None
    except Exception:  # noqa: BLE001
        return None


def bug2931(live, lane):
    live.esc_to_idle()
    if not lane.check(live.ex("CAD.SKETCH.CREATE", name="DimSketch", plane="XY")[0], "BUG-2931: fixture DimSketch"):
        return
    for label, size_fn in (("1366x768", resize_to_screen), ("maximised", maximise)):
        size = live.gui(size_fn)
        time.sleep(0.5)
        if not lane.check(live.gui(sketch_edit("DimSketch")), "BUG-2931 %s: DimSketch is in edit" % label):
            return
        tab = live.ribbon["Sketcher_Dimension"][0]
        live.tab(tab)
        time.sleep(0.5)
        faces = live.gui(split_buttons)
        lane.note("%s %s split buttons: %s" % (label, size, faces))
        dim = next((f for f in faces if f["name"] == "FoamCADRibbon_Sketcher_Dimension"), None)
        lane.check(dim is not None and dim["centre_on_face"],
                   "BUG-2931 %s: the Dimension split button's middle is on its face" % label, dim)
        lane.check(faces and all(f["centre_on_face"] for f in faces),
                   "BUG-2931 %s: every split button on the %s page has its middle on its face" % (label, tab),
                   [f for f in faces if not f["centre_on_face"]])
        hints_before = live.gui(status_hints)
        out = live.ptr(action="click", widget="FoamCADRibbon_Sketcher_Dimension", wait_ms=800)
        hints = live.gui(status_hints)
        menus = live.ui().get("menus") or []
        live.shot("dimension-centre-click-" + label)
        lane.check(not menus, "BUG-2931 %s: a centre click opens no menu" % label, menus)
        if menus:
            live.keys("Escape", wait_ms=300)
        state = live.active()
        lane.note("%s after the centre click: active %s, reply %s" % (label, state, str(out)[:300]))
        dim_hint = any("pick point or edge" in h for h in hints) and not any("pick point or edge" in h for h in hints_before)
        lane.check(dim_hint or "Dimension" in str(state) or bool(live.gui(running_command)),
                   "BUG-2931 %s: the centre click runs the Dimension tool (its 'pick point or edge' hint appears)" % label,
                   {"before": hints_before, "after": hints})
        live.keys("Escape", wait_ms=400)
        live.keys("Escape", wait_ms=400)
        live.gui(leave_edit)


def scenario(live, lane):
    for part in (bug2958, bug2953, bug2955, bug2931):
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - one part's crash fails it, the others still run
            import traceback
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
        live.esc_to_idle()
    lane.note("input retries: %s" % live.__dict__.get("retries"))


L.run(scenario, "r2_tree_ribbon_p24_gui_check", timeout=900)
