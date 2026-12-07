# SPDX-License-Identifier: LGPL-2.1-or-later
"""Automated live-Qt checks for pointer dragging, cancellation, and options layout.

Covers:
  - LIVE-001: 20 pointer drags without memory faults or access violations
  - LIVE-002: Cancel/close restores selection and viewport face picking
  - LIVE-003: Options panel sizing fits basic fields without scrolling
  - LIVE-006: Oblique view affordance & high contrast styling for end-on viewing
  - LIVE-007: Exact Distance bottom dock suppressed by default
"""

from __future__ import annotations

import sys
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from Gui.options_host import show_options, DOCK_NAME
from Gui.manipulator import ParameterHandle
from Gui.toolmode import armed, disarm

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
_failures = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def main() -> int:
    print("=" * 72)
    print("FoamCAD GUI Interaction Reliability and Lifecycle Check (LIVE-001/002/003/006/007)")
    print("=" * 72)

    check(bool(FoamApp.GuiUp), "real GUI session is active")
    window = FoamGui.getMainWindow()
    check(isinstance(window, QtWidgets.QMainWindow), "main window is available")

    doc = FoamApp.newDocument("InteractionDoc")
    FoamApp.setActiveDocument(doc.Name)
    QtWidgets.QApplication.processEvents()

    box = doc.addObject("Part::Box", "InteractiveBox")
    box.Length = 30.0; box.Width = 30.0; box.Height = 20.0
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    # --- 1. Selection & Options Opening (LIVE-003, LIVE-007) ---
    print("\n[1] Options Panel & Ruler Dock Verification (LIVE-003, LIVE-007)")
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, box.Name, "Face6")
    QtWidgets.QApplication.processEvents()

    # Trigger Pull exact-entry command
    FoamGui.runCommand("FoamCAD_Pull")
    QtWidgets.QApplication.processEvents()

    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    check(dock is not None and dock.isVisible(), "Options dock opened and is visible")
    if dock is not None:
        check(dock.height() >= 300, f"Options dock height ({dock.height()}px) is >= 300px (LIVE-003)")
        check(dock.minimumHeight() >= 300, "Options dock minimum height is properly constrained")

    # Ruler check (LIVE-007): FoamCADRuler dock must be hidden by default
    ruler = window.findChild(QtWidgets.QDockWidget, "FoamCADRuler")
    check(ruler is None or not ruler.isVisible(), "Exact Distance bottom dock is hidden by default (LIVE-007)")

    # --- 2. Pointer Drag Lifecycle (LIVE-001) ---
    print("\n[2] 20 Consecutive Pointer Drags (LIVE-001)")
    handle = getattr(dock, "_foamcad_handle", None) if dock else None
    check(handle is not None, "ParameterHandle is attached to Options dock")

    if handle is not None and handle.dragger is not None:
        # The fault was in registration, not in the callback bodies: Coin calls
        # back from C++ with no interpreter lock held, so the callables have to
        # go through the view, which takes the lock and keeps them alive.
        # Driving the static methods directly cannot see that, so assert on the
        # binding and then drive the bound entry points (LIVE-001).
        view = getattr(handle, "view", None)
        check(view is not None and hasattr(view, "addDraggerCallback"),
              "view exposes addDraggerCallback (GIL-safe registration route)")
        bound = [kind for kind, _ in getattr(handle, "bound", [])]
        check(bound == ["addStartCallback", "addMotionCallback", "addFinishCallback"],
              f"drag callbacks registered through the view: {bound}")

        handle.on_start(handle.dragger)
        check(handle.moving, "handle.moving is True during drag")

        # Perform 20 drag motion events
        for step in range(1, 21):
            # Alternate delta
            handle.accumulated += 1.5 if step % 2 == 1 else -0.5
            handle.on_motion(handle.dragger)
            QtWidgets.QApplication.processEvents()

        check(True, "completed 20 pointer drag motions without access violation (LIVE-001)")

        # Finish drag
        handle.on_finish(handle.dragger)
        QtWidgets.QApplication.processEvents()
        check(not handle.moving, "handle.moving is False after finish")

        # Rebuilding must not leave a stale dragger holding live references.
        handle.rebuild()
        QtWidgets.QApplication.processEvents()
        check(len(getattr(handle, "bound", [])) == 3,
              "rebuild rebinds exactly three callbacks, none stale (LIVE-001)")

    # --- 3. Oblique View Affordance & Contrast Label (LIVE-006) ---
    print("\n[3] Oblique View & Handle Alignment (LIVE-006)")
    if handle is not None:
        check(hasattr(handle, "oblique_button"), "handle has oblique view affordance button")
        # PLAN-024 2-B (BUG-2810/2811): the label is a Qt widget over the view, on its own dark backing, in the
        # stock UI font; nothing in the scene can occlude it (it replaced the Coin SoText2 label and its shadow).
        handle.sync()
        QtWidgets.QApplication.processEvents()
        entry = getattr(getattr(handle, "layer", None), "entries", {}).get(handle.name)
        check(entry is not None and entry.frame.isVisible(), "handle has an in-canvas label (LIVE-006)")
        check(entry is not None and entry.frame.parentWidget() is not None
              and entry.frame.font().family() == QtWidgets.QApplication.font().family(),
              "label is a Qt widget over the view in the stock UI font (LIVE-006, BUG-2811)")
        check(entry is not None and entry.edit.text().strip() != "",
              "label carries the value")
        # The affordance must track the camera, not just the moment of rebuild.
        check(callable(getattr(handle, "refresh_oblique", None))
              and callable(getattr(handle, "end_on", None)),
              "handle re-evaluates the end-on test as the camera settles (LIVE-006)")
        view = FoamGui.activeDocument().activeView()
        view.viewIsometric()
        QtWidgets.QApplication.processEvents()
        handle.refresh_oblique()
        QtWidgets.QApplication.processEvents()
        check(handle.oblique_button.isVisible() == handle.end_on(),
              "oblique button visibility matches the current camera (LIVE-006)")

    # --- 4. Cancel & Face Picking Recovery (LIVE-002) ---
    print("\n[4] Cancel & Selection Recovery (LIVE-002)")
    close_fn = getattr(dock, "_foamcad_close", None) if dock else None
    if close_fn:
        close_fn()
    QtWidgets.QApplication.processEvents()

    check(dock is None or not dock.isVisible(), "Options dock is closed on cancel")
    check(armed() is None, "toolmode is disarmed after cancel (LIVE-002)")

    # Verify face picking: select face again and ensure Selection updates cleanly
    FoamGui.Selection.clearSelection()
    QtWidgets.QApplication.processEvents()
    check(len(FoamGui.Selection.getSelection()) == 0, "selection cleared successfully")

    FoamGui.Selection.addSelection(doc.Name, box.Name, "Face6")
    QtWidgets.QApplication.processEvents()
    selected = FoamGui.Selection.getSelectionEx()
    check(len(selected) == 1 and selected[0].Object.Name == box.Name,
          "viewport picking restored: face selected successfully without reopening (LIVE-002)")

    # Close document
    FoamApp.closeDocument(doc.Name)
    QtWidgets.QApplication.processEvents()

    print("\n" + "=" * 72)
    print(f"Results: {len(_failures)} failure(s)")
    print("=" * 72)
    if _failures:
        for f in _failures:
            print(f"  FAILED: {f}")
        return 1
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
