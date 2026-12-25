# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X11 live check: facade options a panel lacked, driven through the GUI (CLAUDE.md section 5).

- BUG-3418 / BUG-3329: Pull, Pull Radius, Offset Face, Fill (intent, seed, name), Shell and Mirror (name, pivot),
  Linear / Circular Pattern (feature, spacings2, centre), Combine (name), Draft, Hole, Pad (name), Loft (Advanced
  check_compatibility), Fillet (Full round and Face fillet modes);
- BUG-3376: the composite fields (Helix axis, Move/Rotate/Scale axis and centre, Bend/Twist axis, centre and bend
  direction) are named in ui_state; Surface from Curves offers the network fill type; Iso Curve, Mesh Section and
  Trim Curve open their panels on a selection;
- BUG-3393: Title Block sheet chooser, Revision Table X / Y, Base View and Make Drawing source;
- BUG-3392: Broken View opens with a span inside a 50 mm part and Done commits it;
- BUG-3324: Image Underlay offers a name; Support Bundle's save dialog opens in the FileOpenSavePath folder;
- BUG-3366: Structure > Layers: Space toggles the chosen layer, Add selection with no layer chosen says so, Delete
  of the last layer leaves no empty layer container;
- BUG-3367: Structure > Views > Toggle grid shows and hides the grid (grid tracker Visible);
- BUG-3369: the Annotation Styles Editor's style list and its "Add new..." entry are reachable.

Run: bash W7/X11/run.sh <tag>
"""

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import FoamApp as App  # noqa: E402
import p24_live as L  # noqa: E402

FOLDER_KEYS = ("default", "image", "support")


def wait_for(cond, seconds=15.0, step=0.4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = cond()
        if value:
            return value
        time.sleep(step)
    return cond()


def dialogs(live):
    return live.ui().get("dialogs") or []


def file_dialog(live):
    return wait_for(lambda: next((d for d in dialogs(live) if d.get("class") in ("QFileDialog", "Gui::FileDialog")),
                                 None))


def esc_dialogs(live, limit=4):
    for n in range(limit + 1):
        if not dialogs(live):
            return n
        if n < limit:
            live.keys("Escape", wait_ms=800)
    return None


def names(live):
    return live.gui(lambda d: sorted(o.Name for o in d.Objects))


def undo_count(live):
    return live.gui(lambda d: d.UndoCount)


def last_notice(live):
    def read(_doc):
        from Gui import notices
        entries = notices.NOTICES.entries()  # newest first
        return entries[0].text if entries else ""
    return live.gui(read)


def items_of(panel):
    out = []
    for f in panel.get("fields") or []:
        out.extend(f.get("items") or [])
    return out


def value_of(panel, key):
    f = next((f for f in panel.get("fields") or [] if f.get("field") == key), None)
    return None if f is None else f.get("value")


def number(text):
    try:
        return float(str(text).replace(",", ".").split()[0].rstrip("m"))
    except (ValueError, IndexError):
        return None


# ---------------------------------------------------------------- fixtures


def fixtures(live, lane):
    mm = live.mm
    made = []
    for name, kind, extra in (("XB", "box", dict(length=mm(40), width=mm(30), height=mm(20))),
                              ("XB2", "box", dict(length=mm(40), width=mm(30), height=mm(20),
                                                  position=[mm(20), mm(0), mm(0)])),
                              ("XC", "cylinder", dict(radius=mm(10), height=mm(20),
                                                      position=[mm(100), mm(0), mm(0)])),
                              ("XS", "box", dict(length=mm(50), width=mm(20), height=mm(10),
                                                 position=[mm(0), mm(-80), mm(0)]))):
        ok, reply = live.ex("CAD.PRIMITIVE.CREATE", kind=kind, name=name, **extra)
        made.append((name, ok))
    live.feature("XP", lambda Part, V: Part.makePlane(30, 20, V(0, 60, 0)))
    live.feature("XL1", lambda Part, V: Part.makeLine(V(0, 100, 0), V(30, 100, 0)))
    live.feature("XL2", lambda Part, V: Part.makeLine(V(0, 120, 0), V(30, 120, 5)))
    ok, reply = live.ex("DRAWING.NEW_SHEET", template="A4_Landscape_titleblock", name="XSheet")
    made.append(("XSheet", ok))
    ok, reply = live.ex("DRAWING.VIEW.BASE", sheet="XSheet", source=["XS"], direction="front", name="XView",
                        scale=1.0)
    made.append(("XView", ok))
    present = set(names(live))
    lane.check(all(ok for _n, ok in made) and {"XB", "XB2", "XC", "XS", "XP", "XL1", "XL2"} <= present,
               "fixtures made (boxes, cylinder, plane, two lines, a titleblock sheet with a front view of XS)",
               "%s %s" % (made, sorted(present)))
    sheet = next((n for n in present if n.startswith("XSheet")), "XSheet")
    view = next((n for n in present if n.startswith("XView")), "XView")
    return sheet, view


# ---------------------------------------------------------------- design tools (BUG-3418, BUG-3329)


def design_tools(live, lane):
    K = L.keys_case
    K(live, lane, "Pull", "FoamCAD_Pull", ("intent", "seed", "name", "draft"), select=("XB.Face6",))
    K(live, lane, "Pull Radius", "FoamCAD_PullRadius", ("intent", "seed", "name", "relations"), select=("XC.Face1",))
    K(live, lane, "Offset Face", "FoamCAD_OffsetFace", ("intent", "seed", "name"), select=("XB.Face6",))
    K(live, lane, "Fill", "FoamCAD_Fill", ("intent", "seed", "name"), select=("XB.Face6",))
    K(live, lane, "Shell", "FoamCAD_Shell", ("name",), select=("XB.Face6",))
    K(live, lane, "Mirror", "FoamCAD_Mirror", ("name", "pivot"), select=("XB",))
    K(live, lane, "Linear Pattern", "FoamCAD_PatternLinear", ("feature", "spacings2"), select=("XB",))
    K(live, lane, "Circular Pattern", "FoamCAD_PatternCircular", ("feature", "centre"), select=("XB",))
    K(live, lane, "Combine", "FoamCAD_DirectCombineMerge", ("name",), select=("XB", "XB2"))
    K(live, lane, "Subtract", "FoamCAD_DirectCombineSubtract", ("name",), select=("XB", "XB2"))
    K(live, lane, "Intersect", "FoamCAD_DirectCombineIntersect", ("name", "keep_overlap"), select=("XB", "XB2"))
    K(live, lane, "Draft", "FoamCAD_Draft", ("name",), select=("XB.Face1",))
    K(live, lane, "Hole", "FoamCAD_Hole", ("name",), select=("XB.Face6",))
    K(live, lane, "Pad", "FoamCAD_Pad", ("name",), select=("XP",))
    K(live, lane, "Loft", "FoamCAD_Loft", ("check_compatibility",))
    panel = K(live, lane, "Fillet", "FoamCAD_Fillet", (), select=("XB.Edge1",))
    modes = items_of(panel)
    lane.check("Full round" in modes and "Face fillet" in modes,
               "Fillet: the station Mode offers Full round and Face fillet (full_round / face_fillet)",
               str(sorted(set(modes)))[:300])


# ---------------------------------------------------------------- surface tools (BUG-3376)


def surface_tools(live, lane):
    K = L.keys_case
    K(live, lane, "Helix", "FoamCAD_CurveHelix", ("axis",))
    K(live, lane, "Move/Rotate/Scale", "FoamCAD_SurfaceTransform", ("axis", "center"), select=("XP",))
    K(live, lane, "Bend/Twist", "FoamCAD_SurfaceDeform", ("axis", "center", "direction"), select=("XP",))
    K(live, lane, "Surface from Curves", "FoamCAD_SurfaceFromCurves", ("fill_type",), select=("XL1", "XL2"))
    K(live, lane, "Iso Curve", "FoamCAD_CurveIso", ("direction", "parameter"), select=("XP.Face1",))
    K(live, lane, "Mesh Section", "FoamCAD_CurveMeshSection", ("axis", "stations", "smooth"), select=("XB",))
    panel = K(live, lane, "Trim Curve", "FoamCAD_CurveTrim", ("keep",), select=("XL1.Edge1", "XL2.Edge1"))
    lane.check("Nearest the picked point" in items_of(panel),
               "Trim Curve: Keep offers 'Nearest the picked point' (point = the click on the curve)",
               str(items_of(panel))[:200])
    panel = K(live, lane, "Untrim", "FoamCAD_SurfaceUntrim", ("mode",), select=("XP.Face1",))
    lane.check(any("Loop" in i for i in items_of(panel)),
               "Untrim: Remove offers Loop (the picked edge is the loop)", str(items_of(panel))[:200])
    # T294: Edit 3D Sketch on a 3D sketch shows action, element, point, to and constraint
    mm = live.mm
    live.esc_to_idle()
    ok, _reply = live.ex("CAD.SKETCH3D.CREATE", name="XK", elements=[
        {"kind": "polyline", "points": [[mm(0), mm(0), mm(90)], [mm(10), mm(1), mm(90)], [mm(10), mm(9), mm(93)]]}])
    sketch = next((n for n in names(live) if n.startswith("XK")), "XK")
    K(live, lane, "Edit 3D Sketch", "FoamCAD_Sketch3DEdit", ("action", "element", "point", "to", "constraint"),
      select=(sketch,))
    # T270 / T278 / T294: opened with nothing picked the tool arms; the pick opens its panel with every option
    for label, action, pick, keys in (("Iso Curve", "FoamCAD_CurveIso", "XP.Face1", ("direction", "parameter")),
                                      ("Mesh Section", "FoamCAD_CurveMeshSection", "XB",
                                       ("axis", "stations", "smooth")),
                                      ("Edit 3D Sketch", "FoamCAD_Sketch3DEdit", sketch,
                                       ("action", "element", "point", "to", "constraint"))):
        live.esc_to_idle()
        live.select()
        live.open_tool(action)
        armed = live.active()
        live.select(pick)
        panel = wait_for(lambda: (lambda p: p if p.get("fields") else None)(live.panel()), seconds=8) or {}
        live.shot("%s-armed" % label.replace(" ", "_"))
        lane.check(all(live.has_key(k, panel) for k in keys),
                   "BUG-3376 %s armed with nothing picked: the pick opens its panel with %s" % (label, ", ".join(keys)),
                   "%s armed=%s after=%s notice=%s" % (sorted(live.field_keys(panel))[:30], armed, live.active(),
                                                       last_notice(live)[:160]))
        if action == "FoamCAD_CurveIso":  # BUG-3372 stays: Enter applies the open form, one undo step
            undo0, before = undo_count(live), set(names(live))
            live.keys("Return", wait_ms=1500)  # D5 (owner 2026-11-24): nothing typed yet, so the first Enter asks
            lane.check(undo_count(live) == undo0 and set(names(live)) == before,
                       "BUG-3376 Iso Curve: the first Enter on untouched values commits nothing (D5)")
            live.keys("Return", wait_ms=2500)
            made = wait_for(lambda: sorted(set(names(live)) - before), seconds=10)
            lane.check(bool(made) and undo_count(live) == undo0 + 1,
                       "BUG-3376 Iso Curve: the second Enter on the opened panel makes the curve (one undo step)",
                       "new=%s undo %s->%s" % (made, undo0, undo_count(live)))
    live.esc_to_idle()


# ---------------------------------------------------------------- drawing (BUG-3393, BUG-3392)


def drawing_tools(live, lane, sheet, view):
    K = L.keys_case
    K(live, lane, "Title Block", "FoamCAD_DrawingTitleBlock", ("sheet",), select=(sheet,))
    K(live, lane, "Revision Table", "FoamCAD_DrawingRevision", ("x", "y"), select=(sheet,))
    K(live, lane, "Base View", "FoamCAD_DrawingBaseView", ("source",), select=("XB",))
    K(live, lane, "Make Drawing", "FoamCAD_DrawingMake", ("source",), select=("XB",))
    # BUG-3392: the span of a Broken View of the 50 mm XS opens inside the part, and Done commits it
    live.esc_to_idle()
    live.select(view)
    live.open_tool("FoamCAD_DrawingBroken")
    panel = live.panel()
    start, end = number(value_of(panel, "start")), number(value_of(panel, "end"))
    lane.note("Broken View opened with start=%r end=%r" % (value_of(panel, "start"), value_of(panel, "end")))
    lane.check(start is not None and end is not None and 0 < start < end < 50.0,
               "BUG-3392 Broken View opens with a span inside the 50 mm part", "start=%s end=%s" % (start, end))
    before, undo0 = set(names(live)), undo_count(live)
    live.commit("Done", wait_ms=4000)
    made = wait_for(lambda: sorted(n for n in set(names(live)) - before if n.startswith("Broken")), seconds=20)
    lane.check(bool(made) and undo_count(live) == undo0 + 1,
               "BUG-3392 Done on the opening values makes the broken view (one undo step)",
               "new=%s undo %s->%s notice=%s" % (made, undo0, undo_count(live), last_notice(live)[:200]))
    live.esc_to_idle()


# ---------------------------------------------------------------- BUG-3324


def tiny_png(folder):
    path = os.path.join(folder, "w7x11_underlay.png")

    def write(_doc):
        from PySide6 import QtGui
        image = QtGui.QImage(8, 6, QtGui.QImage.Format_RGB32)
        image.fill(0x3366cc)
        return image.save(path, "PNG")
    live_ok = L.on_gui(lambda: write(None))
    return path if live_ok else None


def set_dialog_folder(folder, keys=FOLDER_KEYS, remembered=True):
    App.ParamGet("User parameter:BaseApp/Preferences/Dialog").SetBool("DontUseNativeDialog", True)
    App.ParamGet("User parameter:BaseApp/Preferences/General").SetString("FileOpenSavePath",
                                                                          str(folder).replace("\\", "/"))
    group = App.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/DialogFolders")
    for key in keys:
        if remembered:
            group.SetString(key, str(folder))
        else:
            group.RemString(key)


def fd_accept(live, path, button="Open", wait_ms=3000):
    live.keys("ctrl+a", wait_ms=300)
    live.typ(os.path.basename(str(path)), wait_ms=700)
    live.keys("Tab", wait_ms=500)
    live.ptr(action="click", item=button, wait_ms=wait_ms)
    for _ in range(2):
        if any(d.get("class") in ("QFileDialog", "Gui::FileDialog") for d in dialogs(live)):
            live.ptr(action="click", item=button, wait_ms=wait_ms)


def underlay(live, lane, folder):
    png = tiny_png(folder)
    live.esc_to_idle()
    live.select()
    set_dialog_folder(folder)
    live.open_tool("FoamCAD_ReferenceImage", wait_ms=2500)
    lane.check(bool(file_dialog(live)), "Image Underlay opens a file dialog", str(png))
    fd_accept(live, png)
    panel = wait_for(lambda: live.panel() if live.active().get("options_tool") else None, seconds=10) or {}
    lane.note("Underlay panel fields=%s" % sorted(live.field_keys(panel)))
    lane.check(live.has_key("name", panel), "BUG-3324 the Image Underlay panel has a control for 'name'")
    esc_dialogs(live)
    live.esc_to_idle()


def support_bundle(live, lane, folder):
    start = os.path.join(folder, "support-start")
    os.makedirs(start, exist_ok=True)
    live.esc_to_idle()
    set_dialog_folder(start, keys=("support",), remembered=False)
    live.open_tool("FoamCAD_SupportBundle", wait_ms=2500)
    box = wait_for(lambda: next((d for d in dialogs(live) if d.get("class") == "QMessageBox"), None), seconds=20)
    lane.check(bool(box), "Support Bundle shows what it holds first", str(dialogs(live))[:200])
    if box:
        live.ptr(action="click", item="Choose where to save...", wait_ms=2500)
    fd = file_dialog(live) or {}
    shown = " | ".join(str(f.get("value")) for f in fd.get("fields") or [] if f.get("kind") in ("combo", "text"))
    lane.note("Support Bundle save dialog fields: %s" % shown[:400])
    want = os.path.normcase(os.path.normpath(start))
    hit = any(os.path.normcase(os.path.normpath(str(f.get("value") or ""))) == want
              for f in fd.get("fields") or [] if f.get("kind") == "combo")
    lane.check(bool(fd) and hit, "BUG-3324 the Support Bundle save dialog opens in the FileOpenSavePath folder",
               "want %s; dialog %s" % (start, shown[:300]))
    esc_dialogs(live)
    live.esc_to_idle()


# ---------------------------------------------------------------- Structure dock (BUG-3366, BUG-3367)


def structure_tab(live, label):
    return live.ptr(action="click", widget="FoamCADStructureTabs", item=label, wait_ms=1500)


def layer_state(live):
    def read(doc):
        from Gui.structure import is_layer
        layers = [o for o in doc.Objects if is_layer(o)]
        return {"layers": [(o.Name, bool(o.Visibility), [m.Name for m in o.Group]) for o in layers],
                "containers": [o.Name for o in doc.Objects
                               if getattr(getattr(o, "Proxy", None), "Type", "") == "LayerContainer"]}
    return live.gui(read)


def list_rows(live):
    def read(_doc):
        import FoamGui
        from PySide6 import QtCore, QtWidgets
        widget = FoamGui.getMainWindow().findChild(QtWidgets.QListWidget, "FoamCADStructureListLayers")
        return [(widget.item(i).text(), widget.item(i).checkState() == QtCore.Qt.Checked)
                for i in range(widget.count())]
    return live.gui(read)


def layers(live, lane):
    live.esc_to_idle()
    ok, _reply = live.ex("DRAFT.LAYER", action="create", name="XLayer")
    structure_tab(live, "Layers")
    rows = wait_for(lambda: [r for r in list_rows(live) if r[0].startswith("XLayer")], seconds=8)
    lane.check(ok and bool(rows), "a layer made over MCP is listed on the Layers tab", str(list_rows(live)))
    row = rows[0][0] if rows else "XLayer  (0)"
    # Add selection with no layer chosen: the user is told, nothing changes
    live.gui(lambda _d: __import__("FoamGui").getMainWindow().findChild(
        __import__("PySide6.QtWidgets", fromlist=["QListWidget"]).QListWidget,
        "FoamCADStructureListLayers").clearSelection())
    live.select("XB")
    undo0 = undo_count(live)
    live.ptr(action="click", widget="FoamCADStructureAddselection", wait_ms=1500)
    notice = last_notice(live)
    state = layer_state(live)
    lane.check("choose a layer" in notice and undo_count(live) == undo0
               and all(not members for _n, _v, members in state["layers"]),
               "BUG-3366 Add selection with no layer chosen says to choose one and changes nothing",
               "notice=%r undo %s->%s %s" % (notice[:160], undo0, undo_count(live), state))
    # Space on the chosen row toggles its tick and the layer's visibility (one undo step)
    live.ptr(action="click", widget="FoamCADStructureListLayers", item=row, wait_ms=800)
    undo0 = undo_count(live)
    live.keys("space", wait_ms=1500)
    state = wait_for(lambda: (lambda s: s if s["layers"] and not s["layers"][0][1] else None)(layer_state(live)),
                     seconds=6) or layer_state(live)
    lane.check(bool(state["layers"]) and state["layers"][0][1] is False and undo_count(live) == undo0 + 1,
               "BUG-3366 Space on the chosen layer hides it (tick cleared, one undo step)",
               "%s rows=%s undo %s->%s" % (state, list_rows(live), undo0, undo_count(live)))
    live.keys("space", wait_ms=1500)
    state = wait_for(lambda: (lambda s: s if s["layers"] and s["layers"][0][1] else None)(layer_state(live)),
                     seconds=6) or layer_state(live)
    lane.check(bool(state["layers"]) and state["layers"][0][1] is True,
               "BUG-3366 a second Space shows the layer again", str(state))
    # Delete the last layer: no empty layer container is left behind, one undo step
    live.ptr(action="click", widget="FoamCADStructureListLayers", item=row, wait_ms=800)
    undo0 = undo_count(live)
    live.ptr(action="click", widget="FoamCADStructureDeletelayer", wait_ms=2000)
    state = wait_for(lambda: (lambda s: s if not s["layers"] else None)(layer_state(live)), seconds=8) \
        or layer_state(live)
    lane.check(not state["layers"] and not state["containers"] and undo_count(live) == undo0 + 1,
               "BUG-3366 Delete layer of the last layer leaves no empty LayerContainer (one undo step)",
               "%s undo %s->%s" % (state, undo0, undo_count(live)))


def grid_toggle(live, lane):
    def visible():
        def read():
            import FoamGui
            snapper = getattr(FoamGui, "Snapper", None)
            grid = getattr(snapper, "grid", None)
            return None if grid is None else bool(getattr(grid, "Visible", False))
        return L.on_gui(read)
    live.esc_to_idle()
    structure_tab(live, "Views")
    first = visible()
    live.ptr(action="click", widget="FoamCADStructure", item="Toggle grid", wait_ms=1500)
    one = visible()
    live.ptr(action="click", widget="FoamCADStructure", item="Toggle grid", wait_ms=1500)
    two = visible()
    lane.note("grid tracker Visible: %r -> %r -> %r" % (first, one, two))
    lane.check(one is not None and two is not None and one != two,
               "BUG-3367 Structure > Views > Toggle grid shows and hides the grid (tracker Visible flips)",
               "%r -> %r -> %r" % (first, one, two))
    structure_tab(live, "Layers")


# ---------------------------------------------------------------- BUG-3369


def annotation_styles(live, lane):
    live.esc_to_idle()
    live.open_tool("Draft_AnnotationStyleEditor", wait_ms=2500)
    editor = wait_for(lambda: next((d for d in dialogs(live) if "Annotation" in str(d.get("title"))), None),
                      seconds=10) or {}
    combo = next((f for f in editor.get("fields") or [] if f.get("kind") == "combo"
                  and any("Add new" in str(i) for i in f.get("items") or [])), None)
    lane.check(bool(combo), "BUG-3369 the Annotation Styles Editor reports its style list with 'Add new...'",
               str([(f.get("objectName"), f.get("items")) for f in editor.get("fields") or []
                    if f.get("kind") == "combo"])[:300])
    reached = False
    if combo:
        live.ptr(action="click", widget=combo.get("objectName"), wait_ms=800)
        entry = next(i for i in combo.get("items") if "Add new" in str(i))
        live.ptr(action="click", item=entry, wait_ms=1500)
        reached = bool(wait_for(lambda: next((d for d in dialogs(live)
                                              if d is not None and "Annotation" not in str(d.get("title"))), None),
                                seconds=6))
    lane.check(reached, "BUG-3369 choosing 'Add new...' through the input tools asks for the new style's name",
               str([(d.get("title"), d.get("class")) for d in dialogs(live)])[:300])
    esc_dialogs(live)
    live.esc_to_idle()


def scenario(live, lane):
    folder = tempfile.mkdtemp(prefix="w7x11-")
    sheet, view = fixtures(live, lane)
    for part in (design_tools, surface_tools):
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - one part failing must not hide the others
            lane.check(False, "%s ran to its end" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
    for part, args in ((drawing_tools, (sheet, view)), (underlay, (folder,)), (support_bundle, (folder,)),
                       (layers, ()), (grid_toggle, ()), (annotation_styles, ())):
        try:
            part(live, lane, *args)
        except Exception as exc:  # noqa: BLE001
            lane.check(False, "%s ran to its end" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
        live.esc_to_idle()


L.run(scenario, "w7x11_options", timeout=880)
