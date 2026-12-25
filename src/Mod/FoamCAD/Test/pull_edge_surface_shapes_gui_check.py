# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037: Pull on an edge, Action Surface, on the edge of a hole, the border of a sheet and a chain of edges; what
the preview colours in a part, beside a linked copy, hidden or not (BUG-4988, 4997, 5004), and between bodies that refer
to each other (BUG-5009, 5015); an open sketch in a moved Body pulled as a curve (BUG-4987).

Real clicks and drags. ``pull_edge_surface_gui_check.py`` has the plain edge, the padded circle, the options, a turned
part and linked copies.

Run: python Distribution/gui_evidence.py --script Test/pull_edge_surface_shapes_gui_check.py
"""
import sys
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _edge_surface_live import (SIZE, box_of, check, choose, commit, drag, edge_card, field, finish, frame,  # noqa: E402
                                keys, near, new_document, panel, pointer, preview, preview_box, pull_edge, result,
                                settle, shot, surface, to_world, until)
from Gui.dimension_edit import open_dimension  # noqa: E402

V = App.Vector


def edge_at(shape, *centre):
    return next(i for i, e in enumerate(shape.Edges, 1) if (e.CenterOfMass - V(*centre)).Length < 1e-6)


def close_card():
    while panel() is not None:
        keys("Escape")


def pulled(label, body, expect, before, undo0):
    """Drag the arrow of an open Surface card, commit; the surface is where *expect*(height) says."""
    moved = drag(SIZE)
    check(moved is not None and moved[1] is not None and moved[1] > moved[0] + 0.5,
          "%s: dragging the arrow grows the surface" % label, moved)
    height = field(SIZE).value()
    until(lambda: near(preview_box(), expect(height)), 15.0)
    shot(label.replace(" ", "-"))
    world = commit(label, body, body.Shape.Volume, before, undo0)
    check(world is not None and near(box_of(world), expect(height)), "%s: the surface leaves from the edge" % label,
          world and (box_of(world), expect(height)))
    close_card()
    return world


# 1: the edge of a hole
doc = new_document("EdgeSurfaceHole")
plate = doc.addObject("Part::Feature", "Plate")
plate.Shape = Part.makeBox(60, 60, 10).cut(Part.makeCylinder(15, 10, V(30, 30, 0)))
frame()
rim = edge_at(plate.Shape, 30, 30, 10)
before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
near_side = 15 * 0.5 ** 0.5
if pull_edge("hole edge", (30 - near_side, 30 + near_side, 10), "Edge%d" % rim) and surface("hole edge"):
    pulled("hole edge", plate, lambda h: [15, 15, 10, 45, 45, 10 + h], before, undo0)
close_card()

# 2: the border of a sheet
doc = new_document("EdgeSurfaceSheet")
sheet = doc.addObject("Part::Plane", "Sheet")
sheet.Length, sheet.Width = 40, 30
frame()
before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
if pull_edge("sheet border", (20, 0, 0), "Edge%d" % edge_at(sheet.Shape, 20, 0, 0)) and surface("sheet border"):
    check(field("direction").currentText() == "Along the face", "sheet border: it goes on along the sheet",
          field("direction").currentText())
    pulled("sheet border", sheet, lambda h: [0, -h, 0, 40, 0, 0], before, undo0)
close_card()

# 3: two edges that meet, picked with Ctrl
doc = new_document("EdgeSurfaceChain")
box = doc.addObject("Part::Box", "Box")
box.Length, box.Width, box.Height = 40, 30, 20
frame()
before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
Gui.Selection.clearSelection()
pointer(action="click", point=[20, 0, 20])
pointer(action="click", point=[40, 15, 20], modifiers=["ctrl"])
until(lambda: len([s for e in Gui.Selection.getSelectionEx() for s in e.SubElementNames]) == 2, 5.0)
picked = sorted(s for e in Gui.Selection.getSelectionEx() for s in e.SubElementNames)
check(picked == sorted("Edge%d" % edge_at(box.Shape, *c) for c in ((20, 0, 20), (40, 15, 20))),
      "chain: the clicks pick both edges", picked)
Gui.runCommand("FoamCAD_Pull")
until(panel, 10.0)
settle(600)
if edge_card("chain") and surface("chain"):
    world = pulled("chain", box, lambda h: [0, 0, 20, 40, 30, 20 + h], before, undo0)
    check(world is not None and len(world.Faces) == 2 and len(world.Shells) == 1, "chain: one surface of two faces",
          world and (len(world.Faces), len(world.Shells)))
close_card()

# 4: only what changes is coloured in a part: a neighbour, a Body and a linked copy keep their own look
doc = new_document("EdgeSurfacePart")
part = doc.addObject("App::Part", "Part")
part.Placement = App.Placement(V(0, 0, 30), App.Rotation())
inner, beside = doc.addObject("Part::Box", "Inner"), doc.addObject("Part::Box", "Beside")
inner.Length, inner.Width, inner.Height = 40, 30, 20
beside.Placement.Base = V(60, 0, 0)
part.addObjects([inner, beside])
link = part.newObject("App::Link", "Copy")
link.LinkedObject = beside
link.Placement.Base = V(0, 60, 0)
frame()
before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
if pull_edge("in a part", (20, 0, 50), "Edge%d" % edge_at(inner.Shape, 20, 0, 20)):
    until(lambda: near(preview_box(), [0, 0, 30, 40, 30, 50]), 15.0)
    check(near(preview_box(), [0, 0, 30, 40, 30, 50]), "in a part: a round colours the rounded body alone",
          preview_box())
    if surface("in a part"):
        height = field(SIZE).value()
        until(lambda: near(preview_box(), [0, 0, 50, 40, 0, 50 + height]), 15.0)
        check(near(preview_box(), [0, 0, 50, 40, 0, 50 + height]), "in a part: a surface colours itself alone",
              preview_box())
        hidden = [o.Name for o in (part, inner, beside, link) if any(  # the Part's own axes and planes may go
            row[0].this == node.this for row in preview._OVERLAY[0][2] + preview._OVERLAY[0][3]
            for node in (o.ViewObject.SwitchNode, o.ViewObject.RootNode))]
        check(not hidden, "in a part: every member stays on screen", hidden)
        pulled("in a part", inner, lambda h: [0, 0, 50, 40, 0, 50 + h], before, undo0)
close_card()

# 4b: the same at the top level (BUG-4997)
doc = new_document("EdgeSurfaceCopy")
inner, beside = doc.addObject("Part::Box", "Inner"), doc.addObject("Part::Box", "Beside")
inner.Length, inner.Width, inner.Height = 40, 30, 20
beside.Placement.Base = V(60, 0, 0)
link = doc.addObject("App::Link", "Copy")
link.LinkedObject = beside
link.Placement.Base = V(0, 60, 0)
frame()
if pull_edge("beside a copy", (20, 0, 20), "Edge%d" % edge_at(inner.Shape, 20, 0, 20)):
    until(lambda: near(preview_box(), [0, 0, 0, 40, 30, 20]), 15.0)
    check(near(preview_box(), [0, 0, 0, 40, 30, 20]), "beside a copy: a round colours the rounded body alone",
          preview_box())
    covered = [o.Name for o in (inner, beside, link) if any(
        row[0].this == node.this for row in preview._OVERLAY[0][2] + preview._OVERLAY[0][3]
        for node in (o.ViewObject.SwitchNode, o.ViewObject.RootNode))]
    check(covered == ["Inner"], "beside a copy: the copy and its source stay on screen", covered)
    shot("beside-a-copy")
close_card()

# 4c: a hidden copy of the pulled body stays hidden (BUG-5004)
doc = new_document("EdgeSurfaceHiddenCopy")
inner = doc.addObject("Part::Box", "Inner")
inner.Length, inner.Width, inner.Height = 40, 30, 20
link = doc.addObject("App::Link", "Copy")
link.LinkedObject = inner
link.Placement.Base = V(0, 60, 0)
frame()
link.Visibility = False
if pull_edge("a hidden copy", (20, 0, 20), "Edge%d" % edge_at(inner.Shape, 20, 0, 20)):
    until(preview_box, 15.0)
    settle(500)
    check(near(preview_box(), [0, 0, 0, 40, 30, 20]), "a hidden copy: only the rounded body is drawn", preview_box())
close_card()

# 4d: a body whose length another one reads by an expression stays on screen (BUG-5009).
# The two touch: a body out of the round's reach is not in its preview at all
doc = new_document("EdgeSurfaceExpression")
inner, beside = doc.addObject("Part::Box", "Inner"), doc.addObject("Part::Box", "Beside")
inner.Length, inner.Width, inner.Height = 40, 30, 20
beside.Placement.Base = V(40, 0, 0)
beside.setExpression("Height", "<<Inner>>.Height")
frame()
if pull_edge("an expression", (45, 0, 20), "Edge%d" % edge_at(beside.Shape, 45, 0, 20)):
    until(lambda: near(preview_box(), [40, 0, 0, 50, 10, 20]), 15.0)
    check(near(preview_box(), [40, 0, 0, 50, 10, 20]), "an expression: a round colours the rounded body alone",
          preview_box())
    covered = [o.Name for o in (inner, beside) if any(
        row[0].this == node.this for row in preview._OVERLAY[0][2] + preview._OVERLAY[0][3]
        for node in (o.ViewObject.SwitchNode, o.ViewObject.RootNode))]
    check(covered == ["Beside"], "an expression: the body it reads stays on screen", covered)
    shot("an-expression")
close_card()

# 4e: a body another one is attached to stays on screen, and the attached one goes with it (BUG-5015)
doc = new_document("EdgeSurfaceAttached")
inner, beside = doc.addObject("Part::Box", "Inner"), doc.addObject("Part::Box", "Beside")
inner.Length, inner.Width, inner.Height = 40, 30, 20
beside.AttachmentSupport, beside.MapMode = [(inner, "Face6")], "FlatFace"
beside.AttachmentOffset = App.Placement(V(5, 5, 0), App.Rotation())
frame()


def covered():
    return [o.Name for o in (inner, beside) if any(
        row[0].this == node.this for row in preview._OVERLAY[0][2] + preview._OVERLAY[0][3]
        for node in (o.ViewObject.SwitchNode, o.ViewObject.RootNode))]


if pull_edge("attached", (10, 5, 30), "Edge%d" % edge_at(beside.Shape, 10, 5, 30)):
    until(lambda: near(preview_box(), [5, 5, 20, 15, 15, 30]), 15.0)
    check(near(preview_box(), [5, 5, 20, 15, 15, 30]), "attached: a round colours the rounded body alone", preview_box())
    check(covered() == ["Beside"], "attached: the body it sits on stays on screen", covered())
    shot("attached-round")
close_card()
undo0 = doc.UndoCount
open_dimension(inner, "Height")  # the call behind a double click on a Pull result
until(panel, 10.0)
settle(600)
field("value").setValue(30.0)
until(lambda: near(preview_box(), [0, 0, 0, 40, 30, 40]), 15.0)
check(near(preview_box(), [0, 0, 0, 40, 30, 40]), "attached: a new height shows both bodies, the attached one on top",
      preview_box())
check(covered() == ["Inner", "Beside"], "attached: the bodies as they were are covered", covered())
shot("attached-height")
keys("Return")
until(lambda: doc.UndoCount == undo0 + 1, 20.0)
settle(500)
check(near(box_of(inner.Shape), [0, 0, 0, 40, 30, 30]) and near(box_of(beside.Shape), [5, 5, 30, 15, 15, 40]),
      "attached: Done puts them where the preview showed them", (box_of(inner.Shape), box_of(beside.Shape)))
close_card()

# 5: an open sketch in a moved and turned Body
doc = new_document("EdgeSurfaceBody")
body = doc.addObject("PartDesign::Body", "Body")
body.Placement = App.Placement(V(50, 0, 0), App.Rotation(V(0, 0, 1), 90))
sketch = body.newObject("Sketcher::SketchObject", "Sketch")
sketch.addGeometry(Part.LineSegment(V(0, 0, 0), V(40, 0, 0)), False)
frame()  # the line runs from (50, 0, 0) to (50, 40, 0)
before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
Gui.Selection.clearSelection()
pointer(action="click", point=[50, 20, 0])
until(lambda: Gui.Selection.getSelectionEx(), 5.0)
Gui.runCommand("FoamCAD_Pull")
until(panel, 10.0)
settle(600)
if check(panel() is not None and "direction" in panel()._foamcad_fields, "moved Body: Pull opens on the line"):
    field("distance").setValue(12.0)
    until(lambda: near(preview_box(), [50, 0, 0, 50, 40, 12]), 15.0)
    check(near(preview_box(), [50, 0, 0, 50, 40, 12]), "moved Body: the preview stands on the line", preview_box())
    shot("moved-body")
    keys("Return")
    until(lambda: doc.UndoCount == undo0 + 1, 20.0)
    settle(500)
    made = result(before)
    check(made is not None and near(box_of(to_world(made, made.Shape)), [50, 0, 0, 50, 40, 12]),
          "moved Body: the surface stands on the line", made and box_of(to_world(made, made.Shape)))
    if made is not None:
        body.Placement = App.Placement(V(80, 0, 0), App.Rotation(V(0, 0, 1), 90))
        doc.recompute()
        check(near(box_of(to_world(made, made.Shape)), [80, 0, 0, 80, 40, 12]), "moved Body: it goes with the Body",
              box_of(to_world(made, made.Shape)))
close_card()

finish("PULL EDGE SURFACE SHAPES")
