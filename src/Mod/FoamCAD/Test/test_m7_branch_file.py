# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 D-B093-5: a restored checkpoint or an opened bundle is copied to a file named after its label."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.workflow import branch_file  # noqa: E402


class BranchFileTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def test_named_after_the_label_then_numbered(self):
        first = branch_file(self.folder, "Housing — restored")
        self.assertEqual(first.name, "Housing — restored.foamcad")
        first.write_bytes(b"x")
        self.assertEqual(branch_file(self.folder, "Housing — restored").name, "Housing — restored 2.foamcad")

    def test_characters_a_file_name_cannot_hold(self):
        self.assertEqual(branch_file(self.folder, 'a/b:c?').name, "a_b_c_.foamcad")
        self.assertEqual(branch_file(self.folder, " . ").name, "Branch.foamcad")
        self.assertLessEqual(len(branch_file(self.folder, "x" * 200).stem), 60)


if __name__ == "__main__":
    unittest.main()
