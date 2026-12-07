# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3747: an IGES face soup that closes only at a looser sewing tolerance than OCCT's default (a tilted pattern
instance stayed an open compound with no volume) is sewn at the first tolerance that closes it. Plain CPython with a
stand-in shape; the real file needs a headless probe."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import foamcad.cad  # noqa: E402,F401 - the import order the app uses
from foamcad.prep import handlers as H  # noqa: E402


class _Soup:
    """Closes when sewn at `closes_at` mm or looser; records the tolerances tried."""

    def __init__(self, closes_at, tried):
        self.closes_at, self.tried, self.Shells = closes_at, tried, []

    def copy(self):
        return _Soup(self.closes_at, self.tried)

    def sewShape(self, tolerance=1e-6):
        self.tried.append(tolerance)
        closed = self.closes_at is not None and tolerance >= self.closes_at
        self.Shells = [types.SimpleNamespace(isClosed=lambda: closed)]


class IgesSewTolerance(unittest.TestCase):
    def test_default_first(self):
        tried = []
        self.assertIsNotNone(H._closed_shells(_Soup(1e-6, tried)))
        self.assertEqual(tried, [1e-6])

    def test_looser_tolerance_closes_the_instance(self):
        tried = []
        self.assertIsNotNone(H._closed_shells(_Soup(5e-4, tried)))
        self.assertEqual(tried, [1e-6, 1e-4, 1e-3])

    def test_never_closing_is_left_as_read(self):
        tried = []
        self.assertIsNone(H._closed_shells(_Soup(None, tried)))
        self.assertEqual(len(tried), len(H.IGES_SEW_TOLERANCES))
        self.assertLessEqual(max(t for t in H.IGES_SEW_TOLERANCES if t), 1e-2)


if __name__ == "__main__":
    unittest.main()
