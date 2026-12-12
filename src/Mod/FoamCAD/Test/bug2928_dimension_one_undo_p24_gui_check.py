# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-A, BUG-2928 / BUG-2929: a dimension placed and typed in the value box is one undo step, and Smart
Dimension on a pre-selected line applies the typed value once it is placed (live).

BUG-2928 baseline (23A A-L2a-006): Constrain Distance on a pre-selected line, type 20, Enter: the first Ctrl+Z
leaves the constraint, the second removes it (two steps: 'Add length constraint' committed when the command
returned, then 'Scale geometries' for the typed value; W1/A/dims/dim_probe_result.json). Fixed by the core patch
W1/A/PATCH-core-sketcher-dimension-undo-bug2928.diff, so this half fails until the lead builds it.
BUG-2929 (23A A-L2a-007): with a pre-selected line, Smart Dimension follows the pointer until a click places it (as
the stock tool and SolidWorks do); the 23A run typed without placing it, so no value box existed. This half places
it with a click and checks the typed value is applied in one step.

Fixture over MCP (facade): sketches SD and SE on XY, each with the line (-14,-6)->(14,4) (no other constraint, so
the first dimension auto-scales the sketch, the Sketcher's AutoScaleMode default). Entering edit, selecting Edge1
and setting a top orthographic camera are fixture set-up on the GUI thread; constraints are read on the GUI thread.
Tools are opened from the ribbon, the value is typed with input_keys, undo is Ctrl+Z on the view.
Run: python <gui_slot.py> <token> --runtime b --script Test/bug2928_dimension_one_undo_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def armer(name):
    def arm(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is not None:
            gdoc.resetEdit()
        gdoc.setEdit(name)
        view = gdoc.ActiveView
        animated = view.isAnimationEnabled()
        view.setAnimationEnabled(False)  # a turn still running moves the camera set below
        view.viewTop()
        view.setAnimationEnabled(animated)
        view.setCameraType("Orthographic")
        view.getCameraNode().height.setValue(60)
        view.getCameraNode().position.setValue(0, 0, 100)
        FoamGui.Selection.addSelection(doc.Name, name, "Edge1")
        return [s.SubElementNames for s in FoamGui.Selection.getSelectionEx(doc.Name)]
    return arm


def dims(name):
    def read(doc):
        sk = doc.getObject(name)
        return [(c.Type, round(c.Value, 4)) for c in sk.Constraints if c.Type.startswith(("Distance", "Radius"))]
    return read


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def case(live, lane, label, sketch, action, place):
    lane.note("%s: selection %s" % (label, live.gui(armer(sketch))))
    undo0 = live.undo()
    live.tab("Sketch")
    # the button's upper-left part (as the 23A run): its default action, not the menu of the other dimensions
    out, _err = live.ptr(action="click", widget="FoamCADRibbon_" + action, point=[6, 14], wait_ms=800)
    lane.note("%s: ribbon click %s" % (label, str(out)[:200]))
    if place is not None:
        live.ptr(action="move", point=[place[0] + 1, place[1] + 1, 0], wait_ms=200)
        live.ptr(action="click", point=[place[0], place[1], 0], wait_ms=600)
    st = live.ui()
    lane.note("%s: focus %s" % (label, st.get("focus")))
    live.typ("20", wait_ms=200)
    live.keys("Return", wait_ms=1200)
    live.shot("%s-typed" % label)
    made = live.gui(dims(sketch))
    lane.check(len(made) == 1 and abs(made[0][1] - 20) < 1e-6, "%s: the typed value 20 is applied" % label,
               "dimensions %s" % made)
    if place is not None:  # Smart Dimension stays armed: one Esc disarms it (a second would leave the sketch)
        live.keys("Escape", wait_ms=600)
    undo1 = live.undo()
    lane.check(undo1 == (undo0 or 0) + 1, "%s: placing and typing is one undo step (%s -> %s)" % (label, undo0, undo1))
    if made and undo1 is not None and undo0 is not None and undo1 > undo0:  # never undo the fixture
        live.keys("Ctrl+Z", target="view", wait_ms=800)
        lane.check(live.gui(dims(sketch)) == [], "%s: one Ctrl+Z removes the dimension" % label,
                   "after Ctrl+Z %s" % live.gui(dims(sketch)))
    live.gui(leave)


def scenario(live, lane):
    mm = live.mm
    P = lambda x, y: [mm(x), mm(y)]  # noqa: E731
    ok = True
    for name in ("SD", "SE"):
        ok = ok and live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")[0]
        ok = ok and live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=P(-14, -6),
                            end=P(14, 4))[0]
    if not lane.check(ok, "fixture: sketches SD and SE with one line each"):
        return
    case(live, lane, "constrain-distance", "SD", "Sketcher_ConstrainDistance", None)  # BUG-2928
    case(live, lane, "smart-dimension", "SE", "Sketcher_Dimension", (4, 6))  # BUG-2929, placed by a click


L.run(scenario, "bug2928_dimension_one_undo_p24_gui_check")
