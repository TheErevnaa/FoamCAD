# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-35-1, undo and redo while a command still computes in a worker.

Ctrl+Z took back the step before the running command, which then landed on the older model or failed there. Now undo takes
the running command first, by every way there is, and redo waits.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402
from job_wait import in_front  # noqa: E402

#: title: (command, its parameters on the body "Plate", 100 x 50 x 20 at the origin)
COMMANDS = {
    "Fillet": ("CAD.FILLET", lambda doc: dict(base="Plate", edges=[1], radius=J.mm(4))),
    "Pull": ("DIRECT.PULL.PLANAR", lambda doc: dict(base="Plate", faces=[end_face(doc)], distance=J.mm(30))),
    "Combine": ("DIRECT.COMBINE.SUBTRACT", lambda doc: dict(base="Plate", tool="Tool")),
}


def end_face(doc):
    return next(i for i, f in enumerate(doc.Plate.Shape.Faces, 1) if abs(f.BoundBox.XMin - 100) < 1e-6)


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets
    from Gui import job_host, native_tasks
    from Gui.commands import session
    Qt = QtCore.Qt
    run = J.Run("P38 UNDO WHILE RUNNING GUI", limit=900)
    window = FoamGui.getMainWindow()

    def model(label):
        """Plate, Tool and Last: "Last" is the step before the command that runs."""
        doc = run.document(label)
        run.box("Plate", (100, 50, 20))
        run.box("Tool", (10, 10, 40))
        run.box("Last")
        return doc

    def running(doc):
        return [r for r in job_host.in_flight(doc.Name) if r.state == "running"]

    def start(title, doc, **changed):
        command, params = COMMANDS[title]
        out = run.command(command, False, **{**params(doc), **changed})
        run.pump(lambda: bool(running(doc)), 60)
        run.pump(timeout=0.5)
        if not running(doc):
            raise RuntimeError("%s is not running" % title)
        return out

    def settle(doc):
        run.pump(lambda: not job_host.in_flight(doc.Name), 60)
        run.pump(timeout=1.0)

    def state(doc):
        return (sorted(o.Name for o in doc.Objects), list(doc.UndoNames), list(doc.RedoNames),
                round(doc.Plate.Shape.Volume, 3), sorted(o.Name for o in doc.Objects if o.ViewObject.Visibility))

    def said():
        return window.statusBar().currentMessage()

    def key(letter, target=None):
        def send():
            app = QtWidgets.QApplication
            widget = target or FoamGui.activeDocument().ActiveView.graphicsView()
            for _attempt in range(20):      # another program may take the front at any moment
                in_front(window, 5.0)
                if app.activeWindow() is not widget.window():
                    widget.window().activateWindow()
                widget.setFocus(Qt.OtherFocusReason)
                run.pump(timeout=0.1)
                if app.activeWindow() is not None and app.focusWidget() is widget:
                    break
            else:
                raise RuntimeError("the keyboard is at %s, not at %s" % (app.focusWidget(), widget))
            QtTest.QTest.keyClick(widget, letter, Qt.ControlModifier)
        return send

    def menu(command):
        def click():
            action = next(a for m in window.menuBar().findChildren(QtWidgets.QMenu) + [None] if m is not None
                          for a in m.actions() if a in FoamGui.Command.get(command).getAction())
            run.pump(timeout=0.5)       # the state of the actions follows on a timer
            action.trigger()
        return click

    def from_list(kind, steps):
        """The list beside the button, opened, and its entry number `steps` chosen."""
        def choose():
            box = next(m for m in window.findChildren(QtWidgets.QMenu) + QtWidgets.QApplication.allWidgets()
                       if m.inherits(kind))
            box.aboutToShow.emit()
            print("    list:", [a.text() for a in box.actions()][:steps + 1], flush=True)
            box.actions()[steps - 1].trigger()
        return choose

    undo_button = lambda: native_tasks.run_command("Std_Undo")  # noqa: E731
    redo_button = lambda: native_tasks.run_command("Std_Redo")  # noqa: E731
    ways = {
        "Ctrl+Z": key(Qt.Key_Z),
        "the Undo button": undo_button,
        "the Edit menu": menu("Std_Undo"),
        "the Undo list": from_list("Gui::Dialog::UndoDialog", 1),
        "a message to the view": lambda: FoamGui.SendMsgToActiveView("Undo"),
    }

    def takes_back(title, way):
        doc = model("Undo")
        run.held_up(4)
        before = state(doc)
        out = start(title, doc)
        ways[way]()
        run.pump(timeout=0.3)
        text = said()
        settle(doc)
        run.check("%s by %s: the model is as before the command: %s" % (title, way, doc.UndoNames[:2]), state(doc) == before)
        run.check("%s by %s: it says so: %r" % (title, way, text), "cancelled" in text)
        run.check("%s by %s: nothing landed: %s" % (title, way, [r.status.value for r in out]),
                  not any(r.succeeded for r in out))
        ways[way]()
        settle(doc)
        run.check("%s by %s: the next undo takes the step before: %s, focus %s, window %s" % (
            title, way, doc.UndoNames[:2], type(QtWidgets.QApplication.focusWidget()).__name__,
            type(QtWidgets.QApplication.activeWindow()).__name__), doc.getObject("Last") is None
                  and doc.getObject("Tool") is not None and round(doc.Plate.Shape.Volume, 3) == before[3])

    for title in ("Fillet", "Pull", "Combine"):
        run.case(takes_back, title, "Ctrl+Z")
    for way in list(ways)[1:]:
        run.case(takes_back, "Fillet", way)

    def twice():
        doc = model("Twice")
        run.held_up(4)
        start("Fillet", doc)
        undo_button()
        undo_button()
        settle(doc)
        run.check("two undos in a row take the command and the step before: %s" % doc.UndoNames,
                  doc.getObject("Fillet") is None and doc.getObject("Last") is None and doc.getObject("Tool") is not None)
        redo_button()
        settle(doc)
        run.check("redo brings the step before back", doc.getObject("Last") is not None and doc.getObject("Fillet") is None)

    def two_of_the_list():
        doc = model("List")
        run.held_up(4)
        start("Fillet", doc)
        from_list("Gui::Dialog::UndoDialog", 2)()
        settle(doc)
        run.check("two steps of the list: the command and the step before: %s" % doc.UndoNames,
                  doc.getObject("Fillet") is None and doc.getObject("Last") is None and doc.getObject("Tool") is not None)

    def failed_since():
        doc = model("Failed")
        run.held_up(3)
        start("Fillet", doc, radius=J.mm(400))
        box = next(m for m in window.findChildren(QtWidgets.QMenu) + QtWidgets.QApplication.allWidgets()
                   if m.inherits("Gui::Dialog::UndoDialog"))
        box.aboutToShow.emit()
        settle(doc)                                     # it fails while the list is open
        box.actions()[1].trigger()
        settle(doc)
        run.check("a command of the open list that failed is no step: %s" % doc.UndoNames,
                  doc.getObject("Last") is None and doc.getObject("Tool") is not None)

    def empty_stack():
        doc = run.document("Empty")
        run.held_up(4)
        run.box("First", wait=False)
        run.pump(lambda: bool(running(doc)), 60)
        run.pump(timeout=1.0)
        action = FoamGui.Command.get("Std_Undo").getAction()[0]
        run.check("with no step yet, Undo can be used while the first command runs",
                  FoamGui.Command.get("Std_Undo").isActive() and action.isEnabled())
        undo_button()
        settle(doc)
        run.check("and takes that one back: %s %s %r" % ([o.Name for o in doc.Objects], doc.UndoNames, said()),
                  doc.getObject("First") is None)

    def redo(way, fails):
        doc = model("Redo")
        undo_button()
        settle(doc)
        run.check("(Last is undone)", doc.getObject("Last") is None and doc.RedoCount == 1)
        run.held_up(4)
        out = start("Fillet", doc, **({"radius": J.mm(400)} if fails else {}))
        way()
        run.pump(timeout=0.3)
        text = said()
        run.check("redo waits: %r" % text, "waits" in text and doc.getObject("Last") is None and bool(running(doc)))
        settle(doc)
        if fails:
            run.check("the command failed, and the redo is done then", not out[0].succeeded
                      and doc.getObject("Last") is not None)
        else:
            run.check("the command landed and there is nothing to redo: %r" % said(), out[0].succeeded
                      and doc.getObject("Fillet") is not None and doc.getObject("Last") is None
                      and "nothing to redo" in said())

    def undo_waits():
        """What makes no undo step (a trial on a copy) is not cancelled: undo waits for it."""
        from foamcad.facade.envelope import ExecutionMode
        for radius in (4, 400):                         # the second one fails while the undo waits
            doc = model("Waits%d" % radius)
            run.held_up(4)
            command, params = COMMANDS["Fillet"]
            out = run.command(command, False, mode=ExecutionMode.PREVIEW_ONLY, priority=None,
                              **{**params(doc), "radius": J.mm(radius)})
            run.pump(lambda: bool(running(doc)), 10)
            if not running(doc):
                run.check("(a trial runs in this process: nothing to wait for)", bool(out))
                continue
            undo_button()
            run.pump(timeout=0.3)
            text = said()
            settle(doc)
            run.check("undo waits for a trial, then takes the step before: %r, %r" % (text, said()),
                      "waits" in text and doc.getObject("Last") is None and doc.getObject("Tool") is not None and bool(out))

    def later_command():
        """A command started while a redo waits comes after it."""
        doc = model("Later")
        undo_button()
        settle(doc)
        run.held_up(3)
        start("Fillet", doc, radius=J.mm(400))
        redo_button()
        out = run.box("After", wait=False)
        settle(doc)
        run.check("the order is kept: redo, then the later command: %s" % doc.UndoNames[:2], out and out[0].succeeded
                  and doc.getObject("Last") is not None and doc.getObject("After") is not None
                  and "Primitive" in doc.UndoNames[0])

    def two_documents():
        busy = model("Busy")
        other = model("Other")
        run.activate(busy)
        run.held_up(6)
        out = start("Fillet", busy)
        run.activate(other)
        undo_button()
        run.pump(timeout=0.2)
        run.check("a document with nothing running undoes at once", other.getObject("Last") is None and bool(running(busy)))
        redo_button()
        run.pump(timeout=0.2)
        run.check("and redoes at once", other.getObject("Last") is not None and bool(running(busy)))
        settle(busy)
        run.check("the command of the other document lands", bool(out) and out[0].succeeded
                  and busy.getObject("Last") is not None and busy.getObject("Fillet") is not None)

    def text_field():
        doc = model("Text")
        field = QtWidgets.QLineEdit(window)
        field.show()
        field.setFocus()
        run.held_up(4)
        out = start("Fillet", doc)
        in_front(window, 60.0)
        field.setFocus()
        QtTest.QTest.keyClicks(field, "abc")
        key(Qt.Key_Z, field)()
        run.pump(timeout=0.3)
        run.check("Ctrl+Z in a text field is the field's own: %r" % field.text(), field.text() != "abc" and bool(running(doc)))
        field.deleteLater()
        settle(doc)
        run.check("and the command lands", bool(out) and out[0].succeeded and doc.getObject("Last") is not None)

    def sketch():
        import Part
        doc = model("Sketch")
        drawn = doc.addObject("Sketcher::SketchObject", "Sketch")
        doc.recompute()
        run.held_up(6)
        out = start("Fillet", doc)
        FoamGui.activeDocument().setEdit("Sketch")
        run.pump(timeout=0.5)
        for number in (1, 2):
            doc.openTransaction("Line %d" % number)
            drawn.addGeometry(Part.LineSegment(FoamApp.Vector(0, number, 0), FoamApp.Vector(9, number, 0)), False)
            doc.commitTransaction()
        undo_button()
        run.pump(timeout=0.2)
        run.check("undo in an open sketch takes its last line at once: %d lines" % drawn.GeometryCount,
                  drawn.GeometryCount == 1 and bool(running(doc)))
        settle(doc)
        FoamGui.activeDocument().resetEdit()
        settle(doc)
        run.check("and the command that ran lands", bool(out) and out[0].succeeded and drawn.GeometryCount == 1)

    def spreadsheet():
        """Its view answers the keys itself and recomputes afterwards."""
        doc = model("Table")
        table = doc.addObject("Spreadsheet::Sheet", "Table")
        doc.recompute()
        FoamGui.getDocument(doc.Name).getObject("Table").doubleClicked()
        run.pump(timeout=1.0)
        views = [w for w in window.findChildren(QtWidgets.QGraphicsView) if w.isVisible()]
        print("    views:", [(v.metaObject().className(), v.objectName()) for v in views], flush=True)
        cells = next(v for v in views if "Zoomable" in v.metaObject().className())  # the table lies in this view
        sheet = FoamGui.activeDocument().ActiveView
        run.held_up(4)
        before = state(doc)
        out = start("Fillet", doc)
        FoamGui.getMainWindow().setActiveWindow(sheet)
        key(Qt.Key_Z, cells)()
        run.pump(timeout=0.3)
        text = said()
        settle(doc)
        run.check("Ctrl+Z in a spreadsheet takes the command back: %r" % text, state(doc) == before
                  and "cancelled" in text and not any(r.succeeded for r in out))
        FoamGui.getMainWindow().setActiveWindow(sheet)
        key(Qt.Key_Z, cells)()
        settle(doc)
        run.check("and the next one the step before: %s" % doc.UndoNames[:2], len(doc.UndoNames) == len(before[1]) - 1)
        out = start("Fillet", doc, radius=J.mm(400))
        FoamGui.getMainWindow().setActiveWindow(sheet)
        key(Qt.Key_Y, cells)()
        run.pump(timeout=0.3)
        text = said()
        settle(doc)
        run.check("Ctrl+Y in a spreadsheet waits for the command: %r" % text, "waits" in text
                  and doc.UndoNames == before[1] and not any(r.succeeded for r in out))

    def script():
        doc = model("Script")
        run.held_up(4)
        out = start("Fillet", doc)
        for name in ("undo", "redo"):
            try:
                getattr(doc, name)()
                text = ""
            except RuntimeError as exc:
                text = str(exc)
            run.check("doc.%s() of a script is refused with the reason: %r" % (name, text), "still running" in text)
        settle(doc)
        run.check("the command lands and nothing was taken back", bool(out) and out[0].succeeded
                  and doc.getObject("Last") is not None)
        doc.undo()
        run.check("then a script undoes it", doc.getObject("Fillet") is None and doc.getObject("Last") is not None)

    def agent():
        from uuid import uuid4
        from foamcad.facade import Actor, Command, Source
        doc = model("Agent")
        run.held_up(4)
        out = start("Fillet", doc)
        facade = session(doc)
        command = Command(command_id="DOC.HISTORY.UNDO", actor=Actor.AGENT, source=Source.FOAMAGENT,
                          expected_revision=facade.head, idempotency_key=uuid4().hex, params={})
        past = facade.execute(command)
        run.check("an agent's undo past the queue is refused: %s" % past.message[:90],
                  not past.succeeded and "still running" in past.message and doc.getObject("Last") is not None)
        receipt = facade.submit(Command(command_id="DOC.HISTORY.UNDO", actor=Actor.AGENT, source=Source.FOAMAGENT,
                                        expected_revision=facade.head, idempotency_key=uuid4().hex, params={}))
        settle(doc)
        run.check("an agent's undo in the queue waits, then takes the command: %s" % receipt.outcome,
                  str(receipt.outcome).lower() == "committed" and out[0].succeeded and doc.getObject("Fillet") is None
                  and doc.getObject("Last") is not None)

    for case in (twice, two_of_the_list, failed_since, empty_stack):
        run.case(case)
    run.case(redo, key(Qt.Key_Y), False)
    run.case(redo, redo_button, True)
    run.case(redo, from_list("Gui::Dialog::RedoDialog", 1), True)
    for case in (undo_waits, later_command, two_documents, text_field, sketch, spreadsheet, script, agent):
        run.case(case)
    return run.end()


if __name__ in ("__main__", "p38_undo_while_running_gui_check"):
    sys.exit(main())
