# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3 N9-M1R2, BUG-1551 / BUG-1573 (arm with nothing selected).

Fillet, Chamfer, Pad, Pocket, Fill All Holes, Fix Topology, Fix All and Volume Extract used to print a hint and
do nothing when run with an empty selection. Now each arms as a persistent tool (command-then-select), like the
Pull family. Input route: the ribbon button is clicked with the real mouse (the tab is switched with a real tab
click when needed); edge picks are real canvas clicks. A body pick (the repair and volume tools take a whole
body, which has no canvas click target) is made with the selection API and is named as such in the output.
"""
import importlib.util
import sys
import traceback
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
passed = failed = 0

#: (name, command, pick kind, expected tool id). ``edge``: real canvas click on an edge; ``body``: selection API;
#: ``none``: arming only (a sketch fixture is not part of this check).
ROWS = [
    ("Fillet", "FoamCAD_Fillet", "edge", "Fillet"),
    ("Chamfer", "FoamCAD_Chamfer", "edge", "Chamfer"),
    ("Pad", "FoamCAD_Pad", "none", "Pad"),
    ("Pocket", "FoamCAD_Pocket", "none", "Pocket"),
    ("Fill All Holes", "FoamCAD_PrepFillHoles", "body", "Repair"),
    ("Fix Topology", "FoamCAD_PrepFixTopology", "body", "Repair"),
    ("Fix All", "FoamCAD_RepairFixAll", "body", "Repair"),
    ("Volume Extract", "FoamCAD_VolumeExtract", "body", "Volume"),
]

MENU_ENTRIES = ("FoamCAD_PrepFillHoles", "FoamCAD_PrepFixTopology")  # drop-down items, not toolbuttons


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)
    return ok


def load_campaign():
    path = MODULE / "Distribution" / "critical_campaign.py"
    spec = importlib.util.spec_from_file_location("w3_arm_cc", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    import FoamApp
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(MODULE))
    from Gui import options_host

    cc = load_campaign()
    ses = cc.Session({"seed": 20261032, "actions": 0, "out": "", "only": [], "session_seconds": 0,
                      "max_invalid_fraction": 1, "action_timeout_s": 60, "candidate": "", "hard_cap_factor": 2.0})
    Q = QtCore.Qt

    def snap():
        return options_host.lifecycle_snapshot()

    def esc_to_idle():
        for _ in range(4):
            if snap()["phase"] == "idle":
                break
            QtTest.QTest.keyClick(ses.canvas, Q.Key_Escape)
            ses.wait(250)

    def button_anywhere(action):
        """The ribbon button for *action*, switching tabs with real tab clicks until one is usable."""
        tabs = ses.window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")

        def find():
            for w in ses.window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + action):
                if w.isVisible() and w.isEnabled():
                    return w
            return None
        found = find()
        if found is not None or tabs is None:
            return found
        bar = tabs.tabBar()
        for i in range(tabs.count()):
            if not bar.isTabVisible(i):
                continue
            QtTest.QTest.mouseClick(bar, Q.LeftButton, Q.NoModifier, bar.tabRect(i).center())
            ses.wait(150)
            found = find()
            if found is not None:
                return found
        return None

    def menu_entry(command, label):
        """Open the drop-down that holds *command* (real click on the button's menu arrow) and click its entry."""
        tabs = ses.window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        bar = tabs.tabBar() if tabs is not None else None
        for i in range(tabs.count() if tabs is not None else 0):
            if not bar.isTabVisible(i):
                continue
            QtTest.QTest.mouseClick(bar, Q.LeftButton, Q.NoModifier, bar.tabRect(i).center())
            ses.wait(150)
            for owner in ses.window.findChildren(QtWidgets.QToolButton):
                menu = owner.menu()
                if menu is None or not owner.isVisible():
                    continue
                for action in menu.actions():
                    if action.text().replace("&", "") == label:
                        menu.popup(owner.mapToGlobal(owner.rect().bottomLeft()))  # showMenu() blocks in its own loop
                        ses.wait(300)
                        QtTest.QTest.mouseClick(menu, Q.LeftButton, Q.NoModifier, menu.actionGeometry(action).center())
                        ses.wait(500)
                        return True
        return False

    try:
        ses.new_scene(0)
        pool = list(ses.pool)
        for number, (name, command, pick, tool_id) in enumerate(ROWS):
            spec = pool[number % len(pool)]
            tag = name + ": "
            print("---- row %s" % name, flush=True)
            try:
                esc_to_idle()
                ses.Gui.Selection.clearSelection()
                ses.wait(150)
                undo0 = ses.doc.UndoCount
                button = button_anywhere(command)
                if button is None and command in MENU_ENTRIES:
                    # a drop-down entry (QAction in a button's menu): open the menu and click the entry
                    if not check(tag + "the menu entry exists and is usable", menu_entry(command, name)):
                        continue
                else:
                    if not check(tag + "a ribbon button exists and is usable", button is not None):
                        continue
                    QtTest.QTest.mouseClick(button, Q.LeftButton)
                    ses.wait(500)
                state = snap()
                check(tag + "with nothing selected the command arms (phase targeting, tool %r)" % tool_id,
                      state["phase"] == "targeting" and state["armed"] == tool_id, state)
                check(tag + "arming added no undo step and changed no geometry", ses.doc.UndoCount == undo0)
                if pick == "edge":
                    found = ses.visible_edges(spec["name"])
                    index, point, _ = found[0]
                    QtTest.QTest.mouseMove(ses.canvas, point)
                    ses.wait(150)
                    ses.click_canvas(point)
                    ses.wait_dock(8.0) if snap()["phase"] != "editing" else None
                    ses.wait(500)
                    state = snap()
                    check(tag + "an edge pick opens the form (phase editing)", state["phase"] == "editing", state)
                elif pick == "body":
                    ses.Gui.Selection.addSelection(ses.doc.Name, spec["name"])  # selection API: no canvas target
                    ses.wait(900)
                    state = snap()
                    check(tag + "a body pick (selection API) opens the form (phase editing)",
                          state["phase"] == "editing", state)
                QtTest.QTest.keyClick(ses.canvas, Q.Key_Escape)
                ses.wait(400)
                esc_to_idle()
                check(tag + "Esc ends in idle with no form", snap()["phase"] == "idle" and ses.dock() is None, snap())
                check(tag + "no undo step after the whole exchange", ses.doc.UndoCount == undo0)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                check(tag + "row completes without exception", False)
                try:
                    esc_to_idle()
                except Exception:  # noqa: BLE001
                    pass
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("check completes without exception", False)
    finally:
        try:
            esc_to_idle()
        except Exception:  # noqa: BLE001
            pass
        if ses.doc is not None:
            try:
                FoamApp.closeDocument(ses.doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("W3 ARM GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_m1r2_arm_gui_check"):
    sys.exit(main())
