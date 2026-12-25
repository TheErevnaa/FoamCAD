# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: pulling one area of a sketch leaves every other area shown and pullable (BUG-4736, owner 2026-12-21).

Two sketches of clashing shapes (as the owner drew them) are finished through CAD.SKETCH.REGION.SYNC, then areas are
pulled one after the other with the Pull tool. After each pull every area not pulled yet must still be shown.
Run: Distribution/gui_evidence.py --script Test/pull_clashing_areas_gui_check.py --json <out>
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

FIRST = [  # the big square, a triangle at the origin inside it, a rectangle and a zig-zag strip clashing with it
    [(-40, -40), (40, -40), (40, 40), (-40, 40)],
    [(0, 0), (25, 5), (10, 28)],
    [(-90, -20), (-30, -20), (-30, 30), (-90, 30)],
    [(-80, -10), (-70, 20), (-60, -10), (-50, 20), (-50, 25), (-60, 0), (-70, 25), (-80, 0)],
    [(-20, -80), (20, -80), (20, -30), (-20, -30)],
]
SECOND = [  # a second sketch on the same plane, over the first one's right side
    [(30, -15), (90, -15), (90, 25), (30, 25)],
    [(60, 10), (110, 10), (110, 50), (60, 50)],
]


def outline(doc, name, loops):
    import Part
    sketch = doc.addObject("Sketcher::SketchObject", name)
    for loop in loops:
        pts = [App.Vector(x, y, 0) for x, y in loop]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            sketch.addGeometry(Part.LineSegment(a, b))


def fixture(doc):
    outline(doc, "Sketch", FIRST)
    outline(doc, "Sketch001", SECOND)


def areas(doc):
    """{(x, y, mm2)} of every shown flat face in the z = 0 plane, and the solids."""
    shown, solids = {}, []
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or not obj.ViewObject.Visibility or obj.TypeId.startswith("Sketcher::"):
            continue
        if shape.Solids:
            solids.append((obj.Name, round(shape.Volume, 1)))
            continue
        for number, face in enumerate(shape.Faces, 1):
            c = face.CenterOfMass
            shown[(round(c.x, 1), round(c.y, 1), round(face.Area, 1))] = (obj.Name, "Face%d" % number)
    return shown, solids


def scenario(live, lane):
    run = R.Run(live, lane)

    def look():
        return L.on_gui(lambda: areas(App.getDocument(run.doc)))

    try:
        run.fresh("Clash", fixture)
        for name in ("Sketch", "Sketch001"):
            ok, reply = live.ex("CAD.SKETCH.REGION.SYNC", source=name)
            lane.check(ok, "%s gives its areas" % name, reply if not ok else "")
        live.c.tool("view_set", camera="iso", fit="all")
        start, _ = look()
        lane.note("areas at the start: %s" % sorted(start.items()))
        live.shot("0-start")
        left = dict(start)
        # small, touching, overlapping and lone areas in turn, from both sketches
        order = sorted(start, key=lambda k: (k[2], k[0]))
        for step, key in enumerate(order, 1):
            now, before = look()
            if key not in now:
                lane.check(False, "step %d: area %s is still there to pull" % (step, key), sorted(now))
                continue
            undo0 = run.undo()
            live.esc_to_idle()
            run.select([now[key]])
            live.open_tool("FoamCAD_Pull", wait_ms=1200)
            live.set_field("distance", "15")
            time.sleep(1.0)
            lane.check(set(look()[0]) == set(now), "step %d: nothing disappears in the preview" % step, sorted(look()[0]))
            if step == 7:
                live.shot("7-preview")
            live.keys("Return", wait_ms=1500)
            undo1 = run.wait_undo(undo0)
            text = run.panel_text()
            live.esc_to_idle()
            if undo1 == undo0:
                lane.note("step %d: pull of %s made no change: %s" % (step, key, str(text)[-300:]))
                live.shot("%d-refused" % step)
                lane.check(set(look()[0]) == set(now), "step %d: a refused pull changes nothing shown" % step)
                continue
            left.pop(key, None)
            after, solids = look()
            live.shot("%d-pulled" % step)
            gone = sorted(set(left) - set(after))
            lane.check(undo1 - undo0 == 1, "step %d: one undo step" % step, [undo0, undo1])
            lane.check(not gone, "step %d: pulling %s leaves the other areas shown" % (step, key),
                       "gone: %s; solids: %s" % (gone, solids))
            if len(solids) <= len(before):  # joined or cut; a New body keeps its area, as before
                lane.check(key not in after, "step %d: the joined area is used up, not drawn in the solid" % step)
            if step == 2:
                live.keys("ctrl+z", target="view", wait_ms=1500)
                time.sleep(1)
                lane.check(set(look()[0]) == set(now), "step 2: undo gives back what was shown", sorted(look()[0]))
                live.keys("ctrl+y", target="view", wait_ms=1500)
                time.sleep(1)
                lane.check(set(look()[0]) == set(after), "step 2: redo gives the pull again", sorted(look()[0]))
    finally:
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "pull_clashing_areas_gui_check", timeout=900)
