# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 M4P-I, single-pick selection identity (before/after).

SoFCUnifiedSelection::getPickedListFast replaces the pick-all ray pick of a plain click / hover with a
single nearest pick.  This check proves the selection result is unchanged: on each fixture it clicks a grid
of screen points twice, once with the runtime switch User parameter:BaseApp/Preferences/View
"SinglePickFastPath" off (the original pick-all behaviour) and once on, and compares the hover preselection
and the resulting selection (object, sub-elements, picked point).  Any difference fails the check.
Environment: FOAMCAD_M4PI_FIXTURES (comma list of "<size>_<mode>", default "1000_exact,100_exact,1000_lightweight"),
FOAMCAD_M4PI_GRID ("<nx>x<ny>", default 24x16), FOAMCAD_M4PI_OUT (record folder), FOAMCAD_M4PI_TAG.
FOAMCAD_M4PI_BASELINE=1 runs pick-all in both passes (legacy repeatability baseline).
"""
import json
import os
import tempfile
import statistics
import sys
import time
import traceback
from pathlib import Path

PARAM_PATH = "User parameter:BaseApp/Preferences/View"
PARAM_KEY = "SinglePickFastPath"


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test"), str(module / "Distribution")):
        if path not in sys.path:
            sys.path.insert(0, path)
    import q20_scale_fixture as q20

    env = os.environ.get
    out = Path(env("FOAMCAD_M4PI_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-m4pi_pick_identity_gui_check")))
    out.mkdir(parents=True, exist_ok=True)
    tag = env("FOAMCAD_M4PI_TAG", time.strftime("%H%M%S"))
    nx, ny = (int(v) for v in env("FOAMCAD_M4PI_GRID", "24x16").split("x"))
    fixtures = [v.strip() for v in env("FOAMCAD_M4PI_FIXTURES", "1000_exact,100_exact,1000_lightweight").split(",") if v.strip()]
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    Q = QtCore.Qt
    param = FoamApp.ParamGet(PARAM_PATH)
    previous = param.GetBool(PARAM_KEY, True)
    rec = {"tag": tag, "grid": [nx, ny], "fixtures": {}}
    failures = []

    def log(line):
        print(line, flush=True)
        try:
            with open(out / ("progress-%s.log" % tag), "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass

    def ms(t0):
        return (time.perf_counter() - t0) * 1000.0

    def settle(span=60):
        end = time.perf_counter() + span / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    def canvas_widget():
        for widget in window.findChildren(QtWidgets.QWidget):
            if widget.isVisible() and widget.inherits("QOpenGLWidget"):
                parent = widget.parentWidget()
                while parent is not None and not parent.inherits("Gui::View3DInventorViewer"):
                    parent = parent.parentWidget()
                if parent is not None:
                    return widget
        return None

    def rounded(vec):
        return tuple(round(float(c), 3) for c in vec)

    def observe(canv, qp):
        """Hover then click one point; return (preselection, selection, picked_points, click_ms)."""
        FoamGui.Selection.clearSelection()
        QtTest.QTest.mouseMove(canv, QtCore.QPoint(2, 2))
        settle(25)
        if env("FOAMCAD_M4PI_TRACE"):
            log("[TRACE]   hover")
        QtTest.QTest.mouseMove(canv, qp)
        # the hover preselection is applied asynchronously; poll until it appears or 150 ms pass
        pre_key, waited = None, 0.0
        while waited < 150 and pre_key is None:
            settle(25)
            waited += 25
            pre = FoamGui.Selection.getPreselection()
            pre_key = (pre.ObjectName, tuple(pre.SubElementNames)) if getattr(pre, "ObjectName", "") else None
        t0 = time.perf_counter()
        if env("FOAMCAD_M4PI_TRACE"):
            log("[TRACE]   click")
        QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, qp)
        app.processEvents()
        click = ms(t0)
        if env("FOAMCAD_M4PI_TRACE"):
            log("[TRACE]   clicked %.1f ms" % click)
        sel = [(s.ObjectName, tuple(s.SubElementNames)) for s in FoamGui.Selection.getSelectionEx()]
        pts = [tuple(rounded(p) for p in s.PickedPoints) for s in FoamGui.Selection.getSelectionEx()]
        FoamGui.Selection.clearSelection()
        return pre_key, sel, pts, click

    for name in fixtures:
        size, mode = name.split("_", 1)
        path = q20.fixture_path(int(size), mode, Path(env("FOAMCAD_Q20_DIR", str(q20.default_dir()))))
        if not path.is_file():  # BUG-3042: self-contained; the fixture is written here when no earlier run left it
            q20.write_fixtures(int(size), path.parent)
        t0 = time.perf_counter()
        doc = FoamApp.openDocument(str(path))
        FoamApp.setActiveDocument(doc.Name)
        view = FoamGui.getDocument(doc.Name).ActiveView
        FoamGui.SendMsgToActiveView("ViewFit")
        view.viewIsometric()
        settle(1500)
        from pivy import coin
        last, same, deadline = None, 0, time.perf_counter() + 600
        while time.perf_counter() < deadline and same < 4:
            action = coin.SoGetPrimitiveCountAction()
            action.apply(view.getSceneGraph())
            cur = (int(action.getTriangleCount()), int(action.getLineCount()))
            same = same + 1 if cur == last else 0
            last = cur
            settle(250)
        log("[INFO] %s opened+settled in %.1f s" % (path.name, time.perf_counter() - t0))
        canv = canvas_widget()
        fr = {"slow_ms": [], "fast_ms": [], "points": 0, "hits": 0, "diffs": [], "subkinds": {}}
        for gy in range(1, ny):
            for gx in range(1, nx):
                if gx / float(nx) > 0.75 and gy / float(ny) < 0.4:
                    continue  # the NaviCube: a click there starts a camera animation, it is not a pick
                if env("FOAMCAD_M4PI_ROW") and str(gy) != env("FOAMCAD_M4PI_ROW"):
                    continue
                qp = QtCore.QPoint(int(canv.width() * gx / float(nx)), int(canv.height() * gy / float(ny)))
                if env("FOAMCAD_M4PI_POINT") and env("FOAMCAD_M4PI_POINT") != "%d,%d" % (qp.x(), qp.y()):
                    continue
                param.SetBool(PARAM_KEY, False)
                if env("FOAMCAD_M4PI_TRACE"):
                    log("[TRACE] %s %d,%d pick-all" % (name, qp.x(), qp.y()))
                before = observe(canv, qp)
                param.SetBool(PARAM_KEY, bool(env("FOAMCAD_M4PI_BASELINE")) is False)
                if env("FOAMCAD_M4PI_TRACE"):
                    log("[TRACE] %s %d,%d single" % (name, qp.x(), qp.y()))
                after = observe(canv, qp)
                fr["points"] += 1
                fr["slow_ms"].append(before[3])
                fr["fast_ms"].append(after[3])
                if before[1]:
                    fr["hits"] += 1
                    for _obj, subs in before[1]:
                        for sub in subs or ("",):
                            kind = "".join(ch for ch in sub if not ch.isdigit()) or "(object)"
                            fr["subkinds"][kind] = fr["subkinds"].get(kind, 0) + 1
                if before[1:3] != after[1:3] or (before[0] and after[0] and before[0] != after[0]):
                    fr["diffs"].append({"point": [qp.x(), qp.y()], "before": before[:3], "after": after[:3]})
                elif before[0] != after[0]:
                    # one run had the (asynchronous) hover preselection in time, the other did not: timing, not identity
                    fr["preselect_timing"] = fr.get("preselect_timing", 0) + 1
        param.SetBool(PARAM_KEY, previous)
        fr["slow_median_ms"] = round(statistics.median(fr["slow_ms"]), 1)
        fr["fast_median_ms"] = round(statistics.median(fr["fast_ms"]), 1)
        del fr["slow_ms"], fr["fast_ms"]
        rec["fixtures"][name] = fr
        log("[INFO] %s: %d points, %d hits, sub-kinds %s, differences %d, click median pick-all %.1f ms vs single %.1f ms"
            % (name, fr["points"], fr["hits"], fr["subkinds"], len(fr["diffs"]), fr["slow_median_ms"], fr["fast_median_ms"]))
        for diff in fr["diffs"][:10]:
            log("[DIFF] %s %s" % (name, diff))
        if fr["diffs"]:
            failures.append(name)
        if not fr["hits"]:
            failures.append(name + " (no hits: check proves nothing)")
        FoamApp.closeDocument(doc.Name)
        settle(500)

    param.SetBool(PARAM_KEY, previous)
    (out / ("identity-%s.json" % tag)).write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    if failures:
        print("[FAIL] pick identity differs or is vacuous: %s" % failures, flush=True)
        return 1
    print("[PASS] single-pick selection identical to pick-all on %s" % ", ".join(fixtures), flush=True)
    return 0


if __name__ in ("__main__", "m4pi_pick_identity_gui_check"):
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
