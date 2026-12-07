# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3b B-C, interaction latency in the ribbon and the viewport.

Real QTest input on the real canvas.  Measures (and asserts the budgets for):

* ribbon refresh pass cost after a selection change (BUG-1673, ``_registered_enabled`` -> ``isActive``),
* click-to-highlight p95 / p99 (plan section 9: 100 / 200 ms),
* context popup p95 (150 ms) and the Python stages of the popup (BUG-1656),
* duplicate ribbon QToolButtons per command (BUG-1631): which are by design, which are not,
* window minimum height against a 516-px screen (BUG-1542).

Environment: FOAMCAD_WBC_OUT (record folder), FOAMCAD_WBC_CLICKS (40), FOAMCAD_WBC_POPUPS (12), FOAMCAD_WBC_PROFILE=1
(cProfile tables of one refresh pass and one popup).
"""
import cProfile
import io
import json
import os
import tempfile
import pstats
import statistics
import sys
import time
import traceback
from pathlib import Path

DEFAULT_OUT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w3b_c_latency_gui_check")
SCREEN_H = 516
passed = failed = 0


def log(line):
    print(line, flush=True)


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    log("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""))
    return ok


def pct(values, p):
    values = sorted(values)
    return round(values[min(len(values) - 1, int(round((len(values) - 1) * p / 100.0)))], 1) if values else None


def isometric(fx):
    """W7-X32 (BUG-3509): put the fixture's camera at the isometric view, fitted and at rest, before face points
    are read. ``viewAxonometric()`` animates and a ``fitAll()`` straight after it stops the camera where it stands,
    so the new document's Top view exposed only 4 faces (BUG-3500). A fixture that does this itself (``axonometric``)
    is used as is; otherwise request the view (up to three times: one made in the turn of the first recompute can be
    dropped), wait for the isometric direction and a still camera, fit, and wait for stillness again."""
    if hasattr(fx, "axonometric"):
        return fx.axonometric()

    def orientation():
        return tuple(round(v, 4) for v in fx.view.getCameraOrientation().Q)

    def still(predicate, timeout):
        end, last, same = time.monotonic() + timeout, None, 0
        while time.monotonic() < end and same < 3:
            fx.wait(100)
            now = orientation(), tuple(round(c, 5) for c in fx.view.getCameraNode().position.getValue().getValue())
            same = same + 1 if (now == last and predicate()) else 0
            last = now
        return same >= 3

    def iso():
        d = fx.view.getViewDirection()
        return all(abs(abs(c) - 0.57735) < 0.01 for c in (d.x, d.y, d.z))

    fx.wait(300)
    ok = False
    for _ in range(3):
        fx.view.viewAxonometric()
        ok = still(iso, 2.5)
        if ok:
            break
    fx.view.fitAll()
    ok = still(lambda: True, 4.0) and ok
    fx._points = None
    return ok


def profile_text(profile, limit=22):
    stream = io.StringIO()
    pstats.Stats(profile, stream=stream).sort_stats("cumulative").print_stats(limit)
    return stream.getvalue()


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from viewport_fixture import Fixture
    from Gui import ribbon

    env = os.environ.get
    out = Path(env("FOAMCAD_WBC_OUT", DEFAULT_OUT))
    out.mkdir(parents=True, exist_ok=True)
    tag = env("FOAMCAD_WBC_TAG", time.strftime("%H%M%S"))
    n_clicks, n_popups = int(env("FOAMCAD_WBC_CLICKS", "40")), int(env("FOAMCAD_WBC_POPUPS", "12"))
    want_profile = env("FOAMCAD_WBC_PROFILE", "") == "1"
    record = {"tag": tag}
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    Q = QtCore.Qt

    def ms(t0):
        return (time.perf_counter() - t0) * 1000.0

    def settle(span=60):
        end = time.perf_counter() + span / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    fx = Fixture(name="w3b_c")
    fx.wait(600)
    canvas = fx.canvas
    log("[INFO] isometric camera before the face points: %s" % (isometric(fx),))
    faces = fx.visible_faces()
    keys = sorted(faces)
    check("fixture exposes enough visible faces (%d)" % len(keys), len(keys) >= 8)
    settle(1200)  # the ribbon's settle passes after the new document

    # ------------------------------------------------------------ BUG-1631: duplicate buttons
    by_name = {}
    for button in window.findChildren(QtWidgets.QToolButton):
        name = getattr(button, "_foamcad_action_name", "")
        if name:
            by_name.setdefault(name, []).append(button)
    dups = {}
    for name, buttons in by_name.items():
        if len(buttons) > 1:
            places = []
            for b in buttons:
                chain, w = [], b
                while w is not None and len(chain) < 12:
                    if w.objectName().startswith("FoamCADRibbonGroup_"):
                        chain.append(w.objectName())
                        break
                    w = w.parentWidget()
                places.append(chain[0] if chain else "?")
            dups[name] = places
    record["duplicate_buttons"] = {"buttons_total": sum(len(v) for v in by_name.values()),
                                   "commands_total": len(by_name), "duplicated": dups}
    log("[INFO] ribbon buttons %d, commands %d, commands with >1 button: %d"
        % (record["duplicate_buttons"]["buttons_total"], len(by_name), len(dups)))
    for name, places in sorted(dups.items()):
        log("[INFO] DUP %s -> %s" % (name, places))
    for name in ("FoamCAD_DrawingNewSheet", "FoamCAD_DrawingBaseView", "FoamCAD_DrawingExportPdf"):
        found = window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
        visible = [b for b in found if b.isVisibleTo(window) and b.isVisible()]
        log("[INFO] %s: %d buttons by object name, %d visible" % (name, len(found), len(visible)))
        record.setdefault("drawing_buttons", {})[name] = {"all": len(found), "visible": len(visible)}

    def measure(label, n_clicks, n_popups):
        rec = record.setdefault(label, {})
        keys = sorted(faces)
        # ------------------------------------------------------------ ribbon refresh pass
        names_time = {}
        original = ribbon._registered_enabled

        def timed(name):
            t0 = time.perf_counter()
            try:
                return original(name)
            finally:
                names_time[name] = names_time.get(name, 0.0) + (time.perf_counter() - t0) * 1000.0

        ribbon._registered_enabled = timed
        try:
            FoamGui.Selection.clearSelection()
            settle(1200)
            point = faces[keys[0]]
            QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
            settle(40)
            names_time.clear()
            passes = []
            for _ in range(5):
                t0 = time.perf_counter()
                ribbon._refresh_button_actions()
                passes.append(ms(t0))
            top = sorted(names_time.items(), key=lambda kv: -kv[1])[:12]
            rec["refresh_pass_ms"] = [round(v, 1) for v in passes]
            rec["refresh_top_isactive_ms_total_of_5"] = [(n, round(v, 1)) for n, v in top]
            log("[INFO] _refresh_button_actions passes (selection set) ms: %s" % [round(v, 1) for v in passes])
            log("[INFO] _registered_enabled calls: %d names, total %.1f ms of 5 passes; top %s"
                % (len(names_time), sum(names_time.values()), top[:6]))
        finally:
            ribbon._registered_enabled = original
        if want_profile:
            profile = cProfile.Profile()
            profile.enable()
            ribbon._refresh_button_actions()
            profile.disable()
            (out / ("profile-refresh-%s-%s.txt" % (label, tag))).write_text(profile_text(profile, 30), encoding="utf-8")

        # ------------------------------------------------------------ clicks: to handler, to refresh-pass done
        passes_seen = []
        trigger = ribbon._REFRESH_TRIGGER[0]
        # W7-X32 (BUG-3509): count the trigger's own passes as the product runs them. The trigger steps the
        # iterator `_iter_refresh_button_actions` in 8 ms slices (SLICE_S) with the event loop between; this check
        # used to put the whole-pass `_refresh_button_actions` in its place, so every pass during the clicks
        # blocked the GUI thread for all of its 40 ms at 2,000 bodies, which the product never does.
        real_refresh = trigger._refresh if trigger is not None else None

        def counted_refresh(*a, **k):
            steps = real_refresh(*a, **k)
            if not hasattr(steps, "__next__"):
                return steps

            def timed():
                spent = 0.0
                while True:
                    t0 = time.perf_counter()
                    try:
                        value = next(steps)
                    except StopIteration:
                        spent += time.perf_counter() - t0
                        break
                    spent += time.perf_counter() - t0
                    yield value
                passes_seen.append(spent * 1000.0)  # a pass replaced half-way by a newer one is not counted
            return timed()

        if trigger is not None:
            trigger._refresh = counted_refresh
        samples, misses = [], 0
        for index in range(n_clicks):
            point = faces[keys[index % len(keys)]]
            seen = len(passes_seen)
            FoamGui.Selection.clearSelection()
            settle(80)  # the ribbon pass this clear requested (SELECTION_MS = 40) is not part of the next click
            # W7-X32 (BUG-3509): on a busy machine that pass (40 ms at 2,000 bodies) ran late, inside the next
            # click's window (46 passes for 40 clicks, p95 139.8 ms). A selection pass is followed by its settle
            # passes (RefreshTrigger.SETTLE_MS, up to 900 ms later): wait for the first pass and its settle
            # passes (the last click's request joins this one), 1.5 s at most
            end = time.perf_counter() + 1.5
            wanted = seen + 1 + len(getattr(trigger, "SETTLE_MS", ()))
            while trigger is not None and len(passes_seen) < wanted and time.perf_counter() < end:
                settle(10)
            settle(20)
            click_profile = cProfile.Profile() if (want_profile and index == 10) else None
            t0 = time.perf_counter()
            if click_profile is not None:
                click_profile.enable()
            QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
            app.processEvents()
            got = bool(FoamGui.Selection.getSelectionEx())
            while not got and ms(t0) < 500:
                app.processEvents()
                time.sleep(0.002)
                got = bool(FoamGui.Selection.getSelectionEx())
            if click_profile is not None:
                click_profile.disable()
                (out / ("profile-click-%s-%s.txt" % (label, tag))).write_text(profile_text(click_profile, 40), encoding="utf-8")
            samples.append(ms(t0))
            misses += int(not got)
        if trigger is not None:
            trigger._refresh = real_refresh
        rec["click_ms"] = [round(v, 1) for v in samples]
        rec["click_summary"] = {"n": len(samples), "median": round(statistics.median(samples), 1),
                                   "p95": pct(samples, 95), "p99": pct(samples, 99), "max": round(max(samples), 1),
                                   "unselected": misses}
        rec["refresh_pass_during_clicks_ms"] = {"n": len(passes_seen), "median": round(statistics.median(passes_seen), 1) if passes_seen else None,
                                                   "max": round(max(passes_seen), 1) if passes_seen else None}
        log("[INFO] click: %s; refresh passes during clicks: %s" % (rec["click_summary"], rec["refresh_pass_during_clicks_ms"]))
        check(label + ": " + "click-to-highlight p95 <= 100 ms (%s)" % pct(samples, 95), pct(samples, 95) <= 100.0)
        check(label + ": " + "click-to-highlight p99 <= 200 ms (%s)" % pct(samples, 99), pct(samples, 99) <= 200.0)
        check(label + ": " + "every click selected something (%d misses)" % misses, misses <= len(samples) // 10)
        FoamGui.Selection.clearSelection()
        settle(300)

        # ------------------------------------------------------------ context popup
        popup_ms, wrong, no_popup = [], 0, 0
        first_profile = None
        from Gui import gestures, viewport_menu
        stage = {"build": [], "populate": [], "state": []}
        orig_state, orig_populate = viewport_menu.runtime_state, viewport_menu.populate_menu

        def timed_state(*a, **k):
            t0 = time.perf_counter()
            try:
                return orig_state(*a, **k)
            finally:
                stage["state"].append(ms(t0))

        def timed_populate(*a, **k):
            t0 = time.perf_counter()
            try:
                return orig_populate(*a, **k)
            finally:
                stage["populate"].append(ms(t0))

        viewport_menu.runtime_state = timed_state
        viewport_menu.populate_menu = timed_populate
        gest_state = getattr(gestures, "runtime_state", None)
        gest_populate = getattr(gestures, "populate_menu", None)
        if gest_state is not None:
            gestures.runtime_state = timed_state
        if gest_populate is not None:
            gestures.populate_menu = timed_populate
        try:
            for index in range(n_popups):
                key = keys[(index * 3) % len(keys)]
                point = faces[key]
                FoamGui.Selection.clearSelection()
                settle(40)
                state = {"t": None, "sel": None}
                profile = cProfile.Profile() if (want_profile and index == n_popups - 1 and label == "small") else None
                t0 = time.perf_counter()
                timer = QtCore.QTimer()
                timer.setTimerType(Q.PreciseTimer)
                timer.setInterval(1)

                def poll():
                    pop = app.activePopupWidget()
                    if pop is not None and state["t"] is None:
                        state["t"] = ms(t0)
                        state["sel"] = fx.selection_items()
                        if profile is not None:
                            profile.disable()
                        pop.close()

                timer.timeout.connect(poll)
                timer.start()
                if profile is not None:
                    profile.enable()
                QtTest.QTest.mouseClick(canvas, Q.RightButton, Q.NoModifier, point)
                give_up = time.perf_counter() + 3.0
                while state["t"] is None and time.perf_counter() < give_up:
                    app.processEvents()
                    time.sleep(0.001)
                timer.stop()
                if profile is not None:
                    try:
                        profile.disable()
                    except Exception:  # noqa: BLE001
                        pass
                    first_profile = profile
                settle(40)
                if state["t"] is None:
                    no_popup += 1
                    continue
                popup_ms.append(state["t"])
                held = {name for name, _ in (state["sel"] or [])}
                wrong += int(TARGET_ROOT.get(key[0]) not in held)
        finally:
            viewport_menu.runtime_state, viewport_menu.populate_menu = orig_state, orig_populate
            if gest_state is not None:
                gestures.runtime_state = gest_state
            if gest_populate is not None:
                gestures.populate_menu = gest_populate
        rec["popup_ms"] = [round(v, 1) for v in popup_ms]
        rec["popup_summary"] = {"n": len(popup_ms), "no_popup": no_popup, "wrong_target": wrong,
                                   "median": round(statistics.median(popup_ms), 1) if popup_ms else None,
                                   "p95": pct(popup_ms, 95), "max": round(max(popup_ms), 1) if popup_ms else None}
        rec["popup_stage_ms"] = {k: [round(v, 1) for v in vals] for k, vals in stage.items()}
        log("[INFO] popup: %s; stages %s" % (rec["popup_summary"], rec["popup_stage_ms"]))
        if first_profile is not None:
            (out / ("profile-popup-%s-%s.txt" % (label, tag))).write_text(profile_text(first_profile, 40), encoding="utf-8")
        check(label + ": " + "context popup opened on every click (%d no popup)" % no_popup, no_popup == 0 and len(popup_ms) >= 10)
        check(label + ": " + "context popup p95 <= 150 ms (%s)" % pct(popup_ms, 95), bool(popup_ms) and pct(popup_ms, 95) <= 150.0)
        check(label + ": " + "context popup never on the wrong target (%d)" % wrong, wrong == 0)
        FoamGui.Selection.clearSelection()


    measure("small", n_clicks, n_popups)
    # BUG-1673: the same pass, click and popup in a document with many bodies
    n_bodies = int(env("FOAMCAD_WBC_BODIES", "2000"))
    if n_bodies:
        import Part
        t0 = time.perf_counter()
        shape = Part.makeBox(5, 5, 5)
        for i in range(n_bodies):
            o = fx.doc.addObject("Part::Feature", "Bulk%d" % i)
            o.Shape = shape
            o.Placement = FoamApp.Placement(FoamApp.Vector(200 + 8 * (i % 50), 8 * (i // 50), 0), FoamApp.Rotation())
            if i % 3 == 0:
                o.ViewObject.Visibility = False
        fx.doc.recompute()
        log("[INFO] built %d bulk bodies in %.1f s" % (n_bodies, time.perf_counter() - t0))
        settle(1500)
        for label, fn in (("ShowHidden", "IsActive"), ("InvertVisibility", "IsActive")):
            cmd = FoamGui.Command.get("FoamCAD_" + label)
            t0 = time.perf_counter()
            cmd.isActive()
            record.setdefault("bulk_isactive_ms", {})[label] = round(ms(t0), 1)
        log("[INFO] bulk IsActive ms: %s" % record["bulk_isactive_ms"])
        measure("bulk%d" % n_bodies, n_clicks, n_popups)

    # ------------------------------------------------------------ BUG-1542 window minimum
    window.showNormal()
    settle(500)
    hint = window.minimumSizeHint()
    rows = []
    for widget in [window.menuBar(), window.statusBar(), window.centralWidget()] + list(
            window.findChildren(QtWidgets.QDockWidget)) + list(window.findChildren(QtWidgets.QToolBar)):
        if widget is None or not widget.isVisible():
            continue
        h = widget.minimumSizeHint()
        rows.append((h.height(), h.width(), widget.minimumHeight(), widget.objectName() or widget.metaObject().className()))
    rows.sort(reverse=True)
    record["window_minimum"] = {"hint": [hint.width(), hint.height()], "minimumSize": [window.minimumWidth(), window.minimumHeight()],
                                "parts": rows[:14]}
    log("[INFO] window minimumSizeHint %dx%d minimumSize %dx%d; parts %s"
        % (hint.width(), hint.height(), window.minimumWidth(), window.minimumHeight(), rows[:10]))
    structure = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    tabs = getattr(structure, "_foamcad_tabs", None)
    labels = tuple(tabs.tabText(i) for i in range(tabs.count())) if tabs else ()
    check("Structure tabs unchanged: %s" % (labels,), labels == ("Structure", "Layers", "Selection", "Groups", "Views"))
    check("Structure Selection page buttons still found by name",
          all(window.findChild(QtWidgets.QPushButton, "FoamCADStructure" + n) is not None
              for n in ("Tangentchain", "Coplanar", "Sameradius", "Holes", "SelectionRules", "Saveselection")))
    check("window minimum height fits a %d px screen (%d)" % (SCREEN_H, hint.height()), hint.height() <= SCREEN_H)

    fx.close()
    (out / ("record-%s.json" % tag)).write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
    log("W3B-C LATENCY GUI: %d pass, %d fail" % (passed, failed))
    return 1 if failed else 0


TARGET_ROOT = {"Box": "Box", "Cyl": "Cyl", "Lnk": "Comp", "Plate": "Plate", "Inner": "Comp"}


if __name__ in ("__main__", "w3b_c_latency_gui_check"):
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
