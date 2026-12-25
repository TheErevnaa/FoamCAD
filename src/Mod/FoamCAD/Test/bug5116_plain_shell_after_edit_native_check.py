# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5116: a plain open shell (Part::Thickness) is judged at every rebuild, not only when CAD.SHELL makes it.

After an edit of the body OCCT may report success and hand back the body itself, not hollowed, or a broken solid. The
shell then said "Up-to-date". Now the wall is right, or the shell is marked as failed and says what to do.

Run:  foamcadcmd Test/bug5116_plain_shell_after_edit_native_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

WRONG = ("The wall did not come out right on the body as it is now. Undo the change, or delete this shell and shell the "
         "body again.")
FACES = {"top of A": (2, 2, 20), "end of B": (30, 10, 10)}


def move(obj, *base):
    obj.Placement = FoamApp.Placement(V(*base), FoamApp.Rotation())


#: name: (the edit, OCCT gives a wrong wall)
EDITS = {
    "B wider, flush with A": (lambda d: setattr(d.B, "Width", 17), True),
    "B moved, flush with A": (lambda d: move(d.B, 9, 0, 3), True),
    "A moved": (lambda d: move(d.A, 0, 0, 2), True),
    "B shorter": (lambda d: setattr(d.B, "Length", 15), False),
}


def model():
    env = Env("Plain5116")
    env.doc.UndoMode = 1
    env.box("A", 10, 20, 20)
    env.box("B", 21, 14, 14)
    move(env.doc.B, 9, 3, 3)
    env.doc.addObject("Part::MultiFuse", "Body").Shapes = [env.doc.B, env.doc.A]
    env.doc.recompute()
    return env


def number(shape, point):
    probe = Part.Vertex(*point)
    return next(i for i, f in enumerate(shape.Faces, 1) if f.distToShape(probe)[0] < 1e-6)


def opened(doc, shell):
    """Which walls are missing: half a wall behind a point of each side of the body."""
    a, b = doc.A.Shape.BoundBox, doc.B.Shape.BoundBox
    walls = {"top of A": (2, 2, a.ZMax - .5), "bottom of A": (2, 2, a.ZMin + .5), "back of A": (.5, 10, a.ZMin + 10),
             "A at y 0": (2, a.YMin + .5, a.ZMin + 10), "A at y 20": (2, a.YMax - .5, a.ZMin + 10),
             "end of B": (b.XMax - .5, 9, 10), "top of B": (20, 9, b.ZMax - .5), "bottom of B": (20, 9, b.ZMin + .5),
             "B at low y": (20, b.YMin + .5, 10), "B at high y": (20, b.YMax - .5, 10)}
    return [name for name, p in walls.items() if not shell.Shape.isInside(V(*p), 1e-6, True)]


def sound(doc, label, face, shell=None):
    shell = shell or doc.Shell
    shape = shell.Shape
    check("Invalid" not in shell.State and shape.isValid() and shape.Volume < 0.9 * doc.Body.Shape.Volume
          and opened(doc, shell) == [face], f"{label}: {shell.getStatusString()}, open {opened(doc, shell)}")


def refused(doc, label):
    check("Invalid" in doc.Shell.State and doc.Shell.getStatusString() == WRONG,
          f"{label}: refused ({doc.Shell.State} {doc.Shell.getStatusString()}, open {opened(doc, doc.Shell)})")


for name, (edit, wrong) in EDITS.items():
    for face, point in FACES.items():
        print(f"[{name}; open: {face}]")
        env = model()
        doc = env.doc
        env.run("CAD.SHELL", base="Body", faces=[number(doc.Body.Shape, point)], thickness=mm(1), name="Shell")
        check(doc.Shell.TypeId == "Part::Thickness", f"shelled: {doc.Shell.TypeId}")
        doc.addObject("Part::Mirroring", "After").Source = doc.Shell  # something made of the shell
        doc.recompute()
        sound(doc, "made", face)
        volume = doc.After.Shape.Volume
        doc.openTransaction("Edit")
        edit(doc)
        doc.recompute()
        doc.commitTransaction()
        if wrong:
            refused(doc, "edited")
            check(close(doc.After.Shape.Volume, volume, 1e-6), "what is made of it is not made of the wrong wall")
        else:
            sound(doc, "edited", face)
        doc.undo()
        doc.recompute()
        sound(doc, "Undo", face)
        doc.redo()
        doc.recompute()
        if wrong:
            refused(doc, "Redo")
            where = (2, 2, 22) if name == "A moved" and face == "top of A" else point
            env.run("CAD.SHELL", base="Body", faces=[number(doc.Body.Shape, where)], thickness=mm(1), name="Again")
            sound(doc, "shelled again, as the message says", face, doc.Again)
        FoamApp.closeDocument(doc.Name)

print("[the body edited by FoamCAD's own command]")
env = model()
doc = env.doc
env.run("CAD.SHELL", base="Body", faces=[number(doc.Body.Shape, (2, 2, 20))], thickness=mm(1), name="Shell")
said = env.run("CAD.FEATURE.EDIT", object="B", property="Width", value=mm(17), on_failure="refuse", quiet=True)
check(not said.succeeded and WRONG in said.message, f"on_failure refuse: refused, and it says why: {said.message}")
check(doc.B.Width.Value == 14, "nothing changed")
sound(doc, "the shell", "top of A")
said = env.run("CAD.FEATURE.EDIT", object="B", property="Width", value=mm(17), quiet=True)
check(said.succeeded and doc.B.Width.Value == 17 and any(WRONG in w for w in said.warnings),
      f"on_failure mark, the default: the edit is kept, and it says why the shell failed: {said.warnings}")
doc.undo()
doc.recompute()
sound(doc, "Undo, as it says: the shell", "top of A")

print("[the wall itself edited, no wall at all, and walls that are right]")
env = model()
doc = env.doc
env.run("CAD.SHELL", base="Body", faces=[number(doc.Body.Shape, (2, 2, 20))], thickness=mm(1), name="Shell")
home = doc.Shell.Shape.Volume
for value in (-9, -30):
    doc.Shell.Value = value
    doc.recompute()
    check("Invalid" in doc.Shell.State or doc.Shell.Shape.isValid() and doc.Shell.Shape.Volume < doc.Body.Shape.Volume * .999,
          f"wall {-value} mm: {doc.Shell.getStatusString()}")
doc.Shell.Value = 0
doc.recompute()
check("Invalid" not in doc.Shell.State and close(doc.Shell.Shape.Volume, doc.Body.Shape.Volume, 1e-6), "no wall: the body")
doc.Shell.Value = -1
doc.recompute()
check(close(doc.Shell.Shape.Volume, home, 1e-6), "1 mm again")
for join in ("Arc", "Intersection"):
    for mode in ("Skin", "RectoVerso"):
        for value in (1, -1):
            wedge = Part.makePolygon([V(), V(40, 0, 0), V(40, 6, 0), V()])  # its sharp edge reaches out far when offset
            made = doc.addObject("Part::Feature", "Wedge")
            made.Shape = Part.Face(wedge).extrude(V(0, 0, 20))
            shell = doc.addObject("Part::Thickness", "Plain")
            shell.Faces = (made, [f"Face{number(made.Shape, (30, 2, 20))}"])
            shell.Value, shell.Join, shell.Mode = value, join, mode
            doc.recompute()
            try:
                direct = made.Shape.makeThickness([made.Shape.Faces[int(shell.Faces[1][0][4:]) - 1]], value, 1e-7, False, False,
                                                  ("Skin", "Pipe", "RectoVerso").index(mode), ("Arc", "Tangent", "Intersection").index(join))
                good = direct.isValid() and bool(direct.Solids) and not (value < 0 and mode == "Skin"
                                                                         and direct.Volume >= .999 * made.Shape.Volume)
            except Exception:  # noqa: BLE001 - OCCT refuses
                good = False
            check(good == ("Invalid" not in shell.State), f"{join} {mode} {value}: OCCT {good}, {shell.getStatusString()}")

print("[never refused: a wall that is right, or one that cannot be judged]")
box = Part.makeBox(40, 30, 20)
broken = Part.Solid(Part.Shell(box.Faces[:5] + [box.Faces[5].reversed()]))
meshed = Part.makeCylinder(10, 40)
meshed.tessellate(2.0)
for name, body, side, value in (("a reversed body", box.reversed(), (20, 15, 20), -1),
                                ("a cavity of a hundred-thousandth of the body", box, (20, 15, 20), -14.99),
                                ("a body that is itself invalid", broken, (40, 15, 10), -1),
                                ("a cone open at its side, whose wall OCCT calls invalid", Part.makeCone(20, 0, 60), (10, 0, 30), -.3),
                                ("a round body with a coarse display mesh, outward", meshed, (0, 0, 40), 1)):
    made = doc.addObject("Part::Feature", "Made")
    made.Shape = body
    shell = doc.addObject("Part::Thickness", "Kept")
    shell.Faces, shell.Value = (made, [f"Face{number(made.Shape, side)}"]), value
    doc.recompute()
    check("Invalid" not in shell.State, f"{name}: {shell.getStatusString()}, valid {shell.Shape.isValid()}, volume "
                                        f"{shell.Shape.Volume:.6g} of {made.Shape.Volume:.6g}")

finish("BUG-5116 PLAIN SHELL AFTER EDIT CHECK")
