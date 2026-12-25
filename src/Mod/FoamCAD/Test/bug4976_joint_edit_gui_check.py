# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: a joint edit that would not hold is refused in the joint card (PLAN-037 d2).

BUG-4976: two faces held by Coincident, their Distance edited from 0 to 5 in the card with Done and with Enter: the card
stays open and says why, nothing changed; Esc closes it; an edit that is held is one Undo. Flip of a held part likewise.
BUG-4979: the Mate card makes a Tangent of a pin as wide as its bore, and says why two fixed parts cannot be Tangent.
BUG-4980: a suppressed joint flipped in the card stays suppressed.
Run: Distribution/gui_evidence.py --script Test/bug4976_joint_edit_gui_check.py --json <out>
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

CARD, MATE = "FoamCADAssemblyJointCard", "FoamCADAssemblyMateCard"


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
        block, tool, cut = (doc.addObject("Part::" + kind, name) for kind, name in
                            (("Box", "Blk"), ("Cylinder", "Tool"), ("Cut", "Bored")))
        block.Length = block.Width = 40
        block.Placement.Base = App.Vector(280, 80, 0)
        tool.Radius = 8
        tool.Placement.Base = App.Vector(300, 100, 0)
        cut.Base, cut.Tool = block, tool
        pin = doc.addObject("Part::Cylinder", "Pin")
        pin.Radius, pin.Height = 8, 12
        pin.Placement.Base = App.Vector(300, 160, 0)

    def dialog(name):
        import FoamGui
        from PySide6 import QtWidgets
        return next((d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog, name) if d.isVisible()), None)

    def shown(name=CARD):
        """(text, refused) of the card's status line, None when it is closed."""
        def read():
            card = dialog(name)
            if card is None:
                return None
            line = card._foamcad_status
            cut = " (CUT OFF)" if line.height() < line.heightForWidth(line.width()) else ""
            return line.text() + cut, bool(card._foamcad_invalid_text())
        return L.on_gui(read)

    def wait(test, seconds=90.0):  # the edit runs in a worker: slow beside other windows
        end = time.monotonic() + seconds
        while time.monotonic() < end and not test():
            time.sleep(0.2)
        return test()

    def joint(doc, name):
        return next(o for o in doc.Objects if hasattr(o, "JointType") and o.Label == name)

    def state(doc):
        return ([[round(v, 6) for v in doc.getObject(n).Placement.toMatrix().A] for n in ("LA", "LB")],
                [(o.Label, str(o.JointType), float(o.Distance), o.Suppressed) for o in doc.Objects if hasattr(o, "JointType")],
                doc.UndoCount)

    def click(part):
        """A click on a widget of the joint card, which has no name of its own."""
        def centre():
            from PySide6 import QtCore
            card = dialog(CARD)
            widget = part(card)
            at = widget.mapTo(card, QtCore.QPoint(12, widget.height() // 2))
            return [at.x(), at.y()]
        time.sleep(0.6)  # the guide text follows an edit and moves the buttons
        live.ptr(action="click", widget=CARD, point=L.on_gui(centre), wait_ms=300)

    def open_card(label):
        live.esc_to_idle()
        for _attempt in range(10):  # the tree lists a new joint a moment after its command
            if not live.tree_select(label)[0][1]:  # opens the collapsed Joints group, which moves the row
                break
            time.sleep(0.5)
        time.sleep(0.5)
        live.ptr(action="double_click", widget="FoamCADStructure", item=label, wait_ms=1500)
        lane.check(bool(wait(shown)), "the card of %s opens" % label, shown())

    def type_distance(text):
        click(lambda card: card._foamcad_fields["distance"])
        live.keys("Ctrl+A", wait_ms=100)
        live.typ(text, wait_ms=500)

    def ended(name=CARD):
        """The edit has ended: the card is closed, or it says why not."""
        now = shown(name)
        return now is None or now[1]

    def done(how):
        if how == "Enter":
            live.keys("Return", wait_ms=1500)
        else:
            click(lambda card: card._foamcad_commit_button)
        lane.check(wait(ended), "the edit ends", shown())

    def close():
        """Esc until no card is left: with a changed value the first one gives the value back."""
        for _press in range(3):
            if shown() is None:
                break
            live.keys("Escape", wait_ms=800)
        live.esc_to_idle()

    def refused(what, before, words):
        now, after = shown(), ask(state)
        lane.check(bool(now) and now[1] and all(w in now[0] for w in words) and "CAD." not in now[0] and "CUT OFF" not in now[0] and after == before,
                   what + ": refused in the card, nothing changed", (now, after == before))

    try:
        run.fresh("Held", fixture)
        live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
        for source, name, at in (("SrcA", "LA", (0, 0, 0)), ("SrcB", "LB", (3, 5, 37)), ("Bored", "Bore", (0, 100, 0)),
                                 ("Pin", "Peg", (2, 101, 5))):
            ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, name=name, fix_first=False)
            lane.check(ok, "fixture: %s inserted" % name, "" if ok else reply)
            live.ex("CAD.ASSEMBLY.PLACE", target=name, position=[mm(v) for v in at])
        for name in ("LA", "Bore"):
            live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target=name)
        for kind, more in (("Coincident", {}), ("Distance", {"distance": mm(0)})):
            ok, reply = live.ex("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type=kind, reference1="LA.Face6",
                                reference2="LB.Face5", name=kind, **more)
            lane.check(ok, "fixture: %s of two faces" % kind, "" if ok else reply)

        before = ask(state)
        for how in ("Done", "Enter"):
            open_card("Distance")
            type_distance("5 mm")
            done(how)
            refused("0 edited to 5 with %s" % how, before, ("Distance cannot hold together with Coincident",))
            if how == "Done":
                live.shot("refused")
            close()
            lane.check(shown() is None and ask(state) == before, "Esc closes the card, nothing changed", shown())

        open_card("Distance")

        def at_once():
            card = dialog(CARD)
            card._foamcad_fields["distance"].setText("7 mm")
            card._foamcad_commit_button.click()
        L.on_gui(at_once)
        lane.check(wait(ended), "the edit ends", shown())
        refused("a value given and applied at once, the preview does not cover the reason", before, ("cannot hold together",))
        type_distance("0 mm")
        lane.check(bool(shown()) and not shown()[1], "typing again clears the refusal", shown())
        close()

        open_card("Coincident")
        click(lambda card: card._foamcad_fields["flip"])
        done("Done")
        refused("Flip of a part another mate holds", before, ("Flip cannot turn LA or LB",))
        click(lambda card: card._foamcad_fields["flip"])
        click(lambda card: card._foamcad_fields["suppressed"])
        done("Done")
        lane.check(wait(lambda: shown() is None) and ask(lambda doc: joint(doc, "Coincident").Suppressed)
                   and ask(lambda doc: doc.UndoCount) == before[2] + 1, "and suppressed instead: applied, one step", shown())

        open_card("Coincident")
        turned = ask(lambda doc: joint(doc, "Coincident").Proxy.areJcsSameDir(joint(doc, "Coincident")))
        ask(lambda doc: setattr(joint(doc, "Distance"), "Suppressed", True))  # leaves the part free to turn
        click(lambda card: card._foamcad_fields["flip"])
        done("Enter")
        lane.check(wait(lambda: shown() is None) and ask(lambda doc: joint(doc, "Coincident").Suppressed)
                   and ask(lambda doc: joint(doc, "Coincident").Proxy.areJcsSameDir(joint(doc, "Coincident"))) != turned,
                   "BUG-4980 a suppressed joint flipped in its card stays suppressed", ask(state)[1])
        ask(lambda doc: setattr(joint(doc, "Distance"), "Suppressed", False))

        before = ask(state)
        open_card("Distance")
        type_distance("5 mm")
        done("Enter")
        lane.check(wait(lambda: shown() is None) and abs(ask(lambda doc: doc.LB.Placement.Base.z)) - 15 < 1e-4
                   and ask(state)[2] == before[2] + 1, "with that mate suppressed 5 is held, one step, the card closes", ask(state))
        ask(lambda doc: doc.undo())
        lane.check(ask(state)[:2] == before[:2], "one Undo gives 0 back", ask(state))

        bore = ask(lambda doc: "Asm.Bore.Face%d" % next(i for i, f in enumerate(doc.Bored.Shape.Faces, 1)
                                                        if type(f.Surface).__name__ == "Cylinder"))

        def mate_type():
            from PySide6 import QtWidgets
            card = dialog(MATE)
            return card and card.findChild(QtWidgets.QComboBox, "FoamCADMateType").currentData()

        def tangent():
            live.esc_to_idle()
            live.tree_select("Asm")
            live.open_tool("FoamCAD_AssemblyMate", wait_ms=1500)
            for number, ref in enumerate((bore, "Asm.Peg.Face1"), 1):
                live.ptr(action="click", widget="FoamCADMateRef%d" % number, point=[20, 8], wait_ms=200)
                live.keys("Ctrl+A", widget="FoamCADMateRef%d" % number, wait_ms=100)
                live.typ(ref, widget="FoamCADMateRef%d" % number, wait_ms=300)
            time.sleep(2)
            for _attempt in range(6):  # another program taking the front closes the open list
                live.ptr(action="click", widget="FoamCADMateType", point=[20, 8], wait_ms=500)
                live.ptr(action="click", item="Tangent", wait_ms=700)
                if L.on_gui(mate_type) == "Tangent":
                    break
            before = run.undo()
            live.keys("Return", wait_ms=2500)
            lane.check(wait(lambda: ended(MATE)), "the mate ends", shown(MATE))
            return before
        undo = tangent()
        # the bore stands at 300, 100 in its part
        at = ask(lambda doc: tuple(doc.Peg.Placement.Base.sub(doc.Bore.Placement.Base).sub(App.Vector(300, 100, 0)))[:2])
        lane.check(shown(MATE) is None and max(map(abs, at)) < 1e-4 and run.undo() == undo + 1,
                   "BUG-4979 Tangent of a pin as wide as its bore: made, one step", (at, shown(MATE)))
        ask(lambda doc: doc.undo())
        ask(lambda doc: setattr(doc.Pin, "Radius", 6))
        ask(lambda doc: setattr(doc.Peg.Placement, "Base", doc.Bore.Placement.Base + App.Vector(300, 100, 0)))
        ask(lambda doc: doc.recompute())
        live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target="Peg")
        undo = tangent()
        now = shown(MATE)
        lane.check(bool(now) and now[1] and "both are fixed" in now[0] and "Unfix one of them" in now[0] and run.undo() == undo,
                   "BUG-4979 Tangent of two fixed parts on one axis: the card says why", now)
        live.shot("end")
    finally:
        live.esc_to_idle()
        run.close_doc()


L.run(scenario, "bug4976_joint_edit_gui_check", timeout=400)
