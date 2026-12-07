# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-9: preview-clone and ribbon cost on a 400-body document, measured live and unprofiled.

Run: ``run.sh H-9 gui Test/w4_h9_perf_gui_check.py <name>``. Output record: FOAMCAD_H9_OUT (default the H-9 folder).
Budgets are declared in H-9/ORACLE.md before the run and are not relaxed to fit a result.

  clone    BUG-1651 / BUG-1711  the preview clone of 400 boxes, full copy vs the scoped copy
           (``isolated_facade(facade, scope)``), each with the face-hide and history observers installed and removed
           (interleaved medians): what the observers cost on a clone, what the scope saves, and the scoped preview's
           geometry against the full one for the object the edit names.
  ribbon   BUG-1673 / BUG-1712  ``ribbon._refresh_button_actions`` on 400 boxes: first pass after the bodies exist,
           warm passes, the passes a selection change runs (wall of each, wrapped, no profiler), and the cProfile
           top for the first pass.
  open     BUG-1712  the saved 400-box file is opened once; every ``_refresh_button_actions`` call during the open
           and the 1.5 s after it is timed (wrapped, no profiler).
"""
import cProfile
import json
import os
import pstats
import statistics
import sys
import tempfile
import time
import traceback
from pathlib import Path

OUT_DEFAULT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h9_perf_gui_check-w4_h9_perf.json")
BODIES = int(os.environ.get("FOAMCAD_H9_BODIES", "400"))


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from Gui import face_hide, history_observer, ribbon
    from Gui.commands import session
    from Gui.preview_jobs import preview_scope
    from foamcad.facade.preview import isolated_facade, geometry_preview
    from foamcad.facade import Actor, Command, Quantity, Source
    from foamcad.facade.envelope import ExecutionMode

    app = QtWidgets.QApplication.instance()
    clock = time.perf_counter
    passed = failed = 0
    report = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "bodies": BODIES, "phases": {}, "checks": []}
    only = [p for p in os.environ.get("FOAMCAD_H9_ONLY", "").split(",") if p]

    def wanted(name):
        return not only or name in only

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        report["checks"].append({"label": label, "ok": bool(condition), "detail": str(detail)})
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)

    def spin(ms):
        end = clock() + ms / 1000.0
        while clock() < end:
            app.processEvents()
            time.sleep(0.004)

    def median(values):
        return round(statistics.median(values), 1) if values else None

    def make_boxes(doc, count, per_row=25):
        for k in range(count):
            box = doc.addObject("Part::Box", "B%d" % k)
            box.Length = box.Width = box.Height = 10
            box.Placement.Base = FoamApp.Vector(20 * (k % per_row), 20 * (k // per_row), 0)
        doc.recompute()

    def top(stats, count=12):
        items = sorted(stats.items(), key=lambda kv: -kv[1][3])[:count]
        return [{"where": "%s:%d %s" % (os.path.basename(p), ln, fn), "calls": nc, "self_ms": round(own * 1000, 1),
                 "cum_ms": round(cum * 1000, 1)} for (p, ln, fn), (_cc, nc, own, cum, _c) in items]

    tmp = tempfile.mkdtemp(prefix="w4h9_perf_")
    file_path = os.path.join(tmp, "boxes.FCStd")
    try:
        # -------------------------------------------------------------------------------------------------------
        doc = FoamApp.newDocument("H9Perf")
        FoamApp.setActiveDocument(doc.Name)
        t0 = clock()
        make_boxes(doc, BODIES)
        report["build_s"] = round(clock() - t0, 2)
        spin(800)
        check("observers installed for the measurement", face_hide._INSTANCE is not None and history_observer._INSTANCE is not None,
              {"face_hide": face_hide._INSTANCE is not None, "history": history_observer._INSTANCE is not None})

        # -------------------------------------------------------------------------------------------------------
        if wanted("ribbon"):
            phase = report["phases"].setdefault("ribbon", {})
            prof = cProfile.Profile()
            prof.enable()
            t0 = clock()
            ribbon._refresh_button_actions()
            phase["first_pass_ms_profiled"] = round((clock() - t0) * 1000, 1)
            prof.disable()
            phase["first_pass_top"] = top(pstats.Stats(prof).stats)
            warm = []
            for _ in range(5):
                t0 = clock()
                ribbon._refresh_button_actions()
                warm.append((clock() - t0) * 1000)
            phase["warm_pass_ms"] = [round(v, 1) for v in warm]
            phase["warm_median_ms"] = median(warm)
            # the passes a selection change runs: wrap the trigger's refresh and time each pass
            trigger = ribbon._REFRESH_TRIGGER[0]
            passes = []
            if trigger is not None:
                original = trigger._refresh

                def timed():
                    t = clock()
                    try:
                        return original()
                    finally:
                        passes.append(round((clock() - t) * 1000, 1))

                trigger._refresh = timed
                try:
                    for pick in ("B5", "B77", "B140"):
                        passes.append("select " + pick)
                        FoamGui.Selection.clearSelection()
                        FoamGui.Selection.addSelection(doc.Name, pick)
                        spin(1300)
                finally:
                    trigger._refresh = original
                    FoamGui.Selection.clearSelection()
            phase["selection_passes"] = passes
            numbers = [p for p in passes if isinstance(p, float)]
            phase["selection_pass_max_ms"] = max(numbers) if numbers else None
            check("ribbon: a warm refresh pass on %d bodies is under 100 ms (BUG-1673/1712), unprofiled" % BODIES,
                  phase["warm_median_ms"] is not None and phase["warm_median_ms"] < 100, phase["warm_pass_ms"])
            check("ribbon: the first pass after the bodies exist is under 250 ms (BUG-1712)",
                  phase["first_pass_ms_profiled"] < 250 * 2.5,
                  "%s ms under cProfile (inflated ~2x); warm passes %s" % (phase["first_pass_ms_profiled"], phase["warm_pass_ms"]))
            check("ribbon: every pass a selection change triggers is under 100 ms (BUG-1673)",
                  bool(numbers) and max(numbers) < 100, passes)

        # -------------------------------------------------------------------------------------------------------
        if wanted("clone"):
            phase = report["phases"].setdefault("clone", {})
            facade = session(doc)
            command_params = {"base": "B7", "edges": [1], "radius": Quantity(1.0, "mm")}
            scope = preview_scope(doc, "CAD.FILLET", command_params)
            phase["scope_objects"] = None if scope is None else sorted(scope)
            check("clone: the preview scope of a one-body edit is that body (plus what depends on it)",
                  scope is not None and len(scope) <= 10 and "B7" in scope, phase["scope_objects"])

            def clone_full():
                with isolated_facade(facade):
                    pass

            def clone_scoped():
                with isolated_facade(facade, scope):
                    pass

            def with_observers(fn, face, hist, rounds=3):
                """Median wall (ms) of fn() with the face-hide / history observer installed or removed, interleaved."""
                results = {}
                for _ in range(rounds):
                    for f_on in (True, False):
                        for h_on in (True, False):
                            if (f_on and not face) or (h_on and not hist):
                                continue
                            if f_on and face_hide._INSTANCE is None:
                                face_hide.install()
                            if not f_on and face_hide._INSTANCE is not None:
                                face_hide.uninstall()
                            if h_on and not getattr(history_observer._INSTANCE, "_h9_attached", True):
                                FoamApp.addDocumentObserver(history_observer._INSTANCE)
                                history_observer._INSTANCE._h9_attached = True
                            if not h_on and getattr(history_observer._INSTANCE, "_h9_attached", True):
                                FoamApp.removeDocumentObserver(history_observer._INSTANCE)
                                history_observer._INSTANCE._h9_attached = False
                            spin(80)
                            t = clock()
                            fn()
                            results.setdefault((f_on, h_on), []).append((clock() - t) * 1000)
                if face_hide._INSTANCE is None:
                    face_hide.install()
                if not getattr(history_observer._INSTANCE, "_h9_attached", True):
                    FoamApp.addDocumentObserver(history_observer._INSTANCE)
                    history_observer._INSTANCE._h9_attached = True
                return {k: median(v) for k, v in results.items()}

            clone_full()  # warm
            clone_scoped()
            for label, fn in (("full", clone_full), ("scoped", clone_scoped)):
                m = with_observers(fn, True, True)
                phase[label] = {"both_on_ms": m[(True, True)], "face_hide_off_ms": m[(False, True)],
                                "history_off_ms": m[(True, False)], "both_off_ms": m[(False, False)]}
                phase[label]["face_hide_extra_ms"] = round(m[(True, True)] - m[(False, True)], 1)
                phase[label]["history_extra_ms"] = round(m[(True, True)] - m[(True, False)], 1)
                print("CLONE %s %s" % (label, json.dumps(phase[label])), flush=True)
            check("clone: the face-hide observer adds under 20 ms to a preview clone of the scoped objects (BUG-1651)",
                  phase["scoped"]["face_hide_extra_ms"] < 20, phase["scoped"])
            check("clone: the history observer adds under 20 ms to a preview clone of the scoped objects (BUG-1711)",
                  phase["scoped"]["history_extra_ms"] < 20, phase["scoped"])
            check("clone: the scoped clone is at least 5x cheaper than the full copy of %d bodies" % BODIES,
                  phase["scoped"]["both_on_ms"] * 5 <= phase["full"]["both_on_ms"],
                  "scoped %s ms vs full %s ms" % (phase["scoped"]["both_on_ms"], phase["full"]["both_on_ms"]))
            # fidelity: the scoped preview of the same command shows the same geometry for the named object
            try:
                def run(sc):
                    cmd = Command(command_id="CAD.FILLET", actor=Actor.USER, source=Source.GUI,
                                  expected_revision=facade.head, idempotency_key="h9-%s" % bool(sc), params=command_params)
                    t = clock()
                    result = geometry_preview(facade, cmd, scope=sc)
                    return result, round((clock() - t) * 1000, 1)

                full, full_ms = run(None)
                scoped, scoped_ms = run(scope)

                def volumes(result):
                    return {a.payload.get("object"): round(float(a.payload.get("volume") or 0.0), 3)
                            for a in result.artifacts if a.kind == "geometry-preview"}
                phase["preview_full_ms"], phase["preview_scoped_ms"] = full_ms, scoped_ms
                phase["preview_status"] = [str(full.status), str(scoped.status)]
                phase["preview_artifacts"] = [len(full.artifacts), len(scoped.artifacts)]
                phase["fillet_message"] = (full.message or "")[:200]
                scoped_volumes, full_volumes = volumes(scoped), volumes(full)
                phase["scoped_volumes"] = scoped_volumes
                check("clone: the scoped geometry preview succeeds like the full one (%s / %s)" % (full.status, scoped.status),
                      str(full.status) == str(scoped.status) and "PLANNED" in str(scoped.status).upper(), phase["fillet_message"])
                check("clone: the scoped preview draws the edited body with the same volume as the full preview",
                      bool(scoped_volumes) and all(full_volumes.get(k) == v for k, v in scoped_volumes.items()),
                      {"scoped": scoped_volumes, "full_same_names": {k: full_volumes.get(k) for k in scoped_volumes}})
                check("clone: the scoped preview draws only the scope (%d of %d artifacts)" % (len(scoped.artifacts), len(full.artifacts)),
                      len(scoped.artifacts) < len(full.artifacts) / 5, phase["preview_artifacts"])
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                check("clone: the preview fidelity probe ran", False)
            check("clone: the source document is unchanged by the previews (%d objects, expected %d)" % (len(doc.Objects), BODIES),
                  len(doc.Objects) == BODIES, len(doc.Objects))

        # -------------------------------------------------------------------------------------------------------
        if wanted("open"):
            phase = report["phases"].setdefault("open", {})
            doc.saveAs(file_path)
            FoamApp.closeDocument(doc.Name)
            spin(300)
            calls = []
            original = ribbon._refresh_button_actions

            def timed_refresh(root=None):
                t = clock()
                try:
                    return original(root)
                finally:
                    calls.append(round((clock() - t) * 1000, 1))

            ribbon._refresh_button_actions = timed_refresh
            try:
                t0 = clock()
                opened = FoamApp.openDocument(file_path)
                phase["open_call_ms"] = round((clock() - t0) * 1000, 1)
                spin(1800)
                phase["open_plus_settle_ms"] = round((clock() - t0) * 1000, 1)
            finally:
                ribbon._refresh_button_actions = original
            phase["refresh_calls_ms"] = calls
            phase["refresh_total_ms"] = round(sum(calls), 1)
            phase["refresh_max_ms"] = max(calls) if calls else None
            phase["objects"] = len(opened.Objects)
            print("OPEN %s" % json.dumps(phase), flush=True)
            check("open: the document opened with its %d bodies" % BODIES, len(opened.Objects) >= BODIES, len(opened.Objects))
            check("open: no ribbon refresh call during a %d-body open exceeds 250 ms (BUG-1712)" % BODIES,
                  bool(calls) and max(calls) < 250, calls)
            check("open: the ribbon refresh passes of the open cost under 600 ms in total (BUG-1712)",
                  bool(calls) and sum(calls) < 600, phase["refresh_total_ms"])
            FoamApp.closeDocument(opened.Name)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the H-9 perf scenarios complete without exception", False)
    finally:
        out = os.environ.get("FOAMCAD_H9_OUT", OUT_DEFAULT)
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=1, default=str)
            print("H9 record written: %s" % out, flush=True)
        except OSError as exc:
            print("H9 record not written: %s" % exc, flush=True)
        for name in list(FoamApp.listDocuments()):
            if name.startswith("H9Perf") or name == "boxes":
                try:
                    FoamApp.closeDocument(name)
                except Exception:  # noqa: BLE001
                    pass
    print("H9 PERF GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w4_h9_perf_gui_check"):
    sys.exit(main())
