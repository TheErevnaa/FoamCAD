# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4555: a transaction that changed many objects (a script creating a thousand) is not reconciled inside the
commit. The commit queues it, and idle slices read the changed objects, reconcile once with the transaction's
label, then record the objects' states a chunk at a time. A small commit still reconciles at once.

R40 run 1 then held the GUI thread in the script's own loop: every new link's checkIcon rendered its overlay SVG
again (file lookups and a parse per property change). ViewProviderLink::getOverlayPixmap (core C++) renders each
overlay once; the source pin below keeps it so."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import history_observer as ho  # noqa: E402
from Gui.history_observer import HistoryObserver  # noqa: E402


class _Doc:
    Name = "Bulk"
    Restoring = False
    FileName = ""
    UndoCount = 1
    RedoCount = 0


class _Observer(HistoryObserver):
    def __init__(self):
        self.queue = []
        super().__init__(session=None, take_snapshot=lambda d: object(), defer=lambda ms, fn: self.queue.append(fn))
        self.calls = []

    def _can_refresh(self, state, document):
        return True

    def _advance(self, state, document, names, compare=True):
        self.calls.append(("read", len(names)))
        state["names"].difference_update(names)
        return True

    def reconcile(self, document, label="Native edit"):
        self.calls.append(("reconcile", label, len(self.states["Bulk"]["names"])))
        return []

    def _record_states(self, document, names=None):
        self.calls.append(("record", None if names is None else len(names)))

    def run_queue(self):
        while self.queue:
            self.queue.pop(0)()


def _commit(observer, doc, count, label):
    state = observer.state(doc)
    state["names"] = {"Obj%04d" % i for i in range(count)}
    state["label"] = label
    observer.slotCommitTransaction(doc)
    return state


class BulkCommitTests(unittest.TestCase):
    def test_a_small_commit_reconciles_at_once(self):
        observer, doc = _Observer(), _Doc()
        _commit(observer, doc, ho._BULK_COMMIT - 1, "Pad")
        self.assertEqual([c[0] for c in observer.calls], ["reconcile", "record"])
        self.assertEqual(observer.queue, [])

    def test_a_bulk_commit_reads_nothing_inside_the_commit(self):
        observer, doc = _Observer(), _Doc()
        _commit(observer, doc, 1000, "Script")
        self.assertEqual(observer.calls, [])
        self.assertEqual(len(observer.queue), 1)

    def test_idle_slices_read_reconcile_once_then_record_in_chunks(self):
        observer, doc = _Observer(), _Doc()
        state = _commit(observer, doc, 1000, "Script")
        observer.run_queue()
        reads = [c for c in observer.calls if c[0] == "read"]
        self.assertTrue(reads and all(n <= ho._CATCH_UP_CHUNK for _, n in reads))
        self.assertEqual(sum(n for _, n in reads), 1000)
        reconciles = [c for c in observer.calls if c[0] == "reconcile"]
        self.assertEqual(reconciles, [("reconcile", "Script", 0)])
        records = [c[1] for c in observer.calls if c[0] == "record"]
        self.assertEqual(sum(records), 1000)
        self.assertTrue(all(n is not None and n <= ho._CATCH_UP_CHUNK for n in records))
        self.assertNotIn("bulk", state)

    def test_a_commit_while_one_is_pending_joins_it(self):
        observer, doc = _Observer(), _Doc()
        _commit(observer, doc, 1000, "Script")
        state = observer.state(doc)
        state["names"] |= {"Late1", "Late2"}
        state["label"] = "Move"
        observer.slotCommitTransaction(doc)
        self.assertEqual([c for c in observer.calls if c[0] != "read"], [])
        observer.run_queue()
        self.assertEqual([c for c in observer.calls if c[0] == "reconcile"], [("reconcile", "Move", 0)])
        self.assertGreaterEqual(sum(c[1] for c in observer.calls if c[0] == "record"), 1000)

    def test_an_undo_drops_a_pending_bulk_commit(self):
        observer, doc = _Observer(), _Doc()
        state = _commit(observer, doc, 1000, "Script")
        observer._history_names = lambda st, d: st["names"]
        observer._sync_semantics = lambda d: None
        observer._schedule_recompute = lambda d: None
        observer.slotUndoDocument(doc)
        self.assertNotIn("bulk", state)
        self.assertEqual([c[:2] for c in observer.calls], [("reconcile", "Undo")])
        observer.run_queue()
        self.assertEqual([c[0] for c in observer.calls], ["reconcile"])


class LinkOverlaySourceTests(unittest.TestCase):
    def test_link_overlays_are_rendered_once(self):
        source_file = Path(__file__).resolve().parents[3] / "Gui" / "ViewProviderLink.cpp"
        if not source_file.is_file():
            self.skipTest("core sources are not in this tree")
        source = source_file.read_text(encoding="utf-8")
        body = source[source.index("QPixmap ViewProviderLink::getOverlayPixmap() const"):]
        body = body[:body.index("\n}\n")]  # read_text turns CRLF into \n
        self.assertIn("static auto* const overlays = new QPixmap[4];", body)
        self.assertIn("if (overlays[kind].isNull())", body)
        self.assertEqual(body.count("pixmapFromSvg("), 1)


if __name__ == "__main__":
    unittest.main()
