# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-36-4 (FoamCADCmd): formulas on sketch constraints whose name a formula cannot hold (h, mm, Hole's width) survive
save and reopen, and formulas by number follow their constraint when others are deleted."""
import os
import tempfile
import threading
import traceback
from pathlib import Path

threading.Timer(170, lambda: os._exit(9)).start()
import FoamApp
import Part
import Sketcher

LINES = []
FOLDER = Path(tempfile.mkdtemp(prefix="p38-names-"))


def check(label, ok, detail=""):
    LINES.append(("[PASS] " if ok else "[FAIL] ") + ascii(label) + (" -- " + ascii(detail) if detail != "" else ""))


def make(names=("", "", "", "")):
    """Four lines of 10, 11, 12, 13 mm with a length each, and a box."""
    doc = FoamApp.newDocument("Names")
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    for i, name in enumerate(names):
        sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 5 * i, 0), FoamApp.Vector(10 + i, 5 * i, 0)))
        sketch.addConstraint(Sketcher.Constraint("Distance", i, 10.0 + i))
        if name:
            sketch.renameConstraint(i, name)
    return doc, sketch, doc.addObject("Part::Box", "Box")


def formulas(*objects):
    return [list(o.ExpressionEngine) for o in objects]


def reopen(doc):
    path = str(FOLDER / "names.foamcad")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    return doc, doc.Sketch, doc.Box


def names():
    for name in ("Bore", "w1", "Gr\u00f6\u00dfe", "Hole's width", 'Bore 3/4"', "h", "m", "mm", "pi", "12 mm", "a-b"):
        doc, sketch, box = make(("Width", "", "", ""))
        sketch.setExpression("Constraints.Width", "10 mm + 5 mm")
        box.setExpression("Length", "Sketch.Constraints.Width + 1 mm")
        doc.recompute()
        doc.UndoMode = 1
        doc.openTransaction("rename")
        sketch.renameConstraint(0, name)
        doc.commitTransaction()
        doc.recompute()
        check(f"{name}: renamed, both formulas work", abs(box.Length.Value - 16) < 1e-9 and "Up-to-date" in box.State,
              (formulas(sketch, box), box.State))
        doc.undo()
        doc.recompute()
        check(f"{name}: undo", sketch.Constraints[0].Name == "Width" and box.ExpressionEngine[0][1] == "Sketch.Constraints.Width + 1 mm"
              and abs(box.Length.Value - 16) < 1e-9, formulas(sketch, box))
        doc.redo()
        doc.recompute()
        doc, sketch, box = reopen(doc)
        check(f"{name}: both formulas are there after reopening", [len(f) for f in formulas(sketch, box)] == [1, 1],
              formulas(sketch, box))
        try:
            sketch.setExpression(sketch.ExpressionEngine[0][0], "20 mm")
            doc.recompute()
        except Exception as exc:  # noqa: BLE001 - the formula is gone: a failed check
            check(f"{name}: the formula can be set again", False, repr(exc))
        check(f"{name}: a new value of the constraint reaches the box", abs(box.Length.Value - 21) < 1e-9, box.Length.Value)
        FoamApp.closeDocument(doc.Name)


def numbers():
    # what is done, the formula by number on constraint 2 then, the lengths of the box by number 2, by name, by number 1
    cases = (("delete 0", lambda s: s.delConstraint(0), 20, 11, 11), ("delete 1", lambda s: s.delConstraint(1), 20, None, None),
             ("clear the name", lambda s: s.renameConstraint(1, ""), 20, 11, 11),
             ("rename to h", lambda s: s.renameConstraint(1, "h"), 20, 11, 11),
             ("rename to Z", lambda s: s.renameConstraint(1, "Z"), 20, 11, 11))
    for start in ("Wide", "h"):
        for label, act, *wanted in cases:
            doc, sketch, box = make(("", start, "", ""))
            sketch.setExpression("Constraints[2]", "20 mm")
            parts = [box, doc.addObject("Part::Box", "B"), doc.addObject("Part::Box", "C")]
            other = FoamApp.newDocument("Other")
            far = other.addObject("Part::Box", "Far")
            doc.saveAs(str(FOLDER / "source.foamcad"))
            other.saveAs(str(FOLDER / "other.foamcad"))
            for part, path in zip([*parts, far], ("[2]", ".Wide" if start == "Wide" else "[1]", "[1]", None)):
                part.setExpression("Length", "Sketch.Constraints" + path if path else doc.Name + "#Sketch.Constraints[2]")
            doc.recompute()
            other.recompute()
            act(sketch)
            doc.recompute()
            other.recompute()
            got = [p.Length.Value if "Up-to-date" in p.State else None for p in [*parts, far]]
            check(f"constraint 1 called {start}, {label}: each formula keeps its constraint or says that it is gone",
                  got == [*map(lambda w: w and float(w), wanted), 20.0], (got, formulas(sketch, *parts, far)))
            FoamApp.closeDocument(other.Name)
            FoamApp.closeDocument(doc.Name)


def transform():
    """A scale in place gives a constraint its name and formula back (foamcad/cad/sketch_transform.py)."""
    from foamcad.cad import sketch_transform
    for name in ("Bore", "h"):
        doc, sketch, _box = make((name, "", "", ""))
        old = list(sketch.Constraints)
        sketch.renameConstraint(0, "")
        try:
            sketch_transform._restore(sketch, [(0, 0, old[0])], {"Constraints[0]": "5 mm + 5 mm"}, 1.0)
        except Exception as exc:  # noqa: BLE001 - a failed check
            check(f"{name}: a transform in place", False, repr(exc))
        check(f"{name}: a transform in place keeps name and formula",
              sketch.Constraints[0].Name == name and formulas(sketch) != [[]], formulas(sketch))
        FoamApp.closeDocument(doc.Name)


try:
    names()
    numbers()
    transform()
except Exception:  # noqa: BLE001
    check("ran to its end", False, traceback.format_exc())
failed = sum(line.startswith("[FAIL]") for line in LINES)
print("\n" + "\n".join(LINES))
print(f"RESULT {len(LINES) - failed} of {len(LINES)} passed", flush=True)
os._exit(1 if failed else 0)
