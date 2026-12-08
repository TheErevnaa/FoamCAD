# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4614 (plain CPython, FoamCAD faked): the modeless Appearance form after its document closed.

Open Appearance on a body and preview 40 % transparency, close the document while the form is open, create another
document and press Escape: the form put ShapeColor back on the deleted view provider (a handled ReferenceError and a
crash report). The form now knows its document; once that document is not the open one of its name, the preview,
the cancel and OK touch no view, and OK applies nothing and says so."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_display_commands as base  # noqa: E402

display = base.display
setUpModule, tearDownModule = base.setUpModule, base.tearDownModule


class _DeadView:
    """A view provider of a closed document: any write raises, as FoamCAD's ReferenceError does."""

    def __init__(self):
        object.__setattr__(self, "ShapeColor", (1.0, 0.0, 0.0))
        object.__setattr__(self, "Transparency", 0)
        object.__setattr__(self, "dead", False)
        object.__setattr__(self, "writes", [])

    def __setattr__(self, name, value):
        if self.dead:
            raise ReferenceError("Cannot access attribute '%s' of deleted object" % name)
        self.writes.append(name)
        object.__setattr__(self, name, value)


class AppearanceAfterClose(unittest.TestCase):
    def setUp(self):
        self.doc = types.SimpleNamespace(Name="Unnamed")
        self.body = base._Obj("Body")
        self.body.Document = self.doc
        self.body.ViewObject = _DeadView()
        self.open = {"Unnamed": self.doc}
        self.warned = []

    def run_form(self, answer):
        def ask(color, transparency, preview=None, then=None):
            preview("#0000ff", 40)  # previewed while the document is open
            self.body.ViewObject.dead = True  # the document closes ...
            self.open["Unnamed"] = types.SimpleNamespace(Name="Unnamed")  # ... and a new one takes its name
            preview("#00ff00", 50)  # a later change on the stale form
            then(answer)  # Escape (None) or OK

        with base._Env(self.body) as env, patch.object(display, "_ask_appearance", ask), \
                patch.object(display, "_open_document", side_effect=self.open.get), \
                patch.object(display, "user_warning", self.warned.append):
            display.Appearance().Activated()
        return env

    def test_escape_after_the_document_closed_touches_no_view(self):
        env = self.run_form(None)  # raised ReferenceError before the fix
        self.assertEqual(env.invoked, [])
        self.assertEqual(self.warned, [])

    def test_ok_after_the_document_closed_applies_nothing_and_says_so(self):
        env = self.run_form(("#0000ff", 40))
        self.assertEqual(env.invoked, [])
        self.assertEqual(len(self.warned), 1)
        self.assertIn("closed", self.warned[0])

    def test_the_open_document_still_previews_restores_and_applies(self):
        def ask(color, transparency, preview=None, then=None):
            preview("#0000ff", 40)
            self.assertEqual(self.body.ViewObject.Transparency, 40)
            then(("#0000ff", 40))

        with base._Env(self.body) as env, patch.object(display, "_ask_appearance", ask), \
                patch.object(display, "_open_document", side_effect=self.open.get):
            display.Appearance().Activated()
        self.assertEqual((self.body.ViewObject.ShapeColor, self.body.ViewObject.Transparency), ((1.0, 0.0, 0.0), 0))
        self.assertEqual(env.invoked, [("CAD.APPEARANCE.SET",
                                        {"objects": ["Body"], "color": "#0000ff", "transparency": 40})])


if __name__ == "__main__":
    unittest.main()
