# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5071 native check (FoamCADCmd): what a sliced save-copy writes may be deleted while the copy is open.

A shape whose object is deleted outside a transaction (undo off) is destroyed at once. The copy still called it when it
gave up: access violations at the next step, at the abort and at the close, so the document could not be closed and no
copy of any document could be made any more. The same for a removed property, an undone creation, a document closed
during its copy, and a copy that fails: it ends, and a second document can be copied afterwards.
Run:  FoamCADCmd Test/save_copy_deleted_object_native_check.py
"""
import ctypes
import os
import tempfile

from _bugfix_env import check, finish  # noqa: I001  (puts the module root on sys.path)

import FoamApp  # noqa: E402
import Part  # noqa: E402

SHAPES = 400
FOLDER = tempfile.mkdtemp(prefix="savecopydel_")


def outcome(call):
    """What a call gives back, or its error in words (an access violation comes as an exception)."""
    try:
        return call()
    except BaseException as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, str(exc)[:80])


def overwrite_freed():
    """Memory just given back gets other contents, as in a running program. Gives back a function that frees it."""
    heap = ctypes.CDLL("ucrtbase")
    heap.malloc.restype = ctypes.c_void_p
    heap.malloc.argtypes = [ctypes.c_size_t]
    heap.free.argtypes = [ctypes.c_void_p]
    held = []
    for size in range(128, 8192, 64):
        for _ in range(2 * SHAPES):
            held.append(heap.malloc(size))
            ctypes.memset(held[-1], 0xFF, size)
    return lambda: [heap.free(address) for address in held] and None


def filled(name, undo):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = undo
    doc.openTransaction("fill")
    for i in range(SHAPES):
        obj = doc.addObject("Part::Feature", "S%d" % i)
        obj.addProperty("Part::PropertyPartShape", "Extra")
        obj.Shape = obj.Extra = Part.makeBox(1, 1, 1, FoamApp.Vector(2.0 * i, 0, 0))
    doc.commitTransaction()
    return doc


def into_shapes(doc, name):
    """The copy is begun and stepped until some of the shapes are written, not all."""
    doc.beginSaveCopy(os.path.join(FOLDER, name + ".FCStd"), True)
    for _ in range(4000):
        if doc.stepSaveCopy(1.0) != "running":
            return False
        for file in os.listdir(FOLDER):
            with open(os.path.join(FOLDER, file), "rb") as stream:  # the names of the files in it are plain text
                if stream.read().count(b".Extra.b") >= 5:
                    return True
    return False


def second_copy(label):
    """A copy of another document, whatever happened to the first."""
    doc = FoamApp.newDocument("After")
    doc.addObject("Part::Feature", "Box").Shape = Part.makeBox(1, 2, 3)
    path = os.path.join(FOLDER, label + "_After.FCStd")

    def copy():
        doc.beginSaveCopy(path, True)
        state = "running"
        while state == "running":
            state = doc.stepSaveCopy(20.0)
        return state

    got = outcome(copy)
    check(got == "done" and os.path.isfile(path), f"{label}: another document can be copied afterwards ({got!r})")
    FoamApp.closeDocument(doc.Name)


def case(name, change, leave, expected, undo=0):
    doc = filled(name, undo)
    check(into_shapes(doc, name), f"{name}: fixture: the copy is among the shapes")
    changed = outcome(lambda: change(doc))
    free_junk = overwrite_freed()
    got = outcome(lambda: leave(doc))
    check(changed is None and expected(got), f"{name}: the copy ends as it should ({changed!r}, {got!r})")
    if name in FoamApp.listDocuments():
        check(outcome(doc.isSavingCopy) is False, f"{name}: no copy is open any more")
        closed = outcome(lambda: FoamApp.closeDocument(name))
        check(closed is None and name not in FoamApp.listDocuments(), f"{name}: the document closes ({closed!r})")
    second_copy(name)
    free_junk()


def remove_objects(doc):
    for i in range(SHAPES):
        doc.removeObject("S%d" % i)


def remove_properties(doc):
    for i in range(SHAPES):
        doc.getObject("S%d" % i).removeProperty("Extra")


def undo_creation(doc):
    doc.undo()
    doc.openTransaction("next")  # what was undone is destroyed now
    doc.addObject("App::FeaturePython", "Next")
    doc.commitTransaction()


def block_target(doc):
    os.mkdir(os.path.join(FOLDER, doc.Name + ".FCStd"))  # the finished copy cannot be put in its place


def run_on(doc):
    state = "running"
    while state == "running":
        state = doc.stepSaveCopy(20.0)
    return state


def main():
    aborted = lambda got: got == "aborted"  # noqa: E731
    nothing = lambda got: got is None  # noqa: E731
    step = lambda doc: doc.stepSaveCopy(1.0)  # noqa: E731
    case("ObjectsStep", remove_objects, step, aborted)
    case("ObjectsAbort", remove_objects, lambda doc: doc.abortSaveCopy("check"), nothing)
    case("ObjectsClose", remove_objects, lambda doc: FoamApp.closeDocument(doc.Name), nothing)
    case("PropertiesStep", remove_properties, step, aborted)
    case("PropertiesAbort", remove_properties, lambda doc: doc.abortSaveCopy("check"), nothing)
    case("UndoStep", undo_creation, step, aborted, undo=1)
    case("UndoClose", undo_creation, lambda doc: FoamApp.closeDocument(doc.Name), nothing, undo=1)
    case("Close", lambda doc: None, lambda doc: FoamApp.closeDocument(doc.Name), nothing)
    case("Fails", block_target, run_on, lambda got: "Error" in str(got) or "Exception" in str(got))
    finish("BUG5071")


main()
