# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-20-3 / F-20-4 (FoamCADCmd): FoamApp.setSavedValue. A file gets the user's value of a property that shows a
temporary one, with what the user changed since, in every way of writing; without an entry it is byte for byte the same."""
import os
import re
import shutil
import sys
import tempfile
import threading
import traceback
import zipfile
from uuid import uuid4

threading.Timer(170, lambda: os._exit(9)).start()
import FoamApp

LINES = []
WORK = tempfile.mkdtemp(prefix="p38-saved-")
GREY, RED, BLUE = (0.5, 0.5, 0.5), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)


def check(label, ok, detail=""):
    LINES.append(("[PASS] " if ok else "[FAIL] ") + label + (" -- " + ascii(detail) if detail != "" else ""))


def look(*colours, **terms):
    return [FoamApp.Material(DiffuseColor=c, **terms) for c in colours]


def colours(value):
    return [tuple(round(c, 2) for c in tuple(m.DiffuseColor)[:3]) for m in value]


def body(name="Saved38"):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    o = doc.addObject("App::FeaturePython", "O")
    o.addProperty("App::PropertyMaterialList", "Look")
    o.addProperty("App::PropertyInteger", "Ghost")
    o.Look = look(GREY, GREY, GREY)
    doc.recompute()
    return doc, o


def written(doc, copy=False):
    """(Look, Ghost) in a file written now."""
    path = os.path.join(WORK, uuid4().hex + ".foamcad")
    doc.saveCopy(path) if copy else doc.saveAs(path)
    path = shutil.copy(path, path + "2.foamcad")  # the document itself has the first one open
    other = FoamApp.openDocument(path, True)
    got = colours(other.O.Look), other.O.Ghost
    FoamApp.closeDocument(other.Name)
    return got


def parts(path):
    """{part: its bytes}; the time of writing is left out."""
    with zipfile.ZipFile(path) as z:
        return {n: re.sub(rb"\d{4}-\d\d-\d\dT[\d:]+", b"", z.read(n)) for n in z.namelist()}


def main():
    doc, o = body()
    path = os.path.join(WORK, "same.foamcad")

    def bytes_now():
        doc.recompute()  # else a changed object is written as touched
        doc.saveCopy(path)
        return parts(path)

    before = bytes_now()
    check("control: two copies of an unchanged document are the same", before == bytes_now())
    own = list(o.Look)
    o.Look, o.Ghost = look(RED, RED, GREY), 80
    painted = bytes_now()
    check("control: without an entry the shown colours are written", painted != before and colours(o.Look)[0] == RED)
    FoamApp.setSavedValue(o, "Look", own)
    FoamApp.setSavedValue(o, "Ghost", 0)
    now = bytes_now()
    check("a display is on: the copy is byte for byte the one from before", now == before,
          [line for n in now for line in now[n].splitlines() if line not in before[n].splitlines()][:4])
    check("the property still shows the display", (colours(o.Look), o.Ghost) == ([RED, RED, GREY], 80))
    for copy in (False, True):
        check("save%s: the user's values" % (" a copy" if copy else " as"), written(doc, copy) == ([GREY] * 3, 0))

    o.Look = look(RED, BLUE, GREY)
    check("one face coloured by the user: the file has it, the others their own",
          written(doc, True)[0] == [GREY, BLUE, GREY], written(doc, True)[0])
    o.Look = look(RED, RED, GREY, Shininess=0.9)
    check("a shininess set by the user does not bring the display's colours", written(doc, True)[0] == [GREY] * 3)
    o.Look = look(GREY, RED, GREY)
    check("the display's colour carried to another face is not the user's", written(doc, True)[0] == [GREY] * 3)
    o.Look = look(GREY, GREY, RED, GREY)
    check("other faces: none of the display's colours", set(written(doc, True)[0]) == {GREY})
    o.Look = look(BLUE)
    check("one new look for the whole body is the user's", written(doc, True)[0] == [BLUE])
    o.Ghost = 30
    check("a new value set by the user is written", written(doc, True)[1] == 30)
    o.Look, o.Ghost = look(RED, RED, GREY), 80
    check("back to the display's (undo): the user's from before", written(doc, True) == ([GREY] * 3, 0))
    check("mergedValue is the same rule",
          colours(FoamApp.mergedValue(o, "Look", look(RED, BLUE, GREY), own, look(RED, RED, GREY))) == [GREY, BLUE, GREY])

    other = FoamApp.newDocument("Copy38")
    twin = other.copyObject(o)
    check("a copied object is a whole object with a look", len(twin.Look) == 3, colours(twin.Look))
    FoamApp.closeDocument(other.Name)

    folder = os.path.join(WORK, "folder.foamcad")
    os.mkdir(folder)
    try:
        doc.saveCopy(folder)
        failed = False
    except Exception:
        failed = True
    check("a save that fails leaves the display on", failed and colours(o.Look)[0] == RED)
    check("and the next one has the user's values", written(doc, True) == ([GREY] * 3, 0))

    FoamApp.clearSavedValue(o, "Look")
    FoamApp.clearSavedValue(o, "Ghost")
    check("the entry is gone: the file has what the property holds", written(doc, True) == ([RED, RED, GREY], 80))
    painted = bytes_now()  # save as gave the document another name since the first one
    FoamApp.setSavedValue(o, "Look", own)
    different = bytes_now() != painted
    FoamApp.clearSavedValue(o, "Look")
    check("and the bytes are those without an entry", different and bytes_now() == painted)

    FoamApp.setSavedValue(o, "Look", own)
    doc.openTransaction("delete")
    doc.removeObject("O")
    doc.commitTransaction()
    doc.undo()
    check("deleted and brought back by undo: still the user's look", written(doc, True)[0] == [GREY] * 3)
    FoamApp.setSavedValue(doc.O, "Look", own)
    FoamApp.closeDocument(doc.Name)
    for k in range(20):  # containers at used addresses again
        again, p = body("Again%d" % k)
        p.Look = look(RED, RED, GREY)
        if written(again, True)[0] != [RED, RED, GREY]:
            check("a new document takes over no entry of a closed one", False, k)
            break
        FoamApp.closeDocument(again.Name)
    else:
        check("a new document takes over no entry of a closed one", True)


try:
    main()
except Exception:
    check("runs to its end", False, traceback.format_exc()[-700:])
bad = sum(line.startswith("[FAIL]") for line in LINES)
sys.__stdout__.write("\n=====OUT\n%s\nP38 SAVED VALUES: %d pass, %d fail\n=====END\n"
                     % ("\n".join(LINES), len(LINES) - bad, bad))
sys.__stdout__.flush()
os._exit(1 if bad else 0)
