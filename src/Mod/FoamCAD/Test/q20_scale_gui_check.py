# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: large assemblies (Q20 / AS-8 / UX-0.8-0.9) in the live GUI.

Part 1, the ribbon: Assembly > Large assemblies > Lightweight / Suppress component / Large-assembly
mode, driven as real ribbon buttons and the Options dock, on a 120-occurrence assembly built here.
Part 2, the measurements: each saved fixture (exact and lightweight, separate rows) is opened in
the GUI and the visible triangle count (Coin scene graph) and the orbit frame time (programmatic
camera rotation, median / p95) are recorded into ``q20_gui_results.json`` beside the headless
results. Sizes come from FOAMCAD_Q20_GUI_SIZES (default "100,1000"); a size whose fixture file
is absent is recorded as not measured. FOAMCAD_Q20_OUT is the folder for the results file.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
import tempfile
import statistics
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    for path in (str(src), str(src / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from Gui.commands import invoke
    from foamcad.cad import assembly_scale
    import q20_scale_fixture as fixture

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        line = "[%s] %s" % ("PASS" if condition else "FAIL", label)
        print(line, flush=True)
        try:  # a hard crash of the app loses stdout; this file keeps the last step reached
            with open(os.path.join(os.environ.get("FOAMCAD_Q20_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-q20_scale_gui_check")), "q20_gui_progress.log"),
                      "a", encoding="utf-8") as handle:
                handle.write(line + chr(10))
        except OSError:
            pass

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def select(*objects):
        FoamGui.Selection.clearSelection()
        for obj in objects:
            FoamGui.Selection.addSelection(obj)

    def press(name):
        control = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
        check("ribbon button %s exists" % name, control is not None)
        control.click()
        settle()

    def options():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def commit():
        dock = options()
        dock._foamcad_apply_button.click()
        settle(0.6)

    out_dir = Path(os.environ.get("FOAMCAD_Q20_OUT", str(fixture.default_dir()))).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = []
    results_path = out_dir / "q20_gui_results.json"

    def save_results():
        results_path.write_text(json.dumps({"cases": cases}, indent=1), encoding="utf-8")

    doc = FoamApp.newDocument("Q20GUI")
    try:
        # ---------------------------------------------------------------- the ribbon
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.activateWorkbench("AssemblyWorkbench")
        settle(0.5)
        built = fixture.build_assembly(doc, 120)
        asm = doc.getObject(built["assembly"])
        links = assembly_scale.occurrences(asm)
        run("CAD.ASSEMBLY.GROUND", assembly=asm.Name, target=links[0].Name)
        for index in (1, 2, 3):
            run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm.Name, joint_type="Fixed",
                reference1=links[index - 1].Name, reference2=links[index].Name,
                name="J%03d" % index, keep_position=True)
        FoamGui.SendMsgToActiveView("ViewFit")
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None:
            for index in range(tabs.count()):
                if tabs.tabText(index) == "Assembly":
                    tabs.setCurrentIndex(index)
        settle(0.5)
        check("Assembly ribbon has the Large assemblies group", window.findChild(
            QtWidgets.QWidget, "FoamCADRibbonGroup_Assembly_Large_assemblies") is not None
            or window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_AssemblyLargeMode")
            is not None)

        # Lightweight on a selection.
        chosen = links[5:9]
        exact_before = [o.LinkedObject.Name for o in chosen]
        select(*chosen)
        press("FoamCAD_AssemblyLightweight")  # PLAN-021 A5-19: a selection toggles at once, no form
        settle(1.0)
        check("Lightweight on a selection makes the 4 selected components lightweight, the rest stay exact",
              all(assembly_scale.is_lightweight(o) for o in chosen)
              and not any(assembly_scale.is_lightweight(o) for o in links[:5] + links[9:]))
        check("the exact shape of each is remembered",
              [assembly_scale.exact_source_name(o) for o in chosen] == exact_before)
        FoamGui.runCommand("Std_Undo", 0)
        settle(0.4)
        check("one Undo restores the four to exact",
              not any(assembly_scale.is_lightweight(o) for o in links))

        # With nothing selected Lightweight still opens its form (A5-19).
        FoamGui.Selection.clearSelection()
        press("FoamCAD_AssemblyLightweight")
        dock = options()
        check("Lightweight with no selection opens the Options dock", dock is not None and dock.isVisible())
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("Lightweight options show Show as and Apply to (%s)" % sorted(fields),
              {"representation", "scope"} <= set(fields))
        if dock is not None and hasattr(dock, "_foamcad_close"):
            dock._foamcad_close()
            settle()

        # Suppress / unsuppress a selection: one click each way (A5-19).
        select(links[2], links[3])
        press("FoamCAD_AssemblySuppressComponent")
        settle(1.0)
        check("one click suppresses both components", assembly_scale.is_suppressed(links[2])
              and assembly_scale.is_suppressed(links[3]))
        select(links[2], links[3])
        press("FoamCAD_AssemblySuppressComponent")
        settle(1.0)
        check("the same button on suppressed components brings them back",
              not assembly_scale.is_suppressed(links[2]) and not assembly_scale.is_suppressed(links[3]))

        # Large-assembly mode: threshold below the count, notice appears.
        select(asm)
        press("FoamCAD_AssemblyLargeMode")
        dock = options()
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("Large-assembly mode options show the threshold and the switch (%s)" % sorted(fields),
              {"threshold", "enabled"} <= set(fields))
        if "threshold" in fields:
            fields["threshold"][0].setValue(50)
        commit()
        state = assembly_scale.large_mode_state(asm)
        check("large mode is on above the threshold", state.get("active") and
              all(assembly_scale.is_lightweight(o) for o in links))
        notice = assembly_scale.large_mode_notice(asm)
        check("the notice names the mode and the count (%s)" % notice[:60],
              bool(notice) and "120" in notice)
        view = FoamGui.ActiveDocument.ActiveView.graphicsView()
        banner = view.findChild(QtWidgets.QLabel, "FoamCADLargeModeBanner")
        print("[INFO] window active", FoamGui.getMainWindow().isActiveWindow(), "active sub window",
              FoamGui.getMainWindow().centralWidget().activeSubWindow() is not None, "current sub window",
              FoamGui.getMainWindow().centralWidget().currentSubWindow() is not None, flush=True)
        check("the notice is pinned over the 3D view", banner is not None and banner.isVisible())
        check("the notice does not take mouse input (never blocks picking)", banner is not None
              and banner.testAttribute(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.WA_TransparentForMouseEvents))
        check("the grounded component is still shown exact or lightweight but present",
              links[0].Name in {o.Name for o in assembly_scale.occurrences(asm)})
        FoamGui.runCommand("Std_Undo", 0)
        settle(0.4)
        check("one Undo takes large mode and its lightweight set away",
              not assembly_scale.large_mode_state(asm).get("active")
              and not any(assembly_scale.is_lightweight(o) for o in links))
    except Exception:
        traceback.print_exc()
        check("ribbon part completes without exception", False)
    finally:
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)

    # ---------------------------------------------------------------- the measurements
    try:
        from pivy import coin
        sizes = [int(s) for s in os.environ.get("FOAMCAD_Q20_GUI_SIZES", "100,1000").split(",") if s]
        frames = int(os.environ.get("FOAMCAD_Q20_ORBIT_FRAMES", "48"))
        directory = Path(os.environ.get("FOAMCAD_Q20_DIR", str(fixture.default_dir())))
        for total in sizes:
            if not fixture.fixture_path(total, "lightweight", directory).is_file():  # as BUG-3042
                fixture.write_fixtures(total, directory)
            for mode in ("exact", "lightweight"):
                path = fixture.fixture_path(total, mode, directory)
                case = {"total": total, "mode": mode}
                cases.append(case)
                if not path.is_file():
                    case["error"] = "fixture not found, not measured"
                    check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % path, False)
                    save_results()
                    continue
                started = time.perf_counter()
                opened = FoamApp.openDocument(str(path))
                FoamApp.setActiveDocument(opened.Name)
                settle(0.5)
                case["load_s"] = round(time.perf_counter() - started, 3)
                gdoc = FoamGui.getDocument(opened.Name)
                view = gdoc.ActiveView
                FoamGui.SendMsgToActiveView("ViewFit")
                view.viewIsometric()
                settle(0.5)
                # BUG-753: the count differed between runs (22,610 vs 10,850 for 1,000 lightweight) because it was
                # read while the view providers were still building their scene graphs. Wait for the count to
                # hold still, and record every sample so a run that never settles says so.
                samples = []
                deadline = time.time() + float(os.environ.get("FOAMCAD_Q20_SETTLE_S", "120"))
                while time.time() < deadline:
                    action = coin.SoGetPrimitiveCountAction()
                    action.apply(view.getSceneGraph())
                    samples.append((int(action.getTriangleCount()), int(action.getLineCount())))
                    if len(samples) >= 3 and len(set(samples[-3:])) == 1:
                        break
                    settle(1.0)
                case["coin_triangles"], case["coin_lines"] = samples[-1]
                case["coin_samples"] = samples[-8:]
                case["coin_settled"] = len(samples) >= 3 and len(set(samples[-3:])) == 1
                camera = view.getCameraNode()
                start = camera.orientation.getValue()
                focal = camera.focalDistance.getValue()
                times = []
                for index in range(frames):
                    angle = 2 * 3.141592653589793 * (index + 1) / frames
                    turned = coin.SbRotation(coin.SbVec3f(0, 0, 1), angle) * start
                    t0 = time.perf_counter()
                    camera.orientation.setValue(turned)
                    view.redraw() if hasattr(view, "redraw") else None
                    app.processEvents()
                    times.append((time.perf_counter() - t0) * 1000.0)
                camera.orientation.setValue(start)
                case["orbit_ms"] = {"median": round(statistics.median(times), 2),
                                    "p95": round(fixture.percentile(times, 0.95), 2),
                                    "frames": frames}
                case["memory"] = fixture.process_memory_mb()
                check("%d %s: Coin triangle count settled (%s)" % (total, mode, case["coin_samples"][-3:]),
                      case["coin_settled"])
                check("%d %s: %d Coin triangles, orbit median %.1f ms / p95 %.1f ms" % (
                    total, mode, case["coin_triangles"], case["orbit_ms"]["median"],
                    case["orbit_ms"]["p95"]), case["coin_triangles"] > 0)
                FoamApp.closeDocument(opened.Name)
                settle(0.3)
                save_results()
    except Exception:
        traceback.print_exc()
        check("measurement part completes without exception", False)
        if cases:
            cases[-1].setdefault("error", "measurement aborted, see log")
    save_results()
    print("Q20 SCALE GUI: %d pass, %d fail (results: %s)" % (passed, failed, results_path), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "q20_scale_gui_check"):
    sys.exit(main())
