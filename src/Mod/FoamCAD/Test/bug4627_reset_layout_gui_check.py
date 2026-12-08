# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4627, Display > Panels > Reset Layout and a ribbon kept in the top area.

A saved window state with the ribbon in the left dock area brought it back there at every start (the stock
restoreState runs after the ribbon is added), the left area took most of the window, and nothing in the GUI put the
panels back.

``B4627_STAGE`` (environment):

* ``live`` (default): a bad state (ribbon in the left area, left area 60% of the window) is built and set through the
  stock MainWindowState parameter, which restores it the way the start-up does. The ribbon must be back on top; then
  the Reset Layout button is clicked and the layout must be the default one.
* ``seed``: as ``live``, and the bad state is also written to ``$FOAMCAD_USER_HOME/b4627_bad_state.b64`` for the
  runner to put in that profile's user.cfg (``FOAMCAD_GUI_PROFILE=real``) before the ``startup`` session.
* ``startup``: the session started from that user.cfg. The ribbon must be on top straight after the start-up
  restore; then Reset Layout as above.
"""
import os
import sys
import time
import traceback

STAGE = os.environ.get("B4627_STAGE", "live").strip().lower() or "live"


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    from Gui import notices

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    TOP, LEFT = QtCore.Qt.TopDockWidgetArea, QtCore.Qt.LeftDockWidgetArea
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/MainWindow")
    window = FoamGui.getMainWindow()
    ribbon = window.findChild(QtWidgets.QDockWidget, "FoamCADRibbon")
    structure = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")

    def view_width():
        area = window.findChild(QtWidgets.QMdiArea)
        return area.width() if area is not None else window.centralWidget().width()

    def layout(label):
        state = {"ribbon": window.dockWidgetArea(ribbon).name, "ribbon_floating": ribbon.isFloating(),
                 "structure": window.dockWidgetArea(structure).name, "structure_visible": structure.isVisible(),
                 "structure_width": structure.width(), "view_width": view_width(), "window_width": window.width()}
        print("%s: %s" % (label, state), flush=True)
        return state

    def default_layout(label):
        state = layout(label)
        check("%s: the ribbon is in the top dock area, docked" % label,
              window.dockWidgetArea(ribbon) == TOP and not ribbon.isFloating())
        check("%s: Structure is in the left area and shown" % label,
              window.dockWidgetArea(structure) == LEFT and structure.isVisible())
        check("%s: the left area has its normal width (275..420 px): %d" % (label, structure.width()),
              275 <= structure.width() <= 420)
        check("%s: the 3D view has most of the window (%d of %d px)" % (label, state["view_width"],
                                                                         state["window_width"]),
              state["view_width"] >= 0.6 * state["window_width"])
        return state

    def bad_state():
        """The window state of the report: ribbon in the left area, left area 60% wide (the guard held off)."""
        ribbon.blockSignals(True)
        try:
            window.addDockWidget(LEFT, ribbon)
            settle(0.3)
            window.resizeDocks([structure], [int(window.width() * 0.6)], QtCore.Qt.Horizontal)
            settle(0.3)
            in_left = window.dockWidgetArea(ribbon) == LEFT
            state = bytes(window.saveState().toBase64()).decode("ascii")
        finally:
            ribbon.blockSignals(False)
        ribbon._foamcad_keep_on_top()
        settle(0.3)
        return state, in_left

    def reset_button():
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        for index in range(tabs.count()):
            if tabs.tabBar().tabData(index) == "Display":
                tabs.setCurrentIndex(index)
        settle(0.6)
        return window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_ui_reset-layout")

    def press_reset(label):
        button = reset_button()
        check("%s: Display > Panels has an enabled Reset Layout button" % label,
              button is not None and button.isEnabled())
        if button is None:
            return
        doc = FoamApp.ActiveDocument
        undo = doc.UndoCount if doc is not None else None
        before = len(notices.NOTICES.items)
        button.click()
        print("%s: right after the click: Structure %d px, view %d px" % (label, structure.width(), view_width()),
              flush=True)
        settle(0.05)
        saved = prefs.GetString("MainWindowState")
        left_docks = [(d.objectName(), d.isVisible(), d.width(), d.minimumWidth())
                      for d in window.findChildren(QtWidgets.QDockWidget)
                      if d.parentWidget() == window and window.dockWidgetArea(d) == LEFT]
        print("%s: at 50 ms: Structure %d px; left-area docks %s" % (label, structure.width(), left_docks), flush=True)
        check("%s: the saved MainWindowState is cleared (%d chars left)" % (label, len(saved)), saved == "")
        settle(1.0)
        said = [n.text for n in notices.NOTICES.items[before:]]
        check("%s: one status message says the layout was reset: %s" % (label, said),
              sum("Window layout reset" in text for text in said) == 1)
        if doc is not None:
            check("%s: no undo step (%s -> %s)" % (label, undo, doc.UndoCount), doc.UndoCount == undo)
        from Gui.ribbon import DOCK_CONTROLS, find_dock
        report = find_dock(*DOCK_CONTROLS["report-view"])
        check("%s: the Report dock is hidden" % label, report is None or not report.isVisible())
        default_layout(label + " after Reset Layout")
        for name in ("FoamCADRibbon", "FoamCADStructure", "FoamCADOptions"):
            dock = window.findChild(QtWidgets.QDockWidget, name)
            if dock is not None:
                check("%s: %s keeps its objectName" % (label, name), dock.objectName() == name)

    try:
        window.showMaximized()
        settle(1.5)
        check("the ribbon and Structure docks exist", ribbon is not None and structure is not None)
        check("the ribbon may only dock in the top area", ribbon.allowedAreas() == TOP)
        doc = FoamApp.newDocument("B4627")
        doc.addObject("Part::Box", "Box")
        doc.recompute()
        settle(0.5)
        if STAGE == "startup":
            state = layout("after the start-up restore of the bad state")
            check("start-up: the saved state put the left area at %d px (the bad state was loaded)"
                  % state["structure_width"], state["structure_width"] > 420)
            check("start-up: the ribbon is in the top dock area, docked",
                  window.dockWidgetArea(ribbon) == TOP and not ribbon.isFloating())
            press_reset("start-up")
        else:
            window.addDockWidget(LEFT, ribbon)
            settle(0.5)
            check("a move of the ribbon to the left area is undone at once",
                  window.dockWidgetArea(ribbon) == TOP)
            state, in_left = bad_state()
            check("the bad state was built with the ribbon in the left area", in_left)
            if STAGE == "seed":
                home = os.environ.get("FOAMCAD_USER_HOME", "")
                check("FOAMCAD_USER_HOME is set for the seed", bool(home))
                if home:
                    with open(os.path.join(home, "b4627_bad_state.b64"), "w", encoding="ascii") as fh:
                        fh.write(state)
            prefs.SetString("MainWindowState", state)  # the stock observer restores it after 100 ms
            settle(1.5)
            restored = layout("after the stock restore of the bad state")
            check("the stock restore applied the bad state (left area %d px)" % restored["structure_width"],
                  restored["structure_width"] > 420)
            check("after the stock restore the ribbon is in the top dock area, docked",
                  window.dockWidgetArea(ribbon) == TOP and not ribbon.isFloating())
            press_reset("live")
            # the next start: the state saved now (at exit) is this default layout
            window.addDockWidget(LEFT, ribbon)
            settle(0.5)
            check("after the reset a ribbon move is still undone", window.dockWidgetArea(ribbon) == TOP)
            if STAGE == "seed":
                FoamApp.saveParameter()  # the session ends without writing user.cfg; the runner edits this one
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for name in list(FoamApp.listDocuments()):
            if name.startswith("B4627"):
                try:
                    FoamApp.closeDocument(name)
                except Exception:  # noqa: BLE001 - already closed
                    pass
    print("BUG-4627 RESET LAYOUT GUI (%s): %d pass, %d fail" % (STAGE, passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug4627_reset_layout_gui_check"):
    sys.exit(main())
