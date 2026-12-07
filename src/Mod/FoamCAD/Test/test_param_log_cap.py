# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2533 remainder: the BUG-2328 parameter-id log is bounded.

The b7 airliner soak (SOAK/r4/airliner32_b7) showed SemanticId growing about 170 per cycle with no gc referrer
outside registry.LOG. The log must stop at LOG_LIMIT ids however many writes come in, and keep its base position
consistent so readers behind the dropped half start over.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.param import registry  # noqa: E402


class ParameterLogCap(unittest.TestCase):
    def setUp(self):
        self._saved = (list(registry.LOG), registry.LOG_BASE[0], registry.LOG_ON[0])
        registry.LOG.clear()
        registry.LOG_BASE[0] = 0
        registry.LOG_ON[0] = True  # a reader is present (PERF r5: with none, nothing is logged)

    def tearDown(self):
        registry.LOG[:] = self._saved[0]
        registry.LOG_BASE[0] = self._saved[1]
        registry.LOG_ON[0] = self._saved[2]

    def test_log_never_exceeds_the_limit(self):
        written = registry.LOG_LIMIT * 20 + 7
        peak = 0
        for i in range(written):
            registry._log(i)
            peak = max(peak, len(registry.LOG))
        self.assertLessEqual(peak, registry.LOG_LIMIT)
        # base + length is the total written, and the last entry is the last id
        self.assertEqual(registry.LOG_BASE[0] + len(registry.LOG), written)
        self.assertEqual(registry.LOG[-1], written - 1)
        self.assertEqual(registry.LOG[0], registry.LOG_BASE[0])

    def test_parameter_writes_go_through_the_capped_log(self):
        p = registry.Parameter(param_id=registry.new_parameter_id(), names=registry.NameTriple.from_display("L"),
                               dimension="length", unit="mm", value=1.0)
        for i in range(registry.LOG_LIMIT * 3):
            p.value = float(i)
        self.assertLessEqual(len(registry.LOG), registry.LOG_LIMIT)
        self.assertIn(p.param_id, registry.LOG)


    def test_with_no_reader_nothing_is_logged_and_the_last_reader_clears_it(self):
        """PERF r5: the log holds ids only while revision.persistence keeps a registry's pieces."""
        import gc  # noqa: PLC0415

        from foamcad.revision import persistence  # noqa: PLC0415

        saved = dict(persistence._REGISTRY_PIECES)
        persistence._REGISTRY_PIECES.clear()
        try:
            registry.log_off()
            p = registry.Parameter(param_id=registry.new_parameter_id(), names=registry.NameTriple.from_display("L"),
                                   dimension="length", unit="mm", value=1.0)
            p.value = 2.0
            self.assertEqual(registry.LOG, [])
            reg = registry.ParameterRegistry()
            reg.add(p)
            persistence._registry_pieces(reg, registry.Parameter.to_dict)  # a reader: logging starts
            self.assertTrue(registry.LOG_ON[0])
            p.value = 3.0
            persistence._registry_pieces(reg, registry.Parameter.to_dict)  # read: trimmed to the reader's position
            self.assertEqual(registry.LOG, [])
            p.value = 4.0
            self.assertEqual(registry.LOG, [p.param_id])
            base = registry.LOG_BASE[0]
            del reg
            gc.collect()
            self.assertFalse(registry.LOG_ON[0])  # the last reader went with its registry
            self.assertEqual(registry.LOG, [])
            self.assertEqual(registry.LOG_BASE[0], base + 1)  # positions stay monotonic
        finally:
            persistence._REGISTRY_PIECES.clear()
            persistence._REGISTRY_PIECES.update(saved)
            registry.LOG_ON[0] = True


class IndexCacheSurvivesTheCollector(unittest.TestCase):
    """BUG-3512: a registry's weakref callback runs whenever the collector does, also in the middle of
    `next(reversed(_INDEXES))` in `_index`; deleting the entry there raised "dictionary changed size during
    iteration" out of PARAM.REGISTER (seen only in the full unit pass, where the collector runs often)."""

    def test_a_death_during_an_iteration_does_not_change_the_dict(self):
        live, dying = registry.ParameterRegistry(), registry.ParameterRegistry()
        live._index()
        dying._index()
        ref = registry._INDEXES[id(dying)][0]
        walk = iter(registry._INDEXES)
        next(walk)
        ref.__callback__(ref)  # what the collector does when `dying` goes, here mid-iteration
        list(walk)  # raised RuntimeError before the fix
        self.assertIn(id(dying), registry._INDEXES)
        registry._DEAD.clear()

    def test_a_dead_registry_is_dropped_on_the_next_index(self):
        import gc  # noqa: PLC0415
        live, dying = registry.ParameterRegistry(), registry.ParameterRegistry()
        live._index()
        dying._index()
        number = id(dying)
        del dying
        gc.collect()
        live._index()
        entry = registry._INDEXES.get(number)
        self.assertTrue(entry is None or entry[0]() is not None, "the dead registry's index is gone")
        self.assertFalse(registry._DEAD)


if __name__ == "__main__":
    unittest.main()
