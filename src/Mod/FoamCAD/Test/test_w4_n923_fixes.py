# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 F-D: pure checks of the drawing fixes (BUG-1820 panel parameters, BUG-1821 PDF text layer)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

from foamcad.drawing import pdf as PDF  # noqa: E402


def qt_like_pdf() -> bytes:
    """A one-page PDF laid out the way Qt writes it (one object per line group, classic xref, empty /Font)."""
    objects = {
        1: b"<<\n/Type /Catalog\n/Pages 2 0 R\n>>",
        2: b"<<\n/Type /Pages\n/Kids \n[\n3 0 R\n]\n/Count 1\n>>",
        3: b"<<\n/Type /Page\n/Parent 2 0 R\n/Contents 4 0 R\n/Resources 5 0 R\n/MediaBox [0 0 1191.000000 842.000000]\n>>",
        4: b"<<\n/Length 22\n>>\nstream\n0.06 0 0 -0.06 0 842 cm\nendstream",
        5: b"<<\n/ColorSpace <<\n/CSp /DeviceRGB\n>>\n/Font <<\n>>\n/XObject <<\n>>\n>>",
    }
    out = bytearray(b"%PDF-1.4\n%\xc3\xa2\n")
    offsets = {}
    for number, body in objects.items():
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % offsets[n] for n in sorted(offsets))
    out += b"trailer\n<<\n/Size 6 \n/Root 1 0 R\n>>\nstartxref\n%d \n%%%%EOF\n" % xref
    return bytes(out)


class TextLayerTests(unittest.TestCase):
    def write(self):
        handle = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
        handle.write(qt_like_pdf())
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return handle.name

    def test_text_layer_is_added_as_an_incremental_update(self):
        path = self.write()
        original = qt_like_pdf()
        added = PDF.add_text_layer(path, [(20, 20, "Total 20", 3.5), (30, 40, "a (b)", 3.0), (1, 1, "  ", 3.0)], (420, 297))
        self.assertEqual(added, 2)
        data = Path(path).read_bytes()
        self.assertTrue(data.startswith(original), "the original bytes are untouched")
        self.assertIn(b"3 Tr", data)
        self.assertEqual(PDF.extract_texts(data), ["Total 20", "a (b)"])
        self.assertTrue(data.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"/Prev", data)

    def test_the_updated_page_is_still_one_page(self):
        # W7-X22: the update writes page object 3 again; inspect_pdf counted 2 pages (drawing_gui_check)
        path = self.write()
        self.assertEqual(PDF.add_text_layer(path, [(20, 20, "Total 20", 3.5)], (420, 297)), 1)
        info = PDF.inspect_pdf(path)
        self.assertEqual((info["page_count"], info["pages_declared"]), (1, 1))

    def test_unknown_layout_is_left_alone(self):
        path = self.write()
        data = qt_like_pdf().replace(b"/Type /Page\n", b"/Type /Page ")
        Path(path).write_bytes(data)
        self.assertEqual(PDF.add_text_layer(path, [(1, 1, "x", 3.0)], (420, 297)), 0)
        self.assertEqual(Path(path).read_bytes(), data)


def qt_text_pdf(text="20") -> bytes:
    """A label drawn the way Qt 6 writes real text: Type0 Identity-H font, ToUnicode CMap, Flate content."""
    import zlib

    glyphs = b"".join(b"<%04X> Tj\n" % (i + 1) for i in range(len(text)))
    content = zlib.compress(b"q\nBT\n/F11 67 Tf 1 0 0 -1 0 0 Tm\n4 -92 Td " + glyphs + b"ET\nQ\n")
    cmap = (b"begincmap\n1 beginbfrange\n<0001> <%04X> [" % len(text)
            + b" ".join(b"<%04X>" % ord(c) for c in text) + b"]\nendbfrange\nendcmap\n")
    return (b"%PDF-1.4\n1 0 obj\n<< /Type /Page\n/Contents 4 0 R\n/Resources << /Font <<\n/F11 11 0 R\n>> >> >>\nendobj\n"
            b"4 0 obj\n<<\n/Length 5 0 R\n/Filter /FlateDecode\n>>\nstream\n" + content + b"endstream\nendobj\n"
            b"11 0 obj\n<< /Type /Font\n/Subtype /Type0\n/BaseFont /osifont-0-400\n/Encoding /Identity-H\n"
            b"/DescendantFonts [18 0 R]\n/ToUnicode 19 0 R>>\nendobj\n"
            b"18 0 obj\n<< /Type /Font\n/Subtype /CIDFontType2\n/CIDSystemInfo << /Registry (Adobe) >> >>\nendobj\n"
            b"19 0 obj\n<<\n/Length 20 0 R\n>>\nstream\n" + cmap + b"endstream\nendobj\n%%EOF\n")


class VisibleTextTests(unittest.TestCase):
    """BUG-1821: what a PDF really shows as text, so a check (and export_pdf) can tell real label text from outlines."""

    def test_qt_label_text_is_decoded_through_to_unicode(self):
        self.assertEqual(PDF.visible_texts(qt_text_pdf("20")), ["20"])
        self.assertEqual(PDF.visible_texts(qt_text_pdf("BREAK EDGES")), ["BREAK EDGES"])

    def test_outlines_only_have_no_text(self):
        self.assertEqual(PDF.visible_texts(qt_like_pdf()), [])

    def test_the_invisible_layer_is_not_visible_text(self):
        handle = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
        handle.write(qt_like_pdf())
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        self.assertEqual(PDF.add_text_layer(handle.name, [(20, 20, "Total 20", 3.5)], (420, 297)), 1)
        self.assertEqual(PDF.visible_texts(handle.name), [])  # render mode 3: searchable, not drawn
        self.assertEqual(PDF.visible_texts(PDF.build_pdf(100, 100, (), [(1, 1, "Note (a)", 3.0)])), ["Note (a)"])


class DrawnSourceTests(unittest.TestCase):
    """W7-X22: a dimension on the Tip of a drawn PartDesign Body measures the Body (drawing_gui_check: the default
    CAD.HOLE builds a Body, BUG-3023, and "Drilled.EdgeN" was refused as not drawn)."""

    class Obj:
        def __init__(self, name, type_id="Part::Feature", tip=None):
            self.Name, self.TypeId, self.Tip = name, type_id, tip

    def test_the_tip_resolves_to_its_body_and_others_are_refused(self):
        from foamcad.drawing import handlers as H  # noqa: PLC0415

        drilled, plate = self.Obj("Drilled", "PartDesign::Hole"), self.Obj("Plate")
        body = self.Obj("Body", "PartDesign::Body", tip=drilled)
        view = type("View", (), {"Name": "View", "Source": [body]})()
        self.assertIs(H._drawn_source(view, drilled), body)
        self.assertIs(H._drawn_source(view, body), body)
        with self.assertRaises(Exception) as ctx:
            H._drawn_source(view, plate)  # the Body's base feature: not the shape the view draws
        self.assertIn("Plate is not drawn in view View", str(ctx.exception))


class BasePanelParamsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import drawing_panels
        except ImportError as exc:  # the Gui package needs PySide only for the panels, not the pure helpers
            raise unittest.SkipTest(str(exc))
        cls.P = drawing_panels

    def test_assembly_is_passed_as_assembly_not_as_a_source(self):
        params = self.P.base_params({"direction": "front"}, "Assy", [], assembly="Machine")
        self.assertEqual(params["assembly"], "Machine")
        self.assertNotIn("source", params)

    def test_assembly_with_solids_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            self.P.base_params({"direction": "front"}, "Assy", ["Plate"], assembly="Machine")
        self.assertIn("Plate", str(caught.exception))

    def test_solids_keep_the_old_shape(self):
        params = self.P.base_params({"direction": "front"}, "Assy", ["Plate"])
        self.assertEqual(params["source"], ["Plate"])
        self.assertNotIn("assembly", params)


if __name__ == "__main__":
    unittest.main()
