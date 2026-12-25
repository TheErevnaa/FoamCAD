# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-1-6: a formula that names an object of another file keeps that file's path when the model is written while the file
is missing.

    FoamCADCmd src/Mod/FoamCAD/Test/p38_missing_file_reference_check.py

A model takes ``params#P.Length`` in a box, a spreadsheet cell, a sketch constraint and a variable set. params.foamcad
is renamed away; the model is opened and written by Save, Save As, a copy, a recovery copy, or Save after an edit. Then
params.foamcad comes back with 20 in place of 13: the model must bring it with it and show 20, as the model does that was
not written meanwhile (control). A formula removed while the file is missing must not keep the path (control).

Missing References > Locate (F-1-7, F-1-8): the formulas are connected to the renamed file; a wrong file is refused and
does not stay open.

Everything lies in a temporary folder. Judged by [PASS]/[FAIL] lines.
"""
import os
import re
import shutil
import sys
import tempfile
import threading
import traceback
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402

_failures = []
FORMULA = "params#P.Length"
PLACES = ("box", "cell", "constraint", "variable set")


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)
    return ok


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


def write_params(path, length):
    doc = FoamApp.newDocument("params")
    doc.addObject("Part::Box", "P").Length = length
    doc.recompute()
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)


def build(folder):
    """params.foamcad and top.foamcad in *folder*; nothing stays open."""
    write_params(folder / "params.foamcad", 13)
    FoamApp.openDocument(str(folder / "params.foamcad"))
    doc = FoamApp.newDocument("top")
    doc.saveAs(str(folder / "top.foamcad"))
    doc.addObject("Part::Box", "Own").setExpression("Length", FORMULA)
    doc.addObject("Spreadsheet::Sheet", "Sheet").set("A1", "=" + FORMULA)
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(5, 0, 0)))
    sketch.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, 5.0))
    sketch.setExpression("Constraints[0]", FORMULA)
    values = doc.addObject("App::VarSet", "Vars")
    values.addProperty("App::PropertyLength", "Wide")
    values.setExpression("Wide", FORMULA)
    doc.addObject("Part::Box", "Other")
    doc.recompute()
    doc.save()
    close_all()
    return folder / "top.foamcad"


def values(doc):
    reads = (lambda: doc.Own.Length, lambda: doc.Sheet.get("A1"), lambda: doc.Sketch.getDatum(0),
             lambda: doc.Vars.Wide)
    found = {}
    for place, read in zip(PLACES, reads):
        try:
            value = read()
            found[place] = round(float(getattr(value, "Value", value)), 3)
        except Exception as exc:  # noqa: BLE001 - what it says instead of a number
            found[place] = type(exc).__name__
    return found


def returned(path):
    """params.foamcad is back: (the files open with the model, its values after a recompute)."""
    doc = FoamApp.openDocument(str(path))
    brought = sorted(name for name in FoamApp.listDocuments() if name != doc.Name)
    for obj in doc.Objects:
        obj.touch()
    doc.recompute()
    found = values(doc)
    close_all()
    return brought, found


def save(doc, folder):
    doc.save()


def save_as(doc, folder):
    doc.saveAs(str(folder / "other.foamcad"))
    return folder / "other.foamcad"


def save_copy(doc, folder):
    doc.saveCopy(str(folder / "copy.foamcad"))
    return folder / "copy.foamcad"


def recovery(doc, folder):
    from foamcad.release.recovery_store import RecoveryStore

    store = RecoveryStore(folder / "Recovery")
    record = store.checkpoint(doc, reason="autosave")
    return Path(store.restore(record, str(folder / "back.foamcad")))


def edit_and_save(doc, folder):
    doc.Own.setExpression("Width", "4 mm")
    doc.Other.setExpression("Width", "3 mm + 1 mm")
    doc.recompute()
    doc.save()


def case(root, label, write):
    folder = Path(tempfile.mkdtemp(dir=root))
    top = build(folder)
    params, away = folder / "params.foamcad", folder / "params.away"
    params.rename(away)
    doc = FoamApp.openDocument(str(top))
    path = write(doc, folder) or top
    close_all()
    write_params(params, 20)
    brought, found = returned(path)
    check(brought == ["params"], "%s: the model brings params.foamcad with it (opened with it: %s)" % (label, brought))
    check(set(found.values()) == {20.0}, "%s: every value follows it (%s)" % (label, found))


def removed(root):
    """The formulas are cleared while the file is missing: the path must not live on."""
    folder = Path(tempfile.mkdtemp(dir=root))
    top = build(folder)
    params, away = folder / "params.foamcad", folder / "params.away"
    params.rename(away)
    doc = FoamApp.openDocument(str(top))
    for obj, path in ((doc.Own, "Length"), (doc.Sketch, "Constraints[0]"), (doc.Vars, "Wide")):
        obj.setExpression(path, None)
    doc.Sheet.clear("A1")
    doc.recompute()
    doc.save()
    close_all()
    away.rename(params)
    brought, _found = returned(top)
    check(brought == [], "control: formulas removed while the file is missing leave no reference (%s)" % brought)


def damage(path):
    """The model as FoamCAD 1.1.6 saved it while the file was missing: the formulas without the file's path."""
    plain = path.with_suffix(".FCStd")  # a .foamcad is no plain archive
    doc = FoamApp.openDocument(str(path))
    doc.saveAs(str(plain))
    close_all()
    path = plain
    with zipfile.ZipFile(path) as archive:
        entries = [(info, archive.read(info)) for info in archive.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for info, data in entries:
            if info.filename == "Document.xml":
                data, count = re.subn(rb'<XLinks count="[1-9].*?</XLinks>', b'<XLinks count="0">\n</XLinks>', data, flags=re.S)
                check(count == 4, "fixture: the path is taken out of %d places" % count)
            archive.writestr(info, data)
    return path


def located(root, state):
    """F-1-7 / F-1-8: Locate connects the formulas to the renamed file; a wrong file is refused and closed again."""
    from p38_own_files_kept_check import runner

    folder = Path(tempfile.mkdtemp(dir=root))
    top = build(folder)
    params, found = folder / "params.foamcad", folder / "numbers.foamcad"
    params.unlink()
    write_params(found, 20)
    wrong = FoamApp.newDocument("wrong")
    wrong.addObject("Part::Cylinder", "Other")
    wrong.saveAs(str(folder / "wrong.foamcad"))
    close_all()
    if state == "damaged":
        top = damage(top)
    doc = FoamApp.openDocument(str(top))
    if state == "saved":
        doc.save()
    run = runner(doc)
    refused = run("DOC.REFERENCES.LOCATE", object="Own", path=str(folder / "wrong.foamcad"))
    check(not refused.succeeded and list(FoamApp.listDocuments()) == [doc.Name],
          "a file without the object is refused and does not stay open (%s, %s)" % (refused.message, sorted(FoamApp.listDocuments())))
    for name in ("Own", "Sheet", "Sketch", "Vars"):
        done = run("DOC.REFERENCES.LOCATE", object=name, path=str(found))
        check(done.succeeded, "Locate repairs %s (%s)" % (name, done.message))
    check(set(values(doc).values()) == {20.0}, "every value follows the chosen file (%s)" % values(doc))
    rows = run("DOC.REFERENCES.QUERY").artifacts[0].payload["references"]
    check(not rows, "nothing is listed as missing any more (%s)" % rows)
    doc.save()
    close_all()
    brought, now = returned(top)
    check(len(brought) == 1 and set(now.values()) == {20.0}, "and after Save and opening again (%s, %s)" % (brought, now))
    rows = [r for r in __import__("foamcad.cad.pack_and_go", fromlist=["x"]).reference_rows(str(top)) if r["reason"] != "ok"]
    check(not rows, "the saved file names no missing file (%s)" % rows)


def main():
    watchdog = threading.Timer(300, lambda: (print("[FAIL] WATCHDOG", flush=True), os._exit(9)))
    watchdog.daemon = True
    watchdog.start()
    root = Path(tempfile.mkdtemp(prefix="missing file "))
    cases = (("control, not written", lambda doc, folder: None), ("Save", save), ("Save As", save_as),
             ("copy", save_copy), ("recovery copy", recovery), ("another formula edited, Save", edit_and_save))
    for label, write in cases:
        print("\n" + label)
        try:
            case(root, label, write)
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % label)
            close_all()
    print("\nformulas removed")
    removed(root)
    for state in ("untouched", "saved", "damaged"):
        label = "Locate, model %s" % state
        print("\n" + label)
        try:
            located(root, state)
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % label)
            close_all()
    watchdog.cancel()
    shutil.rmtree(root, ignore_errors=True)
    print("\nRESULT: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    sys.exit(main())
