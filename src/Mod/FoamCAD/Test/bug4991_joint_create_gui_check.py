# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: a new joint that would not hold is refused in the joint card (PLAN-037 d2).

BUG-4991: Create joint, Distance 5 between two faces Coincident holds, with Done and with Enter: the card stays open and
says why, nothing changed; Esc closes it; with 0 it is made, one Undo.
BUG-4992: the edit card shows no Name field over its Assembly row; the create card has it in its own row.
BUG-4993: Suppress component switches a joint on that does not hold: done, and the note names both joints.
Esc while a new or edited joint is still computing: the card closes, the joint is not made, and Notices says so.
Run: Distribution/gui_evidence.py --script Test/bug4991_joint_create_gui_check.py --json <out>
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

CARD = "FoamCADAssemblyJointCard"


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

    def card():
        import FoamGui
        from PySide6 import QtWidgets
        return next((d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog, CARD) if d.isVisible()), None)

    def shown():
        """(text, refused) of the card's status line, None when it is closed."""
        def read():
            open_now = card()
            return None if open_now is None else (open_now._foamcad_status.text(), bool(open_now._foamcad_invalid_text()))
        return L.on_gui(read)

    def wait(test, seconds=90.0):  # the command runs in a worker: slow beside other windows
        end = time.monotonic() + seconds
        while time.monotonic() < end and not test():
            time.sleep(0.2)
        return test()

    def notices():
        def read():
            from Gui import notices as module
            return [" ".join(entry.text.split()) for entry in module.NOTICES.entries()]
        return L.on_gui(read)

    def state(doc):
        return ([[round(v, 6) for v in doc.getObject(n).Placement.toMatrix().A] for n in ("LA", "LB")],
                [(o.Label, str(o.JointType), round(float(o.Distance), 6), o.Suppressed) for o in doc.Objects if hasattr(o, "JointType")],
                doc.UndoCount)

    def click(part):
        def centre():
            from PySide6 import QtCore
            widget = part(card())
            at = widget.mapTo(card(), QtCore.QPoint(12, widget.height() // 2))
            return [at.x(), at.y()]
        time.sleep(0.6)  # the guide text follows an edit and moves the buttons
        live.ptr(action="click", widget=CARD, point=L.on_gui(centre), wait_ms=300)

    def fill(field, text):
        click(lambda c: c._foamcad_fields[field])
        live.keys("Ctrl+A", wait_ms=100)
        live.typ(text, wait_ms=400)

    def open_create(distance):
        live.esc_to_idle()
        live.tree_select("Asm")
        live.open_tool("FoamCAD_AssemblyJointCreate", wait_ms=1000)
        lane.check(bool(wait(shown)), "Create joint opens its card", shown())
        L.on_gui(lambda: card()._foamcad_fields["joint_type"].setCurrentText("Distance"))
        fill("reference1", "LA.Face6")
        fill("reference2", "LB.Face5")
        fill("distance", distance)

    def open_edit(label):
        live.esc_to_idle()
        for _attempt in range(10):  # the tree lists a new joint a moment after its command
            if not live.tree_select(label)[0][1]:
                break
            time.sleep(0.5)
        time.sleep(0.5)
        live.ptr(action="double_click", widget="FoamCADStructure", item=label, wait_ms=1500)
        lane.check(bool(wait(shown)), "the card of %s opens" % label, shown())

    def done(how):
        if how == "Enter":
            live.keys("Return", wait_ms=500)
        else:
            click(lambda c: c._foamcad_commit_button)

    def close():
        for _press in range(4):  # with a changed value the first Esc gives the value back
            if shown() is None:
                break
            live.keys("Escape", wait_ms=800)
        live.esc_to_idle()

    def outside(names):
        """The visible named fields of the card that stand in no row of its form."""
        def read():
            from PySide6 import QtWidgets
            found = [card().findChild(QtWidgets.QWidget, name) for name in names]
            return [w.objectName() for w in found if w is not None and w.isVisible() and card().layout().indexOf(w) < 0]
        return L.on_gui(read)

    own = ("FoamCADJointName", "FoamCADJointKeepPosition")
    try:
        run.fresh("Made", fixture)
        live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
        for source, name, at in (("SrcA", "LA", (0, 0, 0)), ("SrcB", "LB", (3, 5, 37))):
            ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, name=name, fix_first=False)
            lane.check(ok, "fixture: %s inserted" % name, "" if ok else reply)
            live.ex("CAD.ASSEMBLY.PLACE", target=name, position=[mm(v) for v in at])
        live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target="LA")
        ok, reply = live.ex("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident", reference1="LA.Face6",
                            reference2="LB.Face5", name="Coincident")
        lane.check(ok, "fixture: Coincident of two faces", "" if ok else reply)

        open_edit("Coincident")
        lane.check(outside(own) == [], "BUG-4992 the edit card draws nothing over its Assembly row", outside(own))
        live.shot("edit_card")
        close()

        before = ask(state)
        for how in ("Done", "Enter"):
            open_create("5 mm")
            if how == "Done":
                lane.check(outside(own) == [], "BUG-4992 the create card has Name in a row", outside(own))
                live.shot("create_card")
            done(how)
            wait(lambda: shown() is None or shown()[1])
            now, after = shown(), ask(state)
            lane.check(bool(now) and now[1] and "cannot hold together with Coincident" in now[0] and "CAD." not in now[0] and after == before,
                       "BUG-4991 Distance 5 beside Coincident with %s: refused in the card, nothing made" % how, (now, after))
            if how == "Done":
                live.shot("refused")
            close()
            lane.check(shown() is None and ask(state) == before, "Esc closes the card, nothing changed", shown())

        open_create("0 mm")
        done("Enter")
        lane.check(wait(lambda: shown() is None) and len(ask(state)[1]) == 2 and ask(state)[2] == before[2] + 1,
                   "Distance 0 agrees with it: made, one step, the card closes", ask(state))
        ask(lambda doc: doc.undo())
        lane.check(ask(state)[:2] == before[:2], "one Undo takes it away", ask(state))

        def esc_at_once():
            """Done, and Esc before the worker's answer can be adopted: both in one turn of the event loop."""
            def press():
                from PySide6 import QtCore, QtGui, QtWidgets
                open_now = card()
                open_now._foamcad_commit_button.click()
                waiting = card() is open_now and not open_now._foamcad_invalid_text()
                was = state(App.getDocument(run.doc))
                QtWidgets.QApplication.sendEvent(open_now, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier))
                return waiting, was
            return L.on_gui(press)

        for what in ("new", "edited"):
            before = ask(state)
            if what == "new":
                open_create("0 mm")
            else:
                open_edit("Coincident")
                click(lambda c: c._foamcad_fields["suppressed"])
            waiting, was = esc_at_once()
            lane.check(waiting and was == before, "the %s joint is still computing when Esc comes" % what, (waiting, was == before))
            lane.check(shown() is None, "Esc closes the card at once", shown())
            time.sleep(4)
            lane.check(ask(state) == before and shown() is None, "the %s joint is not applied later, no step" % what, ask(state))
            lane.check(any("cancelled while it was being applied" in text for text in notices()[:3]), "and Notices says so", notices()[:3])
            live.ptr(action="click", widget="FoamCADStructure", item="Asm", wait_ms=300)
        for _try in range(5):  # the revision of the Undo above can come between the question for it and the answer
            ok, reply = live.ex("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Distance", reference1="LA.Face6",
                                reference2="LB.Face5", distance=mm(0), name="After")
            if ok or "STALE_REVISION" not in str(reply):
                break
        lane.check(ok, "the next command after a cancelled one runs", "" if ok else reply)
        ask(lambda doc: doc.undo())

        live.ex("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly="Asm", targets=["LB"])
        ok, reply = live.ex("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Distance", reference1="LA.Face6",
                            reference2="LB.Face5", distance=mm(5), name="Gap")
        lane.check(ok, "fixture: a Distance made while the component is suppressed", "" if ok else reply)
        undo = ask(lambda doc: doc.UndoCount)
        live.esc_to_idle()

        def selected():
            import FoamGui
            return [o.Name for o in FoamGui.Selection.getSelection()]
        for _attempt in range(10):  # the rows move while the tree takes in the new joint
            live.tree_select("LB")
            if L.on_gui(selected) == ["LB"]:
                break
            time.sleep(0.5)
        lane.check(L.on_gui(selected) == ["LB"], "LB is selected in the tree", L.on_gui(selected))
        live.open_tool("FoamCAD_AssemblySuppressComponent", wait_ms=1500)
        lane.check(wait(lambda: ask(lambda doc: doc.UndoCount) == undo + 1) and not any(row[3] for row in ask(state)[1]),
                   "BUG-4993 the component is unsuppressed, one step", ask(state))

        def made_note():
            return next((text for text in notices() if "the change is made" in text), "")
        said = wait(made_note)

        def words():
            from Gui.result_text import plain_message
            return plain_message(said)
        lane.check("the change is made, but Coincident cannot hold together with Gap" in L.on_gui(words) and "CAD." not in L.on_gui(words),
                   "BUG-4993 the note names both joints in plain words", (L.on_gui(words), notices()[:3]))
        live.shot("end")
    finally:
        live.esc_to_idle()
        run.close_doc()


L.run(scenario, "bug4991_joint_create_gui_check", timeout=400)
