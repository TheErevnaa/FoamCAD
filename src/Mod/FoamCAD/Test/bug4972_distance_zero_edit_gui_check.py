# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: Distance between two axes, made and edited in the cards (PLAN-037 d2).

BUG-4970: the Mate card shows the gap between two cylinders, and the mate holds it or the value typed over it.
BUG-4972: a Distance mate of 0 between two parallel edges opens from its tree row as a Distance of 0; it is edited to
5 and back to 0, one Undo each, with the Done button and with Enter; Esc changes nothing.
Run: Distribution/gui_evidence.py --script Test/bug4972_distance_zero_edit_gui_check.py --json <out>
"""
import math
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

CARD, MATE = "FoamCADAssemblyJointCard", "FoamCADAssemblyMateCard"
RODS = ("Asm.RA.Face1", "Asm.RB.Face1")  # R5 at the origin and R3 at (30, 9)
RODS_GAP = math.hypot(30, 9) - 8


def scenario(live, lane):
    run = R.Run(live, lane)
    mm = live.mm

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def fixture(doc):
        for name in ("SrcA", "SrcB"):
            obj = doc.addObject("Part::Box", name)
            obj.Length = obj.Width = 20
            obj.Placement.Base = App.Vector(300, 0, 0)
        for name, radius in (("RodA", 5), ("RodB", 3)):
            obj = doc.addObject("Part::Cylinder", name)
            obj.Radius, obj.Height = radius, 12
            obj.Placement.Base = App.Vector(300, 60, 0)

    def dialog(name):
        import FoamGui
        from PySide6 import QtWidgets
        return next((d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog, name) if d.isVisible()), None)

    def joint_card():
        """(type, distance text, distance shown) of the joint card, None when it is closed."""
        def read():
            card = dialog(CARD)
            if card is None:
                return None
            fields = card._foamcad_fields
            return fields["joint_type"].currentText(), fields["distance"].text(), fields["distance"].isVisible()
        return L.on_gui(read)

    def mate_distance():
        def read():
            from PySide6 import QtWidgets
            card = dialog(MATE)
            return None if card is None else (card.findChild(QtWidgets.QComboBox, "FoamCADMateType").currentData(),
                                              card.findChild(QtWidgets.QDoubleSpinBox, "FoamCADMateDistance").value())
        return L.on_gui(read)

    def wait(test, seconds=15.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not test():
            time.sleep(0.2)
        return test()

    def joint(doc):
        return [o for o in doc.Objects if hasattr(o, "JointType")][-1]

    def gap():
        return ask(lambda doc: math.hypot(doc.LB.Placement.Base.x, doc.LB.Placement.Base.y))

    def pose(name):
        return ask(lambda doc: [round(v, 6) for v in doc.getObject(name).Placement.toMatrix().A])

    def open_card():
        live.esc_to_idle()
        label = ask(lambda doc: joint(doc).Label)
        live.tree_select(label)  # opens the collapsed Joints group, which moves the row
        time.sleep(0.5)
        live.ptr(action="double_click", widget="FoamCADStructure", item=label, wait_ms=1500)
        return wait(joint_card)

    def click(part):
        """A click on a widget of the joint card, which has no name of its own."""
        def centre():
            from PySide6 import QtCore
            card = dialog(CARD)
            widget = part(card)
            at = widget.mapTo(card, QtCore.QPoint(20, widget.height() // 2))
            return [at.x(), at.y()]
        live.ptr(action="click", widget=CARD, point=L.on_gui(centre), wait_ms=300)

    def type_distance(text):
        click(lambda card: card._foamcad_fields["distance"])
        live.keys("Ctrl+A", wait_ms=100)
        live.typ(text, wait_ms=500)
        return joint_card()

    def edit(value, how):
        """The mate edited to *value* in its card: held, one step; Undo and Redo go back and forth."""
        shown, undo0, before, was = open_card(), run.undo(), pose("LB"), gap()
        lane.check(shown and shown[0] == "Distance" and shown[2] and shown[1] == "%g mm" % was,
                   "the card opens on a Distance of %g" % was, shown)
        typed = type_distance("%g mm" % value)
        lane.check(typed and typed[1] == "%g mm" % value, "%g mm typed" % value, typed)
        if how == "Enter":
            live.keys("Return", wait_ms=1500)
        else:
            click(lambda card: card._foamcad_commit_button)
        undo1, now = run.wait_undo(undo0), gap()
        closed = wait(lambda: joint_card() is None)
        lane.check(undo1 == undo0 + 1 and abs(now - value) < 1e-4 and closed,
                   "%g edited to %g with %s: held, one step, the card closes" % (was, value, how),
                   {"gap": now, "undo": [undo0, undo1], "closed": closed})
        ask(lambda doc: doc.undo())
        back = pose("LB") == before
        ask(lambda doc: doc.redo())
        lane.check(back and abs(gap() - value) < 1e-4, "one Undo gives %g back, Redo %g" % (was, value), gap())

    try:
        run.fresh("Zero", fixture)
        live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
        for source, name, at in (("SrcA", "LA", (0, 0, 0)), ("SrcB", "LB", (3, 5, 37)), ("RodA", "RA", (0, 100, 0)),
                                 ("RodB", "RB", (30, 109, 4))):
            ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, name=name, fix_first=False)
            lane.check(ok, "fixture: %s inserted" % name, "" if ok else reply)
            live.ex("CAD.ASSEMBLY.PLACE", target=name, position=[mm(v) for v in at])
        for name in ("LA", "RA"):
            live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target=name)
        ok, reply = live.ex("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", distance=mm(0),
                            reference1="LA.Edge1", reference2="LB.Edge1")
        lane.check(ok and gap() < 1e-4, "fixture: a Distance mate of 0 between two edges", gap() if ok else reply)

        edit(5, "Done")
        edit(0, "Enter")
        edit(5, "Enter")
        edit(0, "Done")
        open_card()
        undo0, before = run.undo(), pose("LB")
        type_distance("7 mm")
        live.keys("Escape", wait_ms=800)
        live.esc_to_idle()
        lane.check(joint_card() is None and run.undo() == undo0 and pose("LB") == before, "Esc closes the card and changes nothing")

        def mate_card():
            live.esc_to_idle()
            live.tree_select("Asm")
            live.open_tool("FoamCAD_AssemblyMate", wait_ms=1500)
            for number, ref in enumerate(RODS, 1):
                live.ptr(action="click", widget="FoamCADMateRef%d" % number, point=[20, 8], wait_ms=200)
                live.keys("Ctrl+A", widget="FoamCADMateRef%d" % number, wait_ms=100)
                live.typ(ref, widget="FoamCADMateRef%d" % number, wait_ms=300)
            time.sleep(2)
            for _attempt in range(6):  # another program taking the front closes the open list
                live.ptr(action="click", widget="FoamCADMateType", point=[20, 8], wait_ms=500)
                live.ptr(action="click", item="Distance", wait_ms=700)
                if (mate_distance() or ("",))[0] == "Distance":
                    break
            return mate_distance()

        def rods_gap():
            return ask(lambda doc: math.hypot(doc.RB.Placement.Base.x - doc.RA.Placement.Base.x,
                                              doc.RB.Placement.Base.y - doc.RA.Placement.Base.y) - 8)
        for value in (None, 12):
            shown, before, undo0 = mate_card(), pose("RB"), run.undo()
            lane.check(shown and shown[0] == "Distance" and abs(shown[1] - RODS_GAP) < 1e-3,
                       "the Mate card shows the gap between two cylinders", (shown, RODS_GAP))
            if value is not None:
                live.ptr(action="click", widget="FoamCADMateDistance", point=[20, 8], wait_ms=200)
                live.keys("Ctrl+A", widget="FoamCADMateDistance", wait_ms=100)
                live.typ("%g" % value, widget="FoamCADMateDistance", wait_ms=300)
            live.keys("Return", wait_ms=1500)
            undo1, want = run.wait_undo(undo0), RODS_GAP if value is None else value
            lane.check(undo1 == undo0 + 1 and abs(rods_gap() - want) < 2e-3, "held at %g, one step" % want,
                       {"gap": rods_gap(), "undo": [undo0, undo1]})
            ask(lambda doc: doc.undo())
            lane.check(pose("RB") == before, "one Undo puts the cylinder back", pose("RB"))
        live.shot("end")
    finally:
        live.esc_to_idle()
        run.close_doc()


L.run(scenario, "bug4972_distance_zero_edit_gui_check", timeout=400)
