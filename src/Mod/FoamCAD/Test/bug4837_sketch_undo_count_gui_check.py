# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-4837: a sketch edit that broke the model is taken back whole, and nothing older with it, also when the
undo list is full. A padded rectangle; in its sketch some harmless steps, then one side deleted with the Delete key
(the pad's outline opens), then the task panel's Close.
Run: Distribution/gui_evidence.py --script Test/bug4837_sketch_undo_count_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)
try:
    import sketch_native_p24_gui_check as S  # noqa: E402
finally:
    L.run = _run

LIMIT = 5


def fixture(older):
    """A 20 x 10 x 5 pad, an undo list of LIMIT steps, and *older* steps already on it."""
    def make(doc):
        import FoamApp
        import Part
        import Sketcher
        for name in [obj.Name for obj in doc.Objects]:
            if doc.getObject(name) is not None:  # a body takes its features with it
                doc.removeObject(name)
        body = doc.addObject("PartDesign::Body", "Body")
        sketch = body.newObject("Sketcher::SketchObject", "Profile")
        V = FoamApp.Vector
        corners = [V(-10, -5, 0), V(10, -5, 0), V(10, 5, 0), V(-10, 5, 0)]
        for i in range(4):
            sketch.addGeometry(Part.LineSegment(corners[i], corners[(i + 1) % 4]))
        for i in range(4):
            sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile, pad.Length = sketch, 5
        doc.recompute()
        doc.commitTransaction()
        doc.clearUndos()
        doc.MaxUndoStackSize = LIMIT
        for i in range(older):
            doc.openTransaction("Older %d" % i)
            pad.Label = "Pad older %d" % i
            doc.commitTransaction()
        doc.recompute()
        return doc.UndoCount
    return make


def harmless(doc):
    """One step of the sketch session that breaks nothing: a construction line."""
    import FoamApp
    import Part
    sketch = doc.getObject("Profile")
    doc.openTransaction("Add construction line")
    y = 8 + sketch.GeometryCount
    sketch.addGeometry(Part.LineSegment(FoamApp.Vector(-5, y, 0), FoamApp.Vector(5, y, 0)), True)
    doc.commitTransaction()
    return doc.UndoCount


def state(doc):
    pad, sketch = doc.getObject("Pad"), doc.getObject("Profile")
    return {"geo": sketch.GeometryCount, "valid": pad.isValid(), "undo": doc.UndoCount, "names": list(doc.UndoNames),
            "label": pad.Label, "volume": round(pad.Shape.Volume, 3) if pad.isValid() else None}


def notices(clear=False):
    """The notices so far, oldest first; with *clear* the list is emptied."""
    def read(_doc):
        for name, module in list(sys.modules.items()):
            log = getattr(module, "NOTICES", None)
            if name.endswith("notices") and hasattr(log, "items"):
                texts = [n.text for n in log.items]
                if clear:
                    log.clear()
                return texts
        return []
    return read


def picked(_doc):
    import FoamGui
    return [name for sel in FoamGui.Selection.getSelectionEx() for name in sel.SubElementNames]


def close(_doc):
    import FoamGui
    from PySide6 import QtCore, QtWidgets
    for button in FoamGui.getMainWindow().findChildren(QtWidgets.QPushButton):
        if button.isVisible() and button.text().replace("&", "") == "Close":
            QtCore.QTimer.singleShot(0, button.click)
            return True
    return False


def case(live, lane, word, older, steps, back=0):
    """*steps* harmless steps, *back* Ctrl+Z, then the breaking one. Returns (before, broken, after, new notices)."""
    live.gui(S.leave)
    live.gui(fixture(older))
    before = live.gui(state)
    live.gui(S.armer("Profile"))
    time.sleep(0.5)
    for _ in range(back):
        live.gui(lambda _d: __import__("FoamGui").runCommand("Std_Undo"))
        time.sleep(0.4)
    for _ in range(steps):
        live.gui(harmless)
    for tries in range(1, 5):  # a busy machine: the click may come before the view shows the sketch as it is now
        live.ptr(action="move", point=[0.5, -4.5, 0], wait_ms=150)
        live.ptr(action="click", point=[0, -5, 0], wait_ms=500)
        if live.gui(picked):
            break
    lane.note("%s: the side is picked after %d click(s)" % (word, tries))
    live.keys("Delete", wait_ms=700)
    edited = live.gui(state)
    lane.check(edited["geo"] == before["geo"] + steps - 1, "%s: the Delete key takes one side out" % word, edited)
    live.gui(notices(clear=True))
    lane.check(live.gui(close), "%s: Close is clicked" % word)
    end, last = time.monotonic() + 25, None
    while time.monotonic() < end:  # the check after Close, the undo and its rebuild
        time.sleep(1.0)
        now = live.gui(state)
        if now == last and any("Not applied" in t for t in live.gui(notices())):
            break
        last = now
    time.sleep(1.0)
    new = [t for t in live.gui(notices()) if "Not applied" in t]
    after = live.gui(state)
    lane.note("%s: before %s | edited %s | after %s | said %s" % (word, before, edited, after, new))
    return before, edited, after, " ".join(new)


def scenario(live, lane):
    for word, older, steps in (("full list, one step", LIMIT, 0), ("full list, three steps", LIMIT, 2),
                               ("list fills during the edit", 3, 3), ("room on the list", 0, 1)):
        before, _edited, after, said = case(live, lane, word, older, steps)
        lane.check(after["geo"] == before["geo"] and after["valid"] and after["volume"] == 1000.0,
                   "%s: the whole edit is taken back and the pad is valid" % word, after)
        lane.check(after["label"] == before["label"], "%s: no older step is taken back" % word, after["label"])
        lane.check(after["undo"] == min(older, LIMIT - steps - 1),
                   "%s: the older steps still on the list stay" % word, after["undo"])
        lane.check("was undone" in said, "%s: the message says it was undone" % word, said)

    before, edited, after, said = case(live, lane, "more steps than the list holds", 2, LIMIT + 1)
    lane.check(after["geo"] == edited["geo"] and after["undo"] == edited["undo"],
               "more steps than the list holds: nothing is undone", after)
    lane.check("could not be undone" in said and "its %d steps" % (LIMIT + 2) in said and "no undo step" not in said,
               "more steps than the list holds: the message says why", said)

    before, edited, after, said = case(live, lane, "Ctrl+Z past the start", 3, 0, back=2)
    lane.check(after["geo"] == before["geo"] and after["valid"], "Ctrl+Z past the start: the new step is taken back", after)
    lane.check(after["label"] == "Pad older 0" and after["undo"] == 1,
               "Ctrl+Z past the start: the older step stays", after)
    live.gui(S.leave)


L.run(scenario, "bug4837_sketch_undo_count_gui_check", timeout=600)
