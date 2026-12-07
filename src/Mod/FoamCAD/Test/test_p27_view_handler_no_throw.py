# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3911 root: a view method's C++ exception must not leave the PyCFunction Python calls.

``View3DInventorPy::method_varargs_ext_handler`` (and the viewer's twin) is installed as the
``ml_meth`` of every varargs view method. It turned a Base::Exception into ``throw
Py::RuntimeError(e.what())``: the C++ exception unwound through the interpreter's C frames with the
Python error still set, Qt's notify() swallowed it, and the next Python call on the GUI thread, the
application event filter's ``event.type()``, failed with SystemError caused by ``RuntimeError: Unknown
file exception happened``. That text is SoFCOffscreenRenderer's default FileException (``saveImage``
could not open its file; ``setMessage`` did not reach ``what()``). The handlers now set the error and
return nullptr.
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
HANDLERS = (SRC / "Gui" / "View3DPy.cpp", SRC / "Gui" / "View3DViewerPy.cpp")
RENDERER = SRC / "Gui" / "SoFCOffscreenRenderer.cpp"


def _body(text, name):
    start = text.index(name + "::method_varargs_ext_handler(")
    open_at = text.index("{", start)
    depth = 0
    for i in range(open_at, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[open_at:i + 1]
    raise AssertionError("unterminated body")


class ViewHandlerNoThrow(unittest.TestCase):
    def setUp(self):
        if not all(p.exists() for p in HANDLERS + (RENDERER,)):
            self.skipTest("Gui sources are not in this tree")

    def test_handlers_set_the_error_and_return_null(self):
        for path, cls in zip(HANDLERS, ("View3DInventorPy", "View3DInventorViewerPy")):
            body = _body(path.read_text(encoding="utf-8"), cls)
            with self.subTest(cls=cls):
                self.assertNotRegex(body, r"\bthrow\b")
                self.assertIn("catch (const Py::Exception&)", body)
                self.assertIn("catch (...)", body)
                self.assertIn("PyErr_SetString(PyExc_RuntimeError", body)
                self.assertTrue(body.rstrip("}\r\n ").endswith("return nullptr;"))

    def test_image_open_failure_keeps_its_message(self):
        text = RENDERER.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"Base::FileException\s+\w+\s*;", text))


if __name__ == "__main__":
    unittest.main()
