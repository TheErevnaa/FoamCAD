# SPDX-License-Identifier: LGPL-2.1-or-later
"""Facade dispatch infra fixes (BUG-543). Plain CPython; the geometry parts are in infra_dispatch_native_check.py."""
import unittest

from foamcad.facade import dispatch


class TestReadOnlyCommands(unittest.TestCase):
    def test_continuity_analysis_is_read_only(self):
        self.assertIn("CAD.ANALYZE.CONTINUITY", dispatch.READ_ONLY_OPERATIONS)

    def test_a_mutation_is_not_read_only(self):
        self.assertNotIn("DIRECT.PULL.PLANAR", dispatch.READ_ONLY_OPERATIONS)


if __name__ == "__main__":
    unittest.main()
