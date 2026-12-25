# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: a Distance mate on a picked vertex, and from a planar face to a cylinder (PLAN-037 d3).

BUG-4963: face to vertex and vertex to vertex gave "internal error". BUG-4965: face to cylinder was refused at every
value. Each pair is picked by clicks in the view; the card offers the gap that is there, previews, takes a typed value,
Esc makes nothing, Enter makes one undo step and one Undo takes it back.
Run: Distribution/gui_evidence.py --script Test/bug4963_vertex_mate_gui_check.py --json <out>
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

V = App.Vector
CORNER = (45, -5, 30)  # of the free box, towards the camera
#: label: (first click, second click, what the second reference is called, the gap there, how the gap is read)
PAIRS = {
    "face to vertex": ((5, 5, 10), CORNER, "Vertex", 20.0),
    "vertex to vertex": ((20, 0, 10), CORNER, "Vertex", V(25, -5, 20).Length),
    "face to cylinder": ((5, 5, 10), (25 + 4 * 0.5 ** 0.5, 35, 40 + 4 * 0.5 ** 0.5), "Face", 26.0),
}


def scenario(live, lane):
    run = R.Run(live, lane)

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def fixture(doc):
        for name, kind, size in (("Base", "Part::Box", {"Length": 20, "Width": 20, "Height": 10}),
                                 ("Block", "Part::Box", {"Length": 15, "Width": 15, "Height": 8}),
                                 ("Rod", "Part::Cylinder", {"Radius": 4, "Height": 20})):
            obj = doc.addObject(kind, name)
            for key, value in size.items():
                setattr(obj, key, value)
            obj.Visibility = False
    run.fresh("Vertex", fixture)
    ok, reply = live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
    lane.check(ok, "fixture: assembly made", "" if ok else reply)
    for source, name in (("Base", "LA"), ("Block", "LB"), ("Rod", "LC")):
        ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, name=name)
        lane.check(ok, "fixture: %s inserted" % name, "" if ok else reply)
    live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target="LA")

    def place(doc):
        doc.LB.Placement = App.Placement(V(30, -5, 30), App.Rotation())
        doc.LC.Placement = App.Placement(V(25, 45, 40), App.Rotation(V(1, 0, 0), 90))  # clear of the card
        doc.recompute()
    ask(place)

    def gap(label):
        def read(doc):
            corner = doc.LB.Placement.multVec(V(15, 0, 0))  # CORNER
            if label == "face to vertex":
                return corner.z - 10
            if label == "vertex to vertex":
                return (corner - V(20, 0, 10)).Length
            return doc.LC.Placement.Base.z - 10 - 4
        return ask(read)

    def pose():
        return ask(lambda doc: [round(v, 6) for name in ("LB", "LC") for v in doc.getObject(name).Placement.toMatrix().A])

    def joints():
        return ask(lambda doc: len([o for o in doc.Objects if hasattr(o, "JointType")]))

    def look():
        """(type, distance, reference texts, status, whether a preview is shown) of the card, None when closed."""
        def read():
            import FoamGui
            from Gui import preview
            from PySide6 import QtWidgets
            for card in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog, "FoamCADAssemblyMateCard"):
                if card.isVisible():
                    return {"type": card.findChild(QtWidgets.QComboBox, "FoamCADMateType").currentData(),
                            "distance": card.findChild(QtWidgets.QDoubleSpinBox, "FoamCADMateDistance").value(),
                            "refs": [card.findChild(QtWidgets.QLineEdit, "FoamCADMateRef%d" % i).text() for i in (1, 2)],
                            "status": card.findChild(QtWidgets.QLabel, "FoamCADMateStatus").text(),
                            "preview": preview._OVERLAY[0] is not None}
            return None
        return L.on_gui(read)

    def wait(test, seconds=12):
        end = time.monotonic() + seconds
        got = look()
        while time.monotonic() < end and not (got and test(got)):
            time.sleep(0.2)
            got = look()
        return got

    def card(first, second):
        """A fresh card with both references clicked in the view and the type Distance chosen."""
        live.esc_to_idle()
        live.tree_select("Asm")
        live.open_tool("FoamCAD_AssemblyMate", wait_ms=1500)
        for _attempt in range(4):
            reply, err = live.c.tool("view_set", camera="iso", fit="all")
            if err:
                raise RuntimeError("view_set: %s" % (reply,))
            for number, point in enumerate((first, second)):
                if not (look() or {"refs": ["", ""]})["refs"][number]:
                    live.ptr(action="click", point=list(point), wait_ms=700)
            wait(lambda g: all(g["refs"]), 3)
            live.ptr(action="click", widget="FoamCADMateType", point=[20, 8], wait_ms=500)
            live.ptr(action="click", item="Distance", wait_ms=700)
            got = look()
            if got and got["type"] == "Distance":
                break
            lane.note("the list closed before the pick (another window took the front?): once more %s" % (got,))
        return wait(lambda g: g["preview"] or g["status"])

    def type_in(text):
        live.ptr(action="click", widget="FoamCADMateDistance", point=[20, 8], wait_ms=200)
        live.keys("Ctrl+A", widget="FoamCADMateDistance", wait_ms=100)
        live.typ(text, widget="FoamCADMateDistance", wait_ms=700)
        return wait(lambda g: g["preview"] or g["status"])

    for label, (first, second, kind, here) in PAIRS.items():
        try:
            start, count = pose(), joints()
            lane.check(abs(gap(label) - here) < 1e-6, label + ": fixture", gap(label))
            got = card(first, second)
            lane.check(got and "Vertex" in got["refs"][1] if kind == "Vertex" else got and "Face" in got["refs"][1],
                       label + ": the clicks give the references", got)
            lane.check(got and abs(got["distance"] - here) < 1e-3, label + ": the card offers the gap that is there", got)
            lane.check(got and got["preview"] and not got["status"], label + ": previews without an error", got)
            got = type_in("5")
            live.shot(label.replace(" ", "-"))
            lane.check(got and got["preview"] and not got["status"] and got["distance"] == 5, label + ": 5 typed previews", got)
            undo0 = run.undo()
            live.keys("Escape", wait_ms=800)
            live.esc_to_idle()
            lane.check(look() is None and run.undo() == undo0 and pose() == start and joints() == count,
                       label + ": Esc closes the card and changes nothing", (undo0, run.undo()))
            for value, want in (("5", 5.0), (None, here)):
                what = "5 typed, Enter" if value else "Done at the offered value"
                got = card(first, second)
                if value:
                    type_in(value)
                undo0 = run.undo()
                if value:
                    live.keys("Return", widget="FoamCADMateDistance", wait_ms=1500)
                else:
                    live.ptr(action="click", widget="FoamCADCardOk", wait_ms=1500)
                undo1 = run.wait_undo(undo0, 12)
                now = gap(label)
                lane.check(undo1 == undo0 + 1 and joints() == count + 1 and abs(now - want) < 1e-3, label + ": %s: one step, held" % what,
                           (undo0, undo1, now, look()))
                if not value:
                    lane.check(max(abs(a - b) for a, b in zip(start, pose())) < 2e-3, label + ": the part did not move")
                if undo1 > undo0:
                    live.esc_to_idle()
                    L.on_gui(lambda: __import__("FoamGui").runCommand("Std_Undo"))
                    time.sleep(1)
                lane.check(pose() == start and joints() == count and run.undo() == undo0, label + ": one Undo takes it back",
                           (run.undo(), joints()))
        except Exception as exc:  # noqa: BLE001 - one pair must not hide the next
            lane.check(False, label + " ran", repr(exc)[:400])
    live.esc_to_idle()
    run.close_doc()


L.run(scenario, "bug4963_vertex_mate_gui_check", timeout=400)
