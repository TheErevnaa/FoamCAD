# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-17-2, closing a document asks about its commands.

Closing the tab or the window dropped a running or waiting command without a word, and Save in the close dialog wrote
the file without it. Now a question comes first: Wait keeps the document open, Close and Drop goes on.
The command is dropped only when the document closes: with Cancel at the save question it lands after all, and nothing
lands while that question is open.
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402

WAIT, DROP = "Wait", "Close and Drop"


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    from Gui import job_host
    run = J.Run("P38 CLOSE WITH JOB GUI")
    folder = tempfile.mkdtemp(prefix="p38-close-")

    def saved(label, change):
        doc = run.document(label)
        run.box("Old")
        doc.saveAs(os.path.join(folder, label + ".foamcad"))
        FoamGui.getDocument(doc.Name).Modified = False
        if change:
            run.box("Change")
        return doc

    def close_tab(label):
        area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
        next(w for w in area.subWindowList() if w.windowTitle().startswith(label)).close()
        run.pump(timeout=2.0)

    def start(two=False):
        """A command that runs, and one that waits behind it."""
        run.held_up(6)
        outs = [run.box("Wanted", wait=False)]
        if two:
            outs.append(run.command("DIRECT.MOVE.BODY", False, base="Old", position=[J.mm(50), J.mm(0), J.mm(0)]))
            outs.append(run.command("DIRECT.MOVE.BODY", False, base="Old", position=[J.mm(60), J.mm(0), J.mm(0)]))
        run.pump(timeout=1.0)
        del run.asked[:]
        return outs

    def buttons(*texts):
        texts = list(texts)

        def answer(box):
            labels = [b.text().replace("&", "") for b in box.findChildren(QtWidgets.QPushButton)]
            return next((t for t in texts if t in labels), None)
        run.answer = answer

    def question(title, label):
        run.check("%s: it asks: %s" % (title, run.asked),
                  bool(run.asked) and label in run.asked[0][0] and set(run.asked[0][1]) == {WAIT, DROP})

    def wait_then_lands(two):
        doc = saved("Keep", False)
        outs = start(two)
        states = {r.state for _e, r, _t in job_host.host().jobs()}
        run.check("commands: %s" % states, ("queued" in states) == two)
        buttons(WAIT)
        close_tab("Keep")
        question("Wait, waiting command %s" % two, "Keep")
        run.check("the document stays", doc.Name in FoamApp.listDocuments())
        run.check("every command lands", run.pump(lambda: all(outs), 90) and all(o[0].succeeded for o in outs)
                  and doc.getObject("Wanted") is not None)

    def escape_waits():
        doc = saved("Esc", False)
        out = start()
        close_tab("Esc")                 # `answer` picks nothing: the check rejects the box, as Esc does
        run.check("Esc waits", len(run.asked) == 1 and doc.Name in FoamApp.listDocuments()
                  and run.pump(lambda: bool(out[0]), 60) and out[0][0].succeeded)

    def drop(change):
        doc = saved("Drop", change)
        name, path = doc.Name, doc.FileName
        out = start()[0]
        buttons(DROP, "Save")
        close_tab("Drop")
        question("Drop, unsaved change %s" % change, "Drop")
        run.check("the save question comes only for the change: %d questions" % len(run.asked),
                  len(run.asked) == 1 + int(change))
        run.check("the document is closed, the command dropped", name not in FoamApp.listDocuments()
                  and not job_host.host().jobs() and not (out and out[0].succeeded))
        run.held_up(0)
        again = FoamApp.openDocument(path)
        run.pump(timeout=1.0)
        run.check("the file holds what was there without the command", again.getObject("Wanted") is None
                  and (again.getObject("Change") is not None) == change)

    def drop_then(press):
        """Close and Drop; the save question stays open until the result is due, then *press*."""
        doc = saved("Late", True)
        name, path = doc.Name, doc.FileName
        out = start()[0]
        due = time.time() + 14
        inside = []

        def answer(box):
            labels = [b.text().replace("&", "") for b in box.findChildren(QtWidgets.QPushButton)]
            if DROP in labels:
                return DROP
            if time.time() < due:
                return J.LATER
            inside.append(doc.getObject("Wanted") is not None)
            return press
        run.answer = answer
        close_tab("Late")
        run.check("%s at the save question: nothing landed while it was open: %s" % (press, inside), inside == [False])
        if press == "Cancel":
            run.check("Cancel at the save question: the command lands after all", name in FoamApp.listDocuments()
                      and run.pump(lambda: bool(out), 60) and out[0].succeeded and doc.getObject("Wanted") is not None)
            run.check("Cancel at the save question: the next command lands too", run.box("Next")[0].succeeded)
            return
        run.check("Save at the save question: closed", name not in FoamApp.listDocuments() and not job_host.host().jobs())
        run.held_up(0)
        again = FoamApp.openDocument(path)
        run.check("Save at the save question: the file is without the command", again.getObject("Wanted") is None
                  and again.getObject("Change") is not None)

    def quits():
        # an unsaved change: also a window that does not ask about the command stays open at the save question
        doc = saved("Quit", True)
        out = start()[0]
        buttons(WAIT, "Cancel")
        FoamGui.getMainWindow().close()
        run.pump(timeout=1.0)
        question("Quit", "Quit")
        run.check("Wait keeps the window: one question", len(run.asked) == 1 and doc.Name in FoamApp.listDocuments()
                  and FoamGui.getMainWindow().isVisible())
        run.check("the command lands", run.pump(lambda: bool(out), 60) and out[0].succeeded)

    def quits_two():
        """Two documents with a command each: asked once for each, and Wait at the second keeps both."""
        docs = [saved("One", False), saved("Two", False)]
        run.held_up(8)   # once: it ends the commands that run
        outs = []
        for doc in docs:
            run.activate(doc)
            outs.append(run.box("Wanted", wait=False))
        run.pump(timeout=1.0)
        del run.asked[:]
        if not run.check("Quit, two documents: a command each", len({e.doc_name for e, _r, _t in job_host.host().jobs()}) == 2):
            return   # the window would close under the checks that follow
        answers = [DROP, WAIT]
        run.answer = lambda _box: answers.pop(0) if answers else None
        FoamGui.getMainWindow().close()
        run.pump(timeout=1.0)
        run.check("Quit, two documents: each asks once: %s" % [text for text, _b in run.asked], len(run.asked) == 2
                  and {label for label in ("One", "Two") if any(label in text for text, _b in run.asked)} == {"One", "Two"})
        run.check("Quit, two documents: both stay", all(d.Name in FoamApp.listDocuments() for d in docs)
                  and FoamGui.getMainWindow().isVisible())
        run.pump(lambda: all(outs) and not job_host.host().jobs(), 60)
        landed = sorted(d.getObject("Wanted") is not None for d in docs)
        run.check("Quit, two documents: nothing closed, so both land: %s" % landed, landed == [True, True])

    def nothing_runs():
        doc = saved("Idle", False)
        name = doc.Name
        del run.asked[:]
        close_tab("Idle")
        run.check("control: without a command it closes and asks nothing", not run.asked
                  and name not in FoamApp.listDocuments())

    run.case(nothing_runs)
    run.case(wait_then_lands, False)
    run.case(wait_then_lands, True)
    run.case(escape_waits)
    run.case(drop, False)
    run.case(drop, True)
    run.case(drop_then, "Cancel")
    run.case(drop_then, "Save")
    run.case(quits)
    run.case(quits_two)
    return run.end()


if __name__ in ("__main__", "p38_close_with_job_gui_check"):
    sys.exit(main())
