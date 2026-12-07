# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2267, plain CPython: a thicken on a busy machine runs with fewer OCCT workers, so spin-wait CPU of idle
parallel workers does not eat the CPU-time budget (the budget was hit in a full evidence run, never alone)."""
import os
import sys
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from foamcad.cad import occt_threads, thicken_robust  # noqa: E402


class ThickenLoadTests(unittest.TestCase):
    def setUp(self):
        self._saved = (occt_threads.busy_fraction, occt_threads.cap_occt_threads, occt_threads._APPLIED,
                       thicken_robust._run, thicken_robust._straddles)
        self.caps = []
        occt_threads.cap_occt_threads = lambda n=None: (self.caps.append(n), n)[1]
        thicken_robust._straddles = lambda dists: False
        self.addCleanup(self.restore)

    def restore(self):
        (occt_threads.busy_fraction, occt_threads.cap_occt_threads, occt_threads._APPLIED,
         thicken_robust._run, thicken_robust._straddles) = self._saved

    def run_thicken(self, busy):
        occt_threads.busy_fraction = lambda window_s=0.15: busy
        seen = []
        thicken_robust._run = lambda *a: seen.append(len(self.caps)) or "solid"
        self.assertEqual(thicken_robust.thicken_faces([], [], [1.0], 0.01), "solid")
        return seen[0]

    def test_busy_machine_caps_the_workers_during_the_thicken_and_restores_them(self):
        occt_threads._APPLIED = None
        capped_during = self.run_thicken(0.95)
        self.assertEqual(capped_during, 1)                  # the cap was applied before _run
        self.assertEqual(len(self.caps), 2)                 # ... and the pool was restored afterwards
        self.assertLess(self.caps[0], max(os.cpu_count() or 1, 2))

    def test_idle_machine_is_not_touched(self):
        occt_threads._APPLIED = None
        self.assertEqual(self.run_thicken(0.05), 0)
        self.assertEqual(self.caps, [])


if __name__ == "__main__":
    unittest.main()
