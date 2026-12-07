# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2352: a GUI destructor that releases a Python object must hold the GIL.

Views, viewers and view providers are deleted from the Qt event loop (deferred delete), where the GUI thread does
not hold the GIL. `~View3DInventorViewer` dropped its `View3DInventorViewerPy` with a bare Py_DECREF; once the
in-canvas handle (`Gui/manipulator.py`, `view.getViewer()`) had created that wrapper, closing the document freed it
without a thread state and Python 3.14's `_Py_Dealloc` faulted (read of 0x348), an access violation swallowed by
`GUIApplication::notify` ("SEH exception (3221225477)"). Every destructor under `src/Gui` that calls Py_DECREF,
Py_XDECREF or Py_CLEAR takes `Base::PyGILStateLocker` first.
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
GUI = SRC / "Gui"
_DTOR = re.compile(r"\b(\w+(?:::\w+)*)::~(\w+)\s*\(\s*\)\s*(?:noexcept\s*)?\{")
_DECREF = re.compile(r"\bPy_(?:X?DECREF|CLEAR)\s*\(")


def unguarded_decrefs(text):
    """Names of destructors in C++ `text` that drop a Python reference before taking the GIL."""
    found = []
    for match in _DTOR.finditer(text):
        i, depth = match.end(), 1
        while depth and i < len(text):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        body = text[match.end():i]
        for decref in _DECREF.finditer(body):
            before = body[:decref.start()]
            if "PyGILStateLocker" not in before and "PyGILState_Ensure" not in before:
                found.append("%s::~%s" % (match.group(1), match.group(2)))
                break
    return found


class GuiDestructorGil(unittest.TestCase):
    def test_detector(self):
        bare = "Foo::~Foo()\n{\n    if (_py) {\n        Py_DECREF(_py);\n    }\n}\n"
        locked = "Foo::~Foo()\n{\n    if (_py) {\n        Base::PyGILStateLocker lock;\n        Py_DECREF(_py);\n    }\n}\n"
        self.assertEqual(unguarded_decrefs(bare), ["Foo::~Foo"])
        self.assertEqual(unguarded_decrefs(locked), [])

    def test_viewer_releases_its_wrapper_under_the_gil(self):
        text = (GUI / "View3DInventorViewer.cpp").read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("View3DInventorViewer::~View3DInventorViewer", unguarded_decrefs(text))

    def test_no_gui_destructor_drops_a_python_reference_without_the_gil(self):
        offenders = []
        for path in sorted(GUI.rglob("*.cpp")):
            for name in unguarded_decrefs(path.read_text(encoding="utf-8", errors="replace")):
                offenders.append("%s: %s" % (path.relative_to(SRC).as_posix(), name))
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
