# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2308: geometry_export_step can export one named body into a named file. Plain CPython, fake document."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import handoff  # noqa: E402
from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402


class Shape:
    Solids = [object()]

    def isNull(self):
        return False


class Obj:
    def __init__(self, name):
        self.Name, self.Label, self.Shape, self.InList, self.OutList = name, name, Shape(), [], []


class Doc:
    Name = "D"

    def __init__(self, *names):
        self.Objects = [Obj(n) for n in names]


class Names(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self._saved = handoff.export_step
        handoff.export_step = lambda objects, directory, **kw: self.calls.append(([o.Name for o in objects], kw))
        self.addCleanup(setattr, handoff, "export_step", self._saved)

    def test_default_exports_every_solid_body(self):
        handoff.export_document_step(Doc("A", "B"), "C:/out")
        self.assertEqual(self.calls[0][0], ["A", "B"])

    def test_named_bodies_only_and_a_file_name(self):
        handoff.export_document_step(Doc("A", "B"), "C:/out", "r1", ["B"], "lever.step")
        self.assertEqual(self.calls[0][0], ["B"])
        self.assertEqual(self.calls[0][1]["filename"], "lever.step")

    def test_unknown_name_and_bad_file_name_are_refused(self):
        with self.assertRaises(CadApiError) as ctx:
            handoff.export_document_step(Doc("A"), "C:/out", "", ["Nope"])
        self.assertIn("Nope", str(ctx.exception))
        with self.assertRaises(CadApiError):
            handoff.export_document_step(Doc("A"), "C:/out", "", None, "../x.step")
        self.assertEqual(self.calls, [])

    def test_the_tool_schema_offers_them_and_only_directory_is_required(self):
        row = next(r for r in mcp.TOOLS if r[0] == "geometry_export_step")
        self.assertTrue({"directory", "objects", "filename"} <= set(row[2]))
        self.assertEqual(tuple(row[3]), ("directory",))


if __name__ == "__main__":
    unittest.main()
