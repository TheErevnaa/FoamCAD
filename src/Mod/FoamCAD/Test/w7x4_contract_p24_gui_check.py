# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X4 live check: the D9 contract on the rows of lane X4 (input over MCP only).

BUG-3325/3411 a canvas commit of Combine / Draft (opened by one click: one use, OD-1); BUG-3336 Hole opens on Diameter, visible;
BUG-3372 Enter on armed Iso Curve commits (the second one, D5); BUG-3398 a refused Done names the field and the reason;
BUG-3396 a BIM one-point tool commits on its view click; BUG-3380 Place Component: Done right after typing and an
empty canvas click commit; BUG-3381 / 3384 the drag and pattern cards commit on an empty canvas click and
close (OD-1); BUG-3391 a click on empty sheet commits Rename Sheet; BUG-3390 / 3400 a cleared name is refused.

Run: Distribution/gui_evidence.py --script Test/w7x4_contract_p24_gui_check.py (P24_CHECK_EVIDENCE for a folder).
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def _ids(reply):
    out = []

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "created" and isinstance(value, list):
                    out.extend(e.get("identifier") if isinstance(e, dict) else e for e in value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(reply)
    return out


def _status():
    def read():
        from Gui.options_host import _find
        dock = _find()
        status = getattr(dock, "_foamcad_status", None) if dock is not None else None
        return status.text() if status is not None else ""
    return L.on_gui(read)


def _place_status():
    import FoamGui
    from PySide6 import QtWidgets
    return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADAssemblyPlace")._foamcad_status.text()


def _window_focus():
    """The options field that holds the focus while another application is active (several GUI sessions share
    the desktop, and Windows refuses activateWindow then): the dock's focus child, the box setFocus chose."""
    import FoamGui
    from Gui.options_host import _find
    dock, window = _find(), FoamGui.getMainWindow()
    if window.isActiveWindow():
        return []
    focus = dock.focusWidget() if dock is not None else None
    if dock is None or focus is None:
        return []
    for key, value in (getattr(dock, "_foamcad_fields", None) or {}).items():
        widget = value[0] if isinstance(value, (tuple, list)) and value else value
        if widget is focus or (hasattr(widget, "isAncestorOf") and widget.isAncestorOf(focus)):
            return [key]
    return []


def _focus_holder():
    """Who holds the focus, for the failure detail."""
    import FoamGui
    from PySide6 import QtWidgets
    window = FoamGui.getMainWindow()
    app, own = QtWidgets.QApplication.focusWidget(), window.focusWidget()
    name = lambda w: None if w is None else "%s/%s" % (type(w).__name__, w.objectName())  # noqa: E731
    from Gui.options_host import _find
    dock = _find()
    return "app %s, window %s, dock %s, active %s" % (
        name(app), name(own), name(dock.focusWidget() if dock is not None else None), window.isActiveWindow())


def _card_open(name):
    def read():
        from Gui import assembly_card_host
        card = assembly_card_host.open_card()
        return card is not None and card.objectName() == name
    return L.on_gui(read)


def scenario(live, lane):
    mm = live.mm

    def reset():
        live.esc_to_idle()

        def drop(doc):
            import FoamGui
            FoamGui.Selection.clearSelection()
            for obj in list(doc.Objects):
                try:
                    doc.removeObject(obj.Name)
                except Exception:  # noqa: BLE001 - removed with its owner
                    pass
            doc.recompute()
        live.gui(drop)

    def box(name="XBox"):
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(40), width=mm(20), height=mm(10))
        live.c.tool("view_set", camera="iso", fit="all")
        return name

    def top_centre(name):
        return live.gui(lambda d: next(list(f.CenterOfMass) for f in d.getObject(name).Shape.Faces
                                       if f.normalAt(0, 0).z > .9))

    def empty_point():
        view = live.ui().get("view") or {}
        w, h = view.get("width", 800), view.get("height", 450)
        for point in ([40, h - 40], [w - 60, h - 40], [40, 60], [w // 2, h - 30]):
            probe = live.c.tool("input_probe", point=point)[0]
            if not ((probe or {}).get("view") or {}).get("hit"):
                return point
        return [40, h - 40]

    def canvas_click():
        live.ptr(action="click", point=empty_point(), wait_ms=2500)
        time.sleep(1.5)

    def settled(u0, seconds=12.0):
        """The undo count once a commit has landed (a background commit can lag on a loaded machine)."""
        end = time.time() + seconds
        while live.undo() == u0 and time.time() < end:
            time.sleep(0.5)
        time.sleep(0.5)
        return live.undo()

    def card_type(name, text):
        live.ptr(action="click", widget=name, wait_ms=400)
        live.keys("Ctrl+A", wait_ms=100)
        live.typ(text, wait_ms=400)

    def case(label, fn):
        try:
            reset()
            fn()
        except Exception as exc:  # noqa: BLE001 - a crash is a failed check, not a pass
            import traceback
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (exc, traceback.format_exc()[-600:]))
        live.shot(label)

    # ---- BUG-3325/3411: Combine and Draft after a canvas commit (Pull is the reference)
    def combine():
        box()
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="XTool", length=mm(10), width=mm(10), height=mm(30),
                position=[mm(15), mm(5), mm(-5)])
        live.select("XBox", "XTool")  # fixture set-up: a tree click right after the first document can miss
        live.open_tool("FoamCAD_DirectCombineMerge", wait_ms=2500)
        time.sleep(1.0)
        field, names = None, []
        for _ in range(10):  # the panel can still be filling right after the open
            names = [f.get("field") for f in live.panel().get("fields") or [] if f.get("field")]
            if "merge_gap" in names:
                field = "merge_gap"  # the value box the baseline run found
                break
            time.sleep(0.5)
        u0 = live.undo()
        if field:
            live.set_field(field, "0.02", then=None)
        canvas_click()
        u1 = settled(u0)
        active = live.active()
        lane.check(u1 - u0 == 1, "Combine: a canvas click commits one undo step (BUG-3411)",
                   "field %s, undo %s -> %s, panel %s" % (field, u0, u1, names[:8]))
        lane.check(not active.get("options_tool") and not active.get("armed"),
                   "Combine: opened by a single click, the tool ends with its commit (OD-1)", str(active))

    def draft():
        name = box()
        live.ptr(action="click", point=top_centre(name), wait_ms=800)
        live.open_tool("FoamCAD_Draft", wait_ms=2500)
        time.sleep(1.0)
        u0 = live.undo()
        live.set_field("angle", "12", then=None)
        canvas_click()
        u1 = settled(u0)
        active = live.active()
        lane.check(u1 - u0 == 1, "Draft: a canvas click commits one undo step", "undo %s -> %s" % (u0, u1))
        lane.check(not active.get("options_tool") and not active.get("armed"),
                   "Draft: opened by a single click, the tool ends with its commit (OD-1)", str(active))

    # ---- BUG-3336: Hole opens on Diameter, visible
    def hole():
        name = box()
        live.select("%s.%s" % (name, live.gui(lambda d: "Face%d" % next(
            i for i, f in enumerate(d.getObject(name).Shape.Faces, 1) if f.normalAt(0, 0).z > .9))))
        live.open_tool("FoamCAD_Hole", wait_ms=2500)
        time.sleep(1.0)
        focused = []
        for _ in range(16):  # the first focus is set once the panel has filled; slower on a loaded machine
            panel = live.panel()
            focused = [f.get("field") for f in panel.get("fields") or [] if f.get("focused")]
            if focused:
                break
            focused = L.on_gui(_window_focus)  # another application in front: Qt has no app focus widget then
            if focused:
                break
            time.sleep(0.5)
        diameter = live.field("diameter", panel) or {}
        geo = live.geometry(panel.get("objectName") or L.DOCK_NAME)
        top, bottom = live.band(panel, geo.get("height") or 10 ** 6)
        rect = diameter.get("rect") or [0, -1, 0, 0]
        lane.check(focused == ["diameter"], "Hole: Diameter has the focus when the tool opens (BUG-3336)",
                   "%s; %s" % (focused, L.on_gui(_focus_holder)))
        lane.check(top <= rect[1] and rect[1] + rect[3] <= bottom,
                   "Hole: Diameter is inside the visible field area (BUG-3336)", "rect %s band %s" % (
                       rect, (top, bottom)))

    # ---- BUG-3372: Enter on an armed Iso Curve commits
    def iso_curve():
        name = box()
        live.open_tool("FoamCAD_CurveIso", wait_ms=2000)
        u0 = live.undo()
        live.ptr(action="click", point=top_centre(name), wait_ms=1200)
        live.keys("Return", wait_ms=1500)  # D5 (owner 2026-11-24): nothing typed yet, so the first Enter asks
        lane.check(live.undo() == u0 and live.active().get("options_tool") == "CurveIso",
                   "Iso Curve: the first Enter on untouched values asks and commits nothing (D5)", _status()[:160])
        live.keys("Return", wait_ms=2500)
        u1 = settled(u0)
        lane.check(u1 - u0 == 1, "Iso Curve: the second Enter after the pick commits one undo step (BUG-3372)",
                   "undo %s -> %s, active %s" % (u0, u1, live.active()))

    # ---- BUG-3398: a refused Done names the field and the reason
    def refusal():
        name = box()
        live.select("%s.%s" % (name, live.gui(lambda d: "Face%d" % next(
            i for i, f in enumerate(d.getObject(name).Shape.Faces, 1) if f.normalAt(0, 0).z > .9))))
        live.open_tool("FoamCAD_Hole", wait_ms=2500)
        time.sleep(1.0)
        u0 = live.undo()
        live.set_field("diameter", "-99999999999", then="Tab", verify=False)
        time.sleep(0.6)
        live.commit("Done", wait_ms=2000)
        time.sleep(1.0)
        text = _status()
        lane.check(live.undo() == u0, "Hole: an out-of-range Diameter commits nothing", "undo %s -> %s" % (
            u0, live.undo()))
        lane.check("Diameter" in text and "Correct the value marked" not in text,
                   "Hole: the refusal names the field and its reason (BUG-3398)", text[:200])

    # ---- BUG-3396: a BIM one-point tool commits on its view click and stays open
    def bim_column():
        live.open_tool("FoamCAD_BimColumn", wait_ms=2500)
        time.sleep(1.0)
        u0 = live.undo()
        live.set_field("height", "2650", then=None)
        canvas_click()
        u1 = settled(u0)
        active = live.active()
        lane.check(u1 - u0 == 1, "Column: a click in the view places and commits one undo step (BUG-3396)",
                   "undo %s -> %s, status %s" % (u0, u1, _status()[:120]))
        lane.check(not active.get("options_tool"), "Column: opened by a single click, it closes (OD-1)", str(active))

    # ---- assembly fixture (BUG-3380/3381/3384)
    def assembly():
        made = {}
        for key, op, params in (
                ("A", "CAD.PRIMITIVE.CREATE", dict(kind="box", name="PartA", length=mm(10), width=mm(10),
                                                   height=mm(10))),
                ("B", "CAD.PRIMITIVE.CREATE", dict(kind="box", name="PartB", length=mm(10), width=mm(10),
                                                   height=mm(10))),
                ("asm", "CAD.ASSEMBLY.CREATE", dict(name="XAsm"))):
            ok, reply = live.ex(op, **params)
            made[key] = _ids(reply)[0]
        for key, source in (("LA", "A"), ("LB", "B")):
            ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly=made["asm"], source=made[source], name=key)
            made[key] = _ids(reply)[0]
        live.ex("CAD.ASSEMBLY.PLACE", target=made["LB"], position=[mm(37), mm(12), mm(4)])
        live.c.tool("view_set", camera="iso", fit="all")
        return made

    def place():
        made = assembly()
        live.select(made["LB"])
        live.open_tool("FoamCAD_AssemblyPlace", wait_ms=2500)
        time.sleep(1.0)
        dock = live.active().get("tool_dock") or "FoamCADAssemblyPlace"
        panel = live.panel(dock)
        field = next((f for f in panel.get("fields") or [] if f.get("field") == "position_x"), None)
        u0 = live.undo()
        x, y, w, h = field["rect"]
        live.ptr(action="click", widget=dock, point=[x + w // 2, y + h // 2], wait_ms=500)
        live.keys("Ctrl+A", wait_ms=100)
        live.typ("5", wait_ms=300)
        live.keys("Tab", wait_ms=300)
        live.ptr(action="click", widget=dock, item="Done", wait_ms=3000)  # at once: the preview is still pending
        u2 = settled(u0)
        lane.check(u2 - u0 == 1, "Place: Done right after typing commits one undo step (BUG-3380)",
                   "undo %s -> %s" % (u0, u2))
        live.select(made["LB"])
        time.sleep(1.0)
        u1 = live.undo()
        live.ptr(action="click", widget=dock, point=[x + w // 2, y + h // 2], wait_ms=500)
        live.keys("Ctrl+A", wait_ms=100)
        live.typ("9", wait_ms=300)
        canvas_click()
        u2 = settled(u1)
        lane.check(u2 - u1 == 1, "Place: an empty canvas click commits one undo step (BUG-3380)",
                   "undo %s -> %s" % (u1, u2))
        lane.check(live.active().get("tool_dock") == dock, "Place: the dock stays open", str(live.active()))
        # BUG-5035: something without a position picked in the tree is named, not an error behind the panel
        other = live.gui(lambda d: next(((o.Name, o.Label) for o in d.Objects if not hasattr(o, "Placement")), None))
        live.select(other[0])
        time.sleep(1.0)
        status = live.gui(lambda _d: _place_status())
        lane.check(status == "%s has no position; select a component" % other[1],
                   "Place: a picked object without a position is named (BUG-5035)", "%s: %r" % (other, status))

    def drag_card():
        made = assembly()
        live.select(made["LB"])
        live.open_tool("FoamCAD_AssemblyDrag", wait_ms=2500)
        time.sleep(1.0)
        u0 = live.undo()
        card_type("FoamCADDragDX", "7")
        time.sleep(1.0)
        canvas_click()
        u1 = settled(u0)
        lane.check(u1 - u0 == 1, "Drag card: an empty canvas click commits one undo step (BUG-3381)",
                   "undo %s -> %s" % (u0, u1))
        lane.check(not _card_open("FoamCADAssemblyDragCard"), "Drag card: opened by a single click, it closes (OD-1)")

    def pattern_card():
        made = assembly()
        live.select(made["LB"])
        live.open_tool("FoamCAD_AssemblyPattern", wait_ms=2500)
        time.sleep(1.0)
        u0 = live.undo()
        card_type("FoamCADPatternSpacing", "25")
        time.sleep(1.0)
        canvas_click()
        u1 = settled(u0)
        lane.check(u1 - u0 == 1, "Pattern card: an empty canvas click commits one undo step",
                   "undo %s -> %s" % (u0, u1))
        lane.check(not _card_open("FoamCADAssemblyPatternCard"),
                   "Pattern card: opened by a single click, it closes (OD-1)")

    # ---- BUG-3391 / 3390: Rename Sheet on the open sheet
    def rename_sheet():
        ok, reply = live.ex("DRAWING.NEW_SHEET", name="XSheet", template="A3_Landscape_titleblock")
        sheet = live.gui(lambda d: next(o.Name for o in d.Objects if o.TypeId == "TechDraw::DrawPage"))
        live.gui(lambda d: __import__("FoamGui").getDocument(d.Name).getObject(sheet).doubleClicked())

        def page_point():
            from PySide6 import QtCore
            from Gui import drawing_sheet_pick as P
            pages = P.page_views()
            if not pages:
                return None
            page = pages[0]
            page.viewport().setObjectName("W7X4Page")
            at = page.mapFromScene(QtCore.QPointF(40 * 10.0, -40 * 10.0))
            if not page.viewport().rect().adjusted(30, 30, -30, -30).contains(at):
                page.centerOn(QtCore.QPointF(400.0, -400.0))
                at = page.mapFromScene(QtCore.QPointF(400.0, -400.0))
            return [at.x(), at.y()]
        point = None
        for _ in range(40):
            point = L.on_gui(page_point)
            if point:
                break
            time.sleep(0.25)
        live.open_tool("FoamCAD_DrawingRename", wait_ms=2500)
        time.sleep(1.0)
        u0 = live.undo()
        live.set_field("label", "W7X4Renamed", then=None)
        live.ptr(action="click", widget="W7X4Page", point=point, wait_ms=2500)
        u2 = settled(u0)
        lane.check(u2 - u0 == 1, "Rename Sheet: a click on empty sheet commits one undo step (BUG-3391)",
                   "undo %s -> %s, page point %s, status %s" % (u0, u2, point, _status()[:120]))
        if not live.active().get("options_tool"):
            live.open_tool("FoamCAD_DrawingRename", wait_ms=2500)
            time.sleep(1.0)
        u1 = live.undo()
        name, f = live.scroll_to("label")
        live.ptr(action="click", widget=name, point=live.inside(f, live.geometry(name).get("width") or 270),
                 wait_ms=300)
        live.keys("Ctrl+A", wait_ms=100)
        live.keys("BackSpace", wait_ms=300)
        shown = (live.field("label") or {}).get("value")
        live.commit("Done", wait_ms=2000)
        time.sleep(1.0)
        lane.check(shown == "" and live.undo() == u1, "Rename Sheet: an empty label commits nothing (BUG-3390)",
                   "shown %r, undo %s -> %s" % (shown, u1, live.undo()))
        lane.check(bool(_status().strip()), "Rename Sheet: the refusal is explained", _status()[:200])

    # ---- BUG-3400: Config Add with the name cleared
    def config_add():
        live.ex("PARAM.REGISTER", name="Width", dimension="length", value=mm(100))
        live.open_tool("FoamCAD_ParamConfigAdd", wait_ms=2500)
        time.sleep(1.0)
        form = "FoamCADParamForm"
        panel = live.panel(form)
        field = next((f for f in panel.get("fields") or [] if f.get("field") == "name"), None)
        u0 = live.undo()
        x, y, w, h = field["rect"]
        live.ptr(action="click", widget=form, point=[x + min(30, w // 2), y + h // 2], wait_ms=300)
        live.keys("Ctrl+A", wait_ms=100)
        live.keys("BackSpace", wait_ms=300)
        shown = next((f.get("value") for f in live.panel(form).get("fields") or [] if f.get("field") == "name"),
                     None)
        live.keys("Return", wait_ms=2000)  # Enter commits the form (its Add button is below the fold)
        time.sleep(1.0)

        def error():
            import FoamGui
            from PySide6 import QtWidgets
            dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADParameters")
            label = getattr(dock, "_foamcad_inline_error", None)
            return label.text() if label is not None else ""
        text = L.on_gui(error)
        lane.check(shown == "" and live.undo() == u0, "Config Add: a cleared name commits nothing (BUG-3400)",
                   "shown %r, undo %s -> %s" % (shown, u0, live.undo()))
        lane.check("name" in text.lower(), "Config Add: the refusal asks for a name", text[:200])

    for label, fn in (("combine", combine), ("draft", draft), ("hole", hole), ("iso_curve", iso_curve),
                      ("refusal", refusal), ("bim_column", bim_column), ("place", place), ("drag_card", drag_card),
                      ("pattern_card", pattern_card), ("rename_sheet", rename_sheet), ("config_add", config_add)):
        case(label, fn)
    live.esc_to_idle()


L.run(scenario, "w7x4_contract", timeout=840)
