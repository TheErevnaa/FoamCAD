# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-17-4, a background result waits for an open task dialog.

A transaction of the core is one for the whole application: a result that landed while the Transform dialog was open
committed the dialog's change, in whichever document it landed, and Cancel took nothing back. When nothing had been
moved yet, it took the dialog's transaction away, so the move after it was not recorded and Cancel did nothing.
PartDesign's Pad panel and Assembly's joint panel hold a transaction the same way.
Here: moved before or after the result is due, the result for the same or another document, Cancel and OK; the job list
says that the result waits; a second command is not held up; the Cancel button of the job bar still drops it.
"""
import os
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402

DELAY_S = 4


def main():
    os.environ["FOAMCAD_EXECUTION"] = "scheduled"
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets
    from foamcad.facade.envelope import Quantity
    from Gui import job_host
    from Gui.commands import invoke

    last = threading.Timer(560, lambda: os._exit(97))
    last.daemon = True
    last.start()
    app = QtWidgets.QApplication.instance()
    box_timer = QtCore.QTimer()
    box_timer.timeout.connect(lambda: app.activeModalWidget() and app.activeModalWidget().reject())
    box_timer.start(500)
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def pump(done=lambda: False, timeout=1.0):
        end = time.time() + timeout
        while time.time() < end and not done():
            app.processEvents()
            time.sleep(0.005)
        return bool(done())

    def box(name, wait=True):
        out = []
        size = Quantity(5.0, "mm")
        invoke("CAD.PRIMITIVE.CREATE", then=out.append, kind="box", name=name, length=size, width=size, height=size)
        if wait:
            pump(lambda: bool(out), 120)
        return out

    def activate(doc):
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        pump(timeout=0.5)

    def rows():
        host = job_host.host()
        host._refresh()
        return [host.list.item(i).text() for i in range(host.list.count())] if host.list is not None else []

    def dialog_case(title, other, moved_first, press, count=1, tool=J.Transform):
        """Submit boxes, open the tool's dialog, change its value before or after the results are due, press *press*."""
        doc = FoamApp.newDocument("Dlg")
        doc.UndoMode = 1
        activate(doc)
        user = tool(doc, box, pump)
        target = doc
        if other:
            target = FoamApp.newDocument("Far")
            target.UndoMode = 1
            activate(target)
            box("FarOld")
        os.environ["FOAMCAD_TASK_DELAY_S"] = str(DELAY_S)
        job_host.host().shutdown()
        try:
            job_host.host().start_pool()
            pool = job_host.host().pool
            pump(lambda: any(pool.ready(n) for n in pool.usable()), 60)
            pump(timeout=3)
            outs = [box("New%d" % i, wait=False) for i in range(count)]
            activate(doc)
            steps = target.UndoCount
            user.open()
            pump(timeout=0.5)
            opened = bool(FoamGui.Control.activeDialog()) and not any(outs)
            check(title + ": the dialog is open before the result lands", opened)

            if moved_first:
                user.change()
            # the worker's sleep ends DELAY_S after its start; twice that and some is past it for every job here
            pump(lambda: all(outs), DELAY_S * (1 + count) + 6)
            for result in (r for out in outs for r in out):
                print("  not waiting: %r" % (result,), flush=True)
            check(title + ": the result waits for the dialog", not any(outs) and len(job_host.host().jobs()) == count)
            check(title + ": the job list says that it waits: %s" % rows(),
                  any("open dialog" in text for text in rows()))
            check(title + ": the dialog is still there", bool(FoamGui.Control.activeDialog()))
            if not moved_first:
                user.change()
            pump(timeout=0.5)
            check(title + ": the change shows, %s" % user.value(), abs(user.value() - user.after) < 1e-9)
            if press is None:
                host = job_host.host()
                host.cancel_button.click()
                check(title + ": the job bar's Cancel drops the waiting result",
                      pump(lambda: not host.jobs(), 5) and target.getObject("New0") is None)
                press = QtWidgets.QDialogButtonBox.Cancel
                outs = []
            if J.button(press) is not None:
                J.button(press).click()
            landed = pump(lambda: all(outs), 30)
            pump(timeout=1.0)
            wanted = user.after if press == QtWidgets.QDialogButtonBox.Ok else user.before
            check(title + ": after the dialog it is %g, wanted %g" % (user.value(), wanted),
                  abs(user.value() - wanted) < 1e-9)
            check(title + ": every result lands after the dialog",
                  landed and all(target.getObject("New%d" % i) is not None for i in range(len(outs))))
            check(title + ": undo steps %s" % target.UndoNames, target.UndoCount == steps + len(outs)
                  + (1 if press == QtWidgets.QDialogButtonBox.Ok and not other else 0))
        finally:
            os.environ.pop("FOAMCAD_TASK_DELAY_S", None)
            job_host.host().shutdown()
            if FoamGui.Control.activeDialog():
                FoamGui.Control.closeDialog()
            for name in {doc.Name, target.Name}:
                FoamGui.getDocument(name).resetEdit()
            for name in {doc.Name, target.Name}:
                FoamApp.closeDocument(name)
            pump(timeout=1.0)

    Box = QtWidgets.QDialogButtonBox
    for case in (("moved, same document", False, True, Box.Cancel),
                 ("not moved yet, same document", False, False, Box.Cancel),
                 ("moved, other document", True, True, Box.Cancel),
                 ("not moved yet, other document", True, False, Box.Cancel),
                 ("OK", False, True, Box.Ok),
                 ("two commands", False, True, Box.Cancel, 2),
                 ("job cancelled", False, True, None),
                 ("Pad", False, True, Box.Cancel, 1, J.Pad),
                 ("Pad, other document", True, True, Box.Cancel, 1, J.Pad),
                 ("joint", False, True, Box.Cancel, 1, J.Joint),
                 ("joint, other document", True, True, Box.Cancel, 1, J.Joint)):
        try:
            dialog_case(*case)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check(case[0] + ": completes without exception", False)
    box_timer.stop()
    last.cancel()
    print("P38 LANDING WAITS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p38_landing_waits_gui_check"):
    sys.exit(main())
