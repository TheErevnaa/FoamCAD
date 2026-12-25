# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5100: a shell made by the boolean tree follows when the body under it is moved by its own Placement.

The inner wall is the body's boolean made again from offset operands. Each such boolean stands where the body's own
Placement puts it, but nothing told it when that Placement changed: the inner wall stayed, and the shell was a wrong
solid without a message. Checked for a fuse, a cut, a common and a cut inside a fuse, moved by hand, by Move, back by
hand and by Undo and Redo, and in a file opened again, also one that was saved wrong.

Run:  foamcadcmd Test/bug5100_moved_source_native_check.py
"""
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad import closed_shell  # noqa: E402

HOME = FoamApp.Placement()
AWAY = FoamApp.Placement(V(5, 0, 0), FoamApp.Rotation())
TURNED = FoamApp.Placement(V(5, -3, 2), FoamApp.Rotation(V(0, 0, 1), 90))


def model(kind, placement=HOME):
    """A closed shell "Shell"; the boolean whose Placement is written is "Moved", the body itself or a part of it."""
    env = Env("Moved5100" + kind)
    env.doc.UndoMode = 1
    register_families(env.facade)
    env.box("A", 10, 20, 20)
    env.box("B", 21, 20, 20, at=(4, 0, 0) if kind == "COMMON" else (9, 0, 0))
    if kind == "NESTED":
        env.box("C", 6, 6, 30, at=(20, 7, -5))
        env.run("CAD.BOOLEAN.CUT", base="B", tool="C", name="Moved")
        env.run("CAD.BOOLEAN.FUSE", base="A", tools=["Moved"], name="Bar")
    elif kind == "CUT":
        env.box("C", 4, 6, 30, at=(3, 7, -5))
        env.run("CAD.BOOLEAN.CUT", base="A", tool="C", name="Moved")
    elif kind == "COMMON":
        env.run("CAD.BOOLEAN.COMMON", base="A", tool="B", name="Moved")
    else:
        env.run("CAD.BOOLEAN.FUSE", base="A", tools=["B"], name="Moved")
    base = "Bar" if kind == "NESTED" else "Moved"
    env.doc.Moved.Placement = placement
    env.doc.recompute()
    attempt = closed_shell._attempt
    with mock.patch.object(closed_shell, "_attempt", lambda obj, run: "made to fail" if (
            obj.TypeId == "Part::Offset" and obj.Source.Name == base) else attempt(obj, run)):
        result = env.run("CAD.SHELL", base=base, thickness=mm(1), name="Shell")
    check(result.succeeded and env.doc.Shell.ShellMethod == "boolean-tree", f"{kind}: shelled by the boolean tree")
    return env


def inner(doc):
    return [o for o in doc.Objects if "_Inner" in o.Name]


def measure(doc):
    """What a rebuild of everything must leave as it is: each solid's volume, faces and centre."""
    return {o.Name: (o.Shape.Volume, len(o.Shape.Faces), *(o.Shape.Solids[0].CenterOfMass if o.Shape.Solids else ()))
            for o in [doc.Moved, *inner(doc), doc.Shell]}


def differs(now, then):
    return sorted(n for n in then if len(now[n]) != len(then[n])
                  or any(not close(a, b, 1e-7) for a, b in zip(now[n], then[n])))


def right(doc, label, volume=None):
    """The shell is valid, nothing waits for a rebuild and, with `volume`, the wall is the one it was (moved as one)."""
    now = measure(doc)
    stale = [o.Name for o in doc.Objects if "Touched" in o.State or "Invalid" in o.State]
    check(doc.Shell.Shape.isValid() and not stale
          and (volume is None or close(doc.Shell.Shape.Volume, volume, 1e-7)),
          f"{label}: shell {doc.Shell.Shape.Volume:.3f} mm3"
          + (f", {volume:.3f} before" if volume else "") + f" (stale {stale})")
    return now


def rebuilt(doc, label):
    """Last on a model: everything computed again changes nothing."""
    now = measure(doc)
    for obj in doc.Objects:
        obj.touch()
    doc.recompute()
    check(not differs(now, measure(doc)), f"{label}: a rebuild of everything changes nothing ({differs(now, measure(doc))})")


def by_hand(doc, placement):
    """As the property editor writes it: one transaction, then the recompute."""
    doc.openTransaction("Placement")
    doc.Moved.Placement = placement
    doc.recompute()
    doc.commitTransaction()


def as_116():
    """Moves as 1.1.6 made them: nothing tells the inner wall."""
    observer = type(FoamApp._foamcad_merge_observer).slotChangedObject
    return mock.patch.dict(observer.__globals__, _BOOLEANS=frozenset())


folder = tempfile.mkdtemp(prefix="foamcad-bug5100-")
try:
    for kind in ("FUSE", "CUT", "COMMON", "NESTED"):
        print(f"[{kind}]")
        env = model(kind)
        doc = env.doc
        whole = None if kind == "NESTED" else doc.Shell.Shape.Volume  # a part of the body moved alone changes the wall
        home = right(doc, "as made", whole)
        built = [n.Name for n in inner(doc)]
        by_hand(doc, AWAY)
        away = right(doc, "moved by hand", whole)
        check(not kind == "NESTED" or differs(away, home), "the shell changed")
        doc.undo()
        doc.recompute()
        check(not differs(right(doc, "Undo", whole), home), "Undo: as made")
        doc.redo()
        doc.recompute()
        check(not differs(right(doc, "Redo", whole), away), "Redo: as moved")
        by_hand(doc, HOME)
        check(not differs(right(doc, "moved back by hand", whole), home), "moved back: as made")
        by_hand(doc, TURNED)
        turned = right(doc, "turned by hand", whole)
        twin = model(kind, TURNED).doc
        check(not differs(turned, measure(twin)), f"turned: as shelled there ({differs(turned, measure(twin))})")
        FoamApp.closeDocument(twin.Name)
        by_hand(doc, HOME)
        moved = env.run("DIRECT.MOVE.BODY", base="Moved", position=[mm(5), mm(0), mm(0)])
        check(moved.succeeded and not differs(right(doc, "Move", whole), away), "Move: as moved by hand")
        env.run("DOC.HISTORY.UNDO")
        check(not differs(right(doc, "Undo of Move", whole), home), "Undo of Move: as made")
        env.run("DOC.HISTORY.REDO")
        check(not differs(right(doc, "Redo of Move", whole), away), "Redo of Move: as moved")
        env.run("DOC.HISTORY.UNDO")

        saved = str(Path(folder) / f"{kind}.FCStd")
        doc.saveAs(saved)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(saved)
        check([n.Name for n in inner(doc)] == built and not [o.Name for o in doc.Objects if "Touched" in o.State],
              "opened again: nothing to rebuild")
        by_hand(doc, TURNED)
        check(not differs(right(doc, "opened, turned by hand", whole), turned), "opened: as turned before")

        # As 1.1.6 saved it: the body moved, the inner wall where it was.
        by_hand(doc, HOME)
        with as_116():
            by_hand(doc, AWAY)
        wrong = doc.Shell.Shape.Volume
        doc.saveAs(saved)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(saved)
        check(any("Touched" in n.State for n in inner(doc)), f"saved wrong ({wrong:.3f} mm3): its inner wall is due for a rebuild")
        check(differs(measure(doc), away), "and was wrong indeed")
        doc.recompute()
        check(not differs(right(doc, "saved wrong, rebuilt", whole), away), "saved wrong: right after the next rebuild")
        rebuilt(doc, kind)
        FoamApp.closeDocument(doc.Name)
finally:
    shutil.rmtree(folder, ignore_errors=True)

finish("BUG-5100 MOVED SOURCE CHECK")
