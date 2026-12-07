# SPDX-License-Identifier: LGPL-2.1-or-later
"""Release-lab protocol, profile, corpus, soak, VM, integration, and approval tests."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path


MODULE = Path(__file__).resolve().parents[1]
DISTRIBUTION = MODULE / "Distribution"
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(DISTRIBUTION))

from foamcad.release.schemas import SchemaRegistry  # noqa: E402


def _load(name):  # test-hygiene-ok: registers each real Distribution module it loads under its own name, as an import would (they import each other)
    spec = importlib.util.spec_from_file_location(name, DISTRIBUTION / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


protocol = _load("release_protocol")
profiles = _load("profile_attestation")
corpus = _load("corpus_campaign")
release_soak = _load("release_soak")
windows = _load("windows_qualification")
package_export = _load("package_export")
approvals = _load("approval_records")
packages = _load("package_qualification")
migrations = _load("migration_qualification")
documentation = _load("documentation_audit")
candidates = _load("release_candidate")
confidentiality = _load("confidentiality_audit")
extensions = _load("extension_qualification")
findings = _load("finding_registry")
reproducibility = _load("artifact_reproducibility")
archives = _load("evidence_archive")
recovery = _load("recovery_drill")
invalidation = _load("release_invalidation")
operations = _load("operational_readiness")


def _json(path: Path, value: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", "utf-8")
    return path


def _sha(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


class TestReleaseProtocol(unittest.TestCase):
    def test_canonical_json_is_order_independent(self):
        self.assertEqual(protocol.canonical_json({"b": 2, "a": 1}), b'{"a":1,"b":2}')
        self.assertEqual(protocol.digest_value({"a": 1, "b": 2}), protocol.digest_value({"b": 2, "a": 1}))

    def test_canonical_json_refuses_nan(self):
        with self.assertRaises(ValueError):
            protocol.canonical_json({"bad": float("nan")})

    def test_identifier_validation_is_bounded(self):
        self.assertEqual(protocol.require_identifier("release.security:1"), "release.security:1")
        for value in ("", "1starts-with-number", "has space", "x" * 129):
            with self.subTest(value=value), self.assertRaises(protocol.ProtocolError):
                protocol.require_identifier(value)

    def test_sha256_requires_lowercase_exact_digest(self):
        self.assertEqual(protocol.require_sha256("a" * 64), "a" * 64)
        for value in ("A" * 64, "a" * 63, "g" * 64, None):
            with self.subTest(value=value), self.assertRaises(protocol.ProtocolError):
                protocol.require_sha256(value)

    def test_safe_relative_refuses_escape_drive_and_backslash(self):
        self.assertEqual(protocol.safe_relative("logs/result.json").as_posix(), "logs/result.json")
        for value in ("../secret", "/absolute", "C:/drive", "a\\b", "a/./b"):
            with self.subTest(value=value), self.assertRaises(protocol.ProtocolError):
                protocol.safe_relative(value)

    def test_rooted_path_stays_inside_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(protocol.rooted_path(root, "a/b"), (root / "a/b").resolve())
            with self.assertRaises(protocol.ProtocolError):
                protocol.rooted_path(root, "../outside")

    def test_atomic_json_round_trip_and_no_temporary_leak(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "deep" / "result.json"
            protocol.atomic_json(path, {"value": 3})
            self.assertEqual(json.loads(path.read_text("utf-8")), {"value": 3})
            self.assertFalse(list(path.parent.glob(".*.tmp-*")))

    def test_load_json_rejects_array_and_wrong_format(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            array = root / "array.json"
            array.write_text("[]", "utf-8")
            with self.assertRaises(protocol.ProtocolError):
                protocol.load_json(array)
            value = _json(root / "value.json", {"format": "one"})
            with self.assertRaises(protocol.ProtocolError):
                protocol.load_json(value, expected_format="two")

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink unavailable")
    def test_load_json_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = _json(root / "target.json", {"ok": True})
            link = root / "link.json"
            try:
                os.symlink(target, link)
            except OSError:
                self.skipTest("symlink privilege unavailable")
            with self.assertRaises(protocol.ProtocolError):
                protocol.load_json(link)

    def test_evidence_reference_detects_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _json(root / "evidence.json", {"format": "test", "status": "pass"})
            reference = protocol.EvidenceReference.capture(root, path)
            self.assertEqual(reference.verify(root), ())
            path.write_text("{}", "utf-8")
            self.assertTrue(reference.verify(root))

    def test_run_command_captures_success_and_output_digests(self):
        with tempfile.TemporaryDirectory() as directory:
            result = protocol.run_command(
                [sys.executable, "-c", "print('release-lab')"], cwd=directory,
                environment=protocol.clean_environment(), timeout_s=10,
            )
            self.assertTrue(result.ok)
            self.assertIn("release-lab", result.stdout_tail)
            self.assertEqual(len(result.stdout_sha256), 64)

    def test_run_command_kills_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            result = protocol.run_command(
                [sys.executable, "-c", "import time; time.sleep(10)"], cwd=directory,
                environment=protocol.clean_environment(), timeout_s=0.1,
            )
            self.assertTrue(result.timed_out)
            self.assertFalse(result.ok)

    def test_clean_environment_rejects_invalid_override(self):
        with self.assertRaises(protocol.ProtocolError):
            protocol.clean_environment({"BAD-NAME": "x"})

    def test_digest_set_detects_duplicate_case_paths(self):
        records = [
            {"path": "A/file", "size": 1, "sha256": "a" * 64},
            {"path": "a/FILE", "size": 1, "sha256": "b" * 64},
        ]
        failures = protocol.validate_digest_set(records)
        self.assertTrue(any("duplicate" in item for item in failures))


class ProfileFixture:
    def __init__(self, root: Path, label: str, revision: str = "a" * 40, dirty: bool = False):
        self.root = root
        self.label = label
        self.revision = revision
        self.dirty = dirty

    def profile(self, name: str, payload: bytes = b"binary") -> dict:
        install = self.root / self.label / "install" / name
        command = install / "bin" / "FoamCADCmd.exe"
        command.parent.mkdir(parents=True, exist_ok=True)
        command.write_bytes(payload + name.encode())
        (install / "Mod" / "FoamCAD").mkdir(parents=True)
        (install / "Mod" / "FoamCAD" / "core.py").write_text("# core\n", "utf-8")
        gui = name != "worker"
        if gui:
            (install / "Mod" / "FoamCAD" / "Gui").mkdir()
            (install / "Mod" / "FoamCAD" / "InitGui.py").write_text("# gui\n", "utf-8")
        return {
            "format": "foamcad.profile-build-evidence", "version": 1,
            "profile": name, "production": True, "install": str(install), "ok": True,
            "provenance": {
                "source_revision": self.revision, "branch": "release/v1",
                "source_dirty": self.dirty,
            },
            "commands": [
                {"name": "configure", "command": ["cmake", f"-DFOAMCAD_PROFILE={name}"], "returncode": 0},
                {"name": "build", "command": ["cmake", "--build", str(self.root / self.label / "build" / name)], "returncode": 0},
                {"name": "install", "command": ["cmake", "--install", str(self.root / self.label / "build" / name)], "returncode": 0},
            ],
            "verification": {
                "profile": name, "cache_profile": name,
                "command_sha256": protocol.digest_file(command),
                "foamcad_gui_present": gui, "forbidden": [],
            },
        }

    def matrix(self, path: Path | None = None, payload: bytes = b"binary") -> Path:
        value = {
            "format": "foamcad.profile-build-matrix", "version": 1,
            "overall_ok": True,
            "profiles": [self.profile(name, payload) for name in profiles.REQUIRED_PROFILES],
        }
        return _json(path or self.root / self.label / "profile-build-matrix.json", value)


class TestProfileAttestation(unittest.TestCase):
    def test_two_independent_matching_matrices_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = ProfileFixture(root, "first").matrix()
            second = ProfileFixture(root, "second").matrix()
            result = profiles.audit_matrices(first, second)
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["summary"]["independently_reproduced"], 3)

    def test_missing_independent_matrix_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = ProfileFixture(root, "first").matrix()
            result = profiles.audit_matrices(first)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("independent" in item for item in result["failures"]))

    def test_dirty_production_profile_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = ProfileFixture(root, "first", dirty=True).matrix()
            second = ProfileFixture(root, "second", dirty=True).matrix()
            result = profiles.audit_matrices(first, second)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("dirty" in item for item in result["failures"]))

    def test_developer_mode_can_assess_dirty_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = ProfileFixture(root, "first", dirty=True).matrix()
            second = ProfileFixture(root, "second", dirty=True).matrix()
            result = profiles.audit_matrices(first, second, require_production=False)
            self.assertEqual(result["status"], "pass")

    def test_revision_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = ProfileFixture(root, "first", revision="a" * 40).matrix()
            second = ProfileFixture(root, "second", revision="b" * 40).matrix()
            result = profiles.audit_matrices(first, second)
            self.assertTrue(any("revision" in item for item in result["failures"]))

    def test_binary_mismatch_fails_reproducibility(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = ProfileFixture(root, "first").matrix(payload=b"one")
            second = ProfileFixture(root, "second").matrix(payload=b"two")
            result = profiles.audit_matrices(first, second)
            self.assertEqual(result["summary"]["independently_reproduced"], 0)

    def test_worker_gui_payload_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = ProfileFixture(root, "one")
            record = fixture.profile("worker")
            record["verification"]["foamcad_gui_present"] = True
            result = profiles.assess_profile(record)
            self.assertEqual(result.status, "fail")
            self.assertTrue(any("GUI" in item for item in result.failures))

    def test_missing_command_binary_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = ProfileFixture(root, "one")
            record = fixture.profile("standard")
            Path(record["install"], "bin", "FoamCADCmd.exe").unlink()
            result = profiles.assess_profile(record)
            self.assertEqual(result.status, "fail")

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink unavailable")
    def test_symlink_in_install_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = ProfileFixture(root, "one")
            record = fixture.profile("standard")
            target = Path(record["install"], "Mod", "FoamCAD", "core.py")
            link = target.with_name("linked.py")
            try:
                os.symlink(target, link)
            except OSError:
                self.skipTest("symlink privilege unavailable")
            result = profiles.assess_profile(record)
            self.assertEqual(result.status, "fail")

    def test_duplicate_profile_in_matrix_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = ProfileFixture(root, "one")
            record = fixture.profile("standard")
            path = _json(root / "bad.json", {
                "format": "foamcad.profile-build-matrix", "version": 1,
                "profiles": [record, record],
            })
            with self.assertRaises(profiles.ProfileAttestationError):
                profiles.audit_matrices(path)


def _corpus_evidence(root: Path, index: int, *, dirty=False, changed_check=False) -> Path:
    command = root / "FoamCADCmd.exe"
    command.write_bytes(b"same executable")
    names = sorted(corpus.REQUIRED_CHECKS | {"fc11_release_check.py"})
    checks = []
    for position, name in enumerate(names):
        passes = 2 if changed_check and index == 3 and position == 0 else 1
        checks.append({
            "check": name, "passes": passes, "fails": 0, "returncode": 0,
            "timed_out": False, "ok": True,
        })
    value = {
        "overall_ok": True, "checks": checks,
        "checks_total": len(checks), "checks_passed": len(checks),
        "foamcadcmd": str(command),
        "provenance": {"source_revision": "a" * 40, "branch": "release/v1", "dirty": dirty},
        "units": {"ok": True, "returncode": 0, "summary": "Ran 747 tests in 1.0s"},
    }
    return _json(root / f"evidence-{index}.json", value)


class TestCorpusCampaign(unittest.TestCase):
    def test_campaign_temp_is_outside_nested_repositories(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            outer = base / "outer"
            root = outer / "nested"
            (outer / ".git").mkdir(parents=True)
            (root / ".git").mkdir(parents=True)
            temporary = corpus._temporary_root_outside_repositories(root, "campaign", 7)
            # BUG-363: TEMP itself may sit inside a repository (Plan/...), so the
            # outermost enclosing repository is found from the fixture, not assumed
            # to be `outer`.
            outermost = [p for p in (outer, *outer.parents) if (p / ".git").exists()][-1]
            self.assertFalse(temporary.is_relative_to(outermost))
            self.assertFalse(temporary.is_relative_to(outer))
            self.assertEqual(temporary, outermost.parent / ".foamcad-release-temp" / "campaign-7")

    def test_three_matching_clean_repetitions_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [_corpus_evidence(root, index) for index in range(1, 4)]
            result = corpus.assess_existing(paths)
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["summary"]["passed_repetitions"], 3)

    def test_fewer_than_three_repetitions_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(corpus.CorpusCampaignError):
                corpus.assess_existing([_corpus_evidence(root, 1)])

    def test_dirty_repetitions_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = corpus.assess_existing([_corpus_evidence(root, i, dirty=True) for i in range(1, 4)])
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("dirty" in item for item in result["failures"]))

    def test_changed_check_observation_is_flaky(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [_corpus_evidence(root, i, changed_check=True) for i in range(1, 4)]
            result = corpus.assess_existing(paths)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(result["check_stability"]["flaky_checks"])

    def test_missing_required_check_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [_corpus_evidence(root, i) for i in range(1, 4)]
            value = json.loads(paths[1].read_text("utf-8"))
            value["checks"] = value["checks"][1:]
            value["checks_total"] -= 1
            value["checks_passed"] -= 1
            _json(paths[1], value)
            result = corpus.assess_existing(paths)
            self.assertEqual(result["status"], "fail")

    def test_unit_duration_is_normalized(self):
        self.assertEqual(corpus._normalise_unit_summary("Ran 123 tests in 99s"), "Ran 123 tests")

    def test_repetition_records_executable_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _corpus_evidence(Path(directory), 1)
            result = corpus._parse_evidence(path, 1)
            self.assertEqual(result.foamcadcmd_sha256, _sha(b"same executable"))


def _soak_policy(command, *, duration=1, cycles=2, timeout=10):
    return release_soak.SoakPolicy.from_dict({
        "name": "test-soak", "command": command, "duration_s": duration,
        "cycle_timeout_s": timeout, "minimum_cycles": cycles, "maximum_failures": 0,
        "sample_interval_s": 0.05, "max_working_set_bytes": 2 * 1024**3,
        "max_handle_count": 10000, "max_child_count": 32,
        "require_deterministic_artifacts": True, "artifact_globs": ["result.txt"],
        "expected_markers": ["PASS"], "forbidden_markers": ["FAIL"],
        "output_limit_bytes": 1024 * 1024,
    })


class TestReleaseSoak(unittest.TestCase):
    def _probe(self, root: Path, source: str) -> Path:
        path = root / "probe.py"
        path.write_text(source, "utf-8")
        return path

    def test_duration_and_minimum_cycles_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            probe = self._probe(root, "from pathlib import Path\nPath('result.txt').write_text('same')\nprint('PASS')\n")
            # BUG-2616: nothing here may depend on machine load. The system
            # under test is a frozen tree of its own, not the live source that
            # other work edits while the unit run goes on, and a cycle's
            # timeout is far above any interpreter start-up under load. The
            # duration and cycle-count requirements are unchanged.
            sut = root / "sut"
            (sut / "foamcad").mkdir(parents=True)
            (sut / "foamcad" / "frozen.py").write_text("VALUE = 1\n", "utf-8")
            result = release_soak.run_soak(
                _soak_policy([sys.executable, str(probe)], timeout=600), root / "soak",
                source_root=sut,
            )
            self.assertEqual(result["failures"], [], result["failures"])
            self.assertEqual(result["status"], "pass")
            self.assertGreaterEqual(result["summary"]["elapsed_s"], 1)
            self.assertGreaterEqual(result["summary"]["completed_cycles"], 2)
            self.assertEqual(result["summary"]["passed_cycles"], result["summary"]["completed_cycles"])
            stored = json.loads((root / "soak" / "release-soak.json").read_text("utf-8"))
            self.assertEqual(
                SchemaRegistry(MODULE / "Resources" / "schemas").validate(stored),
                (),
            )

    def test_nondeterministic_artifacts_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            probe = self._probe(root, "import os\nfrom pathlib import Path\nPath('result.txt').write_bytes(os.urandom(8))\nprint('PASS')\n")
            result = release_soak.run_soak(
                _soak_policy([sys.executable, str(probe)]), root / "soak"
            )
            self.assertEqual(result["status"], "fail")
            self.assertFalse(result["summary"]["deterministic_artifacts"])

    def test_forbidden_marker_fails_cycle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            probe = self._probe(root, "from pathlib import Path\nPath('result.txt').write_text('same')\nprint('PASS FAIL')\n")
            result = release_soak.run_soak(_soak_policy([sys.executable, str(probe)]), root / "soak")
            self.assertEqual(result["status"], "fail")

    def test_timeout_fails_cycle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = _soak_policy([sys.executable, "-c", "import time; time.sleep(20)"], cycles=1)
            policy = release_soak.SoakPolicy(**{**asdict(policy), "cycle_timeout_s": 1, "artifact_globs": (), "expected_markers": ()})
            result = release_soak.run_soak(policy, root / "soak")
            self.assertEqual(result["status"], "fail")
            self.assertTrue(result["cycles"][0]["timed_out"])

    def test_unresolved_command_variable_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = _soak_policy(["{missing}"])
            with self.assertRaises(release_soak.ReleaseSoakError):
                release_soak.run_soak(policy, Path(directory) / "soak")

    def test_policy_rejects_unbounded_duration(self):
        with self.assertRaises(release_soak.ReleaseSoakError):
            release_soak.SoakPolicy.from_dict({"command": ["x"], "duration_s": 0})

    def test_nonempty_output_requires_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "soak"
            root.mkdir()
            (root / "foreign").write_text("keep", "utf-8")
            with self.assertRaises(release_soak.ReleaseSoakError):
                release_soak.run_soak(_soak_policy([sys.executable, "-c", "pass"]), root)


def _windows_policy():
    return {
        "format": "foamcad.windows-qualification-policy", "version": 1,
        "targets": [{
            "identifier": "win11", "display_name": "Windows 11",
            "minimum_build": 26100, "maximum_build": 26299,
            "architectures": ["x86_64"], "editions": ["Pro"],
        }],
        "predecessors": ["clean"], "privileges": list(windows.PRIVILEGES),
        "install_modes": list(windows.INSTALL_MODES),
        "required_scenarios": list(windows.REQUIRED_SCENARIOS),
        "required_attachments": list(windows.REQUIRED_ATTACHMENTS),
    }


def _attachment(root: Path, kind: str) -> dict:
    path = root / "attachments" / f"{kind}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(kind, "utf-8")
    return {"kind": kind, "path": path.relative_to(root).as_posix(), "size": path.stat().st_size, "sha256": protocol.digest_file(path)}


def _windows_result(root: Path, matrix: dict, cell: dict, suffix: str = "") -> Path:
    start = datetime.now(timezone.utc)
    value = {
        "format": "foamcad.windows-cell-result", "version": 1,
        "cell_id": cell["identifier"], "matrix_sha256": matrix["matrix_sha256"],
        "installer_sha256": matrix["installer_sha256"],
        "started_at": start.isoformat(), "finished_at": (start + timedelta(minutes=2)).isoformat(),
        "test_double": False,
        "machine": {
            "machine_id": f"machine{suffix or 'x'}", "clean_image": True, "real_windows": True,
            "os_family": "Windows 11", "os_build": 26100,
            "architecture": "x86_64", "edition": "Pro", "hypervisor": "Hyper-V",
            "snapshot_id": f"snapshot{suffix or 'x'}",
        },
        "operator": {"identity": "Release Operator", "organization": "FoamCAD"},
        "scenarios": [
            {"identifier": name, "status": "pass", "assertions": [
                {"identifier": f"assert-{position}", "passed": True, "observed": "verified"}
            ]}
            for position, name in enumerate(cell["scenarios"])
        ],
        "attachments": [_attachment(root, kind) for kind in windows.REQUIRED_ATTACHMENTS],
    }
    return _json(root / f"result-{cell['identifier']}.json", value)


class TestWindowsQualification(unittest.TestCase):
    def test_matrix_expands_every_axis(self):
        matrix = windows.build_matrix(_windows_policy(), release_version="1.0.0", installer_sha256="a" * 64)
        self.assertEqual(matrix["cell_count"], 4)
        self.assertEqual(matrix["status"], "planned")

    def test_policy_must_cover_both_privileges(self):
        policy = _windows_policy()
        policy["privileges"] = ["administrator"]
        with self.assertRaises(windows.WindowsQualificationError):
            windows.build_matrix(policy, release_version="1", installer_sha256="a" * 64)

    def test_complete_result_set_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = windows.build_matrix(_windows_policy(), release_version="1", installer_sha256="a" * 64)
            matrix_path = _json(root / "matrix.json", matrix)
            paths = [_windows_result(root, matrix, cell, str(index)) for index, cell in enumerate(matrix["cells"])]
            result = windows.assess_matrix(matrix_path, paths)
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["coverage"]["passed_cells"], 4)

    def test_missing_cells_fail_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = windows.build_matrix(_windows_policy(), release_version="1", installer_sha256="a" * 64)
            path = _json(root / "matrix.json", matrix)
            result = windows.assess_matrix(path, [_windows_result(root, matrix, matrix["cells"][0], "one")])
            self.assertEqual(result["status"], "fail")
            self.assertTrue(result["coverage"]["missing_cells"])

    def test_test_double_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = windows.build_matrix(_windows_policy(), release_version="1", installer_sha256="a" * 64)
            result_path = _windows_result(root, matrix, matrix["cells"][0])
            value = json.loads(result_path.read_text("utf-8"))
            value["test_double"] = True
            _json(result_path, value)
            result = windows.validate_result(root, result_path, matrix)
            self.assertTrue(any("test_double" in item for item in result["failures"]))

    def test_installer_digest_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = windows.build_matrix(_windows_policy(), release_version="1", installer_sha256="a" * 64)
            result_path = _windows_result(root, matrix, matrix["cells"][0])
            value = json.loads(result_path.read_text("utf-8"))
            value["installer_sha256"] = "b" * 64
            _json(result_path, value)
            result = windows.validate_result(root, result_path, matrix)
            self.assertTrue(any("installer digest" in item for item in result["failures"]))

    def test_failed_scenario_blocks_cell(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = windows.build_matrix(_windows_policy(), release_version="1", installer_sha256="a" * 64)
            path = _windows_result(root, matrix, matrix["cells"][0])
            value = json.loads(path.read_text("utf-8"))
            value["scenarios"][0]["status"] = "fail"
            value["scenarios"][0]["assertions"][0]["passed"] = False
            _json(path, value)
            result = windows.validate_result(root, path, matrix)
            self.assertEqual(result["status"], "fail")

    def test_attachment_tampering_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = windows.build_matrix(_windows_policy(), release_version="1", installer_sha256="a" * 64)
            path = _windows_result(root, matrix, matrix["cells"][0])
            attachment_path = root / json.loads(path.read_text("utf-8"))["attachments"][0]["path"]
            attachment_path.write_text("tampered", "utf-8")
            result = windows.validate_result(root, path, matrix)
            self.assertTrue(any("digest mismatch" in item for item in result["failures"]))

    def test_non_windows_machine_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = windows.build_matrix(_windows_policy(), release_version="1", installer_sha256="a" * 64)
            path = _windows_result(root, matrix, matrix["cells"][0])
            value = json.loads(path.read_text("utf-8"))
            value["machine"]["real_windows"] = False
            _json(path, value)
            result = windows.validate_result(root, path, matrix)
            self.assertTrue(any("real Windows" in item for item in result["failures"]))


def _attach_file(root: Path, name: str, kind: str, text: str) -> dict:
    path = root / "attachments" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")
    return {"kind": kind, "path": path.relative_to(root).as_posix(), "size": path.stat().st_size, "sha256": protocol.digest_file(path)}


def _export_journey(root: Path, journey_id: str, context: str, outcome: str = "written") -> Path:
    log = _attach_file(root, f"{journey_id}-export.log", "export-log", "export finished")
    if outcome == "written":
        attachment_values = [
            _attach_file(root, f"{journey_id}-package.json", "package-index",
                         json.dumps({"files": {"exact": f"{journey_id}-geometry.step", "manifest": f"{journey_id}-manifest.json"}})),
            _attach_file(root, f"{journey_id}-manifest.json", "manifest", json.dumps({"regions": ["wall"]})),
            _attach_file(root, f"{journey_id}-geometry.step", "geometry", "ISO-10303-21;"),
            log,
        ]
    else:
        attachment_values = [log]
    value = {
        "format": "foamcad.package-export-journey", "version": 1,
        "journey_id": journey_id, "context": context, "outcome": outcome,
        "test_double": False, "overall_ok": True,
        "runtime_package": {
            "publication_id": "publication-1", "sha256": "b" * 64,
            "schema_version": "1", "authoring_history_included": False,
            "confidentiality_reviewed": True,
        },
        "attachments": attachment_values,
    }
    return _json(root / f"{journey_id}.json", value)


class TestPackageExport(unittest.TestCase):
    def test_complete_package_export_campaign_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outcomes = ("written", "refused", "written")
            paths = [
                _export_journey(root, journey, "gui" if index % 2 == 0 else "worker", outcomes[index])
                for index, journey in enumerate(package_export.REQUIRED_JOURNEYS)
            ]
            result = package_export.assess_campaign(paths)
            self.assertEqual(result["status"], "pass")
            self.assertTrue(result["exports_validated"])

    def test_missing_journeys_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = package_export.assess_campaign([_export_journey(root, "package-export-complete", "gui")])
            self.assertEqual(result["status"], "fail")
            self.assertTrue(result["coverage"]["missing"])

    def test_test_double_journey_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _export_journey(root, "journey-real", "gui")
            value = json.loads(path.read_text("utf-8"))
            value["test_double"] = True
            _json(path, value)
            result = package_export.validate_journey(path)
            self.assertTrue(any("test_double" in item for item in result["failures"]))

    def test_written_journey_needs_every_package_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _export_journey(root, "journey-partial", "worker")
            value = json.loads(path.read_text("utf-8"))
            value["attachments"] = [item for item in value["attachments"] if item["kind"] != "manifest"]
            _json(path, value)
            result = package_export.validate_journey(path)
            self.assertTrue(any("attachments miss" in item for item in result["failures"]))

    def test_refused_journey_needs_only_the_log(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _export_journey(root, "journey-refused", "worker", "refused")
            result = package_export.validate_journey(path)
            self.assertEqual(result["status"], "pass")

    def test_package_index_naming_an_unattached_file_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _export_journey(root, "journey-index", "worker")
            value = json.loads(path.read_text("utf-8"))
            index = next(item for item in value["attachments"] if item["kind"] == "package-index")
            index.update(_attach_file(root, Path(index["path"]).name, "package-index",
                                      json.dumps({"files": {"mesh": "not-attached.stl"}})))
            _json(path, value)
            result = package_export.validate_journey(path)
            self.assertTrue(any("not attached" in item for item in result["failures"]))

    def test_manifest_topological_token_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _export_journey(root, "journey-token", "gui")
            value = json.loads(path.read_text("utf-8"))
            manifest = next(item for item in value["attachments"] if item["kind"] == "manifest")
            manifest.update(_attach_file(root, Path(manifest["path"]).name, "manifest", json.dumps({"face": "Face12"})))
            _json(path, value)
            result = package_export.validate_journey(path)
            self.assertTrue(any("topological token" in item for item in result["failures"]))

    def test_runtime_authoring_history_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _export_journey(root, "journey-confidential", "gui")
            value = json.loads(path.read_text("utf-8"))
            value["runtime_package"]["authoring_history_included"] = True
            _json(path, value)
            result = package_export.validate_journey(path)
            self.assertTrue(any("authoring history" in item for item in result["failures"]))

    def test_attachment_tamper_fails_journey(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _export_journey(root, "journey-attachment", "gui")
            value = json.loads(path.read_text("utf-8"))
            (root / value["attachments"][0]["path"]).write_text("changed", "utf-8")
            result = package_export.validate_journey(path)
            self.assertTrue(any("digest mismatch" in item for item in result["failures"]))


def _approval(root: Path, role: str, index: int, scope_path: Path) -> Path:
    now = datetime.now(timezone.utc)
    record = {
        "format": "foamcad.release-approval", "version": 1,
        "approval_id": f"approval-{role}",
        "authority": {
            "role": role, "identity": f"Reviewer {index}", "organization": "FoamCAD",
            "contact": f"reviewer{index}@example.test",
            "independence_group": "security-independent" if role == "security" else (
                "legal-independent" if role == "licensing" else f"group-{index}"
            ),
        },
        "decision": "approve", "decided_at": now.isoformat(),
        "expires_at": (now + timedelta(days=30)).isoformat(),
        "rationale": "The named authority reviewed the complete digest-bound release evidence.",
        "scope": [{
            "identifier": f"scope-{role}", "path": scope_path.relative_to(root).as_posix(),
            "sha256": protocol.digest_file(scope_path), "format": "test.evidence", "status": "pass",
        }],
        "findings": [],
        "signature": {
            "method": "organizational-attestation", "signer_fingerprint": f"fingerprint-{index:04d}",
            "signature": "base64-signature-placeholder", "timestamp": now.isoformat(),
            "timestamp_authority": "https://attestation.example.test",
            "verification_command": ["gpg", "--verify", "{signature}", "{payload}"],
        },
    }
    record["record_sha256"] = protocol.digest_value(record)
    return _json(root / f"approval-{role}.json", record)


class TestApprovalRecords(unittest.TestCase):
    def test_unverified_signatures_do_not_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scope = _json(root / "scope.json", {"format": "test.evidence", "status": "pass"})
            path = _approval(root, "security", 1, scope)
            result = approvals.validate_record(path, verify_signature=False)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("not cryptographically verified" in item for item in result["failures"]))

    def test_all_roles_are_required(self):
        result = approvals.assess_approvals([])
        self.assertEqual(result["status"], "fail")
        self.assertEqual(set(result["coverage"]["missing"]), set(approvals.REQUIRED_AUTHORITIES))

    def test_scope_tampering_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scope = _json(root / "scope.json", {"format": "test.evidence", "status": "pass"})
            path = _approval(root, "qa", 1, scope)
            scope.write_text("{}", "utf-8")
            result = approvals.validate_record(path)
            self.assertTrue(any("digest mismatch" in item for item in result["failures"]))

    def test_record_digest_tampering_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scope = _json(root / "scope.json", {"format": "test.evidence", "status": "pass"})
            path = _approval(root, "qa", 1, scope)
            value = json.loads(path.read_text("utf-8"))
            value["rationale"] += " changed"
            _json(path, value)
            result = approvals.validate_record(path)
            self.assertTrue(any("record_sha256" in item for item in result["failures"]))

    def test_expired_approval_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scope = _json(root / "scope.json", {"format": "test.evidence", "status": "pass"})
            path = _approval(root, "qa", 1, scope)
            value = json.loads(path.read_text("utf-8"))
            value["expires_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
            value["record_sha256"] = protocol.digest_value({k: v for k, v in value.items() if k != "record_sha256"})
            _json(path, value)
            result = approvals.validate_record(path)
            self.assertTrue(any("expired" in item for item in result["failures"]))

    def test_rejected_decision_does_not_approve_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scope = _json(root / "scope.json", {"format": "test.evidence", "status": "pass"})
            paths = []
            for index, role in enumerate(approvals.REQUIRED_AUTHORITIES):
                path = _approval(root, role, index, scope)
                if role == "release":
                    value = json.loads(path.read_text("utf-8"))
                    value["decision"] = "reject"
                    value["record_sha256"] = protocol.digest_value({k: v for k, v in value.items() if k != "record_sha256"})
                    _json(path, value)
                paths.append(path)
            result = approvals.assess_approvals(paths)
            self.assertTrue(any("did not approve" in item for item in result["failures"]))

    def test_security_must_be_independent_from_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scope = _json(root / "scope.json", {"format": "test.evidence", "status": "pass"})
            paths = []
            for index, role in enumerate(approvals.REQUIRED_AUTHORITIES):
                path = _approval(root, role, index, scope)
                if role == "security":
                    value = json.loads(path.read_text("utf-8"))
                    value["authority"]["independence_group"] = "group-3"
                    value["record_sha256"] = protocol.digest_value({k: v for k, v in value.items() if k != "record_sha256"})
                    _json(path, value)
                paths.append(path)
            result = approvals.assess_approvals(paths)
            self.assertTrue(any("not independent" in item for item in result["failures"]))


def _stage(root: Path) -> tuple[Path, dict]:
    stage = root / "stage"
    files = {
        "bin/FoamCADCmd.exe": b"foamcad", "bin/python314.dll": b"python",
        "bin/Qt6Core.dll": b"qt", "bin/TKernel.dll": b"occt",
        "bin/libssl-3-x64.dll": b"ssl", "bin/vcruntime140.dll": b"ms",
        "NOTICE.txt": b"FoamCAD FreeCAD LGPL Open CASCADE exception Qt Python PSF Microsoft OpenSSL Apache\n",
    }
    entries = []
    for relative, data in files.items():
        path = stage / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        entries.append({"path": relative, "size": len(data), "sha256": _sha(data)})
    manifest = {
        "product": "FoamCAD", "version": "1.0.0", "files": entries,
        "build_provenance": {"record_digest": "a" * 64, "production": True, "dirty": False},
    }
    _json(stage / "bundle-manifest.json", manifest)
    return stage, manifest


class TestPackageQualification(unittest.TestCase):
    def test_sbom_accounts_for_all_native_files(self):
        with tempfile.TemporaryDirectory() as directory:
            stage, manifest = _stage(Path(directory))
            sbom = packages.build_sbom(stage, manifest)
            result = packages.audit_sbom_completeness(stage, manifest, sbom)
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["manifest_native_count"], 6)

    def test_sbom_missing_native_file_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            stage, manifest = _stage(Path(directory))
            sbom = packages.build_sbom(stage, manifest)
            sbom["components"] = sbom["components"][1:]
            result = packages.audit_sbom_completeness(stage, manifest, sbom)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(result["missing_paths"])

    def test_sbom_hash_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            stage, manifest = _stage(Path(directory))
            sbom = packages.build_sbom(stage, manifest)
            sbom["components"][0]["hashes"][0]["content"] = "0" * 64
            result = packages.audit_sbom_completeness(stage, manifest, sbom)
            self.assertTrue(result["hash_failures"])

    def test_reproducible_zip_bytes_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage, manifest = _stage(root)
            first = packages._safe_zip(stage, root / "one.zip", manifest)
            second = packages._safe_zip(stage, root / "two.zip", manifest)
            self.assertEqual(first["sha256"], second["sha256"])

    def test_zip_verification_detects_valid_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage, manifest = _stage(root)
            packages._safe_zip(stage, root / "bundle.zip", manifest)
            result = packages.verify_zip(root / "bundle.zip", manifest)
            self.assertEqual(result["status"], "pass")

    def test_required_native_family_gap_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            stage, manifest = _stage(Path(directory))
            manifest["files"] = [item for item in manifest["files"] if "TKernel" not in item["path"]]
            sbom = packages.build_sbom(stage, manifest)
            result = packages.audit_sbom_completeness(stage, manifest, sbom)
            self.assertIn("occt", result["missing_families"])


def _migration_result(root: Path, matrix: dict, cell: dict) -> Path:
    attachments = []
    for kind in ("before", "after"):
        path = root / "attachments" / f"{cell['identifier']}-{kind}.json"
        _json(path, {"kind": kind})
        attachments.append({"path": path.relative_to(root).as_posix(), "sha256": protocol.digest_file(path)})
    value = {
        "format": "foamcad.migration-cell-result", "version": 1,
        "cell_id": cell["identifier"], "matrix_sha256": matrix["matrix_sha256"],
        "source_artifact_sha256": "a" * 64, "migrated_artifact_sha256": "b" * 64,
        "reopened_artifact_sha256": "b" * 64,
        "assertions": [
            {"identifier": identifier, "passed": True, "observed": "verified"}
            for identifier in cell["assertions"]
        ],
        "automatic_critical_remaps": 0, "test_double": False,
        "source_preserved": True, "user_data_preserved": True,
        "attachments": attachments,
    }
    return _json(root / f"result-{cell['identifier']}.json", value)


class TestMigrationQualification(unittest.TestCase):
    def _matrix(self):
        return migrations.build_matrix(
            predecessors=["0.11"], target="1.0", fixture_classes=["native-part"]
        )

    def test_matrix_covers_kind_context_cross_product(self):
        matrix = self._matrix()
        self.assertEqual(matrix["cell_count"], len(migrations.MIGRATION_KINDS) * 2)
        self.assertEqual({item["context"] for item in matrix["cells"]}, {"gui", "headless"})

    def test_same_source_and_target_are_refused(self):
        with self.assertRaises(migrations.MigrationError):
            migrations.build_matrix(predecessors=["1"], target="1", fixture_classes=["part"])

    def test_complete_matrix_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = self._matrix()
            matrix_path = _json(root / "matrix.json", matrix)
            paths = [_migration_result(root, matrix, cell) for cell in matrix["cells"]]
            result = migrations.assess(matrix_path, paths)
            self.assertEqual(result["status"], "pass")
            self.assertTrue(result["zero_incorrect_automatic_critical_remaps"])

    def test_missing_matrix_cell_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = self._matrix()
            matrix_path = _json(root / "matrix.json", matrix)
            result = migrations.assess(
                matrix_path, [_migration_result(root, matrix, matrix["cells"][0])]
            )
            self.assertEqual(result["status"], "fail")
            self.assertTrue(result["coverage"]["missing"])

    def test_automatic_critical_remap_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = self._matrix()
            path = _migration_result(root, matrix, matrix["cells"][0])
            value = json.loads(path.read_text("utf-8"))
            value["automatic_critical_remaps"] = 1
            _json(path, value)
            result = migrations.validate_result(root, path, matrix)
            self.assertTrue(any("critical remap" in item for item in result["failures"]))

    def test_failed_assertion_fails_cell(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = self._matrix()
            path = _migration_result(root, matrix, matrix["cells"][0])
            value = json.loads(path.read_text("utf-8"))
            value["assertions"][0]["passed"] = False
            _json(path, value)
            result = migrations.validate_result(root, path, matrix)
            self.assertEqual(result["status"], "fail")

    def test_attachment_tamper_fails_cell(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            matrix = self._matrix()
            path = _migration_result(root, matrix, matrix["cells"][0])
            value = json.loads(path.read_text("utf-8"))
            (root / value["attachments"][0]["path"]).write_text("changed", "utf-8")
            result = migrations.validate_result(root, path, matrix)
            self.assertTrue(any("digest mismatch" in item for item in result["failures"]))


class TestDocumentationAudit(unittest.TestCase):
    def _docs(self, root: Path):
        docs = root / "docs"
        docs.mkdir()
        for name in documentation.REQUIRED_DOCUMENTS:
            terms = " ".join(documentation.REQUIRED_DISCLOSURES[name])
            (docs / name).write_text(f"# {name}\n\n{terms}\n", "utf-8")
        matrix = root / "matrix.csv"
        matrix.write_text("operation_id,release,assurance\nop,v1,certified\n", "utf-8")
        return docs, matrix

    def test_complete_disclosures_and_matrix_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            docs, matrix = self._docs(Path(directory))
            result = documentation.audit(docs, matrix)
            self.assertEqual(result["status"], "pass")

    def test_missing_document_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            docs, matrix = self._docs(Path(directory))
            (docs / documentation.REQUIRED_DOCUMENTS[0]).unlink()
            result = documentation.audit(docs, matrix)
            self.assertTrue(any("missing" in item for item in result["failures"]))

    def test_missing_disclosure_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            docs, matrix = self._docs(Path(directory))
            (docs / "CERTIFIED_SCOPE.md").write_text("# Scope\n", "utf-8")
            result = documentation.audit(docs, matrix)
            self.assertTrue(any("disclosures" in item for item in result["failures"]))

    def test_broken_local_link_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            docs, matrix = self._docs(Path(directory))
            path = docs / "CERTIFIED_SCOPE.md"
            path.write_text(path.read_text("utf-8") + "[missing](not-here.md)\n", "utf-8")
            result = documentation.audit(docs, matrix)
            self.assertTrue(any("broken" in item for item in result["failures"]))

    def test_v1_target_assurance_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            docs, matrix = self._docs(Path(directory))
            matrix.write_text("operation_id,release,assurance\nop,v1,target\n", "utf-8")
            result = documentation.audit(docs, matrix)
            self.assertTrue(any("target assurance" in item for item in result["failures"]))

    def test_unqualified_production_ready_claim_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            docs, matrix = self._docs(Path(directory))
            path = docs / "CERTIFIED_SCOPE.md"
            path.write_text(path.read_text("utf-8") + "The product is fully production-ready.\n", "utf-8")
            result = documentation.audit(docs, matrix)
            self.assertTrue(any("completion language" in item for item in result["failures"]))


class TestReleaseCandidate(unittest.TestCase):
    def _evidence(self, root: Path, spec, passing=True) -> Path:
        if spec.key == "headless":
            value = {"overall_ok": passing}
        elif spec.key == "installer":
            value = {
                "format": spec.format,
                "audit": {"status": "pass" if passing else "fail"},
                "compilation": {"status": "pass" if passing else "blocked"},
            }
        elif spec.key == "soak":
            value = {
                "format": spec.format, "status": spec.required_status if passing else "fail",
                "policy": {
                    "qualification_class": "release" if passing else "preflight",
                    "duration_s": 8 * 3600 if passing else 5,
                    "minimum_cycles": 50 if passing else 3,
                },
            }
        else:
            value = {"format": spec.format, "status": spec.required_status if passing else "open"}
        return _json(root / f"{spec.key}.json", value)

    def test_missing_inputs_remain_open(self):
        result = candidates.assemble({}, source_revision="a", plan_revision="a")
        self.assertFalse(result["release_ready"])
        self.assertEqual(result["summary"]["met"], 0)

    def test_all_passing_inputs_and_matching_revisions_release_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = {spec.key: self._evidence(root, spec) for spec in candidates.SPECS}
            result = candidates.assemble(inputs, source_revision="a" * 40, plan_revision="a" * 40)
            self.assertTrue(result["release_ready"])
            self.assertEqual(result["summary"]["passed_stages"], 3)

    def test_plan_revision_mismatch_blocks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = {spec.key: self._evidence(root, spec) for spec in candidates.SPECS}
            result = candidates.assemble(inputs, source_revision="a", plan_revision="b")
            self.assertTrue(any("do not match" in item for item in result["failures"]))

    def test_partial_installer_does_not_pass_rc3(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = {spec.key: self._evidence(root, spec) for spec in candidates.SPECS}
            inputs["installer"] = self._evidence(root, next(item for item in candidates.SPECS if item.key == "installer"), False)
            result = candidates.assemble(inputs, source_revision="a", plan_revision="a")
            self.assertEqual(result["stages"]["RC3"]["status"], "open")

    def test_external_open_list_is_explicit(self):
        result = candidates.assemble({}, source_revision="a", plan_revision="a")
        self.assertIn("integration", result["external_open"])
        self.assertIn("approvals", result["external_open"])

    def test_preflight_soak_cannot_close_rc3(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = {spec.key: self._evidence(root, spec) for spec in candidates.SPECS}
            soak_spec = next(item for item in candidates.SPECS if item.key == "soak")
            inputs["soak"] = self._evidence(root, soak_spec, False)
            value = json.loads(inputs["soak"].read_text("utf-8"))
            value["status"] = "pass"
            _json(inputs["soak"], value)
            result = candidates.assemble(inputs, source_revision="a", plan_revision="a")
            soak = next(item for item in result["requirements"] if item["key"] == "soak")
            self.assertEqual(soak["status"], "open")
            self.assertTrue(any("not release-class" in item for item in soak["failures"]))


class TestConfidentialityAudit(unittest.TestCase):
    def test_minimal_runtime_package_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.json").write_text('{"runtime": true}', "utf-8")
            result = confidentiality.audit(root, package_kind="runtime")
            self.assertEqual(result["status"], "pass")

    def test_authoring_document_in_runtime_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "customer-model.FCStd").write_bytes(b"model")
            result = confidentiality.audit(root, package_kind="runtime")
            self.assertEqual(result["status"], "fail")
            self.assertGreater(result["summary"]["blocking"], 0)

    def test_private_key_suffix_is_critical(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "release.key").write_text("private", "utf-8")
            result = confidentiality.audit(root, package_kind="runtime")
            self.assertTrue(any(item["severity"] == "critical" for item in result["findings"]))

    def test_secret_content_is_reported_without_content(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            secret = "super-secret-value"
            (root / "config.json").write_text(f'{{"api_key":"{secret}"}}', "utf-8")
            result = confidentiality.audit(root, package_kind="runtime")
            self.assertEqual(result["status"], "fail")
            self.assertNotIn(secret, json.dumps(result))

    def test_explicit_allowlist_suppresses_named_authoring_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "fixture.FCStd").write_bytes(b"approved fixture")
            result = confidentiality.audit(root, package_kind="runtime", allowlist=("fixture.fcstd",))
            self.assertEqual(result["status"], "pass")

    def test_authoring_marker_in_runtime_text_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "package.json").write_text('{"direct edit stack": []}', "utf-8")
            result = confidentiality.audit(root, package_kind="runtime")
            self.assertTrue(any(item["rule"] == "CONF-AUTHORING" for item in result["findings"]))


class TestExtensionQualification(unittest.TestCase):
    def _registry(self, root: Path, entries: list[dict]) -> Path:
        return _json(root / "registry.json", {
            "format": "foamcad.extension-registry", "version": 1, "extensions": entries,
        })

    def _entry(self, path: str, native=True):
        return {
            "path": path, "publisher": "FoamCAD", "version": "1.0", "abi": "cp311-win_amd64",
            "approved": True, "signature_status": "verified" if native else "not-applicable",
            "sandbox": "core-trusted",
        }

    def test_registered_native_extension_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root / "stage"
            path = stage / "plugins" / "platforms" / "qwindows.dll"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"plugin")
            result = extensions.audit(stage, self._registry(root, [self._entry("plugins/platforms/qwindows.dll")]))
            self.assertEqual(result["status"], "pass")

    def test_unregistered_extension_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root / "stage"
            path = stage / "plugins" / "platforms" / "unknown.dll"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"plugin")
            result = extensions.audit(stage, self._registry(root, []))
            self.assertTrue(any("unregistered" in item for item in result["failures"]))

    def test_unsigned_native_extension_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root / "stage"
            path = stage / "plugins" / "imageformats" / "qsvg.dll"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"plugin")
            entry = self._entry("plugins/imageformats/qsvg.dll")
            entry["signature_status"] = "missing"
            result = extensions.audit(stage, self._registry(root, [entry]))
            self.assertTrue(any("signature" in item for item in result["failures"]))

    def test_missing_registered_extension_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root / "stage"
            stage.mkdir()
            result = extensions.audit(stage, self._registry(root, [self._entry("plugins/platforms/qwindows.dll")]))
            self.assertTrue(result["coverage"]["missing"])

    def test_script_extension_requires_execution_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage = root / "stage"
            path = stage / "Mod" / "Example" / "Init.py"
            path.parent.mkdir(parents=True)
            path.write_text("# extension", "utf-8")
            entry = self._entry("Mod/Example/Init.py", native=False)
            entry["sandbox"] = "none"
            result = extensions.audit(stage, self._registry(root, [entry]))
            self.assertTrue(any("execution boundary" in item for item in result["failures"]))


class TestFindingRegistry(unittest.TestCase):
    def test_open_high_finding_blocks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _json(Path(directory) / "audit.json", {
                "findings": [{"rule": "HIGH", "severity": "high", "message": "problem"}]
            })
            result = findings.aggregate([path])
            self.assertEqual(result["status"], "fail")
            self.assertEqual(result["summary"]["blocking"], 1)

    def test_resolved_finding_requires_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _json(root / "audit.json", {
                "findings": [{"rule": "HIGH", "severity": "high", "message": "problem"}]
            })
            identifier = "audit:HIGH"
            disposition = _json(root / "dispositions.json", {
                "format": "foamcad.finding-dispositions",
                "dispositions": [{"identifier": identifier, "disposition": "resolved", "evidence": []}],
            })
            result = findings.aggregate([path], disposition)
            self.assertTrue(any("no closure evidence" in item for item in result["governance_failures"]))

    def test_resolved_finding_with_evidence_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _json(root / "audit.json", {
                "findings": [{"rule": "HIGH", "severity": "high", "message": "problem"}]
            })
            disposition = _json(root / "dispositions.json", {
                "format": "foamcad.finding-dispositions",
                "dispositions": [{"identifier": "audit:HIGH", "disposition": "resolved", "evidence": ["fix.json"]}],
            })
            result = findings.aggregate([path], disposition)
            self.assertEqual(result["status"], "pass")

    def test_accepted_risk_requires_owner_rationale_expiry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = _json(root / "audit.json", {
                "findings": [{"rule": "MED", "severity": "medium", "message": "problem"}]
            })
            disposition = _json(root / "dispositions.json", {
                "format": "foamcad.finding-dispositions",
                "dispositions": [{"identifier": "audit:MED", "disposition": "accepted-risk"}],
            })
            result = findings.aggregate([path], disposition)
            self.assertEqual(result["status"], "fail")

    def test_failure_arrays_become_blocking_findings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _json(Path(directory) / "qualification.json", {"failures": ["failed cell"]})
            result = findings.aggregate([path])
            self.assertEqual(result["summary"]["high"], 1)


class TestArtifactReproducibility(unittest.TestCase):
    def test_identical_directories_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            one, two = root / "one", root / "two"
            one.mkdir(); two.mkdir()
            (one / "file.txt").write_text("same", "utf-8")
            (two / "file.txt").write_text("same", "utf-8")
            result = reproducibility.compare(one, two)
            self.assertEqual(result["status"], "pass")

    def test_changed_member_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            one, two = root / "one", root / "two"
            one.mkdir(); two.mkdir()
            (one / "file.txt").write_text("one", "utf-8")
            (two / "file.txt").write_text("two", "utf-8")
            result = reproducibility.compare(one, two)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(result["differences"])

    def test_missing_and_extra_members_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            one, two = root / "one", root / "two"
            one.mkdir(); two.mkdir()
            (one / "left").write_text("x", "utf-8")
            (two / "right").write_text("x", "utf-8")
            result = reproducibility.compare(one, two)
            self.assertEqual(result["missing"], ["left"])
            self.assertEqual(result["extra"], ["right"])

    def test_identical_zip_inventories_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage, manifest = _stage(root)
            packages._safe_zip(stage, root / "a.zip", manifest)
            packages._safe_zip(stage, root / "b.zip", manifest)
            result = reproducibility.compare(root / "a.zip", root / "b.zip")
            self.assertEqual(result["status"], "pass")


class TestEvidenceArchive(unittest.TestCase):
    def _create(self, root: Path):
        first = _json(root / "a" / "qualification.json", {
            "format": "foamcad.sample-qualification", "version": 1, "status": "pass",
        })
        second = _json(root / "b" / "qualification.json", {
            "format": "foamcad.sample-approval", "version": 1, "status": "pass",
        })
        output = root / "archive"
        manifest = archives.create(
            output, [first, second], candidate="RC2", revision="a" * 40,
            artifact_sha256="b" * 64,
        )
        return output, manifest

    def test_create_and_verify_content_addressed_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self._create(Path(directory))
            self.assertEqual(manifest["status"], "sealed")
            self.assertEqual(manifest["entry_count"], 2)
            self.assertEqual(len({item["logical_name"] for item in manifest["entries"]}), 2)
            self.assertTrue(all(item["object"].startswith("objects/") for item in manifest["entries"]))
            self.assertEqual(archives.verify(output)["status"], "pass")

    def test_tampered_object_fails_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self._create(Path(directory))
            target = output / manifest["entries"][0]["object"]
            target.write_text("tampered", "utf-8")
            result = archives.verify(output)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("mismatch" in item for item in result["failures"]))

    def test_unreferenced_object_fails_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _ = self._create(Path(directory))
            rogue = output / "objects" / "00" / ("0" * 64)
            rogue.parent.mkdir(parents=True, exist_ok=True)
            rogue.write_text("rogue", "utf-8")
            result = archives.verify(output)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("unreferenced" in item for item in result["failures"]))

    def test_manifest_tampering_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            output, manifest = self._create(Path(directory))
            manifest["candidate"] = "RC9"
            _json(output / "manifest.json", manifest)
            result = archives.verify(output)
            self.assertEqual(result["status"], "fail")
            self.assertIn("manifest content digest mismatch", result["failures"])

    def test_duplicate_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = _json(root / "one.json", {"format": "foamcad.one"})
            with self.assertRaises(archives.EvidenceArchiveError):
                archives.create(root / "archive", [source, source], candidate="RC1",
                                revision="a" * 40, artifact_sha256="b" * 64)

    def test_invalid_json_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "broken.json"
            source.write_text("{", "utf-8")
            with self.assertRaises(archives.EvidenceArchiveError):
                archives.create(root / "archive", [source], candidate="RC1",
                                revision="a" * 40, artifact_sha256="b" * 64)

    def test_nonempty_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "archive"
            output.mkdir()
            (output / "existing").write_text("x", "utf-8")
            source = _json(root / "one.json", {"format": "foamcad.one"})
            with self.assertRaises(archives.EvidenceArchiveError):
                archives.create(output, [source], candidate="RC1",
                                revision="a" * 40, artifact_sha256="b" * 64)

    def test_identical_content_is_stored_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            one = _json(root / "one" / "result.json", {"format": "foamcad.same", "status": "pass"})
            two = root / "two" / "result.json"
            two.parent.mkdir()
            two.write_bytes(one.read_bytes())
            output = root / "archive"
            manifest = archives.create(output, [one, two], candidate="RC1",
                                       revision="a" * 40, artifact_sha256="b" * 64)
            objects = [path for path in (output / "objects").rglob("*") if path.is_file()]
            self.assertEqual(manifest["entry_count"], 2)
            self.assertEqual(len(objects), 1)

    def test_unreadable_manifest_reports_failure_instead_of_raising(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.joinpath("manifest.json").write_text("{", "utf-8")
            result = archives.verify(root)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("unreadable" in item for item in result["failures"]))


class TestRecoveryDrill(unittest.TestCase):
    def _valid_result(self, root: Path, plan_value: dict, cell: dict) -> Path:
        attachments = []
        for index in range(3):
            path = root / f"attachment-{index}.bin"
            path.write_bytes(f"state-{index}".encode())
            attachments.append({"path": path.name, "sha256": protocol.digest_file(path)})
        return _json(root / "result.json", {
            "format": "foamcad.recovery-drill-result", "version": 1,
            "cell_id": cell["identifier"], "plan_sha256": plan_value["plan_sha256"],
            "test_double": False, "failure_actually_injected": True,
            "operator_intervention_before_detection": False,
            "data_loss_bytes": 0, "silent_state_divergence": False,
            "recovery_duration_ms": 1250,
            "assertions": [
                {"identifier": item, "passed": True, "observed": f"observed {item}"}
                for item in cell["required_assertions"]
            ],
            "attachments": attachments,
        })

    def test_plan_covers_all_scenarios_and_contexts(self):
        value = recovery.plan(fixture_classes=["simple", "complex"])
        self.assertEqual(value["status"], "planned")
        self.assertEqual({item["scenario"] for item in value["cells"]}, set(recovery.SCENARIOS))
        self.assertTrue(any(item["context"] == "gui" for item in value["cells"]))
        self.assertTrue(any(item["context"] == "headless" for item in value["cells"]))

    def test_invalid_fixture_class_is_rejected(self):
        with self.assertRaises(recovery.RecoveryDrillError):
            recovery.plan(fixture_classes=["../escape"])

    def test_valid_cell_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_value = recovery.plan(fixture_classes=["simple"])
            result_path = self._valid_result(root, plan_value, plan_value["cells"][0])
            result = recovery.validate_result(plan_value, result_path)
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["data_loss_bytes"], 0)

    def test_missing_assertion_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_value = recovery.plan(fixture_classes=["simple"])
            cell = plan_value["cells"][0]
            result_path = self._valid_result(root, plan_value, cell)
            value = json.loads(result_path.read_text("utf-8"))
            value["assertions"].pop()
            _json(result_path, value)
            result = recovery.validate_result(plan_value, result_path)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("missing" in item for item in result["failures"]))

    def test_data_loss_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_value = recovery.plan(fixture_classes=["simple"])
            result_path = self._valid_result(root, plan_value, plan_value["cells"][0])
            value = json.loads(result_path.read_text("utf-8"))
            value["data_loss_bytes"] = 1
            _json(result_path, value)
            self.assertEqual(recovery.validate_result(plan_value, result_path)["status"], "fail")

    def test_test_double_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_value = recovery.plan(fixture_classes=["simple"])
            result_path = self._valid_result(root, plan_value, plan_value["cells"][0])
            value = json.loads(result_path.read_text("utf-8"))
            value["test_double"] = True
            _json(result_path, value)
            self.assertEqual(recovery.validate_result(plan_value, result_path)["status"], "fail")

    def test_assessment_requires_every_cell(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_value = recovery.plan(fixture_classes=["simple"])
            plan_path = _json(root / "plan.json", plan_value)
            result_path = self._valid_result(root, plan_value, plan_value["cells"][0])
            result = recovery.assess(plan_path, [result_path])
            self.assertEqual(result["status"], "fail")
            self.assertTrue(result["coverage"]["missing"])

    def test_attachment_digest_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_value = recovery.plan(fixture_classes=["simple"])
            result_path = self._valid_result(root, plan_value, plan_value["cells"][0])
            value = json.loads(result_path.read_text("utf-8"))
            value["attachments"][0]["sha256"] = "0" * 64
            _json(result_path, value)
            result = recovery.validate_result(plan_value, result_path)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("digest mismatch" in item for item in result["failures"]))

    def test_operator_intervention_before_detection_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_value = recovery.plan(fixture_classes=["simple"])
            result_path = self._valid_result(root, plan_value, plan_value["cells"][0])
            value = json.loads(result_path.read_text("utf-8"))
            value["operator_intervention_before_detection"] = True
            _json(result_path, value)
            result = recovery.validate_result(plan_value, result_path)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("intervened" in item for item in result["failures"]))


class TestReleaseInvalidation(unittest.TestCase):
    def _capture(self, root: Path, revision="a" * 40):
        specs = []
        for name, category, value in (
            ("binary.bin", "binary", "binary"),
            ("manual.md", "documentation", "manual"),
            ("policy.json", "policy", "policy"),
        ):
            (root / name).write_text(value, "utf-8")
            specs.append({"identifier": name, "category": category, "path": name})
        return invalidation.capture(root, specs, revision=revision), specs

    def test_unchanged_manifests_require_no_requalification(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            value, _ = self._capture(root)
            one = _json(root / "one.json", value)
            two = _json(root / "two.json", value)
            result = invalidation.compare(one, two)
            self.assertEqual(result["status"], "pass")
            self.assertFalse(result["requires_requalification"])
            self.assertEqual(result["invalidated_evidence"], [])

    def test_binary_change_invalidates_broad_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before, specs = self._capture(root)
            baseline = _json(root / "baseline.json", before)
            (root / "binary.bin").write_text("changed", "utf-8")
            current = _json(root / "current.json", invalidation.capture(root, specs, revision="b" * 40))
            result = invalidation.compare(baseline, current)
            self.assertTrue(result["requires_requalification"])
            self.assertIn("windows", result["invalidated_evidence"])
            self.assertIn("approvals", result["invalidated_evidence"])

    def test_documentation_change_has_narrower_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before, specs = self._capture(root)
            baseline = _json(root / "baseline.json", before)
            (root / "manual.md").write_text("changed", "utf-8")
            current = _json(root / "current.json", invalidation.capture(root, specs, revision="a" * 40))
            result = invalidation.compare(baseline, current)
            self.assertEqual(result["invalidated_evidence"], ["approvals", "confidentiality", "documentation", "licenses"])

    def test_revision_only_change_is_reported_but_not_invalidated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before, specs = self._capture(root, revision="a" * 40)
            baseline = _json(root / "baseline.json", before)
            after = invalidation.capture(root, specs, revision="b" * 40)
            current = _json(root / "current.json", after)
            result = invalidation.compare(baseline, current)
            self.assertTrue(result["revision_changed"])
            self.assertFalse(result["requires_requalification"])

    def test_unsafe_and_duplicate_specs_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "file").write_text("x", "utf-8")
            with self.assertRaises(invalidation.InvalidationError):
                invalidation.capture(root, [{"identifier": "x", "category": "source", "path": "../file"}], revision="a")
            duplicate = [
                {"identifier": "x", "category": "source", "path": "file"},
                {"identifier": "x", "category": "source", "path": "file"},
            ]
            with self.assertRaises(invalidation.InvalidationError):
                invalidation.capture(root, duplicate, revision="a")


class TestOperationalReadiness(unittest.TestCase):
    def _input(self, root: Path, *, omit: str = "", fail: str = "") -> Path:
        runbook = root / "runbook.md"
        attachment = root / "rehearsal.log"
        runbook.write_text("# Runbook\n\nVerified procedure.\n", "utf-8")
        attachment.write_text("rehearsal completed\n", "utf-8")
        now = datetime.now(timezone.utc)
        items = []
        for identifier in operations.REQUIREMENTS:
            if identifier == omit:
                continue
            items.append({
                "identifier": identifier, "owner": f"owner-{identifier}",
                "tested_at": (now - timedelta(days=1)).isoformat(),
                "expires_at": (now + timedelta(days=90)).isoformat(),
                "runbook": {"path": runbook.name, "sha256": protocol.digest_file(runbook)},
                "attachment": {"path": attachment.name, "sha256": protocol.digest_file(attachment)},
                "observed": f"exercised {identifier}", "passed": identifier != fail,
            })
        return _json(root / "operational-input.json", {
            "format": "foamcad.operational-readiness-input", "version": 1,
            "artifact_sha256": "a" * 64, "evidence_archive_sha256": "b" * 64,
            "test_double": False, "requirements": items,
        })

    def test_complete_current_rehearsals_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._input(Path(directory))
            result = operations.assess(path, artifact_sha256="a" * 64,
                                       evidence_archive_sha256="b" * 64)
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["coverage"]["passed"], len(operations.REQUIREMENTS))

    def test_missing_requirement_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._input(Path(directory), omit="backup-restore")
            result = operations.assess(path, artifact_sha256="a" * 64,
                                       evidence_archive_sha256="b" * 64)
            self.assertEqual(result["status"], "fail")
            self.assertIn("backup-restore", result["coverage"]["missing"])

    def test_failed_rehearsal_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._input(Path(directory), fail="support-intake")
            result = operations.assess(path, artifact_sha256="a" * 64,
                                       evidence_archive_sha256="b" * 64)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("support-intake" in item for item in result["failures"]))

    def test_digest_scope_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._input(Path(directory))
            result = operations.assess(path, artifact_sha256="c" * 64,
                                       evidence_archive_sha256="b" * 64)
            self.assertEqual(result["status"], "fail")
            self.assertIn("operational readiness artifact digest mismatch", result["failures"])

    def test_attachment_tampering_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self._input(root)
            (root / "rehearsal.log").write_text("tampered", "utf-8")
            result = operations.assess(path, artifact_sha256="a" * 64,
                                       evidence_archive_sha256="b" * 64)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("digest mismatch" in item for item in result["failures"]))

    def test_expired_rehearsal_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self._input(root)
            value = json.loads(path.read_text("utf-8"))
            value["requirements"][0]["expires_at"] = (
                datetime.now(timezone.utc) - timedelta(hours=1)
            ).isoformat()
            _json(path, value)
            result = operations.assess(path, artifact_sha256="a" * 64,
                                       evidence_archive_sha256="b" * 64)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("expired" in item for item in result["failures"]))

    def test_test_double_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self._input(root)
            value = json.loads(path.read_text("utf-8"))
            value["test_double"] = True
            _json(path, value)
            result = operations.assess(path, artifact_sha256="a" * 64,
                                       evidence_archive_sha256="b" * 64)
            self.assertEqual(result["status"], "fail")
            self.assertIn("operational readiness must attest test_double=false", result["failures"])

    def test_future_rehearsal_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self._input(root)
            value = json.loads(path.read_text("utf-8"))
            value["requirements"][0]["tested_at"] = (
                datetime.now(timezone.utc) + timedelta(days=1)
            ).isoformat()
            _json(path, value)
            result = operations.assess(path, artifact_sha256="a" * 64,
                                       evidence_archive_sha256="b" * 64)
            self.assertEqual(result["status"], "fail")
            self.assertTrue(any("future" in item for item in result["failures"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
