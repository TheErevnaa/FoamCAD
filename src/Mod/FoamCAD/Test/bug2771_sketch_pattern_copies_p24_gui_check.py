# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-A, BUG-2771: the Sketch Linear / Circular Pattern entries start the stock Move / Rotate tool with
Copies raised to 2 / 3, and the picks then make that many copies (live).

Baseline fault (PLAN-023 L2-016, confirmed by V1): the Copies preset is never applied, the stock tool opens with
Copies 0 and so moves the geometry instead of copying it (preset_copies looked for a `labelParameterOne` that the
stock tool widget does not have, and a programmatic setValue would not have reached the tool anyway).

Fixture over MCP (facade): sketch SP on XY with the line (-20,-10)->(20,-10). Entering edit, selecting Edge1 and
setting a top orthographic camera are fixture set-up on the GUI thread; reading the Copies box and the sketch
geometry are reads on the GUI thread (the input tools do not report them). The tools are opened by their ribbon
entries and the picks are input_pointer clicks at model points.
Run: python <gui_slot.py> <token> --runtime b --script Test/bug2771_sketch_pattern_copies_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def arm(doc):
    import FoamGui
    FoamGui.Selection.clearSelection()
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is None:
        gdoc.setEdit("SP")
    view = gdoc.ActiveView
    animated = view.isAnimationEnabled()
    view.setAnimationEnabled(False)  # a turn still running moves the camera set below
    view.viewTop()
    view.setAnimationEnabled(animated)
    view.setCameraType("Orthographic")
    view.getCameraNode().height.setValue(80)
    view.getCameraNode().position.setValue(0, 0, 100)
    FoamGui.Selection.addSelection(doc.Name, "SP", "Edge1")
    return [s.SubElementNames for s in FoamGui.Selection.getSelectionEx(doc.Name)]


def copies_box(doc):
    from PySide6 import QtWidgets
    import FoamGui
    for box in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox, "parameterOne"):
        label = box.parent().findChild(QtWidgets.QLabel, "label") if box.parent() else None
        if box.isVisible() and label is not None and "Copies" in label.text():
            return box.text()
    return None


def lines(doc):
    sk = doc.getObject("SP")
    return [(round(g.StartPoint.x, 2), round(g.StartPoint.y, 2), round(g.EndPoint.x, 2), round(g.EndPoint.y, 2))
            for i, g in enumerate(sk.Geometry) if type(g).__name__ == "LineSegment" and not sk.getConstruction(i)]


def reset(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()
    sk = doc.getObject("SP")
    while sk.GeometryCount > 1:
        sk.delGeometry(sk.GeometryCount - 1)
    doc.recompute()
    return sk.GeometryCount


def count(text):
    try:
        return int(float(str(text).replace(",", ".").split()[0]))
    except (TypeError, ValueError, IndexError):
        return None


def case(live, lane, action, label, want, picks):
    lane.note("%s: selection %s" % (label, live.gui(arm)))
    out, err = live.open_tool(action)
    live.ptr(action="move", point=[0, 30, 0], wait_ms=600)  # the stock widget appears with the first view event
    shown = live.gui(copies_box)
    live.shot("%s-open" % label)
    lane.note("%s: open %s, Copies box %r" % (label, str(out)[:160], shown))
    lane.check(count(shown) == want, "%s: the tool opens with Copies %d" % (label, want), "shown %r" % shown)
    for x, y in picks:
        live.ptr(action="click", point=[x, y, 0], wait_ms=500)
    made = live.gui(lines)
    live.shot("%s-after" % label)
    lane.check(len(made) == want + 1, "%s: the picks make %d copies (%d lines)" % (label, want, want + 1),
               "lines %s" % made)
    live.esc_to_idle()
    live.gui(reset)


def scenario(live, lane):
    mm = live.mm
    P = lambda x, y: [mm(x), mm(y)]  # noqa: E731
    ok = live.ex("CAD.SKETCH.CREATE", name="SP", plane="XY")[0]
    ok = ok and live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch="SP", geometry="line", start=P(-20, -10),
                        end=P(20, -10))[0]
    if not lane.check(ok and len(live.gui(lines)) == 1, "fixture: one line in SP"):
        return
    case(live, lane, "FoamCAD_SketchLinearPattern", "linear", 2, [(-30, 5), (-30, 12)])
    case(live, lane, "FoamCAD_SketchCircularPattern", "circular", 3, [(-30, 15), (-20, 15), (-30, 25)])


L.run(scenario, "bug2771_sketch_pattern_copies_p24_gui_check")
