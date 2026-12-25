# SPDX-License-Identifier: LGPL-2.1-or-later
"""The open drawing page for the live drawing checks: clicks at sheet points and the state of a view."""
import time

from p24_live import on_gui
import FoamApp as App

PAGE = "LiveDrawingPage"


class Sheet:
    """The drawing page of the live document, clicked at sheet points (mm)."""

    def __init__(self, live):
        self.live, self.doc = live, live.made["document"]

    def objects(self, type_id):
        return on_gui(lambda: [o.Name for o in App.getDocument(self.doc).Objects if o.TypeId == type_id])

    @staticmethod
    def page():
        from Gui import drawing_sheet_pick
        return next(iter(drawing_sheet_pick.page_views()), None)

    def open_page(self, sheet):
        def show():
            import FoamGui
            FoamGui.getDocument(self.doc).getObject(sheet).doubleClicked()
        on_gui(show)
        return self.settle(lambda: on_gui(lambda: self.page() is not None), 15)

    def click(self, x, y):
        def find():
            from PySide6 import QtCore
            page = self.page()
            page.viewport().setObjectName(PAGE)  # so that input_pointer can address it
            scene = QtCore.QPointF(x * 10.0, -y * 10.0)
            at = page.mapFromScene(scene)
            if not page.viewport().rect().adjusted(30, 30, -30, -30).contains(at):
                page.centerOn(scene)
                at = page.mapFromScene(scene)
            return [at.x(), at.y()]
        return self.live.ptr(action="click", widget=PAGE, point=on_gui(find), wait_ms=900)

    @staticmethod
    def settle(cond, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.25)
        return bool(cond())


def view_state(doc, name):
    """(waiting for a result, visible edges) of a drawing view."""
    def read():
        view = App.getDocument(doc).getObject(name)
        try:
            edges = len(view.getVisibleEdges())
        except Exception:  # noqa: BLE001 - no geometry
            edges = 0
        return bool(view.waitingForResult()), edges
    return on_gui(read)


def wait_idle(doc, name, seconds):
    end = time.monotonic() + seconds
    state = view_state(doc, name)
    while state[0] and time.monotonic() < end:
        time.sleep(0.2)
        state = view_state(doc, name)
    return state
