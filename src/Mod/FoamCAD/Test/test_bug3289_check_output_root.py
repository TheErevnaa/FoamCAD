# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3289: checks that write under an output folder get one under plain FoamCADCmd too.

run_checks.py hands a check its output folder as ``sys.argv[1]``; plain ``FoamCADCmd x_check.py`` puts the script
itself there, so the checks below made a folder under the script's path and stopped with WinError 183.
``_native.check_output_root`` keeps a given folder and makes a temporary one otherwise.
"""
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

TEST = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST))

from _native import check_output_root  # noqa: E402

CHECKS = ("mcp_batch_matrix_check.py", "mcp_manipulation_check.py", "mcp_operation_examples_check.py",
          "mcp_plan_check.py", "mcp_surface_ops_matrix_check.py", "mcp_surfacing_check.py",
          "mcp_thicken_t2_check.py", "region_docname_check.py")


class CheckOutputRootTest(unittest.TestCase):
    def root(self, argv):
        with mock.patch.object(sys, "argv", argv):
            return check_output_root()

    def test_run_checks_folder_is_kept(self):
        folder = str(TEST.parent / "some-output")
        self.assertEqual(self.root([r"C:\t\x_check.py", folder]), Path(folder).resolve())

    def test_plain_foamcadcmd_gets_a_temporary_folder(self):
        script = str(TEST / "mcp_plan_check.py")
        got = self.root([r"C:\rt\bin\FoamCADCmd.exe", script])
        self.assertTrue(got.is_dir(), got)
        self.assertNotIn(TEST, got.parents)
        got.rmdir()

    def test_no_argument_or_an_empty_one_gets_a_temporary_folder(self):
        for argv in (["x_check.py"], ["x_check.py", ""]):
            got = self.root(argv)
            self.assertTrue(got.is_dir(), (argv, got))
            got.rmdir()

    def test_the_checks_take_their_folder_from_the_helper(self):
        raw = [name for name in CHECKS
               if re.search(r"Path\(sys\.argv\[1\]\)", (TEST / name).read_text(encoding="utf-8"))
               or "check_output_root()" not in (TEST / name).read_text(encoding="utf-8")]
        self.assertEqual(raw, [])


if __name__ == "__main__":
    unittest.main()
