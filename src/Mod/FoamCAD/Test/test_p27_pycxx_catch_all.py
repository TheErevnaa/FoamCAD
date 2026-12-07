# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4011: no PyCXX method or slot handler lets a non-Python C++ exception reach CPython.

Every handler PyCXX installs as a PyCFunction or type slot caught only Py::BaseException, so a
Base::Exception or std::exception unwound through the interpreter's C frames (the BUG-3911
mechanism, fixed for the View3D handlers only). Each such catch is now followed by
``catch( ... )`` that calls ``Py::setPythonErrorFromCxxException()`` and returns the same error
value, and Base installs the hook that maps Base::Exception to its Python type.

Runtime proof after the build: FoamCADCmd Test/p27_bug4011_cxx_exception_check.py
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
PYCXX = SRC / "3rdParty" / "PyCXX" / "CXX" / "Python3"
HANDLER_FILES = ("cxx_extensions.cxx", "ExtensionType.hxx", "ExtensionOldType.hxx")
BS = "\\\\"
CATCH = re.compile(
    r"catch\( (?:Py::)?BaseException & \)[ \t]*" + BS + r"?\r?\n"
    r"[ \t]*\{[^\n]*\n[ \t]*return (?P<r>[^;]+);[^\n]*\n[ \t]*\}[^\n]*\n"
    r"(?P<next>(?:[^\n]*\n){4})")


class PyCxxCatchAll(unittest.TestCase):
    def setUp(self):
        if not PYCXX.exists():
            self.skipTest("PyCXX sources are not in this tree")

    def test_every_handler_catches_everything(self):
        total = 0
        for name in HANDLER_FILES:
            text = (PYCXX / name).read_text(encoding="utf-8")
            plain = text.count("catch( BaseException & )") + text.count("catch( Py::BaseException & )")
            matches = list(CATCH.finditer(text))
            with self.subTest(file=name):
                self.assertEqual(len(matches), plain)
                for m in matches:
                    nxt = m.group("next")
                    self.assertIn("catch( ... )", nxt)
                    self.assertIn("Py::setPythonErrorFromCxxException();", nxt)
                    self.assertIn("return %s;" % m.group("r"), nxt)
            total += plain
        self.assertGreaterEqual(total, 37)

    def test_translation_is_declared_and_defined(self):
        header = (PYCXX / "Exception.hxx").read_text(encoding="utf-8")
        self.assertIn("PYCXX_EXPORT void setPythonErrorFromCxxException();", header)
        self.assertIn("PYCXX_EXPORT void setCxxExceptionHook( cxx_exception_hook_t hook );", header)
        body = (PYCXX / "cxx_extensions.cxx").read_text(encoding="utf-8")
        start = body.index("void setPythonErrorFromCxxException()")
        fn = body[start:body.index("\n}", start)]
        self.assertIn("throw;", fn)
        self.assertIn("catch( const std::exception &e )", fn)
        self.assertIn("catch( ... )", fn)

    def test_base_installs_the_hook(self):
        text = (SRC / "Base" / "Exception.cpp").read_text(encoding="utf-8")
        self.assertIn("Py::setCxxExceptionHook(&setPyErrorFromCxxException)", text)
        start = text.index("bool setPyErrorFromCxxException()")
        fn = text[start:text.index("\n}", start)]
        self.assertLess(fn.index("catch (const Base::Exception& e)"), fn.index("catch (const std::exception& e)"))
        self.assertIn("e.setPyException();", fn)


if __name__ == "__main__":
    unittest.main()
