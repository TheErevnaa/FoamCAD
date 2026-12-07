# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: showing a folder leaves a Cut's operands hidden (BUG-002).

FoamCAD's own folder show (Space / Std_ToggleVisibility on the folder)
re-shows every member. When a Cut and its operands are filed in the folder,
that brings the solid Base and Tool back over the hollow result. A folder
show must show the Cut and leave its consumed operands hidden, while an
operand the user shows on its own still shows.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def mm(v):
        return Quantity(float(v), "mm")

    app = QtWidgets.QApplication.instance()

    def settle():
        for _ in range(20):
            app.processEvents()

    def toggle(obj):
        """What Space on a tree item does."""
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(obj)
        FoamGui.runCommand("Std_ToggleVisibility")
        FoamGui.Selection.clearSelection()
        settle()

    doc = FoamApp.newDocument("FolderShowOperands")
    try:
        FoamApp.setActiveDocument(doc.Name)
        outer = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(40), width=mm(40),
                       height=mm(40))).created[0].identifier
        inner = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20),
                       height=mm(60), position=(mm(10), mm(10), mm(-10)))).created[0].identifier
        r = _settled(invoke("CAD.BOOLEAN.CUT", base=outer, tool=inner, name="Wall"))
        wall = doc.getObject(r.created[0].identifier)
        r = invoke("CAD.GROUP.ASSIGN", group="Duct wall", objects=[wall.Name, outer, inner])
        check("fixture: Cut and both operands filed in one folder", r.succeeded)
        folder = next(o for o in doc.Objects if o.TypeId == "App::DocumentObjectGroup")
        base, tool = doc.getObject(outer), doc.getObject(inner)
        settle()
        check("after the Cut, the operands are hidden and the Cut shown",
              wall.Visibility and not base.Visibility and not tool.Visibility)

        toggle(folder)
        check("folder hide hides the Cut", not folder.Visibility and not wall.Visibility)
        toggle(folder)
        check("folder show shows the Cut", folder.Visibility and wall.Visibility)
        check("folder show leaves the Base hidden (visible=%s)" % base.Visibility,
              not base.Visibility)
        check("folder show leaves the Tool hidden (visible=%s)" % tool.Visibility,
              not tool.Visibility)

        toggle(folder)
        toggle(folder)
        check("a second hide/show round trip keeps the operands hidden",
              wall.Visibility and not base.Visibility and not tool.Visibility)

        toggle(base)
        check("an operand shown on its own still shows", base.Visibility)
        toggle(base)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("FOLDER SHOW OPERANDS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "folder_show_operands_gui_check"):
    sys.exit(main())
