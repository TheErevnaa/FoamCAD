# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the source-owned evidence locator (`_evidence`).

Master Plan closure program, Phase 1: runtime checks must locate the corpus
without fixed parent depths, working identically from the source tree and the
copied build tree. These tests pin that contract on plain CPython (no FoamCAD).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _evidence  # noqa: E402


class TestAnchorDiscovery(unittest.TestCase):
    def _make_tree(self, root: Path) -> Path:
        """A miniature repo: <root>/corpus/... and <root>/src/ as the anchor."""
        (root / "corpus" / "prep" / "diagnose").mkdir(parents=True)
        (root / "corpus" / "perf" / "authoring").mkdir(parents=True)
        (root / "src" / "Mod" / "FoamCAD" / "Test").mkdir(parents=True)
        (root / "build" / "release" / "Mod" / "FoamCAD" / "Test").mkdir(parents=True)
        return root

    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._make_tree(Path(self._tmp.name).resolve())

    def tearDown(self):
        self._tmp.cleanup()

    def test_source_root_found_from_source_tree(self):
        start = self.root / "src" / "Mod" / "FoamCAD" / "Test" / "some_check.py"
        self.assertEqual(_evidence.source_root(start), self.root)

    def test_source_root_found_from_build_tree(self):
        """The key regression: a build-tree path must find the same source root."""
        start = self.root / "build" / "release" / "Mod" / "FoamCAD" / "Test" / "c.py"
        self.assertEqual(_evidence.source_root(start), self.root)

    def test_find_corpus_returns_existing_subtree(self):
        start = self.root / "build" / "release" / "Mod" / "FoamCAD" / "Test" / "c.py"
        self.assertEqual(
            _evidence.find_corpus("prep", "diagnose", start=start),
            self.root / "corpus" / "prep" / "diagnose",
        )

    def test_find_corpus_returns_none_for_missing_subtree(self):
        start = self.root / "src" / "Mod" / "FoamCAD" / "Test" / "c.py"
        self.assertIsNone(_evidence.find_corpus("does", "not", "exist", start=start))

    def test_evidence_dir_allows_nonexistent_leaf(self):
        """Write targets need not exist yet, only the source root."""
        start = self.root / "src" / "Mod" / "FoamCAD" / "Test" / "c.py"
        self.assertEqual(
            _evidence.evidence_dir("parity", "evidence", start=start),
            self.root / "corpus" / "parity" / "evidence",
        )

    def test_returns_none_when_no_anchor(self):
        import tempfile

        with tempfile.TemporaryDirectory() as bare:
            start = Path(bare).resolve() / "nowhere" / "x.py"
            self.assertIsNone(_evidence.source_root(start))
            self.assertIsNone(_evidence.find_corpus("prep", start=start))

    def test_corpus_alone_is_insufficient_anchor(self):
        """corpus/ without src/ must NOT match — the pair is the anchor."""
        import tempfile

        with tempfile.TemporaryDirectory() as weak:
            root = Path(weak).resolve()
            (root / "corpus").mkdir()
            start = root / "sub" / "x.py"
            (root / "sub").mkdir()
            self.assertIsNone(_evidence.source_root(start))


class TestRealTreeDiscovery(unittest.TestCase):
    """Against the actual repository this test lives in."""

    def test_finds_this_repos_corpus(self):
        root = _evidence.source_root()
        self.assertIsNotNone(root, "could not locate the repo root from the test")
        self.assertTrue((root / "corpus").is_dir())
        self.assertTrue((root / "src").is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
