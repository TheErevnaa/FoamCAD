# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 M4P-B: the native tree's state overlay rebuilds on document signals, not on a one-second timer
(plain CPython, FoamCAD faked).

Rebuilding the feature tree on a timer put ~50 ms (2,000 bodies) inside a click every second, ~4 s at 10,000.  The cache
is valid while its key (document signals, history hold generation, undo / redo counters) holds; every signal that can
change a held / error state moves the key.
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})

for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)

with _STUBS:
    from Gui import native_tree_states as nts  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Doc:
    UndoCount = 0
    RedoCount = 0


class StateCache(unittest.TestCase):
    def test_key_unchanged_keeps_the_cache_for_the_hold(self):
        doc = _Doc()
        key = nts.state_key(doc)
        hit = (100.0, {"A": "held"}, 60.0, key)
        self.assertTrue(nts.cache_valid(hit, nts.state_key(doc), 101.0))
        self.assertTrue(nts.cache_valid(hit, nts.state_key(doc), 159.0))
        self.assertFalse(nts.cache_valid(hit, nts.state_key(doc), 161.0), "the safety hold still expires")
        self.assertFalse(nts.cache_valid(None, key, 0.0))

    def test_every_state_changing_signal_moves_the_key(self):
        observer = nts._TouchObserver()
        doc = _Doc()
        for slot in ("slotRecomputedDocument", "slotCreatedObject", "slotDeletedObject", "slotCommitTransaction",
                     "slotAbortTransaction", "slotUndoDocument", "slotRedoDocument", "slotDeletedDocument",
                     "slotFinishRestoreDocument"):
            before = nts.state_key(doc)
            getattr(observer, slot)(doc)
            self.assertNotEqual(before, nts.state_key(doc), slot)

    def test_undo_redo_counters_and_history_generation_move_the_key(self):
        doc = _Doc()
        before = nts.state_key(doc)
        doc.UndoCount = 1
        self.assertNotEqual(before, nts.state_key(doc))
        before = nts.state_key(doc)
        doc.RedoCount = 1
        self.assertNotEqual(before, nts.state_key(doc))
        from foamcad.cad import history
        before = nts.state_key(doc)
        history._GENERATION[0] += 1
        self.assertNotEqual(before, nts.state_key(doc))

    def test_cache_rebuilt_once_for_many_reads(self):
        """The shape the overlay uses: read the key per paint, rebuild only when valid() says no."""
        doc = _Doc()
        builds, hit = [], None
        for _ in range(200):  # 200 paints in a click storm, no signal in between
            key = nts.state_key(doc)
            if not nts.cache_valid(hit, key, 10.0):
                builds.append(1)
                hit = (10.0, {}, 60.0, key)
        self.assertEqual(len(builds), 1)
        nts._TouchObserver().slotRecomputedDocument(doc)
        key = nts.state_key(doc)
        self.assertFalse(nts.cache_valid(hit, key, 10.0))

    def test_a_build_longer_than_the_hold_is_fresh_on_arrival(self):
        """BUG-1403: the entry is stamped after the build; stamped before, a 4.4 s (or 100 s) build was stale at once
        and every paint rebuilt it (a ~31 s freeze opening 10,000 occurrences)."""
        doc = _Doc()
        key = nts.state_key(doc)
        for seconds in (4.4, 100.0):
            now = [1000.0]

            def build():
                now[0] += seconds
                return {"A": "held"}

            hit = nts.built_entry(build, key, clock=lambda: now[0])
            self.assertEqual(hit[0], now[0], "stamped when the build ended")
            self.assertEqual(hit[1], {"A": "held"})
            self.assertTrue(nts.cache_valid(hit, key, now[0] + 1.0), "%.1f s build: valid right after" % seconds)


if __name__ == "__main__":
    unittest.main()
