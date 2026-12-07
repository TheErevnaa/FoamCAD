"""BUG-3865: a dY reading showed float noise (-4.44e-14 mm) instead of 0."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

from measure_zone import number  # noqa: E402


class MeasureNoise(unittest.TestCase):
    def test_noise_reads_zero(self):
        self.assertEqual(number(-4.440892098500626e-14), "0.00")
        self.assertEqual(number(3e-9), "0.00")

    def test_small_real_values_still_shown(self):
        self.assertEqual(number(0.00012345), "0.000123")
        self.assertEqual(number(-2e-6), "-2e-06")


if __name__ == "__main__":
    unittest.main()
