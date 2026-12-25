# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: a 3D view comes to rest (PLAN-037 d1).

The lock on a fixed part and the axes of a joint keep one size on the screen: their scale is worked out while they
are drawn. With shadows shown they were drawn twice a frame, for the light and for the view, with two sizes; each
change asked for another frame. The window then drew without end, and timers of the window waited: the preview of
the Mate card did not come. The same with two views of one document of different zoom, and in a perspective view,
where size and near plane followed each other round (BUG-5036). 300 uses of one part come to rest with shadows off
(BUG-5043) and with shadows on, where so many see-through marks took minutes a frame (BUG-5072).
The ordinary scenes come to rest too: a part, a coordinate system, a sketch open, a drawing, Pull on a face, a section.
Run: Distribution/gui_evidence.py --script Test/assembly_view_at_rest_gui_check.py --json <out>
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # that module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402

NAME = "assembly_view_at_rest_gui_check"
#: a resting view draws nothing for this long; it may take so long to come to rest (meshes, icons, a status line)
STILL_S = 3.0
SETTLE_S = 15.0
#: uses of one linked part: each is another size of the same mark in a perspective view
USES = ((2, True), (5, True), (300, False), (300, True))  # and with shadows or without


def views():
    import FoamGui
    return FoamGui.getDocument(App.ActiveDocument.Name).mdiViewsOfType("Gui::View3DInventor")


def paths(view, type_name):
    from pivy import coin
    search = coin.SoSearchAction()
    search.setType(coin.SoType.fromName(type_name))
    search.setInterest(coin.SoSearchAction.ALL)
    search.setSearchingAll(True)
    search.apply(view.getViewer().getSoRenderManager().getSceneGraph())
    return [path.copy() for path in search.getPaths()]


def nodes(view, type_name):
    return [path.getTail() for path in paths(view, type_name)]


def scales(view):
    """The sizes of the marks shown that keep one size on the screen, as an action sees them that goes through the
    camera of this view (a pick, a box)."""
    from pivy import coin
    found = []

    def shape(_data, action, _node):
        if found[-1] is None:
            found[-1] = coin.SbVec3f(action.getModelMatrix()[0][:3]).length()
        return coin.SoCallbackAction.CONTINUE
    action = coin.SoCallbackAction()
    action.setViewportRegion(view.getViewer().getSoRenderManager().getViewportRegion())
    action.addPreCallback(coin.SoShape.getClassTypeId(), shape, None)
    for path in paths(view, "SoShapeScale"):
        found.append(None)
        action.apply(path)
    return [size for size in found if size]


def scenario(live, lane):
    run = R.Run(live, lane)
    mm = live.mm

    def frames(seconds=STILL_S):
        """Frames drawn by the document's views while nobody does anything."""
        def start():
            import FoamGui
            from PySide6 import QtCore, QtWidgets

            class Count(QtCore.QObject):
                n = 0

                def eventFilter(self, _widget, event):
                    self.n += event.type() == QtCore.QEvent.Type.Paint
                    return False
            count = Count()
            area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
            count.watched = [w.viewport() for w in area.findChildren(QtWidgets.QGraphicsView) if w.isVisible()]
            for widget in count.watched:
                widget.installEventFilter(count)
            return count
        count = L.on_gui(start)
        time.sleep(seconds)

        def stop():
            for widget in count.watched:
                widget.removeEventFilter(count)
            return count.n, len(count.watched)
        return L.on_gui(stop)

    def shadows_shown():
        return L.on_gui(lambda: [bool(g.isActive.getValue()) for v in views() for g in nodes(v, "ShadowGroup")])

    def rests(what, shadows=True):
        """*shadows*: whether the scene is one that shows them; without them a mark is drawn once a frame only."""
        seen, end = [], time.monotonic() + SETTLE_S
        while True:
            drawn, watched = frames()
            seen.append(drawn)
            if not drawn or time.monotonic() > end:
                break
        shown = shadows_shown()
        lane.check(watched and drawn == 0, "the view comes to rest: %s" % what,
                   {"frames in each 3 s": seen, "views": watched, "shadows": shown})
        lane.check(any(shown) == shadows, "fixture: shadows are %s: %s" % ("shown" if shadows else "off", what), shown)
        live.shot(what.replace(" ", "-"))

    def lock_widths():
        """The width in pixels of the red lock in each view: the longest red run in a row (a red axis line or the
        view cube gives a short one). On the product's own capture: a plain read of the frame is garbage."""
        def read():
            from Gui import commands_views
            from PySide6 import QtGui
            out = []
            for number, view in enumerate(views()):
                size = view.graphicsView().viewport().size()
                path = str(Path(os.environ["P24_CHECK_EVIDENCE"]) / NAME / ("lock-view-%d.png" % number))
                commands_views.save_image(path, (size.width(), size.height()), "Current", view)
                image = QtGui.QImage(path).convertToFormat(QtGui.QImage.Format_RGB32)
                longest = 0
                for y in range(image.height()):
                    here = 0
                    for x in range(image.width()):
                        c = image.pixelColor(x, y)
                        here = here + 1 if c.red() > 120 and c.green() < 90 and c.blue() < 90 else 0
                        longest = max(longest, here)
                out.append(longest)
            return out
        return L.on_gui(read)

    def camera(factor):
        def turn():
            height = views()[0].getCameraNode().height
            height.setValue(height.getValue() * factor)
        L.on_gui(turn)
        time.sleep(1.5)

    def ordinary():
        """The scenes of every day, each in one document."""
        def part(doc):
            box = doc.addObject("Part::Box", "Block")
            box.Length = box.Width = 60
            box.Height = 20
        run.fresh("Part", part)

        def there(fn):
            return L.on_gui(lambda: fn(App.getDocument(run.doc)))

        def select_and(command):
            import FoamGui
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(run.doc, "Block", "Face6")
            FoamGui.runCommand(command, 0)

        def section():
            import FoamGui

            from Gui.view_tools import section_state
            return section_state(App.getDocument(run.doc), FoamGui.getDocument(run.doc).activeView())

        def clear_section():
            from Gui import panel
            from Gui.view_tools import _section_dock
            dock = _section_dock()
            panel._clear_section(dock)
            dock.close()
        rests("a part")
        L.on_gui(lambda: select_and("FoamCAD_Pull"))
        time.sleep(1)
        state = live.active()
        lane.check(state.get("armed") or state.get("options_tool"), "fixture: Pull is on", state)
        rests("Pull on a face")
        live.esc_to_idle()
        L.on_gui(lambda: select_and("FoamCAD_SectionPanel"))
        time.sleep(1)
        state = L.on_gui(section)
        lane.check(state["enabled"], "fixture: the section is on", state)
        rests("a section", shadows=False)  # the product turns them off while a section is shown
        L.on_gui(clear_section)
        time.sleep(1)
        state = L.on_gui(section)
        lane.check(not state["enabled"], "fixture: the section is off again", state)

        def system(doc):
            doc.addObject("Part::LocalCoordinateSystem", "Axes").Placement.Base = App.Vector(0, 0, 40)
            doc.recompute()
        there(system)
        rests("a coordinate system")

        def sketch(doc):
            import FoamGui
            import Part
            import Sketcher
            sk = doc.addObject("Sketcher::SketchObject", "Sketch")
            sk.addGeometry(Part.LineSegment(App.Vector(0, 0, 0), App.Vector(50, 0, 0)))
            sk.addGeometry(Part.Circle(App.Vector(25, 30, 0), App.Vector(0, 0, 1), 10))
            sk.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, 50))
            sk.addConstraint(Sketcher.Constraint("Radius", 1, 10))
            doc.recompute()
            FoamGui.getDocument(doc.Name).setEdit(sk.Name)
        there(sketch)
        rests("a sketch open", shadows=False)  # they step aside while a sketch is open (scene_fx/rig.py)

        def leave(doc):
            import FoamGui
            FoamGui.getDocument(doc.Name).resetEdit()
        there(leave)

        def drawing(doc):
            import FoamGui
            import TechDraw  # noqa: F401 - the page and view types
            page = doc.addObject("TechDraw::DrawPage", "Page")
            page.Template = doc.addObject("TechDraw::DrawSVGTemplate", "Sheet")
            view = doc.addObject("TechDraw::DrawViewPart", "Front")
            page.addView(view)
            view.Source = [doc.Block]
            doc.recompute()
            FoamGui.getDocument(doc.Name).getObject("Page").doubleClicked()
        there(drawing)
        time.sleep(2)
        rests("a drawing")

    try:
        def boxes(doc):
            for name in ("Lower", "Upper"):
                obj = doc.addObject("Part::Box", name)
                obj.Length = obj.Width = 60
                obj.Height = 10
        ordinary()
        run.fresh("Rest", boxes)
        live.ex("CAD.ASSEMBLY.CREATE", name="Asm")
        for number, (source, name) in enumerate((("Lower", "P0"), ("Upper", "P1"))):
            live.ex("CAD.ASSEMBLY.INSERT", assembly="Asm", source=source, name=name)
            live.ex("CAD.ASSEMBLY.PLACE", target=name, position=[mm(0), mm(0), mm(40 * number)])
        rests("an assembly, nothing fixed")
        ok, reply = live.ex("CAD.ASSEMBLY.GROUND", assembly="Asm", target="P0")
        lane.check(ok, "fixture: the first part is fixed", "" if ok else reply)
        rests("a fixed part with its lock")
        before = L.on_gui(lambda: scales(views()[0]))
        camera(0.5)
        after = L.on_gui(lambda: scales(views()[0]))
        lane.check(before and after and all(abs(a / b - 0.5) < 0.02 for a, b in zip(after, before)),
                   "the lock keeps its size on the screen when the view zooms", {"before": before, "after": after})
        rests("after a zoom")

        def second():
            import FoamGui
            from PySide6 import QtWidgets
            FoamGui.runCommand("Std_ViewCreate", 0)
            FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).tileSubWindows()
        L.on_gui(second)
        time.sleep(1)
        camera(3.0)
        rests("two views of one document")
        widths = lock_widths()
        lane.check(len(widths) == 2 and min(widths) > 4 and abs(widths[0] - widths[1]) <= 2,
                   "the lock has one size on the screen in both views", widths)
        ok, reply = live.ex("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance",
                            reference1="Asm.P0.Face6", reference2="Asm.P1.Face5", distance=mm(25))
        lane.check(ok, "fixture: a mate is made", "" if ok else reply)
        rests("a mate with its axes")
        axes = L.on_gui(lambda: scales(views()[0]))[1:]  # the first is the lock
        lane.check(axes and max(axes) - min(axes) < 1e-3 * max(axes),
                   "at rest the axes have the size of a view, not of the shadow map: a pick goes by it", axes)
        live.esc_to_idle()
        run.close_doc()

        def linked(doc, uses):
            unit = doc.addObject("App::Part", "Unit")
            unit.addObject(doc.addObject("Part::Box", "Body"))
            for number in range(uses):
                link = doc.addObject("App::Link", "Use%d" % number)
                link.LinkedObject = unit
                link.Placement.Base = App.Vector(-30 * (number % 20), 30 * (number // 20), 0)

        def origin():
            import FoamGui
            from PySide6 import QtWidgets
            doc = App.getDocument(run.doc)
            for obj in [doc.Unit.Origin, *doc.Unit.Origin.OriginFeatures]:
                obj.Visibility = True
            doc.Unit.Visibility = False
            FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).currentSubWindow().showMaximized()
            FoamGui.ActiveDocument.ActiveView.setCameraType("Perspective")
            FoamGui.ActiveDocument.ActiveView.viewIsometric()
            FoamGui.SendMsgToActiveView("ViewFit")
        for uses, shadows in USES:
            run.fresh("Linked%d" % uses, lambda doc, uses=uses: linked(doc, uses))
            if not shadows:
                ok, reply = live.ex("CAD.SCENE.SET", shadows=False)
                # the view follows a moment later: a frame drawn before that has 300 uses with shadows (BUG-5072)
                shown = [shadows_shown()]
                while any(shown[-1]) and len(shown) < 50:
                    time.sleep(0.1)
                    shown.append(shadows_shown())
                lane.check(ok and not any(shown[-1]), "fixture: shadows are switched off",
                           {"at once": shown[0], "looks": len(shown), "reply": "" if ok else reply})
            L.on_gui(origin)
            rests("one part with its planes shown, used %d times, in a perspective view" % uses, shadows)
            run.close_doc()
    finally:
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, NAME, timeout=600)
