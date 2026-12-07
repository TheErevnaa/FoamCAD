# SPDX-License-Identifier: LGPL-2.1-or-later
import unittest
from Gui.usability_session import Metrics


class UsabilityMetricsTest(unittest.TestCase):
    def test_drag_travel_and_origins(self):
        clock = [10.0]
        metrics = Metrics(lambda: clock[0])
        metrics.record('press', 0, 0, 'ribbon', 100, False)
        metrics.record('move', 3, 4, 'viewport', 100, False)
        metrics.record('release', 6, 8, 'viewport', 100, False)
        clock[0] = 12
        result = metrics.summary()
        self.assertEqual(result['clicks'], 1)
        self.assertEqual(result['drags'], 1)
        self.assertEqual(result['cross_zone_transitions'], 1)
        self.assertEqual(result['pointer_travel_logical_pixels'], 10)
        self.assertAlmostEqual(result['pointer_travel_viewport_diagonals'], .1)
        self.assertEqual(result['elapsed_seconds'], 2)
        self.assertEqual(result['synthetic_events'], 3)
        self.assertEqual(result['spontaneous_events'], 0)

    def test_click_is_not_drag_and_zero_diagonal_is_safe(self):
        metrics = Metrics()
        metrics.record('press', 1, 2, 'tree', 0, True)
        metrics.record('release', 1, 2, 'tree', 0, True)
        self.assertEqual(metrics.summary()['drags'], 0)
        self.assertEqual(metrics.summary()['spontaneous_events'], 2)
