# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: a shell that the kernel never finishes (BUG-5121): an imported cone, its base opened, a 10 mm wall.

The window stays alive. Esc after Done ends the job; the panel's Cancel leaves it to finish and says so; the button in
the job bar ends it. Left alone it is stopped at the limit with a message, from the panel and from the property editor.
The limit is waited for twice, two minutes each.
Run: Distribution/gui_evidence.py --script Test/bug5121_shell_limit_gui_check.py --json <out>
"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_live  # noqa: E402
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # that module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402
import FoamGui  # noqa: E402
import Part  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

LIMIT = "found no answer for a wall or an offset within 120 s"
GOES_ON = "Shell: Done was pressed, so it is still being applied"
STEP = Path(tempfile.gettempdir()) / "bug5121_cone.step"


def scenario(live, lane):
    run = R.Run(live, lane)
    beats, timer = [], []

    def imported(doc):
        doc.addObject("Part::Feature", "Cone").Shape = Part.read(str(STEP)).Solids[0]

    def with_shell(doc):
        imported(doc)
        shell = doc.addObject("Part::Thickness", "Shell")
        shell.Faces, shell.Value = (doc.Cone, [base]), -3
        doc.recompute()

    def export():
        Part.makeCone(10, 0, 20).exportStep(str(STEP))  # the kernel's own cone does not run without end
        cone = Part.read(str(STEP)).Solids[0]
        return next("Face%d" % i for i, f in enumerate(cone.Faces, 1) if isinstance(f.Surface, Part.Plane))

    def notices():
        def read():
            from Gui import notices as module
            return [entry.text for entry in module.NOTICES.entries()]
        return L.on_gui(read)

    def jobs():
        def read():
            from Gui import job_host
            return len(job_host.host().jobs())
        return L.on_gui(read)

    def until(test, seconds):
        """Seconds until *test*, None when it did not come; meanwhile the longest time the window did not turn."""
        start = time.monotonic()
        while time.monotonic() - start < seconds:
            if test():
                return time.monotonic() - start
            time.sleep(0.5)
        return None

    def longest(since):
        turns = [t for t in beats if t >= since]
        return max((b - a for a, b in zip(turns, turns[1:])), default=99.0)

    def objects():
        return L.on_gui(lambda: [(o.Name, o.isValid(), round(o.Shape.Volume, 3)) for o in App.getDocument(run.doc).Objects
                                 if hasattr(o, "Shape") and o.Name in ("Cone", "Shell")])

    def apply_shell(label):
        run.open(label, imported, [("Cone", base)], "FoamCAD_Shell")
        before = objects()
        live.set_field("thickness", "10 mm")
        live.commit("Done")
        lane.check(until(lambda: jobs() == 1, 10) is not None, "%s: Done hands the shell to a background job" % label)
        time.sleep(3)
        lane.check(jobs() == 1, "  it is still running 3 s later")
        return before

    def type_value(text):
        """In the property editor: select the shell, click its Value, type, Return."""
        window = FoamGui.getMainWindow()

        def tree():
            return next(w for w in window.findChildren(QtWidgets.QTreeView) if w.objectName() == "propertyEditorData")

        def show():
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADProperties")
            if dock is None or not dock.isVisible():
                from Gui.ribbon import _run
                _run("ui:properties")

        def pick():
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(run.doc, "Shell")

        def data_tab():
            above = tree().parentWidget()
            while above is not None:
                if isinstance(above, QtWidgets.QTabWidget):
                    above.setCurrentIndex(next((i for i in range(above.count()) if above.widget(i) is tree()
                                                or above.widget(i).isAncestorOf(tree())), above.currentIndex()))
                above = above.parentWidget()

        def cell():
            tree().expandAll()
            model, stack = _qt_live.view_model(tree()), [QtCore.QModelIndex()]
            while stack:
                parent = stack.pop()
                for row in range(model.rowCount(parent)):
                    index = model.index(row, 0, parent)
                    if str(model.data(index, QtCore.Qt.DisplayRole)) == "Value":
                        return model.index(row, 1, parent)
                    stack.append(index)
            raise RuntimeError("Properties shows no Value")

        def field():
            return next((s for s in tree().findChildren(QtWidgets.QAbstractSpinBox) if s.isVisible()), None)

        def click():
            if field() is None:
                QtTest.QTest.mouseClick(tree().viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                        tree().visualRect(cell()).center())

        def enter():
            box = field()
            box.setFocus()
            box.selectAll()
            QtTest.QTest.keyClicks(box, text)
            start = time.monotonic()
            QtTest.QTest.keyClick(box, QtCore.Qt.Key_Return)
            return time.monotonic() - start

        for step in (show, pick, data_tab, lambda: tree().scrollTo(cell()), click, click):
            L.on_gui(step)
            time.sleep(1.0)
        return L.on_gui(enter)

    def start_beats():
        timer.append(QtCore.QTimer(QtWidgets.QApplication.instance()))
        timer[0].timeout.connect(lambda: beats.append(time.monotonic()))
        timer[0].start(100)

    base = L.on_gui(export)
    L.on_gui(start_beats)
    try:
        began = time.monotonic()
        before = apply_shell("Esc")
        live.keys("Escape")
        lane.check(until(lambda: jobs() == 0, 10) is not None, "  Esc ends the job", jobs())
        lane.check(objects() == before, "  and nothing changed", objects())

        before = apply_shell("Cancel")
        live.commit("Cancel")
        time.sleep(1)
        lane.check(jobs() == 1 and not live.active().get("options_tool"), "  Cancel closes the panel, the job goes on")
        lane.check(GOES_ON in notices()[0], "  and it says so", notices()[:2])
        live.shot("goes_on")
        live.ptr(action="click", widget="FoamCADJobBarCancel", wait_ms=500)
        lane.check(until(lambda: jobs() == 0, 10) is not None, "  the button in the job bar ends it", jobs())
        lane.check(objects() == before, "  and nothing changed", objects())

        before = apply_shell("Limit")
        took = until(lambda: jobs() == 0, 150)
        lane.check(took is not None, "  left alone it is stopped at the limit", took)
        time.sleep(1)
        lane.check(LIMIT in run.panel_text(), "  the panel says why", run.panel_text())
        lane.check(objects() == before, "  and nothing changed", objects())
        lane.check(longest(began) < 3, "  the window turned all the time, longest pause %.2f s" % longest(began))
        live.shot("limit")
        if jobs():
            live.ptr(action="click", widget="FoamCADJobBarCancel", wait_ms=500)
        live.esc_to_idle()

        run.fresh("Property", with_shell)
        lane.check(objects()[-1][1], "Property editor: a 3 mm shell", objects())
        began = time.monotonic()
        back = type_value("-10 mm")
        value = L.on_gui(lambda: App.getDocument(run.doc).Shell.Value.Value)
        lane.check(value == -10 and back < 2, "  -10 mm typed; Return came back after %.2f s" % back, value)
        lane.check(until(lambda: jobs() == 1, 10) is not None, "  the recompute is a background job", jobs())
        took = until(lambda: jobs() == 0, 150)
        lane.check(took is not None, "  it is stopped at the limit", took)
        time.sleep(1)
        lane.check(any(LIMIT in text for text in notices()[:3]), "  and the window says why", notices()[:3])
        lane.check(longest(began) < 3, "  the window turned all the time, longest pause %.2f s" % longest(began))
        live.shot("property")
        if jobs():
            live.ptr(action="click", widget="FoamCADJobBarCancel", wait_ms=500)
    finally:
        L.on_gui(timer[0].stop)
        live.esc_to_idle()
        run.close_doc()
        STEP.unlink(missing_ok=True)


L.run(scenario, "bug5121_shell_limit_gui_check", timeout=560)
