# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4433: the Python console's call tips must not probe an attribute of a deleted document object.

Typing "v." in the console runs ``Gui::CallTipsList::extractTips`` on ``v``. For a document object it asks
``hasAttr("__fc_template__")``. When ``v`` names a deleted object every attribute read raises ReferenceError, and
Python 3.13's PyObject_HasAttrString prints it as "Exception ignored in PyObject_HasAttrString()" (R25 saw two,
attributed to ``Gui/input_tools._type`` only because QTest was on the Python stack). The probe must be skipped for
an invalid object; the type then supplies the tips, as it does when the probe answers no.

The live reproduction is ``Test/p27s11c_r10_calltips_check.py`` (red on the unfixed build, green after it).
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _layout import source_dir  # noqa: E402

CALLTIPS = source_dir() / "Gui" / "CallTips.cpp"


class CallTipsDeletedObjectTests(unittest.TestCase):
    def setUp(self):
        if not CALLTIPS.is_file():
            self.skipTest("C++ sources not present: %s" % CALLTIPS)
        self.text = CALLTIPS.read_text(encoding="utf-8")

    def test_template_probe_is_guarded_by_object_validity(self):
        probes = [m.start() for m in re.finditer(r'hasAttr\("__fc_template__"\)', self.text)]
        self.assertEqual(len(probes), 1, "one __fc_template__ probe expected in CallTips.cpp")
        condition = self.text[self.text.rfind("if (", 0, probes[0]):probes[0]]
        self.assertRegex(condition, r"!\s*static_cast<Base::PyObjectBase\s*\*>\(obj\.ptr\(\)\)->isValid\(\)\s*\|\|",
                         "the probe must be short-circuited for a deleted (invalid) object")

    def test_probe_sits_in_the_document_object_branch(self):
        branch = self.text.find("PyObject_IsSubclass(type.ptr(), typedoc) == 1")
        probe = self.text.find('hasAttr("__fc_template__")')
        self.assertTrue(0 <= branch < probe, "the guarded probe belongs to the DocumentObjectPy branch")


if __name__ == "__main__":
    unittest.main()
