# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W6 lane OD-A3: the OD-A2 follow-ups (pure CPython).

BUG-3293: the PartDesign tapped hole (the default for a tapped CAD.HOLE) records its cosmetic thread
(``CosmeticThreads`` and a ``thread_report``) as the Part tapped hole does. BUG-3292: the ribbon's Print to PDF opens
FoamCAD's form on a drawing page, a spreadsheet and any other window, not only on a 3D view (live run:
Test/od_a3_pdf_views_p24_gui_check.py). Each case was written to fail on the lane base f8473c982b.
Run: python -m unittest discover -s Test -p "test_od_a3_followups.py"
"""

from __future__ import annotations

import math
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_MODULE))

from foamcad.cad import partdesign, thread_feature  # noqa: E402

sys.path.insert(0, str(_HERE))
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": unittest.mock.MagicMock(), "FoamGui": unittest.mock.MagicMock()})
with _STUBS:
    from Gui import commands_views as views  # noqa: E402
    from Gui.input_context import current_tab  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __sub__(self, o):
        return _Vec(self.x - o.x, self.y - o.y, self.z - o.z)

    def __add__(self, o):
        return _Vec(self.x + o.x, self.y + o.y, self.z + o.z)

    def __mul__(self, k):
        return _Vec(self.x * k, self.y * k, self.z * k)

    def cross(self, o):
        return _Vec(self.y * o.z - self.z * o.y, self.z * o.x - self.x * o.z, self.x * o.y - self.y * o.x)

    @property
    def Length(self):  # noqa: N802 - FoamCAD API
        return math.sqrt(self.x ** 2 + self.y ** 2 + self.z ** 2)


class Cylinder:  # the class name is what record_hole_thread reads
    def __init__(self, radius, centre):
        self.Radius = radius
        self.Center = centre


def _ctx():
    return types.SimpleNamespace(command=types.SimpleNamespace(params={}, command_id="CAD.HOLE"),
                                 artifacts=[], warnings=[], modified=[], created=[])


class Bug3293CosmeticThread(unittest.TestCase):
    """partdesign.record_cosmetic_thread: the PartDesign Hole records what the Part tapped hole records."""

    def _feature(self, threaded=True, modelled=False):
        return types.SimpleNamespace(Name="Hole", Threaded=threaded, ModelThread=modelled,
                                     Diameter=types.SimpleNamespace(Value=5.0), ThreadSize="M6x1.0")

    def test_a_cosmetic_tapped_hole_records_its_thread_at_its_own_centre(self):
        ctx, feature, point = _ctx(), self._feature(), object()
        with unittest.mock.patch.object(thread_feature, "record_hole_thread", return_value=True) as rec:
            self.assertTrue(partdesign.record_cosmetic_thread(ctx, feature, "M6", point))
        rec.assert_called_once_with(ctx, feature, "M6", 5.0, near=point)
        self.assertEqual(ctx.warnings, [])

    def test_a_modelled_or_plain_hole_records_nothing(self):
        for feature in (self._feature(modelled=True), self._feature(threaded=False)):
            with unittest.mock.patch.object(thread_feature, "record_hole_thread") as rec:
                self.assertFalse(partdesign.record_cosmetic_thread(_ctx(), feature, "M6", object()))
            rec.assert_not_called()

    def test_no_round_face_is_a_warning_as_on_the_part_path(self):
        ctx = _ctx()
        with unittest.mock.patch.object(thread_feature, "record_hole_thread", return_value=False):
            self.assertFalse(partdesign.record_cosmetic_thread(ctx, self._feature(), "M6", object()))
        self.assertEqual(len(ctx.warnings), 1)
        self.assertIn("cosmetic M6 thread for drawings", ctx.warnings[0])

    def test_the_body_hole_calls_it(self):
        src = (_MODULE / "foamcad" / "cad" / "partdesign.py").read_text(encoding="utf-8")
        body = src[src.index("\ndef hole(ctx"):]
        body = body[:body.index("\ndef ", 1)]
        self.assertIn("record_cosmetic_thread(ctx, feature, str(size", body)


class Bug3293NearestHole(unittest.TestCase):
    """A Body's shape holds every earlier hole: `near` picks the face on this hole's axis."""

    def test_near_skips_an_earlier_hole_of_the_same_size(self):
        axis = _Vec(0, 0, 1)
        faces = [types.SimpleNamespace(Surface=Cylinder(2.5, _Vec(10, 10, 0))),
                 types.SimpleNamespace(Surface=Cylinder(2.5, _Vec(30, 20, 0)))]
        obj = types.SimpleNamespace(Name="Hole", Shape=types.SimpleNamespace(Faces=faces), CosmeticThreads=[])

        def cylinder(_obj, _index, face, _ref):
            return face.Surface, axis, face.Surface.Center, 2.5, 8.0, 20.0, False

        with unittest.mock.patch.multiple(thread_feature, _cylinder=cylinder, _circle_edges=lambda *a: ["Hole.Edge1"]):
            ctx = _ctx()
            self.assertTrue(thread_feature.record_hole_thread(ctx, obj, "M6", 5.0, near=_Vec(30, 20, 20)))
            self.assertEqual(obj.CosmeticThreads, ["Hole.Face2|M6|12|right|internal"])
            self.assertEqual(ctx.artifacts[0].payload["face"], "Hole.Face2")
            obj.CosmeticThreads = []
            self.assertTrue(thread_feature.record_hole_thread(_ctx(), obj, "M6", 5.0))  # no point: the first, as before
            self.assertEqual(obj.CosmeticThreads, ["Hole.Face1|M6|12|right|internal"])
            self.assertFalse(thread_feature.record_hole_thread(_ctx(), obj, "M6", 5.0, near=_Vec(50, 50, 0)))


class Bug3292PdfEveryWindow(unittest.TestCase):
    """The ribbon's Print to PDF is FoamCAD's form on every window; the stock command only with no window open."""

    def test_the_writer_follows_the_window(self):
        self.assertEqual(views.pdf_kind(None), "")
        self.assertEqual(views.pdf_kind(types.SimpleNamespace(getCamera=None)), "3d")
        self.assertEqual(views.pdf_kind(types.SimpleNamespace(getPage=None)), "page")
        self.assertEqual(views.pdf_kind(types.SimpleNamespace(getSheet=None)), "sheet")
        self.assertEqual(views.pdf_kind(types.SimpleNamespace()), "widget")

    def test_cell_addresses(self):
        self.assertEqual(views.cell_index("A1"), (0, 0))
        self.assertEqual(views.cell_index("B12"), (11, 1))
        self.assertEqual(views.cell_index("AA3"), (2, 26))
        with self.assertRaises(ValueError):
            views.cell_index("12")

    def _dialog(self, window, widget):
        forms = []
        with unittest.mock.patch.multiple(views, active_view=lambda: None, _active_window=lambda: (window, widget),
                                          pdf_form=lambda job, what: forms.append(what) or "form"),                 unittest.mock.patch.object(views.FoamGui, "runCommand", return_value="stock") as stock:
            got = views.pdf_dialog()
        return got, forms, stock

    def test_a_drawing_page_gets_the_form_not_the_stock_dialog(self):
        got, forms, stock = self._dialog(types.SimpleNamespace(getPage=lambda: "Page"), object())
        self.assertEqual((got, forms), ("form", ["the drawing page"]))
        stock.assert_not_called()

    def test_a_spreadsheet_and_any_other_window_get_the_form(self):
        self.assertEqual(self._dialog(types.SimpleNamespace(getSheet=None), object())[1], ["the spreadsheet"])
        self.assertEqual(self._dialog(types.SimpleNamespace(), object())[1], ["the window"])

    def test_no_window_keeps_the_stock_command(self):
        got, forms, stock = self._dialog(None, None)
        self.assertEqual((got, forms), ("stock", []))
        stock.assert_called_once_with("Std_PrintPdf")

    def test_the_widget_is_that_of_the_view_in_front(self):
        """BUG-5114: ``currentSubWindow()`` was asked; it is None at times while another program is in front."""
        sheet, model = object(), object()
        tabs = [types.SimpleNamespace(widget=lambda: "the model"), types.SimpleNamespace(widget=lambda: "the sheet")]
        area = types.SimpleNamespace(WindowOrder=types.SimpleNamespace(ActivationHistoryOrder="history"),
                                     currentSubWindow=lambda: None, subWindowList=lambda *_order: tabs,
                                     findChildren=lambda _kind: tabs)
        window = types.SimpleNamespace(findChild=lambda _kind: area, getWindows=lambda: [model, sheet])
        qt = types.ModuleType("PySide6")
        qt.QtWidgets = types.SimpleNamespace(QMdiArea=object, QMdiSubWindow=object)
        with patch_modules({"PySide6": qt}), unittest.mock.patch.multiple(
                views.FoamGui, create=True, getMainWindow=lambda: window, activeView=lambda: sheet):
            self.assertEqual(views._active_window(), (sheet, "the sheet"))
            window.getWindows = lambda: [model, object()]  # the sheet in front is undocked: no tab is its own
            self.assertEqual(views._active_window(), (sheet, None))

    def test_an_undocked_spreadsheet_keeps_the_stock_command(self):
        got, forms, stock = self._dialog(types.SimpleNamespace(getSheet=None), None)
        self.assertEqual((got, forms), ("stock", []))
        stock.assert_called_once_with("Std_PrintPdf")
        self.assertEqual(self._dialog(types.SimpleNamespace(getPage=None), None)[0], "form")  # written without a widget


class Bug5114CurrentTab(unittest.TestCase):
    def test_the_tab_activated_last_where_qt_names_none(self):
        order = types.SimpleNamespace(ActivationHistoryOrder="history")
        area = types.SimpleNamespace(WindowOrder=order, currentSubWindow=lambda: "current",
                                     findChildren=lambda _kind: ["last", "first"],
                                     subWindowList=lambda _order: ["first", "last"])
        self.assertEqual(current_tab(area), "current")
        area.currentSubWindow = lambda: None
        qt = types.ModuleType("PySide6")
        qt.QtWidgets = types.SimpleNamespace(QMdiSubWindow=object)
        with patch_modules({"PySide6": qt}):
            self.assertEqual(current_tab(area), "last")
            area.findChildren = lambda _kind: []
            self.assertIsNone(current_tab(area))


if __name__ == "__main__":
    unittest.main()
