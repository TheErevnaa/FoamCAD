# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4527: soak_lifecycle judged top-level widgets per mode, so a widget a stdnew cycle closed with deleteLater,
gone in the next (newdoc) cycle, failed stdnew (late mean +0.043, lead PC l10). Widgets are judged per round."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import q19_stats  # noqa: E402

HERE = Path(__file__).resolve().parent


def soak(rounds, extra=()):
    """Per-cycle deltas of rounds of stdnew, newdoc, airliner, all 0, with (cycle, delta) changes."""
    deltas = [0] * (3 * rounds)
    for cycle, delta in extra:
        deltas[cycle] += delta
    return deltas


class LateRoundNet(unittest.TestCase):
    def test_l10_leaver_in_the_next_mode_is_not_retained(self):
        # l10: cycle 132 (stdnew) +1, cycle 133 (newdoc) -1, 45 rounds
        deltas = soak(45, [(3, 1), (4, -1), (132, 1), (133, -1)])
        late_stdnew = [deltas[i] for i in range(0, 135, 3)][45 - 45 // 2 - 1:]
        self.assertGreater(sum(late_stdnew) / len(late_stdnew), 0)  # the per-mode judge failed this
        self.assertEqual(q19_stats.late_round_net(deltas, 3), 0)

    def test_leaver_across_a_round_boundary(self):
        self.assertEqual(q19_stats.late_round_net(soak(10, [(23, 1), (24, -1)]), 3), 0)

    def test_last_cycle_leaver_has_no_next_cycle(self):
        self.assertEqual(q19_stats.late_round_net(soak(10, [(29, 1)]), 3), 0)

    def test_a_widget_kept_every_round_is_retained(self):
        deltas = soak(10, [(3 * k, 1) for k in range(10)])
        self.assertEqual(q19_stats.late_round_net(deltas, 3), 4)

    def test_one_widget_kept_in_the_late_half_is_retained(self):
        self.assertEqual(q19_stats.late_round_net(soak(10, [(18, 1)]), 3), 1)

    def test_too_short(self):
        self.assertIsNone(q19_stats.late_round_net(soak(1), 3))


class SoakJudge(unittest.TestCase):
    def test_soak_judges_widgets_per_round(self):
        src = (HERE / "soak_lifecycle_gui_check.py").read_text(encoding="utf-8")
        self.assertIn('late_round_net([r["top_widgets"] for r in rows], width)', src)
        self.assertNotIn('d["top_widgets"] <= 0', src)
        self.assertIn('d["docs"] == 0', src)


if __name__ == "__main__":
    unittest.main()
