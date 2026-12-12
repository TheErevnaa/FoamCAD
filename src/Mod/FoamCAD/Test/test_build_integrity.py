# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-272/414/560: a half-copied build/release must be detected. Plain CPython."""
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Distribution"))

import build_integrity as bi  # noqa: E402
import locked_build  # noqa: E402

CMAKE = """set(FoamCAD_Core_SRCS
    foamcad/a.py
    foamcad/b.py  # comment
)
set(FoamCAD_Gui_SRCS
    Gui/g.py
)
set(FoamCAD_Other
    ignored.py
)
"""


def tree(root):
    src, bld = Path(root, "src"), Path(root, "build", "Mod", "FoamCAD")
    for base in (src, bld):
        for rel, text in (("foamcad/a.py", "A\n"), ("foamcad/b.py", "B\n"), ("Gui/g.py", "G\n")):
            (base / rel).parent.mkdir(parents=True, exist_ok=True)
            (base / rel).write_text(text)
    (src / "CMakeLists.txt").write_text(CMAKE)
    return src, bld


class Integrity(unittest.TestCase):
    def test_file_list_comes_from_cmake(self):
        with tempfile.TemporaryDirectory() as root:
            src, _ = tree(root)
            self.assertEqual(bi.copied_files(src), ["Gui/g.py", "foamcad/a.py", "foamcad/b.py"])

    def test_identical_tree_is_fresh(self):
        with tempfile.TemporaryDirectory() as root:
            src, bld = tree(root)
            self.assertTrue(bi.is_fresh(bi.compare(src, bld)))

    def test_stale_empty_and_missing_are_named(self):
        with tempfile.TemporaryDirectory() as root:
            src, bld = tree(root)
            (src / "foamcad/a.py").write_text("A changed\n")
            (bld / "foamcad/b.py").write_text("")
            (bld / "Gui/g.py").unlink()
            result = bi.compare(src, bld)
            self.assertEqual((result["stale"], result["empty"], result["missing"]),
                             (["foamcad/a.py"], ["foamcad/b.py"], ["Gui/g.py"]))
            text = bi.describe(result)
            for needle in ("foamcad/a.py", "foamcad/b.py", "Gui/g.py", "locked_build.py FoamCAD",
                           "--repair-copies"):
                self.assertIn(needle, text)

    def test_repair_removes_divergent_copies_even_with_newer_mtime(self):
        with tempfile.TemporaryDirectory() as root:
            src, bld = tree(root)
            (src / "foamcad/a.py").write_text("A changed\n")
            (bld / "foamcad/a.py").write_text("")  # build copy newer than src: ninja would keep it
            self.assertEqual(bi.repair_copies(src, bld, report=lambda m: None), ["foamcad/a.py"])
            self.assertFalse((bld / "foamcad/a.py").exists())

    def test_manifest_records_hashes_and_flags_drift(self):
        with tempfile.TemporaryDirectory() as root:
            src, bld = tree(root)
            manifest, result = bi.write_manifest(src, bld)
            self.assertTrue(manifest["identical_to_src"])
            self.assertEqual(len(manifest["files"]), 3)
            (src / "foamcad/b.py").write_text("B2\n")
            again, result = bi.write_manifest(src, bld)
            self.assertFalse(again["identical_to_src"])
            self.assertEqual(again["tree_digest"], manifest["tree_digest"])  # build copies unchanged

    def test_verify_copies_reports_failure_after_build(self):
        with tempfile.TemporaryDirectory() as root:
            src, bld = tree(root)
            (bld / "foamcad/a.py").write_text("")
            messages = []
            original = locked_build._module_dirs
            locked_build._module_dirs = lambda build_dir: (src, bld)
            try:
                self.assertFalse(locked_build.verify_copies(Path(root, "build"), messages.append))
            finally:
                locked_build._module_dirs = original
            self.assertIn("foamcad/a.py", "\n".join(messages))

    def test_every_list_of_all_srcs_is_tracked(self):
        # BUG-3011: the Translation and Test_Data lists were copied by CMake but never checked.
        text = (Path(__file__).resolve().parents[1] / "CMakeLists.txt").read_text(encoding="utf-8")
        block = text.split("set(FoamCAD_All_SRCS", 1)[1].split(")", 1)[0]
        refs = set(re.findall(r"\$\{(FoamCAD_\w+)\}", block))
        self.assertTrue(refs)
        self.assertEqual(refs - set(bi._ALWAYS), set())
        files = bi.copied_files(Path(__file__).resolve().parents[1])
        self.assertIn("Resources/translations/FoamCAD_de.qm", files)
        self.assertIn("Test/harness/route_diff.py", files)

    def test_require_fresh_ignores_trees_without_a_source(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(bi.require_fresh(root))


class SourceRevision(unittest.TestCase):
    """BUG-4063: the manifest names the source revision the build copies were made from."""

    def test_manifest_carries_the_revision_and_dirty_flag(self):
        with tempfile.TemporaryDirectory() as root:
            src, bld = tree(root)
            manifest, _result = bi.write_manifest(src, bld, revision=lambda _src: ("1cdc81ad5e" + "0" * 30, True))
            self.assertEqual((manifest["source_revision"][:10], manifest["source_dirty"]), ("1cdc81ad5e", True))

    def test_the_revision_is_read_from_git(self):
        calls = []

        def run(cmd, **_kw):
            calls.append(cmd)
            out = "abc123\n" if "rev-parse" in cmd else " M foamcad/a.py\n"
            return type("Done", (), {"returncode": 0, "stdout": out})()
        self.assertEqual(bi.source_revision("x", run=run), ("abc123", True))
        self.assertEqual(calls[0], ["git", "-C", "x", "rev-parse", "HEAD"])

    def test_no_git_is_an_empty_revision(self):
        def run(cmd, **_kw):
            raise FileNotFoundError("git")
        self.assertEqual(bi.source_revision("x", run=run), ("", False))
        self.assertEqual(bi.source_revision(tempfile.gettempdir()), ("", False))  # not a checkout

    @unittest.skipUnless((Path(__file__).resolve().parents[4] / ".git").exists(), "a copy of the source, no checkout")
    def test_this_checkout_has_a_head(self):
        head, _dirty = bi.source_revision(Path(__file__).resolve().parents[1])
        self.assertRegex(head, r"^[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
