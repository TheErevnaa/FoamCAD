# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2579 / BUG-2580: the sketch ghost and the interaction LOD state never outlive their view or document.

Both kept per-document view state found in the BUG-2576 audit:

* BUG-2579, `Gui/sketch_tools._GHOST_SCENES`: the ghost (show_polylines, the path the sketch Offset / Fillet and
  Draft previews draw through) is drawn, the document closed, and a new document of the same name opened: nothing
  is stored, and a ghost drawn there lands in the new view and clear_ghost takes it out.
* BUG-2580, `Gui/interaction_lod._STATES`: with Fast Orbit on at a threshold of 1 body the 1 s timer attaches a
  state to the view; closing the document drops it; the reopened name gets a new state for its own view. A second
  view of an open document is closed and its state is dropped while the document stays open.

Run with ``Distribution/gui_evidence.py --script Test/bug2579_2580_doc_scoped_gui_check.py``.
"""
import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

from Gui import interaction_lod as lod
from Gui import sketch_tools

NAME = "Bug2579"
failed = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=150):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def new_doc(boxes=0):
    doc = App.newDocument(NAME)
    App.setActiveDocument(doc.Name)
    for i in range(boxes):
        box = doc.addObject("Part::Box", "Box%d" % i)
        box.Placement.Base.x = 30.0 * i
    doc.recompute()
    Gui.activeDocument().activeView().viewAxonometric()
    settle(300)
    return doc


def close_doc(doc):
    Gui.Selection.clearSelection()
    App.closeDocument(doc.Name)
    settle(400)


def in_scene(node):
    view = Gui.activeView()
    return node is not None and view is not None and view.getSceneGraph().findChild(node) >= 0


def ghost():
    print("\nBUG-2579 sketch ghost", flush=True)
    line = [[(0.0, 0.0, 0.0), (20.0, 0.0, 0.0), (20.0, 20.0, 0.0)]]
    doc = new_doc()
    sketch_tools.show_polylines(line)
    first = sketch_tools._GHOST["node"]
    check(in_scene(first) and list(sketch_tools._GHOST_SCENES._entries) == [NAME],
          "the ghost is drawn in the view and stored for %s (%s)" % (NAME, list(sketch_tools._GHOST_SCENES._entries)))
    close_doc(doc)
    check(not sketch_tools._GHOST_SCENES._entries and sketch_tools._GHOST["node"] is None,
          "closing the document drops the ghost (stored %s)" % list(sketch_tools._GHOST_SCENES._entries))

    doc = new_doc()
    check(doc.Name == NAME and not sketch_tools._GHOST_SCENES._entries,
          "the new %s starts with no ghost stored" % doc.Name)
    sketch_tools.show_polylines(line)
    second = sketch_tools._GHOST["node"]
    check(second is not first and in_scene(second), "a ghost drawn there lands in the new view")
    sketch_tools.clear_ghost()
    check(not in_scene(second) and not sketch_tools._GHOST_SCENES._entries and sketch_tools._GHOST["node"] is None,
          "clear_ghost takes it out of the new view and stores nothing")
    close_doc(doc)


def wait_state(seconds=8.0, view=None):
    for _ in range(int(seconds * 1000 / 250)):
        settle(250)
        state = lod.state_for_active_view()
        if state is not None and (view is None or state.view is view):
            return state
    return lod.state_for_active_view()


def lod_states():
    print("\nBUG-2580 interaction LOD states", flush=True)
    prefs = App.ParamGet(lod.ROOT)
    prefs.SetBool("FastOrbit", True)
    prefs.SetInt("FastOrbitMinObjects", 1)
    try:
        doc = new_doc(boxes=2)
        first = wait_state()
        check(first is not None and [k[0] for k in lod._STATES._entries] == [NAME],
              "Fast Orbit attaches a state to the view of %s (%s)" % (NAME, list(lod._STATES._entries)))
        close_doc(doc)
        check(not lod._STATES._entries, "closing the document drops its state (stored %s)" % list(lod._STATES._entries))

        doc = new_doc(boxes=2)
        view = Gui.activeView()
        second = wait_state(view=view)
        check(second is not None and second is not first and second.view is view
              and len(lod._STATES._entries) == 1,
              "the reopened %s gets a new state for its own view (stored %d)" % (doc.Name, len(lod._STATES._entries)))

        Gui.runCommand("Std_ViewCreate")
        settle(400)
        extra = Gui.activeView()
        third = wait_state(view=extra)
        check(third is not None and third.view is extra and len(lod._STATES._entries) == 2,
              "a second view of the open document gets its own state (stored %d)" % len(lod._STATES._entries))
        Gui.getMainWindow().closeActiveWindow()
        settle(400)
        for _ in range(12):  # the timer's next tick drops the closed view's state
            settle(250)
            if len(lod._STATES._entries) == 1:
                break
        left = [lod._STATES._entries[k][1] for k in lod._STATES._entries]
        check(len(left) == 1 and left[0] is second,
              "closing that view drops its state; the document's first view keeps its own (stored %d)" % len(left))
        close_doc(doc)
        check(not lod._STATES._entries, "closing the document leaves no state (stored %s)" % list(lod._STATES._entries))
    finally:
        prefs.RemBool("FastOrbit")  # back to the defaults, as m4pc_lod_check leaves them
        prefs.RemInt("FastOrbitMinObjects")


try:
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    ghost()
    lod_states()
except Exception as exc:
    failed.append("raised %r" % exc)
    raise
finally:
    print("BUG-2579/2580 DOC SCOPED STATE: %s" % ("FAILED: %s" % failed if failed else "PASSED"), flush=True)
if failed:
    raise RuntimeError("BUG-2579/2580 check failed: %s" % failed)
