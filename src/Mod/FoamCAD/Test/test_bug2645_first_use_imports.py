# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2645, plain CPython: what a tool session first imports inside its turns is warmed at startup instead.

PERF r11 (b8, an audit hook on the GUI thread): the first Create Enclosure card imported
foamcad.cfd.enclosure_templates, Gui.unit_override and foamcad.cad.pick_anchor inside its open turn, 3750.5 ms in
FileLoader.get_data on a 97 % busy disk (r10 h3: 5150.7 ms). `import_warmup.warm_first_use` imports
FIRST_USE_MODULES in idle slices after startup; these modules must be in it, and must stay cheap to import there:
no Qt, no FoamApp, no Part at import time.
"""
import os
import subprocess
import sys
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import import_warmup  # noqa: E402

TOOL_SESSION = ("foamcad.replica.sliced_snapshot", "Gui.model_state", "foamcad.facade.footprint",
                "foamcad.agent.macro", "Gui.viewprovider", "foamcad.cfd.enclosure_templates", "Gui.unit_override",
                "foamcad.cad.pick_anchor")


class FirstUseImportTests(unittest.TestCase):
    def test_the_tool_session_modules_are_warmed_at_startup(self):
        self.assertEqual([m for m in TOOL_SESSION if m not in import_warmup.FIRST_USE_MODULES], [])

    def test_they_import_without_qt_or_the_application(self):
        code = ("import sys; sys.path.insert(0, %r)\n"
                "for name in %r: __import__(name)\n"
                "print(sorted(m for m in ('PySide6', 'PySide', 'FreeCAD', 'FoamApp', 'FreeCADGui', 'FoamGui', 'Part')"
                " if m in sys.modules))" % (_MODULE, TOOL_SESSION))
        out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
