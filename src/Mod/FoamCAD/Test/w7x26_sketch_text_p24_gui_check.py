# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X26 (BUG-3497): the Sketch Text dialog's OK while its command runs in a worker, driven through the
MCP input tools in the live window (run with Distribution/gui_slot.py; the session record is the result).

OK hands CAD.SKETCH.TEXT to the scheduler (2D.2); its undo step lands when the worker ends. While it runs, OK is
disabled and the dialog says "Working in the background…"; Esc closes the dialog and cancels the command, so the
cancelled text is never added later (0 undo steps). Without Esc, the dialog closes once the text is in: one OK, one
undo step.

The running-command items need a command that is still running when they are read: run FoamCAD with
FOAMCAD_TASK_DELAY_S=4 (the worker test hook, `foamcad/sched/worker_facade.py`). Without it they are skipped and
an [INFO] line says so; the one-OK-one-step items run either way.
"""

import os
import time

import p24_live as L

NAME = "w7x26_sketch_text_p24_gui_check"
DELAY = float(os.environ.get("FOAMCAD_TASK_DELAY_S", "0") or 0)
DIALOG = "Sketch Text"


def _jobs_idle(doc=None):
    from job_wait import jobs_idle
    return jobs_idle()


def _arm(name):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        g = FoamGui.getDocument(doc.Name)
        if g.getInEdit() is not None:
            g.resetEdit()
        g.setEdit(name)
        return True
    return f


def _status(doc=None):
    import FoamGui
    from PySide6 import QtWidgets
    label = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "FoamCADSketchTextStatus")
    return label.text() if label is not None else None


def _geometry(name):
    return lambda doc: doc.getObject(name).GeometryCount


def scenario(live, lane):
    def settle(seconds=120.0):
        end = time.monotonic() + seconds
        while not live.gui(_jobs_idle):
            if time.monotonic() > end:
                return False
            time.sleep(0.2)
        return True

    def dialog():
        return next((d for d in live.ui().get("dialogs") or [] if d.get("title") == DIALOG), None)

    def ok_enabled():
        d = dialog() or {}
        return next((b.get("enabled") for b in d.get("buttons") or [] if b.get("text") == "OK"), None)

    def open_text(sketch, string):
        live.gui(_arm(sketch))
        time.sleep(0.4)
        live.open_tool("FoamCAD_SketchText", wait_ms=1500)
        time.sleep(0.6)
        live.typ(string, widget="FoamCADSketchTextString", wait_ms=600)

    live.ex("CAD.SKETCH.CREATE", name="XT1", plane="XY")
    live.esc_to_idle()
    lane.note("FOAMCAD_TASK_DELAY_S=%s" % (DELAY or "unset"))

    # ---- Esc while the command runs: the dialog closes, the command is cancelled, 0 undo steps --------------------
    if DELAY:
        u = live.undo()
        open_text("XT1", "AB")
        out, err = live.ptr(action="click", widget="FoamCADSketchTextButtons", item="OK", wait_ms=1500)
        lane.check(not err, "OK takes a click", str(out)[:200])
        lane.check(not live.gui(_jobs_idle), "the text runs in a worker (FOAMCAD_TASK_DELAY_S)")
        lane.check(ok_enabled() is False, "BUG-3497: OK is disabled while the text runs (one OK, one command)",
                   dialog())
        lane.check("background" in (live.gui(_status) or ""), "BUG-3497: the dialog says it works in the background",
                   repr(live.gui(_status)))
        live.keys("Escape", widget="FoamCADSketchTextString", wait_ms=800)
        lane.check(dialog() is None, "BUG-3497: Esc closes the dialog while the text runs", dialog())
        lane.check(settle(), "the cancelled command ends")
        time.sleep(DELAY + 1.0)  # past the worker's hold: a text that was not cancelled would land by now
        lane.check(settle(), "no command is left running")
        lane.check(live.undo() - u == 0 and live.gui(_geometry("XT1")) == 0,
                   "BUG-3497: Esc cancels the running text (0 undo steps, no geometry added later)",
                   "undo+%s geometry=%s" % (live.undo() - u, live.gui(_geometry("XT1"))))
        live.esc_to_idle()
    else:
        lane.note("FOAMCAD_TASK_DELAY_S unset: the running-command items (OK disabled, Esc cancels) were skipped")

    # ---- OK and wait: one undo step, the dialog closes once the text is in ----------------------------------------
    u = live.undo()
    open_text("XT1", "CD")
    out, err = live.ptr(action="click", widget="FoamCADSketchTextButtons", item="OK", wait_ms=1500)
    lane.check(not err, "OK takes a click", str(out)[:200])
    lane.check(settle(), "the text command ends")
    lane.check(live.undo() - u == 1, "BUG-3497: OK commits the text in 1 undo step once its worker ends",
               "undo+%s names=%s" % (live.undo() - u, (live.ui().get("document") or {}).get("undo_names")))
    lane.check(live.gui(_geometry("XT1")) > 0, "the text's outlines are in the sketch", live.gui(_geometry("XT1")))
    lane.check(dialog() is None, "the dialog closes once the text is in", dialog())
    live.esc_to_idle()


L.run(scenario, NAME, timeout=600)
