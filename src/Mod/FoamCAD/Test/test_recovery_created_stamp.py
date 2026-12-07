# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2168: a checkpoint taken after a save is never stamped older than the saved file (plain CPython)."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.release.recovery_store import RecoveryStore  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class CreatedStampTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.source = Path(self.dir.name) / "Model.FCStd"
        self.source.write_bytes(b"saved")
        self.mtime = self.source.stat().st_mtime_ns
        self.doc = types.SimpleNamespace(FileName=str(self.source))

    def test_a_clock_behind_the_file_time_still_stamps_after_it(self):
        store = RecoveryStore(Path(self.dir.name) / "R")
        store._clock_ns = lambda: self.mtime - 7_000_000  # the clock reads a tick before the kernel's mtime
        self.assertGreater(store._created_ns(self.doc), self.mtime)

    def test_stamps_are_strictly_increasing_even_on_a_frozen_clock(self):
        store = RecoveryStore(Path(self.dir.name) / "R")
        store._clock_ns = lambda: self.mtime + 5
        first, second = store._created_ns(self.doc), store._created_ns(self.doc)
        self.assertLess(first, second)

    def test_an_injected_clock_is_taken_as_given(self):
        store = RecoveryStore(Path(self.dir.name) / "R", clock_ns=lambda: 42)
        self.assertEqual(store._created_ns(self.doc), 42)

    def test_a_document_without_a_file_uses_the_clock(self):
        store = RecoveryStore(Path(self.dir.name) / "R")
        store._clock_ns = lambda: 10 ** 18
        self.assertEqual(store._created_ns(types.SimpleNamespace(FileName="")), 10 ** 18)


if __name__ == "__main__":
    unittest.main()
