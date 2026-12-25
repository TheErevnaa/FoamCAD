# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4816: two read-only computations on heavy bodies leave the window answering.

A. Assembly interference: a click on an interfering row shows the clash volume in red. The window answers while it
   is computed; a row picked meanwhile wins; Close while it runs leaves no ghost and no error.
B. Proximity Hints: the card opens at once and its Largest gap follows when the gaps are measured (same value as
   before); a value typed meanwhile stays; Esc while measuring closes the card and changes nothing; Enter
   on the measured value commits one undo step. Small bodies show their value at once.

Run: python Distribution/gui_evidence.py --script Test/bug4816_heavy_reads_gui_check.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamGui as Gui  # noqa: E402
import _qt_live  # noqa: E402
import p24_live as L  # noqa: E402
from PySide6 import QtCore, QtWidgets  # noqa: E402

CARD, TABLE, SUMMARY = "FoamCADAssemblyInterferenceCard", "FoamCADInterferenceTable", "FoamCADInterferenceSummary"
LIMIT = 0.8  # s the window may go without an answer; the computations here take 2 s and more


def plate(n, z, turn, tilt=0.0):
    """A plate with n x n holes: the common volume and the distance of two of them take seconds."""
    def make(Part, V):
        shape, pitch = Part.makeBox(200, 200, 10), 200.0 / n
        shape = shape.cut(Part.makeCompound([Part.makeCylinder(pitch * .3, 12, V((i + .5) * pitch, (j + .5) * pitch, -1))
                                             for i in range(n) for j in range(n)]))
        shape.rotate(V(100, 100, 5), V(tilt, 1.5 * tilt, 1), turn)
        shape.translate(V(0, 0, z))
        return shape.Solids[0]
    return make


def find(name):
    for top in _qt_live.top_level_widgets():
        for widget in [top] + top.findChildren(QtWidgets.QWidget, name):
            if widget.objectName() == name and widget.isVisible():
                return widget
    return None


def wait_for(read, seconds, step=0.1):
    end = time.time() + seconds
    while True:
        value = read()
        if value or time.time() > end:
            return value
        time.sleep(step)


class Beat:
    """The longest time the GUI thread went without running a 20 ms timer."""

    def __enter__(self):
        def start():
            self.last, self.longest = time.perf_counter(), 0.0
            self.timer = QtCore.QTimer(Gui.getMainWindow())
            self.timer.timeout.connect(self.tick)
            self.timer.start(20)
        L.on_gui(start)
        return self

    def tick(self):
        now = time.perf_counter()
        self.longest, self.last = max(self.longest, now - self.last), now

    def __exit__(self, *_exc):
        L.on_gui(lambda: (self.tick(), self.timer.stop(), self.timer.deleteLater()), timeout=120)


def interference(live, lane):
    live.feature("PlateA", plate(20, 0, 0))
    live.feature("PlateB", plate(20, 6, 3))
    live.feature("Block", lambda Part, V: Part.makeBox(8, 8, 20, V(-4, -4, -5)))
    ok, reply = live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
    asm = live.gui(lambda d: d.findObjects("Assembly::AssemblyObject")[0].Name)
    for part in ("PlateA", "PlateB", "Block"):
        ok, reply = live.ex("CAD.ASSEMBLY.INSERT", assembly=asm, source=part, name="L" + part,
                            position=[live.mm(0), live.mm(0), live.mm(6 if part == "PlateB" else 0)])
        lane.check(ok, "inserted " + part, reply)
    live.esc_to_idle()
    live.select(asm)
    undo0 = live.undo() or 0
    live.open_tool("FoamCAD_AssemblyInterference")
    if not lane.check(wait_for(lambda: L.on_gui(lambda: find(CARD) is not None), 10), "the interference card opens"):
        return
    live.ptr(action="click", widget=CARD, item="Check", wait_ms=1500)

    def rows():
        def read():
            table = find(TABLE)
            return {table.item(r, 0).text(): (table.item(r, 1).text(), r) for r in range(table.rowCount())}
        return L.on_gui(read, timeout=180)

    found = wait_for(rows, 120, 0.5)
    lane.note("rows %s" % found)
    heavy = next((r for t, (s, r) in found.items() if "PlateA" in t and "PlateB" in t and s == "INTERFERES"), None)
    light = next((r for t, (s, r) in found.items() if "PlateA" in t and "Block" in t and s == "INTERFERES"), None)
    if not lane.check(None not in (heavy, light), "two rows interfere", found):
        return

    def summary():
        return L.on_gui(lambda: find(SUMMARY).text() if find(SUMMARY) else "", timeout=120)

    def ghosts():
        from pivy import coin

        def count():
            search = coin.SoSearchAction()
            search.setType(coin.SoMaterial.getClassTypeId())
            search.setInterest(coin.SoSearchAction.ALL)
            search.setSearchingAll(True)
            search.apply(Gui.getDocument(live.made["document"]).activeView().getSceneGraph())
            paths, total = search.getPaths(), 0
            for i in range(paths.getLength()):
                rgb = paths[i].getTail().diffuseColor
                if rgb.getNum() and [round(v, 2) for v in rgb[0].getValue()] == [1.0, 0.15, 0.1]:
                    total += 1
            return total
        return L.on_gui(count, timeout=120)

    def click(row):
        def centre():
            table = find(TABLE)
            table.scrollToItem(table.item(row, 0))
            view = table.viewport()
            point = view.mapTo(table, table.visualItemRect(table.item(row, 0)).center())
            return [point.x(), point.y()]
        return live.ptr(action="click", widget=TABLE, point=L.on_gui(centre), wait_ms=300)

    plain = ghosts()
    start = time.time()
    with Beat() as beat:
        click(heavy)
        shown = wait_for(lambda: summary().startswith("Red:"), 90)
    lane.note("clash volume after %.2f s, longest pause %.2f s" % (time.time() - start, beat.longest))
    from Gui.scene_fx import offthread
    lane.note("off the GUI thread (key, s there, s to show it): %s" % offthread.TIMINGS[-1:])
    text = summary()
    lane.check(shown and "PlateA" in text and "PlateB" in text, "the heavy row shows its red volume", text)
    lane.check(ghosts() > plain, "the red solid is in the view", (plain, ghosts()))
    lane.check(beat.longest < LIMIT, "the window answers while the clash volume is computed", "%.2f s" % beat.longest)
    live.shot("clash")

    click(light)
    wait_for(lambda: "Block" in summary(), 30)
    lane.check("Block" in summary(), "the light row shows its own volume", summary())
    click(heavy)
    click(light)  # while the heavy one may still be computed
    wait_for(lambda: "Block" in summary(), 30)
    time.sleep(8)  # longer than the heavy volume takes
    lane.check("Block" in summary(), "a row picked meanwhile keeps its own volume", summary())
    click(heavy)
    live.ptr(action="click", widget=CARD, item="Close", wait_ms=800)
    time.sleep(8)
    lane.check(L.on_gui(lambda: find(CARD) is None), "Close while it runs closes the card")
    lane.check(ghosts() == plain, "no red solid stays behind", (plain, ghosts()))
    lane.check((live.undo() or 0) == undo0, "nothing entered the document", (undo0, live.undo()))
    live.esc_to_idle()


def top_face(d):
    heights = [face.CenterOfMass.z for face in d.FewA.Shape.Faces]
    return 1 + heights.index(max(heights))


def proximity(live, lane):
    live.feature("GapA", plate(20, 100, 0))
    live.feature("GapB", plate(20, 114, 3, tilt=0.02))
    live.feature("FewA", plate(3, 200, 0))  # few faces: CFD.PROXIMITY_HINTS itself compares every face pair
    live.feature("FewB", plate(3, 214, 3, tilt=0.02))
    live.feature("SmallA", lambda Part, V: Part.makeBox(20, 20, 5, V(0, 300, 0)))
    live.feature("SmallB", lambda Part, V: Part.makeBox(20, 20, 5, V(0, 300, 6)))
    top = live.gui(top_face)
    ok, reply = live.ex("SEM.SURFACE.CREATE", name="Top", role="wall", members=["FewA.Face%d" % top])
    lane.check(ok, "a region on the face at the gap, for the hint", reply)
    width = live.gui(lambda d: d.GapA.Shape.BoundBox.united(d.GapB.Shape.BoundBox).DiagonalLength)
    field = lambda: float(str((live.field("max_gap") or {}).get("value") or "nan").split()[0])  # noqa: E731
    settled = lambda: abs(field() - 1.25 * 3.745) < 0.02  # noqa: E731 - a quarter above the measured gap

    def opened(*bodies):
        live.esc_to_idle()
        live.select(*bodies)
        live.open_tool("FoamCAD_ProximityHints", wait_ms=500)
        return wait_for(lambda: live.field("max_gap") is not None, 60)

    undo0 = live.undo() or 0
    lane.check(opened("SmallA", "SmallB") and abs(field() - 1.25) < 1e-3, "small bodies: 1.25 mm for their 1 mm gap",
               field())
    start = time.time()
    with Beat() as beat:
        shown = opened("GapA", "GapB")
        first, at = field(), time.time() - start
        done = wait_for(settled, 90)
    lane.note("card after %.2f s with %.4g (diagonal/50 = %.4g); value after %.2f s; longest pause %.2f s"
              % (at, first, width / 50, time.time() - start, beat.longest))
    lane.check(shown and done, "heavy bodies: Largest gap becomes a quarter above the 3.745 mm gap", field())
    lane.check(beat.longest < LIMIT, "the window answers while the gaps are measured", "%.2f s" % beat.longest)
    live.shot("proximity")

    opened("GapA", "GapB")
    live.set_field("max_gap", "7")
    time.sleep(10)
    lane.check(abs(field() - 7) < 1e-6, "a typed value stays when the measurement ends", field())

    opened("GapA", "GapB")
    presses = live.esc_to_idle()
    time.sleep(8)
    lane.check(not live.active().get("options_tool") and (live.undo() or 0) == undo0,
               "Esc while measuring closes the card, nothing committed", (presses, live.undo()))

    opened("FewA", "FewB")
    lane.check(wait_for(settled, 60), "a pair with few holes: the same measured value", field())
    out = live.done(undo0, seconds=120)
    lane.check(out["undo"] == undo0 + 1 and out["undo_esc"] == undo0 + 1, "Done commits one undo step", out)
    live.keys("Ctrl+Z", wait_ms=1500)
    lane.check(wait_for(lambda: (live.undo() or 0) == undo0, 20), "one Undo takes it back", live.undo())


def scenario(live, lane):
    interference(live, lane)
    proximity(live, lane)


L.run(scenario, "bug4816_heavy_reads_gui_check")
