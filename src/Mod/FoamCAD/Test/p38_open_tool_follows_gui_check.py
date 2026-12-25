# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-14-2, the model changes under an open tool.

A box with a hole beside it that an edit moves into the box: with the hole its faces and edges have other numbers than
without. A tool is open on a pick with 3 typed, then Undo, Redo, another edit or a background result comes, then Enter.
Expected: the highlight, the handle and the change are on the picked face or edge. A pick that is gone or cut in
pieces is asked for again: Enter changes nothing, the value stays, and a new pick takes it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402

LOST = "The model changed. Pick the target again."


def body(run):
    import FoamApp
    import FoamGui
    from FoamApp import Placement, Rotation, Vector
    from PySide6 import QtCore, QtTest, QtWidgets
    from Gui import options_host

    AWAY, IN = Vector(10, 10, -60), Vector(10, 10, -10)

    def dock():
        found = options_host._find()
        return found if found is not None and found.isVisible() else None

    def status():
        return dock()._foamcad_status.text() if dock() is not None else ""

    def move(doc, name, to):
        doc.openTransaction("Move " + name)
        doc.getObject(name).Placement = Placement(to, Rotation())
        doc.recompute()
        doc.commitTransaction()
        run.pump(timeout=0.4)

    def part(doc, name, hole_in):
        """`name`: a 40 x 20 x 20 box minus a cylinder and a slot that both start outside it."""
        base, tool, slot = (doc.addObject(kind, name + end) for kind, end in (
            ("Part::Box", "B"), ("Part::Cylinder", "C"), ("Part::Box", "S")))
        base.Length, base.Width, base.Height = 40, 20, 20
        tool.Radius, tool.Height, tool.Placement = 4, 40, Placement(AWAY, Rotation())
        slot.Length, slot.Width, slot.Height, slot.Placement = 4, 40, 5, Placement(Vector(25, -10, -60), Rotation())
        first = doc.addObject("Part::Cut", name + "H")
        first.Base, first.Tool = base, tool
        cut = doc.addObject("Part::Cut", name)
        cut.Base, cut.Tool = first, slot
        doc.recompute()
        for obj in (base, tool, slot, first):
            obj.ViewObject.Visibility = False
        if hole_in:
            move(doc, name + "C", IN)
        return cut

    def model(hole_in=True):
        doc = run.document("Follow")
        cut = part(doc, "Cut", hole_in)
        FoamGui.ActiveDocument.ActiveView.viewIsometric()
        FoamGui.ActiveDocument.ActiveView.fitAll()
        run.pump(timeout=0.4)
        return doc, cut

    def at(obj, kind, x=None, y=None, z=None):
        """The name of the plane or line whose middle has these coordinates."""
        found = []
        for index, element in enumerate(obj.Shape.Faces if kind == "Face" else obj.Shape.Edges, 1):
            carrier = element.Surface if kind == "Face" else element.Curve
            middle = element.CenterOfMass
            if type(carrier).__name__ in ("Plane", "Line") and all(
                    want is None or abs(want - have) < 0.01 for want, have in zip((x, y, z), middle)):
                found.append("%s%d" % (kind, index))
        return found[0]

    def middle(obj, name):
        c = obj.Shape.getElement(name).CenterOfMass
        return tuple(round(v, 1) for v in (c.x, c.y, c.z))

    def pick(*picks):
        FoamGui.Selection.clearSelection()
        for obj, sub in picks:
            FoamGui.Selection.addSelection(obj.Document.Name, obj.Name, sub)
        run.pump(timeout=0.3)

    def open_tool(command, *picks):
        pick(*picks)
        FoamGui.runCommand(command)
        run.pump(lambda: dock() is not None, 5)
        run.pump(timeout=1.2)
        if dock() is None:
            raise RuntimeError("%s did not open" % command)

    def field(name):
        return dock()._foamcad_fields[name][0]

    def type_in(name, text="3"):
        box = field(name)
        box.setFocus(QtCore.Qt.TabFocusReason)
        box.selectAll()
        QtTest.QTest.keyClicks(box, text)
        run.pump(timeout=1.2)

    def value(name):
        return round(float(field(name).value()), 3) if dock() is not None else None

    def enter():
        view = FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()
        target = QtWidgets.QApplication.focusWidget() or FoamGui.getMainWindow().focusWidget() or view
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_Return)
        run.pump(timeout=3.0)

    def shown():
        return [(s.Object, sub) for s in FoamGui.Selection.getSelectionEx() for sub in s.SubElementNames]

    def seen(label, wanted):
        """The highlight: the middles of the selected elements."""
        have = sorted(middle(*one) for one in shown())
        run.check("%s: the highlight is on the pick: %s, wanted %s" % (label, have, sorted(wanted)),
                  have == sorted(wanted))

    def handle_on(label, axis, wanted):
        handle = getattr(dock(), "_foamcad_handle", None)
        place = getattr(handle, "position", None)
        run.check("%s: the handle is at the pick: %s" % (label, place),
                  place is not None and abs(place[axis] - wanted) < 3.5)

    def box_of(doc, prefix):
        made = [o for o in doc.Objects if o.Name.startswith(prefix)]
        if not made:
            return None
        b = made[-1].Shape.BoundBox
        return tuple(round(v, 1) + 0.0 for v in (b.XMin, b.XMax, b.YMin, b.YMax, b.ZMin, b.ZMax))

    def undo(doc):
        doc.undo()

    def redo(doc):
        run.check("control: there is a step to redo", doc.RedoCount > 0)
        doc.redo()

    def edit(doc):
        move(doc, "CutC", AWAY)

    def faces(command, prefix, hole_in, change, where, wanted):
        label = "%s, %s, %s" % (command[8:], change.__name__, where)
        doc, cut = model(hole_in)
        if not hole_in and change is redo:
            move(doc, "CutC", IN)
            doc.undo()
            run.pump(timeout=0.5)
        name = at(cut, "Face", **where)
        open_tool(command, (cut, name))
        type_in("distance")
        change(doc)
        run.check("%s: control, the number is another face's now" % label,
                  name != at(cut, "Face", **where))
        run.pump(timeout=2.5)
        axis, place = next(((i, where[k]) for i, k in enumerate("xyz") if k in where))
        seen(label, [middle(cut, at(cut, "Face", **where))])
        handle_on(label, axis, place)
        run.check("%s: the value stays, %s" % (label, value("distance")), value("distance") == 3)
        enter()
        run.check("%s: the picked face moved: %s" % (label, box_of(doc, prefix)), box_of(doc, prefix) == wanted)

    def fillet(change, where):
        label = "Fillet, %s" % change.__name__
        doc, cut = model()
        open_tool("FoamCAD_Fillet", (cut, at(cut, "Edge", **where)))
        type_in("radius")
        change(doc)
        run.pump(timeout=2.5)
        seen(label, [middle(cut, at(cut, "Edge", **where))])
        enter()
        made = [o for o in doc.Objects if o.Name.startswith("Fillet")]
        corner = made and min(v.Point.distanceToLine(Vector(40, 0, 20), Vector(0, 1, 0)) for v in made[-1].Shape.Vertexes)
        run.check("%s: the picked edge is round, %s from the old corner" % (label, corner), made and corner > 2.9)

    def untouched():
        """Nothing typed yet (an agent may edit then): the form follows, the value typed afterwards meets the pick."""
        doc, cut = model()
        open_tool("FoamCAD_Pull", (cut, at(cut, "Face", y=0)))
        edit(doc)
        run.pump(timeout=2.5)
        seen("untouched", [middle(cut, at(cut, "Face", y=0))])
        type_in("distance")
        enter()
        run.check("untouched: the picked face moved: %s" % (box_of(doc, "Pull"),),
                  box_of(doc, "Pull") == (0, 40, -3, 20, 0, 20))

    def landing():
        """A background command of the document lands under the tool."""
        doc, cut = model()
        run.held_up(8)
        out = run.box("Beside", wait=False)
        run.pump(timeout=0.5)
        open_tool("FoamCAD_Pull", (cut, at(cut, "Face", y=0)))
        type_in("distance")
        run.check("landing: control, the command still runs", not out)
        run.pump(lambda: bool(out), 60)
        run.held_up(0)
        run.pump(timeout=2.5)
        run.check("landing: it landed", bool(out) and out[0].succeeded)
        seen("landing", [middle(cut, at(cut, "Face", y=0))])
        run.check("landing: the value stays, %s" % value("distance"), value("distance") == 3)
        enter()
        run.check("landing: the picked face moved: %s" % (box_of(doc, "Pull"),),
                  box_of(doc, "Pull") == (0, 40, -3, 20, 0, 20))

    def refused(label, doc, name, new_pick):
        before = [o.Name for o in doc.Objects]
        run.check("%s: the tool asks for a new pick: %r" % (label, status()), LOST in status())
        run.check("%s: nothing is highlighted in its place: %s" % (label, [(o.Name, s) for o, s in shown()]), not shown())
        enter()
        enter()
        run.check("%s: Enter changes nothing" % label, [o.Name for o in doc.Objects] == before)
        run.check("%s: the tool stays open with its value, %s" % (label, value(name)), value(name) == 3)
        pick(new_pick)
        run.pump(timeout=2.5)
        run.check("%s: the new pick keeps the value, %s" % (label, value(name)), value(name) == 3)
        run.check("%s: and ends the question: %r" % (label, status()), LOST not in status())
        enter()

    def gone():
        """The edge of the hole, and the undo takes the hole away."""
        doc, cut = model()
        ring = next(i for i, e in enumerate(cut.Shape.Edges, 1)
                    if type(e.Curve).__name__ == "Circle" and abs(e.CenterOfMass.z - 20) < 0.01)
        open_tool("FoamCAD_Fillet", (cut, "Edge%d" % ring))
        type_in("radius")
        doc.undo()
        run.pump(timeout=2.5)
        refused("gone", doc, "radius", (cut, at(cut, "Edge", x=40, z=20)))
        run.check("gone: Enter applies to the new pick: %s" % (box_of(doc, "Fillet"),), box_of(doc, "Fillet"))

    def split():
        """An edit cuts the picked face in two: neither piece is it with certainty."""
        doc, cut = model()
        open_tool("FoamCAD_Pull", (cut, at(cut, "Face", z=20)))
        type_in("distance")
        move(doc, "CutS", Vector(25, -10, 17))
        run.pump(timeout=2.5)
        refused("split", doc, "distance", (cut, at(cut, "Face", x=40)))
        run.check("split: Enter applies to the new pick: %s" % (box_of(doc, "Pull"),),
                  box_of(doc, "Pull") == (0, 43, 0, 20, 0, 20))

    def back_again():
        """The lost pick is found again when a redo brings it back."""
        doc, cut = model()
        open_tool("FoamCAD_Pull", (cut, at(cut, "Face", z=20)))
        type_in("distance")
        move(doc, "CutS", Vector(25, -10, 17))
        run.pump(timeout=2.5)
        run.check("back again: the tool asks: %r" % status(), LOST in status())
        doc.undo()
        run.pump(timeout=2.5)
        seen("back again", [middle(cut, at(cut, "Face", z=20))])
        enter()
        run.check("back again: the picked face moved: %s" % (box_of(doc, "Pull"),),
                  box_of(doc, "Pull") == (0, 40, 0, 20, 0, 23))

    def primitive():
        """A plain box has no element names; the undo takes its top back to where it was."""
        doc = run.document("Plain")
        body = doc.addObject("Part::Box", "Body")
        body.Length, body.Width, body.Height = 40, 20, 20
        doc.recompute()
        doc.openTransaction("Higher")
        body.Height = 30
        doc.recompute()
        doc.commitTransaction()
        open_tool("FoamCAD_Pull", (body, at(body, "Face", z=30)))
        type_in("distance")
        doc.undo()
        run.pump(timeout=2.5)
        seen("primitive", [(20.0, 10.0, 20.0)])
        run.check("primitive: the value stays, %s" % value("distance"), value("distance") == 3)
        enter()
        run.check("primitive: the picked face moved: %s" % (box_of(doc, "Pull"),),
                  box_of(doc, "Pull") == (0, 40, 0, 20, 0, 23))

    def two_bodies():
        doc, cut = model()
        other = part(doc, "Two", True)
        for name in ("TwoB", "TwoC", "TwoS"):
            place = doc.getObject(name).Placement
            doc.getObject(name).Placement = Placement(place.Base + Vector(0, 50, 0), Rotation())
        doc.recompute()
        open_tool("FoamCAD_Fillet", (cut, at(cut, "Edge", x=40, z=20)), (other, at(other, "Edge", x=40, z=20)))
        type_in("radius")
        move(doc, "CutC", AWAY)
        move(doc, "TwoC", AWAY + Vector(0, 50, 0))
        run.pump(timeout=2.5)
        seen("two bodies", [(40.0, 10.0, 20.0), (40.0, 60.0, 20.0)])
        run.check("two bodies: the value stays, %s" % value("radius"), value("radius") == 3)
        enter()
        made = [o for o in doc.Objects if o.Name.startswith("Fillet")]
        ends = [min(v.Point.distanceToLine(Vector(40, 0, 20), Vector(0, 1, 0)) for v in o.Shape.Vertexes) for o in made]
        run.check("two bodies: both picked edges are round: %s" % ends, len(ends) == 2 and min(ends) > 2.9)

    def pick_field():
        """Pull's Up to box: the face it names is another one after the undo."""
        doc, cut = model()
        low = doc.addObject("Part::Box", "Low")
        low.Length, low.Width, low.Height, low.Placement = 20, 20, 5, Placement(Vector(60, 0, 0), Rotation())
        doc.recompute()
        move(doc, "CutC", AWAY)
        move(doc, "CutC", IN)
        open_tool("FoamCAD_Pull", (low, at(low, "Face", z=5)))
        dock()._foamcad_fields["up_to"][1]._foamcad_pick.click()
        run.pump(timeout=0.5)
        FoamGui.Selection.addSelection(doc.Name, "Cut", at(cut, "Face", z=20))
        run.pump(timeout=1.5)
        run.check("pick field: control, it is filled: %r" % field("up_to").text(), "Cut" in field("up_to").text())
        doc.undo()
        run.pump(timeout=2.5)
        run.check("pick field: it names the face again: %r" % field("up_to").text(),
                  at(cut, "Face", z=20) in field("up_to").text())
        enter()
        run.check("pick field: the pull ends at the picked face: %s" % (box_of(doc, "Pull"),),
                  box_of(doc, "Pull") == (60, 80, 0, 20, 0, 20))

    def pick_list():
        """Fill's boundary: four edges of the top face."""
        doc, cut = model()
        top = dict(z=20)
        edges = [at(cut, "Edge", x=0, **top), at(cut, "Edge", y=0, **top), at(cut, "Edge", x=40, **top),
                 at(cut, "Edge", y=20, **top)]
        open_tool("FoamCAD_SurfaceFill", *[(cut, e) for e in edges])
        listed = lambda: sorted(ref.split(".")[1] for ref in dock()._foamcad_picks[0].all_refs())  # noqa: E731
        run.check("pick list: control, it holds them: %s" % listed(), listed() == sorted(edges))
        doc.undo()
        run.pump(timeout=2.5)
        edges = [at(cut, "Edge", x=0, **top), at(cut, "Edge", y=0, **top), at(cut, "Edge", x=40, **top),
                 at(cut, "Edge", y=20, **top)]
        run.check("pick list: it holds them by their new names: %s" % listed(), listed() == sorted(edges))
        names = {o.Name for o in doc.Objects}
        enter()
        made = [o for o in doc.Objects if o.Name not in names and getattr(o, "Shape", None) and o.Shape.Faces]
        area = round(made[-1].Shape.Area, 1) if made else None
        run.check("pick list: the fill is the top face, area %s" % area, area == 800.0)

    def pick_list_gone():
        """The hole's edge in the list, and the undo takes the hole away."""
        doc, cut = model()
        ring = next(i for i, e in enumerate(cut.Shape.Edges, 1)
                    if type(e.Curve).__name__ == "Circle" and abs(e.CenterOfMass.z - 20) < 0.01)
        open_tool("FoamCAD_SurfaceFill", (cut, "Edge%d" % ring))
        doc.undo()
        run.pump(timeout=2.5)
        run.check("pick list, gone: the list is empty: %s" % dock()._foamcad_picks[0].all_refs(),
                  not dock()._foamcad_picks[0].all_refs())
        texts = [w.text() for w in dock().findChildren(QtWidgets.QLabel) if w.isVisibleTo(dock()) and w.text()]
        run.check("pick list, gone: it asks for a new pick: %s" % texts[-3:], any(LOST in t for t in texts))
        before = len(doc.Objects)
        enter()
        run.check("pick list, gone: Enter changes nothing", len(doc.Objects) == before and dock() is not None)

    def thicken():
        doc, cut = model()
        open_tool("FoamCAD_SurfaceThicken", (cut, at(cut, "Face", z=20)))
        first = next(name for name in dock()._foamcad_fields if name in ("first", "offset1", "first_offset", "thickness"))
        type_in(first)
        doc.undo()
        run.pump(timeout=2.5)
        seen("thicken", [middle(cut, at(cut, "Face", z=20))])
        names = {o.Name for o in doc.Objects}
        enter()
        made = [o for o in doc.Objects if o.Name not in names and getattr(o, "Shape", None) and o.Shape.Solids]
        b = made[-1].Shape.BoundBox if made else None
        run.check("thicken: the picked face is thick: %s" % b, b is not None and round(b.XLength) == 40
                  and round(b.YLength) == 20 and b.ZLength < 10 and b.ZMax > 19.9)

    def sketch_in_edit():
        """A line of a sketch in edit keeps its identity when a line before it is deleted."""
        import Part
        from Gui.pick_follow import Held, key_of
        doc = run.document("Sketch")
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        for x in (0, 10, 20):
            sketch.addGeometry(Part.LineSegment(Vector(x, 0, 0), Vector(x, 5, 0)))
        doc.recompute()
        FoamGui.ActiveDocument.setEdit(sketch.Name)
        run.pump(timeout=0.5)
        held, last, first = Held(), key_of(doc, "Sketch.Edge3"), key_of(doc, "Sketch.Edge1")
        held.note((last, first))
        sketch.delGeometry(0)
        run.pump(timeout=0.3)
        run.check("sketch: the third line is Edge2 now: %s" % (held.now(last),), held.now(last) == key_of(doc, "Sketch.Edge2"))
        run.check("sketch: the first is gone", held.now(first) is None)
        FoamGui.ActiveDocument.resetEdit()

    run.case(faces, "FoamCAD_Pull", "Pull", True, undo, dict(y=0), (0, 40, -3, 20, 0, 20))
    run.case(faces, "FoamCAD_Pull", "Pull", True, edit, dict(x=40), (0, 43, 0, 20, 0, 20))
    run.case(faces, "FoamCAD_Pull", "Pull", False, redo, dict(y=0), (0, 40, -3, 20, 0, 20))
    run.case(faces, "FoamCAD_MoveFace", "MoveFace", True, undo, dict(z=20), (0, 40, 0, 20, 0, 23))
    run.case(fillet, undo, dict(x=40, z=20))
    run.case(untouched)
    run.case(landing)
    run.case(gone)
    run.case(split)
    run.case(back_again)
    run.case(primitive)
    run.case(two_bodies)
    run.case(pick_field)
    run.case(pick_list)
    run.case(pick_list_gone)
    run.case(thicken)
    run.case(sketch_in_edit)


if __name__ in ("__main__", "p38_open_tool_follows_gui_check"):
    RUN = J.Run("P38 OPEN TOOL FOLLOWS GUI", 560)
    body(RUN)
    sys.exit(RUN.end())
