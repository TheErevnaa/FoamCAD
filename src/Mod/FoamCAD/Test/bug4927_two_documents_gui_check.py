# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4927: a tool open in one document while another document, or another view, is in front.

Pull is open in document A; B comes to the front by its tab, by a click in its own window and by an agent call.
Then the pointer record, an empty click, Switch to Oblique View, a capture of A and the Dependency Graph are used.
The tool ends when its document leaves the front, so a second view of A is the state in which a tool lives on
beside the view in front. Last, with another program's window in front, a value is typed into the open tool and a
document is opened by a call.

Run: python Distribution/gui_evidence.py --script Test/bug4927_two_documents_gui_check.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from another_program import another_program  # noqa: E402
from p28_sr2_gui_common import App, Gui, OUT, box, check, finish, gl_viewport, note, settle, view_of  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

WINDOW = Gui.getMainWindow()
AREA = WINDOW.findChild(QtWidgets.QMdiArea)
LEFT = QtCore.Qt.LeftButton


def tab_of(view):
    canvas = view.graphicsView()
    return next(w for w in AREA.subWindowList() if w.isAncestorOf(canvas))


def user_front(view):
    """Click the tab of *view*."""
    bar = next(b for b in AREA.findChildren(QtWidgets.QTabBar) if b.count() == len(AREA.subWindowList()))
    index = AREA.subWindowList().index(tab_of(view))
    QtTest.QTest.mouseClick(bar, LEFT, QtCore.Qt.NoModifier, bar.tabRect(index).center())


def click_empty(view):
    """A real left click at the left of *view*, where no model is."""
    canvas = gl_viewport(view)
    spot = QtCore.QPoint(canvas.width() // 8, canvas.height() // 2)
    ratio = canvas.devicePixelRatioF()
    under = view.getObjectsInfo((round(spot.x() * ratio), round((canvas.height() - spot.y()) * ratio - 1)))
    check(not under, "set-up: nothing under the click (%s)" % str(under)[:80])
    QtTest.QTest.mouseClick(canvas, LEFT, QtCore.Qt.NoModifier, spot)


def dock():
    from Gui import options_host
    return options_host._find()


def close_tool():
    form = dock()
    if form is not None:
        form._foamcad_close()


def height(doc):
    return round(doc.getObject("Box").Shape.BoundBox.ZLength, 3)


def document(name):
    doc = App.newDocument(name)
    box(doc, "Box", 0, 0, 0, 20, 20, 20)
    doc.recompute()
    view = view_of(doc)
    view.setAnimationEnabled(False)
    view.viewIsometric()
    view.fitAll()
    settle(400)
    return doc


def open_pull(doc, value=None):
    """Pull on the top face of *doc*'s box, with *value* typed into its distance field."""
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    settle(400)
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, "Box", "Face6")
    settle(150)
    Gui.runCommand("FoamCAD_Pull")
    settle(900)
    form = dock()
    if not check(form is not None and form._foamcad_tool_id == "Pull", "set-up: Pull is open in %s" % doc.Name):
        raise RuntimeError("no Pull form")
    if value is not None:
        type_value(form, value)
    return form


def type_value(form, value):
    field = form._foamcad_fields["distance"][0]
    field.setFocus()
    field.selectAll()
    focus = QtWidgets.QApplication.focusWidget()
    QtTest.QTest.keyClicks(field, value)
    settle(900)
    check(float(field.text().split()[0]) == float(value), "set-up: %s typed (%r; window active %s, focus on %s)" % (
        value, field.text(), WINDOW.isActiveWindow(), focus and (focus.objectName() or type(focus).__name__)))


def tallest(doc):
    return max(o.Shape.BoundBox.ZLength for o in doc.Objects if hasattr(o, "Shape"))


def closed(form):
    try:
        return dock() is not form
    except RuntimeError:
        return True


def camera(view):
    return tuple(round(c, 4) for c in view.getCameraOrientation().Q)


def other_document(first, second):
    """B in front of A's open tool."""
    from Gui import manipulator
    ways = (("by its tab", lambda: user_front(view_of(second))),
            ("by an agent call", lambda: Gui.setActiveDocument(second.Name)))
    for label, front in ways:
        form, before = open_pull(first, "7"), height(first)
        undo = first.UndoCount
        front()
        in_front = App.ActiveDocument is second
        click_empty(view_of(second))  # at once: the tool looks at its document every 200 ms
        early = not closed(form)
        settle(1500)
        check(in_front, "%s in front %s (tool still there at the click: %s)" % (second.Name, label, early))
        check(closed(form), "%s: the tool ends" % label)
        check(height(first) == before and first.UndoCount == undo and height(second) == 20,
              "%s: an empty click in the other document applies nothing (A %s -> %s, undo %d -> %d, B %s)"
              % (label, before, height(first), undo, first.UndoCount, height(second)))
        check(manipulator._POINTER["count"] == 0, "%s: the pointer record ended with the tool" % label)

        # the next tool, opened in B the moment B is in front
        open_pull(first)
        front()
        Gui.Selection.addSelection(second.Name, "Box", "Face6")
        Gui.runCommand("FoamCAD_Pull")
        settle(900)
        check(manipulator._POINTER["widget"] is None
              or manipulator._POINTER["widget"].window() is not None
              and tab_of(view_of(second)).isAncestorOf(manipulator._POINTER["widget"]),
              "%s: a tool opened at once in %s follows the pointer there" % (label, second.Name))
        close_tool()
        settle(400)


def picture(asked, **more):
    """view_capture of *asked* as the agent session makes it."""
    from Gui import agent_session
    time.sleep(0.25)  # a tool's look at its document (every 200 ms) is due the moment the call serves events
    result = agent_session._keeping_active_document(agent_session.capture_view, asked, dict(
        {"path": str(OUT / "picture.png"), "view": "top", "width": 320, "height": 240}, **more))
    settle(700)
    return bool(result)


SHOTS = ({"display": "current"}, {"display": "shaded"}, {"target": "window"})


def captures(first, second):
    """The agent asks for A's picture while B is in front."""
    for shot in SHOTS:
        Gui.setActiveDocument(second.Name)
        settle(400)
        kept = camera(view_of(second))
        done = picture(first, **shot)
        check(done and App.ActiveDocument is second and AREA.currentSubWindow() is tab_of(view_of(second))
              and camera(view_of(second)) == kept, "a capture of A %s leaves B in front as it was" % shot)


def tools_stay(first, second):
    """The agent asks for B's picture while a tool of A is open: the tool and what was typed in it stay."""
    from Gui import agent_session, view_tools
    for shot in SHOTS:
        form = open_pull(first, "7")
        picture(second, **shot)
        check(App.ActiveDocument is first and not closed(form), "Pull stays through a capture of B %s" % shot)
        close_tool()
        settle(300)

    form = open_pull(first, "7")
    time.sleep(0.25)
    agent_session._keeping_active_document(view_tools.apply, second, "view_style", {"style": "wireframe"})
    settle(700)
    check(App.ActiveDocument is first and not closed(form), "Pull stays through a view tool on B")
    close_tool()
    settle(300)

    from Gui import panel
    seen, probe = [], QtWidgets.QDockWidget(WINDOW)
    probe.setObjectName("FoamCADProbe4927")
    WINDOW.addDockWidget(QtCore.Qt.RightDockWidgetArea, probe)
    panel.follow_document("FoamCADProbe4927", lambda _dock: seen.append(App.ActiveDocument.Name))
    settle(400)
    del seen[:]
    picture(second, display="shaded")
    check(bool(seen) and set(seen) == {first.Name},
          "a panel follows no document an agent's capture brings up: %s" % seen)
    panel._FOLLOWERS.pop("FoamCADProbe4927")
    probe.close()
    probe.deleteLater()

    import Part
    sketch = first.addObject("Sketcher::SketchObject", "Sketch")
    sketch.addGeometry(Part.LineSegment(App.Vector(0, 0, 0), App.Vector(10, 0, 0)), False)
    sketch.addGeometry(Part.LineSegment(App.Vector(10, 0, 0), App.Vector(10, 10, 0)), False)
    first.recompute()

    def shown(name):
        return next((w for w in WINDOW.findChildren(QtWidgets.QWidget, name) if w.isVisible()), None)

    for command, name in (("FoamCAD_SketchFillet", "FoamCADSketchFillet"),
                          ("FoamCAD_SketchChamfer", "FoamCADSketchChamfer"),
                          ("FoamCAD_SketchText", "FoamCADSketchTextDialog")):
        for shot in SHOTS:
            Gui.setActiveDocument(first.Name)
            settle(300)
            if Gui.activeDocument().getInEdit() is None:
                Gui.activeDocument().setEdit("Sketch")
            settle(600)
            Gui.runCommand(command)
            settle(900)
            if not check(shown(name) is not None, "set-up: %s is open" % command):
                continue
            picture(second, **shot)
            check(App.ActiveDocument is first and shown(name) is not None,
                  "%s stays through a capture of B %s" % (command, shot))
            left = shown(name)
            if left is not None:
                getattr(left, "_foamcad_close", left.close)()
            settle(400)
    Gui.getDocument(first.Name).resetEdit()
    first.removeObject("Sketch")
    settle(400)

    for doc in (first, second):
        doc.saveAs(str(OUT / (doc.Name + ".foamcad")))
    Gui.setActiveDocument(first.Name)
    Gui.runCommand("FoamCAD_PackAndGo")
    settle(900)
    if check(shown("FoamCADPackAndGoDialog") is not None, "set-up: Pack and Go is open"):
        picture(second, display="shaded")
        check(shown("FoamCADPackAndGoDialog") is not None, "Pack and Go stays through a shaded capture of B")
        Gui.setActiveDocument(second.Name)
        settle(500)
        check(shown("FoamCADPackAndGoDialog") is None, "it closes when B comes to the front to stay")


def second_view(first):
    """A tool lives on when a second view of its own document comes to the front."""
    from Gui import manipulator
    own = view_of(first)
    Gui.setActiveDocument(first.Name)
    before = set(AREA.subWindowList())
    Gui.runCommand("Std_ViewCreate")
    settle(600)
    extra = Gui.getDocument(first.Name).activeView()
    check(len(set(AREA.subWindowList()) - before) == 1 and extra is not own, "set-up: a second view of A")
    extra.setAnimationEnabled(False)
    extra.viewIsometric()
    extra.fitAll()
    user_front(own)
    own.viewTop()
    settle(500)
    form = open_pull(first)
    handle = next((h for h in (getattr(form, "_foamcad_handle", None),) if h is not None), None)
    button = next(b for b in form.findChildren(QtWidgets.QPushButton) if b.text() == "Switch to Oblique View")
    note("handle %s, oblique button hidden %s" % (type(handle).__name__, button.isHidden()))
    user_front(extra)
    extra.viewFront()
    settle(700)
    check(not closed(form), "the tool stays with a second view of its document in front")
    own_was, extra_was = camera(own), camera(extra)
    button.click()
    settle(1500)
    check(camera(own) != own_was and camera(extra) == extra_was,
          "Switch to Oblique View turns the view its handle is in (own %s -> %s, front %s -> %s)"
          % (own_was, camera(own), extra_was, camera(extra)))
    check(tab_of(own).isAncestorOf(manipulator._POINTER["widget"]), "the pointer record is of the handle's view")

    user_front(own)
    close_tool()
    settle(400)
    from Gui import options_host
    for label, view in (("own", own), ("second", extra)):
        user_front(own)
        settle(400)
        was = first.UndoCount
        open_pull(first, "7")
        user_front(view)
        settle(500)
        del options_host.CANVAS_TRACE[:]
        click_empty(view)
        settle(2500)
        tall = tallest(first)
        check(first.UndoCount == was + 1 and abs(tall - 27) < 1e-6,
              "an empty click in the %s view applies the typed value once (undo %d -> %d, height %g)"
              % (label, was, first.UndoCount, tall))
        note("trace: %s" % options_host.CANVAS_TRACE)
        close_tool()
        settle(400)
    extra_tab = tab_of(extra)
    AREA.setActiveSubWindow(extra_tab)
    extra_tab.close()  # Std_CloseActiveWindow does nothing while another program is in front
    settle(500)
    check(extra_tab not in AREA.subWindowList(), "clean-up: the second view is closed")


def graph(first, second):
    from Gui import commands_display
    if not commands_display.graphviz_available():
        note("NOT CHECKED: Dependency Graph (no Graphviz on this machine)")
        return
    for doc in (first, second, first):
        Gui.setActiveDocument(doc.Name)
        AREA.setActiveSubWindow(tab_of(view_of(doc)))
        settle(300)
        Gui.runCommand("FoamCAD_DependencyGraph")
        settle(3000)
    tabs = commands_display._GRAPH_TABS
    check(len({id(tabs[d.Name]) for d in (first, second)}) == 2 and AREA.currentSubWindow() is tabs[first.Name],
          "each document has its own graph tab and gets it back")


def typed_behind(first):
    """A value typed while FoamCAD's window is not the active one is a typed value like any other."""
    from Gui import options_host
    form, was = open_pull(first), first.UndoCount
    with another_program(check, settle) as forward:
        forward()
        check(not closed(form) and QtWidgets.QApplication.focusWidget() is None,
              "set-up: Pull is open and no widget has the keyboard")
        type_value(form, "7")
        del options_host.CANVAS_TRACE[:]
        click_empty(view_of(first))
        settle(2500)
        check(first.UndoCount == was + 1 and abs(tallest(first) - 27) < 1e-6,
              "with another program in front an empty click applies the typed value once (undo %d -> %d, height %g)"
              % (was, first.UndoCount, tallest(first)))
        note("trace: %s" % options_host.CANVAS_TRACE)
    close_tool()
    settle(400)


def called_behind(first):
    """A document made by a call while another program's window has the foreground."""
    from Gui import agent_session, commands_display, view_tools
    made, unnamed = [], 0
    try:
        with another_program(check, settle) as forward:
            for number in range(4):
                forward()
                made.append(App.newDocument("Called%d" % number))
                box(made[-1], "Box", 0, 0, 0, 20, 20, 20)
                made[-1].recompute()
                settle(500)
                active, current = AREA.activeSubWindow(), AREA.currentSubWindow()
                state = "active %s, current %s, main window active %s" % (
                    active and active.windowTitle(), current and current.windowTitle(), WINDOW.isActiveWindow())
                front = tab_of(view_of(made[-1]))
                unnamed += active is None
                check(current is front, "the called document is the one in front (%s)" % state)
                Gui.Selection.addSelection(first.Name, "Box", "Face6")
                agent_session._keeping_active_document(view_tools.apply, first, "view_set", {"fit": "selection"})
                settle(200)
                check(AREA.currentSubWindow() is front, "a view tool on A puts it back")
                for display in ("current", "shaded"):
                    agent_session._keeping_active_document(agent_session.capture_view, first, {
                        "path": str(OUT / "called.png"), "display": display, "width": 320, "height": 240})
                    settle(200)
                    check(AREA.currentSubWindow() is front, "a %s capture of A puts it back" % display)
                if commands_display.graphviz_available():
                    count = len(AREA.subWindowList())
                    for _ in range(2):
                        Gui.runCommand("FoamCAD_DependencyGraph")
                        settle(2000)
                    check(len(AREA.subWindowList()) == count + 1, "two Dependency Graph calls open one tab (%d -> %d)"
                          % (count, len(AREA.subWindowList())))
        note("no active sub-window named for %d of %d documents made by a call" % (unnamed, len(made)))
    finally:
        for doc in made:
            App.closeDocument(doc.Name)


def main():
    WINDOW.showMaximized()
    ribbon = WINDOW.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    tab = ribbon.currentIndex()
    first, second = document("TwoA"), document("TwoB")
    for part in (lambda: other_document(first, second), lambda: captures(first, second),
                 lambda: tools_stay(first, second), lambda: second_view(first),
                 lambda: graph(first, second), lambda: typed_behind(first), lambda: called_behind(first)):
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - the record names it, the next part still runs
            import traceback
            traceback.print_exc()
            check(False, "a part ran to its end (%s)" % exc)
    from Gui import native_tasks
    check(not native_tasks.in_command(), "no view call is left counted as running")
    for name in (first.Name, second.Name):
        App.closeDocument(name)
    settle(300)
    ribbon.setCurrentIndex(tab)  # the sketch part left the Sketch tab in front, for a check run after this one


main()
finish("bug4927_two_documents_gui_check")
