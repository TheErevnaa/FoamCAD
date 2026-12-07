# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X7: per-tool FAILs and invalid typed values refused with a reason (plain CPython).

BUG-3317 Missing References takes the keyboard focus so one Esc closes it; BUG-3318/3321 a junk import is refused
with a reason naming the format; BUG-3319 a non-picture underlay is refused; BUG-3333 a rollback with nothing behind
the bar says so; BUG-3363 Working Plane reports what it did with the selection; BUG-3394 an export to a drive that
does not exist is an INVALID_INPUT path refusal; BUG-3423 a blank checkpoint label is refused.
"""

import ast
import os
import string
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from foamcad.agent import workflow  # noqa: E402
from foamcad.cad import reference_image as ri  # noqa: E402
from foamcad.drawing import handlers as drawing  # noqa: E402
from foamcad.facade.params import INVALID_INPUT  # noqa: E402
from foamcad.prep import handlers as prep  # noqa: E402
from Gui import drafting_panels  # noqa: E402


def _source(*parts):
    return HERE.parent.joinpath(*parts).read_text(encoding="utf-8")


def _function(source, name):
    """The source of the top-level function *name*, compiled on its own (its module needs FoamCADGui)."""
    tree = ast.parse(source)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    space = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), name, "exec"), space)  # noqa: S102
    return space[name]


class PictureKind(unittest.TestCase):
    """BUG-3319: the underlay reads the file's start, not its name."""

    def test_known_pictures(self):
        self.assertEqual(ri.picture_kind(b"\x89PNG\r\n\x1a\n" + b"\0" * 8), "PNG")
        self.assertEqual(ri.picture_kind(b"\xff\xd8\xff\xe0" + b"\0" * 8), "JPEG")
        self.assertEqual(ri.picture_kind(b"GIF89a" + b"\0" * 8), "GIF")
        self.assertEqual(ri.picture_kind(b"BM" + b"\0" * 12), "BMP")
        self.assertIsNotNone(ri.picture_kind(b"<?xml version='1.0'?>\n<svg xmlns='x'></svg>"))
        self.assertIsNotNone(ri.picture_kind(b"RIFF\0\0\0\0WEBPVP8 "))

    def test_text_is_not_a_picture(self):
        self.assertIsNone(ri.picture_kind(b"this is not a picture\n" * 4))
        self.assertIsNone(ri.picture_kind(b""))
        self.assertIsNone(ri.picture_kind(b"<?xml version='1.0'?><root/>"))
        self.assertIn("is not a picture file", ri.NOT_A_PICTURE)

    def test_the_gui_checks_before_the_panel(self):
        body = _source("Gui", "commands.py")
        start = body.index("class ReferenceImage")
        block = body[start:body.index("underlay_panel", start)]
        self.assertIn("picture_kind", block)
        self.assertIn("NOT_A_PICTURE", block)


class ImportRefusals(unittest.TestCase):
    """BUG-3318/3321: the refusal names the format and says nothing was imported."""

    def test_format_name(self):
        self.assertEqual(prep._format_name("DOC.IMPORT.IGES"), "a IGES file")
        self.assertEqual(prep._format_name("DOC.IMPORT.BREP"), "a BREP file")

    def test_empty_body(self):
        class Shape:
            def __init__(self, null, vertexes):
                self._null, self.Vertexes = null, vertexes

            def isNull(self):  # noqa: N802 - FreeCAD API
                return self._null

        class Obj:
            def __init__(self, shape):
                self.Shape = shape

        self.assertTrue(prep._empty_body(object()))
        self.assertTrue(prep._empty_body(Obj(Shape(True, [1]))))
        self.assertTrue(prep._empty_body(Obj(Shape(False, []))))
        self.assertFalse(prep._empty_body(Obj(Shape(False, [1, 2]))))

    def test_import_messages(self):
        body = _source("foamcad", "prep", "handlers.py")
        self.assertIn("holds no readable geometry", body)
        self.assertIn("could not be read as", body)


class OutputFolder(unittest.TestCase):
    """BUG-3394: a folder that cannot be made is an INVALID_INPUT refusal of the path."""

    def test_missing_drive(self):
        if os.name != "nt":
            self.skipTest("drive letters are Windows-only")
        free = next((c for c in reversed(string.ascii_uppercase) if not os.path.exists(c + ":\\")), None)
        if free is None:
            self.skipTest("every drive letter is in use")
        with self.assertRaises(Exception) as caught:
            drawing.output_folder("DRAWING.EXPORT.PDF", free + ":\\nowhere\\sheet.pdf")
        self.assertEqual(getattr(caught.exception, "error_code", None), INVALID_INPUT)
        self.assertIn("cannot be made", str(caught.exception))
        self.assertIn("DRAWING.EXPORT.PDF: path", str(caught.exception))

    def test_existing_folder(self):
        self.assertEqual(drawing.output_folder("X", str(HERE / "sheet.pdf")), str(HERE))

    def test_every_export_uses_it(self):
        self.assertIn("HD.output_folder(", _source("foamcad", "drawing", "export_ext.py"))
        self.assertIn("HD.output_folder(OP_DXF", _source("foamcad", "drawing", "assembly_handlers.py"))
        self.assertIn("output_folder(OP_PDF", _source("foamcad", "drawing", "handlers.py"))


class CheckpointLabel(unittest.TestCase):
    """BUG-3423: a blank or non-text label is refused before anything is written."""

    def test_blank_refused(self):
        for label in ("", "   ", None, 3):
            with self.assertRaises(ValueError) as caught:
                workflow.WorkflowService.checkpoint(object(), label)
            self.assertIn("label must name the checkpoint", str(caught.exception))


class RollbackMessage(unittest.TestCase):
    """BUG-3333: the GUI does not say "rolled back" when nothing is behind the bar."""

    def setUp(self):
        self.held = _function(_source("Gui", "commands_history.py"), "rollback_held")

    def result(self, payload):
        artifact = type("A", (), {"kind": "rollback", "payload": payload})()
        return type("R", (), {"artifacts": [artifact]})()

    def test_held(self):
        self.assertTrue(self.held(self.result({"held": ["Cut"]})))
        self.assertTrue(self.held(self.result({"held": [], "body": "Body"})))
        self.assertFalse(self.held(self.result({"held": []})))
        self.assertTrue(self.held(type("R", (), {"artifacts": []})()))

    def test_kernel_warns(self):
        body = _source("foamcad", "cad", "history.py")
        self.assertIn("Roll Forward has nothing to do", body)


class WorkingPlane(unittest.TestCase):
    """BUG-3363: Working Plane with a selection reports aligned or not, instead of ending silently."""

    def test_messages(self):
        failed = drafting_panels.working_plane_message(False)
        self.assertIn("cannot define a plane", failed)
        self.assertIn("nothing changed", failed)
        done = drafting_panels.working_plane_message(True, (0, 0, 1), (0, 0, 12.5))
        self.assertIn("normal 0, 0, 1", done)
        self.assertIn("through 0, 0, 12.5 mm", done)

    def test_installed(self):
        body = _source("Gui", "commands_drafting.py")
        install = body[body.index("def install_draft_helpers"):]
        self.assertIn("report_working_plane()", install[:install.index("\ndef ")])
        self.assertIn("_foamcad_reported", body)


class MissingReferencesFocus(unittest.TestCase):
    """BUG-3317: the dialog is activated and a child takes the focus, so Esc reaches it, not the ribbon."""

    def test_show_activates(self):
        body = _source("Gui", "pack_and_go_dialog.py")
        show = body[body.index("def _show"):]
        self.assertIn("_take_focus(dialog)", show[:show.index("\ndef ")])
        self.assertIn("singleShot(delay", show[:show.index("\ndef ")])
        take = body[body.index("def _take_focus"):]
        take = take[:take.index("\ndef ")]
        self.assertIn("activateWindow()", take)
        self.assertIn("setFocus", take)
        self.assertIn("is not dialog.parentWidget()", take)  # never pulled back from another window


if __name__ == "__main__":
    unittest.main()
