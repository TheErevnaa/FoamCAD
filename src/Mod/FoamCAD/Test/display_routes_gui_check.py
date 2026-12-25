# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the GUI routes to CAD.DELETE,
CAD.VISIBILITY.SET, CAD.APPEARANCE.SET and CAD.COMPONENT.CREATE (BUG-049),
and ribbon drop-down entries work before their menu is opened (BUG-069).

Everything goes through a real control on a real selection: the ribbon
QToolButtons are clicked, the drop-down QActions are triggered without the
menu ever having been shown, the Appearance form is filled in, the keys are
sent to the 3D view and the model tree, and the tree's own context menu is
opened and read.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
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
    try:
        from Gui import ribbon, toolmode
    except ImportError:  # pragma: no cover - flat module path
        import ribbon  # type: ignore[no-redef]
        import toolmode  # type: ignore[no-redef]
    display = sys.modules.get("Gui.commands_display")
    if display is None:
        import Gui.commands_display as display

    shots = Path(os.environ.get("FOAMCAD_DISPLAY_SHOTS", str(src / "Test"))).resolve()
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

    def settle(seconds=0.8):  # > the ribbon's 350 ms state timer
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
        settle()

    # BUG-069: count every opening of a ribbon drop-down from the start.
    opened = []
    dock_menus = [m for m in window.findChildren(QtWidgets.QMenu)
                  if m.objectName().startswith("FoamCADRibbon_")]
    for menu in dock_menus:
        menu.aboutToShow.connect(lambda m=menu: opened.append(m.objectName()))

    def click(name):
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
        ok = button is not None and button.isEnabled()
        check("ribbon button %s is there and enabled on the selection" % name, ok)
        if ok:
            button.click()
        settle()

    def menu_entry(name):
        """Trigger a drop-down entry whose menu has never been opened (BUG-069)."""
        action = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + name)
        menu = action.parent() if action is not None else None
        never = menu is not None and menu.objectName() not in opened
        check("menu entry %s is enabled with its menu never opened (%s)"
              % (name, "never opened" if never else "opened"),
              action is not None and never and action.isEnabled())
        if action is not None:
            action.trigger()
        settle()

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    names = {}  # a deleted object no longer answers .Name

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

    def gone(*objects):
        return all(doc.getObject(names[id(o)]) is None for o in objects)

    def send_key(target, key, modifiers=QtCore.Qt.NoModifier, text=""):
        target.setFocus()
        for kind in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
            QtWidgets.QApplication.sendEvent(target, QtGui.QKeyEvent(kind, key, modifiers, text))
        settle()

    def _parents(widget):
        found = []
        while widget is not None:
            widget = widget.parentWidget()
            if widget is not None:
                found.append(widget)
        return found

    doc = FoamApp.newDocument("DisplayRoutesGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        toolmode.install_tool_mode()
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        check("fixture: %d ribbon drop-downs found, none opened yet" % len(dock_menus),
              dock_menus and not opened)

        # -- BUG-069 + CAD.DELETE: Delete with Operands from the drop-down ---------
        wall, outer, inner = cut("MenuWall")
        # BUG-2788: the whole body is picked. A face pick is Fill (DIRECT.FILL.FACE_SET), never a body delete,
        # since BUG-480 (delete_subelement_gui_check covers that route)
        select(wall)
        menu_entry("FoamCAD_DeleteWithHistory")
        check("Delete with Operands (menu) deleted the Cut and both operands",
              gone(wall, outer, inner))

        # -- ribbon Delete button -------------------------------------------------
        wall, outer, inner = cut("ButtonWall", 60)
        select(wall)
        click("FoamCAD_Delete")
        check("Delete button deleted the Cut and showed its operands again",
              gone(wall) and not gone(outer, inner) and outer.Visibility and inner.Visibility)
        for leftover in (outer, inner):
            doc.removeObject(leftover.Name)

        # -- Delete keys in the model tree (decision: the tree routes too) --------
        trees = [w for w in window.findChildren(QtWidgets.QTreeWidget)
                 if w.metaObject().className() == "Gui::TreeWidget"]
        print("model trees: %s" % [(w.isVisible(), w.window().objectName(),
                                    [p.objectName() for p in _parents(w)]) for w in trees],
              flush=True)
        tree = next((w for w in trees if w.isVisible()), None)
        if tree is None and trees:  # hidden in its dock (Structure or Model): show it
            tree = trees[0]
            for parent in [tree] + _parents(tree):
                if isinstance(parent, QtWidgets.QTabWidget):
                    continue
                grand = parent.parentWidget()
                stack = grand.parentWidget() if grand is not None else None
                if isinstance(stack, QtWidgets.QTabWidget):
                    stack.setCurrentWidget(parent)
                if isinstance(parent, QtWidgets.QDockWidget):
                    parent.show()
                    parent.raise_()
                elif not parent.isWindow():
                    parent.show()
            settle()
        check("fixture: the model tree is on screen", tree is not None and tree.isVisible())
        wall, outer, inner = cut("TreeWall", 120)
        select(wall)
        send_key(tree, QtCore.Qt.Key_Delete, QtCore.Qt.ShiftModifier)
        check("Shift+Delete in the model tree deleted the Cut with its operands",
              gone(wall, outer, inner))
        wall, outer, inner = cut("TreeWall2", 180)
        select(wall)
        send_key(tree, QtCore.Qt.Key_Delete)
        check("Delete in the model tree deleted only the Cut",
              gone(wall) and not gone(outer, inner))
        for leftover in (outer, inner):
            doc.removeObject(leftover.Name)

        # -- Show / Hide / Isolate buttons, H key, Exit Isolation menu entry ------
        wall, outer, inner = cut("VisWall", 240)
        loose = box("Loose", 10, (0, -100, 0))
        names[id(loose)] = loose.Name
        select(wall)
        click("FoamCAD_HideSelection")
        check("Hide button hid the Cut", not wall.Visibility)
        select(wall)
        click("FoamCAD_ShowSelection")
        check("Show button showed the Cut and kept its operands hidden",
              wall.Visibility and not outer.Visibility and not inner.Visibility)
        view = FoamGui.ActiveDocument.ActiveView.graphicsView()
        target = view.viewport() if hasattr(view, "viewport") else view
        select(wall)
        send_key(target, QtCore.Qt.Key_H, text="h")
        check("H in the 3D view hid the Cut through FoamCAD Hide (last tool %s)"
              % toolmode.last_tool(),
              not wall.Visibility and toolmode.last_tool() == "FoamCAD_HideSelection")
        select(wall)
        click("FoamCAD_ShowSelection")
        select(wall)
        click("FoamCAD_IsolateSelection")
        check("Isolate button kept the Cut and hid the loose body",
              wall.Visibility and not loose.Visibility)
        FoamGui.Selection.clearSelection()
        settle()
        menu_entry("FoamCAD_ExitIsolation")
        check("Exit Isolation (menu) showed the loose body again, operands still hidden",
              loose.Visibility and not outer.Visibility and not inner.Visibility)
        select(wall, loose)
        click("FoamCAD_HideSelection")
        FoamGui.Selection.clearSelection()
        settle()
        menu_entry("FoamCAD_ShowAll")
        check("Show All (menu) showed the hidden bodies, operands still hidden (BUG-061)",
              wall.Visibility and loose.Visibility
              and not outer.Visibility and not inner.Visibility)

        # -- Appearance: the real form, colour and transparency -------------------
        seen = {}

        def answer(tries=[0]):  # noqa: B006 - a retry counter
            form = window.findChild(QtWidgets.QDialog, "FoamCADAppearanceDialog")
            if form is None or not form.isVisible():
                tries[0] += 1
                if tries[0] < 60:
                    QtCore.QTimer.singleShot(100, answer)
                return
            swatch = form.findChild(QtWidgets.QPushButton, "FoamCADAppearanceColor")
            amount = form.findChild(QtWidgets.QSpinBox, "FoamCADAppearanceTransparency")
            seen["fields"] = (swatch is not None, amount is not None)
            seen["initial"] = (swatch.text() if swatch else None, amount.value() if amount else None)
            form._foamcad_color[0] = QtGui.QColor("#ff8000")
            amount.setValue(55)
            shots.mkdir(parents=True, exist_ok=True)
            form.grab().save(str(shots / "gui-appearance-form.png"))
            form.accept()

        select(wall)
        QtCore.QTimer.singleShot(200, answer)
        click("FoamCAD_Appearance")
        check("Appearance form shows Color and Transparency (%s, initial %s)"
              % (seen.get("fields"), seen.get("initial")), seen.get("fields") == (True, True))
        stored = tuple(round(c, 3) for c in tuple(getattr(wall, "FoamCADColor", (0, 0, 0)))[:3])
        check("Appearance stored and showed #ff8000 at 55 %% (%s, %s)"
              % (stored, wall.ViewObject.Transparency),
              stored == (1.0, 0.502, 0.0) and wall.ViewObject.Transparency == 55)

        # -- Make Component, in New Assembly's drop-down (PLAN-035 A1) ------------------------------------------------
        display_label = display._ask_label
        display._ask_label = lambda default: "Fan unit"
        try:
            select(wall)
            menu_entry("FoamCAD_MakeComponent")
        finally:
            display._ask_label = display_label
        parts = [o for o in doc.Objects if o.TypeId == "App::Part" and o.Label == "Fan unit"]
        check("Make Component (menu) filed the Cut and its operands in 'Fan unit'",
              len(parts) == 1 and {wall, outer, inner} <= set(parts[0].Group))

        # -- the model tree's real right-click menu --------------------------------
        found = {}

        def read_menu(tries=[0]):  # noqa: B006 - a retry counter
            popup = QtWidgets.QApplication.activePopupWidget()
            if popup is None:
                tries[0] += 1
                if tries[0] < 60:
                    QtCore.QTimer.singleShot(100, read_menu)
                return
            found["names"] = [a.objectName() for a in popup.actions()]
            found["texts"] = [a.text() for a in popup.actions() if not a.isSeparator()]
            shots.mkdir(parents=True, exist_ok=True)
            popup.grab().save(str(shots / "gui-tree-context-menu.png"))
            popup.close()

        # The evidence session starts in NoneWorkbench, which offers no tree
        # entries at all; a user is in a FoamCAD workspace, so pick the Display
        # tab as they would (it activates FoamCADModel).
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        for label in ("Design", "Display"):
            index = next(i for i in range(tabs.count()) if tabs.tabText(i) == label)
            tabs.setCurrentIndex(index)
            settle()
        workbench = FoamGui.activeWorkbench().name()
        check("fixture: the Display tab put the user in FoamCADModel (%s)" % workbench,
              workbench == "FoamCADModel")
        select(loose)
        QtCore.QTimer.singleShot(300, read_menu)
        port = tree.viewport()
        rows = tree.selectedItems()  # right-click the selected object's row
        at = tree.visualItemRect(rows[0]).center() if rows else QtCore.QPoint(10, 10)
        QtWidgets.QApplication.sendEvent(port, QtGui.QContextMenuEvent(
            QtGui.QContextMenuEvent.Mouse, at, port.mapToGlobal(at)))
        settle()
        entries = found.get("names", [])
        print("tree menu: %s" % [n for n in entries if n], flush=True)
        print("tree menu text: %s" % found.get("texts", []), flush=True)
        for name in ("FoamCAD_Delete", "FoamCAD_ShowSelection", "FoamCAD_HideSelection",
                     "FoamCAD_IsolateSelection", "FoamCAD_Appearance", "FoamCAD_MakeComponent"):
            check("tree right-click offers %s" % name, name in entries)
        for name in ("Std_Delete", "Std_ShowSelection", "Std_HideSelection"):
            check("tree right-click no longer offers native %s" % name, name not in entries)

        # -- BUG-069 cost: the timer sweep with the menu entries added ------------
        start = time.perf_counter()
        for _ in range(10):
            ribbon._refresh_button_actions()
        per = (time.perf_counter() - start) * 100.0
        check("button+menu state sweep costs %.1f ms (< 100 ms)" % per, per < 100.0)
        check("no ribbon drop-down was opened during the run (%s)" % opened, not opened)

        if tabs is not None:
            for index in range(tabs.count()):
                if tabs.tabText(index) == "Display":
                    tabs.setCurrentIndex(index)
            settle()
            group = window.findChild(QtWidgets.QWidget, "FoamCADRibbonGroup_Display_Show")
            if group is not None:
                area = QtCore.QRect(group.mapTo(window, QtCore.QPoint(0, 0)), group.size())
                window.grab(area).save(str(shots / "gui-display-show-group.png"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("DISPLAY ROUTES GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "display_routes_gui_check"):
    sys.exit(main())
