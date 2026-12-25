# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: B2 sweep / loft / fillet suite, driven through the panels.

Everything is opened from the ribbon button on a real selection and set up at its default values
unless a line says otherwise.

Fillet: the panel offers Constant / Variable / Chordal width / Full round, the Radius rows and
Stations tables (the text fields behind them stay hidden), Propagate and Method; the Stations table
and its in-canvas chips follow each other; Esc leaves the model alone; Enter / Done commits one undo
step; rows give different radii in one blend, chordal width follows the closed form, a full round of a
thin plate's top face is a valid solid.

Sweep: the panel offers a guide slot, a cut body slot, profile placement, thin wall and merge faces; a
guide curve scales the profile (frustum volume), thin makes a tube wall, one undo step each.

Loft: a Normal interior section crosses its plane square (seam angle reported), a centreline sweeps
the sections, thin lofts a conical wall, seam vertices and a cut body are slots of the panel.
"""
from job_wait import preview_result, resolve, wait_idle  # noqa: E402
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
    from Gui import preview as preview_module
    from foamcad.scene.model import is_scene_object

    V = FoamApp.Vector
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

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

    def open_tool(label):
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_" + label)
        check("%s: the ribbon button exists and is enabled" % label, button is not None and button.isEnabled())
        button.click()
        settle()
        dock = find_dock()
        check("%s: the Options dock opens" % label, dock is not None and dock.isVisible())
        return dock

    def feature(doc, name, shape):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
        return obj

    def model_objects(doc):
        """The objects but the scene, lights and grid a new document gets by itself (PLAN-028 PF01)."""
        return [o.Name for o in doc.Objects if not is_scene_object(o)]

    def polygon(half, z, centre=(0.0, 0.0)):
        c = [V(centre[0] + x, centre[1] + y, z) for x, y in ((-half, -half), (half, -half), (half, half), (-half, half))]
        return Part.makePolygon(c + [c[0]])

    def circle(r, z):
        return Part.Wire(Part.makeCircle(r, V(0, 0, z), V(0, 0, 1)))

    def line(a, b):
        return Part.makePolygon([V(*a), V(*b)])

    def frustum(h, a1, a2):
        return h / 3.0 * (a1 + a2 + math.sqrt(a1 * a2))

    def artifact(result, kind):
        for item in getattr(result, "artifacts", ()):
            if item.kind == kind:
                return item.payload
        return None

    def made_of(doc, result):
        return doc.getObject(result.created[-1].identifier) if result is not None and result.created else None

    def esc_closes(dock, widget):
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
        settle(0.8)
        if dock_open():
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
            settle(0.8)
        return not dock_open()

    CORNER = 1.0 - math.pi / 4.0
    docs = []

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        docs.append(doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle()
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        return doc

    def box(doc, name, l, w, h):
        b = doc.addObject("Part::Box", name)
        b.Length, b.Width, b.Height = l, w, h
        doc.recompute()
        return b

    def vertical_edges(b):
        return [i for i, e in enumerate(b.Shape.Edges, 1)
                if abs(e.Vertexes[0].Point.z - e.Vertexes[-1].Point.z) > 1e-6]

    try:
        # ============================================================ Fillet
        doc = new_doc("B2FilletGUI")
        block = box(doc, "Block", 40, 30, 20)
        base = block.Shape.Volume
        verticals = vertical_edges(block)
        select(doc, ("Block", "Edge%d" % verticals[0]))
        dock = open_tool("Fillet")
        fields = dock._foamcad_fields
        check("Fillet: panel fields %s" % sorted(fields),
              {"radius_mode", "radius", "radius_start", "radius_end", "width", "stations", "radius_rows",
               "propagate", "method"} <= set(fields))
        modes = [fields["radius_mode"][0].itemText(i) for i in range(fields["radius_mode"][0].count())]
        # E4 added Conic / Face fillet / Hold line after the four B2 modes
        check("Fillet: Radius offers %s" % modes, modes[:4] == ["Constant", "Variable", "Chordal width", "Full round"])
        check("Fillet: defaults are Constant, propagate on, Edge method",
              fields["radius_mode"][0].currentText() == "Constant" and fields["propagate"][0].isChecked()
              and fields["method"][0].currentText() == "Edge")
        rows_table = dock.findChild(QtWidgets.QTableWidget, "FoamCADFilletRows")
        stations_table = dock.findChild(QtWidgets.QTableWidget, "FoamCADFilletStations")
        check("Fillet: the Radius rows and Stations tables are in the panel",
              rows_table is not None and stations_table is not None)
        check("Fillet: Constant shows the rows table and Radius, not the stations table or the text boxes",
              rows_table.isVisibleTo(dock.widget()) and not stations_table.isVisibleTo(dock.widget())
              and visible(dock, "radius") and not visible(dock, "stations") and not visible(dock, "radius_rows"))
        fields["radius_mode"][0].setCurrentText("Variable")
        settle(0.3)
        check("Fillet: Variable shows Start / End and the Stations table, hides Radius",
              stations_table.isVisibleTo(dock.widget()) and not rows_table.isVisibleTo(dock.widget())
              and visible(dock, "radius_start") and visible(dock, "radius_end") and not visible(dock, "radius"))
        tables = dock._foamcad_fillet[0]
        add = dock.findChild(QtWidgets.QToolButton, "FoamCADFilletStationsAdd")
        add.click()
        settle(0.4)
        check("Fillet: Add makes a station row and the text field follows (%r)" % fields["stations"][0].text(),
              stations_table.rowCount() == 1 and fields["stations"][0].text().startswith("0.5:"))
        stations_table.cellWidget(0, 1).setValue(8.0)
        stations_table.cellWidget(0, 0).setValue(0.4)
        settle(0.4)
        check("Fillet: editing the table rewrites the text (%r)" % fields["stations"][0].text(),
              fields["stations"][0].text() == "0.4:8")
        chips = tables.chips.chips if tables.chips is not None else {}
        check("Fillet: in-canvas chips for Start, End and the station (%s)" % sorted(chips),
              {"start", "end", "station0"} <= set(chips))
        undo_before = len(doc.UndoNames)
        result = preview_result(dock)
        check("Fillet: the Variable preview plans", result is not None and str(result.status.value) == "PLANNED")
        check("Fillet: preview commits nothing (%s)" % model_objects(doc), len(model_objects(doc)) == 1 and abs(block.Shape.Volume - base) < 1e-9)
        check("Fillet: Esc closes the tool", esc_closes(dock, fields["radius_start"][0]))
        check("Fillet: Esc leaves the model and undo stack alone",
              len(model_objects(doc)) == 1 and len(doc.UndoNames) == undo_before)

        select(doc, ("Block", "Edge%d" % verticals[0]))
        dock = open_tool("Fillet")
        fields = dock._foamcad_fields
        fields["radius_mode"][0].setCurrentText("Variable")
        fields["radius_start"][0].setValue(3.0)
        fields["radius_end"][0].setValue(3.0)
        fields["stations"][0].setText("0.25:8")
        settle(0.3)
        st = dock.findChild(QtWidgets.QTableWidget, "FoamCADFilletStations")
        check("Fillet: typing the text rebuilds the Stations table (rows %d)" % st.rowCount(),
              st.rowCount() == 1 and abs(st.cellWidget(0, 0).value() - 0.25) < 1e-9
              and abs(st.cellWidget(0, 1).value() - 8.0) < 1e-9)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.5)
        made = made_of(doc, result)
        check("Fillet: Done commits the variable fillet", result is not None and result.succeeded)
        check("Fillet: it keeps its stations (%s)" % (list(made.StationAt) if made is not None else None),
              made is not None and list(made.StationAt) == [0.0, 0.25, 1.0] and made.Shape.isValid())
        check("Fillet: one undo step (%d -> %d)" % (undo_before, len(doc.UndoNames)),
              len(doc.UndoNames) == undo_before + 1)
        doc.undo()
        doc.recompute()
        settle(0.3)

        # Radius rows: two corners, different radii, one blend.
        far = [i for i in verticals if i != verticals[0]]
        pair = [verticals[0]] + [i for i in far if abs(block.Shape.Edges[i - 1].BoundBox.XMin
                                                      - block.Shape.Edges[verticals[0] - 1].BoundBox.XMin) > 1
                                 and abs(block.Shape.Edges[i - 1].BoundBox.YMin
                                         - block.Shape.Edges[verticals[0] - 1].BoundBox.YMin) > 1][:1]
        select(doc, *[("Block", "Edge%d" % i) for i in pair])
        dock = open_tool("Fillet")
        fields = dock._foamcad_fields
        rows_table = dock.findChild(QtWidgets.QTableWidget, "FoamCADFilletRows")
        add = dock.findChild(QtWidgets.QToolButton, "FoamCADFilletRowsAdd")
        add.click()
        add.click()
        settle(0.3)
        check("Fillet: Add makes radius rows seeded with the picked edges (%d rows, %r)"
              % (rows_table.rowCount(), rows_table.item(0, 0).text() if rows_table.rowCount() else None),
              rows_table.rowCount() == 2 and rows_table.item(0, 0).text() == ", ".join(str(i) for i in pair))
        rows_table.item(0, 0).setText(str(pair[0]))
        rows_table.item(1, 0).setText(str(pair[1]))
        rows_table.cellWidget(0, 1).setValue(3.0)
        rows_table.cellWidget(1, 1).setValue(5.0)
        settle(0.4)
        check("Fillet: the rows text is %r" % fields["radius_rows"][0].text(),
              fields["radius_rows"][0].text() == "%d:3; %d:5" % (pair[0], pair[1]))
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.5)
        made = made_of(doc, result)
        expected = base - 20 * CORNER * (9 + 25)
        check("Fillet: rows commit (%s)" % (result.message if result else None), result is not None and result.succeeded)
        check("Fillet: volume %.2f vs closed form %.2f" % (made.Shape.Volume if made is not None else -1, expected),
              made is not None and abs(made.Shape.Volume - expected) < expected * 2e-4 and made.Shape.isValid())
        check("Fillet: one undo step", len(doc.UndoNames) == undo_before + 1)
        doc.undo()
        doc.recompute()
        settle(0.3)

        # Chordal width.
        select(doc, ("Block", "Edge%d" % verticals[0]))
        dock = open_tool("Fillet")
        fields = dock._foamcad_fields
        fields["radius_mode"][0].setCurrentText("Chordal width")
        settle(0.3)
        check("Fillet: Chordal width shows Width only", visible(dock, "width") and not visible(dock, "radius"))
        fields["width"][0].setValue(4.0)
        result = resolve(dock._foamcad_apply())
        settle(0.5)
        made = made_of(doc, result)
        r = 4 / (2 * math.sin(math.radians(45)))
        expected = base - 20 * CORNER * r * r
        check("Fillet: chordal width 4 -> volume %.2f vs %.2f" % (made.Shape.Volume if made is not None else -1, expected),
              made is not None and abs(made.Shape.Volume - expected) < expected * 2e-4)
        doc.undo()
        doc.recompute()
        settle(0.3)
        FoamApp.closeDocument(doc.Name)

        # Full round of a thin plate's top face.
        doc = new_doc("B2FullRoundGUI")
        plate = box(doc, "Plate", 40, 6, 20)
        faces = plate.Shape.Faces

        def face_with(axis, value):
            return next(i for i, f in enumerate(faces, 1) if abs(getattr(f.CenterOfMass, axis) - value) < 1e-6
                        and abs(abs(f.normalAt(0, 0).getattr(axis) if False else
                                    getattr(f.normalAt(0, 0), axis)) - 1) < 1e-9)

        top, left, right = face_with("z", 20), face_with("y", 0), face_with("y", 6)
        select(doc, ("Plate", "Face%d" % top), ("Plate", "Face%d" % left), ("Plate", "Face%d" % right))
        dock = open_tool("Fillet")
        fields = dock._foamcad_fields
        # BUG-3614: picked faces open at Constant (their edges at one radius); Full round is a choice they go with
        check("Fillet: three picked faces open on Constant (%s)" % fields["radius_mode"][0].currentText(),
              fields["radius_mode"][0].currentText() == "Constant")
        fields["radius_mode"][0].setCurrentText("Full round")
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.6)
        made = made_of(doc, result)
        info = artifact(result, "fillet_suite") if result is not None else None
        expected = 40 * 6 * 20 - 2 * 40 * 9 * CORNER
        check("Fillet: full round commits (%s)" % (result.message if result else None),
              result is not None and result.succeeded)
        check("Fillet: valid solid, volume %.1f vs %.1f, strip %s mm"
              % (made.Shape.Volume if made is not None else -1, expected,
                 info["full_round"]["strip_mm"] if info and "full_round" in info else None),
              made is not None and made.Shape.isValid() and len(made.Shape.Solids) == 1
              and abs(made.Shape.Volume - expected) < expected * 2e-3)
        check("Fillet: one undo step", len(doc.UndoNames) == undo_before + 1)
        FoamApp.closeDocument(doc.Name)

        # ============================================================ Sweep
        doc = new_doc("B2SweepGUI")
        feature(doc, "Profile", polygon(5, 0))
        feature(doc, "Path", line((0, 0, 0), (0, 0, 100)))
        feature(doc, "Guide", line((5, 0, 0), (10, 0, 100)))
        select(doc, "Profile", "Path")
        dock = open_tool("Sweep")
        fields = dock._foamcad_fields
        model = dock._foamcad_picks[0]
        check("Sweep: panel offers %s" % sorted(fields),
              {"orientation", "thin", "thin_wall", "thin_side", "merge_faces", "tolerance"} <= set(fields))
        check("Sweep: the picks list has Guide curve and Cut from body slots",
              {"guide", "cut_from"} <= {slot.key for slot in model.slots})
        check("Sweep: defaults are As drawn, thin off, merge off",
              fields["orientation"][0].currentText() == "As drawn" and not fields["thin"][0].isChecked()
              and not fields["merge_faces"][0].isChecked())
        check("Sweep: the Wall thickness is hidden until Thin wall is ticked", not visible(dock, "thin_wall"))
        fields["thin"][0].setChecked(True)
        settle(0.3)
        dock._foamcad_groups["Advanced"][0].setChecked(True)  # the side lives in the Advanced drawer
        settle(0.3)
        check("Sweep: ticking Thin wall shows the thickness and side", visible(dock, "thin_wall") and visible(dock, "thin_side"))
        fields["thin"][0].setChecked(False)
        check("Sweep: a guide lands in the Guide curve list", model.add_to("guide", "Guide") == "guide")
        settle(0.3)
        undo_before = len(doc.UndoNames)
        dock._foamcad_request_preview()
        check("Sweep: the guided preview draws", wait_for(lambda: preview_module._OVERLAY[0] is not None, 60))
        check("Sweep: preview creates nothing (%s)" % model_objects(doc), len(model_objects(doc)) == 3)
        check("Sweep: Esc closes the tool", esc_closes(dock, fields["tolerance"][0]))
        check("Sweep: Esc leaves the model and undo stack alone",
              len(model_objects(doc)) == 3 and len(doc.UndoNames) == undo_before and preview_module._OVERLAY[0] is None)
        select(doc, "Profile", "Path")
        dock = open_tool("Sweep")
        dock._foamcad_picks[0].add_to("guide", "Guide")
        settle(0.3)
        result = resolve(dock._foamcad_apply())
        settle(0.8)
        made = made_of(doc, result)
        expected = frustum(100, 100.0, 400.0)
        rep = artifact(result, "sweep_ext") if result is not None else None
        check("Sweep: the guided sweep commits (%s)" % (result.message if result else None),
              result is not None and result.succeeded)
        check("Sweep: volume %.1f vs frustum %.1f, guide deviation %s mm"
              % (made.Shape.Volume if made is not None else -1, expected,
                 rep["guide"]["guide_deviation_mm"] if rep else None),
              made is not None and made.Shape.isValid() and abs(made.Shape.Volume - expected) < expected * 3e-3
              and rep is not None and rep["guide"]["guide_deviation_mm"] < 0.01)
        check("Sweep: one undo step (%d -> %d)" % (undo_before, len(doc.UndoNames)),
              len(doc.UndoNames) == undo_before + 1)
        doc.undo()
        doc.recompute()
        settle(0.3)

        feature(doc, "Ring", circle(3, 0))
        feature(doc, "Axis", line((0, 0, 0), (0, 0, 50)))
        select(doc, "Ring", "Axis")
        dock = open_tool("Sweep")
        fields = dock._foamcad_fields
        fields["thin"][0].setChecked(True)
        fields["thin_wall"][0].setValue(1.0)
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.8)
        made = made_of(doc, result)
        expected = math.pi * (3.5 ** 2 - 2.5 ** 2) * 50
        check("Sweep: thin wall commits and is a tube (volume %.1f vs %.1f)"
              % (made.Shape.Volume if made is not None else -1, expected),
              result is not None and result.succeeded and made is not None and made.Shape.isValid()
              and abs(made.Shape.Volume - expected) < expected * 3e-3)
        check("Sweep: one undo step", len(doc.UndoNames) == undo_before + 1)
        FoamApp.closeDocument(doc.Name)

        # ============================================================= Loft
        doc = new_doc("B2LoftGUI")
        for name, r, z in (("S1", 5, 0), ("S2", 10, 50), ("S3", 5, 100)):
            feature(doc, name, circle(r, z))
        select(doc, "S1", "S2", "S3")
        dock = open_tool("Loft")
        fields = dock._foamcad_fields
        model = dock._foamcad_picks[0]
        check("Loft: panel offers %s" % sorted(fields),
              {"thin", "thin_wall", "thin_side", "merge_faces", "interior_weight"} <= set(fields))
        check("Loft: slots %s" % [s.key for s in model.slots],
              {"centerline", "seams", "cut_from", "guides"} <= {s.key for s in model.slots})
        check("Loft: the Sections list rows carry an interior choice, default Free",
              [row.get("interior") for row in model.rows["sections"]] == ["Free", "Free", "Free"])
        check("Loft: Interior weight is hidden until a section is Normal", not visible(dock, "interior_weight"))
        model.rows["sections"][1]["interior"] = "Normal"
        dock._foamcad_request_preview()
        check("Loft: the interior-tangent preview draws", wait_for(lambda: preview_module._OVERLAY[0] is not None, 90))
        undo_before = len(doc.UndoNames)
        check("Loft: Esc closes the tool", esc_closes(dock, fields["fit_tolerance"][0]))
        check("Loft: Esc leaves the model and undo stack alone",
              len(model_objects(doc)) == 3 and len(doc.UndoNames) == undo_before and preview_module._OVERLAY[0] is None)
        select(doc, "S1", "S2", "S3")
        dock = open_tool("Loft")
        dock._foamcad_picks[0].rows["sections"][1]["interior"] = "Normal"
        field = dock._foamcad_fields["fit_tolerance"][0]
        field.setFocus()
        settle(0.3)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        wait_for(lambda: len(doc.Objects) > 3, 90)
        settle(1.0)
        made = doc.Objects[-1] if len(doc.Objects) > 3 else None
        check("Loft: Enter commits and closes the dock", made is not None and not dock_open())
        check("Loft: one undo step (%d -> %d)" % (undo_before, len(doc.UndoNames)),
              len(doc.UndoNames) == undo_before + 1)
        if made is not None:
            side = max(made.Shape.Faces, key=lambda f: f.Area)
            u, v = side.Surface.parameter(V(10, 0, 50))
            check("Loft: the interior section is crossed square (normal z %.4f at the middle ring)"
                  % side.normalAt(u, v).z, abs(side.normalAt(u, v).z) < 0.01 and made.Shape.isValid())
        doc.undo()
        doc.recompute()
        settle(0.3)

        feature(doc, "Spine", line((0, 0, 0), (0, 0, 100)))
        select(doc, "S1", "S2", "S3")
        dock = open_tool("Loft")
        dock._foamcad_picks[0].add_to("centerline", "Spine")
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(1.0)
        made = made_of(doc, result)
        check("Loft: a centreline commits (%s)" % (result.message if result else None),
              result is not None and result.succeeded and made is not None and made.Shape.isValid())
        check("Loft: it passes through the middle ring (7.9 inside, 10.6 outside at z=50)",
              made is not None and made.Shape.isInside(V(7.9, 0, 50), 1e-6, True)
              and not made.Shape.isInside(V(10.6, 0, 50), 1e-6, True))
        check("Loft: one undo step", len(doc.UndoNames) == undo_before + 1)
        doc.undo()
        doc.recompute()
        FoamApp.closeDocument(doc.Name)

        doc = new_doc("B2LoftThinGUI")
        feature(doc, "A", circle(5, 0))
        feature(doc, "B", circle(10, 40))
        select(doc, "A", "B")
        dock = open_tool("Loft")
        fields = dock._foamcad_fields
        fields["thin"][0].setChecked(True)
        fields["thin_wall"][0].setValue(1.0)
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(1.0)
        made = made_of(doc, result)
        outer = math.pi * 40 / 3 * (5.5 ** 2 + 5.5 * 10.5 + 10.5 ** 2)
        inner = math.pi * 40 / 3 * (4.5 ** 2 + 4.5 * 9.5 + 9.5 ** 2)
        check("Loft: thin lofts a conical wall (volume %.1f vs %.1f)"
              % (made.Shape.Volume if made is not None else -1, outer - inner),
              result is not None and result.succeeded and made is not None and made.Shape.isValid()
              and abs(made.Shape.Volume - (outer - inner)) < (outer - inner) * 6e-3)
        check("Loft: one undo step", len(doc.UndoNames) == undo_before + 1)
        FoamApp.closeDocument(doc.Name)

        doc = new_doc("B2LoftSeamCutGUI")
        blk = box(doc, "Block", 40, 40, 40)
        sa = feature(doc, "A", polygon(5, -5, (20, 20)))
        sb = feature(doc, "B", polygon(10, 45, (20, 20)))
        select(doc, "A", "B")
        dock = open_tool("Loft")
        model = dock._foamcad_picks[0]
        check("Loft: Cut from body takes a solid", model.add_to("cut_from", "Block") == "cut_from")
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(1.0)
        made = made_of(doc, result)
        removed = frustum(40, 11.0 ** 2, 19.0 ** 2)
        check("Loft: cut leaves the block minus the loft (volume %.1f vs %.1f)"
              % (made.Shape.Volume if made is not None else -1, 64000 - removed),
              result is not None and result.succeeded and made is not None
              and abs(made.Shape.Volume - (64000 - removed)) < removed * 3e-3)
        check("Loft: one undo step", len(doc.UndoNames) == undo_before + 1)
        doc.undo()
        doc.recompute()
        settle(0.3)

        select(doc, "A", "B")
        dock = open_tool("Loft")
        model = dock._foamcad_picks[0]
        b_pick = next(i for i, v in enumerate(sb.Shape.Vertexes, 1)
                      if abs(v.Point.x - 30) < 1e-9 and abs(v.Point.y - 10) < 1e-9)
        check("Loft: seam vertices land in the Seam vertices list",
              model.add_to("seams", "A.Vertex1") == "seams" and model.add_to("seams", "B.Vertex%d" % b_pick) == "seams")
        dock._foamcad_fields["fit_tolerance"][0].setValue(0.5)
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(1.5)
        made = made_of(doc, result)
        rep = artifact(result, "loft_conditions") if result is not None else None
        a_pt, b_pt = sa.Shape.Vertexes[0].Point, sb.Shape.Vertexes[b_pick - 1].Point
        joined = made is not None and any(
            len(e.Vertexes) == 2 and {(round(p.x, 6), round(p.y, 6), round(p.z, 6)) for p in (v.Point for v in e.Vertexes)}
            == {(round(a_pt.x, 6), round(a_pt.y, 6), round(a_pt.z, 6)), (round(b_pt.x, 6), round(b_pt.y, 6), round(b_pt.z, 6))}
            for e in made.Shape.Edges)
        check("Loft: the seamed loft commits (%s)" % (result.message if result else None),
              result is not None and result.succeeded and made is not None and made.Shape.isValid())
        check("Loft: its seam edge joins the two picked vertices (section fit %s mm)"
              % (rep["section_fit_mm"] if rep else None), joined)
        check("Loft: one undo step", len(doc.UndoNames) == undo_before + 1)
        FoamApp.closeDocument(doc.Name)

        shots = Path(FoamApp.getUserAppDataDir()) / "evidence"
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-b2-sweep-loft-fillet.png"))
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
    print("B2 SWEEP LOFT FILLET GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "b2_sweep_loft_fillet_gui_check"):
    sys.exit(main())
