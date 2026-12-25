# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: BUG-4840 Offset Entities offsets to the other side with Flip side; BUG-4841 Sketch Chamfer on a corner
takes the two lines Sketch Fillet would, not a construction line, and does not guess between three.
Run: Distribution/gui_evidence.py --script Test/bug4840_4841_offset_flip_chamfer_corner_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)
try:
    import sketch_corner_gui_check as K  # noqa: E402
    import sketch_native_p24_gui_check as S  # noqa: E402
finally:
    L.run = _run

BOX = [((-12, -8), (12, -8)), ((12, -8), (12, 8)), ((12, 8), (-12, 8)), ((-12, 8), (-12, -8))]
SIDES = [(3, -8), (12, 3), (3, 8), (-12, 3)]


def draw(name, lines, construction=()):
    def make(doc):
        import FoamApp
        import Part
        sketch = doc.getObject(name)
        for i, (a, b) in enumerate(lines):
            sketch.addGeometry(Part.LineSegment(FoamApp.Vector(*a, 0), FoamApp.Vector(*b, 0)), i in construction)
        doc.recompute()
    return make


def new_sizes(name, first):
    """(width, height) over the curves from index *first* on, and how many there are."""
    def read(doc):
        ends = [p for g in doc.getObject(name).Geometry[first:] for p in (g.StartPoint, g.EndPoint)]
        if not ends:
            return None
        return (round(max(p.x for p in ends) - min(p.x for p in ends), 3),
                round(max(p.y for p in ends) - min(p.y for p in ends), 3), len(ends) // 2)
    return read


def handle_direction(_doc):
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    frame = dock._foamcad_frame(None, "distance")
    return None if frame is None else [round(c, 3) for c in frame[1]]


def flip_shown(_doc):
    import FoamGui
    from PySide6 import QtWidgets
    fields = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")._foamcad_fields
    return "flip" in fields and fields["flip"][0].isVisible()


def scenario(live, lane):
    def pick(x, y):
        live.ptr(action="move", point=[x - 0.4, y - 0.4, 0], wait_ms=150)
        live.ptr(action="click", point=[x, y, 0], wait_ms=600)
        time.sleep(0.4)

    def begin(name, lines, construction=()):
        live.esc_to_idle()
        live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
        live.gui(draw(name, lines, construction))
        live.gui(S.armer(name))
        time.sleep(0.5)

    # BUG-4840
    for name, flip, want in (("OUT", False, (30.0, 22.0, 4)), ("IN", True, (18.0, 10.0, 4))):
        word = "Offset 3 mm%s" % (", Flip side" if flip else "")
        begin(name, BOX)
        for at in SIDES:
            pick(*at)
        live.open_tool("FoamCAD_SketchOffsetEntities")
        live.set_field("distance", "3 mm")
        out = live.gui(handle_direction)
        lane.check(out == [0.0, -1.0, 0.0], "%s: the arrow on the lower side points outward" % word, out)
        if flip:
            lane.check(live.tick("flip"), "%s: the box can be ticked" % word)
            back = live.gui(handle_direction)
            lane.check(out and back and [-c + 0.0 for c in out] == [c + 0.0 for c in back],
                       "%s: the arrow turns round" % word, [out, back])
        live.shot("offset_%s" % name)
        undo = live.undo()
        live.keys("Return", wait_ms=1200)
        K.settle(live, undo, 20)
        got = live.gui(new_sizes(name, 4))
        lane.check(got == want, "%s: the copy of a 24 x 16 rectangle is %g x %g" % ((word,) + want[:2]), got)
        lane.check(live.undo() == undo + 1, "%s: one undo step" % word)
        live.esc_to_idle()
        live.gui(lambda _d: __import__("FoamGui").runCommand("Std_Undo"))
        time.sleep(0.8)
        lane.check(live.gui(new_sizes(name, 4)) is None, "%s: one Undo takes it back" % word)
        live.gui(S.leave)
    begin("ESC", BOX)
    pick(*SIDES[0])
    undo = live.undo()
    live.open_tool("FoamCAD_SketchOffsetEntities")
    live.tick("flip")
    live.keys("Escape", wait_ms=600)
    lane.check(live.undo() == undo and live.gui(new_sizes("ESC", 4)) is None, "Flip side, Esc: nothing is added")
    live.open_tool("FoamCAD_SketchOffsetEntities")
    shown = [live.gui(flip_shown)]
    live.tick("both")
    shown.append(live.gui(flip_shown))
    lane.check(shown == [True, False], "Both sides: Flip side has no effect and is not shown", shown)
    live.gui(S.leave)

    # BUG-4841: the diagonal is drawn first, so it has the lowest number
    live.gui(K._prefs)
    diagonal = ((-12, -8), (12, 8))
    begin("CH", [diagonal] + BOX, construction=(0,))
    live.open_tool("FoamCAD_SketchChamfer")
    undo = live.undo()
    pick(12, 8)
    K.settle(live, undo, 15)
    got = live.gui(K._read("CH"))
    live.shot("chamfer_diagonal")
    lane.check(live.undo() == undo + 1 and len(got["lines"]) == 6, "the corner is chamfered in one undo step", got)
    lane.check(got["lines"][1] == ((-12, -8), (12, 8)), "the construction diagonal is unchanged", got["lines"][1])
    ends = {p for n in (3, 4) for p in got["lines"][n]}
    lane.check({(12.0, 6.0), (10.0, 8.0)} <= ends, "both sides of the rectangle are cut by 2 mm", got["lines"])
    live.esc_to_idle()
    live.gui(S.leave)

    begin("C3", [diagonal] + BOX)
    live.open_tool("FoamCAD_SketchChamfer")
    undo, before = live.undo(), live.gui(K._read("C3"))["lines"]
    pick(12, 8)
    time.sleep(2)
    lane.check(live.gui(K._read("C3"))["lines"] == before and live.undo() == undo,
               "three real lines at the corner: no guess, nothing is cut", live.gui(K._read("C3"))["lines"])
    live.shot("chamfer_three")
    live.esc_to_idle()
    live.gui(S.leave)


L.run(scenario, "bug4840_4841_offset_flip_chamfer_corner_gui_check", timeout=600)
