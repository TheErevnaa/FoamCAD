# SPDX-License-Identifier: LGPL-2.1-or-later
"""M4P-C (run in Distribution/gui_evidence.py): interaction-time bounding boxes on large models.

Env: M4PC_FILES (comma list of fixture stems, default q20_10000_lightweight), M4PC_OUT (json path),
M4PC_RUNS (orbit repeats, default 3), M4PC_DIR (images folder). Frame route = the budget recorder's:
camera.orientation.setValue + QOpenGLWidget.repaint() + processEvents per frame, 24 frames.
Checks: (1) LOD frame vs. LOD off, (2) settled image after an orbit is pixel-identical to before,
(3) picking works during the box phase, (4) the status bar says boxes are shown.
"""
import json
import os
import statistics
import sys
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    from pivy import coin

    from Gui import interaction_lod as lod

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    outp = Path(os.environ.get("M4PC_OUT") or Path(os.environ["LOCALAPPDATA"]) / "Temp" / "m4pc_lod_check.json")
    imgdir = Path(os.environ.get("M4PC_DIR", str(outp.parent)))
    runs = int(os.environ.get("M4PC_RUNS", "3"))
    names = os.environ.get("M4PC_FILES", "q20_10000_lightweight").split(",")
    folder = Path(os.environ.get("FOAMCAD_Q20_DIR") or Path(os.environ["LOCALAPPDATA"]) / "Temp" / "foamcad-q20")
    out = {"files": {}}
    passes, fails = 0, 0

    def check(label, ok):
        nonlocal passes, fails
        passes += int(bool(ok))
        fails += int(not ok)
        print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)

    def ms(t0):
        return (time.perf_counter() - t0) * 1000.0

    def settle(msec):
        end = time.perf_counter() + msec / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.004)

    def canvas():
        for w in window.findChildren(QtWidgets.QWidget):
            if w.isVisible() and w.inherits("QOpenGLWidget"):
                p = w.parentWidget()
                while p is not None and not p.inherits("Gui::View3DInventorViewer"):
                    p = p.parentWidget()
                if p is not None:
                    return w
        return None

    def pixels(png_bytes):
        from PySide6 import QtGui

        image = QtGui.QImage.fromData(png_bytes)
        return image.convertToFormat(QtGui.QImage.Format_RGB32).constBits().tobytes()

    def save_view(name):
        target = imgdir / name
        FoamGui.getDocument(FoamApp.ActiveDocument.Name).ActiveView.saveImage(str(target), 763, 300, "Current")
        return target.read_bytes()

    prefs = FoamApp.ParamGet(lod.ROOT)
    if os.environ.get("M4PC_POLICY", "1") == "1":
        return policy_run(locals())
    first_off =os.environ.get("M4PC_OFF_FIRST", "1") == "1"
    prefs.SetBool("FastOrbit", not first_off)
    for stem in names:
        row = out["files"][stem] = {}
        doc = FoamApp.openDocument(str(folder / (stem + ".FCStd")))
        FoamApp.setActiveDocument(doc.Name)
        view = FoamGui.getDocument(doc.Name).ActiveView
        FoamGui.SendMsgToActiveView("ViewFit")
        view.viewIsometric()
        last, same, deadline = None, 0, time.perf_counter() + 150
        while time.perf_counter() < deadline:
            a = coin.SoGetPrimitiveCountAction()
            a.apply(view.getSceneGraph())
            cur = (int(a.getTriangleCount()), int(a.getLineCount()))
            same = same + 1 if cur == last else 0
            last = cur
            expected = {"q20_10000_lightweight": 185084, "q20_1000_lightweight": 12242,
                        "q20_1000_exact": 771742}.get(stem, 0)
            if same >= 4 and cur[0] >= 0.97 * expected:
                break
            settle(250)
        row["scene_loaded_s"] = round(150 - (deadline - time.perf_counter()), 1)
        cw = canvas()
        row["canvas"] = [cw.width(), cw.height()]
        row["prims"] = last
        camera = view.getCameraNode()
        start = coin.SbRotation(*camera.orientation.getValue().getValue())  # a copy: getValue() aliases the field

        state = None

        def orbit(n=24):
            times, flags = [], []
            settles0 = state.settles if state is not None else 0
            for i in range(n):
                ang = 2 * 3.141592653589793 * (i + 1) / n
                turned = coin.SbRotation(coin.SbVec3f(0, 0, 1), ang) * start
                t0 = time.perf_counter()
                camera.orientation.setValue(turned)
                cw.repaint()
                app.processEvents()
                times.append(ms(t0))
                flags.append(bool(state.last_use_boxes) if state is not None else None)
            camera.orientation.setValue(start)
            s = sorted(times)
            return {"raw": [round(t, 1) for t in times], "boxes_flags": flags,
                    "settles_during": (state.settles - settles0) if state is not None else 0, "median": round(statistics.median(times), 2), "p95": round(s[int(round(0.95 * (len(s) - 1)))], 2),
                    "max": round(max(times), 2), "n": len(times)}

        if first_off:
            settle(1500)
            row["frame_off_first"] = []
            for _ in range(runs):
                settle(700)
                row["frame_off_first"].append(orbit())
                print("M4PC off-first", row["frame_off_first"][-1], flush=True)
            prefs.SetBool("FastOrbit", True)
        # wait for the module to attach and finish the boxes
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < 120:
            settle(500)
            state = lod.state_for_active_view()
            if state is not None and state._boxes_current():
                break
        row["lod_ready_s"] = round(time.perf_counter() - t0, 1)
        enabled_here = state is not None and state._boxes_current()
        row["lod_attached"] = state is not None
        row["lod_boxes"] = state.count if state is not None else 0
        print("M4PC", stem, row, flush=True)

        # settled image before
        settle(600)
        cw.repaint()
        app.processEvents()
        before = save_view(stem + "_settled_before.png")
        again = save_view(stem + "_settled_before2.png")
        row["image_repeatable"] = pixels(before) == pixels(again)
        # frames with boxes
        row["frame_lod"] = []
        for _ in range(runs):
            settle(700)
            row["frame_lod"].append(orbit())
            print("M4PC lod", row["frame_lod"][-1], flush=True)
        # during the box phase: grab, status text, picking
        angle = coin.SbRotation(coin.SbVec3f(0, 0, 1), 0.7) * start
        camera.orientation.setValue(angle)
        cw.repaint()
        app.processEvents()
        row["boxes_active"] = bool(state is not None and state.active)
        bba_t = []
        for _ in range(5):
            t0 = time.perf_counter()
            bba = coin.SoGetBoundingBoxAction(coin.SbViewportRegion())
            bba.apply(view.getSceneGraph())
            bba_t.append(ms(t0))
        row["bbox_action_ms_while_boxes_active"] = round(statistics.median(bba_t), 2)
        save_view(stem + "_boxes.png")
        row["status_message"] = window.statusBar().currentMessage()
        height = view.getSize()[1]
        picked, tried = 0, 0
        for gy in range(1, 8):
            for gx in range(1, 12):
                tried += 1
                if view.getObjectInfo((int(cw.width() * gx / 12.0), int(height - cw.height() * gy / 8.0)), 4.0):
                    picked += 1
        row["pick_during_boxes"] = [picked, tried]
        settle(900)
        row["boxes_active_after_settle"] = bool(state is not None and state.active)
        row["last_render_used_boxes_after_settle"] = bool(state is not None and state.last_use_boxes)
        bba_t = []
        for _ in range(5):
            t0 = time.perf_counter()
            bba = coin.SoGetBoundingBoxAction(coin.SbViewportRegion())
            bba.apply(view.getSceneGraph())
            bba_t.append(ms(t0))
        row["bbox_action_ms_idle"] = round(statistics.median(bba_t), 2)
        camera.orientation.setValue(start)
        settle(900)
        camera.orientation.setValue(start)
        settle(1200)
        after = save_view(stem + "_settled_after.png")
        row["last_render_used_boxes_at_image"] = bool(state.last_use_boxes)
        row["settled_identical"] = pixels(before) == pixels(after)
        # frames with the feature off
        prefs.SetBool("FastOrbit", False)
        settle(2500)
        row["lod_detached"] = lod.state_for_active_view() is None
        row["frame_off"] = []
        for _ in range(runs):
            settle(700)
            row["frame_off"].append(orbit())
            print("M4PC off", row["frame_off"][-1], flush=True)
        # picking without boxes at the same angle for comparison
        camera.orientation.setValue(angle)
        cw.repaint()
        app.processEvents()
        picked_off = sum(1 for gy in range(1, 8) for gx in range(1, 12)
                         if view.getObjectInfo((int(cw.width() * gx / 12.0), int(height - cw.height() * gy / 8.0)), 4.0))
        row["pick_without_boxes"] = [picked_off, tried]
        camera.orientation.setValue(start)
        prefs.SetBool("FastOrbit", True)
        FoamApp.closeDocument(doc.Name)
        settle(500)
        empty = FoamApp.newDocument("M4PCEmpty")
        FoamApp.setActiveDocument(empty.Name)
        settle(1200)
        view = FoamGui.getDocument(empty.Name).ActiveView
        cw = canvas()
        camera = view.getCameraNode()
        start = coin.SbRotation(*camera.orientation.getValue().getValue())  # a copy: getValue() aliases the field
        row["floor_empty_scene"] = [orbit() for _ in range(runs)]
        print("M4PC floor", row["floor_empty_scene"], flush=True)
        FoamApp.closeDocument(empty.Name)
        settle(500)
        outp.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        lod_med = statistics.median(r["p95"] for r in row["frame_lod"])
        off_med = statistics.median(r["p95"] for r in row["frame_off"])
        check("%s: boxes ready (%d boxes)" % (stem, row["lod_boxes"]), enabled_here)
        check("%s: p95 with boxes %.1f ms vs %.1f ms without" % (stem, lod_med, off_med), enabled_here and lod_med < off_med)
        check("%s: settled image identical to before the orbit (two renders of the same view equal: %s)" % (
            stem, row["image_repeatable"]), row["settled_identical"])
        check("%s: picking during boxes %s vs %s without" % (stem, row["pick_during_boxes"], row["pick_without_boxes"]),
              row["pick_during_boxes"][0] == row["pick_without_boxes"][0])
        check("%s: status message shown" % stem, "bounding boxes" in row["status_message"])
        check("%s: full scene back after settle" % stem, row["boxes_active_after_settle"] is False and row["last_render_used_boxes_after_settle"] is False)
    outp.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print("M4PC LOD: %d pass, %d fail" % (passes, fails), flush=True)
    return 0


def policy_run(env):
    """Policy checks (BUG-2218): default off, opt-in threshold by bodies, never in edit/dialog, always restored.

    M4PC_POLICY=1 (default) runs these; M4PC_POLICY=0 runs the original frame-time comparison above.
    M4PC_FILES defaults to q20_1000_lightweight for this mode (it opens in seconds, not minutes).
    """
    import FoamApp
    import FoamGui
    from pivy import coin

    from Gui import interaction_lod as lod
    from foamcad.cad.body_bounds import visible_bodies

    app, window, settle, canvas = (env[k] for k in ("app", "window", "settle", "canvas"))
    tally = [0, 0]

    def check(label, ok):
        tally[0] += int(bool(ok))
        tally[1] += int(not ok)
        print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)

    prefs, outp, folder = env["prefs"], env["outp"], env["folder"]
    out = {"policy": {}}
    row = out["policy"]
    stem = os.environ.get("M4PC_FILES_POLICY", "q20_1000_lightweight")

    # (a) default off: remove any stored value, read the default back
    prefs.RemBool("FastOrbit")
    prefs.RemInt("FastOrbitMinObjects")
    check("default settings are (off, 1000): %s" % (lod.settings(),), lod.settings() == (False, 1000))

    path = folder / (stem + ".FCStd")
    if not path.is_file():  # as m4pi_pick_identity_gui_check: written here when no earlier run left it
        import q20_scale_fixture as q20

        q20.write_fixtures(int(stem.split("_")[1]), folder)
    doc = FoamApp.openDocument(str(path))
    FoamApp.setActiveDocument(doc.Name)
    view = FoamGui.getDocument(doc.Name).ActiveView
    FoamGui.SendMsgToActiveView("ViewFit")
    view.viewIsometric()
    last, same, deadline = None, 0, time.perf_counter() + 200
    while time.perf_counter() < deadline:  # wait for the scene to finish loading
        a = coin.SoGetPrimitiveCountAction()
        a.apply(view.getSceneGraph())
        cur = (int(a.getTriangleCount()), int(a.getLineCount()))
        same = same + 1 if cur == last else 0
        last = cur
        if same >= 4 and cur[0] > 0:
            break
        settle(250)
    bodies = len(visible_bodies(doc))
    row["bodies"], row["objects"], row["prims"] = bodies, len(doc.Objects), last
    print("M4PC policy fixture", stem, row, flush=True)
    cw = canvas()
    camera = view.getCameraNode()

    def scene_has_switch():
        root = view.getSceneGraph()
        return any(root.getChild(i).getName().getString().startswith("FoamCADInteractionLod")
                   for i in range(root.getNumChildren()))

    def says_moving():
        """The "Moving: large model ..." line is on show in the status bar (its zone may shorten the text)."""
        from PySide6 import QtWidgets

        return any(w.isVisible() and w.text().startswith(lod.MESSAGE[:16])
                   for w in window.statusBar().findChildren(QtWidgets.QLabel))

    said = []

    def frames(n=12):
        """Orbit n frames; return (any frame drew boxes, triangle counts seen by a primitive action)."""
        start = coin.SbRotation(*camera.orientation.getValue().getValue())
        flags = []
        for i in range(n):
            camera.orientation.setValue(coin.SbRotation(coin.SbVec3f(0, 0, 1), 0.08 * (i + 1)) * start)
            cw.repaint()
            app.processEvents()
            st = lod.state_for_active_view()
            flags.append(bool(st.last_use_boxes) if st is not None else False)
            said.append(says_moving())
        camera.orientation.setValue(start)
        cw.repaint()
        app.processEvents()
        return flags

    def restored(label):
        settle(1000)
        cw.repaint()
        app.processEvents()
        st = lod.state_for_active_view()
        ok = st is not None and not st.active and not st.last_use_boxes
        check("%s: full scene back after motion stops (active=%s, boxes=%s)" % (
            label, getattr(st, "active", None), getattr(st, "last_use_boxes", None)), ok)

    triangles0 = last[0]
    settle(2500)  # more than two 1 s ticks
    check("default off: no LOD state, no switch in the scene graph", lod.state_for_active_view() is None and not scene_has_switch())
    flags = frames()
    check("default off: orbit never draws boxes (%s)" % flags, not any(flags))
    check("default off: the status bar does not speak of a moving model", not any(said))
    a = coin.SoGetPrimitiveCountAction()
    a.apply(view.getSceneGraph())
    check("default off: scene primitive count unchanged (%d vs %d)" % (a.getTriangleCount(), triangles0),
          int(a.getTriangleCount()) == triangles0)

    # (b) opted in but the model has fewer bodies than the threshold
    prefs.SetBool("FastOrbit", True)
    prefs.SetInt("FastOrbitMinObjects", bodies + 1)
    settle(2500)
    check("opted in, below threshold (%d bodies < %d): not attached" % (bodies, bodies + 1), lod.state_for_active_view() is None)
    check("below threshold: orbit never draws boxes", not any(frames()))

    # (c) opted in at the threshold: boxes during motion, restore afterwards
    prefs.SetInt("FastOrbitMinObjects", bodies)
    state, t0 = None, time.perf_counter()
    while time.perf_counter() - t0 < 120:
        settle(500)
        state = lod.state_for_active_view()
        if state is not None and state._boxes_current():
            break
    check("opted in at threshold: attached with boxes ready (%d)" % (state.count if state else 0), state is not None and state._boxes_current())
    settle(800)
    said.clear()
    flags = frames()
    row["flags_opted_in"] = flags
    check("BUG-5006: the status bar says boxes are shown while the view moves (%s)" % said, sum(said) >= len(said) // 2)
    check("opted in: orbit frames draw boxes (%d of %d)" % (sum(flags), len(flags)), sum(flags) >= len(flags) // 2)
    restored("orbit")
    check("BUG-5006: the line goes when the view stops", not says_moving())
    a = coin.SoGetPrimitiveCountAction()
    a.apply(view.getSceneGraph())
    check("after orbit: primitive count intact (%d vs %d)" % (a.getTriangleCount(), triangles0), int(a.getTriangleCount()) == triangles0)

    # (d) every camera path ends in a restore: view presets (NaviCube), zoom (wheel), pan, position-only changes
    paths = {
        "front": lambda: view.viewFront(), "top": lambda: view.viewTop(), "rear": lambda: view.viewRear(),
        "right": lambda: view.viewRight(), "isometric": lambda: view.viewIsometric(),
        "wheel zoom": lambda: camera.scaleHeight(0.8) if hasattr(camera, "scaleHeight") else view.setCameraOrientation((0, 0, 0, 1)),
        "pan": lambda: camera.position.setValue(camera.position.getValue()[0] + 5.0, camera.position.getValue()[1], camera.position.getValue()[2]),
        "spacemouse-style": lambda: (camera.orientation.setValue(coin.SbRotation(coin.SbVec3f(1, 0, 0), 0.2) * camera.orientation.getValue()),
                                     camera.position.setValue(camera.position.getValue()[0], camera.position.getValue()[1] + 3.0, camera.position.getValue()[2])),
    }
    for name, move in paths.items():
        st = lod.state_for_active_view()
        before_settles = st.settles
        move()
        cw.repaint()
        app.processEvents()
        row.setdefault("paths", {})[name] = bool(st.last_use_boxes)
        restored("path '%s'" % name)
        check("path '%s': settle counted" % name, st.settles > before_settles or not row["paths"][name])
    print("M4PC policy paths", row.get("paths"), flush=True)

    # (e) never during sketch edit
    created = None
    try:
        created = doc.addObject("Sketcher::SketchObject", "M4PCSketch")  # BUG-2215 can raise here
        doc.recompute()
        sketch = created
    except Exception as exc:  # noqa: BLE001
        print("M4PC could not create a sketch (%s); editing an object that is already in the fixture" % exc, flush=True)
        sketch = None
    gdoc = FoamGui.getDocument(doc.Name)
    candidates = [created] if created is not None else []
    candidates += [o for o in doc.Objects if o.TypeId.startswith("Sketcher::")]
    candidates += [o for o in doc.Objects if hasattr(o, "Shape") and not hasattr(o, "Group")][:40]
    sketch = None
    for cand in candidates:
        try:
            if gdoc.getObject(cand.Name) is not None and gdoc.setEdit(cand.Name):
                sketch = cand
                break
        except Exception as exc:  # noqa: BLE001 - no view provider / not editable: try the next
            row.setdefault("edit_errors", []).append("%s: %s" % (cand.Name, exc))
            continue
    print("M4PC edit candidates", len(candidates), (row.get("edit_errors") or [])[:3], flush=True)
    row["edit_target"] = "%s (%s)" % (sketch.Name, sketch.TypeId) if sketch is not None else None
    settle(800)
    if sketch is None:
        # not a pass and not a failure: nothing editable could be opened (BUG-2215 blocks creating a sketch and the
        # fixture objects have no edit-capable view provider); test_interaction_lod covers the probe with fakes
        print("M4PC SKIPPED sketch-edit check: no object could be put in edit mode", flush=True)
        row["edit_check"] = "skipped"
    else:
        in_edit = FoamGui.getDocument(doc.Name).getInEdit() is not None
        check("an object is in edit mode (%s)" % row["edit_target"], in_edit)
        flags = frames()
        check("sketch edit: orbit never draws boxes (%s)" % flags, not any(flags))
        check("sketch edit: blocked reason reported (%r)" % lod.state_for_active_view().blocked, bool(lod.state_for_active_view().blocked))
        in_edit_state = lod.state_for_active_view()
        FoamGui.getDocument(doc.Name).resetEdit()
        # BUG-2605: the sketch added in (e) changed the document, so the boxes are rebuilt (two 1 s ticks plus
        # the build) before they can engage; wait for that as (c) does, and see the view kept its state
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < 120:
            settle(500)
            state = lod.state_for_active_view()
            if state is not None and state._boxes_current():
                break
        check("after sketch edit: the view keeps its LOD state and its boxes are current again (%.1f s)" % (
            time.perf_counter() - t0), state is not None and state is in_edit_state and state._boxes_current())
        flags = frames()
        check("after sketch edit: boxes engage again (%d)" % sum(flags), sum(flags) >= len(flags) // 2)
        restored("after sketch edit")

    # (f) never while a task dialog is open
    class _Dialog:
        def getStandardButtons(self):
            return 0x00400000  # Close

        def reject(self):
            FoamGui.Control.closeDialog()
            return True

    try:
        FoamGui.Control.showDialog(_Dialog())
        settle(500)
        flags = frames()
        check("task dialog open: orbit never draws boxes (%s)" % flags, not any(flags))
    finally:
        FoamGui.Control.closeDialog()
    settle(500)
    restored("after task dialog")

    # (g) opt out detaches
    prefs.SetBool("FastOrbit", False)
    settle(2500)
    check("opted out: detached and scene switch removed", lod.state_for_active_view() is None and not scene_has_switch())
    prefs.RemBool("FastOrbit")
    prefs.RemInt("FastOrbitMinObjects")
    if created is not None:
        doc.removeObject(created.Name)
    FoamApp.closeDocument(doc.Name)
    outp.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print("M4PC LOD: %d pass, %d fail" % tuple(tally), flush=True)
    return 0


if __name__ in ("__main__", "m4pc_lod_check"):
    sys.exit(main())
