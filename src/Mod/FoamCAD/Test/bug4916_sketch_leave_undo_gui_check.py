# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4916: leaving a changed sketch put an undo step "Sketch Regions" of its own on top of the edit, so the first
Ctrl+Z changed nothing to be seen.

A sketch with a region, one drawn on by itself and one a Pad uses, is opened with the Sketch button (the sketch
selected) and in its own editor, a circle is drawn in, and it is left with Leave Sketch. Expected: only the circle is
an undo step, the region has the disc as a face; one Undo gives back sketch, region and Pad, one Redo the circle again. A Pad's
sketch gets no surface of its own.
"""
import sys
from pathlib import Path

import FoamApp
import FoamGui

sys.path.insert(0, str(Path(__file__).resolve().parent if "__file__" in globals()
                       else Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD" / "Test"))
import w4_n9_22_lib as L  # noqa: E402
from w4_n9_22_lib import mm, wait, wait_for  # noqa: E402
from job_wait import resolve, wait_idle  # noqa: E402

V = FoamApp.Vector


def region_of(doc, sketch):
    return next((o for o in doc.Objects if getattr(o, "SourceSketch", None) == sketch), None)


def settle(ms=700):
    wait(ms)
    wait_idle()
    wait(200)
    wait_idle()


def draw_circle(doc, sketch, x, radius):
    """What the sketcher's own Circle tool records: one native step."""
    import Part

    doc.openTransaction("Add sketch circle")
    sketch.addGeometry(Part.Circle(V(x, 0, 0), V(0, 0, 1), radius), False)
    doc.commitTransaction()
    wait(100)


def step(command):
    FoamGui.runCommand(command)
    settle()


def edit(tag, doc, sketch, x, shape_of, area, hole, enter):
    """Open, draw a circle, leave, Undo, Redo, Undo; `area(shape)` (faces of the region, volume of the Pad) must follow."""
    before, undo, objects = area(shape_of()), doc.UndoCount, len(doc.Objects)
    enter()
    if not wait_for(lambda: FoamGui.getDocument(doc.Name).getInEdit() is not None, 5.0):
        raise RuntimeError(tag + ": the sketch did not open")
    settle()
    draw_circle(doc, sketch, x, 5.0)
    from Gui.native_tasks import run_command

    run_command("Sketcher_LeaveSketch")
    wait_for(lambda: FoamGui.getDocument(doc.Name).getInEdit() is None, 5.0)
    settle(1200)
    after, count = area(shape_of()), sketch.GeometryCount
    L.check("%s1 leaving makes no step of its own (%d -> %d: %s; %d -> %d objects)"
            % (tag, undo, doc.UndoCount, list(doc.UndoNames)[:2], objects, len(doc.Objects)),
            doc.UndoCount == undo + 1 and len(doc.Objects) == objects)
    L.check("%s2 the model follows (%.2f -> %.2f)" % (tag, before, after), abs(before - after - hole) < 0.01)
    step("Std_Undo")
    L.check("%s3 one Undo gives back the sketch and what is made of it (%d curves, %.2f, was %.2f)"
            % (tag, sketch.GeometryCount, area(shape_of()), before),
            sketch.GeometryCount == count - 1 and abs(area(shape_of()) - before) < 0.01)
    step("Std_Redo")
    L.check("%s4 one Redo makes the edit again (%d curves, %.2f)" % (tag, sketch.GeometryCount, area(shape_of())),
            sketch.GeometryCount == count and abs(area(shape_of()) - after) < 0.01)
    step("Std_Undo")
    L.check("%s5 and one Undo takes it back (undo %d)" % (tag, doc.UndoCount),
            doc.UndoCount == undo and abs(area(shape_of()) - before) < 0.01)


def main():
    from Gui.commands import invoke

    pi25 = 3.14159265 * 25
    doc = L.new_doc("Bug4916")

    def sketch_button(sketch):
        L.select(doc, sketch.Name)
        FoamGui.runCommand("FoamCAD_CreateSketch")

    def rectangle(name, plane):
        made = resolve(L.invoke("CAD.SKETCH.CONSTRAIN", name=name, width=mm(100), height=mm(60), plane=plane))
        return doc.getObject(made.created[0].identifier)

    flat = rectangle("Flat", "XY")
    resolve(invoke("CAD.SKETCH.REGION.SYNC", source=flat.Name))
    settle()
    region = region_of(doc, flat)
    edit("R", doc, flat, 10, lambda: region.Shape, lambda s: len(s.Faces), -1, lambda: sketch_button(flat))
    edit("N", doc, flat, -10, lambda: region.Shape, lambda s: len(s.Faces), -1,
         lambda: FoamGui.getDocument(doc.Name).setEdit(flat.Name))
    undo = doc.UndoCount
    sketch_button(flat)
    settle()
    FoamGui.getDocument(doc.Name).resetEdit()
    settle(1200)
    L.check("U1 opened and left unchanged: no step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo)
    selected = [o.Name for o in FoamGui.Selection.getSelection()]
    L.check("U2 the region is selected (%s)" % selected, region.Name in selected)

    base = rectangle("Base", "XZ")
    pad = resolve(L.invoke("CAD.PAD", profile=base.Name, length=mm(10), name="Block", body=True))
    body = next(o for o in (doc.getObject(x.identifier) for x in list(pad.created) + list(pad.modified))
                if o is not None and o.isDerivedFrom("PartDesign::Body"))
    settle()
    edit("P", doc, base, 10, lambda: body.Shape, lambda s: s.Volume, 10 * pi25, lambda: sketch_button(base))

    first = rectangle("First", "YZ")
    undo = doc.UndoCount
    sketch_button(first)
    settle()
    FoamGui.getDocument(doc.Name).resetEdit()
    settle(1200)
    L.info("a sketch's first region: undo %d -> %d %s, region %s"
           % (undo, doc.UndoCount, list(doc.UndoNames)[:1], getattr(region_of(doc, first), "Name", None)))
    FoamApp.closeDocument(doc.Name)

try:
    main()
except Exception:  # noqa: BLE001
    import traceback

    traceback.print_exc()
    L.check("the check ran to its end", False)
finally:
    L.finish("bug4916_sketch_leave_undo")
