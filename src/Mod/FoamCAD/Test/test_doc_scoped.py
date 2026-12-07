# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2576: per-document view state (Gui/doc_scoped.py) never outlives its document.

Plain CPython: a fake FoamApp stands in for the document list and the observer registry.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import doc_scoped as ds  # noqa: E402


class _Doc:
    def __init__(self, name):
        self.Name = name


class _FakeApp(types.ModuleType):
    def __init__(self):
        super().__init__("FoamApp")
        self.documents = {}
        self.observers = []

    def listDocuments(self):  # noqa: N802 - FoamCAD API
        return dict(self.documents)

    def addDocumentObserver(self, observer):  # noqa: N802 - FoamCAD API
        self.observers.append(observer)


class _Node:
    def __init__(self):
        self.refs = 0

    def ref(self):
        self.refs += 1

    def unref(self):
        self.refs -= 1


class KeyedStoreTests(unittest.TestCase):
    def setUp(self):
        self.app = _FakeApp()
        self._saved = sys.modules.get("FoamApp")
        sys.modules["FoamApp"] = self.app
        self._observer = list(ds._OBSERVER)
        ds._OBSERVER.clear()
        self.dropped = []
        self.store = ds.KeyedStore(lambda key, entry: self.dropped.append((key, entry)))

    def tearDown(self):
        ds._STORES.remove(self.store)
        ds._OBSERVER[:] = self._observer
        if self._saved is None:
            sys.modules.pop("FoamApp", None)
        else:
            sys.modules["FoamApp"] = self._saved

    def _open(self, name):
        doc = _Doc(name)
        self.app.documents[name] = doc
        return doc

    def _close(self, doc):
        del self.app.documents[doc.Name]
        for observer in self.app.observers:
            observer.slotDeletedDocument(doc)

    def test_an_entry_goes_when_its_document_closes(self):
        doc = self._open("Unnamed")
        self.store["Unnamed"] = "zebra"
        self.store[("Unnamed", "draft")] = "overlay"
        other = self._open("Other")
        self.store["Other"] = "kept"
        self.assertEqual(len(self.app.observers), 1)          # one observer, installed on first use
        self.store["Unnamed"] = "zebra again"
        self.assertEqual(len(self.app.observers), 1)
        self._close(doc)
        self.assertEqual(self.dropped, [("Unnamed", "zebra again"), (("Unnamed", "draft"), "overlay")])
        self.assertNotIn("Unnamed", self.store)
        self.assertIsNone(self.store.get(("Unnamed", "draft")))
        self.assertEqual(self.store.get("Other"), "kept")
        self.assertEqual(self.store.keys(), ["Other"])
        self.assertIs(other, self.app.documents["Other"])

    def test_a_new_document_of_the_same_name_does_not_inherit_the_entry(self):
        old = self._open("Unnamed")
        self.store["Unnamed"] = "zebra"
        self.app.documents["Unnamed"] = _Doc("Unnamed")      # closed and reopened, the observer not (yet) told
        self.assertIsNot(self.app.documents["Unnamed"], old)
        self.assertIsNone(self.store.get("Unnamed"))
        self.assertEqual(self.dropped, [("Unnamed", "zebra")])  # undone once, by the owner
        self.assertNotIn("Unnamed", self.store)
        self.assertIsNone(self.store.pop("Unnamed"))
        self.assertEqual(len(self.dropped), 1)

    def test_per_view_keys_go_with_a_reused_name_and_pop_while_listing(self):
        """interaction_lod keys (name, id(view)) and sketch_tools pops every key while it lists them."""
        self._open("Unnamed")
        self.store[("Unnamed", 1)] = "lod 1"
        self.store[("Unnamed", 2)] = "lod 2"
        for key in self.store.keys():
            if key[1] == 1:
                self.assertEqual(self.store.pop(key), "lod 1")
        self.assertEqual(self.store.keys(), [("Unnamed", 2)])
        self.app.documents["Unnamed"] = _Doc("Unnamed")      # the name reused before the observer ran
        self.assertEqual(self.store.keys(), [])
        self.assertEqual(self.dropped, [(("Unnamed", 2), "lod 2")])

    def test_pop_hands_the_entry_back_without_dropping_it(self):
        self._open("D")
        self.store["D"] = "x"
        self.assertIn("D", self.store)
        self.assertEqual(self.store.pop("D"), "x")
        self.assertEqual(self.dropped, [])
        self.assertEqual(self.store.pop("D", "none"), "none")

    def test_a_failing_drop_does_not_stop_the_others(self):
        broken = ds.KeyedStore(lambda key, entry: 1 / 0)
        try:
            doc = self._open("D")
            broken["D"] = "a"
            self.store["D"] = "b"
            self._close(doc)
            self.assertEqual(self.dropped, [("D", "b")])
            self.assertNotIn("D", broken)
        finally:
            ds._STORES.remove(broken)

    def test_hold_and_release_pair_coin_references(self):
        parent, face_set = _Node(), _Node()
        self.assertIs(ds.hold(parent), parent)
        ds.hold(face_set)
        self.assertEqual((parent.refs, face_set.refs), (1, 1))
        ds.release(parent, face_set, None)
        self.assertEqual((parent.refs, face_set.refs), (0, 0))
        self.assertIsNone(ds.hold(None))


if __name__ == "__main__":
    unittest.main()
