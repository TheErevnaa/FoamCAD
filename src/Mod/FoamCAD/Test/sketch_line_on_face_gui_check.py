# SPDX-License-Identifier: LGPL-2.1-or-later
"""A click on a sketch line that lies on a surface takes the line, whichever was made first (run with
Distribution/gui_evidence.py --script; the session record is the result).

BUG-4686: the picker kept to the front hit's object, so a line drawn on an earlier surface could not be picked: the
click took the surface, and Carbon Copy copied nothing. Clicks beside the line still take the surface, and the edge
of another solid keeps its order. BUG-4687: the same sketch work from a traced console line must not crash.
"""

import FoamApp as App
import p24_live as L

NAME = "sketch_line_on_face_gui_check"


def _lines(sketch, points):
    import Part
    V = App.Vector
    for a, b in zip(points, points[1:]):
        sketch.addGeometry(Part.LineSegment(V(*a, 0), V(*b, 0)))


def _fixture(doc):
    import Part
    early = doc.addObject("Sketcher::SketchObject", "Early")
    _lines(early, [(-14, 4), (2, 4), (8, 9)])
    face = doc.addObject("Part::Feature", "Sheet")
    face.Shape = Part.makePlane(30, 20, App.Vector(-20, -10, 0))
    late = doc.addObject("Sketcher::SketchObject", "Late")
    _lines(late, [(-14, -4), (2, -4), (8, 1)])
    doc.addObject("Sketcher::SketchObject", "Copy")
    under = doc.addObject("Sketcher::SketchObject", "Under")
    _lines(under, [(-14, -7), (5, -7)])
    under.Placement.Base.z = -5
    doc.recompute()
    return True


def _view(edit=None):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        g = FoamGui.getDocument(doc.Name)
        if g.getInEdit() is not None:
            g.resetEdit()
        if edit:
            g.setEdit(edit)
        v = g.ActiveView
        v.setAnimationEnabled(False)
        v.viewTop()
        v.setCameraType("Orthographic")
        v.getCameraNode().height.setValue(60)
        v.getCameraNode().position.setValue(0, 0, 100)
        return True
    return f


def _selected(doc):
    import FoamGui
    return [(x.ObjectName, tuple(x.SubElementNames)) for x in FoamGui.Selection.getSelectionEx()]


def _console(doc):
    """Leave a sketch from the Python console, with slow Python filters on the panel's events: the traced run pumps."""
    import FoamGui
    from PySide6 import QtCore, QtWidgets
    runs = []

    class Busy(QtCore.QObject):
        def eventFilter(self, _obj, _event):
            if _event.type() == QtCore.QEvent.Type.ChildRemoved and len(runs) < 12:
                runs.append(1)
                end = QtCore.QElapsedTimer()
                end.start()
                while end.elapsed() < 250:
                    pass
            return False

    panel = FoamGui.getMainWindow().findChild(QtWidgets.QWidget, "Tasks")
    busy = Busy()
    for w in panel.findChildren(QtWidgets.QWidget):
        w.installEventFilter(busy)
    FoamGui._p4687 = busy
    FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "Python console").show()
    return len(panel.findChildren(QtWidgets.QWidget))


def scenario(live, lane):
    live.gui(_fixture)
    live.esc_to_idle()
    live.gui(_view())

    def click(x, y):
        live.ptr(action="move", point=[x - 1, y - 1, 0], wait_ms=150)
        live.ptr(action="click", point=[x, y, 0], wait_ms=600)
        return live.gui(_selected)

    for label, at, want in (("a line made before the surface", (-6, 4), [("Early", ("Edge1",))]),
                            ("a line made after the surface", (-6, -4), [("Late", ("Edge1",))]),
                            ("the surface beside the line", (-6, 0), [("Sheet", ("Face1",))]),
                            ("the surface over a line below it", (-6, -7), [("Sheet", ("Face1",))])):
        got = click(*at)
        lane.check(got == want, "a click takes %s" % label, got)
    live.shot("picked")

    live.gui(_view("Copy"))
    out, err = live.open_tool("Sketcher_CarbonCopy", wait_ms=1200)
    lane.note("ribbon Carbon Copy -> %s %s" % (str(out)[:120], err))
    click(-6, -4)
    count = live.gui(lambda doc: doc.getObject("Copy").GeometryCount)
    lane.check(count == 2, "Carbon Copy copies the 2 lines drawn on the surface", count)
    live.shot("copied")
    live.esc_to_idle()

    live.gui(_view("Late"))
    lane.note("%s widgets in the sketch panel" % live.gui(_console))
    live.ptr(action="click", widget="Python console", wait_ms=500)
    live.typ("import FoamGui; FoamGui.ActiveDocument.resetEdit()", wait_ms=500)
    live.shot("console")
    live.keys("Enter", wait_ms=8000)
    left = live.gui(lambda doc: __import__("FoamGui").getDocument(doc.Name).getInEdit() is None)
    lane.check(left is True, "a console line closes the sketch while filters run, and the window lives", left)


L.run(scenario, NAME, timeout=300)
