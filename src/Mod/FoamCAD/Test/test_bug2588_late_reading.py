# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2588: a read-only tool's late answer is dropped when its document closed, even if a new document of the
same name is open by then (List Relations on one "Blk" reopened Inspect on the next "Blk").

Pure Python: ``reading_wanted`` is read from the source and run against stand-in documents.
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

_SOURCE = Path(__file__).resolve().parents[1] / "Gui" / "commands_surface.py"


def _function(name):
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    module = ast.Module(body=[fn], type_ignores=[])
    namespace = {}
    exec(compile(module, str(_SOURCE), "exec"), namespace)
    return namespace[name]


def _reading_wanted():
    return _function("reading_wanted")


class _Doc:
    def __init__(self, name):
        self.Name = name


class LateReadingNeedsTheSameDocument(unittest.TestCase):
    def test_a_new_document_with_the_same_name_does_not_take_the_answer(self):
        wanted = _reading_wanted()
        asked, reopened = _Doc("Blk"), _Doc("Blk")
        self.assertFalse(wanted(asked, {"Blk": reopened}))

    def test_the_document_still_open_takes_the_answer(self):
        wanted = _reading_wanted()
        asked = _Doc("Blk")
        self.assertTrue(wanted(asked, {"Blk": asked, "Other": _Doc("Other")}))

    def test_a_closed_document_does_not_take_the_answer(self):
        self.assertFalse(_reading_wanted()(_Doc("Blk"), {}))

    def test_asked_with_no_document_shows_the_answer(self):
        self.assertTrue(_reading_wanted()(None, {}))


class _Status:
    def __init__(self, value):
        self.value = value


class _Result:
    def __init__(self, status):
        self.status = status


class CancelledReadingIsNotShown(unittest.TestCase):
    """open-190 G-N7: closing the document cancels a reading still in its worker; that cancel reached the tool
    while the document was still listed, and Inspect opened on a cancelled answer."""

    def test_a_cancelled_reading_is_not_shown(self):
        cancelled = _function("reading_cancelled")
        self.assertTrue(cancelled(_Result(_Status("CANCELLED"))))   # LifecycleState.CANCELLED
        self.assertTrue(cancelled(_Result("cancelled")))

    def test_a_finished_or_refused_reading_is_shown(self):
        cancelled = _function("reading_cancelled")
        self.assertFalse(cancelled(_Result(_Status("COMMITTED"))))
        self.assertFalse(cancelled(_Result(_Status("REJECTED"))))
        self.assertFalse(cancelled(object()))

    def test_done_checks_it_before_showing(self):
        source = _SOURCE.read_text(encoding="utf-8")
        self.assertIn("if reading_cancelled(result) or not reading_wanted(", source)


if __name__ == "__main__":
    unittest.main()
