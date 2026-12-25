# SPDX-License-Identifier: LGPL-2.1-or-later
"""W3 N9-21 (PLAN-015 M4, practical scale): the Q20 scale rows measured in the live GUI.

Run in Distribution/gui_evidence.py. For every (size, mode) fixture (``FOAMCAD_Q20_DIR``; a missing one is
written first, in a child FoamCADCmd; sizes from ``W3S_SIZES``, default "100,1000"; modes exact and lightweight are separate
rows) the script records, one row per case:

  open       FoamApp.openDocument, and the event-loop time until the Coin triangle count stops changing
  tree       cost of the native-tree state overlay (Gui.native_tree_states.states_for) and the tree item count
  orbit      programmatic camera rotation, median / p95 frame ms (as q20_scale_gui_check)
  select     real QTest mouse clicks on the 3D viewport at occurrence centres; ms from click to selection
  isolate    FoamCAD_AssemblyIsolate / Exit isolation on one selected occurrence
  section    ticking the Section dock's "Clip the view" box, then one redraw
  edit       CAD.ASSEMBLY.DRAG (commit) of one occurrence through the GUI entry point, one undo step
  solve      CAD.ASSEMBLY.SOLVE
  save       DOC.SAVE_AS
  close      closeDocument; private bytes before the open and after the close (+ settle, gc)

A step that raises is recorded with its error (never skipped silently); the oracle is that the step ran and,
where it changes state, that its effect is visible (selection arrived, isolation hid the others, the edit moved
the occurrence, undo put it back). Times are recorded, no pass bar is invented here (budgets: N9-20).
Result: ``W3S_OUT`` folder / w3_scale_gui.json (written after every case).
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import gc
import json
import os
import statistics
import sys
import tempfile
import time
import traceback
from pathlib import Path


def private_mib():
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("pf", wintypes.DWORD), ("peak", ctypes.c_size_t),
                    ("ws", ctypes.c_size_t), ("a", ctypes.c_size_t), ("b", ctypes.c_size_t),
                    ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("private", ctypes.c_size_t),
                    ("e", ctypes.c_size_t)]

    counters = PMC()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL("psapi")
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
    return round(counters.private / 1048576.0, 1), round(counters.ws / 1048576.0, 1)


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    for path in (str(src), str(src / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from pivy import coin

    from Gui.commands import invoke
    from foamcad.cad import assembly_scale
    from foamcad.cad.units import Quantity
    import q20_scale_fixture as fixture

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.2):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    out_dir = Path(os.environ.get("W3S_OUT", tempfile.gettempdir())).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / "w3_scale_gui.json"
    directory = Path(os.environ.get("FOAMCAD_Q20_DIR", str(fixture.default_dir())))
    sizes = [int(s) for s in os.environ.get("W3S_SIZES", "100,1000").split(",") if s]
    frames = int(os.environ.get("W3S_ORBIT_FRAMES", "48"))
    clicks = int(os.environ.get("W3S_CLICKS", "12"))
    settle_cap = float(os.environ.get("W3S_SETTLE_S", "90"))
    modes = [m for m in os.environ.get("W3S_MODES", "exact,lightweight").split(",") if m]
    skip = {x for x in os.environ.get("W3S_SKIP", "").split(",") if x}
    profile_on = os.environ.get("W3S_PROFILE") == "1"
    cases = []

    def save():
        results_path.write_text(json.dumps({"cases": cases}, indent=1), encoding="utf-8")

    def timed(row, key, fn):
        """Run fn, record seconds under row[key]; a raise is recorded as row[key + '_error']."""
        started = time.perf_counter()
        try:
            value = fn()
        except Exception as exc:  # noqa: BLE001 - recorded, not hidden
            row[key + "_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
            traceback.print_exc()
            value = None
        row[key + "_s"] = round(time.perf_counter() - started, 3)
        save()  # a session killed at the wrapper's time limit keeps every step finished so far
        return value

    def profiled(label, fn):
        """fn(), under cProfile when W3S_PROFILE=1; the top cumulative Python functions go to <out>/profile_<label>.txt."""
        if not profile_on:
            return fn()
        import cProfile
        import io
        import pstats
        prof = cProfile.Profile()
        prof.enable()
        try:
            return fn()
        finally:
            prof.disable()
            buf = io.StringIO()
            pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(30)
            (out_dir / ("profile_%s.txt" % label)).write_text(buf.getvalue(), encoding="utf-8")

    def viewport():
        mdi = window.findChild(QtWidgets.QMdiArea)
        sub = mdi.currentSubWindow() if mdi is not None else None
        view = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
        return view.viewport() if view is not None else None

    def click_at(widget, x, y, probe=None):
        FoamGui.Selection.clearSelection()
        started = time.perf_counter()
        QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, QtCore.QPoint(int(x), int(y)))
        deadline = started + 5.0
        while time.perf_counter() < deadline:
            app.processEvents()
            if FoamGui.Selection.getSelectionEx():
                break
        elapsed = (time.perf_counter() - started) * 1000.0
        got = [s.ObjectName for s in FoamGui.Selection.getSelectionEx()]
        if not got and probe is not None:
            probe(elapsed)  # nothing selected: ask the scene whether anything was under the pixel at all
        return elapsed, got

    FoamGui.activateWorkbench("AssemblyWorkbench")
    settle(0.5)
    try:
        # One open/close of the smallest lightweight fixture first: the first document of a session pays for
        # one-off initialisation (GL, Python imports), which would otherwise show as the first row's "residual".
        warm = fixture.fixture_path(min(sizes), "lightweight", directory)
        if warm.is_file() or not fixture.write_in_child(min(sizes), warm):
            wdoc = FoamApp.openDocument(str(warm))
            FoamApp.setActiveDocument(wdoc.Name)
            settle(1.5)
            FoamApp.closeDocument(wdoc.Name)
            settle(1.0)
            gc.collect()
        for total in sizes:
            for mode in modes:
                row = {"total": total, "mode": mode, "route": "FoamApp.openDocument + QTest mouse clicks + "
                       "ribbon-registered commands + Gui.commands.invoke"}
                cases.append(row)
                path = fixture.fixture_path(total, mode, directory)
                why = "" if path.is_file() else fixture.write_in_child(total, path)
                if why:
                    row["error"] = "fixture %s missing and could not be written: %s" % (path, why)
                    check("%d %s: fixture exists (%s)" % (total, mode, why), False)
                    save()
                    continue
                gc.collect()
                settle(0.5)
                row["private_before_mib"], row["ws_before_mib"] = private_mib()
                # ---------------------------------------------------------------- open
                doc = timed(row, "open", lambda: FoamApp.openDocument(str(path)))
                if doc is None:
                    check("%d %s: opens" % (total, mode), False)
                    save()
                    continue
                FoamApp.setActiveDocument(doc.Name)
                gdoc = FoamGui.getDocument(doc.Name)
                view = gdoc.ActiveView
                FoamGui.SendMsgToActiveView("ViewFit")
                view.viewIsometric()
                started = time.perf_counter()
                samples = []
                deadline = time.time() + settle_cap
                while time.time() < deadline:
                    action = coin.SoGetPrimitiveCountAction()
                    action.apply(view.getSceneGraph())
                    samples.append(int(action.getTriangleCount()))
                    if len(samples) >= 3 and len(set(samples[-3:])) == 1:
                        break
                    settle(1.0)
                FoamGui.SendMsgToActiveView("ViewFit")  # the first fit ran on a scene graph still being built
                view.viewIsometric()
                settle(0.5)
                row["settle_s"] = round(time.perf_counter() - started, 2)
                row["coin_triangles"] = samples[-1]
                row["coin_settled"] = len(samples) >= 3 and len(set(samples[-3:])) == 1
                row["private_after_open_mib"], row["ws_after_open_mib"] = private_mib()
                asm = doc.getObject("Assembly")
                links = assembly_scale.occurrences(asm)
                row["occurrences"] = len(links)
                row["lightweight_occurrences"] = sum(1 for o in links if assembly_scale.is_lightweight(o))
                check("%d %s: opened, %d occurrences, %d lightweight" % (
                    total, mode, row["occurrences"], row["lightweight_occurrences"]),
                    row["occurrences"] == total and row["lightweight_occurrences"] == (
                        total if mode == "lightweight" else 0))
                # ---------------------------------------------------------------- tree
                from Gui import native_tree_states
                states = timed(row, "tree_states", lambda: native_tree_states.states_for(doc))
                row["tree_states_rows"] = len(states) if states is not None else None
                tree_items = [0]

                def count_tree():
                    for tree in window.findChildren(QtWidgets.QTreeWidget):
                        if tree.objectName() in ("", "Gui::TreeWidget") or "Tree" in type(tree).__name__:
                            n = 0
                            it = QtWidgets.QTreeWidgetItemIterator(tree)
                            while it.value():
                                n += 1
                                it += 1
                            tree_items[0] = max(tree_items[0], n)
                timed(row, "tree_items", count_tree)
                row["tree_items"] = tree_items[0]
                # ---------------------------------------------------------------- orbit
                camera = view.getCameraNode()
                start = camera.orientation.getValue()
                times = []
                for index in range(frames):
                    angle = 2 * 3.141592653589793 * (index + 1) / frames
                    t0 = time.perf_counter()
                    camera.orientation.setValue(coin.SbRotation(coin.SbVec3f(0, 0, 1), angle) * start)
                    app.processEvents()
                    times.append((time.perf_counter() - t0) * 1000.0)
                camera.orientation.setValue(start)
                row["orbit_ms"] = {"median": round(statistics.median(times), 2),
                                   "p95": round(fixture.percentile(times, 0.95), 2), "frames": frames}
                settle(0.3)
                # ---------------------------------------------------------------- select (real clicks)
                widget = viewport()
                hits, ms, wrong = 0, [], 0
                if widget is not None:
                    W, H = view.getSize()
                    tried = 0
                    considered = 0
                    for link in links[::max(1, len(links) // 400)]:
                        if tried >= clicks:
                            break
                        considered += 1
                        try:
                            base = link.Placement.Base
                            centre = FoamApp.Vector(base.x + 10, base.y + 10, base.z + 10)
                            x, y = view.getPointOnScreen(centre)
                        except Exception:  # noqa: BLE001
                            continue
                        if not (0 <= x < W and 0 <= y < H):
                            continue
                        tried += 1
                        def probe(elapsed, x=x, y=y):
                            try:
                                info = view.getObjectInfo((int(x), int(y)), 4.0)
                            except Exception as exc:  # noqa: BLE001
                                info = "error: %s" % exc
                            row.setdefault("select_misses", []).append(
                                {"pixel": [int(x), int(H - y - 1)], "view_size": [W, H],
                                 "ray_object": (info or {}).get("Object") if isinstance(info, dict) else info,
                                 "waited_ms": round(elapsed)})
                        if tried == 1:
                            elapsed, got = profiled("select_%d_%s" % (total, mode),
                                                    lambda: click_at(widget, x, H - y - 1, probe))
                        else:
                            elapsed, got = click_at(widget, x, H - y - 1, probe)
                        row.setdefault("select_all_ms", []).append(round(elapsed, 1))
                        if got:
                            hits += 1
                            ms.append(elapsed)
                    row["select"] = {"clicks": tried, "hits": hits,
                                     "ms_median": round(statistics.median(ms), 1) if ms else None,
                                     "ms_p95": round(fixture.percentile(ms, 0.95), 1) if ms else None,
                                     "ms_max": round(max(ms), 1) if ms else None,
                                     "note": "points in the viewport only; occurrences that cannot be seen "
                                             "(hidden behind others at this zoom) may miss"}
                check("%d %s: real clicks on the 3D view select something (%s)" % (
                    total, mode, row.get("select")), hits > 0)
                FoamGui.Selection.clearSelection()
                # ---------------------------------------------------------------- isolate
                target = links[min(2, len(links) - 1)]

                def isolate():
                    FoamGui.Selection.clearSelection()
                    FoamGui.Selection.addSelection(target)
                    FoamGui.runCommand("FoamCAD_AssemblyIsolate", 0)
                    settle(0.2)
                    hidden = sum(1 for o in links if not o.ViewObject.Visibility)
                    row["isolate_hidden"] = hidden
                    FoamGui.runCommand("FoamCAD_AssemblyExitIsolation", 0)
                    settle(0.2)
                if "isolate" in skip:
                    row["isolate_skipped"] = "W3S_SKIP"
                else:
                    timed(row, "isolate", lambda: profiled("isolate_%d_%s" % (total, mode), isolate))
                    shown = sum(1 for o in links if o.ViewObject.Visibility)
                    check("%d %s: isolate hid the others (%s hidden) and exit restored them (%d shown)" % (
                        total, mode, row.get("isolate_hidden"), shown),
                        row.get("isolate_hidden", 0) >= len(links) - 1 and shown >= len(links) - 1)
                # ---------------------------------------------------------------- section
                def section():
                    FoamGui.runCommand("FoamCAD_SectionPanel", 0)
                    settle(0.3)
                    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADSectionEdit")
                    if dock is None:
                        raise RuntimeError("Section dock FoamCADSectionEdit not found")
                    box = [b for b in dock.findChildren(QtWidgets.QCheckBox) if "Clip" in b.text()][0]
                    box.click()
                    settle(0.2)
                    view.redraw() if hasattr(view, "redraw") else None
                    app.processEvents()
                    row["section_checked"] = bool(box.isChecked())
                    box.click()
                    settle(0.2)
                timed(row, "section", section)
                # The fixtures' joints were made headless (no view providers). Opened here, CAD.ASSEMBLY.SOLVE and
                # DRAG refuse (BUG-1670), so for the edit/solve rows the joints are recreated through the GUI route.
                try:
                    stale = [o.Name for o in doc.Objects if hasattr(o, "ObjectToGround") or hasattr(o, "JointType")]
                    for name in stale:
                        doc.removeObject(name)
                    made = [_settled(invoke("CAD.ASSEMBLY.GROUND", assembly=asm.Name, target=links[0].Name))]
                    for index in range(1, 7):
                        made.append(_settled(invoke("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm.Name, joint_type="Fixed",
                                           reference1=links[index - 1].Name, reference2=links[index].Name,
                                           name="J%03d" % index, keep_position=True)))
                    failed_ops = [getattr(r, "message", "no result")[:120] for r in made
                                  if r is None or not r.succeeded]
                    if failed_ops:
                        row["joints_recreate_error"] = failed_ops[0]
                    row["joints_recreated_in_gui"] = len(stale)
                except Exception as exc:  # noqa: BLE001
                    row["joints_recreate_error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
                # ---------------------------------------------------------------- edit + undo
                mover = links[-1]  # not joined to anything: a joined one is solved back to its joint
                x0 = mover.Placement.Base.x
                undo_before = doc.UndoCount

                def edit():
                    result = _settled(invoke("CAD.ASSEMBLY.DRAG", assembly=asm.Name, target=mover.Name,
                                    translation=[Quantity(5.0, "mm"), Quantity(0.0, "mm"), Quantity(0.0, "mm")], commit=True, collision=False))
                    row["edit_ok"] = bool(result is not None and result.succeeded)
                    if not row["edit_ok"]:
                        row["edit_message"] = getattr(result, "message", "no result")[:200]
                timed(row, "edit", edit)
                row["edit_dx_mm"] = round(mover.Placement.Base.x - x0, 6)
                row["edit_undo_steps"] = doc.UndoCount - undo_before
                timed(row, "undo", lambda: FoamGui.runCommand("Std_Undo", 0))
                settle(0.3)
                row["undo_dx_mm"] = round(mover.Placement.Base.x - x0, 6)
                check("%d %s: edit moved the occurrence (%.3f mm, %d undo step(s)) and Undo put it back (%.3f)" % (
                    total, mode, row["edit_dx_mm"], row["edit_undo_steps"], row["undo_dx_mm"]),
                    row.get("edit_ok") and abs(row["edit_dx_mm"]) > 1e-6 and row["edit_undo_steps"] == 1
                    and abs(row["undo_dx_mm"]) < 1e-6)
                # ---------------------------------------------------------------- solve
                def solve():
                    result = _settled(invoke("CAD.ASSEMBLY.SOLVE", assembly=asm.Name))
                    row["solve_ok"] = bool(result is not None and result.succeeded)
                    if not row["solve_ok"]:
                        row["solve_message"] = getattr(result, "message", "no result")[:300]
                timed(row, "solve", solve)

                def solve_native():  # the solver itself, without the facade's parameter snapshot (BUG-1670)
                    row["solve_native_code"] = int(asm.solve())
                timed(row, "solve_native", solve_native)
                check("%d %s: facade solve succeeds (%ss; message %r)" % (
                    total, mode, row["solve_s"], row.get("solve_message")), row.get("solve_ok"))
                check("%d %s: native solve returns 0 (%s, %ss)" % (
                    total, mode, row.get("solve_native_code"), row.get("solve_native_s")),
                    row.get("solve_native_code") == 0)
                # ---------------------------------------------------------------- save
                saved = Path(tempfile.mkdtemp(prefix="w3-scale-")) / ("save_%d_%s.FCStd" % (total, mode))

                def do_save():
                    result = invoke("DOC.SAVE_AS", path=str(saved), overwrite=True)
                    row["save_ok"] = bool(result is not None and result.succeeded)
                timed(row, "save", do_save)
                row["save_bytes"] = saved.stat().st_size if saved.is_file() else 0
                check("%d %s: save writes a file (%d bytes)" % (total, mode, row["save_bytes"]),
                      row.get("save_ok") and row["save_bytes"] > 0)
                # ---------------------------------------------------------------- close + memory
                row["private_before_close_mib"], row["ws_before_close_mib"] = private_mib()
                timed(row, "close", lambda: FoamApp.closeDocument(doc.Name))
                settle(1.0)
                gc.collect()
                settle(0.5)
                row["private_after_close_mib"], row["ws_after_close_mib"] = private_mib()
                row["private_after_close_later_mib"] = []
                for wait in (5.0, 15.0):  # does the allocator hand the memory back given time?
                    settle(wait)
                    gc.collect()
                    row["private_after_close_later_mib"].append(private_mib()[0])
                row["private_residual_mib"] = round(row["private_after_close_mib"] - row["private_before_mib"], 1)
                row["private_residual_final_mib"] = round(
                    row["private_after_close_later_mib"][-1] - row["private_before_mib"], 1)
                print("  %d %s: private %.0f -> open %.0f -> close %.0f MiB (residual %+.1f)" % (
                    total, mode, row["private_before_mib"], row["private_after_open_mib"],
                    row["private_after_close_mib"], row["private_residual_mib"]), flush=True)
                try:
                    saved.unlink()
                except OSError:
                    pass
                save()
    except Exception:
        traceback.print_exc()
        check("scale measurement completes without exception", False)
    save()
    print("W3 SCALE GUI: %d pass, %d fail (results: %s)" % (passed, failed, results_path), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_scale_gui_check"):
    sys.exit(main())
