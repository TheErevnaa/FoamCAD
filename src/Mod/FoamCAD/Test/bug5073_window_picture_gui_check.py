# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-5073: a picture of the whole window shows every 3D view that is on the screen as it is drawn.

Only the view in front was drawn into the picture; the other tiled views came out as garbage. Taken over MCP
(view_capture target=window and ui_state screenshot) with one view, tiled views of two documents, overlapping views, a
view behind another tab, a page in front, a view in a window of its own, and the main window minimised: no picture of it
can be taken then and the reply says so, while the 3D view alone still can. Each view in the picture is compared with a render of that view alone.
Run: Distribution/gui_evidence.py --script Test/bug5073_window_picture_gui_check.py --json <out>
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_live  # noqa: E402
import p24_live as L  # noqa: E402
import FoamApp as App  # noqa: E402


def all_views():
    """[(document, number, view, viewport)] of every 3D view."""
    import FoamGui
    found = []
    for name in sorted(App.listDocuments()):
        gui = FoamGui.getDocument(name)
        for number, view in enumerate(gui.mdiViewsOfType("Gui::View3DInventor") if gui is not None else ()):
            found.append((name, number, view, view.graphicsView().viewport()))
    return found


def area():
    import FoamGui
    from PySide6 import QtWidgets
    return FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)


def sub_of(widget):
    from PySide6 import QtWidgets
    while widget is not None and not isinstance(widget, QtWidgets.QMdiSubWindow):
        widget = widget.parentWidget()
    return widget


def scenario(live, lane):
    from PySide6 import QtCore, QtGui, QtWidgets

    first = live.made["document"]
    made, err = live.c.tool("document_create", name="Second", pid=os.getpid())
    lane.check(not err, "fixture: a second document", made if err else "")
    second = made["document"]
    out = live.folder

    def build():
        import FoamGui
        for name, kind, colour in ((first, "Part::Box", (0.1, 0.2, 0.9)), (second, "Part::Cylinder", (0.9, 0.1, 0.1))):
            doc = App.getDocument(name)
            doc.addObject(kind, "Body").ViewObject.ShapeColor = colour
            doc.recompute()
            view = FoamGui.getDocument(name).activeView()
            view.setAnimationEnabled(False)
            view.viewIsometric()
            view.fitAll()
        FoamGui.setActiveDocument(first)
        FoamGui.activateView("Gui::View3DInventor", False)
    L.on_gui(build)
    time.sleep(1.5)

    def seen(viewport, window):
        """The part of *viewport* the user sees, in *window*'s coordinates, without the widgets over the view."""
        region = QtGui.QRegion(viewport.rect().translated(viewport.mapTo(window, QtCore.QPoint(0, 0))))
        sub = sub_of(viewport)
        if sub is not None:
            host = sub.parentWidget()
            region &= QtGui.QRegion(host.rect().translated(host.mapTo(window, QtCore.QPoint(0, 0))))
            order = area().subWindowList(QtWidgets.QMdiArea.WindowOrder.StackingOrder)
            for above in order[order.index(sub) + 1:]:
                if above.isVisible():
                    region -= QtGui.QRegion(above.rect().translated(above.mapTo(window, QtCore.QPoint(0, 0))))
        for child in viewport.children():
            if isinstance(child, QtWidgets.QWidget) and child.isVisible():
                region -= QtGui.QRegion(child.rect().translated(child.mapTo(window, QtCore.QPoint(0, 0))))
        return region

    def renders(tag):
        """Every view rendered alone, and where it is seen."""
        import FoamGui
        from Gui import commands_views
        window, found = FoamGui.getMainWindow(), []
        tops = [w for w in _qt_live.top_level_widgets() if w.isVisible() and w is not window]
        for name, number, view, viewport in all_views():
            origin = window.mapFromGlobal(viewport.mapToGlobal(QtCore.QPoint(0, 0)))
            if viewport.window() is not window:  # a window of its own, over the main one
                region = QtGui.QRegion(QtCore.QRect(origin, viewport.size())) & QtGui.QRegion(window.rect())
            else:
                region = seen(viewport, window)
                for top in tops:
                    region -= QtGui.QRegion(QtCore.QRect(window.mapFromGlobal(top.frameGeometry().topLeft()),
                                                         top.frameGeometry().size()))
            for child in viewport.children():
                if isinstance(child, QtWidgets.QWidget) and child.isVisible():
                    at = window.mapFromGlobal(child.mapToGlobal(QtCore.QPoint(0, 0)))
                    region -= QtGui.QRegion(QtCore.QRect(at, child.size()))
            own = out / ("%s-%s-%d.png" % (tag, name, number))
            commands_views.scene_capture().grab(view, str(own), viewport.width(), viewport.height(), "Current")
            found.append((name, number, own, (origin.x(), origin.y()), (viewport.width(), viewport.height()), region))
        return found, window.width()

    def compare(path, tag):
        """{view: (mean RGB difference to its own render, share of the view seen)} of the picture at *path*. The
        pixels are read here, not on the GUI thread: that took long enough for the hang watch to report it."""
        found, width = L.on_gui(lambda: renders(tag))
        picture, result = QtGui.QImage(str(path)), {}
        ratio = picture.width() / width
        for name, number, own, at, size, region in found:
            origin, render, diffs, places = QtCore.QPoint(*at), QtGui.QImage(str(own)), [], 0
            for x in range(4, size[0] - 4, 9):
                for y in range(4, size[1] - 4, 9):
                    places += 1
                    if region.contains(QtCore.QPoint(origin.x() + x, origin.y() + y)):
                        a = picture.pixelColor(round((origin.x() + x) * ratio), round((origin.y() + y) * ratio))
                        b = render.pixelColor(x, y)
                        diffs.append(abs(a.red() - b.red()) + abs(a.green() - b.green()) + abs(a.blue() - b.blue()))
            if diffs:
                result["%s %d" % (name, number)] = (round(sum(diffs) / len(diffs), 2), round(len(diffs) / places, 2))
        return result

    def pictures(tag, wanted, label, asked=None):
        """Both pictures of the window; *wanted*: how many views must be in them. *asked*: view_capture brings this
        document's view to the front for its picture and puts the user's back."""
        for route in ("ui_state", "view_capture"):  # view_capture last: it may bring its document's view to the front
            path = out / ("%s-%s.png" % (tag, route))
            if route == "ui_state":
                reply, err = live.c.tool("ui_state", screenshot=str(path), panel="FoamCADRibbonTabs")
            else:
                reply, err = live.c.tool("view_capture", path=str(path), target="window")
            if not lane.check(not err, "%s: %s answers" % (label, route), reply if err else ""):
                continue
            if route == "view_capture" and asked:
                front = L.on_gui(lambda: sub_of(all_views()[-1][3]) is area().activeSubWindow())
                lane.check(front, "%s: the user's view is in front again" % label)
                L.on_gui(lambda: area().setActiveSubWindow(sub_of(
                    [v for v in all_views() if v[0] == asked][0][3])))  # what the picture was taken of
                time.sleep(0.8)
            got = compare(path, "%s-%s-own" % (tag, route))
            lane.check(len(got) == wanted and all(diff < 10 for diff, _share in got.values()),
                       "%s: %s shows every view as it is drawn" % (label, route), got)

    pictures("one", 1, "one view")

    L.on_gui(lambda: [s.showMaximized() for s in area().subWindowList() if s is sub_of(all_views()[-1][3])])
    L.on_gui(lambda: area().setActiveSubWindow(sub_of(
        [v for v in all_views() if v[0] == second][0][3])))
    time.sleep(0.8)
    pictures("behind", 1, "the view behind the tab of another document", asked=first)

    def tile():
        import FoamGui
        FoamGui.setActiveDocument(first)
        FoamGui.activateView("Gui::View3DInventor", False)
        FoamGui.runCommand("Std_ViewCreate", 0)
        area().tileSubWindows()
    L.on_gui(tile)
    time.sleep(1.5)

    def turn():
        for number, (_name, _i, view, _w) in enumerate(all_views()):
            view.setAnimationEnabled(False)
            (view.viewTop, view.viewIsometric, view.viewFront)[number % 3]()
            view.fitAll()
    L.on_gui(turn)
    time.sleep(1.5)
    pictures("tiled", 3, "three tiled views of two documents")

    def cameras():
        """Where each camera is and what it shows (its clip distances follow each frame drawn)."""
        found = []
        for _name, _number, view, _viewport in all_views():
            node = view.getCameraNode()
            size = node.height if hasattr(node, "height") else node.heightAngle
            found.append([round(v, 3) for v in (*node.position.getValue().getValue(),
                                                *node.orientation.getValue().getValue(), size.getValue())])
        return found
    before = L.on_gui(cameras)
    live.c.tool("view_capture", path=str(out / "tiled-top.png"), target="window", view="top")
    after = L.on_gui(cameras)
    lane.check(after == before, "a picture with a camera of its own leaves every view's camera", (before, after))

    L.on_gui(lambda: area().cascadeSubWindows())
    time.sleep(1.5)
    pictures("cascade", 3, "overlapping views")

    def page():
        text = QtWidgets.QPlainTextEdit("page")
        text.setObjectName("Bug5073Page")
        sub = area().addSubWindow(text)
        area().tileSubWindows()
        sub.show()
        area().tileSubWindows()
        area().setActiveSubWindow(sub)
    L.on_gui(page)
    time.sleep(1.5)
    pictures("page", 3, "a window that is no 3D view in front")

    def close_page():
        for sub in area().subWindowList():
            if sub.widget() is not None and sub.widget().objectName() == "Bug5073Page":
                sub.close()
        area().tileSubWindows()
    L.on_gui(close_page)
    time.sleep(0.8)

    # one of the tiled windows minimised in the area: the rest stays right
    L.on_gui(lambda: sub_of([v for v in all_views() if v[0] == second][0][3]).showMinimized())
    time.sleep(0.8)
    shot = out / "one-minimised.png"
    reply, err = live.c.tool("ui_state", screenshot=str(shot), panel="FoamCADRibbonTabs")
    got = compare(shot, "one-minimised-own") if not err else {}
    lane.check(not err and len(got) >= 2 and all(diff < 10 for diff, _s in got.values()),
               "a view minimised in the area: the others are right", got or reply)
    L.on_gui(lambda: [s.showNormal() for s in area().subWindowList()] and area().tileSubWindows())
    time.sleep(0.8)

    # a view taken out of the area into a window of its own
    def undock():
        import FoamGui
        sub = sub_of([v for v in all_views() if v[0] == second][0][3])
        area().setActiveSubWindow(sub)
        FoamGui.runCommand("Std_ViewDockUndockFullscreen", 1)
    L.on_gui(undock)
    time.sleep(1)

    def place():
        import FoamGui
        window = FoamGui.getMainWindow()
        for _name, _number, _view, viewport in all_views():
            if viewport.window() is not window:
                viewport.window().setGeometry(QtCore.QRect(window.mapToGlobal(QtCore.QPoint(500, 350)),
                                                           QtCore.QSize(500, 350)))
                return True
        return False
    if lane.check(L.on_gui(place), "fixture: a view in a window of its own"):
        time.sleep(1)
        pictures("undocked", 3, "a view in a window of its own")

    def dock():
        import FoamGui
        FoamGui.setActiveDocument(second)
        FoamGui.activateView("Gui::View3DInventor", False)
        FoamGui.runCommand("Std_ViewDockUndockFullscreen", 0)
        area().tileSubWindows()
        FoamGui.setActiveDocument(first)
        FoamGui.activateView("Gui::View3DInventor", False)
    L.on_gui(dock)
    time.sleep(1)

    # the main window minimised
    alone = dict(view="iso", fit=True, width=400, height=300)
    shown_path = out / "shown-view.png"
    live.c.tool("view_capture", path=str(shown_path), **alone)

    def state(minimised):
        import FoamGui
        window = FoamGui.getMainWindow()
        window.showMinimized() if minimised else window.showMaximized()
    L.on_gui(lambda: state(True))
    time.sleep(1.5)
    for route, call in (("ui_state", lambda p: live.c.tool("ui_state", screenshot=p, panel="FoamCADRibbonTabs")),
                        ("view_capture", lambda p: live.c.tool("view_capture", path=p, target="window"))):
        path = out / ("minimised-%s.png" % route)
        reply, err = call(str(path))
        lane.note("%s while minimised: %s %s" % (route, err, str(reply)[:300]))
        lane.check(err and "minimi" in str(reply.get("message")) and not path.exists(),
                   "main window minimised: %s says that no picture can be taken" % route, reply.get("message"))
    path = out / "minimised-view.png"
    reply, err = live.c.tool("view_capture", path=str(path), **alone)
    a, b = QtGui.QImage(str(shown_path)), QtGui.QImage(str(path))
    diffs = [] if a.isNull() or b.isNull() else [
        abs(p.red() - q.red()) + abs(p.green() - q.green()) + abs(p.blue() - q.blue())
        for p, q in ((a.pixelColor(x, y), b.pixelColor(x, y)) for x in range(2, 398, 3) for y in range(2, 298, 3))]
    mean = round(sum(diffs) / len(diffs), 2) if diffs else None
    lane.note("the view alone while minimised: %s" % str({k: reply.get(k) for k in ("effects", "effects_note")}))
    lane.check(not err and mean is not None and mean < 40,
               "main window minimised: the 3D view alone is still captured as it is shown", (mean, reply if err else ""))
    lane.check(L.on_gui(lambda: __import__("FoamGui").getMainWindow().isMinimized()),
               "the window was left minimised")
    L.on_gui(lambda: state(False))
    time.sleep(1.5)
    L.on_gui(lambda: area().tileSubWindows())
    time.sleep(1)
    pictures("back", 3, "after the window is back")
    L.on_gui(lambda: App.closeDocument(second))


L.run(scenario, "bug5073_window_picture_gui_check")
