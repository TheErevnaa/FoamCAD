# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 M4P-H diagnostic, what makes click ~12 cost ~50 ms more (2,000 bodies).

Same document as m4p_b_bulk_profile_gui_check.py.  Phase 1 polls the view pick (no clicks) against wall time; phase 2
clicks the same face and times pick + click; phase 3 repeats polling.  Diagnostic only.
Environment: FOAMCAD_M4PH_OUT, FOAMCAD_M4PH_BODIES (2000), FOAMCAD_M4PH_IDLE_S (8).
"""
import cProfile
import json
import pstats
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from viewport_fixture import Fixture

    env = os.environ.get
    out = Path(env("FOAMCAD_M4PH_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-m4p_h_click_diag_gui_check")))
    out.mkdir(parents=True, exist_ok=True)
    n_bodies, idle_s = int(env("FOAMCAD_M4PH_BODIES", "2000")), float(env("FOAMCAD_M4PH_IDLE_S", "8"))
    app = QtWidgets.QApplication.instance()
    Q = QtCore.Qt
    rec = {"bodies": n_bodies}

    def ms(t0):
        return (time.perf_counter() - t0) * 1000.0

    def settle(span=60):
        end = time.perf_counter() + span / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    variants = env("FOAMCAD_M4PH_VARIANTS", "select,blank,hover").split(",")
    import Part
    for variant in variants:
        view_params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
        saved_rc = view_params.GetInt("RenderCache", 0)
        if "_rc" in variant:
            view_params.SetInt("RenderCache", int(variant.split("_rc")[1][0]))
        fx = Fixture(name="m4ph_" + variant)
        fx.wait(600)
        canvas, faces = fx.canvas, fx.visible_faces()
        point = faces[sorted(faces)[0]]
        settle(1200)
        shape = Part.makeBox(5, 5, 5)
        for i in range(n_bodies):
            o = fx.doc.addObject("Part::Feature", "Bulk%d" % i)
            o.Shape = shape
            o.Placement = FoamApp.Placement(FoamApp.Vector(200 + 8 * (i % 50), 8 * (i // 50), 0), FoamApp.Rotation())
            if i % 3 == 0:
                o.ViewObject.Visibility = False
        fx.doc.recompute()
        settle(1500)
        if variant.endswith("_nogc"):
            import gc
            gc.collect()
            gc.disable()
        if variant.endswith("_noobs"):
            import gc
            removed = []
            for obj in gc.get_objects():
                try:
                    if isinstance(obj, type) or not (hasattr(obj, "addSelection") and hasattr(obj, "clearSelection")):
                        continue
                    FoamGui.Selection.removeObserver(obj)
                    removed.append(type(obj).__name__)
                except Exception:  # noqa: BLE001
                    pass
            print("[INFO] removed observers: %s" % removed, flush=True)
            rec["removed_observers"] = removed
        if "_bbon" in variant:
            from pivy import coin

            def desc(node, depth=0):
                kids = node.getChildren() if hasattr(node, "getChildren") and node.getChildren() is not None else []
                n = kids.getLength() if kids else 0
                return (node.getTypeId().getName().getString(), n)

            sg = fx.view.getSceneGraph()
            info, big = [], []
            def walk(node, depth):
                kids = node.getChildren() if hasattr(node, "getChildren") else None
                n = kids.getLength() if kids is not None else 0
                if depth < 4 and n:
                    info.append((depth, node.getTypeId().getName().getString(), n))
                if n > 1500:
                    big.append(node)
                if depth < 3 and kids is not None:
                    for i in range(n):
                        walk(kids[i], depth + 1)
            walk(sg, 0)
            print("[INFO] scene shape: %s" % info[:20], flush=True)
            rec["scene_shape"] = info[:20]
            if variant.endswith("_cull"):
                for node in big:
                    kids = node.getChildren()
                    for i in range(kids.getLength()):
                        k = kids[i]
                        if hasattr(k, "pickCulling"):
                            k.pickCulling = coin.SoSeparator.ON
                big = []
            for node in big:
                if hasattr(node, "boundingBoxCaching"):
                    print("[INFO] big node bbox caching before: %s" % node.boundingBoxCaching.getValue(), flush=True)
                    node.boundingBoxCaching = coin.SoSeparator.ON
                    kids = node.getChildren()
                    if variant.endswith("_all"):
                        for i in range(kids.getLength()):
                            k = kids[i]
                            if hasattr(k, "boundingBoxCaching"):
                                k.boundingBoxCaching = coin.SoSeparator.ON
        blank = QtCore.QPoint(canvas.width() - 5, canvas.height() - 5)
        fx.pick_at(point)
        rows = []
        profs = []
        for index in range(20):
            profile = cProfile.Profile()
            profile.enable()
            FoamGui.Selection.clearSelection()
            settle(60)
            if variant.startswith("select"):
                FoamGui.Selection.addSelection(fx.doc.Name, "Box", "Face2")
            elif variant == "blank":
                QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, blank)
            elif variant == "hover":
                QtTest.QTest.mouseMove(canvas, point)
                QtTest.QTest.mouseMove(canvas, blank)
            elif variant == "click":
                QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
            app.processEvents()
            profile.disable()
            funcs = {}
            for entry in pstats.Stats(profile).stats.items():
                funcs["%s:%s:%s" % (os.path.basename(entry[0][0]), entry[0][1], entry[0][2])] = entry[1][1]
            profs.append(funcs)
            if variant == "select" and index in (10, 11, 12, 13):
                from pivy import coin
                sg = fx.view.getSceneGraph()
                sa = coin.SoSearchAction()
                sa.setType(coin.SoNode.getClassTypeId())
                sa.setInterest(coin.SoSearchAction.ALL)
                sa.setSearchingAll(True)
                t1 = time.perf_counter()
                sa.apply(sg)
                n_all = sa.getPaths().getLength()
                t_search = ms(t1)
                bb = coin.SoGetBoundingBoxAction(fx.view.getViewer().getSoRenderManager().getViewportRegion()) if hasattr(fx.view, "getViewer") else None
                info = {"nodes_all": n_all, "search_ms": round(t_search, 1)}
                if bb is not None:
                    t1 = time.perf_counter()
                    bb.apply(sg)
                    info["bbox_ms"] = round(ms(t1), 1)
                print("[INFO] scene probe step %d: %s" % (index, info), flush=True)
                rec["scene_%d" % index] = info
            t0 = time.perf_counter()
            fx.pick_at(point)
            rows.append(round(ms(t0), 1))
        print("[INFO] variant %s pick ms after each step: %s" % (variant, rows), flush=True)
        rec[variant] = rows
        if variant == "select":
            def probe(label):
                settle(100)
                vals = []
                for _ in range(3):
                    t0 = time.perf_counter()
                    fx.pick_at(point)
                    vals.append(round(ms(t0), 1))
                print("[INFO] restorer %s: pick ms %s" % (label, vals), flush=True)
                rec["restorer_" + label] = vals
            probe("baseline_slow")
            fx.view.fitAll()
            probe("fitAll")
            fx.view.viewAxonometric()
            probe("viewAxonometric")
            fx.doc.getObject("Bulk1").ViewObject.Visibility = not fx.doc.getObject("Bulk1").ViewObject.Visibility
            probe("toggle_visibility_one_body")
            fx.doc.getObject("Bulk1").Placement = FoamApp.Placement(FoamApp.Vector(3, 3, 3), FoamApp.Rotation())
            fx.doc.recompute()
            probe("move_one_body_recompute")
            fx.doc.getObject("Box").ViewObject.Visibility = False
            fx.doc.getObject("Box").ViewObject.Visibility = True
            probe("toggle_Box")
            for _ in range(13):
                FoamGui.Selection.addSelection(fx.doc.Name, "Box", "Face2")
                app.processEvents()
                FoamGui.Selection.clearSelection()
                app.processEvents()
            probe("after_13_more_selects")
        seen = set()
        for funcs in profs[:11]:
            seen.update(funcs)
        for step in (11, 12, 13):
            new = {k: v for k, v in profs[step].items() if k not in seen}
            rec["%s_new_in_step_%d" % (variant, step)] = new
            print("[INFO] %s step %d new functions: %s" % (variant, step, sorted(new.items())[:60]), flush=True)
        FoamGui.Selection.clearSelection()
        if variant.endswith("_nogc"):
            import gc
            gc.enable()
        fx.close()
        view_params.SetInt("RenderCache", saved_rc)
        settle(500)
    (out / "diag-variants.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    print("[PASS] m4p_h diag recorded", flush=True)
    return 0


if __name__ in ("__main__", "m4p_h_click_diag_gui_check"):
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
