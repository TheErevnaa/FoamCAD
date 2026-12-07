# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4524: with mimalloc the default Python allocator (BUG-1591), sys._debugmallocstats prints no pymalloc arena
table, and q19_workload_check failed "pymalloc arenas: not judged". The judge now takes whichever allocator the
interpreter runs: pymalloc's arenas or mimalloc's committed bytes, the same quantity (memory the Python allocator
holds from the system). Both allocators are read live in a child interpreter, so the selection is tested on each."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import q19_stats  # noqa: E402

PYMALLOC_TEXT = "\n".join(["# arenas allocated total           =                  212",
                           "# arenas allocated current         =                  208",
                           "208 arenas * 1048576 bytes/arena     =          218,103,808", ""])
#: what 3.14's _PyObject_DebugMallocStats printed under PYTHONMALLOC=mimalloc on the lead PC
MIMALLOC_TEXT = "\n".join(["Small block threshold = 8192, in 73 size classes.", "Medium block threshold = 65536",
                           "Large object max size = 16777216", "    Allocated Blocks: 40060",
                           "    Allocated Bytes: 6062720", "    Allocated Bytes w/ Overhead: 6062720",
                           "    Bytes Reserved: 8759712", "    Bytes Committed: 6602544", ""])


def _live(allocator):
    """pymalloc_arenas() read in a child interpreter started with PYTHONMALLOC=allocator."""
    env = dict(os.environ, PYTHONMALLOC=allocator)
    code = "import json, q19_stats; print(json.dumps(q19_stats.pymalloc_arenas()))"
    out = subprocess.run([sys.executable, "-c", code], cwd=str(HERE), env=env, capture_output=True, text=True,
                         timeout=120, check=True).stdout
    return json.loads(out.strip().splitlines()[-1])


class Parse(unittest.TestCase):
    def test_each_table_gives_its_allocator(self):
        self.assertEqual(q19_stats.parse_mallocstats(PYMALLOC_TEXT), (208, 208.0, q19_stats.PYMALLOC))
        self.assertEqual(q19_stats.parse_mallocstats(MIMALLOC_TEXT), (None, 6602544 / 1048576.0, q19_stats.MIMALLOC))
        self.assertIsNone(q19_stats.parse_mallocstats("nothing here"))


class LiveParity(unittest.TestCase):
    def test_both_allocators_give_a_reading_the_judge_takes(self):
        readings = {allocator: _live(allocator) for allocator in ("pymalloc", "mimalloc")}
        self.assertEqual(readings["pymalloc"][2], q19_stats.PYMALLOC)
        self.assertGreaterEqual(readings["pymalloc"][0], 1)
        self.assertEqual(readings["mimalloc"][2], q19_stats.MIMALLOC)
        for allocator, (_count, mib, kind) in readings.items():
            self.assertGreater(mib, 0, allocator)
            series, label = q19_stats.allocator_series([{"py_arena_mib": mib, "py_allocator": kind}] * 5)
            self.assertEqual((series, label), ([mib] * 5, kind))


class Series(unittest.TestCase):
    def test_the_series_takes_one_allocator_or_none(self):
        mimalloc = [{"py_arena_mib": 50.0 + i, "py_allocator": q19_stats.MIMALLOC} for i in range(4)]
        self.assertEqual(q19_stats.allocator_series(mimalloc), ([50.0, 51.0, 52.0, 53.0], q19_stats.MIMALLOC))
        old = [{"py_arena_mib": 9.0}] * 3  # records from before BUG-4524 carried pymalloc arenas only
        self.assertEqual(q19_stats.allocator_series(old), ([9.0] * 3, q19_stats.PYMALLOC))
        mixed = mimalloc[:2] + [{"py_arena_mib": 9.0, "py_allocator": q19_stats.PYMALLOC}]
        self.assertEqual(q19_stats.allocator_series(mixed), (None, None))
        gap = mimalloc[:2] + [{"py_arena_mib": None, "py_allocator": None}]
        self.assertEqual(q19_stats.allocator_series(gap), (None, None))
        self.assertEqual(q19_stats.allocator_series([]), (None, None))

    def test_the_q19_judge_records_and_judges_through_the_selection(self):
        text = (HERE / "q19_workload_check.py").read_text(encoding="utf-8")
        self.assertIn('"py_allocator": arenas[2] if arenas else None', text)
        self.assertIn("allocator_series([r[\"heap\"] for r in records[skip:]])", text)
        self.assertNotIn("pymalloc arenas: not judged (no arena count was recorded)", text)


class SoakCycleDelta(unittest.TestCase):
    """The allocator label in soak_lifecycle's sample made its per-cycle delta raise TypeError (str - str) before
    cycle 0 ended, so every soak since BUG-4524 ran 0 cycles (lead PC s4526_m29_newdoc_45)."""

    def test_labels_are_skipped_and_numbers_differenced(self):
        prev = {"private": 100.0, "handles": 900, "py_allocator": q19_stats.MIMALLOC}
        now = {"private": 101.5, "handles": 903, "py_allocator": q19_stats.MIMALLOC}
        self.assertEqual(q19_stats.sample_delta(now, prev), {"private": 1.5, "handles": 3})

    def test_no_allocator_label(self):
        self.assertEqual(q19_stats.sample_delta({"py_allocator": None, "docs": 1}, {"py_allocator": None, "docs": 1}),
                         {"docs": 0})

    def test_soak_uses_it(self):
        text = (HERE / "soak_lifecycle_gui_check.py").read_text(encoding="utf-8")
        self.assertIn("row.update(sample_delta(now, prev))", text)
        self.assertNotIn("now[k] - prev[k]", text)


if __name__ == "__main__":
    unittest.main()
