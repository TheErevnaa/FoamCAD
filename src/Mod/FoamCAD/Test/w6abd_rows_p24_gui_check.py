# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 6 lane 6-ABD: the live half of the wave 6 message, ribbon-gating and undo rows.

BUG-2761 (Driven Pattern / Pad / full-round wording), BUG-2832 (Suppress / Roll Back Before report noise), BUG-2835
(Pocket on a lone sketch), BUG-2838 (Offset Face on an edge), BUG-2845 (Export DXF gate), BUG-2846 (Sketcher reason
in edit), BUG-2847 (Snap Lock reason), BUG-2848 (New Sketch on a curved face), BUG-2850 (Simplify on a NURBS box),
BUG-2853 (Split Region warning), BUG-2854 (Remap with nothing to remap), BUG-2864 (assembly / drawing gate),
BUG-2872 (Export PDF undo), BUG-2875 (Defeature count follows the selection).

The GUI is driven through the MCP input tools; fixtures are built with ``feature`` / ``session_execute``; ``gui``
only reads state (availability, label texts, the Report view). The pure halves are ``test_p24_w6abd_rows.py``.
Run: python <gui_slot.py> <token> --runtime h --script Test/w6abd_rows_p24_gui_check.py
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

NAME = "w6abd_rows_p24_gui_check"


def availability(name):
    def read(_doc):
        from Gui import ribbon
        return ribbon.action_availability(name)
    return read


def texts(_doc):
    """Every visible label text of the window and its pop-ups, the status bar message and the Report view tail."""
    import FoamGui
    from PySide6 import QtWidgets
    window = FoamGui.getMainWindow()
    out = [window.statusBar().currentMessage()]
    for top in [window] + [w for w in _qt_live.top_level_widgets() if w is not window and w.isVisible()]:
        out += [w.text() for w in top.findChildren(QtWidgets.QLabel) if w.isVisible() and w.text()]
    return "\n".join(out) + "\n" + report(_doc)[-3000:]


def report(_doc):
    import FoamGui
    from PySide6 import QtWidgets
    window = FoamGui.getMainWindow()
    for dock in window.findChildren(QtWidgets.QDockWidget):
        if "report" in dock.objectName().lower():
            edit = dock.findChild(QtWidgets.QTextEdit) or dock.findChild(QtWidgets.QPlainTextEdit)
            if edit is not None:
                return edit.toPlainText()
    return ""


def wait_text(live, want, seconds=8.0):
    end = time.monotonic() + seconds
    while True:
        seen = live.gui(texts)
        if any(w in seen for w in want) or time.monotonic() > end:
            return seen
        time.sleep(0.4)


def volume(name):
    def read(doc):
        obj = doc.getObject(name)
        return round(obj.Shape.Volume, 3) if obj is not None and not obj.Shape.isNull() else None
    return read


def find_key(value, key):
    """The first *key* value anywhere in a nested reply."""
    if isinstance(value, dict):
        if value.get(key):
            return value[key]
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        for item in value:
            found = find_key(item, key)
            if found:
                return found
    return None


def fixtures(live, lane):
    live.feature("Box", lambda P, V: P.makeBox(20, 20, 10))
    live.feature("Cyl", lambda P, V: P.makeCylinder(5, 10, V(60, 0, 0)))
    live.feature("PBox", lambda P, V: P.makeBox(20, 20, 10, V(120, 0, 0)))
    live.feature("SBox", lambda P, V: P.makeBox(10, 10, 10, V(180, 0, 0)))
    live.feature("NBox", lambda P, V: P.makeBox(10, 10, 10, V(240, 0, 0)).toNurbs())
    ok, reply = live.ex("CAD.SKETCH.CREATE", name="SkP", support="PBox", support_face=6)
    lane.note("fixture sketch SkP: %s" % (ok if ok else str(reply)[:200]))
    # the face's sketch frame has the world origin's projection as its origin: the circle sits over PBox's middle
    ok, reply = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="SkP", geometry="circle",
                        center=[live.mm(130), live.mm(10)], radius=live.mm(4))
    lane.note("fixture circle: %s" % (ok if ok else str(reply)[:200]))

    def boxes(doc):
        return {n: str(doc.getObject(n).Shape.BoundBox) for n in ("PBox", "SkP")}
    lane.note("fixture bounds: %s" % live.gui(boxes))
    # the same pocket over MCP on a copy, so a GUI-only fault shows apart from a facade one
    live.feature("QBox", lambda P, V: P.makeBox(20, 20, 10, V(120, 60, 0)))
    live.ex("CAD.SKETCH.CREATE", name="SkQ", support="QBox", support_face=6)
    live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="SkQ", geometry="circle", center=[live.mm(130), live.mm(70)],
            radius=live.mm(4))
    ok, reply = live.ex("CAD.POCKET", base="QBox", profile="SkQ", depth=live.mm(5))
    lane.note("MCP pocket on the copy: ok=%s %s bounds %s" % (ok, str(reply)[:300], live.gui(
        lambda doc: str(doc.getObject("SkQ").Shape.BoundBox))))


def gating(live, lane):
    """BUG-2864 / BUG-2845: no assembly, no sheet, no sketch selected."""
    live.select()
    time.sleep(0.8)
    for name, word in (("FoamCAD_AssemblyMate", "create an assembly first"),
                       ("FoamCAD_AssemblyGround", "create an assembly first"),
                       ("FoamCAD_AssemblyBom", "create an assembly first"),
                       ("FoamCAD_DrawingExportPdf", "add a drawing sheet first"),
                       ("FoamCAD_DrawingBaseView", "add a drawing sheet first"),
                       ("FoamCAD_ExportDxf", "select a sketch")):
        enabled, reason = live.gui(availability(name))
        lane.check(not enabled and word in str(reason), "BUG-2864/2845: %s is off and says why" % name,
                   "enabled=%s reason=%r" % (enabled, reason))
    for name in ("FoamCAD_AssemblyCreate", "FoamCAD_DrawingNewSheet", "FoamCAD_DrawingMake"):
        enabled, reason = live.gui(availability(name))
        lane.check(enabled, "BUG-2864: %s stays on without an assembly or sheet" % name, reason)

    def enabled_count(_doc):
        import FoamGui
        from Gui import commands_assembly, commands_assembly_config, commands_assembly_mates, commands_drawing
        from Gui import commands_assembly_occurrence, commands_assembly_review, commands_assembly_scale
        on = []
        for module in (commands_assembly, commands_assembly_config, commands_assembly_mates, commands_drawing,
                       commands_assembly_occurrence, commands_assembly_review, commands_assembly_scale):
            for name, cls in module.COMMANDS.items():
                if not getattr(cls, "needs_assembly", True) or name in commands_drawing._SHEET_FREE:
                    continue
                if not hasattr(cls, "unavailable_reason"):
                    continue
                command = FoamGui.Command.get(name)
                if command is not None and command.isActive():
                    on.append(name)
        return on
    on = live.gui(enabled_count)
    lane.check(not on, "BUG-2864: no assembly or drawing command that needs one is active", on)
    live.select("SkP")
    time.sleep(0.8)
    enabled, reason = live.gui(availability("FoamCAD_ExportDxf"))
    lane.check(enabled, "BUG-2845: Export DXF is on with a sketch selected", reason)
    live.select()


def wording(live, lane):
    """BUG-2761: the form says what to do, not the agent parameter names."""
    for label, action, sel, bad in (("Driven Pattern", "FoamCAD_PatternDriven", ["Box"], ("given: [",)),
                                    ("Pad on a solid face", "FoamCAD_Pad", ["Box.Face6"],
                                     ("support=", "profile=", "CAD.SKETCH.CREATE with")),
                                    ("Fillet on a face", "FoamCAD_Fillet", ["Box.Face6"], ("sides=[",))):
        live.esc_to_idle()
        live.select(*sel)
        live.open_tool(action)
        time.sleep(4.0)
        seen = live.gui(texts)
        live.shot("2761-%s" % action)
        hits = [b for b in bad if b in seen]
        lane.check(not hits, "BUG-2761: %s shows no agent wording" % label,
                   "hits=%s tail=%r" % (hits, seen[-600:]))
        live.esc_to_idle()


def pocket(live, lane):
    """BUG-2835: Pocket with only a sketch selected opens and cuts the solid the sketch is on."""
    live.esc_to_idle()
    before = live.gui(volume("PBox"))
    live.select("SkP")
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_Pocket")
    time.sleep(2.0)
    panel = live.panel()
    seen = live.gui(texts)
    lane.check(panel.get("tool_id") or panel.get("fields"), "BUG-2835: Pocket opens its panel on a lone sketch",
               "panel=%s tail=%r" % (panel.get("objectName"), seen[-300:]))
    lane.check("the solid, then the sketch profile" not in seen, "BUG-2835: no 'select the solid, then the sketch'")
    if panel.get("fields"):
        lane.note("pocket fields: %s" % [(f.get("field"), f.get("value")) for f in panel.get("fields") or []][:20])
        out = live.done(undo0)
        lane.note("pocket after Done: %r / names %s" % (live.gui(texts)[-700:],
                                                         live.ui().get("document", {}).get("undo_names")))
        lane.check(out["undo"] == undo0 + 1, "BUG-2835: Done commits one undo step", out)
        lane.check(out["undo_esc"] == out["undo"], "BUG-2835: Esc after Done adds no step", out)

        def cut(doc):
            return sorted((o.Name, round(o.Shape.Volume, 1)) for o in doc.Objects
                          if o.TypeId.startswith(("Part::", "PartDesign::")) and "Pocket" in o.Name)
        lane.note("PBox volume before %s; pocket objects %s" % (before, live.gui(cut)))
        lane.check(any(v < before for _n, v in live.gui(cut)), "BUG-2835: the pocket cut the sketch's solid",
                   live.gui(cut))
    live.esc_to_idle()


def face_tool_edge(live, lane):
    """BUG-2838: Offset Face on an edge says to pick faces, not the whole object."""
    live.esc_to_idle()
    live.select("Box.Edge1")
    live.open_tool("FoamCAD_OffsetFace")
    seen = wait_text(live, ("pick faces, not edges or vertices", "not the whole object"))
    lane.check("pick faces, not edges or vertices" in seen and "not the whole object" not in seen,
               "BUG-2838: an edge pick is named as an edge", seen[-400:])
    live.esc_to_idle()


def sketch_edit_reason(live, lane):
    """BUG-2846: in sketch edit with nothing selected, a Sketcher modify tool asks for geometry."""
    live.esc_to_idle()
    live.select("SkP")
    live.open_tool("Sketcher_EditSketch")
    end = time.monotonic() + 10
    edited = None
    while time.monotonic() < end:
        edited = live.gui(lambda _d: getattr(getattr(__import__("FoamGui").activeDocument().getInEdit(),
                                                     "Object", None), "Name", None))
        if edited:
            break
        time.sleep(0.4)
    lane.check(edited == "SkP", "BUG-2846: SkP is in edit (set-up)", edited)
    live.select()
    time.sleep(0.8)
    enabled, reason = live.gui(availability("Sketcher_Offset"))
    lane.check(not enabled and "select the sketch geometry" in str(reason) and "enter sketch edit" not in str(reason),
               "BUG-2846: Offset in edit says to select geometry", "enabled=%s reason=%r" % (enabled, reason))
    live.open_tool("Sketcher_LeaveSketch")
    time.sleep(1.5)
    live.esc_to_idle()


def snap_lock(live, lane):
    """BUG-2847: a snap toggle off because Snap Lock is off says so."""
    live.esc_to_idle()

    def snaps(_doc):
        snapper = getattr(__import__("FoamGui"), "Snapper", None)
        return None if snapper is None else list(snapper.active_snaps)
    live.tab("Drafting")
    time.sleep(1.0)
    first = live.gui(snaps)
    if first is None:
        lane.check(False, "BUG-2847: the Drafting snapper exists (set-up)", "no Snapper")
        return
    if "Lock" in first:
        live.open_tool("Draft_Snap_Lock")
        time.sleep(1.0)
    now = live.gui(snaps)
    lane.check(now is not None and "Lock" not in now, "BUG-2847: Snap Lock is off (set-up)", now)
    enabled, reason = live.gui(availability("Draft_Snap_Endpoint"))
    lane.check(not enabled and "Snap Lock is off" in str(reason), "BUG-2847: Endpoint says Snap Lock is off",
               "enabled=%s reason=%r" % (enabled, reason))
    if "Lock" in first:
        live.open_tool("Draft_Snap_Lock")  # put it back
        time.sleep(1.0)
    lane.note("snaps restored: %s" % live.gui(snaps))
    live.tab("Design")


def curved_sketch_face(live, lane):
    """BUG-2848: New Sketch on a curved face names it and why."""
    live.esc_to_idle()
    live.select("Cyl.Face1")
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_CreateSketch")
    seen = wait_text(live, ("is curved",))
    live.shot("2848-curved")
    lane.check("Cyl.Face1 is curved: a sketch needs a flat face or a plane" in seen,
               "BUG-2848: the form names the curved face and the reason", seen[-400:])
    live.esc_to_idle()
    lane.check((live.undo() or 0) == undo0, "BUG-2848: nothing was created", live.undo())


def simplify_nurbs(live, lane):
    """BUG-2850: Simplify on a NURBS box says it does not convert spline faces."""
    ok, reply = live.ex("PREP.SIMPLIFY", target="NBox")
    text = str(reply)
    lane.check(not ok and "spline (NURBS)" in text, "BUG-2850: the refusal says spline faces are not converted",
               text[:400])


def regions(live, lane):
    """BUG-2853 (split warns of no shared face) and BUG-2854 (a remap with nothing to remap is no undo step)."""
    ok, reply = live.ex("SEM.SURFACE.CREATE", name="Caps", role="wall", members=["Box.Face%d" % i for i in (1, 2, 3, 4)])
    sem = find_key(reply, "sem_id") if ok else None
    lane.check(ok and sem, "regions fixture Caps (set-up)", str(reply)[:200])
    ok, reply = live.ex("SEM.SURFACE.SPLIT", region=sem, members=["Box.Face3"], name="Lid")
    warns = [w for w in (reply or {}).get("warnings") or [] if "already name" in str(w)]
    lane.check(ok and not warns, "BUG-2853: Split Region commits without the shared-face warning",
               "ok=%s warnings=%s" % (ok, (reply or {}).get("warnings")))
    seen = live.gui(texts)
    lane.check("claims face(s) that" not in seen, "BUG-2853: nothing in the window or Report view claims a shared face")

    live.esc_to_idle()
    undo0 = live.undo() or 0
    rev0 = live.revision()
    live.open_tool("FoamCAD_RemapNames")
    time.sleep(1.5)
    panel = live.panel()
    lane.check(panel.get("fields"), "BUG-2854: Remap Names opens its form", panel.get("objectName"))
    live.commit("Done", wait_ms=3000)
    time.sleep(4.0)
    seen = live.gui(texts)
    live.shot("2854-remap")
    lane.check((live.undo() or 0) == undo0, "BUG-2854: a remap with nothing to remap adds no undo step",
               "undo %s -> %s, names %s" % (undo0, live.undo(), live.ui().get("document", {}).get("undo_names")))
    lane.check(live.revision() == rev0, "BUG-2854: and no revision", "%s -> %s" % (rev0, live.revision()))
    lane.note("remap text tail: %r" % seen[-300:])
    live.esc_to_idle()


def export_pdf(live, lane):
    """BUG-2872: Export PDF from the GUI adds no undo step."""
    live.esc_to_idle()
    ok, reply = live.ex("DRAWING.NEW_SHEET", name="Sheet")
    lane.note("sheet: %s" % (ok if ok else str(reply)[:200]))
    ok, reply = live.ex("DRAWING.VIEW.BASE", sheet="Sheet", source=["Box"], name="VBox")
    lane.note("view: %s" % (ok if ok else str(reply)[:200]))
    time.sleep(2.0)
    target = os.path.join(tempfile.mkdtemp(prefix="w6abd-"), "sheet.pdf")
    rev0 = live.revision()
    ok, reply = live.ex("DRAWING.EXPORT.PDF", sheet="Sheet", path=target)
    lane.check(ok and os.path.isfile(target), "BUG-2872: the MCP export wrote the PDF", str(reply)[:200])
    lane.check(live.revision() == rev0, "BUG-2872: the MCP export made no revision", "%s -> %s" % (rev0, live.revision()))
    undo0 = live.undo() or 0
    target2 = target.replace("sheet.pdf", "sheet-gui.pdf")
    live.select("Sheet")
    live.open_tool("FoamCAD_DrawingExportPdf")
    time.sleep(1.5)
    panel = live.panel()
    lane.note("export panel fields: %s" % sorted(live.field_keys(panel)))
    if live.has_key("path", panel):
        live.set_field("path", target2, verify=False)
        live.commit("Done", wait_ms=3000)
        end = time.monotonic() + 20
        while not os.path.isfile(target2) and time.monotonic() < end:
            time.sleep(0.5)
        time.sleep(1.0)
        lane.check(os.path.isfile(target2), "BUG-2872: the GUI export wrote the PDF", target2)
        lane.check((live.undo() or 0) == undo0, "BUG-2872: the GUI export adds no undo step",
                   "undo %s -> %s names %s" % (undo0, live.undo(), live.ui().get("document", {}).get("undo_names")))
    else:
        lane.check(False, "BUG-2872: the Export PDF panel has a path field", sorted(live.field_keys(panel)))
    live.esc_to_idle()


def defeature_count(live, lane):
    """BUG-2875: the live count follows a body picked after the panel opened."""
    live.esc_to_idle()
    live.select()

    def count(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADDefeatureRule")
        label = getattr(dock, "_foamcad_count", None)
        return label.text() if label is not None else None
    live.open_tool("FoamCAD_DefeatureRule")
    time.sleep(2.0)
    first = live.gui(count)
    lane.check(first is not None and "select exactly one body" in first, "BUG-2875: with nothing selected it asks",
               first)
    live.tree_select("Box")
    end = time.monotonic() + 10
    now = first
    while time.monotonic() < end:
        now = live.gui(count)
        if now and "select exactly one body" not in now:
            break
        time.sleep(0.5)
    lane.check(now and "select exactly one body" not in now, "BUG-2875: the count follows the picked body", now)

    def close(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADDefeatureRule")
        if dock is not None:
            dock.close()
    live.gui(close)  # clean-up only


def suppress_noise(live, lane):
    """BUG-2832: Suppress and Roll Back Before print no 'Reading failed from embedded file'."""
    for action in ("FoamCAD_SuppressFeature", "FoamCAD_RollbackBefore"):
        live.esc_to_idle()
        live.select("SBox")
        before = len(live.gui(report))
        undo0 = live.undo() or 0
        live.open_tool(action)
        end = time.monotonic() + 15
        while (live.undo() or 0) == undo0 and time.monotonic() < end:
            time.sleep(0.5)
        time.sleep(1.0)
        added = live.gui(report)[before:]
        lane.check((live.undo() or 0) == undo0 + 1, "BUG-2832: %s ran (one undo step)" % action,
                   "undo %s -> %s" % (undo0, live.undo()))
        lane.check("Reading failed" not in added, "BUG-2832: %s prints no 'Reading failed'" % action, added[-400:])
        live.keys("ctrl+z", wait_ms=1500)


def scenario(live, lane):
    fixtures(live, lane)
    for case in (gating, wording, face_tool_edge, curved_sketch_face, simplify_nurbs, regions, defeature_count,
                 sketch_edit_reason, snap_lock, pocket, suppress_noise, export_pdf):
        try:
            case(live, lane)
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the next case still runs
            lane.check(False, "%s ran to its end" % case.__name__, "%s: %s" % (type(exc).__name__, exc))
            try:
                live.esc_to_idle()
            except Exception:  # noqa: BLE001
                pass
    lane.note("input retries: %s" % (live.__dict__.get("retries") or [])[:10])


L.run(scenario, NAME, timeout=840)
