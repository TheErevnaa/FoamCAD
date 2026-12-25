# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-20-3, F-20-4 (plain CPython, FoamCAD faked): temporary displays over each other. The core's part, what a
file gets and how a user's change is merged, is in p38_saved_values_check.py."""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import patch_modules  # noqa: E402

import Gui  # noqa: E402,F401 - package imported once, outside the patched modules


class TempDisplay(unittest.TestCase):
    def setUp(self):
        app = types.ModuleType("FoamApp")
        app.saved = {}
        app.setSavedValue = lambda holder, name, value: app.saved.update({name: value})
        app.clearSavedValue = lambda holder, name: app.saved.pop(name, None)
        app.mergedValue = lambda holder, name, live, own, shown: own if live == shown else live
        patch_modules({"FoamApp": app}).start()
        self.addCleanup(patch.stopall)
        sys.modules.pop("Gui.temp_display", None)
        self.td = importlib.import_module("Gui.temp_display")
        self.addCleanup(sys.modules.pop, "Gui.temp_display", None)
        self.saved = app.saved
        self.view = types.SimpleNamespace(Object=object(), Transparency=0, PropertiesList=["Transparency"])

    def show(self, owner, name, value):
        with self.td.writing(owner, self.view, name):
            setattr(self.view, name, value)

    def test_the_file_gets_the_value_from_before_and_the_view_gets_it_back(self):
        self.show("a", "Transparency", 80)
        self.assertEqual((self.view.Transparency, self.saved), (80, {"Transparency": 0}))
        self.td.put_back("a", self.view)
        self.assertEqual((self.view.Transparency, self.saved), (0, {}))

    def test_a_value_the_user_sets_meanwhile_stays(self):
        self.show("a", "Transparency", 80)
        self.view.Transparency = 30
        self.show("b", "Transparency", 50)
        self.assertEqual(self.saved["Transparency"], 30)
        self.td.put_back("b", self.view)
        self.td.put_back("a", self.view)
        self.assertEqual(self.view.Transparency, 30)

    def test_two_links_that_pass_the_look_on_to_one_source(self):
        """A link's view writes the look of its source: that one is held, once, and comes back."""
        source = types.SimpleNamespace(ViewObject=self.view)

        class Link:
            PropertiesList = ["Visibility"]
            Object = types.SimpleNamespace(getLinkedObject=lambda _recursive: source)
            Transparency = property(lambda _self: self.view.Transparency,
                                    lambda _self, value: setattr(self.view, "Transparency", value))

        one, two = Link(), Link()
        for link in (one, two):
            with self.td.writing("a", link, "Transparency"):
                link.Transparency = 85
        self.assertEqual((self.view.Transparency, self.saved), (85, {"Transparency": 0}))
        for link in (one, two):
            self.td.put_back("a", link)
        self.assertEqual((self.view.Transparency, self.saved), (0, {}))

    def test_two_displays_on_one_value(self):
        for first, second in (("a", "b"), ("b", "a")):
            with self.subTest(ends_first=first):
                self.view.Transparency = 0
                self.show("a", "Transparency", 80)
                self.show("b", "Transparency", 50)
                self.assertEqual(self.saved["Transparency"], 0)
                self.td.put_back(first, self.view)
                self.assertEqual(self.saved.get("Transparency", self.view.Transparency), 0)
                self.td.put_back(second, self.view)
                self.assertEqual((self.view.Transparency, self.saved), (0, {}))

    def test_a_display_that_writes_again_keeps_the_first_value(self):
        for value in (10, 20, 30):
            self.show("a", "Transparency", value)
        self.assertEqual(self.saved["Transparency"], 0)

    def test_a_closed_document_is_forgotten(self):
        self.show("a", "Transparency", 80)
        self.view.Object = None
        self.td.hold("a", types.SimpleNamespace(Object=object(), PropertiesList=[]), {})
        self.assertNotIn(id(self.view), self.td._HELD)


if __name__ == "__main__":
    unittest.main()
