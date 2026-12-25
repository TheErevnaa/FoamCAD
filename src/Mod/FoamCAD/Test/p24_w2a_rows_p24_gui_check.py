# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 2 lane 2-A: shared-host rows that the contract sweep does not reach, live.

(rib)    BUG-3057: one Rib Done sends exactly one CAD.RIB execute, with the typed thickness.
(holes)  BUG-3101: Enter in the 3D view right after Fill All Holes opens (its exact preview still running) is taken:
         on untouched values it asks (D5), and the next Enter commits one undo step.
(place)  BUG-2869 / BUG-2993: one Esc closes the Place Component dock (from its field and from the 3D view) with
         0 undo steps and no preview left.
(refocus) BUG-3115: the main window loses and regains the activation while a panel field has the keyboard; the
         field keeps it, and the next digit goes on in the field (no in-canvas value box, no undo step).
(name)   BUG-3148 (round 2): Sized Rectangle (number fields and a Name text field): only the name changed, a click
         on empty canvas commits one undo step with that name, and the tool, opened by one click, closes (OD-1,
         which replaced D9 C03).
(note)   BUG-3149 (round 2): a Sized Rectangle width of 0 is refused beside its field by the preview (FieldError);
         the note is still there after the 350 ms typed-value check, and Enter commits nothing.

BUG-3140 / BUG-3057 (round 2): the shared ``panel_fields.Recorder`` is used as it is; it must not count a preview's
execute-mode clone as a commit (the per-check workaround of round 1 is gone).

All input is ``input_keys`` / ``input_pointer`` (p24_live); the GUI thread is read and builds fixtures only.
Run: python <gui_slot.py> p24-w2-a --runtime a --script Test/p24_w2a_rows_p24_gui_check.py --json ...
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import panel_fields  # noqa: E402

RECORDER = panel_fields.Recorder()  # BUG-3140: no per-check preview workaround


def rib(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="RBox", length=mm(20), width=mm(20), height=mm(20))
    live.ex("CAD.CURVE.CREATE", kind="polyline", name="RibPath",
            points=[[mm(0), mm(10), mm(30)], [mm(10), mm(10), mm(25)], [mm(20), mm(10), mm(30)]])
    live.select("RBox", "RibPath")
    u0, mark = live.undo(), RECORDER.mark()
    live.open_tool("FoamCAD_Rib")
    live.set_field("thickness", "2 mm")
    live.commit("Done", wait_ms=3000)
    time.sleep(1.5)
    live.esc_to_idle()
    sent = [c for c in RECORDER.commits(mark) if c["command_id"] == "CAD.RIB"]
    thick = [str(c["params"].get("thickness")) for c in sent]
    calls = [(c.get("via"), c.get("command_id"), c.get("mode"), c.get("source"),
              str((c.get("params") or {}).get("thickness"))) for c in RECORDER.since(mark)]
    lane.check(len(sent) == 1 and "2" in thick[0] and live.undo() - u0 == 1,
               "BUG-3057: one Rib Done sends one CAD.RIB with the typed thickness, one undo step",
               "sent=%s undo %s -> %s calls=%s canvas=%s" % (thick, u0, live.undo(), calls, L.on_gui(_canvas_trace)))


def _empty_click(live):
    """A click on empty canvas (view pixel 30, 30) through input_pointer; the options host's own decision trace."""
    out, err = live.ptr(action="click", point=[30, 30], wait_ms=800)
    time.sleep(1.5)
    return out, err, L.on_gui(_canvas_trace)


def _sketches(doc):
    return sorted(o.Label for o in doc.Objects if str(o.TypeId).startswith("Sketcher::"))


def name(live, lane):
    live.esc_to_idle()
    live.select()
    before = live.gui(_sketches)
    live.open_tool("FoamCAD_SketchConstrain")
    out, err = live.set_field("name", "P24NameOnly", then="Tab")
    if not lane.check(not err, "BUG-3148: the Sized Rectangle Name field takes the typed name", str(out)[:200]):
        live.esc_to_idle()
        return
    time.sleep(1.0)  # the preview of the unchanged size lands
    u0 = live.undo()
    out, err, trace = _empty_click(live)
    after = live.gui(_sketches)
    open_ = live.active().get("options_tool")
    lane.check(live.undo() - u0 == 1 and "P24NameOnly" in after and not open_,
               "BUG-3148: only the name changed; a click on empty canvas commits it (one undo step, tool closes)",
               "undo %s -> %s sketches %s -> %s open=%s click=%s trace=%s" % (
                   u0, live.undo(), before, after, open_, str(out)[:160], trace))
    live.shot("name-empty-click")
    live.esc_to_idle()


def _note(field):
    import FoamGui
    from PySide6 import QtWidgets
    note = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "FoamCADFieldError_" + field)
    return note.text() if note is not None and note.isVisible() else None


def note(live, lane):
    live.esc_to_idle()
    live.select()
    live.open_tool("FoamCAD_SketchConstrain")
    out, err = live.set_field("width", "0", then=None)
    if not lane.check(not err, "BUG-3149: the Sized Rectangle width takes 0", str(out)[:200]):
        live.esc_to_idle()
        return
    seen = []
    for _ in range(8):  # 2 s: past the preview and the 350 ms typed-value check
        time.sleep(0.25)
        seen.append(L.on_gui(lambda: _note("width")))
    u0 = live.undo()
    live.keys("Return", wait_ms=1000)
    time.sleep(1.0)
    kept = L.on_gui(lambda: _note("width"))
    lane.check(bool(seen[-1]) and bool(kept) and live.undo() == u0,
               "BUG-3149: the preview's refusal stays beside the width after the typed-value check; Enter commits "
               "nothing", "notes over 2 s=%s after Enter=%r undo %s -> %s" % (seen, kept, u0, live.undo()))
    live.shot("note-width-0")
    live.esc_to_idle()


def pointer(live, lane):
    """BUG-3131: a click by widget name says which widget took the press, where in it, and that it was inside."""
    live.esc_to_idle()
    live.select()
    live.open_tool("FoamCAD_SketchConstrain")
    panel = live.panel()
    f = live.field("width", panel) or {}
    if not lane.check(bool(panel.get("objectName")) and bool(f.get("rect")), "BUG-3131: the width field is listed",
                      str(f)[:200]):
        live.esc_to_idle()
        return
    x, y, w, h = f["rect"]
    out, err = live.ptr(action="click", widget=panel["objectName"], point=[x + min(w / 2, 30), y + h / 2],
                        wait_ms=500)
    pressed = (out or {}).get("pressed") if isinstance(out, dict) else None
    focus = L.on_gui(lambda: type(__import__("PySide6.QtWidgets", fromlist=["x"]).QApplication.focusWidget()).__name__)
    lane.check(not err and bool(pressed) and pressed.get("inside") is True and "moved" not in out,
               "BUG-3131: the reply names the widget that took the press (inside it, not moved)",
               "pressed=%s receiver=%s focus=%s" % (pressed, (out or {}).get("receiver"), focus))
    live.esc_to_idle()


def _activation_trace():
    out = []
    for name, module in list(sys.modules.items()):
        if name.endswith("toolmode") and hasattr(module, "ACTIVATION_TRACE"):
            del module.ACTIVATION_TRACE[:-12]
            out.append((name, bool(getattr(module, "_FILTER", [None])[0]),
                        type(getattr(module, "_KEEPER", [None])[0]).__name__, list(module.ACTIVATION_TRACE)))
    from PySide6 import QtWidgets
    reg = getattr(QtWidgets.QApplication.instance(), "_foamcad_event_dispatch", None)
    out.append([(e.name, sorted(e.types)[:3], e.live) for e in getattr(reg, "entries", [])
                if "Activation" in e.name or 99 in e.types])
    return out


def _canvas_trace():
    for name, module in list(sys.modules.items()):
        if name.endswith("options_host") and hasattr(module, "CANVAS_TRACE"):
            return list(module.CANVAS_TRACE[-6:])
    return []


def _target_line(_doc):
    import FoamGui
    from PySide6 import QtWidgets
    label = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "FoamCADOptionsTarget")
    return label.text() if label is not None else ""


def holes(live, lane):
    def open_box(doc):
        import FoamGui
        import Part
        shell = Part.Shell(Part.makeBox(20, 15, 8).Faces[:-1])
        obj = doc.addObject("Part::Feature", "Open2")
        obj.Shape = shell
        doc.recompute()
        FoamGui.SendMsgToActiveView("ViewFit")
        return obj.Name
    live.gui(open_box)
    live.select("Open2")
    for attempt in range(3):
        u0, mark = live.undo(), RECORDER.mark()
        live.open_tool("FoamCAD_PrepFillHoles")
        panel = live.panel()
        if not panel.get("fields"):
            lane.note("Fill All Holes did not open (attempt %d)" % attempt)
            live.esc_to_idle()
            continue
        live.keys("Return", target="view", wait_ms=800)
        asked = live.gui(_target_line)
        lane.check(live.undo() == u0 and "press Enter again" in asked, "BUG-3101: Enter in the view right after Fill "
                   "All Holes opens is taken: it asks before it applies untouched values (D5)",
                   "undo %s -> %s, status %s" % (u0, live.undo(), asked))
        live.keys("Return", target="view", wait_ms=1500)
        end = time.monotonic() + 20
        while live.undo() == u0 and time.monotonic() < end:
            time.sleep(0.3)
        sent = [c["command_id"] for c in RECORDER.commits(mark)]
        lane.check(live.undo() - u0 == 1, "BUG-3101: the next Enter in the view commits one undo step", "undo %s -> %s, sent %s, status %s" % (
                       u0, live.undo(), sent, (live.panel() or {}).get("status")))
        live.esc_to_idle()
        return
    lane.check(False, "BUG-3101: Fill All Holes opens")


def place(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="PartA", length=mm(10), width=mm(10), height=mm(10))
    live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
    live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source="PartA", name="LA")
    for where in ("field", "view"):
        live.esc_to_idle()
        live.select("LA")
        u0 = live.undo()
        live.open_tool("FoamCAD_AssemblyPlace")
        time.sleep(0.8)
        st = live.ui(panel="FoamCADAssemblyPlace")
        opened = bool((st.get("panel") or {}).get("visible", (st.get("panel") or {}).get("fields")))
        if not lane.check(opened, "BUG-2869: Place Component opens its dock (%s case)" % where, str(st)[:200]):
            continue
        if where == "field":
            panel = live.panel("FoamCADAssemblyPlace")
            f = next((x for x in panel.get("fields") or [] if x.get("label") == "Position X"), None)
            at = live.inside(f, live.geometry("FoamCADAssemblyPlace").get("width") or 270) if f else None
            out, _err = live.ptr(action="click", widget="FoamCADAssemblyPlace", point=at, wait_ms=400) if at else (
                {}, True)
            focus = str(((out or {}).get("focus") or {}).get("class") or "")
            if not lane.check(focus.endswith(("SpinBox", "LineEdit", "QLineEdit")),
                              "BUG-2869: the Position X field takes the keyboard", "focus=%s at=%s" % (focus, at)):
                continue
            live.keys("Ctrl+A", wait_ms=100)
            live.typ("5", wait_ms=200)
            time.sleep(1.0)  # the live preview runs
            live.keys("Escape", wait_ms=600)
        else:
            live.keys("Escape", target="view", wait_ms=600)
        time.sleep(0.6)
        visible = live.gui(lambda d: _place_visible())
        lane.check(not visible and live.undo() == u0,
                   "BUG-2869/2993: one Esc (%s) closes the Place dock, 0 undo steps" % where,
                   "visible=%s undo %s -> %s" % (visible, u0, live.undo()))
        live.shot("place-esc-%s" % where)


def refocus(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="FBox", length=mm(20), width=mm(20), height=mm(20))
    live.ex("CAD.CURVE.CREATE", kind="polyline", name="FPath",
            points=[[mm(0), mm(10), mm(30)], [mm(10), mm(10), mm(25)], [mm(20), mm(10), mm(30)]])
    live.select("FBox", "FPath")
    live.open_tool("FoamCAD_Rib")
    out, err = live.set_field("thickness", "2", then=None)
    if not lane.check(not err, "BUG-3115: the Rib thickness field takes the keyboard", str(out)[:200]):
        live.esc_to_idle()
        return
    u0 = live.undo()
    before = live.gui(lambda d: _focus())
    away = live.gui(lambda d: _activate_elsewhere())
    time.sleep(0.8)
    back = live.gui(lambda d: _activate_main())
    time.sleep(0.8)
    after = live.gui(lambda d: _focus(window=True))  # another application may hold the activation by now
    lane.check(away and back and after == before and after[0] != "View3DInventorViewer",
               "BUG-3115: after the window loses and regains the activation the field keeps the keyboard",
               "away=%s back=%s before=%s after=%s trace=%s" % (away, back, before, after, L.on_gui(_activation_trace)))
    live.typ("5", wait_ms=400)
    time.sleep(0.5)
    shown = (live.field("thickness") or {}).get("value")
    lane.check("25" in str(shown) and live.undo() == u0,
               "BUG-3115: the next digit goes on in the field, no undo step",
               "field=%r undo %s -> %s" % (shown, u0, live.undo()))
    live.esc_to_idle()


def _focus(window=False):
    """The focus widget; *window*: the main window's focus child, which is the focus again once the window is
    active (the application can lose the activation to another program on the shared desktop)."""
    import FoamGui
    from PySide6 import QtWidgets
    w = FoamGui.getMainWindow().focusWidget() if window else QtWidgets.QApplication.focusWidget()
    return (type(w).__name__, w.objectName()) if w is not None else (None, "")


_AWAY = []


def _activate_elsewhere():
    """A second top-level window takes the activation (as another application in front would)."""
    from PySide6 import QtCore, QtWidgets
    w = QtWidgets.QWidget(None, QtCore.Qt.Tool)
    w.setObjectName("P24W2AActivationThief")
    w.resize(160, 60)
    w.show()
    w.activateWindow()
    w.raise_()
    _AWAY.append(w)
    QtWidgets.QApplication.processEvents()
    return QtWidgets.QApplication.activeWindow() is w


def _activate_main():
    import FoamGui
    from PySide6 import QtWidgets
    for w in _AWAY:
        w.close()
        w.deleteLater()
    del _AWAY[:]
    main = FoamGui.getMainWindow()
    main.activateWindow()
    QtWidgets.QApplication.processEvents()
    return QtWidgets.QApplication.activeWindow() is main


def _place_visible():
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADAssemblyPlace")
    return bool(dock is not None and dock.isVisible())


def scenario(live, lane):
    L.on_gui(RECORDER.install)
    part = os.environ.get("P24_W2A_ROWS", "rib,holes,place,refocus,name,note,pointer").split(",")
    try:
        for label, case in (("rib", rib), ("holes", holes), ("place", place), ("refocus", refocus), ("name", name),
                            ("note", note), ("pointer", pointer)):
            if label not in part:
                continue
            try:
                case(live, lane)
            except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
                lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
                live.esc_to_idle()
    finally:
        L.on_gui(RECORDER.uninstall)
    if getattr(live, "retries", None):
        lane.note("input retries: %s" % live.retries)


L.run(scenario, "p24_w2a_rows_p24_gui_check", timeout=820)
