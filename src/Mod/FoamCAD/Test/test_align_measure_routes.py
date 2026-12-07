# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 1-I: what Align to Selection aligns to (BUG-2778) and what Measure's Done asks for (BUG-2787).

Stubbed FoamApp/FoamGui; the live comparison with MCP is Test/p24_w1i_align_isolate_measure_gui_check.py.
"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import commands_views as views  # noqa: E402
    from Gui import measure_live  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

def picked(name, *subs):
    return mock.Mock(Object=mock.Mock(Name=name), SubElementNames=subs)


class AlignReferenceTests(unittest.TestCase):
    def test_the_first_picked_face(self):
        self.assertEqual(views.align_reference([("BoxA", ["Edge1", "Face6"]), ("BoxB", ["Face1"])]), "BoxA.Face6")

    def test_a_whole_object_when_no_face_is_picked(self):
        self.assertEqual(views.align_reference([("BoxA", ["Edge1"]), ("BoxB", [])]), "BoxB")

    def test_an_edge_alone_is_passed_on_to_be_refused_with_the_reason(self):
        self.assertEqual(views.align_reference([("BoxA", ["Edge1"])]), "BoxA.Edge1")

    def test_nothing_picked(self):
        self.assertEqual(views.align_reference([]), "")

    def test_disabled_with_nothing_selected(self):
        with mock.patch.object(views, "active_view", return_value=object()), \
                mock.patch.object(views.FoamGui.Selection, "hasSelection", return_value=False):
            self.assertFalse(views.AlignToSelection().IsActive())
            self.assertIn("select", views.AlignToSelection().unavailable_reason())
        with mock.patch.object(views, "active_view", return_value=object()), \
                mock.patch.object(views.FoamGui.Selection, "hasSelection", return_value=True):
            self.assertTrue(views.AlignToSelection().IsActive())

    def test_registered(self):
        self.assertIs(views.COMMANDS["FoamCAD_AlignToSelection"], views.AlignToSelection)


class MeasureDoneRefsTests(unittest.TestCase):
    def test_two_bodies_are_both_measured(self):  # BUG-2787
        self.assertEqual(measure_live.done_refs([picked("BoxA"), picked("BoxB")]), ["BoxA", "BoxB"])

    def test_one_body_is_the_body_report(self):
        self.assertEqual(measure_live.done_refs([picked("BoxA")]), [])

    def test_picked_elements(self):
        self.assertEqual(measure_live.done_refs([picked("BoxA", "Face6")]), ["BoxA.Face6"])
        self.assertEqual(measure_live.done_refs([picked("BoxA", "Face1", "Edge2")]), ["BoxA.Face1", "BoxA.Edge2"])

    def test_an_element_and_a_whole_body(self):
        self.assertEqual(measure_live.done_refs([picked("BoxA", "Face1"), picked("BoxB", "")]),
                         ["BoxA.Face1", "BoxB"])


class PrintFormTests(unittest.TestCase):
    """BUG-3212: the ribbon's Print form (printer, optional file its driver writes); the live run is
    Test/bug3212_print_form_p24_gui_check.py."""

    PRINTERS = ["Microsoft Print to PDF", "Office"]

    def test_a_listed_printer_and_no_file_prints_on_the_printer(self):
        self.assertEqual(views.print_params({"printer": "Office", "output": ""}, self.PRINTERS), ("Office", ""))

    def test_a_file_is_written_by_the_printer_driver(self):
        import tempfile
        folder = tempfile.gettempdir()
        path = os.path.join(folder, "page.pdf")
        self.assertEqual(views.print_params({"printer": "Microsoft Print to PDF", "output": path}, self.PRINTERS),
                         ("Microsoft Print to PDF", os.path.abspath(path)))

    def test_a_printer_not_installed_is_refused_with_the_reason(self):
        with self.assertRaisesRegex(ValueError, "not an installed printer"):
            views.print_params({"printer": "Nowhere", "output": ""}, self.PRINTERS)

    def test_a_file_in_a_missing_folder_is_refused(self):
        with self.assertRaisesRegex(ValueError, "does not exist"):
            views.print_params({"printer": "Office", "output": os.path.join("Z:/no/such/folder", "a.pdf")},
                               self.PRINTERS)

    def test_the_view_image_keeps_the_page_shape_within_the_size_limit(self):
        self.assertEqual(views.print_image_size(794, 1123), (794, 1123))
        self.assertEqual(views.print_image_size(40000, 20000, longest=16000), (16000, 8000))


class PdfFormTests(unittest.TestCase):
    """BUG-3284: the ribbon's Print to PDF form (one file, Qt's PDF writer, no system dialog); the live run is
    Test/bug3284_print_pdf_p24_gui_check.py."""

    def test_the_typed_file_is_written(self):
        import tempfile
        path = os.path.join(tempfile.gettempdir(), "view.pdf")
        self.assertEqual(views.pdf_path({"output": path}), os.path.abspath(path))

    def test_a_name_without_pdf_gets_it(self):
        import tempfile
        path = os.path.join(tempfile.gettempdir(), "view")
        self.assertEqual(views.pdf_path({"output": path}), os.path.abspath(path) + ".pdf")

    def test_no_file_or_a_missing_folder_is_refused_with_the_reason(self):
        with self.assertRaisesRegex(ValueError, "PDF file name"):
            views.pdf_path({"output": "  "})
        with self.assertRaisesRegex(ValueError, "does not exist"):
            views.pdf_path({"output": os.path.join("Z:/no/such/folder", "a.pdf")})


if __name__ == "__main__":
    unittest.main()
