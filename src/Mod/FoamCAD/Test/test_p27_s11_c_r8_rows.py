# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane C run 8: BUG-4425 (a view point while a drawing page is in front) and BUG-4426 (two frames in the
input_pointer reply). Plain CPython, offscreen Qt.

BUG-4425 (R23): after ``ui_state {"activate_window": "DrawingA1"}`` the audit scrolled with a bare view ``point``
to zoom the sheet; input_pointer sent it to the 3D view and brought that tab over the page (BUG-4128 raise), so the
screenshots showed the model. While the session document's drawing page is the tab in front, an [x, y] point now
goes to the sheet, in its pixels, and the tab stays. BUG-4426: the reply's ``pressed.at`` was in the receiver (the
Structure tree's viewport) while ``point``/``path`` are in the named widget (the dock), about 3,85 apart; ``at`` is
now in the call's frame and ``receiver_at`` in the receiver's.
"""
import os
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import patch_modules  # noqa: E402

try:
    import PySide6  # noqa: F401
    from PySide6 import QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None

if QtWidgets is not None:
    class FakePage(QtWidgets.QWidget):
        """Stands in for TechDrawGui::MDIViewPage: a page widget holding its sheet (a QGraphicsView)."""

        def inherits(self, name):
            return name == "TechDrawGui::MDIViewPage" or super().inherits(name)


class _Doc:
    def __init__(self, name):
        self.Name = name


class _Page:
    def __init__(self, name, document):
        self.Name, self.Document = name, document


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        self.tools._HELD.update(receiver=None, button=None, down=False)
        fallback = QtWidgets.QWidget()  # FoamCAD's main window
        self.addCleanup(fallback.deleteLater)
        patcher = mock.patch.object(self.tools, "_window", return_value=fallback)
        patcher.start()
        self.addCleanup(patcher.stop)

    def show(self, widget):
        widget.show()
        widget.activateWindow()
        self.app.processEvents()
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        return widget

    def run_sequence(self, sequence, seconds=5.0):
        end = time.monotonic() + seconds
        while not sequence._done.is_set() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(sequence._done.is_set(), "the events were not all delivered")
        return sequence.report()


class PressedAtIsInTheCallsFrame(Base):  # BUG-4426
    def test_at_is_in_the_named_widget_and_receiver_at_in_the_receiver(self):
        dock = QtWidgets.QWidget()
        dock.setObjectName("R8C_Structure")
        dock.resize(300, 300)
        inner = QtWidgets.QWidget(dock)  # the tree's viewport, under the dock's title and the header
        inner.setGeometry(3, 85, 280, 200)
        self.show(dock)
        report = self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "R8C_Structure",
                                                               "point": [50, 120]}))
        self.assertTrue(report["completed"], report)
        pressed = report["pressed"]
        self.assertEqual(pressed["at"], [50, 120])  # where the call aimed, so a drag path can reuse it
        self.assertEqual(pressed["receiver_at"], [47, 35])
        self.assertEqual(pressed["widget_at"], pressed["at"])  # BUG-4211 callers keep working
        self.assertTrue(pressed["inside"])

    def test_a_drag_from_the_replies_at_lands_where_they_clicked(self):
        dock = QtWidgets.QWidget()
        dock.setObjectName("R8C_Structure2")
        dock.resize(300, 300)
        inner = QtWidgets.QWidget(dock)
        inner.setGeometry(3, 85, 280, 200)
        seen = []
        original = inner.mousePressEvent
        inner.mousePressEvent = lambda event: (seen.append(event.position().toPoint()), original(event))
        self.show(dock)
        clicked = self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "R8C_Structure2",
                                                                "point": [60, 140]}))["pressed"]["at"]
        dragged = self.run_sequence(self.tools._pointer(None, {"action": "drag", "widget": "R8C_Structure2",
                                                                "path": [clicked, [60, 200]], "steps": 2}))
        self.assertEqual(dragged["pressed"]["at"], clicked)
        self.assertEqual([(p.x(), p.y()) for p in seen], [(57, 55), (57, 55)])  # the same row both times


    def test_an_item_click_reports_at_in_the_named_widget(self):
        """R23 d10: clicks by `item` on the Structure tree answered in the tree's viewport, and a drag aimed from
        them with widget=FoamCADStructure landed about 3,85 off; `at` is now in the named widget's frame."""
        dock = QtWidgets.QWidget()
        dock.setObjectName("R8C_Structure3")
        dock.resize(300, 300)
        rows = QtWidgets.QListWidget(dock)
        rows.setGeometry(3, 85, 280, 200)
        rows.addItems(["hinge", "Cylinder001"])
        self.show(dock)
        report = self.run_sequence(self.tools._pointer(None, {"action": "click", "widget": "R8C_Structure3",
                                                               "item": "Cylinder001"}))
        pressed = report["pressed"]
        inner = rows.viewport().mapTo(dock, self.tools._qt()[0].QPoint(*pressed["receiver_at"]))
        self.assertEqual(pressed["at"], [inner.x(), inner.y()])
        self.assertNotEqual(pressed["at"], pressed["receiver_at"])
        self.assertEqual(pressed["widget_at"], pressed["at"])
        self.assertEqual(rows.currentItem().text(), "Cylinder001")


class ViewPointGoesToTheShownPage(Base):  # BUG-4425
    def setUp(self):
        super().setUp()
        main = self.main = QtWidgets.QMainWindow()
        area = self.area = QtWidgets.QMdiArea()
        area.setViewMode(QtWidgets.QMdiArea.ViewMode.TabbedView)
        main.setCentralWidget(area)
        main.resize(700, 500)
        self.model_view = QtWidgets.QWidget()
        self.model_view.setObjectName("R8C_3d")
        self.page = FakePage()
        self.page.setObjectName("DrawingA1")
        layout = QtWidgets.QVBoxLayout(self.page)
        self.sheet = QtWidgets.QGraphicsView(QtWidgets.QGraphicsScene(0, 0, 400, 300))
        self.sheet.setObjectName("DrawingA1View")  # as ViewProviderPage names the QGVPage
        layout.addWidget(self.sheet)
        self.model_sub = area.addSubWindow(self.model_view)
        self.page_sub = area.addSubWindow(self.page)
        self.show(main)
        area.setActiveSubWindow(self.page_sub)
        self.app.processEvents()
        self.doc = _Doc("a1alt")
        self.active = types.SimpleNamespace(getPage=lambda: _Page("DrawingA1", self.doc))
        gui = types.ModuleType("FoamGui")
        gui.activeView = lambda: self.active
        self.tools._window.return_value = main
        for patcher in (patch_modules({"FoamGui": gui}),):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.raised = []
        patcher = mock.patch.object(self.tools, "_view_widgets",
                                    side_effect=lambda *a, **k: (self.raised.append(k.get("front", True)),
                                                                 (object(), self.model_view))[1])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_front_page_is_the_sheet_of_the_session_documents_page(self):
        self.assertIs(self.tools.front_page(self.doc), self.sheet)
        self.assertEqual(self.tools.page_name(self.sheet), "DrawingA1")

    def test_no_sheet_for_another_document_a_3d_tab_or_no_document(self):
        self.assertIsNone(self.tools.front_page(_Doc("other")))  # another document's page with the same name
        self.assertIsNone(self.tools.front_page(None))
        self.active = types.SimpleNamespace()  # the active view is not a page
        self.assertIsNone(self.tools.front_page(self.doc))
        self.active = types.SimpleNamespace(getPage=lambda: _Page("DrawingA1", self.doc))
        self.area.setActiveSubWindow(self.model_sub)
        self.app.processEvents()
        self.assertIsNone(self.tools.front_page(self.doc))

    def test_a_scroll_at_a_view_point_zooms_the_sheet_and_the_tab_stays(self):
        wheels = []
        original = self.sheet.wheelEvent
        self.sheet.wheelEvent = lambda event: (wheels.append(event.position().toPoint()), original(event))
        report = self.run_sequence(self.tools._pointer(self.doc, {"action": "scroll", "point": [120, 90],
                                                                  "delta": 2}))
        self.assertTrue(report["completed"], report)
        self.assertEqual(len(wheels), 2, report)
        self.assertEqual((wheels[0].x(), wheels[0].y()), (120, 90))  # the sheet's own pixels
        self.assertEqual(report["drawing_page"], "DrawingA1")
        self.assertIs(report["raised_view"], False)
        self.assertNotIn(True, self.raised)  # the 3D view was never brought to the front
        self.assertIs(self.area.currentSubWindow(), self.page_sub)

    def test_a_model_point_still_goes_to_the_3d_view(self):
        with mock.patch.object(self.tools, "_view_pixel", return_value=(10.0, 10.0)), \
                mock.patch.object(self.tools, "_in_front", return_value=False):
            report = self.run_sequence(self.tools._pointer(self.doc, {"action": "move", "point": [1.0, 2.0, 3.0]}))
        self.assertTrue(report["view"], report)
        self.assertNotIn("drawing_page", report)
        self.assertIn(True, self.raised)

    def test_the_windows_list_gives_the_sheet_size(self):
        tabs = {info["objectName"]: info for _sub, info in self.tools._tabs(self.main)}
        viewport = self.sheet.viewport()
        self.assertEqual(tabs["DrawingA1"]["view_size"], [viewport.width(), viewport.height()])
        self.assertTrue(tabs["DrawingA1"]["front"])
        self.assertNotIn("view_size", tabs["R8C_3d"])


if __name__ == "__main__":
    unittest.main()
