# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5112: an open shell keeps the face open that was opened when an operand of the body under it is edited.

An operand resized, moved or given another round makes the body gain or lose faces, and the others get other numbers. A
shell that knows its opened faces by number then opened another one, without a message. Checked against the body shelled
afresh with the face that was meant, for the three kinds of open shell: made by the boolean tree, by Part's Thickness
("plain", which follows its faces itself; where it cannot shell the edited body afresh, nothing is compared) and with a
thickness per face; also Undo and Redo, a file opened again, a face cut in two, a face that is gone and another choice.

Run:  foamcadcmd Test/bug5112_opened_face_native_check.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import closed_shell, features  # noqa: E402

#: The face meant: a point on it, after an edit that moves it as well.
FACES = {"top of A": (2, 2, 20), "end of B": (30, 10, 10)}


def rounds(obj, *edges):
    obj.Edges = [(k, 2.0, 2.0) for k in edges]


def add_fillet(doc):
    made = doc.B.newObject("PartDesign::Fillet", "Round")
    made.Base, made.Radius = (doc.Block, ["Edge1", "Edge3"]), 2


#: name: (what B is, the edit, {face: the point on it after the edit})
EDITS = {
    "B wider, flush with A": ("box", lambda d: (setattr(d.B, "Width", 17), None), {}),
    "B higher than A": ("box", lambda d: setattr(d.B, "Height", 40), {}),
    "B shorter": ("box", lambda d: setattr(d.B, "Length", 15), {"end of B": (24, 10, 10)}),
    "B moved, flush with A": ("box", lambda d: setattr(d.B, "Placement", FoamApp.Placement(V(9, 0, 3), FoamApp.Rotation())), {}),
    "A moved": ("box", lambda d: setattr(d.A, "Placement", FoamApp.Placement(V(0, 0, 2), FoamApp.Rotation())),
                {"top of A": (2, 2, 22)}),
    "more rounds on B": ("rounded", lambda d: rounds(d.B, 1, 3, 5), {}),
    "fewer rounds on B": ("rounded", lambda d: rounds(d.B, 3), {}),
    "a fillet added to body B": ("body", add_fillet, {}),
}


def model(what, edit=None):
    env = Env("Opened5112")
    env.doc.UndoMode = 1
    doc = env.doc
    env.box("A", 10, 20, 20)
    if what == "body":
        doc.addObject("PartDesign::Body", "B")
        block = doc.B.newObject("PartDesign::AdditiveBox", "Block")
    else:
        block = doc.addObject("Part::Box", "B" if what == "box" else "Block")
    block.Length, block.Width, block.Height = 21, 14, 14
    (doc.B if what == "body" else block).Placement.Base = V(9, 3, 3)
    doc.recompute()
    if what == "rounded":
        doc.addObject("Part::Fillet", "B").Base = block
        rounds(doc.B, 1, 3)
    doc.addObject("Part::MultiFuse", "Body").Shapes = [doc.B, doc.A]
    if edit is not None:
        edit(doc)
    doc.recompute()
    return env


def number(shape, point):
    probe = Part.Vertex(*point)
    return next((i for i, f in enumerate(shape.Faces, 1) if f.distToShape(probe)[0] < 1e-6), None)


def shelled(env, way, point):
    attempt, recompute = closed_shell._attempt, features._recompute
    faces = [number(env.doc.Body.Shape, p) for p in (point if isinstance(point, list) else [point])]

    def no_thickness(ctx, o, *args, **kwargs):
        if way == "tree" and o.TypeId == "Part::Thickness":
            raise features.GeometryError("made to fail")
        return recompute(ctx, o, *args, **kwargs)

    more = {}
    if way == "per face":  # the bottom of A
        more["face_thickness"] = [{"face": number(env.doc.Body.Shape, (2, 2, env.doc.A.Placement.Base.z)), "thickness": mm(1.5)}]
    with mock.patch.object(closed_shell, "_attempt", lambda o, run: "made to fail" if (
            o.TypeId == "Part::Offset" and o.Source.Name == "Body") else attempt(o, run)), \
            mock.patch.object(features, "_recompute", no_thickness):
        result = env.run("CAD.SHELL", base="Body", faces=faces, thickness=mm(1), name="Shell", **more)
    kind = env.doc.Shell.TypeId if result.succeeded else result.message
    if way == "plain" and kind == "Part::Cut":  # Part's Thickness cannot shell this body
        return False
    check(kind == {"tree": "Part::Cut", "plain": "Part::Thickness", "per face": "Part::FeaturePython"}[way], f"shelled: {kind}")
    return result.succeeded


def opened(doc):
    """Which walls are missing: half a wall behind a point of each side of the body."""
    a, b = doc.A.Shape.BoundBox, doc.B.Shape.BoundBox
    walls = {"top of A": (2, 2, a.ZMax - .5), "bottom of A": (2, 2, a.ZMin + .5), "back of A": (.5, 10, a.ZMin + 10),
             "A at y 0": (2, a.YMin + .5, a.ZMin + 10), "A at y 20": (2, a.YMax - .5, a.ZMin + 10),
             "end of B": (b.XMax - .5, 9, 10), "top of B": (20, 9, b.ZMax - .5), "bottom of B": (20, 9, b.ZMin + .5),
             "B at low y": (20, b.YMin + .5, 10), "B at high y": (20, b.YMax - .5, 10)}
    return [name for name, p in walls.items() if not doc.Shell.Shape.isInside(V(*p), 1e-6, True)]


def measure(doc):
    shape = doc.Shell.Shape
    centre = sum((s.CenterOfMass * s.Volume for s in shape.Solids), V()) / shape.Volume
    return (shape.Volume, len(shape.Faces), len(shape.Solids), *centre)


def stale(doc):
    return [o.Name for o in doc.Objects if "Touched" in o.State or "Invalid" in o.State]


def right(doc, label, want):
    now = measure(doc)
    check(doc.Shell.Shape.isValid() and not stale(doc) and all(close(a, b, 1e-6) for a, b in zip(now, want)),
          f"{label}: {[round(x, 2) for x in now]}, meant {[round(x, 2) for x in want]} (stale {stale(doc)})")


folder = tempfile.mkdtemp(prefix="foamcad-bug5112-")
try:
    for way in ("tree", "plain", "per face"):
        for name, (what, edit, moved) in EDITS.items():
            for face, point in FACES.items():
                print(f"[{way}: {name}; open: {face}]")
                twin = model(what, edit)
                env = model(what)
                made = shelled(twin, way, moved.get(face, point))
                if not shelled(env, way, point) or not made:
                    print(f"  not compared: no plain shell of the body {'before' if made else 'after'} the edit")
                    FoamApp.closeDocument(twin.doc.Name)
                    FoamApp.closeDocument(env.doc.Name)
                    continue
                want, doc = measure(twin.doc), env.doc
                numbers = f"face {number(doc.Body.Shape, point)} -> {number(twin.doc.Body.Shape, moved.get(face, point))}"
                FoamApp.closeDocument(twin.doc.Name)
                home = measure(doc)
                saved = str(Path(folder) / f"{len(list(Path(folder).iterdir()))}.FCStd")
                doc.saveAs(saved)
                doc.openTransaction("Edit")
                edit(doc)
                doc.recompute()
                doc.commitTransaction()
                right(doc, f"edited ({numbers}; {way}: {name}; {face})", want)
                check(opened(doc) == [face], f"open: {opened(doc)}")
                doc.undo()
                doc.recompute()
                right(doc, "Undo", home)
                doc.redo()
                doc.recompute()
                right(doc, "Redo", want)
                FoamApp.closeDocument(doc.Name)
                for label in ("opened", "a file of 1.1.6 opened"):
                    doc = FoamApp.openDocument(saved)
                    check(not stale(doc), f"{label}: nothing to rebuild")
                    if label == "opened":
                        for obj in doc.Objects:  # as 1.1.6 saved it, for the second round
                            for prop in [p for p in obj.PropertiesList if p.startswith(("OpenFaces", "FaceThicknesses")) and p.endswith(("Link", "Kept", "Seen"))]:
                                obj.removeProperty(prop)
                        for obj in doc.Objects:
                            obj.purgeTouched()
                        old = saved.replace(".FCStd", "-116.FCStd")
                        doc.saveAs(old)
                        FoamApp.closeDocument(doc.Name)
                        doc = FoamApp.openDocument(saved)
                        saved = old
                    edit(doc)
                    doc.recompute()
                    right(doc, f"{label}, edited", want)
                    FoamApp.closeDocument(doc.Name)

    def bar(doc):  # across the top of A
        env_bar = doc.addObject("Part::Box", "Bar")
        env_bar.Length, env_bar.Width, env_bar.Height, env_bar.Placement.Base = 10, 6, 6, V(0, 7, 18)
        doc.Body.Shapes = [doc.B, doc.A, env_bar]

    for way in ("tree", "per face"):
        print(f"[{way}: the opened face cut in two, gone, chosen anew]")
        twin, env = model("box", bar), model("box")
        shelled(twin, way, [(2, 2, 20), (2, 18, 20)])
        shelled(env, way, FACES["top of A"])
        doc = env.doc
        bar(doc)
        doc.recompute()
        right(doc, "cut in two", measure(twin.doc))
        FoamApp.closeDocument(twin.doc.Name)
        FoamApp.closeDocument(doc.Name)
        env = model("box")
        shelled(env, way, FACES["end of B"])
        doc, home = env.doc, measure(env.doc)
        maker = doc.Shell.ShellOpening if way == "tree" else doc.Shell
        doc.openTransaction("Edit")
        doc.B.Length = 5  # inside A
        doc.B.Placement = FoamApp.Placement(V(3, 3, 3), FoamApp.Rotation())
        doc.recompute()
        doc.commitTransaction()
        check(maker.getStatusString() == "Body no longer has the faces chosen for this shell", f"gone: {maker.getStatusString()}")
        doc.undo()
        doc.recompute()
        right(doc, "Undo", home)
        maker.OpenFaces = [number(doc.Body.Shape, FACES["top of A"])]
        doc.recompute()
        check(opened(doc) == ["top of A"], f"chosen anew, open: {opened(doc)}")
        doc.B.Height = 40
        doc.recompute()
        check(opened(doc) == ["top of A"], f"chosen anew, edited, open: {opened(doc)}")
        if way == "per face":
            doc.Shell.FaceThicknesses = json.dumps({number(doc.Body.Shape, (30, 10, 10)): 3})
            doc.recompute()
            thick = doc.Shell.Shape.isInside(V(27.5, 9, 10), 1e-6, False)
            doc.B.Height = 14
            doc.recompute()
            check(thick and doc.Shell.Shape.isInside(V(27.5, 9, 10), 1e-6, False) and opened(doc) == ["top of A"],
                  f"another wall chosen, edited: {doc.Shell.FaceThicknesses}")
        FoamApp.closeDocument(doc.Name)
finally:
    shutil.rmtree(folder, ignore_errors=True)

finish("BUG-5112 OPENED FACE CHECK")
