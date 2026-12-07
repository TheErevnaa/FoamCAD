# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-113: the first workflow write after a document is opened reuses the rows
read from it instead of re-diffing and re-encoding every revision, and still
writes exactly the bytes the uncached writer writes. Plain CPython."""
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent import persistence  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.capability.modes import MutationClass  # noqa: E402
from foamcad.facade import Facade, Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.journal import JournalEntry  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402

REVISIONS = 400


class Document:
    def __init__(self):
        self.Name = self.Label = "Doc"

    def addProperty(self, _kind, name, *_args):
        setattr(self, name, "")

    def setPropertyStatus(self, *_args):
        pass


def _facade(graph, journal, document):
    facade = Facade(graph=graph, journal=journal, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    facade._document = document
    return facade


def _step(graph, journal, i, commit=True):
    revision = graph.branch(actor="agent")
    inventory = revision.body_inventory
    inventory["Body%03d" % i] = {"volume": float(i), "faces": i % 7, "box": (0.0, 1.0, float(i))}
    if i % 3 == 0:
        inventory["Body000"] = {"volume": i * 0.5, "faces": 6, "box": (0.0, 0.0, 0.0)}
    if i % 5 == 0 and "Body%03d" % (i - 1) in inventory:
        del inventory["Body%03d" % (i - 1)]
    revision.set_parameter("length", Quantity(float(i), "mm"))
    revision.measurements["volume"] = float(i) * 2.5
    if commit:
        graph.commit(revision.rev_id)
    journal.append(JournalEntry(
        entry_id=SemanticId.new(IdKind.OPERATION), revision=revision.rev_id,
        mutation_class=MutationClass.GOVERNED, command_id="CAD.PAD", actor="agent", source="test",
        params={"depth": Quantity(float(i), "mm"), "faces": ("Face1", "Face%d" % i)},
        status="ok", created=["Body%03d" % i], note="step %d" % i))
    return revision


def _history():
    graph, journal = RevisionGraph(root_actor="agent"), OperationJournal()
    for i in range(1, REVISIONS):
        _step(graph, journal, i)
    _step(graph, journal, REVISIONS, commit=False)  # a draft head, never reused
    return graph, journal


def _unseeded_load(document):
    """What the code before BUG-113 had after opening: no cached rows."""
    with mock.patch.object(persistence, "_seed_encoded_graph"), \
            mock.patch.object(persistence, "_seed_encoded_journal"):
        return persistence.load_from_document(document)


class FirstWriteAfterLoad(unittest.TestCase):
    def setUp(self):
        self.document = Document()
        graph, journal = _history()
        self.written, _ = persistence.save_to_document(_facade(graph, journal, self.document), recipes={})

    def _write(self, graph, journal):
        return persistence.save_to_document(_facade(graph, journal, self.document), recipes={})[0]

    def test_first_write_is_byte_identical_and_reuses_the_loaded_rows(self):
        old_graph, old_journal = _unseeded_load(self.document)
        graph, journal = persistence.load_from_document(self.document)
        old_text = self._write(old_graph, old_journal)
        with mock.patch.object(persistence, "_inventory_delta", wraps=persistence._inventory_delta) as delta, \
                mock.patch.object(persistence, "_cached", wraps=persistence._cached) as cached:
            text = self._write(graph, journal)
        self.assertEqual(text, old_text)
        self.assertEqual(text, self.written)
        self.assertEqual(len(graph._revisions), REVISIONS + 1)
        # Only the draft head is diffed and encoded again; the old code redid every row.
        self.assertEqual(delta.call_count, 1)
        self.assertEqual(cached.call_count, 1)

    def test_unseeded_load_redoes_every_row(self):
        """The cost BUG-113 removes, so the counts above mean something."""
        graph, journal = _unseeded_load(self.document)
        with mock.patch.object(persistence, "_inventory_delta", wraps=persistence._inventory_delta) as delta:
            self._write(graph, journal)
        self.assertEqual(delta.call_count, REVISIONS + 1)

    def test_writes_after_more_history_match_an_uncached_write(self):
        graph, journal = persistence.load_from_document(self.document)
        self._write(graph, journal)
        draft = next(r for r in graph._revisions.values() if r.is_mutable)
        draft.body_inventory["Late"] = {"volume": 1.0}
        graph.commit(draft.rev_id)
        _step(graph, journal, REVISIONS + 1)
        text = self._write(graph, journal)
        persistence._ENCODED.pop(graph)
        persistence._ENCODED.pop(journal)
        self.assertEqual(text, self._write(graph, journal))
        reloaded, _ = persistence.load_from_document(self.document)
        self.assertEqual(reloaded.to_dict(), graph.to_dict())

    def test_rows_that_no_longer_round_trip_are_encoded_again(self):
        """A row from an older writer (a journal entry without a later field, a
        full-inventory revision row) is not reused, so the write matches."""
        payload = json.loads(self.written)
        payload["journal"][5]["items"].pop("note")
        rows = payload["graph"]["items"]["revisions"]
        rows[3]["items"]["body_inventory"] = {"$type": "mapping", "items": {}}
        rows[3]["items"].pop("body_inventory_delta")
        self.document.FoamCADWorkflow = json.dumps(payload, sort_keys=True)
        old_graph, old_journal = _unseeded_load(self.document)
        graph, journal = persistence.load_from_document(self.document)
        old_text = self._write(old_graph, old_journal)
        self.assertEqual(len(persistence._ENCODED[journal]), 5)
        self.assertNotIn(rows[3]["items"]["rev_id"], persistence._ENCODED[graph])
        self.assertEqual(self._write(graph, journal), old_text)


class RestoreCycleCheck(unittest.TestCase):
    """BUG-115: the cycle check walked every revision to the root, O(n^2)."""

    def setUp(self):
        self.document = Document()
        graph, journal = _history()
        persistence.save_to_document(_facade(graph, journal, self.document), recipes={})

    def test_the_check_visits_each_revision_once(self):
        with mock.patch.object(RevisionGraph, "get", autospec=True,
                               side_effect=RevisionGraph.get) as get:
            persistence.load_from_document(self.document)
        # 1,602 lookups for 401 revisions; the old walk made 81,402.
        self.assertLess(get.call_count, 5 * REVISIONS)

    def test_a_cycle_is_still_refused(self):
        payload = json.loads(self.document.FoamCADWorkflow)
        rows = payload["graph"]["items"]["revisions"]
        by_id = {row["items"]["rev_id"]: row["items"] for row in rows}
        root = next(row for row in by_id.values() if not row.get("parent"))
        child = next(row for row in by_id.values() if row.get("parent") == root["rev_id"])
        grandchild = next(row for row in by_id.values() if row.get("parent") == child["rev_id"])
        child["parent"] = grandchild["rev_id"]
        self.document.FoamCADWorkflow = json.dumps(payload, sort_keys=True)
        with self.assertRaisesRegex(ValueError, "cycle"):
            persistence.load_from_document(self.document)


if __name__ == "__main__":
    unittest.main()
