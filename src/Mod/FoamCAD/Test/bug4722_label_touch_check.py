# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4722 (FoamCADCmd): touching an object's Label must not book the label a second time.

ViewProviderFeaturePythonImp::attach (a Python view provider with ``attach``) calls ``Label.touch()``. The touch
reached DocumentObject::onChanged without onBeforeChange, so the Label was re-booked from a stale oldLabel: booked
twice, freed once on delete, and the next object of that name came out "...001". The stale label was also freed,
even when it was now another object's label. ``obj.touch("Label")`` is the same Property::touch() the attach path
runs, so this check reaches the fault headless. The GUI path is Test/bug4722_label_attach_gui_check.py.

On a build without the core fix the touched rows FAIL; that is the defect, shown.
Run:  FoamCADCmd Test/bug4722_label_touch_check.py      Judged by [PASS]/[FAIL] lines.
"""

import os
import shutil
import tempfile

import FoamApp

_failures = []


def check(condition, description):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description), flush=True)
    if not condition:
        _failures.append(description)
    return condition


def make(doc, label, name="L4722"):
    obj = doc.addObject("App::FeaturePython", name)
    obj.Label = label
    return obj


def free(doc, label):
    """True when a new object asking for ``label`` gets it as is (the label is not booked)."""
    probe = doc.addObject("App::FeaturePython", "L4722Probe")
    probe.Label = label
    got = probe.Label
    doc.removeObject(probe.Name)
    return got == label


def main():
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Document")
    duplicates = params.GetBool("DuplicateLabels", False)
    params.SetBool("DuplicateLabels", False)
    folder = tempfile.mkdtemp(prefix="bug4722_")
    try:
        run(folder)
    finally:
        params.SetBool("DuplicateLabels", duplicates)
        shutil.rmtree(folder, ignore_errors=True)
    print("RESULT: %s (%d failed)" % ("PASS" if not _failures else "FAIL", len(_failures)), flush=True)


def run(folder):
    print("[BUG-4722] a touched Label is booked once")
    doc = FoamApp.newDocument("L4722")

    print("[1] a new object, Label touched (as attach does), deleted: its name is free")
    a = doc.addObject("App::FeaturePython", "Thing")
    a.touch("Label")
    check(a.Label == "Thing", "the touch leaves the Label as it was (%r)" % a.Label)
    doc.removeObject(a.Name)
    b = doc.addObject("App::FeaturePython", "Thing")
    check(b.Label == "Thing", "the next 'Thing' gets the plain label (got %r)" % b.Label)
    doc.removeObject(b.Name)

    print("[2] renamed, then touched, then deleted: the name is free")
    a = make(doc, "Key light")
    a.touch("Label")
    a.touch("Label")
    doc.removeObject(a.Name)
    check(free(doc, "Key light"), "'Key light' is free after the delete")

    print("[3] the stale old label is not freed when another object now has it")
    a = make(doc, "Box", name="Box")
    a.Label = "Foo"
    b = make(doc, "Box", name="Bar")
    check(b.Label == "Box", "'Box' went to the second object (%r)" % b.Label)
    a.touch("Label")
    check(not free(doc, "Box"), "'Box' stays booked by the second object after the first one's touch")
    doc.removeObject(a.Name)
    check(free(doc, "Foo"), "'Foo' is free after its object is deleted")
    doc.removeObject(b.Name)
    check(free(doc, "Box"), "'Box' is free after its object is deleted")

    print("[4] a rename after a touch moves the booking")
    a = make(doc, "Before")
    a.touch("Label")
    a.Label = "After"
    check(a.Label == "After", "the rename took (%r)" % a.Label)
    check(free(doc, "Before"), "'Before' is free after the rename")
    check(not free(doc, "After"), "'After' is booked")
    doc.removeObject(a.Name)
    check(free(doc, "After"), "'After' is free after the delete")
    FoamApp.closeDocument(doc.Name)

    print("[5] undo/redo of a rename and a delete, with touches")
    doc = FoamApp.newDocument("L4722Undo")
    doc.UndoMode = 1
    doc.openTransaction("make")
    a = make(doc, "Undo me")
    doc.commitTransaction()
    a.touch("Label")
    doc.openTransaction("rename")
    a.Label = "Undo renamed"
    doc.commitTransaction()
    a.touch("Label")
    doc.undo()
    check(a.Label == "Undo me", "undo of the rename restores 'Undo me' (%r)" % a.Label)
    a.touch("Label")
    check(free(doc, "Undo renamed"), "'Undo renamed' is free after the undo")
    check(not free(doc, "Undo me"), "'Undo me' is booked after the undo")
    check(doc.RedoCount == 1, "the redo step is still there (RedoCount %d)" % doc.RedoCount)
    doc.redo()
    check(a.Label == "Undo renamed", "redo of the rename gives 'Undo renamed' (%r)" % a.Label)
    a.touch("Label")
    check(free(doc, "Undo me"), "'Undo me' is free after the redo")
    name = a.Name
    doc.openTransaction("delete")
    doc.removeObject(name)
    doc.commitTransaction()
    check(free(doc, "Undo renamed"), "'Undo renamed' is free after the delete")
    doc.undo()
    back = doc.getObject(name)
    check(back is not None and back.Label == "Undo renamed", "undo of the delete brings the object back")
    if back is not None:
        back.touch("Label")
    check(not free(doc, "Undo renamed"), "'Undo renamed' is booked again after the undo")
    doc.redo()
    check(doc.getObject(name) is None, "redo of the delete removes the object again")
    check(free(doc, "Undo renamed"), "'Undo renamed' is free after the redo of the delete")
    FoamApp.closeDocument(doc.Name)

    print("[6] a reopened file: Labels touched on load (as attach does), one object deleted")
    doc = FoamApp.newDocument("L4722Save")
    make(doc, "Saved keep", name="Keep")
    make(doc, "Saved drop", name="Drop")
    path = os.path.join(folder, "labels.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    for obj in doc.Objects:
        obj.touch("Label")
    drop = doc.getObjectsByLabel("Saved drop")
    check(len(drop) == 1, "the reopened file has 'Saved drop'")
    if drop:
        doc.removeObject(drop[0].Name)
    check(free(doc, "Saved drop"), "'Saved drop' is free after the delete")
    check(not free(doc, "Saved keep"), "'Saved keep' stays booked")
    FoamApp.closeDocument(doc.Name)


main()
