# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-430/431: a workflow history from a newer FoamCAD is refused clearly and never overwritten."""
import json
import unittest
from types import SimpleNamespace

from foamcad.agent import persistence


class _Doc:
    def __init__(self, text):
        self.FoamCADWorkflow = text
        self.writes = 0

    def __setattr__(self, name, value):
        if name == "FoamCADWorkflow" and "FoamCADWorkflow" in self.__dict__:
            object.__setattr__(self, "writes", self.__dict__.get("writes", 0) + 1)
        object.__setattr__(self, name, value)


class TestSchemaVersion(unittest.TestCase):
    def test_newer_schema_is_distinguished_with_upgrade_guidance(self):
        with self.assertRaises(persistence.SchemaVersionError) as ctx:
            persistence.restore({"schema_version": 2})
        error = ctx.exception
        self.assertIsInstance(error, ValueError)  # existing callers keep working
        self.assertTrue(error.newer)
        self.assertEqual((error.found, error.supported), (2, 1))
        text = str(error).lower()
        self.assertIn("newer foamcad", text)
        self.assertIn("update foamcad", text)
        self.assertIn("unchanged", text)

    def test_malformed_schema_is_not_called_newer(self):
        for payload in ({}, {"schema_version": "two"}, {"schema_version": 0}, {"schema_version": None}):
            with self.assertRaises(persistence.SchemaVersionError) as ctx:
                persistence.restore(payload)
            self.assertFalse(ctx.exception.newer, payload)
            self.assertIn("malformed", str(ctx.exception).lower())

    def test_saving_over_a_newer_history_writes_nothing(self):
        text = json.dumps({"schema_version": 2, "graph": {}, "journal": []})
        doc = _Doc(text)
        facade = SimpleNamespace(document=doc, _graph=None, journal=None)
        self.assertEqual(persistence.save_to_document(facade), (None, None))
        self.assertEqual(doc.FoamCADWorkflow, text)
        self.assertEqual(doc.writes, 0)

    def test_newer_schema_reason_reads_without_restoring(self):
        doc = _Doc(json.dumps({"schema_version": 7}))
        self.assertIn("7", persistence.newer_schema_reason(doc))
        self.assertIsNone(persistence.newer_schema_reason(_Doc(json.dumps({"schema_version": 1}))))
        self.assertIsNone(persistence.newer_schema_reason(_Doc("")))


if __name__ == "__main__":
    unittest.main()
