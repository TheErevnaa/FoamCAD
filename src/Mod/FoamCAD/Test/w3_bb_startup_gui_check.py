# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3b B-B: open / start-up stalls on the GUI thread, measured live (BUG-1650, 1651, 1654, 1655, 1657, 1653).

Run: ``run.sh B-B gui Test/w3_bb_startup_gui_check.py <name>``. The same script is the red run (before the fix) and
the green run (after): every assertion is a budget, none is relaxed to fit a result.

  recovery   BUG-1650  a recovery scan that takes 1.5 s (stub store) must not hold the GUI thread: the entry point
                       returns at once, the event loop keeps ticking (heartbeat gap), the dialog appears afterwards
  open400    BUG-1657/1651  a saved document of 400 boxes is opened (cProfile, event loop serviced for 1.5 s after):
                       the onboarding check must not fit the view of a document that already shows shapes, and the
                       face-hide observer must cost next to nothing
  clone      BUG-1651  the preview clone (``isolated_facade``) copies every object of the source: the Python observers
                       fired by that copy are timed (face-hide and history observer)
  tree       BUG-1654  ``session(doc).feature_tree()`` (the GUI tree rebuild) on the 400 boxes and on a copy of a real
                       19 MB model (FOAMCAD_W3B_MODEL, default Pavilion_Shell.FCStd if present)
  snapshot   BUG-1655  ``history_observer.snapshot`` cold / warm / after one edit; the number of snapshots a Save of an
                       unchanged document takes
  newdoc     BUG-1653  ``FoamApp.newDocument`` with a view: wall and the Python-side share (cProfile)

Results go to FOAMCAD_W3B_OUT (default: the B-B evidence folder). Phases: FOAMCAD_W3B_ONLY=recovery,tree,... .
"""
import cProfile
import json
import os
import pstats
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from types import SimpleNamespace

OUT_DEFAULT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w3_bb_startup_gui_check-w3_bb_startup.json")
MODEL_DEFAULT = r"N:\FoamCAD\Pavilion_Shell.FCStd"


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    passed = failed = 0
    report = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "phases": {}, "checks": []}

    progress_path = os.environ.get("FOAMCAD_W3B_PROGRESS", "")

    last_progress = [time.time()]

    def progress(text):
        """One timestamped line per step, flushed at once: a session killed by its timeout keeps its trail."""
        last_progress[0] = time.time()
        if progress_path:
            try:
                with open(progress_path, "a", encoding="utf-8") as handle:
                    handle.write("%s %s" % (time.strftime("%H:%M:%S"), text) + chr(10))
            except OSError:
                pass

    def check(label, condition, detail=""):
        nonlocal passed, failed
        progress(("PASS " if condition else "FAIL ") + label)
        passed += int(bool(condition))
        failed += int(not condition)
        report["checks"].append({"label": label, "ok": bool(condition), "detail": str(detail)})
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    def watchdog():
        """A step that makes no progress for 100 s gets a native stack dump (py-spy, if present) beside the progress log.

        It only looks: the session is ended by the runner's own timeout, never from here."""
        dumped = False
        while not dumped:
            time.sleep(5)
            if progress_path and time.time() - last_progress[0] > 100:
                dumped = True
                tool = shutil.which("py-spy") or "py-spy"
                try:
                    out = subprocess.run([tool, "dump", "--native", "--pid", str(os.getpid())], capture_output=True,
                                         text=True, timeout=60)
                    with open(progress_path + ".hang-stack.txt", "w", encoding="utf-8") as handle:
                        handle.write(out.stdout + out.stderr)
                except Exception as exc:  # noqa: BLE001 - diagnostics only
                    progress("watchdog could not dump the stack: %s" % exc)

    threading.Thread(target=watchdog, name="w3b-watchdog", daemon=True).start()

    only = [p for p in os.environ.get("FOAMCAD_W3B_ONLY", "").split(",") if p]

    def wanted(name):
        progress("phase? %s" % name)
        return not only or name in only

    app = QtWidgets.QApplication.instance()
    clock = time.perf_counter

    # -- a heartbeat that records the longest gap between two event-loop ticks ------------------------------------------
    class Heartbeat:
        def __init__(self):
            self.last = clock()
            self.gaps = []
            self.timer = QtCore.QTimer()
            self.timer.setInterval(10)
            self.timer.timeout.connect(self.tick)

        def tick(self):
            now = clock()
            self.gaps.append((now - self.last) * 1000)
            self.last = now

        def start(self):
            self.last = clock()
            self.gaps = []
            self.timer.start()

        def stop(self):
            self.tick()
            self.timer.stop()
            return max(self.gaps) if self.gaps else 0.0

    beat = Heartbeat()

    def spin(ms):
        end = clock() + ms / 1000.0
        while clock() < end:
            app.processEvents()
            time.sleep(0.004)

    def spin_until(predicate, ms):
        end = clock() + ms / 1000.0
        while clock() < end:
            app.processEvents()
            if predicate():
                return True
            time.sleep(0.004)
        return predicate()

    def profiled(fn):
        prof = cProfile.Profile()
        prof.enable()
        try:
            value = fn()
        finally:
            prof.disable()
        return value, pstats.Stats(prof).stats

    def pick(stats, *needles):
        """(calls, self ms, cumulative ms) of the first entry whose 'file:func' contains every needle."""
        rows = []
        for (path, line, func), (_cc, calls, own, cum, _callers) in stats.items():
            tag = "%s:%d %s" % (os.path.basename(path), line, func)
            if all(n in tag for n in needles):
                rows.append((calls, round(own * 1000, 1), round(cum * 1000, 1), tag))
        rows.sort(key=lambda r: -r[2])
        return rows[0] if rows else (0, 0.0, 0.0, "-".join(needles) + " (not called)")

    def top(stats, count=14, key=3):
        items = sorted(stats.items(), key=lambda kv: -kv[1][key])[:count]
        return [{"where": "%s:%d %s" % (os.path.basename(p), ln, fn), "calls": nc,
                 "self_ms": round(own * 1000, 1), "cum_ms": round(cum * 1000, 1)}
                for (p, ln, fn), (_cc, nc, own, cum, _c) in items]

    def make_boxes(doc, count, per_row=25):
        for k in range(count):
            box = doc.addObject("Part::Box", "B%d" % k)
            box.Length = box.Width = box.Height = 10
            box.Placement.Base = FoamApp.Vector(20 * (k % per_row), 20 * (k // per_row), 0)
        doc.recompute()

    def median(values):
        values = sorted(values)
        return values[len(values) // 2] if values else None

    def face_hide_cost(fn, rounds=3):
        """Unprofiled wall of fn() with the face-hide observer installed vs removed (interleaved), medians in ms.

        cProfile charges every observer call its own overhead, so the cost of an observer that is called 16,000 times
        is judged here by taking it away, not from the profile."""
        with_ms, without_ms = [], []
        try:
            for _ in range(rounds):
                for installed in (True, False):
                    if installed and face_hide._INSTANCE is None:
                        face_hide.install()
                    if not installed and face_hide._INSTANCE is not None:
                        face_hide.uninstall()
                    spin(100)
                    t = clock()
                    fn()
                    (with_ms if installed else without_ms).append((clock() - t) * 1000)
        finally:
            if face_hide._INSTANCE is None:
                face_hide.install()
        return round(median(with_ms), 1), round(median(without_ms), 1), [round(v) for v in with_ms], [round(v) for v in without_ms]

    from Gui import face_hide, history_observer, onboarding, recovery_dialog
    from Gui.commands import session

    bisect = [v for v in os.environ.get("FOAMCAD_W3B_BISECT", "").split(",") if v]
    if "onb" in bisect:  # pre-fix onboarding: no wait for a restoring document
        onboarding._RESTORE_RETRIES = 0
    if "fh" in bisect:  # pre-fix face-hide: reacts to preview and restoring documents too
        face_hide._Observer._inert = staticmethod(lambda obj: False)
    if "fhq" in bisect:  # pre-BUG-3504 face-hide: stays attached while a preview clone is copied
        from foamcad.facade.preview import COPY_QUIET
        if face_hide._detached_for_copy in COPY_QUIET:
            COPY_QUIET.remove(face_hide._detached_for_copy)
    if "hist" in bisect:  # pre-fix history observer: first sight exports every shape
        _orig_brep = history_observer._brep
        history_observer._brep = lambda cache, fresh, key, shape, digest, cold=False: _orig_brep(cache, fresh, key, shape, digest, False)
    report["bisect"] = bisect

    tmp = tempfile.mkdtemp(prefix="w3b_bb_")
    big_path = os.path.join(tmp, "boxes400.FCStd")
    model_src = os.environ.get("FOAMCAD_W3B_MODEL", MODEL_DEFAULT)
    report["environment"] = {"cpu_count": os.cpu_count(), "face_hide_installed": face_hide._INSTANCE is not None,
                             "history_observer_installed": history_observer._INSTANCE is not None}
    check("the observers under test are installed in this session",
          face_hide._INSTANCE is not None and history_observer._INSTANCE is not None, report["environment"])

    try:
        # ----------------------------------------------------------------------------------------------------------
        if wanted("recovery"):
            phase = report["phases"].setdefault("recovery", {})
            record = SimpleNamespace(document="W3bRecover", created_ns=1_700_000_000_000_000_000,
                                     source_path="", reason="timer", size=2048, owner="", file="1700000000000000000.foamcad")
            stub_delay = 1.5

            class SlowStore:
                def __init__(self):
                    self.scan_thread = None

                def pending(self):
                    self.scan_thread = threading.current_thread().name
                    time.sleep(stub_delay)
                    return SimpleNamespace(records=[record], errors=())

            store = SlowStore()
            original_store = recovery_dialog._store
            recovery_dialog._store = lambda: store
            recovery_dialog._DIALOG[0] = None
            entry_name = "discover_pending_recovery" if hasattr(recovery_dialog, "discover_pending_recovery") \
                and not os.environ.get("FOAMCAD_W3B_RECOVERY_SYNC") else "show_pending_recovery"
            entry = getattr(recovery_dialog, entry_name)
            phase["entry_point"] = entry_name
            try:
                progress("recovery: entry")
                beat.start()
                t0 = clock()
                entry()
                progress("recovery: entry returned")
                phase["entry_return_ms"] = round((clock() - t0) * 1000, 1)

                def offered():
                    button = recovery_dialog._PROMPT[0]
                    return button is not None and button.isVisibleTo(button.parentWidget())
                shown = spin_until(offered, 6000)
                phase["offer_after_ms"] = round((clock() - t0) * 1000, 1)
                phase["heartbeat_max_gap_ms"] = round(beat.stop(), 1)
                phase["scan_ran_on"] = store.scan_thread
                check("recovery: the entry point (%s) returns without waiting for the scan" % entry_name,
                      phase["entry_return_ms"] < 250, "%s ms for a %.1f s scan" % (phase["entry_return_ms"], stub_delay))
                check("recovery: the event loop keeps ticking during the scan (gap < 250 ms)",
                      phase["heartbeat_max_gap_ms"] < 250, "%s ms" % phase["heartbeat_max_gap_ms"])
                check("recovery: the scan did not run on the GUI thread",
                      store.scan_thread not in (None, threading.main_thread().name), store.scan_thread)
                # BUG-4653 (owner 2026-12-09): start-up opens on the start screen; the checkpoints wait behind a button
                check("recovery: the button offers the checkpoint once the scan finished", shown, phase["offer_after_ms"])
                check("recovery: start-up opens no dialog by itself", recovery_dialog._DIALOG[0] is None)
                if shown:
                    recovery_dialog._PROMPT[0].click()
                check("recovery: the button opens the dialog",
                      spin_until(lambda: recovery_dialog._DIALOG[0] is not None, 6000))
            finally:
                dialog = recovery_dialog._DIALOG[0]
                if dialog is not None:
                    dialog.close()
                    spin(100)
                recovery_dialog._DIALOG[0] = None
                recovery_dialog._store = original_store
                if recovery_dialog._PROMPT[0] is not None:
                    recovery_dialog._PROMPT[0].hide()

        # ----------------------------------------------------------------------------------------------------------
        need_boxes = any(wanted(p) for p in ("open400", "clone", "tree", "snapshot"))
        model_src = os.environ.get("FOAMCAD_W3B_MODEL", MODEL_DEFAULT)
        if need_boxes:
            doc = FoamApp.newDocument("W3bBuild")
            FoamApp.setActiveDocument(doc.Name)
            make_boxes(doc, 400)
            doc.saveAs(big_path)
            FoamApp.closeDocument(doc.Name)
            spin(200)

        # ----------------------------------------------------------------------------------------------------------
        def open_profile(label, path, budget_open_ms=None):
            phase = report["phases"].setdefault(label, {})
            progress("open_profile %s: start" % label)
            from Gui import native_calls
            ring0 = time.monotonic()  # GUARD.ring entries carry a monotonic 't'; the ring is bounded
            beat.start()
            t0 = clock()
            doc, stats = profiled(lambda: (FoamApp.openDocument(path), spin(1500))[0])
            progress("open_profile %s: opened" % label)
            phase["open_plus_1_5s_ms"] = round((clock() - t0) * 1000, 1)
            phase["heartbeat_max_gap_ms"] = round(beat.stop(), 1)
            visible = sum(1 for o in doc.Objects if o.ViewObject is not None and o.ViewObject.Visibility)
            phase["objects"] = len(doc.Objects)
            phase["visible_after_open"] = visible
            fit_calls, fit_self, fit_cum, fit_tag = pick(stats, "fitAll")
            rev = pick(stats, "onboarding.py", "reveal_if_blank")
            fh = pick(stats, "face_hide.py", "slotChangedObject")
            fhc = pick(stats, "face_hide.py", "slotCreatedObject")
            phase["profile"] = {"fitAll": [fit_calls, fit_self, fit_cum], "reveal_if_blank": list(rev[:3]),
                                "_records": list(pick(stats, "onboarding.py", "_records")[:3]),
                                "_has_visible_shape": list(pick(stats, "onboarding.py", "_has_visible_shape")[:3]),
                                "face_hide.slotChangedObject": list(fh[:3]), "face_hide.slotCreatedObject": list(fhc[:3]),
                                "face_hide._has_state": list(pick(stats, "face_hide.py", "_has_state")[:3]),
                                "history_observer._mark_dirty": list(pick(stats, "history_observer.py", "_mark_dirty")[:3]),
                                "history_observer.snapshot": list(pick(stats, "history_observer.py", "snapshot")[:3]),
                                "history_observer.finish_restores": list(pick(stats, "history_observer.py", "finish_restores")[:3]),
                                "ribbon._refresh_button_actions": list(pick(stats, "ribbon.py", "_refresh_button_actions")[:3]),
                                "commands_display._invertible": list(pick(stats, "commands_display.py", "_invertible")[:3])}
            phase["top_cumulative"] = top(stats)
            print("OPEN %s %s" % (label, json.dumps(phase["profile"])), flush=True)
            check("%s: the document opens with visible shapes" % label, visible > 0, "%d of %d" % (visible, len(doc.Objects)))
            # BUG-3504: BUG-1657 is about the "blank document" reveal (show every shape, then fit) running on a document
            # that already shows shapes. Since PLAN-024 1-J (BUG-2894/2896) an opened document whose saved camera does
            # not show the model is framed once on purpose (native_calls.frame -> needs_fit), so a fitAll alone says
            # nothing; what must not happen is reveal_if_blank framing it (its frame(always=True) has no measured view).
            frames = [e for e in list(native_calls.GUARD.ring) if e.get("op") == "frame" and e.get("t", 0) >= ring0]
            reveal_frames = [e for e in frames if "shown" not in e]
            revealed = sum(n for (p, _l, f), (_c, n, _o, _cu, callers) in stats.items()
                           if os.path.basename(p) == "native_calls.py" and f == "frame"
                           for (cp, _cl, cf), _v in callers.items() if cf == "reveal_if_blank")
            phase["frames"] = [{k: v for k, v in e.items() if k != "t"} for e in frames]
            check("%s: the onboarding check does not reveal or fit a document that already shows shapes (BUG-1657)" % label,
                  not reveal_frames and revealed == 0,
                  "reveal frames %d (reveal_if_blank->frame x%d); open framing %s; fitAll x%d, %.0f ms cumulative; "
                  "reveal_if_blank %.0f ms" % (len(reveal_frames), revealed,
                                               [(e.get("phase"), e.get("shown"), e.get("aimed")) for e in frames],
                                               fit_calls, fit_cum, rev[2]))
            check("%s: onboarding.reveal_if_blank costs under 100 ms" % label, rev[2] < 100, "%.0f ms" % rev[2])
            return doc

        if wanted("open400"):
            doc = open_profile("open400", big_path)
            FoamApp.closeDocument(doc.Name)
            spin(200)

            def open_close():
                d = FoamApp.openDocument(big_path)
                spin(300)
                FoamApp.closeDocument(d.Name)

            progress("open400: face-hide A/B")
            with_ms, without_ms, w_all, wo_all = face_hide_cost(open_close)
            extra = with_ms - without_ms
            report["phases"]["open400"]["face_hide_ab"] = {"installed_ms": w_all, "removed_ms": wo_all,
                                                           "median_extra_ms": round(extra, 1)}
            check("open400: the face-hide observer adds under 100 ms to opening 400 bodies, unprofiled (BUG-1651)",
                  extra < 100, "median %.0f ms with vs %.0f ms without (%s vs %s)" % (with_ms, without_ms, w_all, wo_all))

        if wanted("open_real") and os.path.isfile(model_src):
            copy = os.path.join(tmp, "model_open.FCStd")
            shutil.copy2(model_src, copy)
            doc = open_profile("open_real", copy)
            FoamApp.setActiveDocument(doc.Name)
            phase = report["phases"]["open_real"]
            observer = history_observer._INSTANCE
            history_observer._BREPS.pop(doc.Name, None)
            t0 = clock()
            history_observer.snapshot(doc)
            phase["snapshot_cold_ms"] = round((clock() - t0) * 1000, 1)
            t0 = clock()
            history_observer.snapshot(doc)
            phase["snapshot_warm_ms"] = round((clock() - t0) * 1000, 1)
            check("open_real: the baseline (cold) snapshot of the real model stays under 250 ms (BUG-1655)",
                  phase["snapshot_cold_ms"] < 250, "%s ms" % phase["snapshot_cold_ms"])
            finish = phase["profile"]["history_observer.finish_restores"]
            check("open_real: history_observer.finish_restores (the post-open baseline) costs under 250 ms (BUG-1655)",
                  finish[2] < 250, "%s ms in %d calls" % (finish[2], finish[0]))
            check("open_real: a warm snapshot of the real model stays under 250 ms (BUG-1655)",
                  phase["snapshot_warm_ms"] < 250, "%s ms (cold %s ms)" % (phase["snapshot_warm_ms"], phase["snapshot_cold_ms"]))
            counted = {"n": 0}
            real_snapshot = observer.snapshot

            def counting(document):
                counted["n"] += 1
                t = clock()
                try:
                    return real_snapshot(document)
                finally:
                    phase.setdefault("snapshot_calls_ms", []).append(round((clock() - t) * 1000, 1))

            observer.snapshot = counting
            try:
                spin(300)
                t0 = clock()
                doc.saveAs(os.path.join(tmp, "model_saved.FCStd"))
                phase["saveAs_ms"] = round((clock() - t0) * 1000, 1)
                phase["snapshots_during_saveAs"] = counted["n"]
            finally:
                observer.snapshot = real_snapshot
            print("OPEN_REAL snapshot cold %s warm %s saveAs %s calls %s" % (
                phase["snapshot_cold_ms"], phase["snapshot_warm_ms"], phase["saveAs_ms"],
                phase.get("snapshot_calls_ms")), flush=True)
            FoamApp.closeDocument(doc.Name)
            spin(200)

        # ----------------------------------------------------------------------------------------------------------
        if wanted("clone"):
            phase = report["phases"].setdefault("clone", {})
            from foamcad.facade.preview import isolated_facade
            progress("clone: open")
            doc = FoamApp.openDocument(big_path)
            spin(1500)
            progress("clone: opened")
            FoamApp.setActiveDocument(doc.Name)
            facade = session(doc)

            def clone_once():
                with isolated_facade(facade):
                    pass

            progress("clone: warm")
            clone_once()  # warm
            progress("clone: warmed")
            samples = []
            for _ in range(3):
                t0 = clock()
                _v, stats = profiled(clone_once)
                samples.append((round((clock() - t0) * 1000, 1), stats))
            wall, stats = samples[-1]
            fh = pick(stats, "face_hide.py", "slotChangedObject")
            fhc = pick(stats, "face_hide.py", "slotCreatedObject")
            ho = pick(stats, "history_observer.py", "_mark_dirty")
            hc = pick(stats, "history_observer.py", "slotCreatedDocument")
            cp = pick(stats, "copyObject")
            phase.update({"wall_ms_profiled": [s[0] for s in samples], "copyObject": list(cp[:3]),
                          "face_hide.slotChangedObject": list(fh[:3]), "face_hide.slotCreatedObject": list(fhc[:3]),
                          "history_observer._mark_dirty": list(ho[:3]), "history_observer.slotCreatedDocument": list(hc[:3]),
                          "ribbon._refresh_button_actions": list(pick(stats, "ribbon.py", "_refresh_button_actions")[:3]),
                          "commands_display._invertible": list(pick(stats, "commands_display.py", "_invertible")[:3]),
                          "top_cumulative": top(stats)})
            print("CLONE %s" % json.dumps({k: v for k, v in phase.items() if k != "top_cumulative"}), flush=True)
            with_ms, without_ms, w_all, wo_all = face_hide_cost(clone_once)
            phase["face_hide_ab"] = {"installed_ms": w_all, "removed_ms": wo_all, "median_extra_ms": round(with_ms - without_ms, 1)}
            # A 20 ms budget on a ~1.8 s clone is ~1%, while a shared machine spreads three samples by ~15% (INT3:
            # +96 ms one run, -255 ms the next), so the unprofiled A/B cannot decide it. The row judges what the
            # observer does on a clone, from the profile: it must not react to the preview document at all.
            check("clone: the face-hide observer does no work on a preview clone of 400 objects, profiled (BUG-1651)",
                  fh[0] + fhc[0] == 0 and fh[2] + fhc[2] < 20,
                  "slotChangedObject x%d %.0f ms, slotCreatedObject x%d %.0f ms" % (fh[0], fh[2], fhc[0], fhc[2]))
            print("INFO clone: face-hide A/B, unprofiled (not judged): median %.0f ms with vs %.0f ms without (%s vs %s)"
                  % (with_ms, without_ms, w_all, wo_all), flush=True)
            check("clone: the history observer costs under 20 ms on a preview clone", ho[2] + hc[2] < 20,
                  "_mark_dirty x%d %.0f ms, slotCreatedDocument %.0f ms" % (ho[0], ho[2], hc[2]))
            FoamApp.closeDocument(doc.Name)
            spin(200)

        # ----------------------------------------------------------------------------------------------------------
        def tree_phase(label, path, budget_ms):
            phase = report["phases"].setdefault("tree", {}).setdefault(label, {})
            progress("tree %s: open" % label)
            t0 = clock()
            doc = FoamApp.openDocument(path)
            progress("tree %s: opened" % label)
            phase["open_ms"] = round((clock() - t0) * 1000, 1)
            spin(1500)
            FoamApp.setActiveDocument(doc.Name)
            facade = session(doc)
            phase["objects"] = len(doc.Objects)
            beat.start()
            t0 = clock()
            progress("tree %s: feature_tree" % label)
            model, stats = profiled(facade.feature_tree)
            progress("tree %s: feature_tree done" % label)
            phase["feature_tree_ms_profiled"] = round((clock() - t0) * 1000, 1)
            # the same call without the profiler (the profiler inflates Python-heavy code)
            t0 = clock()
            facade.feature_tree()
            phase["feature_tree_ms"] = round((clock() - t0) * 1000, 1)
            phase["heartbeat_max_gap_ms"] = round(beat.stop(), 1)
            phase["nodes"] = len(model)
            phase["top_cumulative"] = top(stats, 12)
            vol = pick(stats, "browser.py", "Volume")
            check("tree %s: the GUI-thread feature tree rebuild stays under %d ms (BUG-1654)" % (label, budget_ms),
                  phase["feature_tree_ms"] < budget_ms,
                  "%s ms for %d objects (profiled %s ms)" % (phase["feature_tree_ms"], phase["objects"],
                                                             phase["feature_tree_ms_profiled"]))
            # the agent-facing read model still carries the volumes
            solids = [n for n in model.nodes if n.type_id.startswith("Part::")]
            as_dict = model.to_dict() if hasattr(model, "to_dict") else {}
            nodes = as_dict.get("nodes", [])
            with_volume = sum(1 for n in nodes if n.get("volume_mm3"))
            phase["to_dict_volumes"] = with_volume
            check("tree %s: to_dict() still reports volumes for solids" % label,
                  with_volume > 0 or not solids, "%d nodes with a volume" % with_volume)
            FoamApp.closeDocument(doc.Name)
            spin(200)

        if wanted("tree"):
            tree_phase("boxes400", big_path, 250)
            if os.path.isfile(model_src):
                copy = os.path.join(tmp, "model_copy.FCStd")
                shutil.copy2(model_src, copy)
                tree_phase("real_model", copy, 250)
            else:
                check("tree real_model: the model file is there: %s is missing, nothing was measured (BUG-4452)" % model_src, False)

        # ----------------------------------------------------------------------------------------------------------
        if wanted("snapshot"):
            phase = report["phases"].setdefault("snapshot", {})
            progress("snapshot: open")
            doc = FoamApp.openDocument(big_path)
            spin(1500)
            progress("snapshot: opened")
            FoamApp.setActiveDocument(doc.Name)
            cold = history_observer.snapshot
            history_observer._BREPS.pop(doc.Name, None)
            t0 = clock()
            cold(doc)
            phase["cold_ms"] = round((clock() - t0) * 1000, 1)
            t0 = clock()
            cold(doc)
            phase["warm_ms"] = round((clock() - t0) * 1000, 1)
            box = doc.getObject("B3")
            box.Length = 11
            doc.recompute()
            t0 = clock()
            cold(doc)
            phase["after_one_edit_ms"] = round((clock() - t0) * 1000, 1)
            _v, stats = profiled(lambda: cold(doc))
            phase["warm_top_cumulative"] = top(stats, 10)
            # a Save of an unchanged document: how many snapshots does it take?
            observer = history_observer._INSTANCE
            counted = {"n": 0}
            real_snapshot = observer.snapshot

            def counting(document):
                counted["n"] += 1
                return real_snapshot(document)

            observer.snapshot = counting
            try:
                save_path = os.path.join(tmp, "snap_save.FCStd")
                spin(300)
                t0 = clock()
                doc.saveAs(save_path)
                phase["save_ms"] = round((clock() - t0) * 1000, 1)
                phase["snapshots_during_save_1"] = counted["n"]
                counted["n"] = 0
                t0 = clock()
                doc.save()
                phase["resave_ms"] = round((clock() - t0) * 1000, 1)
                phase["snapshots_during_resave_unchanged"] = counted["n"]
            finally:
                observer.snapshot = real_snapshot
            print("SNAPSHOT %s" % json.dumps({k: v for k, v in phase.items() if k != "warm_top_cumulative"}), flush=True)
            check("snapshot: a Save of a document nothing changed in takes at most one snapshot (BUG-1655)",
                  phase["snapshots_during_resave_unchanged"] <= 1, phase["snapshots_during_resave_unchanged"])
            check("snapshot: a warm snapshot of 400 bodies stays under 100 ms (BUG-1655)", phase["warm_ms"] < 100,
                  "%s ms" % phase["warm_ms"])
            FoamApp.closeDocument(doc.Name)
            spin(200)

        # ----------------------------------------------------------------------------------------------------------
        if wanted("newdoc"):
            phase = report["phases"].setdefault("newdoc", {})
            rows = []
            for k in range(4):
                spin(200)
                t0 = clock()
                doc, stats = profiled(lambda: FoamApp.newDocument("W3bNew%d" % k))
                wall = round((clock() - t0) * 1000, 1)
                own = sum(v[2] for key, v in stats.items() if "FoamCAD" in key[0] and "w3_bb_startup" not in key[0])
                native = pick(stats, "newDocument")
                rows.append({"wall_ms": wall, "newDocument_cum_ms": native[2], "python_module_self_ms": round(own * 1000, 1),
                             "top": top(stats, 6)})
                spin(300)
                FoamApp.closeDocument(doc.Name)
            phase["samples"] = rows
            warm = rows[1:]
            phase["warm_wall_ms"] = [r["wall_ms"] for r in warm]
            phase["warm_python_self_ms"] = [r["python_module_self_ms"] for r in warm]
            # the command path the budget harness measures: Std_New until an active 3D view exists
            std = []
            for k in range(3):
                spin(300)
                before = set(FoamApp.listDocuments())
                t0 = clock()

                def run_std():
                    FoamGui.runCommand("Std_New")
                    spin_until(lambda: FoamGui.ActiveDocument is not None and FoamGui.activeView() is not None, 8000)

                _v, stats = profiled(run_std)
                wall = round((clock() - t0) * 1000, 1)
                own = round(sum(v[2] for key, v in stats.items() if "FoamCAD" in key[0] and "w3_bb_startup" not in key[0]) * 1000, 1)
                mine = sorted(((v[2], key) for key, v in stats.items()
                               if "FoamCAD" in key[0] and "w3_bb_startup" not in key[0]), reverse=True)[:8]
                std.append({"wall_ms": wall, "foamcad_python_self_ms": own, "top": top(stats, 10),
                            "foamcad_self_top": [{"where": "%s:%d %s" % (os.path.basename(k[0]), k[1], k[2]),
                                                  "self_ms": round(t * 1000, 1)} for t, k in mine]})
                for name in set(FoamApp.listDocuments()) - before:
                    FoamApp.closeDocument(name)
            phase["std_new"] = std
            print("STD_NEW wall %s python-side %s" % ([r["wall_ms"] for r in std], [r["foamcad_python_self_ms"] for r in std]), flush=True)
            check("newdoc: the FoamCAD Python code fired by newDocument costs under 50 ms (BUG-1653)",
                  max(r["python_module_self_ms"] for r in warm) < 50, phase["warm_python_self_ms"])
            warm_std = std[1:]
            phase["std_new_python_share"] = [round(r["foamcad_python_self_ms"] / r["wall_ms"], 3) for r in warm_std]
            check("newdoc: a warm Std_New reaches an active 3D view within the plan's 1 s budget (BUG-1653)",
                  max(r["wall_ms"] for r in warm_std) <= 1000,
                  "warm Std_New wall %s ms, of which FoamCAD Python (profiled) %s ms, native newDocument %s ms"
                  % ([r["wall_ms"] for r in warm_std], [r["foamcad_python_self_ms"] for r in warm_std],
                     phase["warm_wall_ms"]))
            print("NEWDOC wall %s python-side %s" % (phase["warm_wall_ms"], phase["warm_python_self_ms"]), flush=True)
    except Exception:
        traceback.print_exc()
        check("the B-B scenarios complete without exception", False)
    finally:
        out = os.environ.get("FOAMCAD_W3B_OUT", OUT_DEFAULT)
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=1, default=str)
            print("W3B record written: %s" % out, flush=True)
        except OSError as exc:
            print("W3B record not written: %s" % exc, flush=True)
        for name in list(FoamApp.listDocuments()):
            if name.startswith("W3b"):
                try:
                    FoamApp.closeDocument(name)
                except Exception:  # noqa: BLE001
                    pass
        shutil.rmtree(tmp, ignore_errors=True)
    print("W3B STARTUP GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_bb_startup_gui_check"):
    sys.exit(main())
