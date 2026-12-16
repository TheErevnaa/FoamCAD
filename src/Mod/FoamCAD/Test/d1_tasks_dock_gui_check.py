# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check (BUG-4636): no empty Tasks dock while idle; a task opens it as a tab beside Structure; a docked
panel's title bar offers only Float and Close.

* idle with a document open: Tasks is hidden; shown by hand (docked or floating) it is hidden again;
* a task dialog (Control.showDialog) and a sketch edit show it, docked on the left as a tab of Structure;
* closing the task hides it again; Reset Layout with a task open puts it back beside Structure;
* the title bars of Tasks, Structure and Options carry no overlay, transparency or auto-hide button.

    python Distribution/gui_evidence.py --script Test/d1_tasks_dock_gui_check.py
"""
import os
import tempfile
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtWidgets

OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()) / "d1_tasks_dock"
OUT.mkdir(parents=True, exist_ok=True)
OVERLAY_WORDS = ("overlay", "transparen", "auto hide", "auto-hide", "autohide")


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return until is None


class Panel:
    def __init__(self):
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("D1 task")
        QtWidgets.QVBoxLayout(self.form).addWidget(QtWidgets.QLabel("A task panel"))

    def accept(self):
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


def title_buttons(dock):
    """The tool tips / texts of the buttons in a dock's title bar."""
    bar = dock.titleBarWidget()
    if bar is None:
        return None
    found = []
    for button in bar.findChildren(QtWidgets.QAbstractButton):
        if button.isVisibleTo(bar):
            found.append((button.toolTip() or button.text() or button.objectName()).strip())
    for action in bar.actions():
        if action.isVisible():
            found.append((action.toolTip() or action.text() or action.objectName()).strip())
    return found


def diag(window, tasks, label):
    """The state the layout timer decides on, printed when a check fails."""
    prefs = App.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Layout")
    timer = getattr(window, "_foamcad_layout_context", None)
    doc = Gui.activeDocument()
    print("  %s: visible %s floating %s area %s dialog %s edit %s pinned %s idle-suggestions %s timer-active %s"
          % (label, tasks.isVisible(), tasks.isFloating(), window.dockWidgetArea(tasks),
             bool(Gui.Control.activeDialog()), doc is not None and doc.getInEdit() is not None,
             tasks.property("foamcadPinned"), prefs.GetBool("IdleSuggestions", False),
             timer.isActive() if timer is not None else None), flush=True)


def placed(window, tasks, structure, label):
    check(tasks.isVisible(), "%s: Tasks is shown" % label)
    check(not tasks.isFloating() and window.dockWidgetArea(tasks) == QtCore.Qt.LeftDockWidgetArea,
          "%s: Tasks is docked on the left (floating %s, area %s)" % (label, tasks.isFloating(),
                                                                       window.dockWidgetArea(tasks)))
    tabbed = structure is not None and tasks in window.tabifiedDockWidgets(structure)
    check(tabbed, "%s: Tasks is a tab beside Structure" % label)
    check(not tasks.visibleRegion().isEmpty(), "%s: Tasks is the front tab, the task's panel in view" % label)


def main():
    window = Gui.getMainWindow()
    doc = App.newDocument("D1Tasks")
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    Gui.SendMsgToActiveView("ViewFit")
    pump(1.5)
    tasks = window.findChild(QtWidgets.QDockWidget, "Tasks")
    structure = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    check(tasks is not None and structure is not None, "the Tasks and Structure docks exist")
    if tasks is None:
        return
    try:
        check(not tasks.isVisible(), "idle: no empty Tasks dock is shown")
        window.grab().save(str(OUT / "idle.png"))
        tasks.show()
        tasks.raise_()
        hidden = pump(2.0, lambda: not tasks.isVisible())
        check(hidden, "idle: a docked Tasks shown by hand is hidden again")
        panel = Panel()
        Gui.Control.showDialog(panel)
        pump(2.0, lambda: tasks.isVisible())
        pump(0.5)
        placed(window, tasks, structure, "task open")
        window.grab().save(str(OUT / "task_open.png"))
        for dock in (tasks, structure, window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")):
            if dock is None:
                continue
            buttons = title_buttons(dock)
            if buttons is None:
                check(True, "%s: native title bar (Float and Close only)" % dock.objectName())
                continue
            bad = [b for b in buttons if any(w in b.lower() for w in OVERLAY_WORDS)]
            check(not bad and len(buttons) <= 2, "%s: the title bar offers only Float and Close (%s)"
                  % (dock.objectName(), buttons))
        from Gui.dock_style import reset_layout
        tasks.setFloating(True)
        pump(0.3)
        reset_layout(window)
        pump(1.0)
        placed(window, tasks, structure, "Reset Layout with a task open")
        Gui.Control.closeDialog()
        hidden = pump(3.0, lambda: not tasks.isVisible())
        check(hidden, "task closed: Tasks is hidden again")
        if not hidden:
            diag(window, tasks, "task closed")
        pump(0.5)
        check(structure.isVisible() and not structure.visibleRegion().isEmpty(),
              "task closed: Structure is the front tab again (visible %s, region empty %s)"
              % (structure.isVisible(), structure.visibleRegion().isEmpty()))
        window.grab().save(str(OUT / "task_closed.png"))

        from Gui import layout_context
        calls = []
        original = layout_context.stray_tasks

        def counted(*args, **kwargs):
            calls.append((args, kwargs, tasks.isFloating()))
            return original(*args, **kwargs)

        layout_context.stray_tasks = counted
        try:
            tasks.setFloating(True)
            tasks.show()
            hidden = pump(2.0, lambda: not tasks.isVisible())
        finally:
            layout_context.stray_tasks = original
        check(hidden, "idle: a floating Tasks shown by hand is hidden again")
        if not hidden:
            diag(window, tasks, "floating")
            print("  the layout timer asked %d times: %s" % (len(calls), calls[-4:]), flush=True)
            tasks.hide()
            pump(0.6)
            print("  hidden by hand, it stays hidden: %s" % (not tasks.isVisible()), flush=True)
        reset_layout(window)  # docks it back beside Structure
        pump(1.0)

        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        doc.recompute()
        Gui.activeDocument().setEdit(sketch.Name)
        pump(3.0, lambda: tasks.isVisible())
        pump(0.5)
        placed(window, tasks, structure, "sketch edit")
        window.grab().save(str(OUT / "sketch_edit.png"))
        Gui.activeDocument().resetEdit()
        hidden = pump(3.0, lambda: not tasks.isVisible())
        check(hidden, "sketch edit closed: Tasks is hidden again")
    finally:
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        App.closeDocument(doc.Name)
    print("screenshots: %s" % OUT, flush=True)


if __name__ in ("__main__", "d1_tasks_dock_gui_check") or globals().get("__spec__") is None:
    main()
