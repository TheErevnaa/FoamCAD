# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5108: a shell made by the boolean tree follows when the operands of the body under it are changed.

The inner wall is the body's boolean made again from offset operands. An operand added to the body, taken out of it or
put in another's place changed the outer wall only: the shell was a wrong solid without a message. Checked against the
same body shelled afresh for a fuse, a cut, a common, a cut inside a fuse, an outward and an open shell; also by the
app's own command, by Undo and Redo, and in a file opened again, one that was saved wrong among them.

Run:  foamcadcmd Test/bug5108_changed_operands_native_check.py
"""
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, close, finish, mm  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import closed_shell, features  # noqa: E402

#: name: (size, corner). A and B stand side by side, C lies over B's end, T goes through both, M over A and B, E through C.
BOXES = {"A": ((10, 20, 20), (0, 0, 0)), "B": ((21, 20, 20), (9, 0, 0)), "C": ((12, 14, 26), (25, 3, 2)),
         "T": ((5, 6, 30), (4, 7, -5)), "U": ((8, 5, 30), (17, 6, -5)), "M": ((22, 30, 13), (3, -4, 4)),
         "E": ((6, 8, 40), (28, 6, -5))}


def model(kind, body, *, way="in", faces=None):
    """A closed shell "Shell" (or one open at the top of A) of "Body": the operands `body`; NESTED: A and "Part" of them."""
    env = Env("Operands5108" + kind)
    env.doc.UndoMode = 1
    register_families(env.facade)
    for name, (size, at) in BOXES.items():
        env.box(name, *size, at=at)
    target = "Part" if kind == "NESTED" else "Body"
    obj = env.doc.addObject({"FUSE": "Part::MultiFuse", "COMMON": "Part::MultiCommon"}.get(kind, "Part::Cut"), target)
    write(obj, body)
    if kind == "NESTED":
        env.doc.addObject("Part::MultiFuse", "Body").Shapes = [env.doc.A, obj]
    env.doc.recompute()
    shelled(env, f"{kind} {way} of {body}", way, faces)
    return env


def shelled(env, label="", way="in", faces=None):
    attempt, more = closed_shell._attempt, {}
    if way == "open":  # the top of A, wherever it is numbered
        more["faces"] = faces or [top(env.doc.Body.Shape)]
    recompute = features._recompute

    def no_thickness(ctx, o, *args, **kwargs):
        if o.TypeId == "Part::Thickness":
            raise features.GeometryError("made to fail")
        return recompute(ctx, o, *args, **kwargs)

    with mock.patch.object(closed_shell, "_attempt", lambda o, run: "made to fail" if (
            o.TypeId == "Part::Offset" and o.Source.Name == "Body") else attempt(o, run)), \
            mock.patch.object(features, "_recompute", no_thickness):
        result = env.run("CAD.SHELL", base="Body", thickness=mm(1), name="Shell", inward=way != "out", **more)
    made = env.doc.getObject("Shell")
    check(result.succeeded and getattr(shell(env.doc), "ShellMethod", "") == "boolean-tree",
          f"{label}: shelled by the boolean tree ({made and made.TypeId}; {result.message if not result.succeeded else ''})")


def top(shape):
    """The face at z = 20 over the point (2, 2)."""
    import Part
    probe = Part.Vertex(2, 2, 20)
    return next(i for i, f in enumerate(shape.Faces, 1) if f.distToShape(probe)[0] < 1e-6 and abs(f.normalAt(0, 0).z) > 0.9)


def shell(doc):
    made = doc.Shell
    return made.Base if getattr(made, "ShellOpening", None) is not None else made


def write(obj, names):
    links = [obj.Document.getObject(n) for n in names]
    if hasattr(obj, "Shapes"):
        obj.Shapes = links
    else:
        obj.Base, obj.Tool = links


def by_hand(doc, target, names):
    """As the property editor and a drop in the tree write it: one transaction, then the recompute."""
    doc.openTransaction("Operands")
    write(doc.getObject(target), names)
    doc.recompute()
    doc.commitTransaction()


def measure(doc):
    made = doc.Shell.Shape
    helpers = [o for o in doc.Objects if "_Inner" in o.Name or "_Offset" in o.Name]
    centre = sum((s.CenterOfMass * s.Volume for s in made.Solids), FoamApp.Vector()) / made.Volume
    return (made.Volume, len(made.Faces), len(made.Solids), *centre, len(helpers),
            len(doc.Shell.ShellOffsets), len(shell(doc).ShellOffsets))


def same(a, b):
    return len(a) == len(b) and all(close(x, y, 1e-6) for x, y in zip(a, b))


def right(doc, label, want):
    now = measure(doc)
    stale = [o.Name for o in doc.Objects if "Touched" in o.State or "Invalid" in o.State]
    check(doc.Shell.Shape.isValid() and not stale and same(now, want),
          f"{label}: {[round(x, 3) for x in now]}, shelled afresh {[round(x, 3) for x in want]} (stale {stale})")


def refused(doc, label):
    text = doc.Shell.ShellOpening.getStatusString()
    check("no longer has the faces" in text and "Touched" in doc.Shell.State, f"{label}: refused ({text})")


def fresh(kind, body, way="in", faces=None):
    env = model(kind, body, way=way, faces=faces)
    want = measure(env.doc)
    FoamApp.closeDocument(env.doc.Name)
    return want


def as_116():
    """Edits as 1.1.6 made them: nothing tells the inner wall."""
    observer = type(FoamApp._foamcad_merge_observer).slotChangedObject
    return mock.patch.dict(observer.__globals__, _BOOLEANS=frozenset())


CASES = (("FUSE", "in", "AB", ("ABC", "AC", "CAB", "BA")), ("FUSE", "out", "AB", ("ABC", "AC")),
         ("FUSE", "open", "AB", ("ABC", "AC")), ("CUT", "in", "AT", ("BU", "MT", "AT")),
         ("CUT", "out", "BU", ("AT",)), ("COMMON", "in", "BM", ("BMU", "AM")), ("NESTED", "in", "BU", ("BT", "MU")),
         ("NESTED", "open", "BU", ("MU",)))
folder = tempfile.mkdtemp(prefix="foamcad-bug5108-")
try:
    for kind, way, first, others in CASES:
        print(f"[{kind} {way}]")
        env = model(kind, first, way=way)
        doc, home = env.doc, measure(env.doc)
        target = "Part" if kind == "NESTED" else "Body"
        for body in others:
            want = fresh(kind, body, way)
            by_hand(doc, target, body)
            right(doc, f"{first} -> {body}", want)
            doc.undo()
            doc.recompute()
            right(doc, "Undo", home)
            doc.redo()
            doc.recompute()
            right(doc, "Redo", want)
            by_hand(doc, target, first)
            right(doc, f"{body} -> {first}", home)
        FoamApp.closeDocument(doc.Name)

        # As 1.1.6 saved it: the body changed, the inner wall of the operands it had.
        env = model(kind, first, way=way)
        doc, saved = env.doc, str(Path(folder) / f"{kind}{way}.FCStd")
        with as_116():
            by_hand(doc, target, others[0])
        opened = list(doc.Shell.ShellOpening.OpenFaces) if way == "open" else None  # the hole stays where the file has it
        want = fresh(kind, others[0], way, opened)
        check(not same(measure(doc), want), f"saved wrong: {doc.Shell.Shape.Volume:.3f} mm3 for {want[0]:.3f}")
        doc.saveAs(saved)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(saved)
        doc.recompute()
        right(doc, "saved wrong, opened and rebuilt", want)
        for obj in doc.Objects:
            obj.touch()
        doc.recompute()
        right(doc, "everything rebuilt", want)
        doc.save()
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(saved)
        check(not [o.Name for o in doc.Objects if "Touched" in o.State], "opened again: nothing to rebuild")
        by_hand(doc, target, first)
        if opened and not doc.Shell.ShellOpening.OpenFaces:
            refused(doc, "the file's open face was on the operand taken out")
        else:
            right(doc, "opened again, changed back",
                  fresh(kind, first, way, list(doc.Shell.ShellOpening.OpenFaces)) if opened else home)
        FoamApp.closeDocument(doc.Name)

    print("[the app's own commands]")
    env = model("FUSE", "AB")
    doc, home, want = env.doc, measure(env.doc), fresh("FUSE", "AC")
    result = env.run("CAD.FEATURE.EDIT", object="Body", reattach_property="Shapes", reattach_to="C", reattach_replace="B")
    check(result.succeeded, f"Edit Feature: C in the place of B ({result.message})")
    right(doc, "Edit Feature", want)
    env.run("DOC.HISTORY.UNDO")
    right(doc, "Undo", home)
    env.run("DOC.HISTORY.REDO")
    right(doc, "Redo", want)
    result = env.run("CAD.FEATURE.SET", object="Shell", property="ShellThickness", value=mm(1.5))
    offsets = [o for o in doc.Objects if o.TypeId == "Part::Offset"]
    check(result.succeeded and bool(offsets) and all(close(abs(closed_shell._mm(o.Value)), 1.5) for o in offsets),
          f"the wall of the changed shell can still be set ({result.message})")
    FoamApp.closeDocument(doc.Name)

    env = model("FUSE", "AB")
    doc = env.doc
    env.run("CAD.BOOLEAN.CUT", base="C", tool="E", name="Other")
    twin = model("FUSE", "AB")
    twin.run("CAD.BOOLEAN.CUT", base="C", tool="E", name="Other")
    result = env.run("CAD.DELETE", objects=["B"], replace_with="Other")
    check(result.succeeded and doc.getObject("B") is None, f"Delete B, a cut takes its place ({result.message})")
    parts = [n.Name for n in doc.Body.Shapes]
    twin.doc.removeObject("Shell")
    for name in [o.Name for o in twin.doc.Objects if "_Inner" in o.Name] + [o.Name for o in twin.doc.Objects if "_Offset" in o.Name]:
        twin.doc.removeObject(name)
    write(twin.doc.Body, ["A", "Other"])
    twin.doc.recompute()
    shelled(twin, "the same body")
    right(doc, f"Body of {parts}", measure(twin.doc))
    FoamApp.closeDocument(twin.doc.Name)
    FoamApp.closeDocument(doc.Name)

    print("[the opened face goes]")
    env = model("FUSE", "AB", way="open")
    doc, home_open = env.doc, measure(env.doc)
    by_hand(doc, "Body", "CE")
    refused(doc, "neither A nor B is left")
    doc.undo()
    doc.recompute()
    right(doc, "Undo", home_open)
    FoamApp.closeDocument(doc.Name)

    print("[another body under the shell]")
    env = model("FUSE", "AB")
    doc = env.doc
    doc.openTransaction("Base")
    doc.Shell.Base = doc.M
    doc.recompute()
    doc.commitTransaction()
    check(close(doc.Shell.Shape.Volume, 22 * 30 * 13 - 20 * 28 * 11, 1e-9)
          and not [o.Name for o in doc.Objects if "_Inner" in o.Name], f"a plain box: {doc.Shell.Shape.Volume:.3f} mm3")
    doc.undo()
    doc.recompute()
    right(doc, "Undo", home)

    print("[an operand that cannot be offset]")
    attempt = closed_shell._attempt
    with mock.patch.object(closed_shell, "_attempt", lambda o, run: "made to fail" if (
            o.TypeId == "Part::Offset" and o.Source is doc.C) else attempt(o, run)):
        by_hand(doc, "Body", "ABC")
    failed = [o.Name for o in doc.Objects if "Invalid" in o.State]
    check(failed and "Touched" in doc.Shell.State, f"the shell is not given out as right ({failed})")
    doc.undo()
    doc.recompute()
    right(doc, "Undo", home)
    by_hand(doc, "Body", "ABC")
    right(doc, "and with one that can", fresh("FUSE", "ABC"))

    print("[operands deleted by the core]")
    doc.openTransaction("Delete")
    doc.removeObject("B")
    doc.recompute()
    doc.commitTransaction()
    failed = [o.Name for o in doc.Objects if "Invalid" in o.State]
    check(failed or same(measure(doc), fresh("FUSE", "AC")), f"B deleted: refused or right ({failed})")
    doc.undo()
    doc.recompute()
    right(doc, "Undo", fresh("FUSE", "ABC"))
    by_hand(doc, "Body", "AB")
    right(doc, "and changed after it", home)
    for obj in reversed(doc.Objects):
        doc.removeObject(obj.Name)
    check(not doc.Objects, "everything deleted")
    FoamApp.closeDocument(doc.Name)
finally:
    shutil.rmtree(folder, ignore_errors=True)

finish("BUG-5108 CHANGED OPERANDS CHECK")
