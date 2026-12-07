# SPDX-License-Identifier: LGPL-2.1-or-later
"""M4P-C diagnostic (run in Distribution/gui_evidence.py): render cost of box representations (not a gate)."""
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
    from foamcad.cad import body_bounds as bb

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    outp = Path(os.environ["M4PC_OUT"])
    folder = Path(os.environ["LOCALAPPDATA"]) / "Temp" / "foamcad-q20"
    out = {}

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

    FoamApp.ParamGet(lod.ROOT).SetBool("FastOrbit", True)
    doc = FoamApp.openDocument(str(folder / "q20_10000_lightweight.FCStd"))
    FoamApp.setActiveDocument(doc.Name)
    view = FoamGui.getDocument(doc.Name).ActiveView
    FoamGui.SendMsgToActiveView("ViewFit")
    view.viewIsometric()
    settle(40000)
    state = lod.state_for_active_view()
    t0 = time.perf_counter()
    while state is None or not state._boxes_current():
        settle(500)
        state = lod.state_for_active_view()
        if time.perf_counter() - t0 > 90:
            break
    cw = canvas()
    camera = view.getCameraNode()
    start = camera.orientation.getValue()
    bounds = [b for b in (bb.body_bounds(o) for o in bb.visible_bodies(doc)) if b]
    out["boxes"] = len(bounds)

    def orbit(n=24):
        times = []
        for i in range(n):
            ang = 2 * 3.141592653589793 * (i + 1) / n
            turned = coin.SbRotation(coin.SbVec3f(0, 0, 1), ang) * start
            t = time.perf_counter()
            camera.orientation.setValue(turned)
            cw.repaint()
            app.processEvents()
            times.append((time.perf_counter() - t) * 1000.0)
        camera.orientation.setValue(start)
        s = sorted(times)
        return [round(statistics.median(times), 2), round(s[int(round(0.95 * (len(s) - 1)))], 2)]

    def corners(b):
        x0, y0, z0, x1, y1, z1 = b
        return [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]

    TRI = ((0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (3, 7, 6), (3, 6, 2), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5))
    QUAD = ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (3, 7, 6, 2), (0, 4, 7, 3), (1, 2, 6, 5))

    def shared(faces, hints_solid, lit, convex=False):
        pts, idx = [], []
        for b in bounds:
            base = len(pts)
            pts.extend(corners(b))
            for f in faces:
                idx.extend([base + k for k in f] + [-1])
        sep = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        sep.addChild(pick)
        mat = coin.SoMaterial()
        mat.diffuseColor = (0.62, 0.67, 0.74)
        sep.addChild(mat)
        if not lit:
            lm = coin.SoLightModel()
            lm.model = coin.SoLightModel.BASE_COLOR
            sep.addChild(lm)
        h = coin.SoShapeHints()
        h.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
        if hints_solid:
            h.shapeType = coin.SoShapeHints.SOLID
        if convex:
            h.faceType = coin.SoShapeHints.CONVEX
        sep.addChild(h)
        c = coin.SoCoordinate3()
        c.point.setValues(0, len(pts), pts)
        sep.addChild(c)
        fs = coin.SoIndexedFaceSet()
        fs.coordIndex.setValues(0, len(idx), idx)
        sep.addChild(fs)
        return sep

    def points_only():
        sep = coin.SoSeparator()
        mat = coin.SoMaterial()
        mat.diffuseColor = (0.62, 0.67, 0.74)
        sep.addChild(mat)
        lm = coin.SoLightModel()
        lm.model = coin.SoLightModel.BASE_COLOR
        sep.addChild(lm)
        ds = coin.SoDrawStyle()
        ds.pointSize = 3
        sep.addChild(ds)
        c = coin.SoCoordinate3()
        pts = [((b[0] + b[3]) / 2, (b[1] + b[4]) / 2, (b[2] + b[5]) / 2) for b in bounds]
        c.point.setValues(0, len(pts), pts)
        sep.addChild(c)
        sep.addChild(coin.SoPointSet())
        return sep

    variants = {
        "empty_boxes": lambda: coin.SoSeparator(),
        "points": points_only,
    }
    saved = [state.boxes.getChild(i) for i in range(state.boxes.getNumChildren())]
    out["current_boxes"] = []
    for _ in range(3):
        settle(700)
        out["current_boxes"].append(orbit())
    for name, make in variants.items():
        t = time.perf_counter()
        node = make()
        build_ms = (time.perf_counter() - t) * 1000.0
        state.boxes.removeAllChildren()
        state.boxes.addChild(node)
        res = []
        for _ in range(3):
            settle(700)
            res.append(orbit())
        out[name] = {"build_ms": round(build_ms), "median_p95": res}
        print("M4PC variant", name, out[name], flush=True)
        outp.write_text(json.dumps(out, indent=1), encoding="utf-8")
    state.boxes.removeAllChildren()
    for node in saved:
        state.boxes.addChild(node)
    FoamApp.ParamGet(lod.ROOT).SetBool("FastOrbit", False)
    settle(2500)
    out["full_scene"] = []
    for _ in range(3):
        settle(700)
        out["full_scene"].append(orbit())
    FoamApp.ParamGet(lod.ROOT).SetBool("FastOrbit", True)
    FoamApp.closeDocument(doc.Name)
    empty = FoamApp.newDocument("M4PCEmpty2")
    FoamApp.setActiveDocument(empty.Name)
    settle(1200)
    view = FoamGui.getDocument(empty.Name).ActiveView
    cw = canvas()
    camera = view.getCameraNode()
    start = camera.orientation.getValue()
    out["floor_empty"] = [orbit() for _ in range(3)]
    FoamApp.closeDocument(empty.Name)
    outp.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("M4PC VARIANT: 1 pass, 0 fail", flush=True)
    print("[PASS] variants measured", flush=True)
    return 0


if __name__ in ("__main__", "m4pc_variant_diag"):
    sys.exit(main())
