# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-924 one-sided open thin wall, driven through the Sweep panel.

The Wall side choice offers Both / Inside / Outside / Left / Right; a quarter-arc profile with Thin wall
and Left, then Right, commits a one-sided band (inner / outer band volume), one undo step each.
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
        doc = new_doc("OpenWallGUI")
        volumes = []
        for side in ("Left", "Right"):
            feature(doc, "Arc" + side, Part.Wire(Part.makeCircle(10, V(0, 0, 0), V(0, 0, 1), 0, 90)))
            feature(doc, "Axis" + side, line((0, 0, 0), (0, 0, 30)))
            select(doc, "Arc" + side, "Axis" + side)
            dock = open_tool("Sweep")
            fields = dock._foamcad_fields
            fields["thin"][0].setChecked(True)
            fields["thin_wall"][0].setValue(1.0)
            dock._foamcad_groups["Advanced"][0].setChecked(True)
            settle(0.3)
            combo = fields["thin_side"][0]
            items = [combo.itemText(i) for i in range(combo.count())]
            check("Wall side offers %s" % items, {"Both", "Inside", "Outside", "Left", "Right"} <= set(items))
            check("Wall side is visible with Thin wall", visible(dock, "thin_side"))
            combo.setCurrentText(side)
            settle(0.3)
            undo_before = len(doc.UndoNames)
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            made = made_of(doc, result)
            check("%s: commits (%s)" % (side, result.message if result else None),
                  result is not None and result.succeeded and made is not None and made.Shape.isValid())
            if made is not None:
                volumes.append(made.Shape.Volume)
            check("%s: one undo step" % side, len(doc.UndoNames) == undo_before + 1)
            close_dock()
        inner = math.pi / 4 * (100 - 81) * 30
        outer = math.pi / 4 * (121 - 100) * 30
        check("one-sided band volumes %s vs inner %.1f / outer %.1f" % (volumes, inner, outer),
              len(volumes) == 2 and abs(min(volumes) - inner) < inner * 5e-3
              and abs(max(volumes) - outer) < outer * 5e-3)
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
            except Exception:  # noqa: BLE001
                pass
    print("OPEN WALL GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "open_wall_side_gui_check"):
    sys.exit(main())
