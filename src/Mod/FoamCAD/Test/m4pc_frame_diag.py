# SPDX-License-Identifier: LGPL-2.1-or-later
"""M4P-C diagnostic (run in Distribution/gui_evidence.py): where does the 10k-body orbit frame time go?

Diagnostic only, not a gate. Env: M4PC_FILE (fixture), M4PC_OUT (json path), M4PC_EXP (comma list of
experiments to run after the baseline).
"""
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    from pivy import coin

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    out = {"exp": {}}
    path = os.environ.get("M4PC_FILE") or os.path.join(tempfile.gettempdir(), "foamcad-q20",
                                                       "q20_10000_lightweight.FCStd")
    outp = Path(os.environ["M4PC_OUT"])
    exps = [e for e in os.environ.get("M4PC_EXP", "").split(",") if e]

    def ms(t0):
        return (time.perf_counter() - t0) * 1000.0

    def settle(msec):
        end = time.perf_counter() + msec / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.005)

    def canvas():
        for w in window.findChildren(QtWidgets.QWidget):
            if w.isVisible() and w.inherits("QOpenGLWidget"):
                p = w.parentWidget()
                while p is not None and not p.inherits("Gui::View3DInventorViewer"):
                    p = p.parentWidget()
                if p is not None:
                    return w
        return None

    t0 = time.perf_counter()
    doc = FoamApp.openDocument(path)
    FoamApp.setActiveDocument(doc.Name)
    gdoc = FoamGui.getDocument(doc.Name)
    view = gdoc.ActiveView
    FoamGui.SendMsgToActiveView("ViewFit")
    view.viewIsometric()
    last = None
    deadline = time.perf_counter() + 120
    same = 0
    while time.perf_counter() < deadline:
        a = coin.SoGetPrimitiveCountAction()
        a.apply(view.getSceneGraph())
        cur = (int(a.getTriangleCount()), int(a.getLineCount()))
        same = same + 1 if cur == last else 0
        last = cur
        if same >= 4:
            break
        settle(250)
    out["ready_ms"] = round(ms(t0), 0)
    out["prims"] = last
    cw = canvas()
    out["canvas"] = [cw.width(), cw.height(), cw.devicePixelRatioF()]
    camera = view.getCameraNode()
    start = camera.orientation.getValue()

    def orbit(n=24):
        times = []
        for i in range(n):
            ang = 2 * 3.141592653589793 * (i + 1) / n
            turned = coin.SbRotation(coin.SbVec3f(0, 0, 1), ang) * start
            t = time.perf_counter()
            camera.orientation.setValue(turned)
            cw.repaint()
            app.processEvents()
            times.append(ms(t))
        camera.orientation.setValue(start)
        s = sorted(times)
        return {"median": round(statistics.median(times), 2), "p95": round(s[int(0.95 * (len(s) - 1))], 2),
                "max": round(max(times), 2)}

    def static(n=12):
        times = []
        for i in range(n):
            t = time.perf_counter()
            cw.repaint()
            app.processEvents()
            times.append(ms(t))
        return round(statistics.median(times), 2)

    def hist():
        counts = {}

        def pre(data, action, node):
            nm = node.getTypeId().getName().getString()
            counts[nm] = counts.get(nm, 0) + 1
            return coin.SoCallbackAction.CONTINUE

        cb = coin.SoCallbackAction()
        cb.addPreCallback(coin.SoNode.getClassTypeId(), pre, None)
        cb.apply(view.getSceneGraph())
        return counts

    settle(500)
    out["static_median"] = static()
    out["orbit_base"] = [orbit() for _ in range(3)]
    sg = view.getSceneGraph()
    out["root_type"] = sg.getTypeId().getName().getString()
    out["root_children"] = [sg.getChild(i).getTypeId().getName().getString() for i in range(sg.getNumChildren())]
    kids = []
    for i in range(sg.getNumChildren()):
        c = sg.getChild(i)
        nm = c.getName().getString() if hasattr(c, "getName") else ""
        n = c.getNumChildren() if hasattr(c, "getNumChildren") else -1
        kids.append((i, c.getTypeId().getName().getString(), nm, n))
    out["root_kids"] = kids
    print("M4PC base", out, flush=True)
    link = next(o for o in doc.Objects if o.TypeId == "App::Link")
    out["link_vp_props"] = {k: str(getattr(link.ViewObject, k, ""))[:40] for k in link.ViewObject.PropertiesList}

    def dump():
        outp.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        print("M4PC progress", sorted(out), sorted(out["exp"]), flush=True)

    dump()

    def run_exp(name, fn, undo):
        t = time.perf_counter()
        fn()
        settle(800)
        out["exp"][name] = {"apply_ms": round(ms(t), 0), "static": static(), "orbit": [orbit() for _ in range(3)]}
        dump()
        undo()
        settle(800)

    links = [o for o in doc.Objects if o.TypeId == "App::Link"]
    if "floor" in exps:
        # empty-scene floor: detach all viewprovider content from the render by hiding every link
        asm = next(o for o in doc.Objects if o.TypeId == "Assembly::AssemblyObject")

        def hide():
            asm.ViewObject.Visibility = False

        def show():
            asm.ViewObject.Visibility = True
        run_exp("floor_all_hidden", hide, show)
    if "shaded" in exps:
        props = [p for p in ("DisplayMode",) if hasattr(links[0].ViewObject, p)]
        out["has_displaymode"] = props
    if "wire" in exps:
        def a():
            for o in links:
                o.ViewObject.LineWidth = 1.0
        run_exp("linewidth1", a, lambda: None)
    if "trans" in exps:
        out["trans_sample"] = [links[0].ViewObject.Transparency, str(links[0].ViewObject.DrawStyle)]
    if "dm" in exps:
        modes = {}
        try:
            modes = {"Link_modes": links[0].ViewObject.listDisplayModes()}
        except Exception as exc:  # noqa: BLE001
            modes = {"err": str(exc)}
        out["modes"] = modes
        proxy = next((o for o in doc.Objects if o.TypeId == "Part::Feature" and o.Name.endswith("_LW")), None)
        if proxy is not None:
            out["proxy_modes"] = proxy.ViewObject.listDisplayModes()
            out["proxy_dm"] = proxy.ViewObject.DisplayMode
    if "hist" in exps:
        t = time.perf_counter()
        out["hist"] = hist()
        out["hist_ms"] = round(ms(t), 0)
    outp.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    FoamApp.closeDocument(doc.Name)
    print("M4PC DIAG: 1 pass, 0 fail", flush=True)
    print("[PASS] diag written", flush=True)
    return 0


if __name__ in ("__main__", "m4pc_frame_diag"):
    sys.exit(main())
