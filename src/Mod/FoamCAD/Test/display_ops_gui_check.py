# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Delete, Show/Hide/Isolate, Appearance and
Make Component reach their facade operations from the GUI.

The GUI used Std_Delete, its own isolate and Std_SetAppearance, so a person
never got CAD.DELETE's operand clean-up (BUG-032/033), CAD.VISIBILITY.SET's
operand and joint-marker rules (BUG-034/045) or CAD.APPEARANCE.SET's stored
colour (BUG-043); and the stored colour was re-applied on every document
activation, undoing a later native colour change on a tab switch. Each command
is driven through FoamGui.runCommand on a live selection.
"""
from job_wait import resolve as _settled, wait_idle  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity
    display = sys.modules.get("Gui.commands_display")
    if display is None:
        import Gui.commands_display as display

    shots = Path(os.environ.get(
        "FOAMCAD_DISPLAY_SHOTS",
        os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-display_ops_gui_check"))).resolve()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def select(*objects, sub=None):
        FoamGui.Selection.clearSelection()
        for obj in objects:
            if sub:
                FoamGui.Selection.addSelection(obj.Document.Name, obj.Name, sub)
            else:
                FoamGui.Selection.addSelection(obj)

    def command(name, *objects, sub=None):
        select(*objects, sub=sub)
        FoamGui.runCommand(name)
        settle()

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def box(name, size, at=(0, 0, 0)):
        return doc.getObject(run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size),
                                 width=mm(size), height=mm(size),
                                 position=tuple(mm(v) for v in at)).created[0].identifier)

    def cut(name, offset=0):
        outer = box(name + "Outer", 40, (offset, 0, 0))
        inner = box(name + "Inner", 20, (offset + 10, 10, 10))
        wall = doc.getObject(run("CAD.BOOLEAN.CUT", base=outer.Name, tool=inner.Name,
                                 name=name).created[0].identifier)
        names.update({id(o): o.Name for o in (wall, outer, inner)})
        return wall, outer, inner

    names = {}  # a deleted object no longer answers .Name

    def gone(*objects):
        return all(doc.getObject(names[id(o)]) is None for o in objects)

    doc = FoamApp.newDocument("DisplayOpsGUI")
    other = None
    patched = (display._ask_appearance, display._ask_label)
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)

        # -- Delete (CAD.DELETE) -------------------------------------------------
        def kept(wall, outer, inner):
            """Only the Cut went; its operands are back on show (native Std_Delete)."""
            return (gone(wall) and not gone(outer) and not gone(inner)
                    and outer.Visibility and inner.Visibility)

        wall, outer, inner = cut("DelWall")
        command("FoamCAD_Delete", wall)
        check("ribbon Delete on a Cut deletes the Cut and shows its operands again",
              kept(wall, outer, inner))
        for leftover in (outer, inner):
            doc.removeObject(leftover.Name)

        # BUG-480 (2026-10-20): a face pick no longer resolves to its whole body -- the faces of one body go to Fill
        # (DIRECT.FILL.FACE_SET), so Delete with Operands on a picked face never deletes the body or its operands.
        wall, outer, inner = cut("FaceWall", 100)
        command("FoamCAD_DeleteWithHistory", wall, sub="Face1")
        wait_idle(30.0)
        settle()
        check("Delete with Operands on a picked face keeps the body and its operands (BUG-480: faces go to Fill)",
              not gone(wall) and not gone(outer) and not gone(inner))

        folder = doc.addObject("App::DocumentObjectGroup", "LooseFolder")
        doc.recompute()
        command("FoamCAD_Delete", folder)
        check("Delete on a folder falls back to Std_Delete", doc.getObject("LooseFolder") is None)

        try:
            from Gui import toolmode
        except ImportError:  # pragma: no cover
            import toolmode  # type: ignore[no-redef]
        toolmode.install_tool_mode()

        def delete_key(modifiers):
            view = FoamGui.ActiveDocument.ActiveView.graphicsView()
            target = view.viewport() if hasattr(view, "viewport") else view
            target.setFocus()
            QtWidgets.QApplication.sendEvent(target, QtGui.QKeyEvent(
                QtCore.QEvent.KeyPress, QtCore.Qt.Key_Delete, modifiers))
            settle(0.6)

        wall, outer, inner = cut("KeyWall", 200)
        select(wall)
        delete_key(QtCore.Qt.NoModifier)
        check("the Delete key in the 3D view deletes the Cut and shows its operands again",
              kept(wall, outer, inner))
        for leftover in (outer, inner):
            doc.removeObject(leftover.Name)

        wall, outer, inner = cut("ShiftWall", 250)
        select(wall)
        delete_key(QtCore.Qt.ShiftModifier)
        check("Shift+Delete deletes the Cut with its operands (operands=True)",
              gone(wall, outer, inner))

        # -- Show / Hide / Isolate (CAD.VISIBILITY.SET) ---------------------------
        wall, outer, inner = cut("VisWall", 300)
        command("FoamCAD_HideSelection", wall)
        check("Hide hides the Cut", not wall.Visibility)
        command("FoamCAD_ShowSelection", wall)
        check("Show shows the Cut and leaves its operands hidden (%s/%s/%s)"
              % (wall.Visibility, outer.Visibility, inner.Visibility),
              wall.Visibility and not outer.Visibility and not inner.Visibility)

        base = box("AsmBase", 20, (0, 200, 0))
        arm = box("AsmArm", 10, (40, 200, 0))
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=base.Name).created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=arm.Name).created[0].identifier
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=lb)
        joints = [o for o in doc.Objects if o.TypeId == "Assembly::JointGroup"]
        check("fixture: the assembly has a joint group", bool(joints))
        link = doc.getObject(lb)
        loose = box("Loose", 10, (0, -100, 0))
        settle()
        command("FoamCAD_IsolateSelection", link)
        check("Isolate keeps the picked occurrence shown", link.Visibility)
        check("Isolate hides an unrelated body", not loose.Visibility)
        check("Isolate hides the joint markers (BUG-034)", all(not j.Visibility for j in joints))
        check("Isolate hides the other Cut", not wall.Visibility)
        FoamGui.runCommand("FoamCAD_ExitIsolation")
        settle()
        check("Exit isolation shows the body again", loose.Visibility and wall.Visibility)
        check("Exit isolation shows the joint markers again", all(j.Visibility for j in joints))
        check("Exit isolation leaves the Cut's operands hidden",
              not outer.Visibility and not inner.Visibility)

        # BUG-061: the tree's "Show all" (native Std_ShowObjects) showed the
        # Cut's solid operands over its hollow wall.
        wall.Visibility = loose.Visibility = False
        FoamGui.runCommand("FoamCAD_ShowAll")
        settle()
        check("Show all shows the hidden bodies (%s/%s)" % (wall.Visibility, loose.Visibility),
              wall.Visibility and loose.Visibility)
        check("Show all leaves the Cut's operands hidden (BUG-061)",
              not outer.Visibility and not inner.Visibility)

        # -- Appearance (CAD.APPEARANCE.SET) and the activation revert ------------
        display._ask_appearance = lambda color, transparency, preview=None, then=None: then(("#00ff00", 40))
        command("FoamCAD_Appearance", wall)
        stored = tuple(round(c, 3) for c in tuple(getattr(wall, "FoamCADColor", (0, 0, 0)))[:3])
        shown = tuple(round(c, 3) for c in tuple(wall.ViewObject.ShapeColor)[:3])
        check("Appearance stores the colour on the body (%s)" % (stored,), stored == (0.0, 1.0, 0.0))
        check("Appearance shows the colour (%s) and transparency (%s)"
              % (shown, wall.ViewObject.Transparency),
              shown == (0.0, 1.0, 0.0) and wall.ViewObject.Transparency == 40)
        wall.ViewObject.ShapeColor = (0.0, 0.0, 1.0)  # what native Std_SetAppearance writes
        settle()
        other = FoamApp.newDocument("DisplayOpsOther")
        settle()
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle(1.0)
        shown = tuple(round(c, 3) for c in tuple(wall.ViewObject.ShapeColor)[:3])
        check("a native colour change survives a document switch (%s)" % (shown,),
              shown == (0.0, 0.0, 1.0))

        # -- Make Component (CAD.COMPONENT.CREATE) --------------------------------
        display._ask_label = lambda default: "Fan unit"
        command("FoamCAD_MakeComponent", wall)
        parts = [o for o in doc.Objects if o.TypeId == "App::Part" and o.Label == "Fan unit"]
        check("Make Component creates the component", len(parts) == 1)
        members = set(parts[0].Group) if parts else set()
        check("the component holds the Cut and its operands",
              {wall, outer, inner} <= members)

        # -- where the routes are reachable ---------------------------------------
        manipulator = display._TREE_MENU[0]
        entries = manipulator.modifyContextMenu("Tree") if manipulator else []
        check("the tree context menu offers FoamCAD Delete, Show all and Make Component",
              {"FoamCAD_Delete", "FoamCAD_ShowAll", "FoamCAD_MakeComponent"}
              <= {e.get("insert") for e in entries}
              and {"remove": "Std_ShowObjects"} in entries)
        check("ribbon Delete menu offers Delete with Operands", window.findChild(
            QtGui.QAction, "FoamCADRibbonMenu_FoamCAD_DeleteWithHistory") is not None)
        for name in ("FoamCAD_Delete", "FoamCAD_ShowSelection", "FoamCAD_HideSelection",
                     "FoamCAD_IsolateSelection", "FoamCAD_Appearance"):
            button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
            check("ribbon button %s exists" % name, button is not None)
        check("ribbon New Assembly menu offers Make Component (PLAN-035 A1)", window.findChild(
            QtGui.QAction, "FoamCADRibbonMenu_FoamCAD_MakeComponent") is not None)

        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None:
            for index in range(tabs.count()):
                if tabs.tabText(index) == "Display":
                    tabs.setCurrentIndex(index)
            settle(0.8)
            shots.mkdir(parents=True, exist_ok=True)
            group = window.findChild(QtWidgets.QWidget, "FoamCADRibbonGroup_Display_Show")
            def shot(widget, name):  # through the window, so the painted background shows
                area = QtCore.QRect(widget.mapTo(window, QtCore.QPoint(0, 0)), widget.size())
                window.grab(area).save(str(shots / name))

            if group is not None:
                shot(group, "gui-display-show-group.png")
            shot(tabs, "gui-display-ribbon.png")
            check("Display ribbon screenshot saved", (shots / "gui-display-ribbon.png").is_file())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        display._ask_appearance, display._ask_label = patched
        for d in (doc, other):
            if d is not None and FoamApp.getDocument(d.Name):
                FoamApp.closeDocument(d.Name)
    print("DISPLAY OPS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "display_ops_gui_check"):
    sys.exit(main())
