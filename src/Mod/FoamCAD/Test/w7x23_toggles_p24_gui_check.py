# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X23: tree toggles, the Layout panel after Undo, and 3D Mode, driven through the GUI.

(2950) Space on a tree row and the tree's Toggle Visibility flip the visibility as one undo step; with a mixed
       selection each object flips (the shown ones hide, the hidden one shows) in one step; Ctrl+Z puts them back.
(2951) the tree's Toggle Selectability flips Selectable as one undo step; Ctrl+Z puts it back.
(2956) the tree menu offers no Toggle freeze (not undoable, not saved; FoamCAD holds a feature with Suppress).
(2976) the Layout panel's Published table follows Ctrl+Z of an Unpublish (the row comes back).
(3000) 3D Mode from the ribbon leaves a sketch in edit without an undo step.
(3053) Part view objects carry DiffuseColor (PartGui.ViewProviderPartExt wrappers); a BIM wall updates cleanly.

Input is ``input_pointer`` / ``input_keys`` (p24_live); the GUI thread builds fixtures, opens the Layout dock,
selects its table row and reads state.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def tree_entry(live, obj, text):
    """Right-click *obj* in the Structure tree and click the entry *text*; returns (entry, all entry texts)."""
    entries = []
    for attempt in range(8):  # a synthetic right-click sometimes brings up no menu
        if attempt:
            time.sleep(1.0)
            live.esc_to_idle()
        live.tree_select(obj)
        live.ptr(action="click", button="right", widget="FoamCADStructure", item=obj, wait_ms=800)
        entries = []
        for _ in range(10):
            entries = live.menu_entries()
            if entries:
                break
            time.sleep(0.4)
        found = live.entry(entries, text)
        if found is None:
            live.keys("Escape", wait_ms=300)
            continue
        reply, err = live.ptr(action="click", item=found.get("text"), wait_ms=1500)
        live.__dict__.setdefault("entry_clicks", []).append(str(reply)[:300])
        if err or (isinstance(reply, dict) and reply.get("triggered") is False):
            live.esc_to_idle()  # the menu closed before the click (another window took the activation): again
            continue
        return found, [str(e.get("text", "")).replace("&", "") for e in entries]
    return None, [str(e.get("text", "")).replace("&", "") for e in entries]


def _vis(live, *names):
    return live.gui(lambda d: [bool(d.getObject(n).Visibility) for n in names])


def _sel(live, name):
    return live.gui(lambda d: bool(d.getObject(name).ViewObject.Selectable))


def _settle_undo(live, want, seconds=6.0):
    end = time.time() + seconds
    u = live.undo()
    while u != want and time.time() < end:
        time.sleep(0.3)
        u = live.undo()
    return u


def toggles(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="TA", length=mm(10), width=mm(10), height=mm(10))
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="TB", length=mm(10), width=mm(10), height=mm(10),
            position=[mm(20), mm(0), mm(0)])
    live.esc_to_idle()

    u0 = live.undo()
    found, texts = tree_entry(live, "TA", "Toggle Visibility")
    lane.check(found is not None, "2950: the tree menu offers Toggle Visibility", str(texts))
    lane.check(not any(t.lower() == "toggle freeze" for t in texts),
               "2956: the tree menu offers no Toggle freeze",
               "freeze entries %s of %d entries" % ([t for t in texts if "freeze" in t.lower()], len(texts)))
    lane.check(any(t.lower() == "toggle selectability" for t in texts),
               "2951: the tree menu offers Toggle Selectability", str(texts))
    u1 = _settle_undo(live, (u0 or 0) + 1)
    lane.check(_vis(live, "TA") == [False] and u1 == (u0 or 0) + 1,
               "2950: tree Toggle Visibility hides TA as one undo step",
               "vis=%s undo %s -> %s clicks %s" % (_vis(live, "TA"), u0, u1, live.__dict__.get("entry_clicks", [])[-2:]))
    live.keys("Ctrl+Z", target="view", wait_ms=1000)
    lane.check(_vis(live, "TA") == [True] and _settle_undo(live, u0) == u0,
               "2950: Ctrl+Z shows TA again", "vis=%s undo=%s" % (_vis(live, "TA"), live.undo()))

    live.tree_select("TA")
    u0 = live.undo()
    live.keys("Space", widget="FoamCADStructure", wait_ms=1000)
    u1 = _settle_undo(live, (u0 or 0) + 1)
    lane.check(_vis(live, "TA") == [False] and u1 == (u0 or 0) + 1,
               "2950: Space on the tree row hides TA as one undo step", "vis=%s undo %s -> %s" % (_vis(live, "TA"), u0, u1))
    live.keys("Space", widget="FoamCADStructure", wait_ms=1000)
    u2 = _settle_undo(live, (u0 or 0) + 2)
    lane.check(_vis(live, "TA") == [True] and u2 == (u0 or 0) + 2,
               "2950: Space again shows TA, one more undo step", "vis=%s undo %s -> %s" % (_vis(live, "TA"), u1, u2))

    live.ex("CAD.VISIBILITY.SET", objects=["TB"], visible=False)
    live.tree_select("TA", "TB")
    u0 = live.undo()
    live.keys("Space", widget="FoamCADStructure", wait_ms=1200)
    u1 = _settle_undo(live, (u0 or 0) + 1)
    lane.check(_vis(live, "TA", "TB") == [False, True] and u1 == (u0 or 0) + 1,
               "2950: Space on a mixed selection flips each object (TA hides, TB shows) in one undo step",
               "vis=%s undo %s -> %s" % (_vis(live, "TA", "TB"), u0, u1))
    live.keys("Ctrl+Z", target="view", wait_ms=1000)
    lane.check(_vis(live, "TA", "TB") == [True, False],
               "2950: one Ctrl+Z restores both", "vis=%s" % _vis(live, "TA", "TB"))

    u0 = live.undo()
    found, texts = tree_entry(live, "TA", "Toggle Selectability")
    u1 = _settle_undo(live, (u0 or 0) + 1)
    lane.check(found is not None and not _sel(live, "TA") and u1 == (u0 or 0) + 1,
               "2951: tree Toggle Selectability makes TA unpickable as one undo step",
               "selectable=%s undo %s -> %s" % (_sel(live, "TA"), u0, u1))
    live.keys("Ctrl+Z", target="view", wait_ms=1000)
    lane.check(_sel(live, "TA"), "2951: Ctrl+Z makes TA pickable again", "selectable=%s" % _sel(live, "TA"))


def _layout_rows(live):
    def rows(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        table = FoamGui.getMainWindow().findChild(QtWidgets.QTableWidget, "FoamCADLayoutPublished")
        return [table.item(r, 0).text() for r in range(table.rowCount())] if table is not None else None
    return live.gui(rows)


def layout(live, lane):
    mm = live.mm
    ok, out = live.ex("CAD.DATUM.CREATE", kind="plane", plane="XY", position=[mm(0), mm(0), mm(5)], name="LMid")
    ok2, out2 = live.ex("CAD.LAYOUT.PUBLISH", name="MidOut", kind="datum_plane", source="LMid")
    if not lane.check(ok and ok2, "2976 fixture: a datum plane published as MidOut", str(out2)[:300]):
        return

    def open_and_pick(_doc):
        from Gui import panel_layout
        dock = panel_layout.show_layout_panel()
        table = dock._foamcad_published
        if table.rowCount():
            table.selectRow(0)
        return table.rowCount()
    lane.check(live.gui(open_and_pick) == 1, "2976: the Published table lists MidOut", str(_layout_rows(live)))
    u0 = live.undo()
    live.ptr(action="click", widget="FoamCADLayout_unpublish", wait_ms=1500)
    _settle_undo(live, (u0 or 0) + 1)
    lane.check(_layout_rows(live) == [], "2976: Unpublish empties the Published table", str(_layout_rows(live)))
    live.keys("Ctrl+Z", target="view", wait_ms=1500)
    time.sleep(0.5)
    rows = _layout_rows(live)
    lane.check(rows == ["MidOut"], "BUG-2976: after Ctrl+Z of the Unpublish the Published table lists MidOut again",
               "rows=%s undo=%s" % (rows, live.undo()))
    live.keys("Ctrl+Y", target="view", wait_ms=1500)
    time.sleep(0.5)
    rows = _layout_rows(live)
    lane.check(rows == [], "BUG-2976: after Ctrl+Y (redo) the table is empty again", "rows=%s" % rows)


def three_d_mode(live, lane):
    mm = live.mm

    def edit(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is None:
            gdoc.setEdit("SR")
        return gdoc.getInEdit() is not None

    ok = live.ex("CAD.SKETCH.CONSTRAIN", name="SR", width=mm(30), height=mm(15), plane="XY")[0]
    # a sketch left for the first time gets its region, a step of its own (BUG-4916); 3D Mode itself must add none
    ok = ok and live.ex("CAD.SKETCH.REGION.SYNC", source="SR")[0]
    if not lane.check(ok and live.gui(edit), "3000 fixture: sketch SR in edit"):
        return
    names0 = live.gui(lambda d: list(d.UndoNames))
    u0 = live.undo()
    out, _err = live.open_tool("ui:3d-mode")
    in_edit = True
    for _ in range(20):
        time.sleep(0.3)
        in_edit = live.gui(lambda d: __import__("FoamGui").getDocument(d.Name).getInEdit() is not None)
        if not in_edit:
            break
    time.sleep(0.8)
    names1 = live.gui(lambda d: list(d.UndoNames))
    u1 = live.undo()
    lane.check(not in_edit, "3000: 3D Mode leaves sketch edit", "in_edit=%s out=%s" % (in_edit, str(out)[:150]))
    lane.check(u1 == u0 and "Sketch recompute" not in names1,
               "BUG-3000: 3D Mode adds no undo step", "undo %s->%s names %s -> %s" % (u0, u1, names0[:3], names1[:3]))


def diffuse(live, lane):
    """BUG-3053: Part view objects are PartGui.ViewProviderPartExt wrappers with DiffuseColor (FreeCAD 1.1 keeps it
    as the compatibility view of ShapeAppearance); a BIM wall updates without an AttributeError."""
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="DA", length=mm(10), width=mm(10), height=mm(10))

    def read(doc):
        import Part
        f = doc.addObject("Part::Feature", "DPF")
        f.Shape = Part.makeBox(5, 5, 5)
        doc.recompute()
        out = {}
        for n in ("DA", "DPF"):
            v = doc.getObject(n).ViewObject
            out[n] = [type(v).__name__, hasattr(v, "DiffuseColor")]
        v = doc.getObject("DPF").ViewObject
        try:
            v.DiffuseColor = [(1.0, 0.0, 0.0, 0.0)]
            out["set"] = [round(c, 3) for c in v.ShapeAppearance[0].DiffuseColor[:3]]
        except Exception as exc:  # noqa: BLE001
            out["set"] = repr(exc)
        return out
    r = live.gui(read)
    lane.check(all(r[n] == ["ViewProviderPartExt", True] for n in ("DA", "DPF")),
               "BUG-3053: a Part primitive and a Part::Feature have PartGui.ViewProviderPartExt view objects with "
               "DiffuseColor", str(r))
    lane.check(r.get("set") == [1.0, 0.0, 0.0], "BUG-3053: DiffuseColor sets the ShapeAppearance colour", str(r))

    def wall(doc):
        import sys
        import Arch
        heard = []
        stderr = sys.stderr

        class Tee:
            def write(self, text):
                heard.append(text)
                return stderr.write(text)

            def flush(self):
                stderr.flush()
        sys.stderr = Tee()
        try:
            w = Arch.makeWall(None, length=2000, width=200, height=3000)
            doc.recompute()
            w.Height = 2500
            doc.recompute()
        finally:
            sys.stderr = stderr
        text = "".join(heard)
        try:  # the call the core makes on every change of the wall (ArchWall._ViewProviderWall.updateData)
            w.ViewObject.Proxy.updateData(w, "Shape")
            direct = None
        except Exception as exc:  # noqa: BLE001
            direct = "%s: %s" % (type(exc).__name__, exc)
        return {"wall": w.Name, "vp": type(w.ViewObject).__name__, "direct": direct,
                "attribute_error": bool(direct) or ("AttributeError" in text and "DiffuseColor" in text),
                "stderr": text[-400:]}
    r = live.gui(wall)
    lane.check(r.get("wall") and not r.get("attribute_error"),
               "BUG-3053: a BIM wall is made and updated with no DiffuseColor AttributeError", str(r)[:500])


def face_hide_follows(live, lane):
    """BUG-3053 regression guard: hidden faces still follow an appearance edit now that face_hide's Gui observer is
    connected only while faces are hidden (or an overlay waits for mesh swaps)."""
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="FH", length=mm(10), width=mm(10), height=mm(10))

    def state(doc):
        import sys
        from pivy import coin
        fh = next(m for n, m in sys.modules.items() if n.endswith("face_hide") and hasattr(m, "_GUI_CONNECTED"))
        v = doc.getObject("FH").ViewObject
        sa = coin.SoSearchAction()
        sa.setType(coin.SoType.fromName("SoBrepFaceSet"))
        sa.setInterest(coin.SoSearchAction.FIRST)
        sa.apply(v.RootNode)
        node = sa.getPath().getTail() if sa.getPath() else None
        return {"connected": fh._GUI_CONNECTED[0],
                "coords": node.getField("coordIndex").getNum() if node is not None else None}
    time.sleep(0.5)
    before = live.gui(state)
    lane.check(before["connected"] is False, "3053: with no hidden face the Gui observer is not connected", before)
    live.ex("CAD.VISIBILITY.FACES", targets=[{"object": "FH", "faces": [1]}], visible=False)
    time.sleep(0.8)
    hidden = live.gui(state)
    lane.check(hidden["connected"] is True and hidden["coords"] < before["coords"],
               "3053: hiding a face connects the Gui observer and takes the face out of the view", (before, hidden))

    def recolour(doc):
        v = doc.getObject("FH").ViewObject
        v.ShapeColor = (0.2, 0.6, 0.2)
    live.gui(recolour)
    time.sleep(0.8)
    edited = live.gui(state)
    lane.check(edited["coords"] == hidden["coords"],
               "3053: after an appearance edit the hidden face stays out of the view", (hidden, edited))
    live.ex("CAD.VISIBILITY.FACES", targets=[{"object": "FH"}], visible=True)
    time.sleep(0.8)
    shown = live.gui(state)
    lane.check(shown["connected"] is False and shown["coords"] == before["coords"],
               "3053: showing the faces again disconnects the Gui observer", shown)


def scenario(live, lane):
    for part in (diffuse, face_hide_follows, toggles, layout, three_d_mode):  # each part on its own: a baseline fault in one leaves the rest run
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - reported as a failed check
            lane.check(False, "%s ran to its end" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
        live.esc_to_idle()


L.run(scenario, "w7x23_toggles_p24_gui_check", timeout=600)
