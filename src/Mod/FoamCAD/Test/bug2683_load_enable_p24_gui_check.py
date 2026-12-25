# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 OD-A, BUG-2683, live: the ribbon's buttons are enabled when a document finishes loading.

Owner decision 2026-11-20. Baseline: the ribbon mirrors the native QActions, which the stock 150 ms activity timer
updates; a load calls ``updateActions(true)``, so the timer skips a tick (and keeps putting it off while the load's
events come) and the buttons a document enables lagged ~180 ms behind the end of the load (A-D3 diag, S4).
Fix (Gui/ribbon.py, the BUG-2874 approach): once a created document is no longer being read, RefreshTrigger sets the
native actions from their commands (``sync_ribbon_actions``) and runs a ribbon pass at once.

Each round closes every document (nothing open: the document buttons are disabled), opens a saved temporary copy
through ``open_router.open_paths`` (File > Open after its dialog) and, on a 5 ms GUI timer, notes when the load ends
(the document exists and is neither Restoring nor in its stepped open) and when each of those buttons is enabled again. Acceptance: every
one is enabled within LIMIT_MS of the load's end. Then a click on New Sketch through the input tools opens its panel.
Run: Distribution/gui_slot.py --script Test/bug2683_load_enable_p24_gui_check.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p24_live import on_gui  # noqa: E402

ROUNDS = 3
LIMIT_MS = 60.0
STATE = {}


def ribbon_buttons():
    import FoamGui
    from PySide6 import QtWidgets
    from Gui import ribbon
    root = ribbon._SHELL[0] or FoamGui.getMainWindow()
    out = {}
    for b in root.findChildren(QtWidgets.QToolButton):
        name = getattr(b, "_foamcad_action_name", "")
        if name and not name.startswith(("ui:", "wb:")) and b.isVisibleTo(root.window()):
            out.setdefault(name, []).append(b)
    return out


def enabled_names():
    return {n for n, bs in ribbon_buttons().items() if any(b.isEnabled() for b in bs)}


def close_all():
    import FoamApp
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    return list(FoamApp.listDocuments())


def start(path):
    """Note the disabled buttons, open *path*, and poll every 5 ms on the GUI thread (returns at once)."""
    import FoamApp
    from PySide6 import QtCore
    from Gui import open_router, ribbon
    before = enabled_names()
    STATE.clear()
    STATE.update(before=before, t_done=None, first=None, enabled_at={}, active_at={}, polls=0, held=[], last=0.0,
                 watch=("FoamCAD_Pad", "FoamCAD_Fillet", "FoamCAD_CreateSketch"), path=os.path.normcase(path))
    timer = QtCore.QTimer()
    timer.setInterval(5)

    def poll():
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - recorded, shown in the round's note
            STATE["error"] = repr(exc)

    def step():
        now = time.perf_counter()
        STATE["polls"] += 1
        if STATE["t_done"] is not None and now - STATE["last"] > 0.02:  # what held the GUI thread (diagnosis)
            STATE["held"].append([round((t - STATE["t_done"]) * 1000.0) for t in (STATE["last"], now)])
        STATE["last"] = now
        if STATE["t_done"] is None:
            for n in FoamApp.listDocuments():
                d = FoamApp.getDocument(n)
                if (os.path.normcase(d.FileName or "") == STATE["path"] and not d.Restoring
                        and not d.isRestoringStepped()):
                    STATE["t_done"] = now
            if STATE["t_done"] is None:
                return
        on = enabled_names()
        if STATE["first"] is None:
            STATE["first"] = sorted(on - before)
        for name in on - before:
            STATE["enabled_at"].setdefault(name, (now - STATE["t_done"]) * 1000.0)
        import FoamGui
        for name in STATE["watch"]:  # when the command itself says it is active (diagnosis of a late button)
            if name not in STATE["active_at"]:
                try:
                    if FoamGui.Command.get(name).isActive():
                        STATE["active_at"][name] = round((now - STATE["t_done"]) * 1000.0, 1)
                except Exception:  # noqa: BLE001
                    pass
        STATE.setdefault("active_doc_at", None)
        if STATE["active_doc_at"] is None and FoamApp.ActiveDocument is not None:
            STATE["active_doc_at"] = round((now - STATE["t_done"]) * 1000.0, 1)
        if now - STATE["t_done"] > 2.0:
            timer.stop()
            STATE["after"] = sorted(on)
            STATE["finished"] = True

    real = getattr(ribbon, "sync_ribbon_actions", None)
    if real is not None and not getattr(real, "_p24_wrapped", False):  # note each sync (diagnosis)
        def noted(*a, **k):
            began = time.perf_counter()
            try:
                return real(*a, **k)
            finally:
                STATE.setdefault("syncs", []).append((began, time.perf_counter()))
        noted._p24_wrapped = True
        ribbon.sync_ribbon_actions = noted
    timer.timeout.connect(poll)
    STATE["timer"] = timer
    timer.start()
    open_router.open_paths([path])
    return len(before)


def result(final=False):
    if not STATE.get("finished"):
        if final:  # what the poll saw, for the note of a round that never finished
            import FoamApp
            return {"error": STATE.get("error"), "polls": STATE.get("polls"), "t_done": STATE.get("t_done"),
                    "docs": [(n, FoamApp.getDocument(n).FileName, FoamApp.getDocument(n).Restoring)
                             for n in FoamApp.listDocuments()]}
        return None
    target = set(STATE["after"]) - STATE["before"]
    lags = {n: round(STATE["enabled_at"].get(n, 9999.0), 1) for n in target}
    return {"target": len(target), "max_ms": max(lags.values()) if lags else None,
            "late": sorted((v, n) for n, v in lags.items() if v > LIMIT_MS)[-8:],
            "at_first_poll": len(set(STATE["first"] or ()) & target), "polls": STATE["polls"],
            "command_active_at": STATE["active_at"],
            "syncs_ms": [[round((t - STATE["t_done"]) * 1000.0, 1) for t in s] for s in STATE.get("syncs", ())
                         if STATE["t_done"] is not None][:12],
            "held_ms": STATE["held"][:12], "active_doc_at": STATE.get("active_doc_at")}


def scenario(live, lane):
    mm = live.mm
    ok = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(20), width=mm(20), height=mm(10))[0]
    ok &= live.ex("CAD.SKETCH.CONSTRAIN", name="Sk", width=mm(8), height=mm(8), plane="XY", offset=mm(10))[0]
    if not lane.check(ok, "fixture: a box and a sketch through the facade"):
        return
    path = os.path.join(tempfile.mkdtemp(prefix="p24-2683-"), "load2683.FCStd")
    doc_name = live.made["document"]
    on_gui(lambda: __import__("FoamApp").getDocument(doc_name).saveCopy(path))
    lane.check(os.path.exists(path), "a temporary copy is saved", path)
    live.c.tool("session_detach")
    for n in range(1, ROUNDS + 1):
        left = on_gui(close_all)
        time.sleep(1.5)
        disabled = on_gui(lambda: len(ribbon_buttons()) - len(enabled_names()))
        lane.note("round %d: nothing open (%s); %d ribbon commands disabled" % (n, left, disabled))
        on_gui(lambda: start(path))
        got = None
        end = time.monotonic() + 30
        while got is None and time.monotonic() < end:
            time.sleep(0.25)
            got = on_gui(result)
        if got is None:
            got = on_gui(lambda: result(final=True))
        lane.note("round %d: %s" % (n, got))
        lane.check(got is not None and got.get("target", 0) > 0 and got.get("max_ms") is not None and got["max_ms"] <= LIMIT_MS,
                   "BUG-2683 round %d: every button the document enables is enabled within %d ms of the load's end"
                   % (n, LIMIT_MS), got)
    opened, err = live.c.tool("document_open", path=path, pid=os.getpid())
    if lane.check(not err and isinstance(opened, dict) and opened.get("session_id"), "document_open finds the loaded copy",
                  opened):
        live.c.tool("session_attach", session_id=opened["session_id"])
        live.open_tool("FoamCAD_CreateSketch", wait_ms=1500)
        panel = live.panel()
        lane.check(bool(panel.get("fields")), "a click on New Sketch right after the load opens its panel",
                   panel.get("title"))
        live.esc_to_idle()


L.run(scenario, "bug2683_load_enable", timeout=400)
