# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3703: Make Drawing opens the new sheet in its tab (it stayed closed until the tree item was double-clicked,
which also added an 'Edit' undo step). Plain CPython with stubs."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _module_stubs import ModuleStubs  # noqa: E402
import foamcad.cad  # noqa: E402,F401 - loads foamcad.drawing in the order the app does

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import drawing_panels_ext  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class MakeDrawingOpens(unittest.TestCase):
    def test_made_sheet_is_shown(self):
        shown = []
        page = types.SimpleNamespace(Name="Sheet", ViewObject=types.SimpleNamespace(show=lambda: shown.append(1)))
        document = types.SimpleNamespace(getObject=lambda name: page if name == "Sheet" else None)
        result = types.SimpleNamespace(artifacts=[types.SimpleNamespace(kind="other", payload={}),
                                                  types.SimpleNamespace(kind="drawing_make",
                                                                        payload={"sheet": "Sheet"})])
        self.assertEqual(drawing_panels_ext.show_made_sheet(document, result), "Sheet")
        self.assertEqual(shown, [1])

    def test_no_sheet_no_call(self):
        document = types.SimpleNamespace(getObject=lambda _name: None)
        self.assertIsNone(drawing_panels_ext.show_made_sheet(document, types.SimpleNamespace(artifacts=())))

    def test_done_calls_it(self):
        with open(drawing_panels_ext.__file__, encoding="utf-8") as handle:
            source = handle.read()
        done = source[source.index("        def done(result):"):]
        self.assertIn("show_made_sheet(document, result)", done[:done.index("select_drawing_tab()")])


if __name__ == "__main__":
    unittest.main()
