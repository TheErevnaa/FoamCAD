# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2225 headless check: the incremental reconcile after Undo/Redo reads what a full snapshot would find.

Run: FoamCADCmd.exe Test/par_recompute_history_check.py   (module name, not __main__). Real documents; the observer's
slots are called by hand (the GUI would deliver the same calls from the document's undo/redo signals).
For every step (undo and redo of an edit, of a creation, of a deletion) it checks that
  (a) the journal-derived name set covers every object a full snapshot differs on, and
  (b) the baseline the incremental path leaves equals a full snapshot (type, properties, shape hash) except the
      cold tokens that stand for shapes not exported (BUG-1655).
"""
import json
import os
import tempfile
import sys
import time
import types

import FoamApp
import Part

SRC = os.environ.get("PAR_SRC", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, SRC)
from Gui import history_observer as ho  # noqa: E402
from foamcad.capability.modes import default_policy  # noqa: E402
from foamcad.observer import diff  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402

OUT = os.environ.get("PAR_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-par_recompute_history_check-history_check.json"))
passed = failed = 0
rows = []


def check(label, ok, detail=""):
    global passed, failed
    passed += int(bool(ok))
    failed += int(not ok)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


doc = FoamApp.newDocument("HistInc")
doc.UndoMode = 1
facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor="human"), journal=OperationJournal(),
                               _policy=default_policy())
obs = ho.HistoryObserver(lambda _d: facade, ho.snapshot)
obs.incremental = obs.track_changes = True
ho._BREPS.clear()
state = obs.state(doc)


def txn(label, work):
    obs.slotOpenTransaction(doc, label)
    doc.openTransaction(label)
    work()
    doc.recompute()
    doc.commitTransaction()
    for o in doc.Objects:  # the GUI's object signals: a stand-in for them
        obs.slotChangedObject(o, "Shape")
    obs.slotCommitTransaction(doc)


def make():
    b = doc.addObject("Part::Box", "Box")
    b.Length, b.Width, b.Height = 20, 20, 10
    c = doc.addObject("Part::Cylinder", "Cyl")
    c.Radius, c.Height = 4, 30
    c.Placement.Base = FoamApp.Vector(10, 10, -5)
    k = doc.addObject("Part::Cut", "Cut")
    k.Base, k.Tool = b, c
    for i in range(6):  # untouched bystanders
        doc.addObject("Part::Box", "Bystander%d" % i)


txn("make", make)
txn("edit", lambda: setattr(doc.getObject("Box"), "Length", 30))


def full():
    ho.snapshot(doc)  # warm the cache so no shape is cold
    return ho.snapshot(doc)


def props_equal(a, b):
    return a.type_id == b.type_id and a.properties == b.properties


def step(label, action, slot):
    action()
    state["dirty"] = True
    for o in doc.Objects:
        obs.slotChangedObject(o, "Shape")  # signals from an undo mark what they saw; the journal adds the rest
    state["names"] = set()
    state["deep"] = set()
    before = state["baseline"]
    t = time.perf_counter()
    names = obs._history_names(state, doc)
    names_s = time.perf_counter() - t
    after_full = full()
    differing = {c.object_name if hasattr(c, "object_name") else c.name for c in diff(before, after_full)}
    check(label + ": the journal names cover every differing object", names is not None and differing <= names,
          "differing %s names %s" % (sorted(differing), sorted(names or ())))
    state["names"] = None if names is None else set()
    state["deep"] = set() if names is None else set(state["deep"])
    state["names"] = names
    t = time.perf_counter()
    slot(doc)
    reconcile_s = time.perf_counter() - t
    base = state["baseline"]
    ok = set(base.objects) == set(after_full.objects) and all(
        props_equal(base.objects[n], after_full.objects[n])
        and (base.objects[n].shape_hash == after_full.objects[n].shape_hash
             or str(base.objects[n].shape_hash).startswith(ho._COLD_PREFIX))
        for n in base.objects)
    check(label + ": the baseline equals a full snapshot", ok)
    rows.append({"step": label, "changed_since_s": names_s, "slot_s": reconcile_s, "names": sorted(names or ())})


step("undo edit", doc.undo, obs.slotUndoDocument)
step("redo edit", doc.redo, obs.slotRedoDocument)
step("undo edit and creation", lambda: (doc.undo(), doc.undo()), obs.slotUndoDocument)
step("redo creation and edit", lambda: (doc.redo(), doc.redo()), obs.slotRedoDocument)
txn("delete", lambda: doc.removeObject("Cut"))
step("undo deletion", doc.undo, obs.slotUndoDocument)
step("redo deletion", doc.redo, obs.slotRedoDocument)

json.dump({"passed": passed, "failed": failed, "rows": rows}, open(OUT, "w"), indent=1)
print("par_recompute_history_check: %d passed, %d failed" % (passed, failed), flush=True)
FoamApp.closeDocument(doc.Name)
