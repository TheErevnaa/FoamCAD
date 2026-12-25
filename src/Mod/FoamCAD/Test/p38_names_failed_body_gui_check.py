# SPDX-License-Identifier: LGPL-2.1-or-later
"""Names on a body that a size typed upstream breaks are out of date (stale), never on other faces as current; when the
body is whole again, by Undo or by a size that fits, they are right and current without work (F-11-27).

Run: Distribution/gui_evidence.py --script Test/p38_names_failed_body_gui_check.py
"""
import os
import sys
import threading
import time
import traceback

import FoamApp as App
from PySide6 import QtWidgets

sys.path.insert(0, os.path.join(App.getHomePath(), "Mod", "FoamCAD", "Test"))
from job_wait import resolve, wait_idle  # noqa: E402

from Gui.commands import invoke, session  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

NEAR = 1e-3


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, "" if ok else ": %s" % (detail,)), flush=True)
    return ok


def end_itself():
    time.sleep(500)
    print("[FAIL] ended by itself", flush=True)
    os._exit(9)


def settle(seconds=0.6):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)
    wait_idle()


def do(command, **params):
    result = resolve(invoke(command, **params))
    settle(0.3)
    if not result.succeeded and not getattr(result, "needs_review", False):
        raise RuntimeError("%s: %s" % (command, result.message))
    return result


def accept_all(doc):
    for region in list(session(doc)._regions.regions.values()):
        if region.review_state.value == "pending_review":
            do("SEM.REVIEW.RESOLVE", region=str(region.sem_id), decision="accept")


def rows(doc):
    """{name: (status, review, [(body, face), ...])} at the head."""
    facade = session(doc)
    return {r.export_name: (m.status.value, r.review_state.value, [(doc.getObject(x.object_name), x.subelement) for x in m.members])
            for r in facade._regions.regions.values() for m in [facade._regions.membership(r.sem_id, facade.head)]}


def side(obj, face):
    """Which end of the model the face is: the inlet lies at x = 0, the outlet at the far end; "" for any other."""
    face = obj.Shape.getElement(face)
    box = face.BoundBox
    if abs(face.normalAt(0, 0).x) < 0.9:
        return ""
    return "inlet" if abs(box.Center.x) < NEAR else "outlet"


def wrong(doc, status="current"):
    """What is not as it must be: every name on its own faces, and `status`."""
    found = []
    for name, (state, review, members) in rows(doc).items():
        if state != status or review in ("pending_review", "invalidated"):
            found.append((name, state, review))
        if status == "current" and name != "air":
            sides = [side(obj, face) for obj, face in members]
            result = members[0][0] if members else None
            if (sides != [name] if name != "wall" else any(sides) or len(sides) != len(result.Shape.Faces) - 2):
                found.append((name, sides, [face for _obj, face in members]))
    return found


def box():
    doc = App.newDocument("Failed")
    air = doc.addObject("Part::Box", "Air")
    air.Length, air.Width, air.Height = 200, 100, 100
    doc.recompute()
    return doc, "Air"


def holed():
    doc, _name = box()
    pin = doc.addObject("Part::Cylinder", "Pin")
    pin.Radius, pin.Height, pin.Placement.Base = 10, 200, App.Vector(100, 50, -50)
    doc.recompute()
    do("CAD.BOOLEAN.CUT", base="Air", tool="Pin")
    return doc, next(o.Name for o in reversed(doc.Objects) if hasattr(o, "Shape") and o.Shape.Solids and o.Name not in ("Air", "Pin"))


def number(doc, name, wanted):
    return next(i for i, f in enumerate(doc.getObject(name).Shape.Faces, 1) if wanted(f))


def far(face):
    return abs(face.normalAt(0, 0).x) > 0.9 and face.CenterOfMass.x > 1


def millimetres(value):
    return Quantity(float(value), "mm")


def pull(doc, name):
    do("DIRECT.PULL.PLANAR", base=name, faces=[number(doc, name, far)], distance=millimetres(100))


def move(doc, name):
    do("DIRECT.MOVE.FACE", base=name, faces=[number(doc, name, far)], distance=millimetres(30))


def offset(doc, name):
    do("DIRECT.OFFSET.FACE", base=name, faces=[number(doc, name, far)], distance=millimetres(30))


def draft(doc, name):
    low = number(doc, name, lambda f: f.CenterOfMass.z < 1)
    do("CAD.DRAFT", base=name, faces=[number(doc, name, far)], neutral_face=low, angle=Quantity(5.0, "deg"))


def fill(doc, name):
    do("DIRECT.FILL.FACE_SET", base=name, faces=[number(doc, name, lambda f: type(f.Surface).__name__ == "Cylinder")])


def nothing(doc, name):
    pass


def model(edit):
    doc, name = holed() if edit is fill else box()
    settle()
    do("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=[name])
    do("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=["%s.Face%d" % (name, number(
        doc, name, lambda f: abs(f.normalAt(0, 0).x) > 0.9 and f.CenterOfMass.x < 1))])
    do("SEM.SURFACE.CREATE", name="outlet", role="outlet", members=["%s.Face%d" % (name, number(doc, name, far))])
    do("SEM.SURFACE.CREATE", name="wall", role="wall", remainder_of=[name])
    edit(doc, name)
    accept_all(doc)
    doc.recompute()
    settle()
    return doc


def typed(doc, prop, value):
    """A size typed in the property editor: one step, with its recompute."""
    doc.openTransaction("Edit " + prop)
    setattr(doc.getObject("Air"), prop, value)
    doc.recompute()
    doc.commitTransaction()
    settle(1)


def failed(doc):
    return [o.Name for o in doc.Objects if "Invalid" in o.State]


def one(edit, prop, value, *, name=False):
    label = "%s, %s -> %s%s" % (edit.__name__, prop, value, ", a region renamed meanwhile" if name else "")
    doc = model(edit)
    old = float(getattr(doc.getObject("Air"), prop))
    first = wrong(doc)
    check("control: %s: the names are right before" % label, not first, first)
    typed(doc, prop, value)
    broken = failed(doc)
    print("     %s: in error: %s" % (label, broken), flush=True)
    if name:
        do("SEM.RENAME.DISPLAY", region=str(session(doc)._regions.find_by_export_name("inlet").sem_id), name="Inlet 2")
    after = wrong(doc, "stale" if broken else "current")
    check("%s: the names are %s" % (label, "out of date" if broken else "right"), not after, after)
    if name:
        typed(doc, prop, old)
    else:
        doc.undo()
        settle(2)
    check("control: %s: nothing is in error after %s" % (label, "the old size" if name else "Undo"), not failed(doc), failed(doc))
    back = wrong(doc)
    check("%s: right and current after %s" % (label, "the old size" if name else "Undo"), not back, back)
    if not name:
        doc.redo()
        settle(2)
        again = failed(doc)
        redone = wrong(doc, "stale" if again else "current")
        check("%s: after Redo the names are %s" % (label, "out of date" if again else "right"), not redone, redone)
        typed(doc, prop, old + 0.004)  # no longer than what a face finder takes for the same size
        if not failed(doc):
            fits = wrong(doc)
            check("%s: right and current after a size that fits" % label, not fits, fits)
    App.closeDocument(doc.Name)
    settle(0.3)


def run():
    for edit in (nothing, pull, move, offset, draft, fill):
        for prop in ("Width", "Height"):
            one(edit, prop, 160)
    one(pull, "Width", 160, name=True)


threading.Thread(target=end_itself, daemon=True).start()
try:
    run()
except Exception:  # noqa: BLE001
    check("ran to its end", False, traceback.format_exc()[-900:])
for _name in list(App.listDocuments()):
    App.closeDocument(_name)
