# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-26-5: a formula or link into a file that is not open never takes the value of another open file of that name.

    FoamCADCmd src/Mod/FoamCAD/Test/p38_same_name_file_check.py

a/part.foamcad holds a box of 13 mm, b/part.foamcad one of 17 mm. A model links to a/part in a box formula by the name of
the document, in a cell by its label, as a link, a shape binder and an assembly component. Judged in every order: b opened
before the model or after it while a is missing; a closed while the model is open; Save and Save As meanwhile; b closed
and opened again. Nothing may read 17, and what is not found keeps its last value. When a opens again, in the same session
or later, everything reads a again (14 by then). Then a model that uses both files, each missing once; recompute, undo, save
and exit after files were closed.

Everything lies in a temporary folder. Judged by [PASS]/[FAIL] lines.
"""
import os
import shutil
import sys
import tempfile
import threading
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402

_failures = []
SIZES = {"a": 13, "b": 17}


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)
    return ok


def close_all():
    for name in list(FoamApp.listDocuments()):
        if name in FoamApp.listDocuments():
            FoamApp.closeDocument(name)


def write_part(path, length):
    path.parent.mkdir(exist_ok=True)
    doc = FoamApp.newDocument("part")
    doc.addObject("Part::Box", "P").Length = length
    doc.recompute()
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)


def opened(path):
    doc = FoamApp.openDocument(str(path))
    print("  [INFO] opened %s/%s as %s" % (Path(path).parent.name, Path(path).name, doc.Name))
    return doc


def number(read):
    try:
        value = read()
        return round(float(getattr(value, "Value", value)), 3)
    except Exception as exc:  # noqa: BLE001 - what it says instead of a number
        return type(exc).__name__


def folder_of(obj):
    return Path(obj.Document.FileName).parent.name if obj is not None else None


def reads(doc):
    """After a recompute of everything: the size each kind of reference shows, and the folder of the file of each link."""
    for obj in doc.Objects:
        obj.touch()
    doc.recompute()
    support = doc.Binder.Support
    links = {"link": folder_of(doc.Link.LinkedObject), "component": folder_of(doc.Part.LinkedObject),
             "binder": folder_of(support[0][0]) if support else None}
    sizes = {"formula": number(lambda: doc.Own.Length), "cell": number(lambda: doc.Sheet.get("A1")),
             "binder": number(lambda: doc.Binder.Shape.BoundBox.XLength)}
    print("  [INFO] %s %s | %s | %s" % (sizes, links, "; ".join(row[1] for row in doc.Own.ExpressionEngine),
                                        doc.Sheet.getContents("A1")))
    return sizes, links


def foreign(found):
    sizes, links = found
    return 17.0 in sizes.values() or "b" in links.values()


def follows(found, size):
    sizes, links = found
    return set(sizes.values()) == {float(size)} and set(links.values()) == {"a"}


def build(root):
    folder = Path(tempfile.mkdtemp(dir=root))
    for name, size in SIZES.items():
        write_part(folder / name / "part.foamcad", size)
    part = FoamApp.openDocument(str(folder / "a" / "part.foamcad"))
    doc = FoamApp.newDocument("top")
    doc.saveAs(str(folder / "top.foamcad"))
    doc.addObject("Part::Box", "Own").setExpression("Length", "%s#P.Length" % part.Name)
    doc.addObject("Spreadsheet::Sheet", "Sheet").set("A1", "=<<%s>>#P.Length" % part.Label)
    doc.addObject("App::Link", "Link").LinkedObject = part.P
    doc.addObject("PartDesign::SubShapeBinder", "Binder").Support = [(part.P, ("",))]
    doc.addObject("Assembly::AssemblyObject", "Asm").addObject(doc.addObject("App::Link", "Part"))
    doc.Part.LinkedObject = part.P
    check(follows(reads(doc), 13), "fixture: everything reads a")
    doc.save()
    close_all()
    return folder


def one_order(root, b_when, write):
    """a missing when the model opens; b opened *b_when* (before, after); the model written by *write* or not."""
    folder = build(root)
    a, b, top = (folder / name for name in ("a/part.foamcad", "b/part.foamcad", "top.foamcad"))
    a.rename(a.with_suffix(".away"))
    other = opened(b) if b_when == "before" else None
    doc = opened(top)
    other = other or opened(b)
    found = reads(doc)
    check(not foreign(found), "nothing reads b (%s, %s)" % found)
    check(found[0]["formula"] == 13.0, "the box keeps its last size (%s)" % found[0]["formula"])
    FoamApp.closeDocument(other.Name)
    other = opened(b)
    check(not foreign(reads(doc)), "nor after b was closed and opened again")
    if write == "Save":
        doc.save()
    elif write == "Save As":
        top = folder / "other.foamcad"
        doc.saveAs(str(top))
    check(not foreign(reads(doc)), "nor after %s" % (write or "another recompute"))
    write_part(a, 14)
    opened(a)
    found = reads(doc)
    check(follows(found, 14), "a opened again in this session: everything reads it (%s, %s)" % found)
    if write:
        a.rename(a.with_suffix(".away2"))
        close_all()
        doc = opened(top)
        opened(b)
        check(not foreign(reads(doc)), "the written model, opened before b: nothing reads b")
        close_all()
        opened(b)
        doc = opened(top)
        check(not foreign(reads(doc)), "the written model, opened after b: nothing reads b")
        close_all()
        a.with_suffix(".away2").rename(a)
        opened(b)
        doc = opened(top)
        found = reads(doc)
        check(follows(found, 14), "with a back, everything reads it (%s, %s)" % found)
    close_all()


def closed_meanwhile(root, save):
    """a is closed while the model that links to it stays open, then b is opened."""
    folder = build(root)
    doc = opened(folder / "top.foamcad")
    part = next(d for d in FoamApp.listDocuments().values() if d.Name != doc.Name)
    for size in (15, 13):
        part.P.Length = size
        part.recompute()
        doc.recompute()
    now = [number(lambda: doc.Own.Length), number(lambda: doc.Sheet.get("A1"))]
    check(now == [13.0, 13.0], "control: a change of a reaches the formulas before anything was closed (%s)" % now)
    for _ in range(2):
        FoamApp.closeDocument(part.Name)
        other = opened(folder / "b" / "part.foamcad")
        check(not foreign(reads(doc)), "a closed, b opened: nothing reads b")
        if save:
            doc.Own.setExpression("Width", "4 mm")  # another formula of the same property
            doc.save()
        part = opened(folder / "a" / "part.foamcad")
        found = reads(doc)
        check(follows(found, 13), "a opened again: everything reads it (%s, %s)" % found)
        part.P.Length = 15
        part.recompute()
        doc.recompute()
        now = [number(lambda: doc.Own.Length), number(lambda: doc.Sheet.get("A1"))]
        check(now == [15.0, 15.0], "a change of a reaches the formulas with the model's own recompute (%s)" % now)
        found = reads(doc)
        check(follows(found, 15), "and follows a change of it (%s, %s)" % found)
        part.P.Length = 13
        part.recompute()
        FoamApp.closeDocument(other.Name)
    if save:
        FoamApp.closeDocument(part.Name)
        reads(doc)
        doc.save()
        close_all()
        opened(folder / "b" / "part.foamcad")
        doc = opened(folder / "top.foamcad")
        found = reads(doc)
        check(follows(found, 13), "saved while a was closed, the model brings a with it (%s, %s)" % found)
    close_all()


def both(root, lost):
    """Two files of one name, both in formulas of one object: the cell of the first by its label. *lost* is missing."""
    folder = Path(tempfile.mkdtemp(dir=root))
    paths = [folder / name / "part.foamcad" for name in SIZES]
    for path, size in zip(paths, SIZES.values()):
        write_part(path, size)
    doc = FoamApp.newDocument("top")
    doc.saveAs(str(folder / "top.foamcad"))
    own, sheet = doc.addObject("Part::Box", "Own"), doc.addObject("Spreadsheet::Sheet", "Sheet")
    first = opened(paths[0])
    own.setExpression("Length", "%s#P.Length" % first.Name)
    sheet.set("A1", "=<<%s>>#P.Length" % first.Label)
    doc.recompute()
    second = opened(paths[1])
    own.setExpression("Width", "%s#P.Length" % second.Name)
    sheet.set("A2", "=%s#P.Length" % second.Name)

    def sizes():
        for obj in doc.Objects:
            obj.touch()
        doc.recompute()
        found = [number(lambda: doc.Own.Length), number(lambda: doc.Own.Width)], [
            number(lambda: doc.Sheet.get("A1")), number(lambda: doc.Sheet.get("A2"))]
        print("  [INFO] %s | %s | %s %s" % (found, "; ".join(row[1] for row in doc.Own.ExpressionEngine),
                                            doc.Sheet.getContents("A1"), doc.Sheet.getContents("A2")))
        return found

    good = [13.0, 17.0]
    check(sizes() == (good, good), "fixture: the formulas read the two files")
    doc.save()
    close_all()
    away = paths[lost].with_suffix(".away")
    paths[lost].rename(away)
    for _ in range(2):
        doc = opened(folder / "top.foamcad")
        box, cells = sizes()
        check(box == good and cells[1 - lost] == good[1 - lost] and cells[lost] != good[1 - lost],
              "the formulas of the missing file do not read the other one (%s, %s)" % (box, cells))
        doc.save()
        close_all()
    away.rename(paths[lost])
    doc = opened(folder / "top.foamcad")
    found = sizes()
    check(found == (good, good), "the model brings both files with it and each formula reads its own (%s, %s)" % found)
    close_all()


def recompute_after_closing(root):
    """FoamCAD up to 1.1.6 read freed memory here ("Access violation"): b had taken a's place in the formulas."""
    folder = build(root)
    doc = opened(folder / "top.foamcad")
    names = {"a": next(d.Name for d in FoamApp.listDocuments().values() if d.Name != doc.Name)}
    said = []
    for act, which in (("close", "a"), ("open", "b"), ("open", "a"), ("close", "b"), ("close", "a"), ("open", "b"),
                       ("close", "b"), ("open", "a")):
        if act == "close":
            FoamApp.closeDocument(names.pop(which))
        else:
            names[which] = opened(folder / which / "part.foamcad").Name
        try:
            found = reads(doc)
        except Exception as exc:  # noqa: BLE001 - the row
            said.append("%s %s: %s" % (act, which, exc))
    check(not said, "no recompute fails while the files are closed and opened in turn (%s)" % said)
    check(not said and follows(found, 13), "and everything reads a at the end")
    close_all()


def undone(root):
    """Undo and redo in the model after a was closed and b opened: the formulas in the undo steps name a too."""
    folder = build(root)
    doc = opened(folder / "top.foamcad")
    doc.UndoMode = 1
    part = next(d for d in FoamApp.listDocuments().values() if d.Name != doc.Name)
    doc.openTransaction("Values")
    doc.Own.setExpression("Length", None)
    doc.Own.Length = 5
    doc.Sheet.set("A1", "5 mm")
    doc.commitTransaction()
    FoamApp.closeDocument(part.Name)
    opened(folder / "b" / "part.foamcad")
    doc.undo()
    check(doc.Own.ExpressionEngine and not foreign(reads(doc)), "undo after a was closed: nothing reads b")
    doc.redo()
    doc.undo()
    opened(folder / "a" / "part.foamcad")
    found = reads(doc)
    check(follows(found, 13), "a opened again: the formulas undo brought back read it (%s, %s)" % found)
    close_all()


def not_saved_between(root):
    """a closed and opened again three times without a save: the next save writes each link once."""
    from foamcad.cad.pack_and_go import reference_rows

    folder = build(root)
    top = folder / "top.foamcad"
    before = sorted((r["owner"], r["property"], r["name"]) for r in reference_rows(str(top)))
    doc = opened(top)
    for _ in range(3):
        FoamApp.closeDocument(next(d.Name for d in FoamApp.listDocuments().values() if d.Name != doc.Name))
        opened(folder / "a" / "part.foamcad")
    found = reads(doc)
    check(follows(found, 13), "opened again without a save between: everything reads a (%s, %s)" % found)
    for state in ("open", "closed"):
        if state == "closed":
            FoamApp.closeDocument(next(d.Name for d in FoamApp.listDocuments().values() if d.Name != doc.Name))
        doc.save()
        rows = sorted((r["owner"], r["property"], r["name"]) for r in reference_rows(str(top)))
        check(rows == before, "saved while a is %s, the file holds each link once (%d of %d)" % (state, len(rows), len(before)))
    close_all()


def saved_there(root):
    """An open document is saved under the path of the missing file: it is that file now."""
    folder = build(root)
    a = folder / "a" / "part.foamcad"
    a.rename(a.with_suffix(".away"))
    doc = opened(folder / "top.foamcad")
    write_part(folder / "c" / "part.foamcad", 14)
    other = opened(folder / "c" / "part.foamcad")
    check(not foreign(reads(doc)) and number(lambda: doc.Own.Length) == 13.0, "control: c is not read")
    other.saveAs(str(a))
    found = reads(doc)
    check(follows(found, 14), "saved as a, everything reads it (%s, %s)" % found)
    close_all()


def closed_in_turn(root):
    """The model closed before the file it links to, and after it."""
    for first in ("model", "part"):
        folder = build(root)
        doc = opened(folder / "top.foamcad")
        part = next(d for d in FoamApp.listDocuments().values() if d.Name != doc.Name)
        for name in (doc.Name, part.Name) if first == "model" else (part.Name, doc.Name):
            FoamApp.closeDocument(name)
        check(not FoamApp.listDocuments(), "the %s closed first, both are closed" % first)


def left_open(root):
    """For the exit of FoamCAD, which closes by name: a model before the part it links to and one after it."""
    folder = build(root)
    doc = opened(folder / "top.foamcad")
    doc.saveAs(str(folder / "early.foamcad"))
    close_all()
    opened(folder / "early.foamcad")
    opened(folder / "top.foamcad")
    check(len(FoamApp.listDocuments()) == 3, "FoamCAD ends with %s open (its exit code is part of the result)"
          % sorted(FoamApp.listDocuments()))


def main():
    watchdog = threading.Timer(400, lambda: (print("[FAIL] WATCHDOG", flush=True), os._exit(9)))
    watchdog.daemon = True
    watchdog.start()
    root = Path(tempfile.mkdtemp(prefix="same name "))
    steps = [("a missing, b opened %s the model, %s" % (when, write or "not written"), one_order, (when, write))
             for when in ("before", "after") for write in (None, "Save", "Save As")]
    steps += [("a closed while the model is open%s" % (", saved" if save else ""), closed_meanwhile, (save,))
              for save in (False, True)]
    steps += [("both files used, %s missing" % name, both, (lost,)) for lost, name in enumerate(SIZES)]
    steps += [("recompute after closing", recompute_after_closing, ()), ("undo", undone, ()),
              ("not saved between", not_saved_between, ()), ("saved in the place of the missing file", saved_there, ()),
              ("closed in turn", closed_in_turn, ()), ("left open", left_open, ())]
    for label, step, how in steps:
        print("\n" + label)
        try:
            step(root, *how)
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc(file=sys.stdout)
            check(False, "%s raised" % label)
            close_all()
    watchdog.cancel()
    shutil.rmtree(root, ignore_errors=True)
    print("\nRESULT: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    sys.exit(main())
