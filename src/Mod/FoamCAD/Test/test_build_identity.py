# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-411/562: the offload build stamp compares the module tree digest, not the git short hash."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "build_identity", Path(__file__).resolve().parents[1] / "Host" / "build_identity.py")
build_identity = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(build_identity)


def _module(digest):
    folder = tempfile.TemporaryDirectory()
    if digest is not None:
        Path(folder.name, ".build_manifest.json").write_text(
            json.dumps({"schema": 1, "tree_digest": digest, "files": {}}), encoding="utf-8")
    return folder


class BuildIdentity(unittest.TestCase):
    def test_two_binaries_of_one_tree_agree_despite_different_git_hashes(self):
        with _module("abc123") as folder:
            host = build_identity.build_identity(folder, ("1", "1", "1", "1000", "2026", "a23dfe724e"))
            worker = build_identity.build_identity(folder, ("1", "1", "1", "1000", "2026", "c874764ddb"))
        self.assertEqual(host, worker)
        self.assertIn("abc123", host)

    def test_a_different_module_tree_differs(self):
        with _module("abc123") as a, _module("def456") as b:
            self.assertNotEqual(build_identity.build_identity(a, ("1", "1", "1")),
                                build_identity.build_identity(b, ("1", "1", "1")))

    def test_a_different_foamcad_version_differs(self):
        with _module("abc123") as folder:
            self.assertNotEqual(build_identity.build_identity(folder, ("1", "1", "1")),
                                build_identity.build_identity(folder, ("1", "2", "0")))

    def test_no_manifest_falls_back_to_the_version_alone(self):
        with _module(None) as folder:
            self.assertEqual(build_identity.build_identity(folder, ("1", "1", "1", "x")), "1.1.1|")

    def test_unreadable_manifest_is_treated_as_missing(self):
        with _module(None) as folder:
            Path(folder, ".build_manifest.json").write_text("{not json", encoding="utf-8")
            self.assertEqual(build_identity.build_identity(folder, ("1", "1", "1")), "1.1.1|")


if __name__ == "__main__":
    unittest.main()
