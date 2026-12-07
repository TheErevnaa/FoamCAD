# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-1673, which layer owns the pick step that jumps 2 -> 15 ms at the 12th click.

m4p_h_click_diag showed `view.getObjectInfo` at 2,000 bodies going from 1.9 ms to 15 ms after about twelve
clear/select cycles and staying there.  This probe repeats the cycle and times, per iteration and in the same state:
  (a) view.getObjectInfo (the Python pick),
  (b) a raw SoRayPickAction on the scene graph, first hit only (pickAll off),
  (c) the same with pickAll on,
  (d) SoGetBoundingBoxAction on the scene graph (is the bbox cache valid?),
  (e) the pick after FoamGui.Selection.clearSelection() with nothing selected.
Reading: (b) jumps with (a) -> Coin traversal (bbox/cull cache or SoFCSelectionRoot context map); only (a) jumps -> the
Python/C++ glue in getObjectInfo; (d) jumps -> bbox caches are invalidated by the selection change; (e) back to ~2 ms
-> the cost is the selected state (context map entries), not the scene.
Environment: FOAMCAD_M4PH_OUT, FOAMCAD_M4PH_BODIES (2000), FOAMCAD_M4PH_ITER (30).
"""
import json
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets
    from pivy import coin

    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from viewport_fixture import Fixture

    env = os.environ.get
    out = Path(env("FOAMCAD_M4PH_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-m4p_h_pick_bisect_gui_check")))
    out.mkdir(parents=True, exist_ok=True)
    bodies, iterations = int(env("FOAMCAD_M4PH_BODIES", "2000")), int(env("FOAMCAD_M4PH_ITER", "30"))
    app = QtWidgets.QApplication.instance()

    def settle(span=60):
        end = time.perf_counter() + span / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    def ms(t0):
        return round((time.perf_counter() - t0) * 1000.0, 2)

    fx = Fixture(name="m4ph_bisect")
    fx.wait(600)
    point = fx.visible_faces()[sorted(fx.visible_faces())[0]]
    settle(1200)
    shape = Part.makeBox(5, 5, 5)
    for i in range(bodies):
        o = fx.doc.addObject("Part::Feature", "Bulk%d" % i)
        o.Shape = shape
        o.Placement = FoamApp.Placement(FoamApp.Vector(200 + 8 * (i % 50), 8 * (i // 50), 0), FoamApp.Rotation())
        if i % 3 == 0:
            o.ViewObject.Visibility = False
    fx.doc.recompute()
    settle(1500)

    viewer = fx.view.getViewer() if hasattr(fx.view, "getViewer") else None
    region = viewer.getSoRenderManager().getViewportRegion() if viewer is not None else coin.SbViewportRegion()
    sg = fx.view.getSceneGraph()
    ratio = fx._ratio()
    x, y = int(point.x() * ratio), int(fx.view.getSize()[1] - point.y() * ratio - 1)

    def raw_pick(pick_all):
        action = coin.SoRayPickAction(region)
        action.setPoint(coin.SbVec2s(x, y))
        action.setRadius(4.0)
        action.setPickAll(pick_all)
        t0 = time.perf_counter()
        action.apply(sg)
        return ms(t0)

    def bbox():
        action = coin.SoGetBoundingBoxAction(region)
        t0 = time.perf_counter()
        action.apply(sg)
        return ms(t0)

    rows = []
    for index in range(iterations):
        FoamGui.Selection.clearSelection()
        settle(60)
        t0 = time.perf_counter()
        fx.pick_at(point)
        cleared = ms(t0)
        FoamGui.Selection.addSelection(fx.doc.Name, "Box", "Face2")
        settle(60)
        t0 = time.perf_counter()
        fx.pick_at(point)
        info = ms(t0)
        row = {"i": index, "info_cleared": cleared, "info_selected": info, "raw_first": raw_pick(False),
               "raw_all": raw_pick(True), "bbox": bbox()}
        rows.append(row)
        print("[INFO] %s" % row, flush=True)
    jump = next((r["i"] for r in rows if r["info_selected"] > 3 * rows[0]["info_selected"] + 2), None)
    verdict = "no jump in %d iterations" % iterations if jump is None else (
        "jump at iteration %d; raw_first %.1f -> %.1f ms, bbox %.1f -> %.1f ms, cleared-state pick %.1f ms" % (
            jump, rows[0]["raw_first"], rows[jump]["raw_first"], rows[0]["bbox"], rows[jump]["bbox"],
            rows[jump]["info_cleared"]))
    print("[INFO] verdict: %s" % verdict, flush=True)
    (out / "pick-bisect.json").write_text(json.dumps({"bodies": bodies, "rows": rows, "verdict": verdict}, indent=1),
                                          encoding="utf-8")
    print("[PASS] pick bisect recorded", flush=True)
    return 0


if __name__ in ("__main__", "m4p_h_pick_bisect_gui_check"):
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
