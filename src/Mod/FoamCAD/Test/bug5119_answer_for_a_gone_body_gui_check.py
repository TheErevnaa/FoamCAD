# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-5119: a worker's answer lands after the body it is for has gone.

The section view caps its bodies in a worker. A body deleted before the answer came raised "ReferenceError: Cannot
access attribute 'Name' of deleted object": the other bodies stayed uncapped and the panel said "capping…" for good.
Each case waits until the job is out, takes the body away in the same event-loop turn, and lets the answer land. The
textures' workers (their geometry, their picture, the Appearance form's gallery picture) get the same treatment.
Run: Distribution/gui_evidence.py --script Test/bug5119_answer_for_a_gone_body_gui_check.py --json <out>
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from Gui import commands_display, section_cap_jobs
    from Gui.i18n import tr
    from Gui.scene_fx import offthread, texture_view
    from foamcad.scene import model
    from foamcad.scene import textures

    app = QtWidgets.QApplication.instance()
    failed = 0
    raised = []  # what a Qt slot raised: it reaches the user as a crash report, never the caller
    previous = sys.excepthook

    def hook(kind, value, trace):
        raised.append("%s: %s" % (kind.__name__, value))
        previous(kind, value, trace)

    sys.excepthook = hook

    def check(label, condition, detail=""):
        nonlocal failed
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""),
              flush=True)

    def wait(condition, seconds=20.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.005)
        return False

    def settle(seconds=0.4):
        wait(lambda: False, seconds)

    def close_all():
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        settle()

    def new_doc():
        close_all()
        doc = FoamApp.newDocument("Gone")
        doc.UndoMode = 1
        return doc

    def boxes(doc, *names):
        for name in names:
            doc.openTransaction("Create " + name)
            box = doc.addObject("Part::Box", name)
            box.Length = box.Width = box.Height = 20
            box.Placement.Base = FoamApp.Vector(0, 40 * (len(doc.Objects) - 1), 0)
            doc.recompute()
            doc.commitTransaction()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle()

    # ---- the section view's caps
    def dock_now():
        return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADSectionEdit")

    def job_out(*names, undo=1):
        """A section through the boxes *names*, stopped while its cap job is out: (document, panel)."""
        doc = new_doc()
        doc.UndoMode = undo
        boxes(doc, *names)
        FoamGui.runCommand("FoamCAD_SectionPanel", 0)
        dock = dock_now()
        dock._foamcad_enabled.setChecked(True)
        dock._foamcad_cap.setChecked(True)
        dock._foamcad_axis.setCurrentIndex(dock._foamcad_axis.findText("Z"))
        dock._foamcad_offset.setValue(5.0)
        settle(1.0)
        dock._foamcad_offset.setValue(7.0)
        if not wait(lambda: getattr(dock, "_foamcad_cap_job", False)):
            raise RuntimeError("fixture: no cap job, status %r" % dock._foamcad_status.text())
        return doc, dock

    def caps_after(label, dock, capped):
        """The answer has landed: no exception, *capped* bodies capped, and the panel says so."""
        landed = wait(lambda: section_cap_jobs._JOBS[0] is None or section_cap_jobs._JOBS[0].current is None)
        settle(0.6)  # an edit caps the bodies left once more, 0.4 s after it
        wait(lambda: tr("capping…") not in dock._foamcad_status.text(), 30)
        settle(0.05)
        check(label + ": nothing raised", landed and not raised, "; ".join(raised))
        status = dock._foamcad_status.text()
        check(label + ": the panel no longer says it is capping", tr("capping…") not in status, status)
        if capped:
            check(label + ": the bodies still there are capped", len(dock._foamcad_cap_nodes) == capped
                  and tr("Capped %d of %d bodies") % (capped, capped) in status,
                  "%d, %s" % (len(dock._foamcad_cap_nodes), status))
        else:
            check(label + ": no cap is drawn", not dock._foamcad_cap_nodes, len(dock._foamcad_cap_nodes))
        lane = section_cap_jobs._JOBS[0]
        check(label + ": the job's timer has ended", lane is None or not lane.timer.isActive())
        raised.clear()
        dock._foamcad_enabled.setChecked(False)
        settle(0.1)

    def section_plain():
        _doc, dock = job_out("A", "B")
        caps_after("nothing taken away", dock, 2)

    def section_deleted():
        doc, dock = job_out("A", "B", "C")
        doc.removeObject("A")
        caps_after("a body deleted", dock, 2)

    def section_deleted_for_good():
        """With no undo step to hold it, the deleted body's wrapper raises on every read."""
        doc, dock = job_out("A", "B", "C", undo=0)
        doc.removeObject("A")
        caps_after("a body deleted, undo off", dock, 2)

    def section_undone():
        doc, dock = job_out("A", "B")
        doc.undo()
        check("fixture: Undo took the last box away", doc.getObject("B") is None and doc.getObject("A") is not None)
        caps_after("a body's creation undone", dock, 1)

    def section_all_gone():
        doc, dock = job_out("A", "B")
        doc.removeObject("A")
        doc.removeObject("B")
        caps_after("every body deleted", dock, 0)

    def section_closed():
        doc, dock = job_out("A", "B")
        FoamApp.closeDocument(doc.Name)
        caps_after("the document closed", dock, 0)

    def section_no_worker():
        """Without a worker the caps are made here, one body per event-loop turn."""
        real, calls = section_cap_jobs.submit, []

        def refuse(*_args):
            calls.append(FoamApp.ActiveDocument.Name)
            raise RuntimeError("no worker (this check)")

        doc = new_doc()
        doc.UndoMode = 0
        boxes(doc, "A", "B", "C")
        section_cap_jobs.submit = refuse
        try:
            FoamGui.runCommand("FoamCAD_SectionPanel", 0)
            dock = dock_now()
            dock._foamcad_enabled.setChecked(True)
            dock._foamcad_axis.setCurrentIndex(dock._foamcad_axis.findText("Z"))
            dock._foamcad_offset.setValue(5.0)
            settle(1.0)
            calls.clear()
            dock._foamcad_offset.setValue(7.0)
            if not wait(lambda: calls):
                raise RuntimeError("fixture: no cap was asked for")
            made = len(dock._foamcad_cap_nodes)
            doc.removeObject("B")
            settle(1.0)
            check("without a worker, a body deleted between two turns: nothing raised", not raised, "; ".join(raised))
            check("without a worker: the bodies still there are capped", len(dock._foamcad_cap_nodes) == 2,
                  "%d before, %d after" % (made, len(dock._foamcad_cap_nodes)))
        finally:
            section_cap_jobs.submit = real
        raised.clear()
        dock._foamcad_enabled.setChecked(False)

    # ---- textures
    def drained(label):
        check(label + ": the workers have answered", wait(lambda: not offthread.busy()))
        settle()
        check(label + ": nothing raised", not raised, "; ".join(raised))
        raised.clear()

    def textured(undo=1):
        """Two boxes whose texture is on its way: the workers have been asked in this very turn."""
        doc = new_doc()
        doc.UndoMode = undo
        boxes(doc, "A", "B")
        path = textures.write_gallery(model.TEXTURE_GALLERY[0])
        for box in list(doc.Objects):
            texture_view.preview(box, path, 50.0, 0.0)
        texture_view.sync_document(doc)
        if not offthread.busy():
            raise RuntimeError("fixture: no texture worker is out")
        return doc

    def texture_deleted():
        doc = textured()
        doc.removeObject("A")
        drained("texture, a body deleted")
        shown = texture_view.state(doc.getObject("B"))
        check("texture: the other body shows its picture", shown["shown"], shown)

    def texture_closed():
        FoamApp.closeDocument(textured().Name)
        drained("texture, the document closed")

    def texture_failed():
        real = textures.box_projection

        def refuse(*_args, **_kwargs):
            raise ValueError("this check")

        textures.box_projection = refuse
        try:
            textured(undo=0).removeObject("A")
            drained("texture that cannot be laid, a body deleted")
        finally:
            textures.box_projection = real

    def form_deleted():
        doc = new_doc()
        doc.UndoMode = 0
        boxes(doc, "A", "B")
        show = commands_display.texture_preview(list(doc.Objects))
        show("gallery", model.TEXTURE_GALLERY[1], 50.0, 0.0)
        doc.removeObject("A")
        drained("the Appearance form's picture, a body deleted")
        wait(lambda: texture_view.state(doc.getObject("B"))["shown"], 5.0)
        shown = texture_view.state(doc.getObject("B"))
        check("the Appearance form's picture: the other body shows it", shown["shown"], shown)
        texture_view.end_preview(doc.Objects)

    try:
        for case in (section_plain, section_deleted, section_deleted_for_good, section_undone, section_all_gone,
                     section_closed, section_no_worker, texture_deleted, texture_closed, texture_failed, form_deleted):
            try:
                case()
            except Exception as exc:  # noqa: BLE001 - the next case still runs
                traceback.print_exc()
                check(case.__name__ + " ran", False, exc)
            raised.clear()
        close_all()
    finally:
        sys.excepthook = previous
    print("BUG-5119 ANSWER FOR A GONE BODY: %s" % ("FAIL (%d)" % failed if failed else "PASS"), flush=True)


main()
