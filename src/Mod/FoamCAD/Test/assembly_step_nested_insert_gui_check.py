# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Assembly > Insert part… with a STEP file (BUG-444).

A person opens the Insert part dialog, clicks "Open source file…" and picks a STEP
holding a nested assembly (Rig > Base + Sub > Pin). With "Keep a STEP file's assembly
structure" ticked the picker offers the imported top-level group as the source, and
Place inserts the whole tree as one nested occurrence. Unticked (the default), the
file is imported flat as before. The file dialog is answered by patching
``QFileDialog.getOpenFileName``; the picker's exec loop is driven through its real
widgets (found by objectName), and every model change is the real facade op.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import sys
import tempfile
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("" if condition or not detail else " -- " + detail)), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle():
        for _ in range(10):
            app.processEvents()

    # ---- a STEP file with a nested assembly -------------------------------------------------------------
    src_doc = FoamApp.newDocument("NestedSrc")
    rig = src_doc.addObject("App::Part", "Rig")
    rig.Label = "Rig"
    base = src_doc.addObject("Part::Box", "Base")
    base.Label = "Base"
    sub = src_doc.addObject("App::Part", "Sub")
    sub.Label = "Sub"
    pin = src_doc.addObject("Part::Box", "Pin")
    pin.Label = "Pin"
    pin.Length = pin.Width = 4
    pin.Height = 20
    sub.addObject(pin)
    rig.addObject(base)
    rig.addObject(sub)
    sub.Placement = FoamApp.Placement(FoamApp.Vector(30, 0, 0), FoamApp.Rotation())
    src_doc.recompute()
    out = Path(tempfile.mkdtemp(prefix="nested_insert_"))
    step = str(out / "rig.step")
    import Import
    Import.export([rig], step)
    FoamApp.closeDocument(src_doc.Name)
    check("fixture STEP written", os.path.getsize(step) > 0)

    doc = FoamApp.newDocument("NestedInsertGUI")
    original_dialog = QtWidgets.QFileDialog.getOpenFileName
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.activateWorkbench("AssemblyWorkbench")
        settle()
        asm = doc.getObject(_settled(invoke("CAD.ASSEMBLY.CREATE", name="Host")).created[0].identifier)
        # BUG-4915: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never
        # calls the static QFileDialog function replaced below (as BUG-4901). It is read at each dialog.
        os.environ.pop("FOAMCAD_MCP_INPUT", None)
        QtWidgets.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (step, ""))

        def picker():
            return next((d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog)
                         if d.objectName() == "FoamCADAssemblyInsertPicker" and d.isVisible()), None)

        def wait(cond, timeout=8000):
            from PySide6 import QtCore
            end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
            while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
                app.processEvents()
                if cond():
                    return True
                QtCore.QThread.msleep(10)
            return bool(cond())

        def drive(keep):
            """The non-modal Insert card (PLAN-021 A5-03): tick/untick the box, Open source file…, Place, close."""
            seen = {}

            def run(dialog):
                box = dialog.findChild(QtWidgets.QCheckBox, "FoamCADAssemblyInsertKeepStructure")
                seen["box"] = box is not None
                if box is not None:
                    box.setChecked(keep)
                before = {o.Name for o in doc.Objects}
                next(b for b in dialog.findChildren(QtWidgets.QPushButton) if b.text().startswith("Open source")).click()
                listing = dialog.findChild(QtWidgets.QListWidget)
                # round B: the import is scheduled; its rows are selected when it ends
                wait(lambda: any(listing.item(i).isSelected() for i in range(listing.count())))
                settle()
                seen["selected"] = [listing.item(i).text() for i in range(listing.count())
                                    if listing.item(i).isSelected()]
                seen["new"] = sorted({o.Name for o in doc.Objects} - before)
                seen["rows"] = [listing.item(i).text() for i in range(listing.count())]
                count = len(asm.Group)
                next(b for b in dialog.findChildren(QtWidgets.QPushButton) if "Place" in (b.text(), b.toolTip())).click()
                wait(lambda: len(asm.Group) > count)
                settle()

            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(asm)
            FoamGui.runCommand("FoamCAD_AssemblyInsert")
            wait(lambda: picker() is not None, 5000)
            dialog = picker()
            if dialog is not None:  # the card is found by its objectName, not through a patched exec
                run(dialog)
                if picker() is not None:  # BUG-4915: a single click inserts once and closes the card (BUG-4737)
                    picker().close()
                settle()
            return seen

        # ---- structure kept ---------------------------------------------------------------------------
        got = drive(True)
        check("the picker offers a 'Keep a STEP file's assembly structure' checkbox", got.get("box"))
        parts = [o for o in doc.Objects if o.isDerivedFrom("App::Part") and o is not asm]
        check("structure import builds the nested groups (Rig and Sub)",
              sorted(o.Label for o in parts) == ["Rig", "Sub"], str(sorted(o.Label for o in parts)))
        check("only the top-level group is selected as the source (%s)" % got.get("selected"),
              len(got.get("selected", [])) == 1 and "Rig" in got["selected"][0])
        occurrences = [o for o in asm.Group if o.isDerivedFrom("App::Link")]
        check("Place inserts one nested occurrence of the whole tree",
              len(occurrences) == 1 and occurrences[0].LinkedObject is not None
              and occurrences[0].LinkedObject.Label == "Rig",
              str([(o.Label, getattr(o.LinkedObject, "Label", None)) for o in occurrences]))
        pin_inside = [o for o in doc.Objects if o.isDerivedFrom("Part::Feature") and o.Label.startswith("Pin")]
        check("the nested part (Pin) kept its place inside Sub",
              any(p.getParentGeoFeatureGroup() is not None and p.getParentGeoFeatureGroup().Label == "Sub"
                  for p in pin_inside), str([p.Label for p in pin_inside]))
        import Part
        shapes = [Part.getShape(o) for o in occurrences]
        check("the occurrence carries both bodies' geometry",
              shapes and not shapes[0].isNull() and len(shapes[0].Solids) == 2, str([len(s.Solids) for s in shapes]))
        undo = doc.UndoCount if hasattr(doc, "UndoCount") else None
        check("document is valid after the structured insert", all(o.isValid() for o in doc.Objects), str(undo))

        # ---- default stays flat ------------------------------------------------------------------------
        count_parts = len(parts)
        got = drive(False)
        parts_after = [o for o in doc.Objects if o.isDerivedFrom("App::Part") and o is not asm]
        check("default (unticked) import adds no new groups: still flat", len(parts_after) == count_parts,
              "%d -> %d groups" % (count_parts, len(parts_after)))
        check("flat import selects its bodies (Base and Pin), not a group", len(got.get("selected", [])) >= 2,
              str(got.get("selected")))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        QtWidgets.QFileDialog.getOpenFileName = original_dialog
        for d in (doc,):
            if FoamApp.getDocument(d.Name):
                FoamApp.closeDocument(d.Name)
    print("NESTED STEP INSERT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_step_nested_insert_gui_check"):
    sys.exit(main())
