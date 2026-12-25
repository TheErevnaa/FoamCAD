# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: mates after a part is edited, and what the Mate card and the ribbon offer (PLAN-038 lane 35b).

F-6-13: Flexible / Rigid with Ctrl+Z and Ctrl+Y leaves one copy of the joint, never two.
F-6-16: Pull on the face a mate uses, picked on the part in the assembly: the mated part rides along, Solve keeps it.
F-6-22: a mate reference named in the window is still on the face after a Pull, and Apply mates on it.
F-6-24: Move to assembly on a mated part: the form names the mate, Enter moves the part and suppresses the mate.
F-6-26: Replace component by a higher part: the mated part rides up.
F-6-32: Flip in the Mate card turns a part that lies on another one. F-6-33: Flip in Edit joint keeps its place.
F-6-34: Enter on an untouched Distance card moves nothing when the part lies on the other side.
F-6-35: Fix / Float and Drag are off, with a reason, on a part of a flexible sub-assembly.
Run: Distribution/gui_evidence.py --script Test/p38_part_edit_gui_check.py --json <out>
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


def scenario(live, lane):
    run = R.Run(live, lane)
    mm = live.mm

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def fixture(doc):
        for name, size in (("HBase", (50, 40, 10)), ("HCube", (8, 8, 8)), ("HTall", (50, 40, 14))):
            obj = doc.addObject("Part::Box", name)
            obj.Length, obj.Width, obj.Height = size
            obj.Placement.Base = App.Vector(200, 0, 0)

    def bench(tag, at):
        run.fresh(tag, fixture)
        live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
        for source, name, place in (("HBase", "HB", (0, 0, 0)), ("HCube", "HC", at)):
            ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, name=name)
            lane.check(ok, "fixture: %s inserted" % name, "" if ok else reply)
            live.ex("CAD.ASSEMBLY.PLACE", target=name, position=[mm(v) for v in place])
        live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target="HB")

    def at():
        return ask(lambda doc: [round(v, 3) for v in doc.HC.Placement.Base])

    def mates():
        return ask(lambda doc: [(o.Distance.Value, bool(o.Suppressed), o.JointType, getattr(o, "FoamCADMate", "")[:60]) for o in doc.Objects if hasattr(o, "JointType")])

    def run_select(doc, label):
        import FoamGui
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.getObjectsByLabel(label)[0])

    def near(have, want):
        return all(abs(a - b) < 2e-3 for a, b in zip(have, want))

    def lying(tag):
        bench(tag, (20, 5, 10))
        ok, reply = live.ex("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident",
                            reference1="HB.Face6", reference2="HC.Face5")
        lane.check(ok and near(at(), (20, 5, 10)), "fixture %s: the cube lies on the base" % tag, (at(), "" if ok else reply))
        live.esc_to_idle()

    def done(press):
        """(undo steps before, after) of a form's Done; the first Enter on an unchanged form only asks."""
        undo0 = run.undo()
        press()
        undo1 = run.wait_undo(undo0, 8)
        if undo1 == undo0 and live.active().get("options_tool"):
            live.keys("Return", wait_ms=1500)
            undo1 = run.wait_undo(undo0, 20)
        live.esc_to_idle()
        return undo0, undo1

    def pull():
        run.select([("Asm", "HB.Face6")])
        live.open_tool("FoamCAD_Pull")
        live.set_field("distance", "7 mm")
        return done(lambda: live.commit("Done", wait_ms=3000))

    def step(key):
        live.keys(key, wait_ms=1500)
        time.sleep(1.0)

    # F-6-16
    lying("Pull")
    undo0, undo1 = pull()
    lane.check(undo1 == undo0 + 1 and near(at(), (20, 5, 17)), "F-6-16 Pull 7 in the window: one step, the cube rides up",
               {"undo": [undo0, undo1], "at": at(), "mates": mates()})
    live.ex("CAD.ASSEMBLY.SOLVE", assembly="Asm")
    lane.check(near(at(), (20, 5, 17)) and [m[:2] for m in mates()] == [(0.0, False)], "F-6-16 Solve keeps it and the mate stays active",
               (at(), mates()))
    live.shot("pull")

    def current(widget):
        def read():
            import FoamGui
            from PySide6 import QtWidgets
            box = FoamGui.getMainWindow().findChild(QtWidgets.QComboBox, widget)
            return box.currentText() if box is not None else None
        return L.on_gui(read)

    def watch():
        """([states the application left the front for], disconnect)"""
        from PySide6 import QtCore, QtWidgets
        app, lost = QtWidgets.QApplication.instance(), []

        def link(state):
            if state != QtCore.Qt.ApplicationActive:
                lost.append(str(state))
        app.applicationStateChanged.connect(link)
        return lost, lambda: app.applicationStateChanged.disconnect(link)

    def pick(widget, entry):
        """The entry of a list box; picked again only when another window took the front while the list was open."""
        for _attempt in range(20):
            lost, stop = L.on_gui(watch)
            try:
                live.ptr(action="click", widget=widget, point=[20, 8], wait_ms=500)
                live.ptr(action="click", item=entry, wait_ms=1200)
            finally:
                L.on_gui(stop)
            if current(widget) == entry or not lost:
                break
            lane.note("another window took the front while the list was open: picked again")
        lane.check(current(widget) == entry, "fixture: %s is on %s" % (widget, entry), current(widget))

    # F-6-22
    bench("Refs", (70, 5, 0))
    run.select([("HBase", "Face6")])
    live.open_tool("FoamCAD_MateReference")
    live.set_field("name", "seat")
    undo0, undo1 = done(lambda: live.commit("Done", wait_ms=2000))
    ok, reply = live.ex("CAD.ASSEMBLY.MATEREF.SET", part="HCube", name="seat", element="Face5")
    lane.check(ok and undo1 == undo0 + 1, "fixture Refs: both parts have the reference 'seat'", (undo0, undo1, reply))
    undo0, undo1 = pull()
    lane.check(undo1 == undo0 + 1, "fixture Refs: Pull 7 on the base", (undo0, undo1))
    run.select([("HC", "")])
    live.open_tool("FoamCAD_MateReferenceApply")
    undo0, undo1 = done(lambda: live.commit("Done", wait_ms=3000))
    lane.check(undo1 == undo0 + 1 and near(at()[2:], (17,)) and len(mates()) == 1,
               "F-6-22 Apply Mate References after the Pull: the cube is on the new top", (undo0, undo1, at(), mates()))

    # F-6-24
    lying("Move")
    live.ex("CAD.ASSEMBLY.CREATE", name="Sub", parent="Asm")
    label = ask(lambda doc: next(o.Label for o in doc.Objects if hasattr(o, "JointType")))

    def where():
        return ask(lambda doc: [o.Name for o in doc.HC.InList if o.TypeId == "Assembly::AssemblyObject"])
    run.select([("HC", "")])
    live.open_tool("FoamCAD_AssemblyReparent")
    said = run.panel_text()
    lane.check(label in said and "suppressed" in said, "F-6-24 the form names the mate before anything is done", said[-500:])
    live.shot("reparent")
    undo0, undo1 = done(lambda: live.keys("Return", wait_ms=2000))
    lane.check(undo1 == undo0 + 1 and "Sub" in where() and near(at(), (20, 5, 10)) and [m[1] for m in mates()] == [True],
               "F-6-24 one step: the part is in Sub, stands where it stood, its mate is suppressed", (undo0, undo1, where(), at(), mates()))
    step("Ctrl+Z")
    lane.check("Asm" in where() and [m[1] for m in mates()] == [False], "F-6-24 Ctrl+Z: back in Asm, the mate is on",
               (where(), mates()))

    # F-6-26
    lying("Replace")
    run.select([("HB", "")])
    live.open_tool("FoamCAD_AssemblyReplace")
    pick("FoamCADReplaceSource", "HTall  [%s:HTall]" % run.doc)
    live.shot("replace")
    undo0 = run.undo()
    live.ptr(action="click", widget="FoamCADCardOk", wait_ms=3000)
    undo1 = run.wait_undo(undo0, 20)
    live.esc_to_idle()
    lane.check(undo1 == undo0 + 1 and near(at(), (20, 5, 14)) and [m[1] for m in mates()] == [False],
               "F-6-26 Replace by a higher part: one step, the cube rides up, the mate is on", (undo0, undo1, at(), mates()))

    # F-6-34
    def enter(widget, text):
        live.ptr(action="click", widget=widget, point=[20, 8], wait_ms=200)
        live.keys("Ctrl+A", widget=widget, wait_ms=100)
        live.typ(text, widget=widget, wait_ms=300)

    def under():
        """(centre, outward normal) of the cube's faces 1 (side) and 5 (bottom) in the assembly."""
        def read(doc):
            faces = [doc.HC.getSubObject(name) for name in ("Face1", "Face5")]
            return [([round(v, 3) for v in f.CenterOfMass], [round(v, 3) + 0.0 for v in f.normalAt(0, 0)]) for f in faces]
        return ask(read)

    def shown():
        import FoamGui
        from PySide6 import QtWidgets
        window = FoamGui.getMainWindow()
        box = window.findChild(QtWidgets.QDoubleSpinBox, "FoamCADMateDistance")
        return None if box is None else box.value()

    def card(typed=None, flip=False):
        live.esc_to_idle()
        live.tree_select("Asm")
        live.open_tool("FoamCAD_AssemblyMate", wait_ms=1500)
        enter("FoamCADMateRef1", "HB.Face2")
        enter("FoamCADMateRef2", "HC.Face1")
        pick("FoamCADMateType", "Distance")
        if flip:
            live.ptr(action="click", widget="FoamCADMateFlip", point=[8, 8], wait_ms=300)
        if typed:
            enter("FoamCADMateDistance", typed)
        value, undo0 = L.on_gui(shown), run.undo()
        live.keys("Return", wait_ms=1500)
        undo1 = run.wait_undo(undo0, 12)
        live.esc_to_idle()
        return value, undo1 - undo0

    for label, x in (("inside", 20), ("outside", 80)):
        bench("Card" + label, (x, 5, 10))
        value, steps = card()
        lane.check(steps == 1 and abs((value or 0) - 30) < 1e-3 and near(at(), (x, 5, 10)),
                   "F-6-34 untouched Distance, part %s: one step, nothing moves" % label, (value, steps, at(), mates()))
    bench("Typed", (80, 5, 10))
    value, steps = card("12")
    lane.check(steps == 1 and abs(value - 12) < 1e-3 and near([abs(at()[0] - 50)], [12]),
               "F-6-34 a typed 12 is held", (value, steps, at(), mates()))

    # F-6-32
    lying("Flip")
    (side, _way), _low = under()
    value, steps = card("5", flip=True)
    (now, way), (low, down) = under()
    lane.check(steps == 1 and way == [1, 0, 0] and near([abs(now[0] - 50), now[1]], [5, side[1]]) and near(low[2:], (10,))
               and down == [0, 0, -1], "F-6-32 Mate card, Distance 5 with Flip: the lying cube turns and stays on the base",
               (steps, side, now, way, low, down))

    # F-6-33
    bench("FlipEdit", (20, 5, 40))
    ok, reply = live.ex("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1="HB.Face6",
                        reference2="HC.Face5", distance=mm(12))
    label = ask(lambda doc: next(o.Label for o in doc.Objects if hasattr(o, "JointType")))
    _side, (was, _down) = under()
    ask(lambda doc: run_select(doc, label))
    live.open_tool("FoamCAD_AssemblyJointEdit")

    def flip_box():
        import FoamGui
        from PySide6 import QtCore, QtWidgets
        window = FoamGui.getMainWindow()
        dialog = next((d for d in window.findChildren(QtWidgets.QDialog, "FoamCADAssemblyJointCard") if d.isVisible()), None)
        if dialog is None:
            return None
        spot = dialog._foamcad_fields["flip"].mapTo(dialog, QtCore.QPoint(8, dialog._foamcad_fields["flip"].height() // 2))
        return [spot.x(), spot.y()]
    spot = L.on_gui(flip_box)
    if lane.check(spot is not None, "fixture FlipEdit: the card of the joint is open", (ok, reply)):
        live.ptr(action="click", widget="FoamCADAssemblyJointCard", point=spot, wait_ms=400)
        live.shot("flip-edit")
        undo0 = run.undo()
        live.keys("Return", wait_ms=2000)
        undo1 = run.wait_undo(undo0, 20)
        live.esc_to_idle()
        _side, (now, up) = under()
        lane.check(undo1 == undo0 + 1 and up == [0, 0, 1] and near(now[:2], was[:2]) and near([abs(now[2] - 10)], [12]),
                   "F-6-33 Edit joint, Flip only: turned over at the same place along the face", (undo0, undo1, was, now, up))

    # F-6-13
    run.fresh("Rigid", fixture)
    for owner, parts in (("Sub", (("HBase", "HB"), ("HCube", "HC"))), ("Top", (("HTall", "HW"), ("Sub", "Occ")))):
        live.ex("CAD.ASSEMBLY.CREATE", name=owner)
        for source, name in parts:
            ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly=owner, source=source, name=name)
            lane.check(ok, "fixture: %s inserted" % name, "" if ok else reply)
        if owner == "Sub":
            live.ex("CAD.ASSEMBLY.MATE.CREATE", assembly="Sub", mate_type="Distance", reference1="HB.Face6",
                    reference2="HC.Face5", distance=mm(2))

    def count():
        return ask(lambda doc: (bool(doc.Occ.Rigid), sum(hasattr(o, "JointType") for o in doc.Objects)))

    def toggle():
        run.select([("Occ", "")])
        undo0 = run.undo()
        live.open_tool("FoamCAD_AssemblyFlexible", wait_ms=2000)
        run.wait_undo(undo0, 15)
        return count()
    seen = [count(), toggle()]
    for key in ("Ctrl+Z", "Ctrl+Y", "Ctrl+Z", "Ctrl+Y"):
        step(key)
        seen.append(count())
    seen.append(toggle())
    for key in ("Ctrl+Z", "Ctrl+Y", "Ctrl+Z"):
        step(key)
        seen.append(count())
    rigid, flexible = (True, 1), (False, 2)
    lane.check(seen == [rigid, flexible, rigid, flexible, rigid, flexible, rigid, flexible, rigid, flexible],
               "F-6-13 Flexible, Rigid and their undo and redo: one copy of the joint while flexible, none while rigid", seen)

    # F-6-35
    run.fresh("Flex", fixture)
    for owner, parts in (("Sub", (("HBase", "HB"), ("HCube", "HC"))), ("Top", (("HCube", "HW"), ("Sub", "Occ")))):
        live.ex("CAD.ASSEMBLY.CREATE", name=owner)
        for source, name in parts:
            ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly=owner, source=source, name=name)
            lane.check(ok, "fixture: %s inserted" % name, "" if ok else reply)
    ok, reply = live.ex("CAD.ASSEMBLY.FLEXIBLE", assembly="Top", target="Occ", flexible=True)
    lane.check(ok, "fixture: flexible", "" if ok else reply)

    def offered(pick):
        run.select([pick])

        def read():
            import FoamGui
            from PySide6 import QtWidgets
            from Gui import ribbon
            out = {}
            for name in ("FoamCAD_AssemblyGround", "FoamCAD_AssemblyDrag"):
                buttons = [b.isEnabled() for b in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractButton,
                                                                                     "FoamCADRibbon_" + name)]
                out[name] = (ribbon.action_availability(name), buttons)
            return out
        time.sleep(1.5)
        out = L.on_gui(read)
        live.tab("Assembly")
        entries, _reply = live.open_menu("FoamCADRibbon_FoamCAD_DirectMoveComponent", want="Drag component…")
        entry = live.entry(entries, "Drag component…")
        live.keys("Escape", wait_ms=300)
        out["FoamCAD_AssemblyDrag"][1].append(None if entry is None else entry.get("enabled"))  # Drag is in the menu of Move
        return out

    member = ask(lambda doc: next(o.Name for o in doc.Occ.Group if o.TypeId == "App::Link"))
    for label, pick in (("tree", (member, "")), ("view", ("Top", "Occ.%s.Face6" % member))):
        got = offered(pick)
        lane.check(all(not state[0] and "flexible sub-assembly Occ" in state[1] and not any(buttons)
                       and buttons for state, buttons in got.values()),
                   "F-6-35 a part of a flexible sub-assembly (%s): both off, with the reason" % label, got)
    got = offered(("HW", ""))
    lane.check(all(state[0] and all(buttons) for state, buttons in got.values()), "F-6-35 a part of the top assembly: both on", got)
    live.esc_to_idle()
    run.close_doc()


L.run(scenario, "p38_part_edit_gui_check", timeout=900)
