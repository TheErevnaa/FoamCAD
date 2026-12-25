# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 (owner): click an edge of a body, Pull, Action Surface, drag: a separate surface.

Real clicks on the edge and real drags of the arrow (input_tools, as the MCP input calls) for the owner's two cases, a
straight box edge and the rim of a padded circle: Edge round stays the first action with its own size and arrow;
Surface shows its own distance, sides and direction; the preview is where the surface lands; the body is unchanged;
one Undo takes it back. Then a typed value taken by a click on empty canvas, a negative distance, Reverse, Both
sides, Esc, a turned part, a linked copy in an assembly and a copy inside a copy (refused in words).

Run: python Distribution/gui_evidence.py --script Test/pull_edge_surface_gui_check.py
"""
import sys
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _edge_surface_live import (SIZE, box_of, check, choose, commit, drag, field, finish, frame, invoke, keys,  # noqa: E402
                                near, new_document, options_host, owner_case, panel, pointer, preview_box,
                                pull_edge, result, says, settle, shot, surface, to_world, until, input_tools, Quantity)

V = App.Vector

# 1: a straight edge of a box
doc = new_document("EdgeSurfaceBox")
box = doc.addObject("Part::Box", "Box")
box.Length, box.Width, box.Height = 40, 30, 20
frame()
top_front = next(i for i, e in enumerate(box.Shape.Edges, 1) if (e.CenterOfMass - V(20, 0, 20)).Length < 1e-6)
owner_case("box edge", box, (20, 0, 20), "Edge%d" % top_front, "box-edge", lambda h: [0, 0, 20, 40, 0, 20 + h])

before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
if pull_edge("typed", (20, 0, 20), "Edge%d" % top_front) and surface("typed"):
    editor = field(SIZE)

    def focused():  # another window on the machine may be in front; without the focus a change is not the user's
        if not editor.hasFocus():
            Gui.getMainWindow().activateWindow()
            editor.setFocus()
        return editor.hasFocus()

    check(until(focused, 30.0), "typed: the Distance field has the keyboard")
    editor.selectAll()
    QtTest.QTest.keyClicks(editor, "-7.5")
    until(lambda: near(preview_box(), [0, 0, 12.5, 40, 0, 20]), 10.0)
    check(near(preview_box(), [0, 0, 12.5, 40, 0, 20]), "typed: a negative distance goes the other way", preview_box())
    pointer(action="click", point=[12, 12])
    until(lambda: doc.UndoCount == undo0 + 1, 15.0)
    made = result(before)
    check(made is not None and near(box_of(made.Shape), [0, 0, 12.5, 40, 0, 20]),
          "typed: a click on empty canvas takes the typed value",
          made and box_of(made.Shape) or (options_host.CANVAS_TRACE[-4:], panel() and (field(SIZE).text(), " ".join(
              w.text() for w in panel().findChildren(QtWidgets.QLabel) if w.isVisible())[-300:])))
    while panel() is not None:
        keys("Escape")
    doc.undo()

before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
if pull_edge("options", (20, 0, 20), "Edge%d" % top_front) and surface("options"):
    ways = [field("direction").itemText(i) for i in range(field("direction").count())]
    check({"Y", "Z", "Between the faces"} <= set(ways) and "X" not in ways, "options: the directions", ways)
    choose("direction", "Y")
    until(lambda: near(preview_box(), [0, -10, 20, 40, 0, 20]), 10.0)
    check(near(preview_box(), [0, -10, 20, 40, 0, 20]), "options: Y leads away from the body", preview_box())
    moved = drag(SIZE)
    check(moved is not None and moved[1] > moved[0] + 0.5, "options: the arrow follows the direction", moved)
    field("direction_flip").setChecked(True)
    height = field(SIZE).value()
    until(lambda: near(preview_box(), [0, 0, 20, 40, height, 20]), 10.0)
    check(near(preview_box(), [0, 0, 20, 40, height, 20]), "options: Reverse turns it round", preview_box())
    field("symmetric").setChecked(True)
    until(lambda: near(preview_box(), [0, -height, 20, 40, height, 20]), 10.0)
    check(near(preview_box(), [0, -height, 20, 40, height, 20]), "options: Both sides", preview_box())
    rows = [r["id"] for r in input_tools._state(doc, {}).get("handles", [])]
    check(len(rows) == 2, "options: Both sides has an arrow each way", rows)
    keys("Escape")
    until(lambda: panel() is None, 5.0)
    check({o.Name for o in doc.Objects} == before and doc.UndoCount == undo0 and preview_box() is None,
          "options: Esc leaves nothing", doc.UndoCount - undo0)
while panel() is not None:
    keys("Escape")

# 2: the rim of a padded circle
doc = new_document("EdgeSurfacePad")
body = doc.addObject("PartDesign::Body", "Body")
sketch = body.newObject("Sketcher::SketchObject", "Sketch")
sketch.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 15), False)
pad = body.newObject("PartDesign::Pad", "Pad")
pad.Profile, pad.Length = sketch, 20
sketch.Visibility = False
frame()
rim = next(i for i, e in enumerate(pad.Shape.Edges, 1) if (e.CenterOfMass - V(0, 0, 20)).Length < 1e-6)
near_side = 15 * 0.5 ** 0.5
owner_case("padded circle", body, (near_side, -near_side, 20), "Edge%d" % rim, "padded-circle-rim",
           lambda h: [-15, -15, 20, 15, 15, 20 + h])

# 2b: the rim of a circle pulled up with Pull itself
doc = new_document("EdgeSurfacePulled")
sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
sketch.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 15), False)
doc.recompute()
invoke("DIRECT.PULL.SKETCH_REGION", base="Sketch", distance=Quantity(20.0, "mm"))
until(lambda: any(o.isDerivedFrom("Part::Feature") and o.Shape.Solids for o in doc.Objects), 20.0)
settle(800)
frame()
pulled = next((o for o in doc.Objects if o.isDerivedFrom("Part::Feature") and o.Shape.Solids
               and o.getParentGeoFeatureGroup() is None), None)
if check(pulled is not None, "pulled circle: Pull made a cylinder", [(o.Name, o.TypeId) for o in doc.Objects]):
    rim = next(i for i, e in enumerate(pulled.Shape.Edges, 1) if (e.CenterOfMass - V(0, 0, 20)).Length < 1e-6)
    owner_case("pulled circle", pulled, (near_side, -near_side, 20), "Edge%d" % rim, "pulled-circle-rim",
               lambda h: [-15, -15, 20, 15, 15, 20 + h])

# 3: a turned part, and a linked copy in a moved assembly
doc = new_document("EdgeSurfacePlaced")
part = doc.addObject("App::Part", "Part")
part.Placement = App.Placement(V(0, 0, 0), App.Rotation(V(0, 0, 1), 90))
inner = doc.addObject("Part::Box", "Inner")
inner.Length, inner.Width, inner.Height = 40, 30, 20
part.addObject(inner)
frame()
world = to_world(inner, inner.Shape)  # x -30..0, y 0..40
edge = next(i for i, e in enumerate(world.Edges, 1) if (e.CenterOfMass - V(-15, 0, 20)).Length < 1e-6)
before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
if pull_edge("turned part", (-15, 0, 20), "Edge%d" % edge) and surface("turned part"):
    choose("direction", "Y")
    moved = drag(SIZE)
    height = field(SIZE).value()
    until(lambda: near(preview_box(), [-30, -height, 20, 0, 0, 20]), 10.0)
    shot("turned-part")
    landed = commit("turned part", inner, 24000.0, before, undo0)
    check(landed is not None and near(box_of(landed), [-30, -height, 20, 0, 0, 20]), "turned part: Y is the world's Y",
          (moved, landed and box_of(landed)))
while panel() is not None:
    keys("Escape")

doc = new_document("EdgeSurfaceCopy")
source = doc.addObject("Part::Box", "Box")
source.Length, source.Width, source.Height = 40, 30, 20
assembly = doc.addObject("Assembly::AssemblyObject", "Assembly")
link = assembly.newObject("App::Link", "Link")
link.LinkedObject = source
link.Placement.Base = V(60, 0, 0)
assembly.Placement = App.Placement(V(0, 0, 50), App.Rotation())
source.Visibility = False
frame()
before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
if pull_edge("copy", (80, 0, 70), "Edge%d" % top_front) and surface("copy"):
    moved = drag(SIZE)
    height = field(SIZE).value()
    until(lambda: near(preview_box(), [60, 0, 70, 100, 0, 70 + height]), 10.0)
    shot("linked-copy")
    landed = commit("copy", source, 24000.0, before, undo0)
    check(landed is not None and near(box_of(landed), [60, 0, 70, 100, 0, 70 + height]),
          "copy: the surface is pulled where the copy stands", (moved, landed and box_of(landed)))
    shot("linked-copy-done")
while panel() is not None:
    keys("Escape")

doc = new_document("EdgeSurfaceNested")
source = doc.addObject("Part::Box", "Box")
source.Length, source.Width, source.Height = 40, 30, 20
sub = doc.addObject("App::Part", "Sub")
inside = sub.newObject("App::Link", "Inside")
inside.LinkedObject = source
outer = doc.addObject("App::Link", "Outer")
outer.LinkedObject = sub
outer.Placement.Base = V(0, 0, 50)
source.Visibility = sub.Visibility = False
frame()
before, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
if pull_edge("nested copy", (20, 0, 70), "Edge%d" % top_front) and surface("nested copy"):
    settle(1500)
    check("Open Part" in says(), "nested copy: the panel says to open the part", says()[-300:])
    keys("Return")
    settle(1500)
    check({o.Name for o in doc.Objects} == before and doc.UndoCount == undo0, "nested copy: nothing is made")
while panel() is not None:
    keys("Escape")

finish("PULL EDGE SURFACE")
