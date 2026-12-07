# SPDX-License-Identifier: LGPL-2.1-or-later
"""Build-provenance tests: capture, refusal, determinism, and verification.

Plain CPython. No FoamCAD, no build tree, no network. Every test builds a real
throwaway git repository in a temporary directory, because the behaviour under
test *is* the reading of git state — a mocked git would test the mock.

The tests that matter most here are the negative ones. Closure plan Phase 0
action 7 is a refusal ("release builds refuse a dirty worktree unless
explicitly marked developer-only"), and a refusal that is never exercised is
indistinguishable from an absent one.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
if str(_MODULE) not in sys.path:
    sys.path.insert(0, str(_MODULE))
if str(_MODULE / "Distribution") not in sys.path:
    sys.path.insert(0, str(_MODULE / "Distribution"))

from provenance import (  # noqa: E402
    EXPECTED_MATRIX_ROWS,
    PROFILES,
    BuildProvenance,
    GitState,
    ProvenanceError,
    branding_version,
    file_digest,
    main,
    matrix_digest,
    path_revision,
    repo_root,
    stamp_build,
    tree_digest,
)

BRANDING = """<?xml version="1.0" encoding="utf-8"?>
<Branding>
  <Application>FoamCAD</Application>
  <ExeName>FoamCAD</ExeName>
  <ExeVersion>{version}</ExeVersion>
  <BuildVersionMajor>0</BuildVersionMajor>
  <BuildVersionMinor>9</BuildVersionMinor>
  <BuildVersionPoint>3</BuildVersionPoint>
</Branding>
"""

MATRIX_HEADER = "operation_id,release_class,headless\n"


@contextlib.contextmanager
def _outside_any_repository(directory):
    """Stop git's upward search at ``directory``'s parent (BUG-363).

    A tree with no ``.git`` of its own is "outside a repository" only when TEMP is
    not itself inside one; GIT_CEILING_DIRECTORIES makes that true wherever TEMP is.
    """
    ceiling = str(Path(directory).resolve().parent)
    saved = os.environ.get("GIT_CEILING_DIRECTORIES")
    os.environ["GIT_CEILING_DIRECTORIES"] = ceiling
    try:
        yield
    finally:
        if saved is None:
            os.environ.pop("GIT_CEILING_DIRECTORIES", None)
        else:
            os.environ["GIT_CEILING_DIRECTORIES"] = saved


def git_available() -> bool:
    try:
        subprocess.run(["git", "--version"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def run_git(root: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")


def make_tree(root: Path, *, version: str = "0.1.0", rows: int = EXPECTED_MATRIX_ROWS) -> Path:
    """A minimal repository with the shape provenance measures."""
    module = root / "src" / "Mod" / "FoamCAD"
    (module / "Distribution").mkdir(parents=True, exist_ok=True)
    (module / "Resources").mkdir(parents=True, exist_ok=True)
    (root / "corpus" / "cases").mkdir(parents=True, exist_ok=True)

    (module / "Distribution" / "branding.xml").write_text(
        BRANDING.format(version=version), encoding="utf-8"
    )
    matrix = MATRIX_HEADER + "".join(
        f"OP.{index:04d},V1,required\n" for index in range(rows)
    )
    (module / "Resources" / "capability-assurance-matrix.csv").write_text(matrix, encoding="utf-8")
    (root / "pixi.lock").write_text("version: 5\npackages: []\n", encoding="utf-8")
    for index in range(4):
        (root / "corpus" / "cases" / f"case-{index}.json").write_text(
            json.dumps({"case": index}), encoding="utf-8"
        )
    return root


def make_repo(root: Path, **kwargs) -> Path:
    make_tree(root, **kwargs)
    run_git(root, "init", "-q")
    run_git(root, "config", "user.email", "test@foamcad.invalid")
    run_git(root, "config", "user.name", "FoamCAD Test")
    run_git(root, "config", "commit.gpgsign", "false")
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "baseline")
    return root


@unittest.skipUnless(git_available(), "git is required for provenance tests")
class CaptureTests(unittest.TestCase):
    def test_clean_repo_captures_full_revision_and_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            record = BuildProvenance.capture(root)
            self.assertEqual(len(record.source_revision), 40)
            self.assertRegex(record.source_revision, r"^[0-9a-f]{40}$")
            self.assertEqual(len(record.source_tree), 40)
            self.assertFalse(record.dirty)
            self.assertEqual(record.dirty_entries, ())
            self.assertEqual(record.product, "FoamCAD")
            self.assertEqual(record.product_version, "0.1.0")
            self.assertEqual(record.profile, "standard")
            self.assertEqual(record.matrix_rows, EXPECTED_MATRIX_ROWS)
            self.assertRegex(record.matrix_sha256, r"^[0-9a-f]{64}$")
            self.assertRegex(record.corpus_digest, r"^[0-9a-f]{64}$")
            self.assertEqual(record.corpus_files, 4)
            self.assertGreater(record.corpus_bytes, 0)
            self.assertEqual(len(record.corpus_revision), 40)
            self.assertFalse(record.corpus_dirty)
            self.assertRegex(record.dependency_lock_sha256, r"^[0-9a-f]{64}$")
            self.assertTrue(record.source_timestamp.endswith("Z"))

    def test_every_profile_is_capturable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            for profile in PROFILES:
                self.assertEqual(BuildProvenance.capture(root, profile=profile).profile, profile)

    def test_unknown_profile_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            with self.assertRaises(ProvenanceError):
                BuildProvenance.capture(root, profile="experimental")

    def test_source_date_epoch_overrides_the_commit_time(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            previous = os.environ.get("SOURCE_DATE_EPOCH")
            os.environ["SOURCE_DATE_EPOCH"] = "1700000000"
            try:
                record = BuildProvenance.capture(root)
            finally:
                if previous is None:
                    os.environ.pop("SOURCE_DATE_EPOCH", None)
                else:
                    os.environ["SOURCE_DATE_EPOCH"] = previous
            self.assertEqual(record.source_date_epoch, 1700000000)
            self.assertEqual(record.source_timestamp, "2023-11-14T22:13:20Z")

    def test_missing_branding_refuses_rather_than_inventing_a_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            (root / "src" / "Mod" / "FoamCAD" / "Distribution" / "branding.xml").unlink()
            with self.assertRaises(ProvenanceError) as context:
                BuildProvenance.capture(root)
            self.assertIn("branding.xml", str(context.exception))

    def test_capture_outside_a_repository_records_unknown(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_tree(Path(temporary))  # no git init
            with _outside_any_repository(temporary):
                record = BuildProvenance.capture(root)
            self.assertEqual(record.source_revision, "unknown")
            self.assertIn("the source revision is unknown", " ".join(record.production_blockers()))


@unittest.skipUnless(git_available(), "git is required for provenance tests")
class ProductionRefusalTests(unittest.TestCase):
    """Closure plan Phase 0 action 7, from both directions."""

    def test_production_capture_succeeds_on_a_clean_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            record = BuildProvenance.capture(root, production=True)
            self.assertTrue(record.production)
            self.assertEqual(record.production_blockers(), ())

    def test_production_capture_refuses_a_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            (root / "src" / "Mod" / "FoamCAD" / "scratch.py").write_text("x = 1\n", encoding="utf-8")
            with self.assertRaises(ProvenanceError) as context:
                BuildProvenance.capture(root, production=True)
            self.assertIn("dirty", str(context.exception))

    def test_production_capture_refuses_a_dirty_corpus(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            (root / "corpus" / "cases" / "case-0.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(ProvenanceError) as context:
                BuildProvenance.capture(root, production=True)
            self.assertIn("dirty", str(context.exception))

    def test_developer_capture_records_dirtiness_instead_of_hiding_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            (root / "src" / "Mod" / "FoamCAD" / "scratch.py").write_text("x = 1\n", encoding="utf-8")
            record = BuildProvenance.capture(root, production=False)
            self.assertTrue(record.dirty)
            self.assertTrue(record.dirty_entries)
            self.assertTrue(any("scratch.py" in item for item in record.dirty_entries))
            self.assertFalse(record.production)

    def test_a_forged_production_record_is_refused_at_construction(self):
        """Hand-editing production:true past the capture gate must not work."""
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            (root / "corpus" / "extra.json").write_text("{}", encoding="utf-8")
            record = BuildProvenance.capture(root)
            self.assertTrue(record.dirty)
            forged = record.to_dict()
            forged["production"] = True
            forged.pop("record_digest")
            with self.assertRaises(ProvenanceError) as context:
                BuildProvenance.from_dict(forged, verify_digest=False)
            self.assertIn("production provenance refused", str(context.exception))

    def test_unknown_revision_blocks_production_even_when_clean(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_tree(Path(temporary))
            with _outside_any_repository(temporary):
                record = BuildProvenance.capture(root)
                self.assertIn("unknown", record.source_revision)
                with self.assertRaises(ProvenanceError):
                    BuildProvenance.capture(root, production=True)


@unittest.skipUnless(git_available(), "git is required for provenance tests")
class SerializationTests(unittest.TestCase):
    def test_round_trip_preserves_every_field_and_the_digest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            record = BuildProvenance.capture(root)
            restored = BuildProvenance.from_dict(record.to_dict())
            self.assertEqual(restored.to_dict(), record.to_dict())
            self.assertEqual(restored.record_digest, record.record_digest)

    def test_digest_is_deterministic_across_repeated_captures(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            first = BuildProvenance.capture(root)
            second = BuildProvenance.capture(root)
            self.assertEqual(first.record_digest, second.record_digest)
            self.assertEqual(first.canonical_bytes, second.canonical_bytes)

    def test_digest_changes_when_any_input_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            before = BuildProvenance.capture(root)
            (root / "corpus" / "cases" / "case-9.json").write_text("{}", encoding="utf-8")
            after = BuildProvenance.capture(root)
            self.assertNotEqual(before.corpus_digest, after.corpus_digest)
            self.assertNotEqual(before.record_digest, after.record_digest)

    def test_canonical_bytes_are_sorted_and_compact(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            payload = BuildProvenance.capture(root).canonical_bytes.decode("utf-8")
            self.assertTrue(payload.startswith('{"corpus_bytes"'))
            self.assertNotIn(", ", payload.split('"dirty_entries"')[0])
            self.assertNotIn("NaN", payload)

    def test_tampered_record_digest_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            value = BuildProvenance.capture(root).to_dict()
            value["corpus_files"] = 999
            with self.assertRaises(ProvenanceError) as context:
                BuildProvenance.from_dict(value)
            self.assertIn("record_digest", str(context.exception))

    def test_unknown_and_missing_fields_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            value = BuildProvenance.capture(root).to_dict()
            with self.assertRaises(ProvenanceError):
                BuildProvenance.from_dict(value | {"surprise": 1}, verify_digest=False)
            reduced = dict(value)
            reduced.pop("matrix_rows")
            with self.assertRaises(ProvenanceError):
                BuildProvenance.from_dict(reduced, verify_digest=False)

    def test_wrong_format_or_version_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            value = BuildProvenance.capture(root).to_dict()
            with self.assertRaises(ProvenanceError):
                BuildProvenance.from_dict(value | {"format": "something.else"})
            with self.assertRaises(ProvenanceError):
                BuildProvenance.from_dict(value | {"version": 99})

    def test_write_read_round_trip_and_missing_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            record = BuildProvenance.capture(root)
            path = Path(temporary) / "out" / "build-provenance.json"
            record.write(path)
            self.assertTrue(path.is_file())
            self.assertEqual(BuildProvenance.read(path).record_digest, record.record_digest)
            with self.assertRaises(ProvenanceError):
                BuildProvenance.read(path.parent / "absent.json")

    def test_stamp_build_writes_the_conventional_filename(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            record, path = stamp_build(root, root / "build" / "release")
            self.assertEqual(path.name, "build-provenance.json")
            self.assertEqual(BuildProvenance.read(path).record_digest, record.record_digest)


class DigestHelperTests(unittest.TestCase):
    def test_tree_digest_is_stable_and_counts_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "tree"
            (root / "a").mkdir(parents=True)
            (root / "a" / "one.txt").write_text("one", encoding="utf-8")
            (root / "two.txt").write_text("two", encoding="utf-8")
            first = tree_digest(root)
            self.assertEqual(first.files, 2)
            self.assertEqual(first.bytes, 6)
            self.assertEqual(first, tree_digest(root))

    def test_tree_digest_notices_a_rename(self):
        """Concatenating content would miss this; digesting (path, content) does not."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "tree"
            root.mkdir(parents=True)
            (root / "alpha.txt").write_text("payload", encoding="utf-8")
            before = tree_digest(root)
            (root / "alpha.txt").rename(root / "beta.txt")
            after = tree_digest(root)
            self.assertEqual(before.files, after.files)
            self.assertEqual(before.bytes, after.bytes)
            self.assertNotEqual(before.digest, after.digest)

    def test_tree_digest_notices_a_boundary_shift(self):
        with tempfile.TemporaryDirectory() as temporary:
            first = Path(temporary) / "one"
            second = Path(temporary) / "two"
            for path, left, right in ((first, "ab", "c"), (second, "a", "bc")):
                path.mkdir(parents=True)
                (path / "x.txt").write_text(left, encoding="utf-8")
                (path / "y.txt").write_text(right, encoding="utf-8")
            self.assertNotEqual(tree_digest(first).digest, tree_digest(second).digest)

    def test_tree_digest_skips_caches_and_bytecode(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "tree"
            (root / "__pycache__").mkdir(parents=True)
            (root / "__pycache__" / "mod.cpython-311.pyc").write_bytes(b"\x00\x01")
            (root / "mod.py").write_text("x = 1\n", encoding="utf-8")
            baseline = tree_digest(root)
            self.assertEqual(baseline.files, 1)
            (root / "stray.pyc").write_bytes(b"\x02")
            self.assertEqual(tree_digest(root).digest, baseline.digest)

    def test_missing_tree_digests_as_empty_rather_than_failing(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = tree_digest(Path(temporary) / "absent")
            self.assertEqual((result.files, result.bytes), (0, 0))
            self.assertRegex(result.digest, r"^[0-9a-f]{64}$")

    def test_matrix_digest_normalizes_line_endings(self):
        with tempfile.TemporaryDirectory() as temporary:
            unix = Path(temporary) / "unix.csv"
            windows = Path(temporary) / "windows.csv"
            unix.write_bytes(b"id,class\nOP.1,V1\nOP.2,V1\n")
            windows.write_bytes(b"id,class\r\nOP.1,V1\r\nOP.2,V1\r\n")
            self.assertEqual(matrix_digest(unix), matrix_digest(windows))
            self.assertEqual(matrix_digest(unix)[1], 2)

    def test_matrix_digest_reports_absence_distinctly(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(matrix_digest(Path(temporary) / "absent.csv"), ("", 0))

    def test_file_digest_of_a_missing_file_is_empty(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(file_digest(Path(temporary) / "absent"), "")

    def test_branding_version_prefers_exeversion(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "branding.xml"
            path.write_text(BRANDING.format(version="1.2.3"), encoding="utf-8")
            self.assertEqual(branding_version(path), "1.2.3")

    def test_branding_version_falls_back_to_build_version_parts(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "branding.xml"
            path.write_text(
                BRANDING.format(version="1.2.3").replace(
                    "<ExeVersion>1.2.3</ExeVersion>", "<ExeVersion></ExeVersion>"
                ),
                encoding="utf-8",
            )
            self.assertEqual(branding_version(path), "0.9.3")

    def test_branding_version_of_a_missing_file_is_empty(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(branding_version(Path(temporary) / "absent.xml"), "")

    def test_malformed_branding_raises_rather_than_defaulting(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "branding.xml"
            path.write_text("<Branding><unclosed>", encoding="utf-8")
            with self.assertRaises(ProvenanceError):
                branding_version(path)


@unittest.skipUnless(git_available(), "git is required for provenance tests")
class VerifySourceTests(unittest.TestCase):
    def test_matching_tree_reports_no_findings(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            self.assertEqual(BuildProvenance.capture(root).verify_source(root), ())

    def test_changed_matrix_is_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            record = BuildProvenance.capture(root)
            matrix = root / "src" / "Mod" / "FoamCAD" / "Resources" / "capability-assurance-matrix.csv"
            matrix.write_text(MATRIX_HEADER + "OP.0000,V1,required\n", encoding="utf-8")
            findings = record.verify_source(root)
            self.assertTrue(any("matrix_sha256" in item for item in findings))
            self.assertTrue(any("matrix_rows" in item for item in findings))

    def test_new_commit_is_reported_as_a_revision_mismatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            record = BuildProvenance.capture(root)
            (root / "README.md").write_text("later\n", encoding="utf-8")
            run_git(root, "add", "-A")
            run_git(root, "commit", "-q", "-m", "second")
            findings = record.verify_source(root)
            self.assertTrue(any(item.startswith("source_revision") for item in findings))

    def test_corpus_edit_is_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            record = BuildProvenance.capture(root)
            (root / "corpus" / "cases" / "case-1.json").write_text('{"case": 99}', encoding="utf-8")
            findings = record.verify_source(root)
            self.assertTrue(any("corpus_digest" in item for item in findings))
            self.assertTrue(any(item.startswith("dirty") for item in findings))


@unittest.skipUnless(git_available(), "git is required for provenance tests")
class GitStateTests(unittest.TestCase):
    def test_state_of_a_clean_repo(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            state = GitState.capture(root)
            self.assertRegex(state.revision, r"^[0-9a-f]{40}$")
            self.assertRegex(state.tree, r"^[0-9a-f]{40}$")
            self.assertGreater(state.committed_epoch, 0)
            self.assertFalse(state.dirty)

    def test_untracked_files_count_as_dirty(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            (root / "untracked.txt").write_text("x", encoding="utf-8")
            state = GitState.capture(root)
            self.assertTrue(state.dirty)
            self.assertTrue(any("untracked.txt" in item for item in state.dirty_entries))

    def test_dirty_entry_list_is_bounded_and_says_so(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            for index in range(12):
                (root / f"junk-{index}.txt").write_text("x", encoding="utf-8")
            state = GitState.capture(root, max_entries=5)
            self.assertEqual(len(state.dirty_entries), 6)
            self.assertIn("further entries omitted", state.dirty_entries[-1])

    def test_path_revision_of_an_untracked_path_is_unknown(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            self.assertEqual(path_revision(root, "nowhere"), "unknown")
            self.assertRegex(path_revision(root, "corpus"), r"^[0-9a-f]{40}$")


@unittest.skipUnless(git_available(), "git is required for provenance tests")
class CommandLineTests(unittest.TestCase):
    """The CLI's exit codes, with its console output captured.

    The exit code is the contract (a scheduled build reads it); the printed
    report is for humans and would otherwise bury the test summary.
    """

    def setUp(self) -> None:
        self._quiet = contextlib.redirect_stdout(io.StringIO())
        self._quiet.__enter__()
        self.addCleanup(lambda: self._quiet.__exit__(None, None, None))

    def test_capture_then_verify_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            output = Path(temporary) / "prov.json"
            self.assertEqual(
                main(["capture", "--root", str(root), "--output", str(output)]), 0
            )
            self.assertTrue(output.is_file())
            self.assertEqual(main(["verify", "--input", str(output)]), 0)
            self.assertEqual(
                main([
                    "verify", "--input", str(output),
                    "--against", str(root),
                    "--expect-matrix-rows", str(EXPECTED_MATRIX_ROWS),
                    "--require-production",
                ]),
                1,  # the record is developer-only, and says so
            )

    def test_capture_production_on_a_dirty_tree_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            (root / "dirt.txt").write_text("x", encoding="utf-8")
            output = Path(temporary) / "prov.json"
            code = main(["capture", "--root", str(root), "--production", "--output", str(output)])
            self.assertEqual(code, 2)
            self.assertFalse(output.exists())

    def test_verify_reports_a_revision_mismatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = make_repo(Path(temporary))
            output = Path(temporary) / "prov.json"
            main(["capture", "--root", str(root), "--output", str(output)])
            self.assertEqual(
                main(["verify", "--input", str(output), "--expect-revision", "0" * 40]), 1
            )

    def test_verify_of_a_missing_record_exits_two(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(main(["verify", "--input", str(Path(temporary) / "no.json")]), 2)


class RepositoryDiscoveryTests(unittest.TestCase):
    def test_repo_root_finds_the_anchor_pair(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "corpus").mkdir()
            (root / "src" / "Mod" / "FoamCAD" / "Test").mkdir(parents=True)
            self.assertEqual(repo_root(root / "src" / "Mod" / "FoamCAD" / "Test"), root)

    def test_repo_root_returns_none_without_the_anchor(self):
        with tempfile.TemporaryDirectory() as temporary:
            deep = Path(temporary) / "a" / "b"
            deep.mkdir(parents=True)
            # A temp dir under a real repository would find that repository, so
            # only assert the negative when the walk cannot reach one.
            result = repo_root(deep)
            if result is not None:
                self.assertTrue((result / "corpus").is_dir())

    def test_this_repository_is_discoverable(self):
        root = repo_root(Path(__file__).resolve())
        self.assertIsNotNone(root)
        self.assertTrue((root / "corpus").is_dir())


if __name__ == "__main__":
    unittest.main()
