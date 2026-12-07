# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-021 lane 3C (A4-03/04/05/06) in the live GUI.

  * A4-05: the status-bar measure of two parallel faces 10 mm apart but offset sideways reads 10, not the
    centroid distance (11.18);
  * A4-04: Measure opens a live reading block (distance, deltas, angle) that follows the selection;
  * A4-06: the Section view opens clipping with a dragger; moving the clip plane moves the panel's offset;
    an oblique face seeds a "Face normal" plane; Flip keeps the plane where it is;
  * A4-03: Project Curve opens on an empty selection with labelled pick slots, and on a selection with
    the slots filled in pick-role order.

Screenshots go to FOAMCAD_C3_OUT.  Each part runs on its own, and "observe" lines record what the build
under test actually does, so a run on a build without the 3C modules records the old behaviour (the
fails-before run) instead of stopping at the first missing name.
"""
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
    from Gui import measure_zone, panel
    from Gui.commands import session

    output = Path(os.environ.get("FOAMCAD_C3_OUT") or Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-c3_measure_section_gui_check")))
    output.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def observe(label, value):
        print("[OBSERVE] %s: %r" % (label, value), flush=True)

    def guarded(label, body):
        try:
            body()
        except Exception:  # noqa: BLE001 - one part failing must not hide the others
            traceback.print_exc()
            check(label + " completes without exception", False)
        finally:
            close_options()

    def settle(n=20):
        for _ in range(n):
            app.processEvents()

    def view_shot(name):
        FoamGui.updateGui()
        settle()
        try:
            FoamGui.activeView().saveImage(str(output / name), 900, 600, "Current")
            check("saved " + name, (output / name).exists())
        except Exception as exc:  # noqa: BLE001
            check("saved %s (%s)" % (name, exc), False)

    def select(doc, *items):
        FoamGui.Selection.clearSelection()
        for item in items:
            name, _, sub = item.partition(".")
            if sub:
                FoamGui.Selection.addSelection(doc.Name, name, sub)
            else:
                FoamGui.Selection.addSelection(doc.Name, name)
        settle()

    def options_dock():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() else None

    def close_options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if dock is not None and getattr(dock, "_foamcad_close", None):
            try:
                dock._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        settle()

    def part(doc, name, shape):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
        doc.recompute()
        settle()
        return obj

    def _status_text():
        bar = window.statusBar()
        return bar.currentMessage() if bar is not None else None

    def face_at(obj, z):
        """The horizontal face of *obj* at height z."""
        for index, face in enumerate(obj.Shape.Faces, start=1):
            if abs(face.CenterOfMass.z - z) < 1e-6 and abs(abs(face.normalAt(0, 0).z) - 1) < 1e-9:
                return "%s.Face%d" % (obj.Name, index)
        return ""

    doc = None
    try:
        doc = FoamApp.newDocument("c3_measure_section")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.activeDocument().activeView().viewAxonometric()
        session(doc)
        a = part(doc, "A", Part.makeBox(10, 10, 10))
        b = part(doc, "B", Part.makeBox(10, 10, 10, FoamApp.Vector(5, 0, 20)))
        FoamGui.SendMsgToActiveView("ViewFit")
        top, bottom = face_at(a, 10.0), face_at(b, 20.0)
        observe("measure_zone loaded from", getattr(measure_zone, "__file__", None))
        observe("measure_zone has quantity (3C build)", hasattr(measure_zone, "quantity"))

        # ---- A4-05: status-bar measure ---------------------------------------------
        def part_status():
            print("-- status-bar measure", flush=True)
            select(doc, top, bottom)
            text = measure_zone.measurement_text()
            observe("status-bar text for the offset parallel faces", text)
            check("two offset parallel faces read their 10 mm gap, not 11.18 (%r)" % text, "10.00" in text and "11.18" not in text)
            check("and the angle between them (%r)" % text, "0.00°" in text)
            label = window.findChild(QtWidgets.QLabel, "FoamCADQuickMeasure")
            check("the status bar shows the same text (%r)" % (label.text() if label else None),
                  label is not None and "10.00" in label.text())

        def part_measure():
            # ---- A4-04: Measure live reading -------------------------------------------
            print("-- Measure live reading", flush=True)
            FoamGui.runCommand("FoamCAD_Measure")
            settle(40)
            dock = options_dock()
            modal = app.activeModalWidget()
            observe("Measure: modal widget", modal and (modal.objectName() or type(modal).__name__))
            observe("Measure: options dock open", dock is not None)
            if modal is not None:
                modal.close()
                settle()
            reading = dock.findChild(QtWidgets.QGroupBox, "FoamCADMeasureReading") if dock else None
            check("Measure opens a live reading block", reading is not None)
            distance = dock.findChild(QtWidgets.QLabel, "FoamCADMeasureValue_Distance") if dock else None
            check("it reads the distance at once (%r)" % (distance.text() if distance else None),
                  distance is not None and "10.00" in distance.text())
            view_shot("c3-measure-distance.png")
            select(doc, "A.Face1", "A.Face3")  # two side faces of A: 90 degrees
            settle(40)
            angle = dock.findChild(QtWidgets.QLabel, "FoamCADMeasureValue_Angle") if dock else None
            check("a new selection re-reads without Done (%r)" % (angle.text() if angle else None),
                  angle is not None and "90.00" in angle.text())

        def part_section():
            # ---- A4-06: draggable section ----------------------------------------------
            print("-- section plane", flush=True)
            from pivy import coin

            select(doc, top)
            section = panel.show_section_panel()
            settle(40)
            clip = getattr(section, "_foamcad_clip", None)
            observe("section: clip node type", clip and clip.getTypeId().getName().getString())
            check("the Section view opens clipping, seeded from the picked face (Z at %.3f)" % panel._offset_mm(section),
                  clip is not None and section._foamcad_axis.currentText() == "Z" and abs(panel._offset_mm(section) - 10) < 1e-6)
            check("the clip carries the stock clip-plane dragger",
                  clip is not None and clip.isOfType(coin.SoClipPlaneManip.getClassTypeId()) and clip.getDragger() is not None)
            view_shot("c3-section-open.png")
            observe("section: clipping on at open", section._foamcad_enabled.isChecked())
            if clip is None:  # old build: clipping starts off; switch it on to record what the plane does
                section._foamcad_enabled.setChecked(True)
                settle(40)
                clip = section._foamcad_clip
                observe("section: clip node after enabling", clip and clip.getTypeId().getName().getString())
                if clip is not None:
                    before = clip.plane.getValue()
                    section._foamcad_flip.setChecked(True)
                    settle(20)
                    after = section._foamcad_clip.plane.getValue()
                    observe("section: plane before / after Flip (normal, distance)",
                            [(tuple(pl.getNormal().getValue()), pl.getDistanceFromOrigin()) for pl in (before, after)])
                    section._foamcad_flip.setChecked(False)
                    settle(20)
                    clip = section._foamcad_clip
                if clip is None or not hasattr(clip, "getDragger"):
                    check("the clip carries the stock clip-plane dragger", False)
                    section.close()
                    return
            # P24 1-I r4 (BUG-3164): a drag of the arrow moves the stock jack dragger (its translation), and the
            # manipulator writes the plane from it. Writing clip.plane straight in, as this line did, is answered by the
            # Coin manipulator moving its dragger the wrong way (BUG-2404), so the plane landed mirrored at 16, not 4
            # (W1/I4/probes/i4_section_probe.py: a jack move of -0.1 reads 9.900 in the panel).
            jack = clip.getDragger()
            at = jack.translation.getValue()
            jack.translation.setValue(at[0], at[1], 4.0)  # the jack sits on the plane: Z = 4 is where the drag ends
            settle(40)
            check("moving the plane in the view moves the panel's offset (%.3f)" % panel._offset_mm(section),
                  abs(panel._offset_mm(section) - 4.0) < 1e-3)
            getattr(panel, "_section_drag_done", lambda _d: None)(section)
            settle()
            check("releasing the dragger re-caps the section (%d cap nodes)" % len(section._foamcad_cap_nodes),
                  len(section._foamcad_cap_nodes) >= 1)
            section._foamcad_flip.setChecked(True)
            settle(20)
            plane = section._foamcad_clip.plane.getValue()
            observe("section: plane after Flip (normal, distance)", (tuple(plane.getNormal().getValue()),
                                                                     plane.getDistanceFromOrigin()))
            check("Flip keeps the plane at Z = 4 (normal %s, distance %.3f)" % (tuple(plane.getNormal().getValue()),
                                                                               plane.getDistanceFromOrigin()),
                  abs(plane.getNormal()[2] + 1) < 1e-6 and abs(plane.getDistanceFromOrigin() + 4.0) < 1e-3)
            section._foamcad_flip.setChecked(False)
            wedge = part(doc, "W", Part.makeBox(10, 10, 10, FoamApp.Vector(40, 0, 0)).cut(
                Part.makeBox(20, 20, 20, FoamApp.Vector(45, -5, 5)).rotated(FoamApp.Vector(45, 0, 5),
                                                                            FoamApp.Vector(0, 1, 0), 30)))
            oblique = next(("W.Face%d" % i for i, f in enumerate(wedge.Shape.Faces, start=1)
                            if type(f.Surface).__name__ == "Plane"
                            and min(abs(c) for c in f.normalAt(0, 0)) < 0.99 and max(abs(c) for c in f.normalAt(0, 0)) < 0.99),
                           "")
            select(doc, oblique)
            from_face = section.findChild(QtWidgets.QPushButton, "FoamCADSectionFromFace")
            observe("section: From selected face button", from_face is not None)
            if from_face is not None:
                from_face.click()
            settle(40)
            check("an oblique face seeds a tilted plane (%s, %r)" % (oblique, section._foamcad_status.text()),
                  bool(oblique) and section._foamcad_axis.currentText() == getattr(panel, "_CUSTOM", "Face normal"))
            view_shot("c3-section-oblique.png")
            # ---- A2-25: section by a picked plane (pick box), offset along its normal ----------------------
            plane_pick = section.findChild(QtWidgets.QPushButton, "FoamCADPickButton_plane")
            plane_box = section.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_plane")
            observe("section: plane pick box / button", (plane_box is not None, plane_pick is not None))
            if plane_pick is not None and oblique:
                FoamGui.Selection.clearSelection()
                plane_pick.setChecked(True)
                select(doc, oblique)
                settle(40)
                section._foamcad_offset.setValue(2.0)
                settle(40)
                face = wedge.Shape.getElement(oblique.split(".")[1])
                n, c = face.normalAt(0.5, 0.5), face.CenterOfMass
                want = n.dot(c) / n.Length + 2.0
                # P24 1-I r4: the distance is read into a float now. pivy's getValue() hands back the field's own
                # SbPlane, so after Flip "plane" read the flipped value too and the sum was -2 d, never 0.
                distance = section._foamcad_clip.plane.getValue().getDistanceFromOrigin()
                check("a picked oblique face is the plane; Offset 2 moves it along the face normal "
                      "(box %r, distance %.3f, want %.3f)" % (plane_box.text(), distance, want),
                      plane_box.text().endswith(oblique.split(".")[1])
                      and abs(abs(distance) - abs(want)) < 1e-3)
                section._foamcad_flip.setChecked(True)
                settle(20)
                flipped = section._foamcad_clip.plane.getValue().getDistanceFromOrigin()
                check("Flip keeps the picked plane (distance %.3f, before %.3f)" % (flipped, distance),
                      abs(flipped + distance) < 1e-3)
                section._foamcad_flip.setChecked(False)
                select(doc, "W")  # Cut here on the tilted picked plane: DIRECT.SECTION_EDIT's point + normal form
                volume = wedge.Shape.Volume
                cut_here = next((b for b in section.findChildren(QtWidgets.QPushButton) if b.text() == "Cut here"), None)
                if cut_here is not None:
                    cut_here.click()
                # P24 1-I r4: the cut runs in a worker and reports when it ends (`_cut_section`'s done); a fixed 200
                # event-loop turns was too short on a loaded machine (AU6: flaky). Wait for the outcome, 60 s at most.
                import time  # noqa: PLC0415
                waited = time.monotonic()
                before_text = section._foamcad_status.text()
                while time.monotonic() - waited < 60 and section._foamcad_status.text() == before_text:
                    settle(20)
                    time.sleep(0.05)
                settle(40)
                observe("section: oblique Cut here waited (s)", round(time.monotonic() - waited, 2))
                cut_body = doc.getObject("W")
                observe("section: oblique Cut here status", section._foamcad_status.text())
                check("Cut here cuts on the tilted plane (%r)" % section._foamcad_status.text(),
                      "tilted plane" in section._foamcad_status.text()
                      or (cut_body is not None and cut_body.Shape.Volume < volume - 1e-6))
                section.findChild(QtWidgets.QPushButton, "FoamCADPickClear_plane").click()
                settle(20)
                check("Clear returns to the X/Y/Z choice", plane_box.text() == "" and section._foamcad_axis.isEnabled())
                view_shot("c3-section-picked-plane.png")
            section._foamcad_enabled.setChecked(False)
            settle(20)
            check("clearing removes the clip and its dragger", section._foamcad_clip is None)
            section.close()
            settle()

        def part_roles():
            # ---- A4-03: Surface roles --------------------------------------------------
            print("-- surface roles", flush=True)
            FoamGui.Selection.clearSelection()
            FoamGui.runCommand("FoamCAD_CurveProject")
            settle(40)
            dock = options_dock()
            observe("Project Curve on an empty selection: dock open / status", (dock is not None, _status_text()))
            curve_box = dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_curve") if dock else None
            target_box = dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_targets") if dock else None
            check("Project Curve opens on nothing picked, with Curve and Onto slots",
                  curve_box is not None and target_box is not None)
            close_options()
            select(doc, "A.Edge1", "B.Face6")
            FoamGui.runCommand("FoamCAD_CurveProject")
            settle(40)
            dock = options_dock()
            curve_box = dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_curve") if dock else None
            target_box = dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_targets") if dock else None
            check("the picks fill the slots by role (%r / %r)" % (curve_box and curve_box.text(), target_box and target_box.text()),
                  curve_box is not None and curve_box.text() == "A.Edge1" and target_box.text() == "B.Face6")
            if dock is not None:
                observe("Project Curve pick fields", sorted(getattr(dock, "_foamcad_fields", {}) or {}))
            close_options()

        guarded("status-bar measure", part_status)
        guarded("Measure live reading", part_measure)
        guarded("section plane", part_section)
        guarded("surface roles", part_roles)
    except Exception:
        traceback.print_exc()
        check("C3 GUI fixture completes without exception", False)
    finally:
        close_options()
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("C3 measure/section GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "c3_measure_section_gui_check"):
    sys.exit(main())
