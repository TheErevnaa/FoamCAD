# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-17-1 and F-17-3, a background command belongs to its document.

F-17-1: a Cut or Offset Face that landed while another document was active hid the operands of that other document and
gave its own new node no view provider. F-17-3: the Cancel button of the job bar cancelled the first document's
command, not the active one's, and the job list did not say which document a command belongs to.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402


def state(doc):
    """What the user sees of each object: (shown, view provider)."""
    return {o.Name: (o.ViewObject.Visibility, type(getattr(o.ViewObject, "Proxy", None)).__name__)
            for o in doc.Objects if not o.Name.startswith("FoamCAD")}


def main():
    import FoamGui
    from Gui import job_host
    run = J.Run("P38 JOB DOCUMENT GUI")

    def offset(wait=True):
        return run.command("DIRECT.OFFSET.FACE", wait, base="Box", faces=[6], distance=J.mm(3))

    def cut(wait=True):
        return run.command("CAD.BOOLEAN.CUT", wait, base="Base", tool="Tool")

    def lands_elsewhere(title, boxes, operation):
        def prepare(label):
            doc = run.document(label)
            for name, size in boxes:
                run.box(name, size)
            return doc

        control = prepare(title + "Control")
        operation()
        run.pump(timeout=1.5)
        other = prepare(title + "Other")
        operation()
        run.pump(timeout=1.5)
        for obj in other.Objects:                  # shown again by the user
            if not obj.Name.startswith("FoamCAD"):
                obj.ViewObject.Visibility = True
        FoamGui.getDocument(other.Name).Modified = False
        before = state(other)
        mine = prepare(title + "Mine")
        run.held_up(5)
        run.activate(mine)
        out = operation(False)
        run.pump(timeout=1.0)
        run.activate(other)
        run.check(title + ": it runs while the other document is active", not out)
        run.check(title + ": it lands", run.pump(lambda: bool(out), 60) and out[0].succeeded)
        run.pump(timeout=1.5)
        run.check("%s: the other document looks as before: %s" % (title, state(other)), state(other) == before)
        run.check(title + ": and is not marked as changed", not FoamGui.getDocument(other.Name).Modified)
        run.check("%s: its own document looks as when it is active: %s" % (title, state(mine)),
                  state(mine) == state(control))

    def cancel_button():
        first, second = run.document("First"), run.document("Second")
        run.held_up(8)
        host = job_host.host()
        run.activate(first)
        out_first = run.box("InFirst", wait=False)
        host._refresh()
        rows = [host.list.item(i).text() for i in range(host.list.count())]
        run.check("one document: the list names no document: %s" % rows, rows and "First" not in rows[0])
        run.activate(second)
        out_second = run.box("InSecond", wait=False)
        run.pump(timeout=1.0)
        host._refresh()
        rows = [host.list.item(i).text() for i in range(host.list.count())]
        run.check("two documents: the list names them: %s" % rows,
                  len(rows) == 2 and any("First" in r for r in rows) and any("Second" in r for r in rows))
        run.check("the Cancel button says whose command it takes: %s" % host.cancel_button.toolTip(),
                  "Second" in host.cancel_button.toolTip())
        host.cancel_button.click()
        run.pump(timeout=1.0)
        left = [entry.doc_name for entry, _receipt, _task in host.jobs()]
        run.check("Cancel takes the command of the active document; left: %s" % left, left == [first.Name])
        run.check("the command of the other document lands", run.pump(lambda: bool(out_first), 60)
                  and out_first[0].succeeded and first.getObject("InFirst") is not None)
        run.check("the cancelled one made nothing", second.getObject("InSecond") is None
                  and not (out_second and out_second[0].succeeded))
        run.activate(first)
        out_first = run.box("Again", wait=False)
        run.pump(timeout=1.0)
        run.activate(second)
        host.cancel_button.click()
        run.pump(timeout=1.0)
        run.check("with no command of its own, the button takes the other document's", not host.jobs())

    run.case(lands_elsewhere, "Offset", [("Box", (20, 10, 5))], offset)
    run.case(lands_elsewhere, "Cut", [("Base", (20, 20, 10)), ("Tool", (5, 5, 30))], cut)
    run.case(cancel_button)
    return run.end()


if __name__ in ("__main__", "p38_job_document_gui_check"):
    sys.exit(main())
