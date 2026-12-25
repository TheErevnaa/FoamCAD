# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4920: a tool that knows its own 3D view uses it, also while FoamCAD's window is not the active one.

``QMdiArea.activeSubWindow()`` is None then (FoamCAD is minimised, or a document opens while another application is
in front, as when an agent drives it), and Capture Image at the window's size asked it. An in-canvas handle read the
direction of the view in front, not of its own. The view a view tool or a capture puts back and the open Dependency
Graph also ask it; they are right all the same, and stay checked here.

Run: python Distribution/gui_evidence.py --script Test/bug4920_own_view_gui_check.py
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import App, Gui, OUT, box, check, finish, note, settle, view_of  # noqa: E402
from PySide6 import QtGui, QtWidgets  # noqa: E402

WINDOW = Gui.getMainWindow()
AREA = WINDOW.findChild(QtWidgets.QMdiArea)


def tab_of(doc):
    canvas = view_of(doc).graphicsView()
    return next(w for w in AREA.subWindowList() if w.isAncestorOf(canvas))


def inactive_on(doc):
    """*doc*'s view is the one in front of a minimised FoamCAD: Qt then names no active sub-window."""
    WINDOW.showMaximized()
    AREA.setActiveSubWindow(tab_of(doc))
    settle(300)
    WINDOW.showMinimized()
    settle(300)
    active, current = AREA.activeSubWindow(), AREA.currentSubWindow()
    note("active %s, current %s" % (active and active.windowTitle(), current and current.windowTitle()))
    return active is None and current is tab_of(doc)


def document(name, x):
    doc = App.newDocument(name)
    box(doc, "Box", x, 0, 0, 20, 20, 20)
    doc.recompute()
    view_of(doc).setAnimationEnabled(False)
    settle(400)
    return doc


def main():
    from Gui import agent_session, commands_display, commands_views, manipulator, view_tools
    first, second = document("OwnA", 0), document("OwnB", 100)
    view_of(first).viewTop()
    view_of(second).viewFront()
    settle(300)

    # an in-canvas handle of the first document while the second is in front: +Z is end-on in the first view only
    handle = types.SimpleNamespace(direction=App.Vector(0, 0, 1), view=view_of(first))
    front = App.ActiveDocument.Name
    check(front == second.Name and manipulator.ParameterHandle.end_on(handle),
          "a handle reads the direction of its own view (%s in front)" % front)
    axis = manipulator.ParameterHandle._drawn_axis(handle, handle.direction, "angle")
    check(max(abs(a - b) for a, b in zip(axis, (0, 0, 1))) < 1e-6,
          "an angle ring faces the camera of its own view (axis %s)" % (tuple(round(c, 3) for c in axis),))

    check(inactive_on(second), "set-up: no active sub-window, one current")
    size = view_of(second).graphicsView().size()
    path = OUT / "own.png"
    commands_views.save_image(str(path), None, "Current", view_of(second))
    image = QtGui.QImage(str(path))
    check((image.width(), image.height()) == (size.width(), size.height()),
          "an image at the window's size has it: %dx%d, view %dx%d"
          % (image.width(), image.height(), size.width(), size.height()))

    for label, use in (("a view tool", lambda: view_tools._Active(first).__enter__().__exit__()),
                       ("a shaded capture", lambda: agent_session.capture_view(
                           first, {"path": str(OUT / "shaded.png"), "display": "shaded",
                                   "width": 320, "height": 240}))):
        ready = inactive_on(second)
        use()
        settle(200)
        check(ready and AREA.currentSubWindow() is tab_of(second), label + " puts the person's view back in front")

    if commands_display.graphviz_available():
        inactive_on(second)
        count = len(AREA.subWindowList())
        for _ in range(2):
            WINDOW.showMinimized()
            Gui.runCommand("FoamCAD_DependencyGraph")
            settle(3000)
        check(len(AREA.subWindowList()) == count + 1, "the Dependency Graph command opens one tab, not one per click "
              "(%d -> %d)" % (count, len(AREA.subWindowList())))
    else:
        note("NOT CHECKED: Dependency Graph (no Graphviz on this machine)")
    WINDOW.showMaximized()
    for name in (first.Name, second.Name):
        App.closeDocument(name)


try:
    main()
except Exception as exc:  # noqa: BLE001 - the record names it
    import traceback
    traceback.print_exc()
    check(False, "the check ran to its end (%s)" % exc)
finish("bug4920_own_view_gui_check")
