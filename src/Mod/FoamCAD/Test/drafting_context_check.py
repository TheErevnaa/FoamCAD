# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-991 in the live GUI: Drafting buttons enable from the selected object kind, and the Split tool's click runs
the facade op, so an open wire splits into two open wires in one undo step. Also reproduces the stock Draft.split
open-wire behaviour. Run with ``Distribution/gui_evidence.py --script Test/drafting_context_check.py``."""
import sys
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

failed = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def settle(times=1):
    for _ in range(times):
        QtWidgets.QApplication.processEvents()
        Gui.updateGui()


def run():
    for candidate in (Path(__file__).resolve().parent.parent if "__file__" in globals() else None,
                      Path(App.getHomePath()) / "Mod" / "FoamCAD"):
        if candidate is not None and (candidate / "foamcad").exists():
            sys.path.insert(0, str(candidate))
            break
    from Gui import commands_drafting, ribbon

    doc = App.newDocument("DraftCtx")
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    window = Gui.getMainWindow()
    deadline = time.time() + 40
    while time.time() < deadline:
        settle()
        if "Draft_Split" in set(Gui.listCommands()) and window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs"):
            break
        QtTest.QTest.qWait(500)
    settle(5)

    def button(action):
        """The ribbon control for ``action``: its button, or (Split, Path Array) its dropdown menu entry."""
        found = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action)
        if found is not None:
            return found
        return next((item for menu in window.findChildren(QtWidgets.QMenu) for item in menu.actions()
                     if getattr(item, "_foamcad_action_name", "") == action), None)

    def refresh():
        ribbon._refresh_button_actions()
        settle()

    import Draft
    import Part  # noqa: F401
    V = App.Vector

    # --- reproduce stock Draft.split on an open wire (edge 2 = (10,0)-(10,10), split at (10,5))
    probe = Draft.make_wire([V(0, 0, 0), V(10, 0, 0), V(10, 10, 0)], closed=False, face=False)
    doc.recompute()
    try:
        new = Draft.split(probe, V(10, 5, 0), 2)
        doc.recompute()
        lengths = sorted(round(o.Shape.Length, 6) for o in (probe, new) if o is not None)
        print("[INFO] stock Draft.split open wire -> %s" % lengths, flush=True)
        check(lengths == [5.0, 15.0], "stock Draft.split splits an open wire to 5 + 15 (got %s)" % lengths)
    except Exception as exc:  # noqa: BLE001 - this is the original BUG-991 failure
        print("[INFO] stock Draft.split open wire RAISED %r" % exc, flush=True)
        check(False, "stock Draft.split on an open wire raised %r" % exc)
    doc.removeObject(probe.Name)

    # --- gating
    Gui.Selection.clearSelection()
    refresh()
    for action in ("Draft_Split", "Draft_Join", "Draft_Upgrade", "Draft_PathArray"):
        b = button(action)
        check(b is not None and not b.isEnabled() and "select" in (b.toolTip() or "").lower(),
              "%s is disabled with a reason and no selection (tip: %s)" % (action, b.toolTip()[-80:] if b else None))
    check(button("Draft_Line").isEnabled(), "Draft_Line stays enabled with no selection")
    wire = Draft.make_wire([V(0, 50, 0), V(10, 50, 0), V(10, 60, 0)], closed=False, face=False)
    circle = Draft.make_circle(5)
    doc.recompute()
    Gui.Selection.addSelection(circle)
    refresh()
    check(not button("Draft_Split").isEnabled(), "Split stays disabled with only a circle selected")
    check(button("Draft_Upgrade").isEnabled(), "Upgrade enables for a circle (has geometry)")
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(wire)
    refresh()
    check(button("Draft_Split").isEnabled(), "Split enables with a wire selected")
    check(button("Draft_Join").isEnabled(), "Join enables with a wire selected")

    # --- the Split tool's click through the facade
    check(commands_drafting.route_split_through_facade(), "the stock Split tool is routed through the facade")
    from draftguitools import gui_split

    tool = gui_split.Split()
    tool.call = None
    tool.end_callbacks = lambda *_a, **_k: None
    tool.finish = lambda *_a, **_k: None
    tool.point = V(10, 55, 0)
    before_objects, before_undo = {o.Name for o in doc.Objects}, doc.UndoCount
    tool.proceed({"Object": wire.Name, "Component": "Edge2"})
    settle(5)
    deadline = time.time() + 20
    while time.time() < deadline and len(doc.Objects) == len(before_objects):
        QtTest.QTest.qWait(250)
        settle()
    new = [o for o in doc.Objects if o.Name not in before_objects]
    wires = [wire] + [o for o in new if hasattr(o, "Points")]
    lengths = sorted(round(o.Shape.Length, 6) for o in wires)
    check(lengths == [5.0, 15.0] and not any(o.Shape.isClosed() for o in wires),
          "Split click on an open wire gives two open wires 5 + 15 (%s)" % lengths)
    check(doc.UndoCount == before_undo + 1, "one undo step (%d -> %d)" % (before_undo, doc.UndoCount))
    doc.undo()
    doc.recompute()
    check(abs(wire.Shape.Length - 20.0) < 1e-6 and not [o for o in doc.Objects if o.Name in {n.Name for n in new}],
          "undo restores the single 20 mm wire")
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    failed.append("raised %r" % exc)
finally:
    print("DRAFTING CONTEXT CHECK: %s" % ("FAILED: %s" % failed if failed else "PASSED"), flush=True)
if failed:
    raise RuntimeError("drafting context check failed: %s" % failed)
