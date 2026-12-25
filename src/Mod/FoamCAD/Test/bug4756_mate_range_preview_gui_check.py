# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: mates with a range, and previews that leave the window free (PLAN-037 d2).

BUG-4757: a Distance mate with Travel min 5 and max 20 is made from the card.
BUG-4756: an Angle mate with Angle min 0 and max 90 asks for its hinge axes and is made from the card.
BUG-4777: the Mate card's and the Defeature panel's previews run beside the window (a late answer never replaces a
newer one), so the window answers while they are worked out.
BUG-4935: a distance the user typed stays when the references are swapped (their inference answers again). Another
program's window coming to the front closes an open list, as in every program: the check then picks the type again.
Run: Distribution/gui_evidence.py --script Test/bug4756_mate_range_preview_gui_check.py --json <out>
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

REVOLUTE = "Revolute"


def edge_at(shape, x, z):
    """The edge along Y at (x, z)."""
    for number, edge in enumerate(shape.Edges, 1):
        ends = [v.Point for v in edge.Vertexes]
        if len(ends) == 2 and all(abs(p.x - x) < 1e-6 and abs(p.z - z) < 1e-6 for p in ends):
            return "Edge%d" % number
    raise RuntimeError("no edge at %s, %s" % (x, z))


def plate(doc, name, holes):
    import Part
    shape = Part.makeBox(100, 100, 5)
    cut = [Part.makeCylinder(1 + (i % 3), 5, App.Vector(6 + 11 * (i % 9), 6 + 11 * (i // 9), 0)) for i in range(holes)]
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape.cut(Part.Compound(cut)) if cut else shape
    return obj


def scenario(live, lane):
    run = R.Run(live, lane)
    mm = live.mm

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def case(label, fn):
        try:
            live.esc_to_idle()
            fn()
        except Exception as exc:  # noqa: BLE001 - one case must not hide the next
            lane.check(False, "%s ran" % label, repr(exc)[:400])
        live.shot(label)

    def hinge_fixture(doc):
        for name, height in (("HBase", 10), ("HLid", 2)):
            obj = doc.addObject("Part::Box", name)
            obj.Length = obj.Width = 20
            obj.Height = height
            obj.Placement.Base = App.Vector(200, 0, 0)

    def assemble(sources, at):
        live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
        for number, (source, name) in enumerate(sources):
            ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, name=name)
            lane.check(ok, "fixture: %s inserted" % name, "" if ok else reply)
            live.ex("CAD.ASSEMBLY.PLACE", target=name, position=[mm(v) for v in at[number]])
        ok, reply = live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target=sources[0][1])
        lane.check(ok, "fixture: the first part is fixed", "" if ok else reply)

    def enter(widget, text):
        live.ptr(action="click", widget=widget, point=[20, 8], wait_ms=200)
        live.keys("Ctrl+A", widget=widget, wait_ms=100)
        live.typ(text, widget=widget, wait_ms=300)

    def card(kind, refs):
        live.tree_select("Asm")
        live.open_tool("FoamCAD_AssemblyMate", wait_ms=1500)
        for number, ref in enumerate(refs, 1):
            enter("FoamCADMateRef%d" % number, ref)
        choose(kind)

    def choose(kind):
        """Pick the mate type. Only while another window took the front (which closes the list) is it picked again."""
        def watch():
            from PySide6 import QtCore, QtWidgets
            app = QtWidgets.QApplication.instance()
            lost = []
            link = app.applicationStateChanged.connect(
                lambda now: lost.append(1) if now != QtCore.Qt.ApplicationState.ApplicationActive else None)
            return lost, lambda: app.applicationStateChanged.disconnect(link)
        for _attempt in range(6):
            lost, stop = L.on_gui(watch)
            try:
                live.ptr(action="click", widget="FoamCADMateType", point=[20, 8], wait_ms=400)
                live.ptr(action="click", item=kind, wait_ms=900)
            finally:
                L.on_gui(stop)
            now = text("FoamCADMateType")
            if now == kind or not lost:
                break
            lane.note("another window took the front while the type list was open: picked again")
        lane.check(now == kind, "BUG-4935: the type picked is the card's type", now)

    def text(name):
        def read(_doc):
            import FoamGui
            from PySide6 import QtWidgets
            for kind in (QtWidgets.QLabel, QtWidgets.QLineEdit, QtWidgets.QDoubleSpinBox):
                found = [w for w in FoamGui.getMainWindow().findChildren(kind, name) if w.isVisible()]
                if found:
                    return found[-1].text()
            found = [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QComboBox, name) if w.isVisible()]
            if found:
                return found[-1].currentText()
            return None
        return ask(read)

    def commit(key=None):
        undo0 = run.undo()
        if key:
            live.keys(key, wait_ms=1500)
        else:
            live.ptr(action="click", widget="FoamCADCardOk", wait_ms=1500)
        undo1 = run.wait_undo(undo0, 12)
        said = text("FoamCADMateStatus")
        live.esc_to_idle()
        live.keys("Escape", wait_ms=500) if "FoamCADAssemblyMateCard" in str(live.ui().get("dialogs")) else None
        return undo0, undo1, said

    def distance():
        run.fresh("Range", hinge_fixture)
        assemble((("HBase", "HB"), ("HLid", "HL")), ((0, 0, 0), (0, 0, 60)))
        card("Distance", ("Asm.HB.Face6", "Asm.HL.Face5"))
        enter("FoamCADMate_length_min", "5")
        enter("FoamCADMate_length_max", "20")
        time.sleep(3)
        said = text("FoamCADMateStatus")
        lane.check("not" not in str(said), "BUG-4757: the range is not refused in the preview", said)
        live.shot("distance-card")
        undo0, undo1, said = commit()
        gap = ask(lambda doc: round(doc.HL.Placement.Base.z - 10 - doc.HB.Placement.Base.z, 4))
        lane.check(undo1 == undo0 + 1 and 5 - 1e-4 <= gap <= 20 + 1e-4, "BUG-4757: Distance 5 to 20 is made",
                   {"undo": [undo0, undo1], "gap": gap, "said": said})
        ask(lambda doc: doc.undo())
        lane.check(ask(lambda doc: round(doc.HL.Placement.Base.z, 3)) == 60, "BUG-4757: one Undo takes it back")

    def typed_distance():
        run.fresh("Typed", hinge_fixture)
        assemble((("HBase", "HB"), ("HLid", "HL")), ((0, 0, 0), (0, 0, 60)))
        card("Distance", ("Asm.HB.Face6", "Asm.HL.Face5"))
        enter("FoamCADMateDistance", "12")
        live.ptr(action="click", widget="FoamCADAssemblyMateCard", item="Swap references", wait_ms=3000)
        lane.check(text("FoamCADMateType") == "Distance" and str(text("FoamCADMateDistance")).startswith("12"),
                   "BUG-4935: a typed distance stays when the references are swapped", text("FoamCADMateDistance"))
        undo0, undo1, said = commit()
        gap = ask(lambda doc: round(abs(doc.HL.Placement.Base.z - doc.HB.Placement.Base.z - 10), 4))
        lane.check(undo1 == undo0 + 1 and gap == 12, "BUG-4935: the mate is made at the typed distance",
                   {"undo": [undo0, undo1], "gap": gap, "said": said})
        ask(lambda doc: doc.undo())
        lane.check(ask(lambda doc: round(doc.HL.Placement.Base.z, 3)) == 60, "BUG-4935: one Undo takes it back")

    def angle():
        run.fresh("Hinge", hinge_fixture)
        assemble((("HBase", "HB"), ("HLid", "HL")), ((0, 0, 0), (0, 0, 10)))
        axes = ask(lambda doc: ("Asm.HB." + edge_at(doc.HBase.Shape.copy().translated(App.Vector(-200, 0, 0)), 0, 10),
                                "Asm.HL." + edge_at(doc.HLid.Shape.copy().translated(App.Vector(-200, 0, 0)), 0, 0)))
        card("Angle", ("Asm.HB.Face6", "Asm.HL.Face5"))
        enter("FoamCADMate_angle_min", "0")
        enter("FoamCADMate_angle_max", "90")
        time.sleep(1)
        rows = [text("FoamCADMateRef3"), text("FoamCADMateRef4")]
        live.shot("angle-card")
        if not lane.check(rows == ["", ""], "BUG-4756: the card asks for the two hinge axes", rows):
            commit()
            return
        enter("FoamCADMateRef3", axes[0])
        enter("FoamCADMateRef4", axes[1])
        time.sleep(3)
        said = text("FoamCADMateStatus")
        lane.check("not" not in str(said), "BUG-4756: the range is not refused in the preview", said)
        undo0, undo1, said = commit("Return")
        kinds = ask(lambda doc: [str(o.JointType) for o in doc.Objects if hasattr(o, "JointType")])
        lane.check(undo1 == undo0 + 1 and REVOLUTE in kinds, "BUG-4756: Angle 0 to 90 is made with Enter",
                   {"undo": [undo0, undo1], "joints": kinds, "said": said})
        card("Angle", ("Asm.HB.Face6", "Asm.HL.Face5"))
        lane.check([text("FoamCADMateRef3"), text("FoamCADMateRef4")] == [None, None],
                   "BUG-4756: without limits the card asks for two references")
        undo0 = run.undo()
        live.keys("Escape", wait_ms=800)
        live.esc_to_idle()
        lane.check(run.undo() == undo0, "BUG-4756: Esc makes nothing")

    def spy(command):
        """Record each preview asked for *command*: the status its call returned and how long it held the window."""
        def put():
            from Gui import commands, preview
            seen, shown = [], preview.show

            def show(command_id, params, *more, **kw):
                start = time.perf_counter()
                result = shown(command_id, params, *more, **kw)
                if command_id == command:
                    seen.append((getattr(getattr(result, "status", None), "value", None),
                                 round(time.perf_counter() - start, 3)))
                return result
            preview.show = show
            return seen, lambda: setattr(preview, "show", shown)
        return L.on_gui(put)

    def big_mate():
        run.fresh("Large", lambda doc: plate(doc, "Plate", 81))
        names = [("Plate", "P%d" % i) for i in range(8)]
        assemble(names, [(0, 0, 40 * i) for i in range(8)])
        faces = ask(lambda doc: ["Face%d" % (1 + next(i for i, f in enumerate(doc.Plate.Shape.Faces)
                                                      if abs(f.CenterOfMass.z - z) < 1e-6)) for z in (5, 0)])
        card("Distance", ("Asm.P0." + faces[0], "Asm.P1." + faces[1]))
        time.sleep(3)
        seen, undo_spy = spy("CAD.ASSEMBLY.MATE.CREATE")
        try:
            for value in ("30", "31", "12"):
                enter("FoamCADMateDistance", value)
                live.keys("Tab", wait_ms=400)
            time.sleep(8)
        finally:
            L.on_gui(undo_spy)
        lane.check(seen and all(status == "RUNNING" for status, _s in seen),
                   "BUG-4777: the Mate preview runs beside the window", seen)
        undo0, undo1, said = commit()
        gap = ask(lambda doc: round(abs(doc.P1.Placement.Base.z - doc.P0.Placement.Base.z) - 5, 3))
        lane.check(undo1 == undo0 + 1 and gap == 12, "BUG-4777: the last value typed is the one made",
                   {"undo": [undo0, undo1], "gap": gap, "said": said})

    def defeature():
        run.fresh("Holes", lambda doc: plate(doc, "Plate", 81))  # 27 each of 2, 4 and 6 mm
        live.tree_select("Plate")
        seen, undo_spy = spy("PREP.DEFEATURE.RULE")
        try:
            live.open_tool("FoamCAD_DefeatureRule", wait_ms=1500)
            live.tree_select("Plate")  # opening the panel may drop the pick
            time.sleep(1)

            def panel(_doc, value=None, press=None):
                import FoamGui
                from PySide6 import QtWidgets
                dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADDefeatureRule")
                if value is not None:
                    dock._foamcad_holes_on.setChecked(True)
                    dock._foamcad_hole_diameter.setValue(value)
                if press:
                    next(b for b in dock.findChildren(QtWidgets.QPushButton) if b.text() == press).click()
                return dock._foamcad_count.text(), dock._foamcad_status.text(), dock._foamcad_apply.isEnabled()
            for value in (7.0, 3.0, 5.0):
                ask(lambda doc, v=value: panel(doc, v))
                time.sleep(0.45)  # each count is asked for before the next value
            end = time.monotonic() + 20
            while time.monotonic() < end and " 54 of" not in ask(panel)[0]:
                time.sleep(0.5)
            time.sleep(2)
            state = ask(panel)
            lane.check(" 54 of" in state[0], "BUG-4777: the count is that of the last value (5 mm: 54 holes)", state)
            ask(lambda doc: panel(doc, press="Preview"))
            start = time.monotonic()
            while time.monotonic() < start + 60 and not ask(panel)[2]:
                time.sleep(0.5)
            state = ask(panel) + ("after %.0f s" % (time.monotonic() - start),)
            lane.check(state[2] and "54" in state[1], "BUG-4777: Preview lists the 54 faces and Apply is on", state)
        finally:
            L.on_gui(undo_spy)
        lane.check(len(seen) >= 3 and all(status == "RUNNING" for status, _s in seen),
                   "BUG-4777: the Defeature previews run beside the window", seen)

    try:
        for label, fn in (("distance", distance), ("typed-distance", typed_distance), ("angle", angle), ("mate-large", big_mate),
                          ("defeature", defeature)):
            case(label, fn)
    finally:
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "bug4756_mate_range_preview_gui_check", timeout=600)
