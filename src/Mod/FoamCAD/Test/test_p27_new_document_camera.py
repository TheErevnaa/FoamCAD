"""BUG-3790: a sketch in a new document opened at a tiny zoom.

A document made by any path but File > New (MCP document_create, the New FoamCAD project command, an import)
kept the 4.14 mm start camera of a new view; File > New runs viewDefaultOrientation (100 mm by default). The
new-document check now gives such a view the same default; a framed camera is left alone.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import onboarding  # noqa: E402


class _Value:
    def __init__(self, value):
        self.value = value

    def getValue(self):  # noqa: N802 - Coin API
        return self.value


class _View:
    def __init__(self, position, height):
        self.camera = SimpleNamespace(position=_Value(_Value(position)), orientation=_Value(_Value((0, 0, 0, 1))),
                                      height=_Value(height))
        self.defaulted = 0

    def getCameraNode(self):  # noqa: N802 - FoamCAD API
        return self.camera

    def viewDefaultOrientation(self):  # noqa: N802 - FoamCAD API
        self.defaulted += 1


class NewDocumentCamera(unittest.TestCase):
    def test_the_start_camera_gets_the_default(self):
        view = _View((0.0, 0.0, 1.0), 4.1421356)
        self.assertTrue(onboarding.scale_start_camera(view))
        self.assertEqual(view.defaulted, 1)

    def test_a_framed_camera_is_kept(self):
        view = _View((10.0, -5.0, 300.0), 100.0)
        self.assertFalse(onboarding.scale_start_camera(view))
        self.assertEqual(view.defaulted, 0)

    def test_no_view_is_no_change(self):
        self.assertFalse(onboarding.scale_start_camera(None))

    def test_the_new_document_check_calls_it(self):
        text = (Path(__file__).resolve().parents[1] / "Gui" / "onboarding.py").read_text(encoding="utf-8")
        body = text[text.index("def _check("):text.index("_OBSERVER = []")]
        self.assertIn("scale_start_camera(", body)


if __name__ == "__main__":
    unittest.main()
