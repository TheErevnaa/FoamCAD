# SPDX-License-Identifier: LGPL-2.1-or-later
"""What the PLAN-038 window checks of background commands share: documents, commands held up in their worker, counting.

Not a check itself. `Run` ends its own process after `limit` seconds; `answer` picks the button of a question.
"""
import os
import threading
import time
import traceback

os.environ["FOAMCAD_EXECUTION"] = "scheduled"

import FoamApp  # noqa: E402
import FoamGui  # noqa: E402
from PySide6 import QtCore, QtWidgets  # noqa: E402


LATER = object()    # an answer: leave the question open, look again


class Run:
    def __init__(self, title, limit=560):
        self.title, self.passed, self.failed = title, 0, 0
        self.asked = []           # the text and buttons of every dialog that opened, oldest first
        self.answer = lambda box: None
        self._last = threading.Timer(limit, lambda: os._exit(97))
        self._last.daemon = True
        self._last.start()
        self._timer = QtCore.QTimer()
        self._timer.timeout.connect(self._look)
        self._timer.start(300)

    def _look(self):
        box = QtWidgets.QApplication.activeModalWidget()
        if box is None:
            return
        wanted = self.answer(box)
        if wanted is LATER:
            return
        buttons = [b.text().replace("&", "") for b in box.findChildren(QtWidgets.QPushButton)]
        self.asked.append((box.text() if isinstance(box, QtWidgets.QMessageBox) else box.windowTitle(), buttons))
        button = next((b for b in box.findChildren(QtWidgets.QPushButton)
                       if b.text().replace("&", "") == wanted), None)
        button.click() if button is not None else box.reject()

    def check(self, label, condition):
        self.passed += int(bool(condition))
        self.failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
        return bool(condition)

    def pump(self, done=lambda: False, timeout=1.0):
        end = time.time() + timeout
        while time.time() < end and not done():
            QtWidgets.QApplication.processEvents()
            time.sleep(0.005)
        return bool(done())

    def case(self, function, *args):
        """Run one case; whatever it leaves is taken away and commands run at once again."""
        try:
            function(*args)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self.check("%s%s completes without exception" % (function.__name__, args), False)
        self.answer = lambda box: None
        self.held_up(0)
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        self.pump(timeout=1.0)

    def end(self):
        self._timer.stop()
        self._last.cancel()
        print("%s: %d pass, %d fail" % (self.title, self.passed, self.failed), flush=True)
        return 1 if self.failed else 0

    def document(self, label):
        doc = FoamApp.newDocument(label)
        doc.UndoMode = 1
        self.activate(doc)
        return doc

    def activate(self, doc):
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        self.pump(timeout=0.5)

    def held_up(self, seconds):
        """Every command that starts from now on stays `seconds` in its worker (0: runs at once)."""
        from Gui import job_host
        host = job_host.host()
        host.shutdown()
        if not seconds:
            os.environ.pop("FOAMCAD_TASK_DELAY_S", None)
            return
        os.environ["FOAMCAD_TASK_DELAY_S"] = str(seconds)
        host.start_pool()
        self.pump(lambda: any(host.pool.ready(n) for n in host.pool.usable()), 60)
        self.pump(timeout=3)

    def command(self, command_id, wait=True, **params):
        """Submit a command for the active document; the list that gets its result."""
        from Gui.commands import invoke
        out = []
        invoke(command_id, then=out.append, **params)
        if wait:
            self.pump(lambda: bool(out), 120)
            if not (out and out[0].succeeded):
                raise RuntimeError("%s: %s" % (command_id, out[0].message if out else "no result"))
        return out

    def box(self, name, size=(20, 10, 5), wait=True):
        length, width, height = (mm(v) for v in size)
        return self.command("CAD.PRIMITIVE.CREATE", wait, kind="box", name=name, length=length, width=width,
                            height=height)


def mm(value):
    from foamcad.facade.envelope import Quantity
    return Quantity(float(value), "mm")


def button(which):
    """The shown button `which` (a QDialogButtonBox.StandardButton) of the open task dialog, or None."""
    for buttons in FoamGui.getMainWindow().findChildren(QtWidgets.QDialogButtonBox):
        if buttons.isVisible() and buttons.button(which) is not None:
            return buttons.button(which)
    return None


# Dialogs that hold a transaction: each is made on a document (`box(name)` makes a box there), opens, changes a value.

class Transform:
    """The Transform dialog on a box; what a drag of its handles writes."""
    def __init__(self, doc, box, pump):
        self.doc = doc
        box("Old")
        self.before, self.after = 0.0, 50.0

    def open(self):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(self.doc.getObject("Old"))
        FoamGui.runCommand("Std_TransformManip")

    def change(self):
        old = self.doc.getObject("Old")
        place = old.Placement
        place.Base.x = 50
        old.Placement = place

    def value(self):
        return self.doc.getObject("Old").Placement.Base.x


class Pad:
    """PartDesign's Pad panel, its Length typed anew."""
    def __init__(self, doc, box, pump):
        import Part
        self.doc = doc
        body = doc.addObject("PartDesign::Body", "Body")
        sketch = body.newObject("Sketcher::SketchObject", "Sk")
        sketch.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 5), False)
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile, pad.Length = sketch, 10
        doc.recompute()
        self.before, self.after = 10.0, 25.0

    def open(self):
        self.doc.getObject("Pad").ViewObject.doubleClicked()

    def change(self):
        for field in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox, "lengthEdit"):
            if field.isVisible():
                field.setProperty("rawValue", 25.0)

    def value(self):
        return self.doc.getObject("Pad").Length.Value


class Joint:
    """Assembly's own joint panel: it makes the joint as it opens and takes it away on Cancel."""
    def __init__(self, doc, box, pump):
        self.doc, self.pump = doc, pump
        assembly = doc.addObject("Assembly::AssemblyObject", "Asm")
        assembly.newObject("Assembly::JointGroup", "Joints")
        for name in ("PartA", "PartB"):
            assembly.newObject("Part::Box", name)
        doc.recompute()
        self.before, self.after = 0, 1

    def open(self):
        FoamGui.getDocument(self.doc.Name).setEdit("Asm")
        self.pump(timeout=0.5)
        import CommandCreateJoint
        CommandCreateJoint.activateJoint(0)

    def change(self):
        pass

    def value(self):
        return sum(hasattr(o, "JointType") for o in self.doc.Objects)
