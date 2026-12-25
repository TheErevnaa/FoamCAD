# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4909: the row of an interference tool for each answer of the comparison (pure; the kernel half is
Test/bug4909_empty_common_check.py)."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import overlap  # noqa: E402


class PairRow(unittest.TestCase):
    def row(self, *found, **more):
        with mock.patch.object(overlap, "measure", return_value=overlap.Overlap(*found, **more)):
            return overlap.pair_row(None, None, 0.01)

    def test_no_answer_is_neither_clear_nor_a_clash(self):
        row = self.row(None, 0.0, failed="the kernel gave up")
        self.assertIsNone(row["interferes"])
        self.assertEqual(row["comparison_failed"], "the kernel gave up")
        self.assertEqual((row["common_volume_mm3"], row["contact_only"], row["below_threshold"]), (None, False, False))

    def test_an_overlap_of_unknown_volume_interferes(self):
        row = self.row(None, 0.0)
        self.assertEqual((row["interferes"], row["common_volume_mm3"], row["penetration_mm"]), (True, None, None))
        self.assertEqual(row["comparison_failed"], "")

    def test_known_answers_are_as_before(self):
        clash, touch, clear = self.row(100.0, 60.0), self.row(0.0, 50.0), self.row(0.0, 0.0)
        self.assertEqual([r["interferes"] for r in (clash, touch, clear)], [True, False, False])
        self.assertEqual([r["contact_only"] for r in (clash, touch, clear)], [False, True, False])
        self.assertEqual(clash["common_volume_mm3"], 100.0)


if __name__ == "__main__":
    unittest.main()
