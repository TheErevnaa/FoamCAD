# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4896: the arrow of a radius dimension points at the arc, not at the empty side of the centre.

A 100 x 60 x 20 plate with its four corners rounded to R10. In a top and in a bottom view each round has its radius
dimensioned, once on the upper and once on the lower rim: seen from one side some of these arcs run clockwise. The
arrow of every dimension, as drawn on the open page, must lie on its own quarter circle. The boss on the right
side shows more than half a circle and is dimensioned too.
Run through ``Distribution/gui_evidence.py --script``.
"""
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from _drawing_page import Sheet, wait_idle  # noqa: E402
from p24_live import on_gui  # noqa: E402
import FoamApp as App  # noqa: E402


def rounded_plate(Part, V):
    box = Part.makeBox(100, 60, 20)
    solid = box.makeFillet(10, [e for e in box.Edges if abs(e.Length - 20) < 1e-6])
    boss = Part.makeCylinder(12, 20, V(105, 30, 0))
    boss.rotate(V(105, 30, 0), V(0, 0, 1), 180)  # its seam lies inside the plate, so the boss shows one arc
    return solid.fuse(boss).removeSplitter()


def scenario(live, lane):
    live.esc_to_idle()
    s = Sheet(live)
    plate = live.feature("Plate", rounded_plate)

    def arcs():
        out = []
        for n, e in enumerate(App.getDocument(s.doc).getObject(plate).Shape.Edges, 1):
            if hasattr(e.Curve, "Radius") and not e.Closed and e.BoundBox.ZLength < 1e-6:
                out.append(("%s.Edge%d" % (plate, n), e.Curve.Radius))
        return out
    edges = on_gui(arcs)
    lane.check(len(edges) == 10, "fixture: four rounds and a boss on both rims", edges)
    ok, made = live.ex("DRAWING.NEW_SHEET", name="Radii", template="A3_Landscape")
    lane.check(ok, "fixture: a sheet", str(made)[:200])
    sheet = s.objects("TechDraw::DrawPage")[0]
    for name, direction, x in (("TopV", "top", 110), ("LowV", "bottom", 300)):
        ok, made = live.ex("DRAWING.VIEW.BASE", sheet=sheet, source=[plate], direction=direction, scale=1.0, name=name,
                           x=live.mm(x), y=live.mm(150))
        lane.check(ok, "fixture: a %s view" % direction, str(made)[:200])
    lane.check(s.open_page(sheet), "the sheet page is open")
    for name in ("TopV", "LowV"):
        wait_idle(s.doc, name, 20)
        for k, (edge, _radius) in enumerate(edges):
            ok, made = live.ex("DRAWING.DIMENSION", view=name, edge=edge, kind="radius", name="%sR%d" % (name, k))
            lane.check(ok, "%s: a radius on %s" % (name, edge), str(made)[:200])
    time.sleep(2.0)

    def read(name):
        """(value, angle of the arrow from the arc's middle, half the arc, distance of the arrow from the circle)."""
        d = App.getDocument(s.doc).getObject(name)
        centre, _on, _on2, first, last, mid = d.getArcPoints()
        tip = d.getArrowPositions()[0]
        tip = App.Vector(tip.x, -tip.y, 0)  # the arrows are kept with y up
        flat = [App.Vector(p.x, p.y, 0) - App.Vector(centre.x, centre.y, 0) for p in (first, last, mid, tip)]
        angle = [math.atan2(p.y, p.x) for p in flat]
        apart = lambda a, b: abs(math.degrees(math.remainder(a - b, 2 * math.pi)))  # noqa: E731
        radius = flat[2].Length
        return d.getRawValue(), apart(angle[3], angle[2]), apart(angle[0], angle[2]), flat[3].Length - radius
    for view in ("TopV", "LowV"):
        for k, (edge, radius) in enumerate(edges):
            value, off, half, gap = on_gui(lambda v=view, k=k: read("%sR%d" % (v, k)))
            lane.check(abs(value - radius) < 1e-6 and off <= half + 0.5 and abs(gap) < 0.1,
                       "4896: %s: the arrow of %s is on its arc" % (view, edge),
                       {"value": value, "from the middle": round(off, 1), "half": round(half, 1), "gap": round(gap, 3)})

    def undo():
        d = App.getDocument(s.doc)
        name = "LowVR%d" % (len(edges) - 1)
        d.undo()
        return d.getObject(name) is None
    lane.check(on_gui(undo), "one undo takes the last dimension away")


if __name__ in ("__main__", "bug4896_radius_arrow_gui_check"):
    L.run(scenario, "bug4896_radius_arrow_gui_check", timeout=300)
