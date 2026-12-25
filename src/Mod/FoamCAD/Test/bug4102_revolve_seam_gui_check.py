# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4102 / BUG-4103, the owner's flanged hub, live Qt.

The owner's route: an L profile sketched on XZ and left through the Sketcher's Close (Draw's region sync makes
L_Surface, shown); the region picked in the view and Revolve opened from the ribbon (Axis V_Axis, 360 deg, Enter);
the hub-flange corner edge picked and Fillet from the ribbon (Enter); four counterbored Holes from the ribbon, each
on the flange top at a picked point, the first centred on the sketch plane (the revolve's seam), Enter each.

- After the revolve, and at the end, L_Surface is hidden (it was the line over the faces and the grey wedge in the
  hole on the seam plane); a sketch region nobody uses stays shown.
- The Body is one valid solid of 19 faces (one per wall) with no free edge.
- What the view draws for the Body (its SoBrepEdgeSet): one line slot per edge, the seam edges zero length (BUG-4124),
  every other edge drawn; the face set has one part per face.
- A model saved with L_Surface shown (as before the fix) opens with it hidden (open_session's after-open hook).

Screenshots (owner view, isometric): bug4102-after-revolve.png, bug4102-after-holes.png and a close-up of the hole on
the seam plane, written to FOAMCAD_BUG4102_OUT (default: the user data dir's evidence folder).
Judged by [PASS]/[FAIL] lines; the session record is the result.
"""
from job_wait import wait_idle  # noqa: E402
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

PROFILE = [(10, 0), (40, 0), (40, 10), (20, 10), (20, 40), (10, 40)]
HOLES = [(30, 0, 10), (0, 30, 10), (-30, 0, 10), (0, -30, 10)]


def main():
    import FoamApp
    import FoamGui
    import Part
    import Sketcher  # noqa: F401 - registers Sketcher::SketchObject
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    V = FoamApp.Vector
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
        return bool(condition)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    out = Path(os.environ.get("FOAMCAD_BUG4102_OUT") or Path(FoamApp.getUserAppDataDir()) / "evidence")
    out.mkdir(parents=True, exist_ok=True)

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        wait_idle()

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if condition():
                return True
            app.processEvents()
            time.sleep(0.05)
        return condition()

    def find_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def dock_open():
        d = find_dock()
        return d is not None and d.isVisible()

    def click_close():
        for button in window.findChildren(QtWidgets.QPushButton):
            if button.isVisible() and button.text().replace("&", "") == "Close":
                button.click()
                return True
        return False

    def ribbon(command):
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + command)
        ok = button is not None and button.isEnabled()
        check("the %s ribbon button exists and is enabled" % command, ok)
        if ok:
            button.click()
        settle()
        return find_dock()

    def enter(dock, name):
        field = dock._foamcad_fields[name][0]
        field = getattr(field, "_foamcad_parts", [field])[0]
        field.setFocus()
        settle(0.2)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)

    def body_shape(doc):
        body = doc.getObject("Body")
        return body.Shape if body is not None else Part.Shape()

    def shot(name):
        view = FoamGui.activeDocument().activeView()
        view.viewIsometric()
        view.fitAll()
        settle(0.8)
        path = out / name
        view.saveImage(str(path), 1200, 900, "Current")
        print("  screenshot %s" % path, flush=True)

    def edge_slots(obj):
        from Gui import face_hide  # noqa: PLC0415

        nodes = face_hide._nodes(obj.ViewObject, "SoBrepEdgeSet")
        faces = face_hide._nodes(obj.ViewObject, "SoBrepFaceSet")
        if not nodes:
            return None
        # the search also meets the Body's hidden features: the Body's own nodes are the largest (its tip shape)
        edge_node = max(nodes, key=lambda n: sum(v < 0 for v in face_hide._field(n, "coordIndex")))
        faces = sorted(faces, key=lambda n: len(face_hide._field(n, "partIndex")))[-1:]
        # a seam slot is its first point twice (zero length, BUG-4124): drawn means two distinct points
        slots, drawn, run = 0, set(), []
        for value in face_hide._field(edge_node, "coordIndex"):
            if value < 0:
                slots += 1
                if len(set(run)) >= 2:
                    drawn.add(slots)
                run = []
            else:
                run.append(value)
        parts = len(face_hide._field(faces[0], "partIndex")) if faces else -1
        return slots, drawn, parts

    def seam_numbers(shape):
        return {i for i, e in enumerate(shape.Edges, 1)
                if all(e.isSeam(f) for f in shape.ancestorsOfType(e, Part.Face))}

    doc = FoamApp.newDocument("Bug4102Flange")
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    folder = Path(tempfile.mkdtemp(prefix="foamcad-bug4102-"))
    reopened = None
    try:
        sketch = doc.addObject("Sketcher::SketchObject", "L")
        sketch.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 0, 0), 90))  # the XZ plane
        for a, b in zip(PROFILE, PROFILE[1:] + PROFILE[:1]):
            sketch.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        doc.recompute()
        gui = FoamGui.getDocument(doc.Name)
        gui.setEdit("L")
        settle(1.5)
        check("the Sketcher task panel's Close button is found", click_close())
        check("leaving the sketch makes its region L_Surface (Draw's region sync)",
              wait_for(lambda: doc.getObject("L_Surface") is not None, 60))
        settle(1.0)
        surface = doc.getObject("L_Surface")
        check("L_Surface is shown before the revolve", surface is not None and surface.Visibility)

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "L_Surface", "Face1")
        settle(0.5)
        dock = ribbon("FoamCAD_Revolve")
        check("the Revolve options open", dock_open())
        fields = dock._foamcad_fields
        fields["axis"][0].setCurrentText("V_Axis")
        check("Angle is 360 deg (%s)" % fields["angle"][0].value(), abs(fields["angle"][0].value() - 360.0) < 1e-9)
        settle(0.5)
        enter(dock, "angle")  # D5: every value is the form's own, so the first Enter asks
        settle(0.5)
        enter(dock, "angle")
        check("Enter commits the Revolution", wait_for(lambda: doc.getObject("Revolution") is not None, 120))
        settle(1.5)
        rev = doc.getObject("Revolution")
        check("Revolution is a PartDesign Revolution with 6 faces (%s)" % (len(rev.Shape.Faces) if rev else None),
              rev is not None and rev.TypeId == "PartDesign::Revolution" and len(rev.Shape.Faces) == 6)
        check("the revolve hid L_Surface (L %s, L_Surface %s)" % (sketch.Visibility, surface.Visibility),
              not sketch.Visibility and not surface.Visibility)
        shot("bug4102-after-revolve.png")

        shape = body_shape(doc)
        corner = next(i for i, e in enumerate(shape.Edges, 1) if isinstance(e.Curve, Part.Circle)
                      and abs(e.Curve.Radius - 20) < 1e-6 and abs(e.BoundBox.ZMin - 10) < 1e-6)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Body", "Edge%d" % corner)
        settle(0.5)
        dock = ribbon("FoamCAD_Fillet")
        check("the Fillet options open", dock_open())
        dock._foamcad_fields["radius"][0].setValue(3.0)
        settle(0.3)
        enter(dock, "radius")
        check("Enter commits the Fillet",
              wait_for(lambda: any(o.TypeId == "PartDesign::Fillet" for o in doc.Objects), 120))
        settle(1.5)
        check("the fillet leaves 7 faces (%d)" % len(body_shape(doc).Faces), len(body_shape(doc).Faces) == 7)

        for k, point in enumerate(HOLES):
            shape = body_shape(doc)
            face = next(i for i, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ == "Plane"
                        and abs(f.BoundBox.ZMin - 10) < 1e-6 and f.BoundBox.XMax > 39)
            holes = sum(o.TypeId == "PartDesign::Hole" for o in doc.Objects)
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, "Body", "Face%d" % face, *point)
            settle(0.5)
            dock = ribbon("FoamCAD_Hole")
            fields = dock._foamcad_fields
            fields["hole_type"][0].setCurrentText("Counterbore")
            fields["end_condition"][0].setCurrentText("Through All")
            fields["diameter"][0].setValue(6.0)
            fields["cbore_diameter"][0].setValue(11.0)
            fields["cbore_depth"][0].setValue(3.0)
            settle(0.3)
            enter(dock, "diameter")
            check("hole %d at %s: Enter commits a PartDesign Hole" % (k + 1, point),
                  wait_for(lambda: sum(o.TypeId == "PartDesign::Hole" for o in doc.Objects) == holes + 1, 120))
            settle(1.0)

        settle(1.5)
        body = doc.getObject("Body")
        shape = body.Shape
        problems = shape.check(True) if shape.isValid() else "isValid() is False"
        check("the Body is one valid solid, check(True) clean (%s)" % (problems or "ok"),
              len(shape.Solids) == 1 and shape.isValid() and not problems)
        check("19 faces, one per wall (%d)" % len(shape.Faces), len(shape.Faces) == 19)
        free = [e for e in shape.Edges if len(shape.ancestorsOfType(e, Part.Face)) < 2
                and not all(e.isSeam(f) for f in shape.ancestorsOfType(e, Part.Face))]
        check("no free edge, no gap (%d)" % len(free), not free and shape.Solids[0].Shells[0].isClosed())
        check("L_Surface is still hidden at the end", not surface.Visibility)
        visible_planar = [o.Name for o in doc.Objects if getattr(o, "Visibility", False)
                          and getattr(o, "SourceSketch", None) is not None]
        check("no sketch region is drawn in the solid (%s)" % visible_planar, not visible_planar)

        slots = edge_slots(body)
        seams = seam_numbers(shape)
        edges = len(shape.Edges)
        check("the Body's view: one line slot per edge (%s slots, %d edges)" % (slots and slots[0], edges),
              slots is not None and slots[0] == edges)
        check("the Body's view: the %d seam edges are not drawn, the other %d are (%s drawn)"
              % (len(seams), edges - len(seams), slots and len(slots[1])),
              slots is not None and seams and slots[1] == set(range(1, edges + 1)) - seams)
        check("the Body's view: one face part per face (%s)" % (slots and slots[2]),
              slots is not None and slots[2] == len(shape.Faces))
        shot("bug4102-after-holes.png")
        view = FoamGui.activeDocument().activeView()
        view.viewIsometric()
        view.fitAll()
        from pivy import coin  # noqa: PLC0415

        camera = view.getCameraNode()  # centred on the hole on the seam plane, (30, 0, 10)
        direction = camera.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
        focal = camera.position.getValue() + direction * camera.focalDistance.getValue()
        camera.position.setValue(camera.position.getValue() + (coin.SbVec3f(30, 0, 10) - focal))
        camera.scaleHeight(0.3)
        settle(0.8)
        view.saveImage(str(out / "bug4102-hole-on-seam-closeup.png"), 1200, 900, "Current")

        surface.Visibility = True  # a model saved before the fix
        path = str(folder / "bug4102_old.foamcad")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = None
        settle(1.0)
        from Gui import open_session  # noqa: PLC0415

        def by_path():
            return next((d for d in FoamApp.listDocuments().values()
                         if os.path.normcase(d.FileName) == os.path.normcase(path)), None)

        check("File > Open takes the saved model (the stepped open Std_Open uses)", open_session.open_from_gui(path))
        check("the saved model reopens", wait_for(
            lambda: by_path() is not None and open_session.request_state(path) != "pending", 120))
        settle(1.5)
        reopened = by_path()
        region = reopened.getObject("L_Surface") if reopened is not None else None
        check("reopened, the consumed L_Surface is hidden (%s)" % (region and region.Visibility),
              region is not None and not region.Visibility)
        check("hiding it on open does not mark the model modified", reopened is not None and not reopened.isTouched()
              and not FoamGui.getDocument(reopened.Name).Modified)

        fresh = FoamApp.newDocument("Bug4102Unused")
        FoamApp.setActiveDocument(fresh.Name)
        FoamGui.setActiveDocument(fresh.Name)
        loose = fresh.addObject("Sketcher::SketchObject", "Free")
        for a, b in zip(PROFILE, PROFILE[1:] + PROFILE[:1]):
            loose.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        fresh.recompute()
        FoamGui.getDocument(fresh.Name).setEdit("Free")
        settle(1.5)
        click_close()
        wait_for(lambda: fresh.getObject("Free_Surface") is not None, 60)
        settle(1.0)
        free_region = fresh.getObject("Free_Surface")
        check("a sketch region nobody uses stays shown (Draw's pull target)",
              free_region is not None and free_region.Visibility)
        FoamApp.closeDocument(fresh.Name)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        d = find_dock()
        if d is not None and hasattr(d, "_foamcad_close"):
            try:
                d._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        for target in (doc, reopened):
            try:
                if target is not None:
                    FoamApp.closeDocument(target.Name)
            except Exception:  # noqa: BLE001 - already closed
                pass
    print("BUG-4102 REVOLVE SEAM GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug4102_revolve_seam_gui_check"):
    sys.exit(main())
