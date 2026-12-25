# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the Mate card's type and value against an inference that answers late (PLAN-037 d2).

BUG-4959: Distance and Angle start at what is measured, whenever they are chosen, so accepting them moves nothing; a
type or value the user gave stays when the answer comes later. The answer is held back by the check and let in at a
chosen moment (between press and release of the pick, after the value was typed, or not before Done).
BUG-4964: Distance between two parallel edges starts at the gap between them, and a typed value is held.
Run: Distribution/gui_evidence.py --script Test/bug4959_late_inference_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # that module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402

FLAT, TILTED = ("Asm.HB.Face6", "Asm.HL.Face5"), ("Asm.HB.Face6", "Asm.HT.Face6")
UPRIGHT = ("Asm.HB.Face6", "Asm.HL.Face2")
EDGES = ("Asm.HB.Edge1", "Asm.HL.Edge3")  # upright, 20 apart along Y


def scenario(live, lane):
    run = R.Run(live, lane)
    mm = live.mm

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def fixture(doc):
        for name, height in (("HBase", 10), ("HLid", 2), ("HTilt", 2)):
            obj = doc.addObject("Part::Box", name)
            obj.Length = obj.Width = 20
            obj.Height = height
            obj.Placement.Base = App.Vector(200, 0, 0)

    run.fresh("Late", fixture)
    live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
    for source, name, at in (("HBase", "HB", (0, 0, 0)), ("HLid", "HL", (0, 0, 60)), ("HTilt", "HT", (0, 60, 0))):
        ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, name=name)
        lane.check(ok, "fixture: %s inserted" % name, "" if ok else reply)
        live.ex("CAD.ASSEMBLY.PLACE", target=name, position=[mm(v) for v in at])
    live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target="HB")

    def tilt(doc):
        doc.HT.Placement = App.Placement(App.Vector(0, 60, 0), App.Rotation(App.Vector(1, 0, 0), 120))
        doc.recompute()

    def hold():
        """Keep every answer of the inference until `let_in`."""
        from Gui import commands_assembly_mates as mates
        held, real = [], mates.invoke  # (second reference, its answer)

        def invoke(command, *a, **k):
            if command == "CAD.ASSEMBLY.MATE.INFER":
                then = k["then"]
                k["then"] = lambda result: held.append((k["reference2"], lambda: then(result)))
            return real(command, *a, **k)
        mates.invoke = invoke
        return held, lambda: setattr(mates, "invoke", real)
    held, unhold = L.on_gui(hold)

    asked_for = [""]

    def let_in():
        """Let the answers in once the one for the card's own references is there (not one of a half typed reference
        or of the card before); 0 when it did not come."""
        end = time.monotonic() + 15
        while time.monotonic() < end and asked_for[0] not in [ref for ref, _then in list(held)]:
            time.sleep(0.05)
        waiting = sum(ref == asked_for[0] for ref, _then in list(held))

        def go():
            while held:
                held.pop(0)[1]()
        L.on_gui(go)
        time.sleep(0.3)
        return waiting

    def look():
        """(type, distance, angle) of the card, None when it is closed."""
        def read():
            import FoamGui
            from PySide6 import QtWidgets
            for card in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog, "FoamCADAssemblyMateCard"):
                if card.isVisible():
                    return (card.findChild(QtWidgets.QComboBox, "FoamCADMateType").currentData(),
                            card.findChild(QtWidgets.QDoubleSpinBox, "FoamCADMateDistance").value(),
                            card.findChild(QtWidgets.QDoubleSpinBox, "FoamCADMateAngle").value())
            return None
        return L.on_gui(read)

    def enter(widget, text):
        live.ptr(action="click", widget=widget, point=[20, 8], wait_ms=200)
        live.keys("Ctrl+A", widget=widget, wait_ms=100)
        live.typ(text, widget=widget, wait_ms=300)

    def card(refs):
        live.esc_to_idle()
        L.on_gui(held.clear)
        asked_for[0] = refs[1]
        live.tree_select("Asm")
        live.open_tool("FoamCAD_AssemblyMate", wait_ms=1500)
        for number, ref in enumerate(refs, 1):
            enter("FoamCADMateRef%d" % number, ref)

    def watch():
        """Whether another program's window took the front, which closes an open list in every program."""
        from PySide6 import QtCore, QtWidgets
        app = QtWidgets.QApplication.instance()
        lost = []
        link = app.applicationStateChanged.connect(
            lambda now: lost.append(1) if now != QtCore.Qt.ApplicationState.ApplicationActive else None)
        return lost, lambda: app.applicationStateChanged.disconnect(link)

    def choose(kind, refs, between=None):
        """A fresh card (the tilted part turned) and the type picked in it; *between* runs while the button is down on the entry."""
        ask(tilt)
        for _attempt in range(20):
            card(refs)
            if between is None:
                let_in()
            lost, stop = L.on_gui(watch)
            try:
                live.ptr(action="click", widget="FoamCADMateType", point=[20, 8], wait_ms=500)
                live.ptr(action="press", item=kind, wait_ms=60)
                if between is not None:
                    between()
                live.ptr(action="release", widget="FoamCADMateType", wait_ms=700)
            finally:
                L.on_gui(stop)
            got = look()
            if not lost or got and got[0] == kind:  # the entry was taken before the front was lost: the pick counts
                return got
            lane.note("another window took the front while the type list was open: once more")
        lane.note("the pick of %s never ran: another window took the front each time" % kind)
        return look()

    def near(value, want):
        return abs(value - want) < 1e-3

    def pose(name):
        return ask(lambda doc: [round(v, 3) for v in doc.getObject(name).Placement.toMatrix().A])

    def done(name, label, key=None):
        """Done with the value the card offers: one undo step, the part where it was, and Undo takes the mate back."""
        before, undo0 = pose(name), run.undo()
        if key:
            live.keys(key, wait_ms=1500)
        else:
            live.ptr(action="click", widget="FoamCADCardOk", wait_ms=1500)
        undo1 = run.wait_undo(undo0, 12)
        after = pose(name)
        moved = max(abs(a - b) for a, b in zip(before, after))
        lane.check(undo1 == undo0 + 1 and moved < 2e-3, label + ": one step, and the part did not move",
                   {"undo": [undo0, undo1], "moved": moved})
        if undo1 > undo0:
            ask(lambda doc: doc.undo())
        live.esc_to_idle()

    def late(kind, refs, want, times):
        for n in range(times):
            asked = []
            got = choose(kind, refs, between=lambda: asked.append(let_in()))
            lane.check(asked and asked[-1] and got and got[0] == kind and near(got[1 if kind == "Distance" else 2], want),
                       "%s picked while the answer arrives (%d): kept, at %g" % (kind, n + 1, want), (got, asked))

    try:
        got = choose("Distance", FLAT)
        lane.check(got and got[0] == "Distance" and near(got[1], 50), "Distance after the answer starts at the gap", got)
        done("HL", "Distance at the gap")
        got = choose("Distance", EDGES)
        lane.check(got and got[0] == "Distance" and near(got[1], 20), "Distance of two parallel edges starts at the gap", got)
        done("HL", "Distance between two edges at the gap")
        choose("Distance", EDGES)
        enter("FoamCADMateDistance", "32")
        before, undo0 = pose("HL"), run.undo()
        live.keys("Return", wait_ms=1500)
        undo1 = run.wait_undo(undo0, 12)
        after = pose("HL")
        lane.check(undo1 == undo0 + 1 and near(after[7] - before[7], 12), "32 mm typed between the edges: one step, held",
                   {"undo": [undo0, undo1], "y": [before[7], after[7]]})
        ask(lambda doc: doc.undo())
        lane.check(pose("HL") == before, "one Undo puts the part back", pose("HL"))
        live.esc_to_idle()
        got = choose("Angle", UPRIGHT)
        lane.check(got and got[0] == "Angle" and near(got[2], 90), "Angle of two upright faces starts at 90", got)
        done("HL", "Angle at 90", "Return")
        got = choose("Angle", TILTED)
        lane.check(got and got[0] == "Angle" and near(got[2], 120), "Angle of the tilted face starts at 120", got)
        done("HT", "Angle at 120")
        late("Distance", FLAT, 50, 5)
        late("Angle", UPRIGHT, 90, 5)
        for kind, widget, at, value in (("Distance", "FoamCADMateDistance", 1, "12"), ("Distance", "FoamCADMateDistance", 1, "0"),
                                        ("Angle", "FoamCADMateAngle", 2, "30")):
            choose(kind, FLAT if at == 1 else UPRIGHT, between=lambda: None)
            enter(widget, value)
            waiting = let_in()
            got = look()
            lane.check(waiting and got and got[0] == kind and near(got[at], float(value)),
                       "%s %s typed before the answer stays" % (kind, value), (got, waiting))
        undo0 = run.undo()
        live.keys("Escape", wait_ms=800)
        live.esc_to_idle()
        lane.check(run.undo() == undo0 and look() is None, "Esc closes the card and makes nothing")
        choose("Distance", FLAT, between=lambda: None)
        done("HL", "Done before the answer")
        choose("Angle", UPRIGHT, between=lambda: None)
        done("HL", "Done on Angle before the answer")
        live.shot("end")
    finally:
        L.on_gui(unhold)
        live.esc_to_idle()
        run.close_doc()


L.run(scenario, "bug4959_late_inference_gui_check", timeout=500)
