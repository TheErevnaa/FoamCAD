# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: E4 (wave E) fillet / sweep / loft options, driven through the panels.

Fillet: the Radius choice offers Conic, Face fillet and Hold line; Conic shows Distance 1 / 2 and Rho
(not Radius), previews without committing, Esc leaves the model alone, Done commits one undo step with
the closed-form volume of a parabolic round (h * d1 * d2 / 6); two picked faces open on Face fillet and
round across a chamfer; an edge picked on another object opens Hold line with the curve filled in.

Sweep: the Guide curves list takes two guides; the two-guide sweep commits with the frustum volume.

Loft: a thin wall with a Normal interior section commits (it was refused before E4).
"""
from job_wait import preview_result, resolve  # noqa: E402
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
    from foamcad.scene.model import is_scene_object

    V = FoamApp.Vector
    passed = failed = 0
    CORNER = 1.0 - math.pi / 4.0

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

    def own(doc):
        """The objects but the scene, lights and grid a new document gets by itself (PLAN-028 PF01)."""
        return [o.Name for o in doc.Objects if not is_scene_object(o)]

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
        # BUG-3522: a commit that consumed its target sends the tool back to targeting (D9 C03/C14, armed); an
        # armed Fillet opens Full round on the first of two faces and the second pick then commits that form's
        # remembered values (BUG-2416). Every step here is selection-first: end the tool, then pick.
        from Gui import toolmode
        toolmode.disarm("e4: the next step starts from a selection")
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

    def edge_between(shape, a, b):
        want = {tuple(float(x) for x in a), tuple(float(x) for x in b)}
        for i, e in enumerate(shape.Edges, 1):
            ends = {tuple(round(c, 6) for c in v.Point) for v in e.Vertexes}
            if len(e.Vertexes) == 2 and ends == want:
                return i
        raise LookupError("no edge %s-%s" % (a, b))

    def face_where(shape, test):
        return next(i for i, f in enumerate(shape.Faces, 1) if test(f.CenterOfMass, f.normalAt(0, 0)))

    docs = []

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        docs.append(doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle()
        FoamGui.activeDocument().activeView().viewAxonometric()
        return doc

    try:
        # ============================================================ Fillet: Conic
        doc = new_doc("E4FilletGUI")
        block = feature(doc, "Block", Part.makeBox(40, 30, 20))
        doc.recompute()
        base = block.Shape.Volume
        top_front = edge_between(block.Shape, (0, 0, 20), (40, 0, 20))
        select(doc, ("Block", "Edge%d" % top_front))
        dock = open_tool("Fillet")
        fields = dock._foamcad_fields
        modes = [fields["radius_mode"][0].itemText(i) for i in range(fields["radius_mode"][0].count())]
        check("Fillet: Radius offers %s" % modes, {"Conic", "Face fillet", "Hold line"} <= set(modes))
        check("Fillet: the panel has Distance 1 / 2, Rho and Hold line fields",
              {"distance1", "distance2", "rho", "hold_line"} <= set(fields))
        check("Fillet: Constant hides the E4 fields",
              not visible(dock, "distance1") and not visible(dock, "rho") and not visible(dock, "hold_line"))
        fields["radius_mode"][0].setCurrentText("Conic")
        settle(0.3)
        check("Fillet: Conic shows Distance 1, Distance 2 and Rho, hides Radius",
              visible(dock, "distance1") and visible(dock, "distance2") and visible(dock, "rho")
              and not visible(dock, "radius"))
        fields["distance1"][0].setValue(2.0)
        fields["distance2"][0].setValue(4.0)
        fields["rho"][0].setValue(0.5)
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = preview_result(dock)  # BUG-3037: the preview is scheduled; its outcome arrives later
        check("Fillet: the Conic preview plans (%s)" % (result.message if result is not None else None),
              result is not None and str(result.status.value) == "PLANNED")
        check("Fillet: preview commits nothing", len(own(doc)) == 1 and abs(block.Shape.Volume - base) < 1e-9)
        check("Fillet: Esc closes the tool", esc_closes(dock, fields["distance1"][0]))
        check("Fillet: Esc leaves the model and undo stack alone",
              len(own(doc)) == 1 and len(doc.UndoNames) == undo_before)

        select(doc, ("Block", "Edge%d" % top_front))
        dock = open_tool("Fillet")
        fields = dock._foamcad_fields
        fields["radius_mode"][0].setCurrentText("Conic")
        fields["distance1"][0].setValue(2.0)
        fields["distance2"][0].setValue(4.0)
        fields["rho"][0].setValue(0.5)
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.6)
        made = made_of(doc, result)
        expected = base - 40 * 2 * 4 / 6.0
        check("Fillet: Conic commits (%s)" % (result.message if result else None), result is not None and result.succeeded)
        check("Fillet: parabolic round volume %.4f vs closed form %.4f"
              % (made.Shape.Volume if made is not None else -1, expected),
              made is not None and made.Shape.isValid() and abs(made.Shape.Volume - expected) < 1e-6)
        check("Fillet: one undo step (%d -> %d)" % (undo_before, len(doc.UndoNames)),
              len(doc.UndoNames) == undo_before + 1)
        doc.undo()
        doc.recompute()
        settle(0.3)

        # ============================================================ Fillet: Face fillet across a chamfer
        ch = feature(doc, "Ch", block.Shape.makeChamfer(2.0, [block.Shape.Edges[top_front - 1]]))
        block.Visibility = False
        doc.recompute()
        top = face_where(ch.Shape, lambda c, n: abs(n.z - 1) < 1e-9)
        front = face_where(ch.Shape, lambda c, n: abs(n.y + 1) < 1e-9)
        select(doc, ("Ch", "Face%d" % top), ("Ch", "Face%d" % front))
        dock = open_tool("Fillet")
        fields = dock._foamcad_fields
        check("Fillet: two picked faces open on Face fillet (%s)" % fields["radius_mode"][0].currentText(),
              fields["radius_mode"][0].currentText() == "Face fillet")
        check("Fillet: Face fillet shows Radius and Rho", visible(dock, "radius") and visible(dock, "rho"))
        fields["radius"][0].setValue(4.0)
        # BUG-3037: the panel remembers Rho (2C.5) from the Conic round above (0.5, a parabola); the closed form is
        # the circular round, Rho 0
        fields["rho"][0].setValue(0.0)
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.6)
        made = made_of(doc, result)
        expected = ch.Shape.Volume - (16 * CORNER - 2) * 40
        check("Fillet: Face fillet commits (%s)" % (result.message if result else None),
              result is not None and result.succeeded)
        check("Fillet: face fillet volume %.4f vs closed form %.4f"
              % (made.Shape.Volume if made is not None else -1, expected),
              made is not None and made.Shape.isValid() and abs(made.Shape.Volume - expected) < 1e-5)
        check("Fillet: one undo step", len(doc.UndoNames) == undo_before + 1)
        doc.undo()
        doc.recompute()
        settle(0.3)

        # ============================================================ Fillet: Hold line
        feature(doc, "Hold", Part.LineSegment(V(0, 2, 20), V(40, 6, 20)).toShape())
        doc.recompute()
        block.Visibility, ch.Visibility = True, False  # a hidden object cannot be picked
        settle(0.3)
        select(doc, ("Block", "Edge%d" % top_front), ("Hold", "Edge1"))
        dock = open_tool("Fillet")
        fields = dock._foamcad_fields
        check("Fillet: an edge on another object opens Hold line (%s, %r)"
              % (fields["radius_mode"][0].currentText(), fields["hold_line"][0].text()),
              fields["radius_mode"][0].currentText() == "Hold line" and fields["hold_line"][0].text() == "Hold.Edge1")
        check("Fillet: Hold line shows the curve field only", visible(dock, "hold_line") and not visible(dock, "radius"))
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.6)
        info = (artifact(result, "fillet_suite") or {}).get("hold_lines", [{}])[0] if result is not None else {}
        check("Fillet: Hold line commits (%s)" % (result.message if result else None),
              result is not None and result.succeeded)
        check("Fillet: the radius runs 2 -> 6 mm along the hold line, deviation %s mm" % info.get("deviation_mm"),
              info.get("radius_mm") and abs(info["radius_mm"][0] - 2.0) < 1e-6
              and abs(info["radius_mm"][-1] - 6.0) < 1e-6 and info["deviation_mm"] < 1e-3)
        check("Fillet: one undo step", len(doc.UndoNames) == undo_before + 1)
        FoamApp.closeDocument(doc.Name)

        # ============================================================ Sweep: two guides
        doc = new_doc("E4SweepGUI")
        c = [V(x, y, 0) for x, y in ((-5, -5), (5, -5), (5, 5), (-5, 5))]
        feature(doc, "Profile", Part.makePolygon(c + [c[0]]))
        feature(doc, "Path", Part.makePolygon([V(0, 0, 0), V(0, 0, 100)]))
        feature(doc, "G1", Part.makePolygon([V(5, 0, 0), V(5, 0, 100)]))
        feature(doc, "G2", Part.makePolygon([V(-5, 0, 0), V(-15, 0, 100)]))
        select(doc, "Profile", "Path")
        dock = open_tool("Sweep")
        model = dock._foamcad_picks[0]
        guide_slot = next(s for s in model.slots if s.key == "guide")
        check("Sweep: the guide list takes two curves (%s, limit %d)" % (guide_slot.label, guide_slot.limit),
              guide_slot.limit == 2)
        model.add_to("guide", "G1")
        model.add_to("guide", "G2")
        settle(0.3)
        check("Sweep: both guides are listed (%s)" % model.refs("guide"), model.refs("guide") == ["G1", "G2"])
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(0.8)
        made = made_of(doc, result)
        expected = 100 / 3.0 * (100 + 400 + math.sqrt(100 * 400))
        rep = (artifact(result, "sweep_ext") or {}).get("guides", {}) if result is not None else {}
        check("Sweep: the two-guide sweep commits (%s)" % (result.message if result else None),
              result is not None and result.succeeded)
        check("Sweep: volume %.1f vs frustum %.1f, guide deviation %s mm"
              % (made.Shape.Volume if made is not None else -1, expected, rep.get("guide_deviation_mm")),
              made is not None and made.Shape.isValid() and abs(made.Shape.Volume - expected) < expected * 3e-3
              and rep.get("guide_deviation_mm", 1) < 0.01)
        check("Sweep: one undo step", len(doc.UndoNames) == undo_before + 1)
        FoamApp.closeDocument(doc.Name)

        # ============================================================ Loft: thin wall + Normal interior
        doc = new_doc("E4LoftGUI")
        for name, r, z in (("S1", 5, 0), ("S2", 10, 50), ("S3", 5, 100)):
            feature(doc, name, Part.Wire(Part.makeCircle(r, V(0, 0, z), V(0, 0, 1))))
        select(doc, "S1", "S2", "S3")
        dock = open_tool("Loft")
        fields = dock._foamcad_fields
        dock._foamcad_picks[0].rows["sections"][1]["interior"] = "Normal"
        fields["thin"][0].setChecked(True)
        fields["thin_wall"][0].setValue(1.0)
        settle(0.3)
        undo_before = len(doc.UndoNames)
        result = resolve(dock._foamcad_apply())
        settle(1.5)
        made = made_of(doc, result)
        check("Loft: a thin wall with a Normal interior section commits (%s)" % (result.message if result else None),
              result is not None and result.succeeded and made is not None and made.Shape.isValid()
              and len(made.Shape.Solids) == 1)
        check("Loft: the wall is hollow (inside the bore is outside the solid, the wall is inside)",
              made is not None and not made.Shape.isInside(V(0, 0, 50), 1e-6, True)
              and made.Shape.isInside(V(10.0, 0, 50), 1e-6, True))
        check("Loft: one undo step", len(doc.UndoNames) == undo_before + 1)
        FoamApp.closeDocument(doc.Name)

        shots = Path(FoamApp.getUserAppDataDir()) / "evidence"
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-e4-blends.png"))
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
    print("E4 BLENDS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "e4_blends_gui_check"):
    sys.exit(main())
