# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: B1 solid-feature suite, driven through the panels.

Each tool (Dome, Thread, Scale, Rib, Split Line, Wrap, Boundary Boss) is opened from its Design > Features
ribbon button on a real selection at its default values unless a line says otherwise; the geometry is measured
against closed forms. Per tool: the panel and its advanced drawer exist, Preview plans and commits nothing, Esc
leaves the model and undo stack alone, Done commits one undo step.

Tolerances: analytic volumes to 1e-6 relative; thread to 4% of the Pappus estimate (the groove is clipped at the
ends); B-spline scale volume to 1e-5; the bracket rib to 1e-4.
"""
from job_wait import resolve, wait_idle  # noqa: E402
import math
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from foamcad.cad.volume import volume as precise_volume

    V = FoamApp.Vector
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def close(a, b, rel):
        return abs(a - b) <= rel * max(abs(b), 1e-12)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def find_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def dock_open():
        d = find_dock()
        return d is not None and d.isVisible()

    def close_dock():
        d = find_dock()
        if d is not None and hasattr(d, "_foamcad_close"):
            d._foamcad_close()
            settle(0.3)

    def visible(dock, name):
        return dock._foamcad_fields[name][0].isVisibleTo(dock.widget())

    def select(doc, *refs):
        FoamGui.Selection.clearSelection()
        for ref in refs:
            if isinstance(ref, tuple):
                FoamGui.Selection.addSelection(doc.Name, ref[0], ref[1])
            else:
                FoamGui.Selection.addSelection(doc.getObject(ref))
        settle(0.5)

    def open_tool(action):
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action)
        check("%s: the ribbon button exists and is enabled" % action, button is not None and button.isEnabled())
        button.click()
        settle()
        dock = find_dock()
        check("%s: the Options dock opens" % action, dock is not None and dock.isVisible())
        return dock

    def made_of(doc, result):
        return doc.getObject(result.created[-1].identifier) if result is not None and result.created else None

    def artifact(result, kind):
        for item in getattr(result, "artifacts", ()):
            if item.kind == kind:
                return item.payload
        return None

    def esc_closes(dock, widget):
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
        settle(0.8)
        if dock_open():
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
            settle(0.8)
        return not dock_open()

    def face_of(obj, kind, **centre):
        for i, f in enumerate(obj.Shape.Faces, 1):
            if type(f.Surface).__name__ != kind:
                continue
            if all(abs(getattr(f.CenterOfMass, axis) - value) < 1e-6 for axis, value in centre.items()):
                return "Face%d" % i
        raise RuntimeError("no %s face at %s" % (kind, centre))

    def tool_cycle(label, action, obj_names, picks, fields_set, advanced):
        """Open, check the drawer, preview, Esc, reopen, set, Done: returns (dock-less) result and undo delta."""
        doc = FoamApp.ActiveDocument
        select(doc, *picks)
        dock = open_tool(action)
        fields = dock._foamcad_fields
        check("%s: the advanced drawer holds %s" % (label, sorted(advanced)),
              set(advanced) <= set(fields) and not all(visible(dock, n) for n in advanced))
        for name, value in fields_set.items():
            widget = fields[name][0]
            if hasattr(widget, "setCurrentText"):
                widget.setCurrentText(value)
            elif hasattr(widget, "setChecked"):
                widget.setChecked(value)
            elif hasattr(widget, "setText"):
                widget.setText(value)
            else:
                widget.setValue(value)
        settle(0.3)
        objects_before = len(doc.Objects)
        undo_before = len(doc.UndoNames)
        planned = dock._foamcad_preview()
        # A slow preview (the thread's helical sweep) hands over to the background job and says so; the
        # model must stay unchanged either way.
        check("%s: Preview plans (%s)" % (label, planned.message[:80] if planned is not None else None),
              planned is not None and (str(planned.status.value) == "PLANNED" or "in background" in planned.message))
        settle(1.5)
        check("%s: Preview commits nothing" % label, len(doc.Objects) == objects_before)
        anchor = next(iter(fields.values()))[0]
        check("%s: Esc closes the tool" % label, esc_closes(dock, anchor))
        check("%s: Esc leaves the model and undo stack alone" % label,
              len(doc.Objects) == objects_before and len(doc.UndoNames) == undo_before)
        select(doc, *picks)
        dock = open_tool(action)
        for name, value in fields_set.items():
            widget = dock._foamcad_fields[name][0]
            if hasattr(widget, "setCurrentText"):
                widget.setCurrentText(value)
            elif hasattr(widget, "setChecked"):
                widget.setChecked(value)
            elif hasattr(widget, "setText"):
                widget.setText(value)
            else:
                widget.setValue(value)
        settle(0.3)
        result = resolve(dock._foamcad_apply())
        settle(0.6)
        check("%s: Done commits (%s)" % (label, result.message[:100] if result is not None else None),
              result is not None and result.succeeded)
        check("%s: one undo step (%d -> %d)" % (label, undo_before, len(doc.UndoNames)),
              len(doc.UndoNames) == undo_before + 1)
        return result

    docs = []

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        docs.append(doc.Name)
        FoamGui.activeDocument().activeView().viewAxonometric()
        return doc

    try:
        # ------------------------------------------------------------------ Dome
        doc = new_doc("B1Dome")
        rod = doc.addObject("Part::Cylinder", "Rod")
        rod.Radius, rod.Height = 10.0, 20.0
        doc.recompute()
        v0 = rod.Shape.Volume
        top = face_of(rod, "Plane", z=20.0)
        result = tool_cycle("Dome", "FoamCAD_Dome", ["Rod"], [("Rod", top)], {"height": 5.0},
                            ["elliptical", "continuous", "name"])
        made = made_of(doc, result)
        cap = math.pi * 5 * (3 * 100 + 25) / 6
        check("Dome: valid solid, added %.4f mm3 = spherical cap %.4f (1e-6)" % (
            made.Shape.Volume - v0 if made else -1, cap),
              made is not None and made.Shape.isValid() and close(made.Shape.Volume - v0, cap, 1e-6))
        check("Dome: the apex is at z = 25",
              made is not None and abs(made.Shape.optimalBoundingBox(False, False).ZMax - 25.0) < 1e-6)
        doc.undo()
        doc.recompute()
        check("Dome: undo restores the rod", doc.getObject("Rod") is not None and
              close(doc.getObject("Rod").Shape.Volume, v0, 1e-9) and len(doc.Objects) == 1)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Thread
        doc = new_doc("B1Thread")
        rod = doc.addObject("Part::Cylinder", "Rod")
        rod.Radius, rod.Height = 4.0, 30.0
        doc.recompute()
        v0 = rod.Shape.Volume
        side = face_of(rod, "Cylinder")
        result = tool_cycle("Thread", "FoamCAD_Thread", ["Rod"], [("Rod", side)], {"size": "M8", "length": 15.0},
                            ["pitch", "from_end", "name"])
        made = made_of(doc, result)
        P = 1.25
        h = 0.6134 * P
        width = 7 * P / 8
        root = width - 2 * h * math.tan(math.radians(30))
        area = (width + root) / 2 * h
        rc = 4 - h * (width + 2 * root) / (3 * (width + root))
        expect = area * 2 * math.pi * rc * (15 / P)
        removed = v0 - made.Shape.Volume if made else -1
        check("Thread: removed %.3f mm3 vs Pappus %.3f (4%%)" % (removed, expect),
              made is not None and made.Shape.isValid() and abs(removed - expect) / expect < 0.04)
        check("Thread: a thread_report is returned", artifact(result, "thread_report") is not None)
        doc.undo()
        doc.recompute()
        select(doc, ("Rod", side))
        dock = open_tool("FoamCAD_Thread")
        dock._foamcad_fields["cosmetic"][0].setChecked(True)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.5)
        rod = doc.getObject("Rod")
        report = artifact(result, "thread_report")
        check("Thread: cosmetic changes no geometry and records the thread (%s)" % (
            list(getattr(rod, "CosmeticThreads", ()))[:1],),
              result is not None and result.succeeded and close(rod.Shape.Volume, v0, 1e-9) and len(doc.Objects) == 1
              and report is not None and report["cosmetic"] is True and bool(getattr(rod, "CosmeticThreads", None)))
        check("Thread: the cosmetic thread is one undo step", len(doc.UndoNames) == undo_before + 1)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Scale
        doc = new_doc("B1Scale")
        slab = doc.addObject("Part::Box", "Slab")
        slab.Length, slab.Width, slab.Height = 20.0, 30.0, 40.0
        doc.recompute()
        v0 = slab.Shape.Volume
        result = tool_cycle("Scale", "FoamCAD_Scale", ["Slab"], ["Slab"], {"factor": 2.0},
                            ["copy", "name"])  # BUG-3723: About is in view
        made = made_of(doc, result)
        check("Scale: uniform x2 gives %.3f mm3 = 8 x %.3f (1e-6)" % (made.Shape.Volume if made else -1, v0),
              made is not None and close(made.Shape.Volume, 8 * v0, 1e-6))
        doc.undo()
        doc.recompute()
        select(doc, "Slab")
        dock = open_tool("FoamCAD_Scale")
        dock._foamcad_fields["factors"][0].setText("1, 2, 3")
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.5)
        made = made_of(doc, result)
        check("Scale: per axis 1,2,3 gives 6 x volume (1e-5)",
              result is not None and result.succeeded and made is not None and
              close(precise_volume(made.Shape), 6 * v0, 1e-5))
        check("Scale: one undo step", len(doc.UndoNames) == undo_before + 1)
        doc.undo()
        doc.recompute()
        select(doc, "Slab")
        dock = open_tool("FoamCAD_Scale")
        dock._foamcad_fields["factors"][0].setText("1, 2")
        undo_before = len(doc.UndoNames)
        objects_before = len(doc.Objects)
        try:
            dock._foamcad_apply()
            wait_idle()
        except Exception:  # noqa: BLE001 - the panel refuses and reports; the model must stay put
            pass
        settle(0.4)
        check("Scale: two factors are refused and nothing changes",
              len(doc.Objects) == objects_before and len(doc.UndoNames) == undo_before)
        close_dock()
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Rib
        doc = new_doc("B1Rib")
        outline = [V(0, 0, 0), V(0, 60, 0), V(0, 60, 10), V(0, 10, 10), V(0, 10, 60), V(0, 0, 60), V(0, 0, 0)]
        bracket = doc.addObject("Part::Feature", "Bracket")
        bracket.Shape = Part.Face(Part.makePolygon(outline)).extrude(V(100, 0, 0))
        sketch = doc.addObject("Sketcher::SketchObject", "RibSk")
        sketch.Placement = FoamApp.Placement(V(50, 0, 0), FoamApp.Rotation(V(1, 1, 1), 120))
        sketch.addGeometry(Part.LineSegment(V(40, 10, 0), V(10, 40, 0)), False)
        doc.recompute()
        v0 = bracket.Shape.Volume
        result = tool_cycle("Rib", "FoamCAD_Rib", ["Bracket", "RibSk"], ["Bracket", "RibSk"], {"thickness": 6.0},
                            ["draft", "extend", "flip", "name"])
        made = made_of(doc, result)
        gain = made.Shape.Volume - v0 if made else -1
        check("Rib: the gusset adds %.4f mm3 = 1/2 x 30 x 30 x 6 = 2700 (1e-4)" % gain,
              made is not None and made.Shape.isValid() and close(gain, 2700.0, 1e-4))
        check("Rib: the web spans x = 47..53",
              made is not None and made.Shape.isInside(V(52.9, 22, 22), 1e-6, True) and
              made.Shape.isInside(V(47.1, 22, 22), 1e-6, True) and not made.Shape.isInside(V(56, 22, 22), 1e-6, True))
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Split Line
        doc = new_doc("B1Split")
        rod = doc.addObject("Part::Cylinder", "Rod")
        rod.Radius, rod.Height = 5.0, 30.0
        doc.recompute()
        v0 = rod.Shape.Volume
        faces0 = len(rod.Shape.Faces)
        result = tool_cycle("Split Line", "FoamCAD_SplitLine", ["Rod"], ["Rod"],
                            {"mode": "silhouette", "direction": "X"}, ["through", "faces", "name"])
        made = made_of(doc, result)
        check("Split Line: the faces grow from %d to %d and the volume stays (1e-9)" % (
            faces0, len(made.Shape.Faces) if made else -1),
              made is not None and len(made.Shape.Faces) > faces0 and close(made.Shape.Volume, v0, 1e-9))
        report = artifact(result, "split_line_report")
        check("Split Line: two 30 mm lines are reported (%s)" % (report and report.get("total_length_mm")),
              report is not None and abs(report["total_length_mm"] - 60.0) < 1e-4)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Wrap
        doc = new_doc("B1Wrap")
        rod = doc.addObject("Part::Cylinder", "Rod")
        rod.Radius, rod.Height = 10.0, 30.0
        patch = doc.addObject("Sketcher::SketchObject", "Patch")
        patch.Placement = FoamApp.Placement(V(0, -30, 0), FoamApp.Rotation(V(1, 0, 0), 90))
        pts = [(-3, 5), (3, 5), (3, 15), (-3, 15)]
        for i in range(4):
            a, b = pts[i], pts[(i + 1) % 4]
            patch.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        doc.recompute()
        v0 = rod.Shape.Volume
        side = face_of(rod, "Cylinder")
        result = tool_cycle("Wrap", "FoamCAD_Wrap", ["Rod", "Patch"], [("Rod", side), "Patch"],
                            {"mode": "emboss", "depth": 1.5}, ["angle", "name"])
        made = made_of(doc, result)
        added = made.Shape.Volume - v0 if made else -1
        check("Wrap: emboss adds %.5f mm3 = 96.75 (1e-6)" % added,
              made is not None and made.Shape.isValid() and close(added, 0.6 * 10 * (11.5 ** 2 - 10 ** 2) / 2, 1e-6))
        report = artifact(result, "wrap_report")
        check("Wrap: the fit error is within 1e-4 mm (%s)" % (report and report.get("max_wrap_error_mm")),
              report is not None and report["max_wrap_error_mm"] < 1e-4)
        # W7-X35: a tool stays armed after its commit (D9 contract C14); the next ribbon click on the same tool
        # toggles it off, so the reopen below found no dock. Close it first, as a user would.
        print("  Wrap tool still open after its commit: %s" % dock_open(), flush=True)
        close_dock()
        doc.undo()
        doc.recompute()
        select(doc, ("Rod", side), "Patch")
        dock = open_tool("FoamCAD_Wrap")
        dock._foamcad_fields["mode"][0].setCurrentText("scribe")
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.5)
        made = made_of(doc, result)
        check("Wrap: scribe splits the face and keeps the volume (1e-9)",
              result is not None and result.succeeded and made is not None and
              len(made.Shape.Faces) > len(rod.Shape.Faces) and close(made.Shape.Volume, v0, 1e-9))
        check("Wrap: scribe is one undo step", len(doc.UndoNames) == undo_before + 1)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Boundary Boss
        doc = new_doc("B1Boundary")
        for name, half, z in (("S0", 5, 0), ("S1", 3, 10)):
            sk = doc.addObject("Sketcher::SketchObject", name)
            sk.Placement = FoamApp.Placement(V(0, 0, z), FoamApp.Rotation())
            corners = [(-half, -half), (half, -half), (half, half), (-half, half)]
            for i in range(4):
                a, b = corners[i], corners[(i + 1) % 4]
                sk.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        doc.recompute()
        result = tool_cycle("Boundary Boss", "FoamCAD_BoundaryBoss", ["S0", "S1"], ["S0", "S1"], {"result": "base"},
                            ["target", "guides", "guide_tolerance", "name"])
        made = made_of(doc, result)
        frustum = 10.0 / 3.0 * (100 + 36 + 60)
        check("Boundary Boss: the loft is a frustum, %.4f mm3 = %.4f (1e-6)" % (
            made.Shape.Volume if made else -1, frustum),
              made is not None and made.Shape.isValid() and close(made.Shape.Volume, frustum, 1e-6))
        FoamApp.closeDocument(doc.Name)

        shots = Path(FoamApp.getUserAppDataDir()) / "evidence"
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-b1-solid-features.png"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            close_dock()
        except Exception:  # noqa: BLE001
            pass
        for name in docs:
            try:
                if FoamApp.getDocument(name):
                    FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001 - already closed
                pass
    print("B1 SOLID FEATURES GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "b1_features_gui_check"):
    sys.exit(main())
