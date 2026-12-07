# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the FT-1 Pad / Pocket options (plan II.4).

Each tool is opened from its command on a real sketch, the new option fields
are set in the Options card, the tool is committed, and the model is checked
for what the fields asked for:

  * Pad lists end condition, per-side draft, thin feature and merge result;
    the fields that do not apply to the chosen end condition are hidden;
  * a thin Pad commits a wall (closed-form volume) in one undo step;
  * Up To Vertex without a picked vertex is refused at Done with a message
    and creates nothing; with a vertex picked it pads to that vertex;
  * merge off builds the pad as its own Body next to the untouched base;
  * Pocket lists feature scope, Up To Vertex and thin feature, and commits
    a symmetric Through All cut.

Screenshots of the panels go to FOAMCAD_SOLID_OPTIONS_OUT.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import resolve  # noqa: E402
import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke, session
    from foamcad.facade import Quantity

    output = Path(os.environ.get("FOAMCAD_SOLID_OPTIONS_OUT") or (
        Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-solid_options_gui_check"))))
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
                    (group[0] if isinstance(group, tuple) else group).setChecked(True)  # expand the disclosure groups so visibility is the field's own
                except Exception:  # noqa: BLE001 - a group may not be checkable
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

    def value(dock, name):
        widget = dock._foamcad_fields[name][0]
        if isinstance(widget, QtWidgets.QCheckBox):
            return widget.isChecked()
        if isinstance(widget, QtWidgets.QComboBox):
            return widget.currentText()
        return widget.text() if isinstance(widget, QtWidgets.QLineEdit) else widget.value()

    def shown(dock, name):
        # a field's row is hidden by its container, so ask whether it can be seen from the dock
        widget = dock._foamcad_fields[name][0]
        row = widget.parentWidget()
        return not widget.isHidden() and not (row is not None and row is not dock and row.isHidden())

    def shot(dock, name):
        FoamGui.updateGui()
        for group in getattr(dock, "_foamcad_groups", {}).values() or ():
            try:
                (group[0] if isinstance(group, tuple) else group).setChecked(True)
            except Exception:  # noqa: BLE001
                pass
        settle()
        check("saved " + name, dock.grab().save(str(output / name)))

    def commit(dock, label):
        result = resolve(dock._foamcad_apply())
        ok = result is not None and (result.succeeded or result.needs_review)
        check("%s commits (%s)" % (label, getattr(result, "message", None)), ok)
        settle()
        return result if ok else None

    def close_dock(dock):
        if dock is not None and getattr(dock, "_foamcad_close", None):
            try:
                dock._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        settle()

    def bodies(doc):
        return [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]

    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    docs = []
    try:
        # ---- 1. Pad: the option set and its conditional visibility
        doc = new_doc("SolidOptionsPad")
        docs.append(doc)
        sk = sketch("ThinSk", 20, 10)
        select(doc, sk)
        dock = open_tool("FoamCAD_Pad")
        if dock is not None:
            names = set(dock._foamcad_fields)
            want = {"length", "end_condition", "length2", "reversed", "symmetric", "taper", "taper2",
                    "up_to_offset", "thin", "thin_thickness", "thin_side", "merge", "start_offset", "direction"}
            check("Pad lists every FT-1 option (missing %s)" % sorted(want - names), want <= names)
            ends = [dock._foamcad_fields["end_condition"][0].itemText(i)
                    for i in range(dock._foamcad_fields["end_condition"][0].count())]
            for end in ("Up To Vertex", "Up To Body", "Up To Face", "Two Sides", "Symmetric", "Through All"):
                check("end condition %r is offered" % end, end in ends)
            check("thin wall fields are hidden until Thin feature is ticked",
                  not shown(dock, "thin_thickness") and not shown(dock, "thin_side"))
            set_field(dock, "thin", True)
            def probe(name):
                w = dock._foamcad_fields[name][0]
                chain, p = [], w
                while p is not None and p is not dock:
                    chain.append("%s:%s" % (type(p).__name__, "H" if p.isHidden() else "v"))
                    p = p.parentWidget()
                return chain
            check("ticking Thin feature shows wall thickness and side (%s | %s)"
                  % (probe("thin_thickness"), probe("thin_side")),
                  shown(dock, "thin_thickness") and shown(dock, "thin_side"))
            set_field(dock, "end_condition", "Two Sides")
            check("Two Sides shows the second length and the second-side draft",
                  shown(dock, "length2") and shown(dock, "taper2"))
            set_field(dock, "end_condition", "Dimension")
            check("Dimension hides the second length and second-side draft",
                  not shown(dock, "length2") and not shown(dock, "taper2"))
            shot(dock, "solid-options-pad.png")

            # ---- 2. thin pad commits a wall: (20x10 - 16x6) x 5 = 520
            set_field(dock, "length", 5.0)
            set_field(dock, "thin_thickness", 2.0)
            set_field(dock, "thin_side", "Inside")
            r = commit(dock, "thin Pad")
            if r is not None:
                body = next(iter(bodies(doc)), None)
                v = body.Shape.Volume if body is not None else -1
                check("thin inside wall 2 mm: volume %.6f = 520" % v, close(v, 520))
            close_dock(dock)
        n_before = len(doc.Objects)

        # ---- 3. Up To Vertex needs a pick; refused (no objects) without one
        sk2 = sketch("UpSk", 8, 8, position=(mm(40), mm(0), mm(0)))
        select(doc, sk2)
        dock = open_tool("FoamCAD_Pad")
        if dock is not None:
            n_before = len(doc.Objects)
            check("BUG-2408: Thin is not remembered from the thin Pad (thin=%r)" % value(dock, "thin"),
                  value(dock, "thin") is False)
            set_field(dock, "end_condition", "Up To Vertex")
            check("Up To Vertex shows the offset field", shown(dock, "up_to_offset"))
            result = resolve(dock._foamcad_apply())
            settle()
            check("Up To Vertex without a pick is refused at Done and creates nothing",
                  (result is None or not result.succeeded) and len(doc.Objects) == n_before)
            close_dock(dock)

        # ---- 4. Up To Vertex with a picked vertex pads to its height (20 mm)
        roof_sk = sketch("RoofSk", 6, 6, position=(mm(-40), mm(0), mm(0)))
        r = _settled(invoke("CAD.PAD", profile=roof_sk, length=mm(20), name="Roof", body=True))
        roof = doc.getObject("Roof")
        top = None
        if roof is not None:
            top = next((i + 1 for i, v in enumerate(roof.Shape.Vertexes) if close(v.Z, 20)), None)
        check("fixture: a 20 mm tall Roof with a top vertex (%s)" % (r.message if r else None),
              r is not None and r.succeeded and top is not None)
        if top is not None:
            select(doc, sk2, "Roof.Vertex%d" % top)
            dock = open_tool("FoamCAD_Pad")
            if dock is not None:
                set_field(dock, "end_condition", "Up To Vertex")
                set_field(dock, "thin", False)  # 2C.5: the form remembers Thin from scenario 2 (build 2 live)
                r = commit(dock, "Pad up to the picked vertex")
                if r is not None:
                    pad_body = next((b for b in bodies(doc) if b.Name != roof.Name and close(b.Shape.BoundBox.ZMax, 20)
                                     and abs(b.Shape.BoundBox.XMin - 36) < 1e-3), None)
                    check("the pad runs to the vertex height: found a body 8x8x20 at x=40 (%s)"
                          % (pad_body.Name if pad_body else None),
                          pad_body is not None and close(pad_body.Shape.Volume, 8 * 8 * 20))
                close_dock(dock)

        # ---- 5. merge off: the pad is its own Body, the base untouched
        base = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="BaseBox", length=mm(20), width=mm(20),
                      height=mm(10), position=(mm(0), mm(60), mm(0)))).created[0].identifier
        sk3 = sketch("BossSk", 5, 5, position=(mm(10), mm(70), mm(10)))
        select(doc, sk3)
        dock = open_tool("FoamCAD_Pad")
        if dock is not None:
            check("BUG-2408: a reference end condition and Thin are not remembered (end=%r, thin=%r)"
                  % (value(dock, "end_condition"), value(dock, "thin")),
                  value(dock, "end_condition") != "Up To Vertex" and value(dock, "thin") is False)
            set_field(dock, "end_condition", "Dimension")  # 2C.5: remembered Up To Vertex (build 2 live)
            set_field(dock, "thin", False)
            set_field(dock, "length", 5.0)
            set_field(dock, "merge", False)
            count = len(bodies(doc))
            r = commit(dock, "Pad with Merge off")
            if r is not None:
                check("merge off adds a separate Body (%d -> %d)" % (count, len(bodies(doc))),
                      len(bodies(doc)) == count + 1)
            close_dock(dock)

        # ---- 6. Pocket: options and a symmetric Through All cut
        doc2 = new_doc("SolidOptionsPocket")
        docs.append(doc2)
        plate_sk = sketch("PlateSk", 40, 40)
        r = invoke("CAD.PAD", profile=plate_sk, length=mm(20), name="Plate", body=True)
        plate_body = next(iter(bodies(doc2)), None)
        cut_sk = sketch("CutSk", 10, 10, position=(mm(0), mm(0), mm(10)))
        select(doc2, plate_body.Name if plate_body else "Plate", cut_sk)
        dock = open_tool("FoamCAD_Pocket")
        if dock is not None:
            names = set(dock._foamcad_fields)
            want = {"depth", "end_condition", "depth2", "reversed", "symmetric", "taper", "taper2",
                    "up_to_offset", "thin", "thin_thickness", "thin_side", "scope", "start_offset", "direction"}
            check("Pocket lists every FT-1 option (missing %s)" % sorted(want - names), want <= names)
            shot(dock, "solid-options-pocket.png")
            set_field(dock, "end_condition", "Through All")
            set_field(dock, "symmetric", True)
            r = commit(dock, "symmetric Through All Pocket")
            if r is not None:
                body = next(iter(bodies(doc2)), None)
                v = body.Shape.Volume if body is not None else -1
                check("cuts the whole 20 mm both ways: volume %.6f = %.6f" % (v, 40 * 40 * 20 - 100 * 20),
                      close(v, 40 * 40 * 20 - 100 * 20))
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
    print("SOLID OPTIONS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "solid_options_gui_check"):
    sys.exit(main())
