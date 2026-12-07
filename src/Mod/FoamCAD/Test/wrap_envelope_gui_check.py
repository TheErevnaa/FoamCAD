# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Wrap Envelope from the Prepare ribbon (CF-5 / CR-13, Q18).

A person selects a mesh (a block with a 6 mm tunnel), presses the Prepare-tab Wrap Envelope
button, sets the resolution, adds a protected passage inside the tunnel and previews: the
report lists the envelope as tessellated, watertight, manifold, outward, and the passage OPEN,
and nothing is added to the document. Enter commits one undo step and keeps the original.
Esc commits nothing. A second block with a 0.8 mm tunnel and the same kind of passage shows
the named failure and creates nothing.  Presses are the real ribbon button, the dock's own
buttons, and real Enter / Esc key events.
"""
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Mesh
    from PySide6 import QtCore, QtTest, QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    import _wrap_fixtures as fx

    shots = Path(os.environ.get(
        "FOAMCAD_WRAP_SHOTS",
        os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-wrap_envelope_gui_check"))).resolve()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def dock_now():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def report_lines(dock):
        widget = dock.findChild(QtWidgets.QListWidget, "FoamCADWrapReport") if dock else None
        return [widget.item(i).text() for i in range(widget.count())] if widget else []

    def mesh_object(doc, name, tris):
        obj = doc.addObject("Mesh::Feature", name)
        obj.Mesh = Mesh.Mesh(tris.tolist())
        doc.recompute()
        return obj

    def open_dock(doc, obj):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, obj.Name)
        settle()
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_PrepWrap")
        check("Prepare ribbon has the Wrap Envelope button", button is not None)
        button.click()
        settle(1.0)
        return dock_now()

    def add_passage(dock, name, lo, hi):
        centre = [(a + b) / 2.0 for a, b in zip(lo, hi)]
        half = min((b - a) / 2.0 for a, b in zip(lo, hi))
        dock.findChild(QtWidgets.QLineEdit, "FoamCADWrapPassageName").setText(name)
        for axis, value in zip("XYZ", centre):
            dock.findChild(QtWidgets.QDoubleSpinBox, "FoamCADWrapPassage" + axis).setValue(value)
        dock.findChild(QtWidgets.QDoubleSpinBox, "FoamCADWrapPassageHalf").setValue(half)
        dock.findChild(QtWidgets.QPushButton, "FoamCADWrapAdd").click()
        settle(0.5)

    def set_resolution(dock, value):
        widget = dock._foamcad_fields["resolution"][0]
        widget.setValue(value)
        settle(0.2)
        return widget

    FoamGui.activateWorkbench("FoamCADPrepare")
    settle(0.8)
    doc = FoamApp.newDocument("WrapGUI")
    try:
        shots.mkdir(parents=True, exist_ok=True)
        # --- 6 mm tunnel: preserved --------------------------------------------------------
        tris, _centre, (lo, hi) = fx.tunnel_block(width=6.0)
        block = mesh_object(doc, "Block6", fx.flip(tris))
        objects0, undo0 = len(doc.Objects), doc.UndoCount
        dock = open_dock(doc, block)
        check("Wrap Envelope opens the Options dock", dock is not None and dock.isVisible())
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("the dock offers resolution, gap close, budget (%s)" % sorted(fields),
              {"resolution", "gap_close", "memory_budget_mb"} <= set(fields))
        check("the passage list and report widgets exist",
              dock.findChild(QtWidgets.QListWidget, "FoamCADWrapPassages") is not None
              and dock.findChild(QtWidgets.QListWidget, "FoamCADWrapReport") is not None)
        res = set_resolution(dock, 1.0)
        add_passage(dock, "run", lo, hi)
        lst = dock.findChild(QtWidgets.QListWidget, "FoamCADWrapPassages")
        check("Add passage lists it (%d row)" % lst.count(), lst.count() == 1 and "run" in lst.item(0).text())
        dock._foamcad_preview()
        settle(4.0)
        rows = report_lines(dock)
        print("  preview rows:", rows, flush=True)
        print("  status:", dock._foamcad_status.text(), flush=True)
        text = " | ".join(rows)
        check("the preview says tessellated, not B-Rep", "NOT an analytic B-Rep" in text)
        check("the preview states watertight, manifold and outward",
              "Watertight: yes; manifold: yes; normals outward: yes" in text)
        check("the preview gives deviation and memory", "Sampled deviation" in text and "Memory:" in text)
        check("the passage shows OPEN", "Passage run: OPEN" in text)
        check("Preview changed nothing (%d objects, undo %d)" % (len(doc.Objects), doc.UndoCount),
              len(doc.Objects) == objects0 and doc.UndoCount == undo0)
        window.grab().save(str(shots / "gui-wrap-preview.png"))

        res.setFocus()
        settle(0.2)
        QtTest.QTest.keyClick(res, QtCore.Qt.Key_Return)
        settle(5.0)
        print("  status after Enter:", dock._foamcad_status.text() if dock_now() else "dock closed", flush=True)
        added = [o for o in doc.Objects if o.Name != block.Name]
        check("Enter created exactly one envelope (%s)" % [o.Name for o in added], len(added) == 1)
        check("Enter was one undo step (%d -> %d)" % (undo0, doc.UndoCount), doc.UndoCount == undo0 + 1)
        check("the original mesh is retained", doc.getObject(block.Name) is not None)
        if added:
            env = added[0]
            check("the envelope is flagged tessellated", bool(getattr(env, "FoamCADTessellated", False)))
            ok = env.Shape.isValid() if hasattr(env, "Shape") else env.Mesh.isSolid()
            check("the envelope is a valid closed result", ok)
        window.grab().save(str(shots / "gui-wrap-applied.png"))

        # --- Esc commits nothing -----------------------------------------------------------
        count1, undo1 = len(doc.Objects), doc.UndoCount
        dock = open_dock(doc, block)
        field = dock._foamcad_fields["resolution"][0]
        field.setFocus()
        settle(0.2)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
        settle(0.8)
        print("  dock after Esc:", dock_now() is not None and dock_now().isVisible(), flush=True)
        check("Esc closed the dock", dock_now() is None or not dock_now().isVisible())
        check("Esc committed nothing", len(doc.Objects) == count1 and doc.UndoCount == undo1)

        # --- 0.8 mm tunnel: explicit named failure -----------------------------------------
        tris2, centre2, _box = fx.tunnel_block(width=0.8)
        thin = mesh_object(doc, "Block08", tris2)
        count2, undo2 = len(doc.Objects), doc.UndoCount
        dock = open_dock(doc, thin)
        set_resolution(dock, 1.0)
        add_passage(dock, "cooling-1", [c - 0.1 for c in centre2], [c + 0.1 for c in centre2])
        dock._foamcad_preview()
        settle(4.0)
        rows = report_lines(dock)
        print("  thin rows:", rows, flush=True)
        print("  status:", dock._foamcad_status.text(), flush=True)
        text = " | ".join(rows)
        check("the thin channel is an explicit failure naming cooling-1",
              "cooling-1" in text and "WOULD CLOSE" in text)
        window.grab().save(str(shots / "gui-wrap-failure.png"))
        field = dock._foamcad_fields["resolution"][0]
        field.setFocus()
        settle(0.2)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        settle(4.0)
        check("Enter on the failing wrap created nothing (%d objects, undo %d)" % (len(doc.Objects), doc.UndoCount),
              len(doc.Objects) == count2 and doc.UndoCount == undo2)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("WRAP GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "wrap_envelope_gui_check"):
    sys.exit(main())
