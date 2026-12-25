# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2208: an unchanged workflow property is not rewritten on save. Plain CPython."""

import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.agent import persistence  # noqa: E402


class _Doc:
    def __init__(self):
        self.writes = []
        object.__setattr__(self, persistence.PROPERTY, "")

    def __setattr__(self, key, value):
        if key == persistence.PROPERTY:
            self.writes.append(value)
        object.__setattr__(self, key, value)

    def addProperty(self, *a):
        pass

    def setPropertyStatus(self, *a):
        pass


class SaveSkipTests(unittest.TestCase):
    def test_identical_text_is_not_rewritten(self):
        doc = _Doc()
        facade = types.SimpleNamespace(document=doc, _regions=None)
        with mock.patch.object(persistence, "snapshot", return_value={"schema_version": 1, "recipes": {}}):
            text, payload = persistence.save_to_document(facade, {})
            self.assertEqual(len(doc.writes), 1)
            persistence.save_to_document(facade, {}, previous=payload, current=text)
            self.assertEqual(len(doc.writes), 1)
            persistence.save_to_document(facade, {}, previous=payload, current="other")
            self.assertEqual(len(doc.writes), 2)


class PreviousFieldsTests(unittest.TestCase):
    """q19 native remainder: a save reads the old property without building its graph and journal."""

    PAYLOAD = {"checkpoint_folder": "C:/x", "document_id": "d", "execution": {"a": [1, 2]},
               "graph": {"items": {"revisions": [{"rev_id": "r%d" % i, "x": {"y": [i]}} for i in range(50)]}},
               "journal": [{"entry_id": "e%d" % i} for i in range(50)],
               "recipes": {"r": {"steps": [{"text": '"graph": {"journal": [}', "n": 1.5}]}},
               "schema_version": 1, "workflow_version": 4}

    def _expected(self, payload):
        return {k: v for k, v in payload.items() if k not in ("graph", "journal")}

    def test_same_fields_as_a_full_parse_without_graph_and_journal(self):
        from foamcad.agent import workflow
        import json
        for text in (persistence._dumps(self.PAYLOAD), json.dumps(self.PAYLOAD, indent=2),
                     " \n" + json.dumps(dict(reversed(list(self.PAYLOAD.items())))) + "\n "):
            self.assertEqual(workflow._previous_fields(text), self._expected(self.PAYLOAD))
        self.assertEqual(workflow._previous_fields(""), {})
        self.assertEqual(workflow._previous_fields("{}"), {})

    def test_until_graph_reads_only_the_fields_before_the_graph(self):
        from foamcad.agent import workflow
        text = persistence._dumps(self.PAYLOAD)
        self.assertEqual(workflow._previous_fields(text, until_graph=True),
                         {k: self.PAYLOAD[k] for k in ("checkpoint_folder", "document_id", "execution")})
        self.assertEqual(workflow._previous_fields('{"document_id": "d"}', until_graph=True), {"document_id": "d"})

    def test_anything_else_parses_or_fails_as_json_loads_does(self):
        from foamcad.agent import workflow
        import json
        self.assertEqual(workflow._previous_fields("[1, 2]"), [1, 2])
        for bad in ("{", '{"a": 1,}', '{"a": 1} x', '{"a" 1}', '{"graph": [}'):
            with self.assertRaises(ValueError):
                json.loads(bad)
            with self.assertRaises(ValueError):
                workflow._previous_fields(bad)

    def test_persist_hands_the_save_the_light_previous_and_the_current_text(self):
        from foamcad.agent import workflow
        text = persistence._dumps(self.PAYLOAD)
        doc = _Doc()
        object.__setattr__(doc, persistence.PROPERTY, text)
        facade = types.SimpleNamespace(document=doc, _regions=None)
        seen = []

        def save(facade, recipes, previous=None, current=None):
            seen.append((recipes, previous, current))
            return "new", {"recipes": recipes}
        with mock.patch.object(workflow, "save_to_document", save):
            try:
                self.assertEqual(workflow.persist(facade), ("new", {"recipes": self.PAYLOAD["recipes"]}))
            finally:
                workflow._STORES.pop(id(doc), None)
        recipes, previous, current = seen[0]
        self.assertEqual(previous, self._expected(self.PAYLOAD))
        self.assertEqual(recipes, self.PAYLOAD["recipes"])
        self.assertIs(current, text)


if __name__ == "__main__":
    unittest.main()
