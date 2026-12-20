# SPDX-License-Identifier: LGPL-2.1-or-later
"""Facade dispatch infra fixes (BUG-543). Plain CPython; the geometry parts are in infra_dispatch_native_check.py."""
import unittest

from foamcad.facade import dispatch


class TestReadOnlyCommands(unittest.TestCase):
    def test_continuity_analysis_is_read_only(self):
        self.assertIn("CAD.ANALYZE.CONTINUITY", dispatch.READ_ONLY_OPERATIONS)

    def test_revision_compare_is_read_only(self):
        """D-B027-4: each Compare added a revision, so the lists it compares grew with every click."""
        self.assertIn("DOC.REVISION.COMPARE", dispatch.READ_ONLY_OPERATIONS)

    def test_package_validation_is_read_only(self):
        """D-B036-1: Validate Package is a report; each run moved the head and marked the model changed."""
        self.assertIn("PUB.VALIDATE_PACKAGE", dispatch.READ_ONLY_OPERATIONS)

    def test_foammesh_handover_is_read_only(self):
        """D-B037-3: the hand-over after the save marked the just-saved document changed."""
        self.assertIn("PUB.FOAMMESH_HANDOVER", dispatch.READ_ONLY_OPERATIONS)

    def test_a_mutation_is_not_read_only(self):
        self.assertNotIn("DIRECT.PULL.PLANAR", dispatch.READ_ONLY_OPERATIONS)


if __name__ == "__main__":
    unittest.main()
