# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4487: the airliner's 71.5 MB escaped FoamCADWorkflow attribute held the open's <header> slice 861 ms in the
XML scanner (ERE-3 native samples: Xerces attribute scan and entity refs ~72 %, toStdString ~20 %). A PropertyString
of 1 MiB or more is now saved as its own archive file (<String file="..."/>) and read in the open's file stage; a
smaller value, an XML-forced writer (Content, clipboard dumps) and old files keep the value attribute.

The C++ needs a build; Test/p27s11j_large_string_check.py is the round trip (FoamCADCmd). This checks the source
keeps the rules. Plain CPython; skipped where the C++ sources are not next to the module (build tree)."""
import pathlib
import re
import unittest

APP = pathlib.Path(__file__).resolve().parents[3] / "App"


def text(name):
    path = APP / name
    if not path.is_file():
        raise unittest.SkipTest("C++ source not found at %s (build tree)" % path)
    return path.read_text(encoding="utf-8")


def body(source, signature):
    start = source.index(signature)
    end = re.compile(r"\n}\n").search(source, start)
    return source[start:end.end()]


class LargeStringFile(unittest.TestCase):
    def test_save_externalises_only_large_values_outside_forced_xml(self):
        save = body(text("PropertyStandard.cpp"), "void PropertyString::Save(Base::Writer& writer) const")
        rule = save.index("!exported && !writer.isForceXML() && _cValue.size() >= ExternalBytes")
        self.assertLess(rule, save.index("encodeAttribute(_cValue)"))
        self.assertIn("writer.addFile(", save[rule:])
        self.assertIn("ExternalBytes = 1024 * 1024", text("PropertyStandard.h"))

    def test_file_holds_the_raw_bytes_and_restores_them(self):
        src = text("PropertyStandard.cpp")
        self.assertIn("writer.Stream().write(_cValue.data()", body(src, "void PropertyString::SaveDocFile("))
        restore_file = body(src, "void PropertyString::RestoreDocFile(")
        self.assertIn("_cValue = std::move(value);", restore_file)
        restore = body(src, "void PropertyString::Restore(Base::XMLReader& reader)")
        has_file = restore.index('reader.hasAttribute("file")')
        self.assertLess(has_file, restore.index('getAttribute<const char*>("value")'))  # old files: attribute path
        self.assertIn("reader.addFile(file.c_str(), this);", restore[has_file:])


if __name__ == "__main__":
    unittest.main()
