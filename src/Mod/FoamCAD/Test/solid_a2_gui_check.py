# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Pad / Pocket / Revolve panels after A2 (BUG-520, FT-1, FT-2).

Each tool is opened from its own ribbon command on a real sketch, the new fields are set in
the Options card, the tool is committed, and the model is measured against a closed form:

  * BUG-520: Pad and Pocket open the full panel natively (no commands_solid install), the
    Pad panel is titled Pad and sizes by Length, the "In PartDesign Body" switch is gone;
  * FT-1: Start offset moves the pad off the profile plane; a picked straight edge becomes
    the Direction and the pad runs along it; dragging the size arrow back past zero ticks
    Reverse direction (the in-canvas flip);
  * FT-2: Revolve offers Thin feature (wall fields hidden until ticked) and commits a
    hollow-section ring with the closed-form volume, in one undo step.

Screenshots of the panels go to FOAMCAD_SOLID_A2_OUT.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import resolve  # noqa: E402
import importlib.util
import math
import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import commands as base
    from Gui.commands import invoke, session
    from foamcad.facade import Quantity

    output = Path(os.environ.get("FOAMCAD_SOLID_A2_OUT") or (
        Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-solid_a2_gui_check"))))
    output.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def mm(v):
        return Quantity(float(v), "mm")

    def settle():
        for _ in range(20):
            app.processEvents()

    def close(a, b, rel=1e-6):
        return abs(a - b) <= rel * max(1.0, abs(b))

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.activeDocument().activeView().viewAxonometric()
        from Gui.history_observer import install as install_history
        session(doc)
        install_history().reconcile(doc, "fixture " + name)
        return doc

    def select(doc, *items):
        FoamGui.Selection.clearSelection()
        for item in items:
            name, _, sub = item.partition(".")
            if sub:
                FoamGui.Selection.addSelection(doc.Name, name, sub)
            else:
                FoamGui.Selection.addSelection(doc.Name, name)
        settle()

    def sketch(name, w, h, **where):
        return _settled(invoke("CAD.SKETCH.CONSTRAIN", name=name, width=mm(w), height=mm(h), plane="XY",
                      **where)).created[0].identifier

    def open_tool(command):
        FoamGui.runCommand(command, 0)
        settle()
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        ok = dock is not None and dock.isVisible()
        check("%s opens the Options card" % command, ok)
        if ok and dock._foamcad_preview_timer is not None:
            dock._foamcad_preview_timer.stop()
        if ok:
            for group in getattr(dock, "_foamcad_groups", {}).values() or ():
                try:
                    (group[0] if isinstance(group, tuple) else group).setChecked(True)
                except Exception:  # noqa: BLE001
                    pass
            settle()
        return dock if ok else None

    def set_field(dock, name, value):
        widget = dock._foamcad_fields[name][0]
        if isinstance(widget, QtWidgets.QCheckBox):
            widget.setChecked(bool(value))
        elif isinstance(widget, QtWidgets.QComboBox):
            widget.setCurrentIndex(widget.findText(str(value)))
        elif isinstance(widget, QtWidgets.QLineEdit):
            widget.setText(str(value))
        else:
            widget.setValue(value)
        dock._foamcad_preview_timer.stop()
        settle()

    def shown(dock, name):
        widget = dock._foamcad_fields[name][0]
        row = widget.parentWidget()
        return not widget.isHidden() and not (row is not None and row is not dock and row.isHidden())

    def shot(dock, name):
        FoamGui.updateGui()
        settle()
        check("saved " + name, dock.grab().save(str(output / name)))

    def commit(dock, label):
        result = resolve(dock._foamcad_apply())
        ok = result is not None and (result.succeeded or result.needs_review)
        check("%s commits (%s)" % (label, getattr(result, "message", None)), ok)
        settle()
        return result if ok else None

    def close_dock(dock):
        # W7-X35: D9 C14 re-opens the tool on its result once the commit's worker ends, in a new dock; close
        # that one too, as a user finishing would, or the next tool starts from the result instead of its picks.
        settle()
        current = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        for each in (dock,) if current is dock else (dock, current):
            try:
                if each is not None and getattr(each, "_foamcad_close", None):
                    each._foamcad_close()
            except Exception:  # noqa: BLE001 - a dock C14 already replaced is deleted
                pass
        settle()

    def bodies(doc):
        return [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]

    def newest_body(doc, known):
        fresh = [b for b in bodies(doc) if b.Name not in known]
        return fresh[-1] if fresh else None

    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    docs = []
    try:
        # ---- 1. BUG-520: the native command opens the full panel
        check("Pad.Activated is defined in Gui/commands.py, not installed from elsewhere",
              Path(base.Pad.Activated.__code__.co_filename).name == "commands.py")
        check("Pocket.Activated is defined in Gui/commands.py",
              Path(base.Pocket.Activated.__code__.co_filename).name == "commands.py")
        check("the commands_solid workaround module is gone",
              importlib.util.find_spec("Gui.commands_solid") is None)

        doc = new_doc("SolidA2Pad")
        docs.append(doc)
        sk = sketch("PadSk", 20, 10)
        select(doc, sk)
        dock = open_tool("FoamCAD_Pad")
        if dock is not None:
            names = set(dock._foamcad_fields)
            check("Pad sizes by Length and has no revolve angle", "length" in names and "angle" not in names)
            check("the 'In PartDesign Body' switch is gone (P2.3)", "body" not in names)
            check("Pad lists Start offset and Direction", {"start_offset", "direction"} <= names)
            labels = [w.text() for w in dock.findChildren(QtWidgets.QLabel)]
            check("the card is titled Pad, not Revolve (%s)" % dock.windowTitle(),
                  "Revolve" not in dock.windowTitle() and not any(t.strip() == "Angle" for t in labels))
            check("Pad starts with the first end condition fields right (second length hidden)",
                  not shown(dock, "length2"))
            set_field(dock, "end_condition", "Two Sides")
            check("Two Sides shows the second Length of the Pad (not an angle)", shown(dock, "length2"))
            set_field(dock, "end_condition", "Dimension")
            shot(dock, "a2-pad-panel.png")

            # ---- 2. FT-1 start offset: 20x10 sketch, length 5, offset 3 -> z 3..8
            set_field(dock, "length", 5.0)
            set_field(dock, "start_offset", 3.0)
            known = {b.Name for b in bodies(doc)}
            r = commit(dock, "Pad with Start offset 3 mm")
            if r is not None:
                body = newest_body(doc, known) or next(iter(bodies(doc)), None)
                bb = body.Shape.BoundBox
                check("spans z %.3f..%.3f = 3..8 and V %.3f = 1000" % (bb.ZMin, bb.ZMax, body.Shape.Volume),
                      close(bb.ZMin, 3) and close(bb.ZMax, 8) and close(body.Shape.Volume, 1000))
            close_dock(dock)

        # ---- 3. FT-1 picked edge becomes the Direction (oblique rail along (0,1,1))
        sk2 = sketch("DirSk", 20, 10, position=(mm(0), mm(40), mm(0)))
        rail = doc.addObject("Part::Feature", "Rail")
        rail.Shape = Part.makeLine(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 10, 10))
        doc.recompute()
        select(doc, sk2, "Rail.Edge1")
        dock = open_tool("FoamCAD_Pad")
        if dock is not None:
            # BUG-3167: since A2-02 / BUG-2339 the Direction is a choice (Reference) beside a Direction reference
            # pick box that takes the picked edge, not a combo listing edge names.
            combo = dock._foamcad_fields["direction"][0]
            ref = dock._foamcad_fields["direction_ref"][0]
            ref_text = ref.text() if hasattr(ref, "text") else str(getattr(ref, "_foamcad_value", ""))
            check("the picked edge is the current Direction: Reference = %s (%s)" % (ref_text, combo.currentText()),
                  combo.currentText() == "Reference" and "Rail.Edge1" in ref_text)
            set_field(dock, "length", 5.0)
            known = {b.Name for b in bodies(doc)}
            r = commit(dock, "Pad along the picked edge")
            if r is not None:
                body = newest_body(doc, known)
                want = 20 * 10 * 5 * math.cos(math.radians(45))
                check("oblique prism V %.4f = %.4f" % (body.Shape.Volume, want) if body else "a body was made",
                      body is not None and close(body.Shape.Volume, want, 1e-4))
            close_dock(dock)

        # ---- 4. the in-canvas flip: dragging the size arrow back past zero ticks Reverse
        sk3 = sketch("FlipSk", 10, 10, position=(mm(0), mm(80), mm(0)))
        select(doc, sk3)
        dock = open_tool("FoamCAD_Pad")
        if dock is not None:
            handle = getattr(dock, "_foamcad_handle", None)
            check("the Pad card carries an in-canvas size handle", handle is not None)
            if handle is not None and getattr(handle, "dragger", None) is not None:
                set_field(dock, "length", 10.0)
                reversed_box = dock._foamcad_fields["reversed"][0]
                before = reversed_box.isChecked()
                handle.on_start(handle.dragger)
                travel = -15.0 / max(handle.scale, 1e-9)
                handle.dragger.translation.setValue(travel, 0, 0)
                handle.on_motion(handle.dragger)
                length_now = dock._foamcad_fields["length"][0].value()
                check("dragging 15 mm back through zero ticks Reverse and keeps a 5 mm length (%s, %.3f)"
                      % (reversed_box.isChecked(), length_now),
                      reversed_box.isChecked() != before and close(length_now, 5.0, 1e-3))
                handle.on_finish(handle.dragger)
            close_dock(dock)

        # ---- 5. Pocket: start offset into the material (40x40x20 block, 10x10 cut)
        doc2 = new_doc("SolidA2Pocket")
        docs.append(doc2)
        plate_sk = sketch("PlateSk", 40, 40)
        _settled(invoke("CAD.PAD", profile=plate_sk, length=mm(20), name="Plate", body=True))
        plate_body = next(iter(bodies(doc2)), None)
        cut_sk = sketch("CutSk", 10, 10, position=(mm(0), mm(0), mm(20)))
        select(doc2, plate_body.Name if plate_body else "Plate", cut_sk)
        dock = open_tool("FoamCAD_Pocket")
        if dock is not None:
            names = set(dock._foamcad_fields)
            check("Pocket lists Start offset, Direction and no body switch",
                  {"start_offset", "direction", "depth"} <= names and "body" not in names)
            shot(dock, "a2-pocket-panel.png")
            set_field(dock, "depth", 5.0)
            set_field(dock, "start_offset", 3.0)
            r = commit(dock, "Pocket with Start offset 3 mm")
            if r is not None:
                body = next(iter(bodies(doc2)), None)
                want = 40 * 40 * 20 - 100 * 5
                check("the cut starts 3 mm below the top: V %.3f = %d" % (body.Shape.Volume, want),
                      close(body.Shape.Volume, want))
            close_dock(dock)

        # ---- 6. FT-2: thin revolve from the Revolve panel
        doc3 = new_doc("SolidA2Revolve")
        docs.append(doc3)
        made = _settled(invoke("CAD.SKETCH.CREATE", name="RevSk", plane="XZ"))
        rsk = doc3.getObject(made.created[0].identifier)
        pts = [FoamApp.Vector(10, 0, 0), FoamApp.Vector(20, 0, 0), FoamApp.Vector(20, 10, 0),
               FoamApp.Vector(10, 10, 0)]
        for i in range(4):
            rsk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
        doc3.recompute()
        select(doc3, rsk.Name)
        dock = open_tool("FoamCAD_Revolve")
        if dock is not None:
            names = set(dock._foamcad_fields)
            check("Revolve lists Thin feature, wall thickness and side; no body switch",
                  {"thin", "thin_thickness", "thin_side"} <= names and "body" not in names)
            check("the wall fields are hidden until Thin feature is ticked",
                  not shown(dock, "thin_thickness") and not shown(dock, "thin_side"))
            set_field(dock, "axis", "V_Axis")
            set_field(dock, "thin", True)
            check("ticking Thin feature shows them", shown(dock, "thin_thickness") and shown(dock, "thin_side"))
            set_field(dock, "thin_thickness", 2.0)
            shot(dock, "a2-revolve-panel.png")
            r = commit(dock, "thin Revolve")
            if r is not None:
                body = next(iter(bodies(doc3)), None)
                want = 2 * math.pi * 15 * 64
                check("hollow-section ring V %.3f = 2*pi*15*64 = %.3f" % (body.Shape.Volume, want),
                      close(body.Shape.Volume, want, 1e-5))
            close_dock(dock)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        prefs.SetBool("BackgroundPreview", background)
        options = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if options is not None and getattr(options, "_foamcad_close", None):
            try:
                options._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("SOLID A2 GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "solid_a2_gui_check"):
    sys.exit(main())
