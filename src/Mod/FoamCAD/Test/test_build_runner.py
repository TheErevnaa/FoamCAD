# SPDX-License-Identifier: LGPL-2.1-or-later
"""Out-of-process clean-build host containment tests."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from Host import build_runner
from Host.build_runner import BuildRunnerError, execute, scrub_environment
from foamcad.release.cleanbuild import BuildArtifactObservation, BuildCommand, CleanBuildRequest, evaluate_observation


ZERO = "0" * 64


def request(argv, *, expected=("work/out.bin",), allowlist=()):
    command = BuildCommand("build", tuple(argv), "work", 30)
    return CleanBuildRequest("request-1", "rc-1", "abcdef0", ZERO, "standard", "x64", (command,), tuple(expected), tuple(allowlist), "disabled")


class EnvironmentTests(unittest.TestCase):
    def test_scrub_keeps_only_allowlisted_keys(self):
        result = scrub_environment({"PATH": "safe", "SECRET": "hidden", "TEMP": "tmp"}, ("PATH", "TEMP"))
        self.assertEqual(result, {"PATH": "safe", "TEMP": "tmp"})

    def test_scrub_is_case_insensitive(self):
        result = scrub_environment({"Path": "safe"}, ("PATH",))
        self.assertEqual(result, {"Path": "safe"})

    def test_unapproved_addition_rejected(self):
        with self.assertRaises(BuildRunnerError):
            scrub_environment({}, ("PATH",), additions={"SECRET": "x"})

    def test_nul_addition_rejected(self):
        with self.assertRaises(BuildRunnerError):
            scrub_environment({}, ("PATH",), additions={"PATH": "bad\x00value"})

    def test_artifact_path_traversal_rejected(self):
        with self.assertRaises(ValueError):
            BuildArtifactObservation("../outside", ZERO, 1)


class ExecuteTests(unittest.TestCase):
    def environment(self):
        keys = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "PATHEXT")
        return {key: os.environ[key] for key in keys if key in os.environ}

    def test_direct_python_build_is_captured(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "work").mkdir()
            code = "from pathlib import Path; Path('out.bin').write_bytes(b'build-output'); print('built')"
            build_request = request((sys.executable, "-c", code), allowlist=tuple(self.environment()))
            observation, captures = execute(
                build_request, root, host_id="host-1", root_id="root-1", image_id="image-1",
                executable_roots=(Path(sys.executable).resolve().parent,), source_revision="abcdef0", source_clean=True,
                environment_source=self.environment(),
            )
            self.assertEqual(evaluate_observation(build_request, observation), ())
            self.assertEqual(observation.commands[0].exit_code, 0)
            self.assertEqual(observation.artifacts[0].path, "work/out.bin")
            self.assertIn("built", captures["captures"]["build"]["stdout"]["text"])

    def test_nonzero_command_stops_and_records_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "work").mkdir()
            build_request = request((sys.executable, "-c", "raise SystemExit(7)"), allowlist=tuple(self.environment()))
            observation, _ = execute(
                build_request, root, host_id="host-1", root_id="root-1", image_id="image-1",
                executable_roots=(Path(sys.executable).resolve().parent,), source_revision="abcdef0", source_clean=True,
                environment_source=self.environment(),
            )
            failures = evaluate_observation(build_request, observation)
            self.assertTrue(any("command failed" in item for item in failures))
            self.assertTrue(any("artifact missing" in item for item in failures))

    def test_executable_outside_approved_root_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "work").mkdir()
            build_request = request((sys.executable, "-c", "print('x')"), allowlist=tuple(self.environment()))
            with self.assertRaises(BuildRunnerError):
                execute(
                    build_request, root, host_id="host-1", root_id="root-1", image_id="image-1",
                    executable_roots=(root / "not-tools",), source_revision="abcdef0", source_clean=True,
                    environment_source=self.environment(),
                )

    def test_output_limit_policy_rejected_before_process_start(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "work").mkdir()
            build_request = request((sys.executable, "-c", "print('x')"), allowlist=tuple(self.environment()))
            with self.assertRaises(BuildRunnerError):
                execute(
                    build_request, root, host_id="host-1", root_id="root-1", image_id="image-1",
                    executable_roots=(Path(sys.executable).resolve().parent,), source_revision="abcdef0", source_clean=True,
                    environment_source=self.environment(), output_limit=100,
                )

    def test_attach_failure_reaps_child_before_releasing_admission(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "work").mkdir()
            build_request = request((sys.executable, "-c", "import time; time.sleep(30)"),
                                    allowlist=tuple(self.environment()))
            processes = []
            original_popen = build_runner.subprocess.Popen

            def capture_popen(*args, **kwargs):
                child = original_popen(*args, **kwargs)
                processes.append(child)
                return child

            class Scheduler:
                @contextmanager
                def acquire_exclusive(self, **_kwargs):
                    try:
                        yield
                    finally:
                        self.assert_reaped()

                def assert_reaped(self):
                    assert len(processes) == 1
                    assert processes[0].poll() is not None

            with patch.object(build_runner.subprocess, "Popen", side_effect=capture_popen), \
                 patch.object(build_runner._BuildTreeGuard, "attach",
                              side_effect=BuildRunnerError("injected assignment failure")):
                with self.assertRaisesRegex(BuildRunnerError, "injected assignment failure"):
                    execute(build_request, root, host_id="host-1", root_id="root-1",
                            image_id="image-1", executable_roots=(Path(sys.executable).resolve().parent,),
                            source_revision="abcdef0", source_clean=True,
                            environment_source=self.environment(), resource_scheduler=Scheduler())
            self.assertIsNotNone(processes[0].returncode)

    @unittest.skipUnless(os.name == "nt", "Windows Job Object resume injection")
    def test_resume_failure_reaps_assigned_child_before_releasing_admission(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "work").mkdir()
            build_request = request((sys.executable, "-c", "import time; time.sleep(30)"),
                                    allowlist=tuple(self.environment()))
            processes = []
            original_popen = build_runner.subprocess.Popen

            def capture_popen(*args, **kwargs):
                child = original_popen(*args, **kwargs)
                processes.append(child)
                return child

            class Scheduler:
                @contextmanager
                def acquire_exclusive(self, **_kwargs):
                    try:
                        yield
                    finally:
                        assert len(processes) == 1
                        assert processes[0].poll() is not None

            with patch.object(build_runner.subprocess, "Popen", side_effect=capture_popen), \
                 patch("Host.limits._resume_process", side_effect=BuildRunnerError("injected resume failure")):
                with self.assertRaisesRegex(BuildRunnerError, "injected resume failure"):
                    execute(build_request, root, host_id="host-1", root_id="root-1",
                            image_id="image-1", executable_roots=(Path(sys.executable).resolve().parent,),
                            source_revision="abcdef0", source_clean=True,
                            environment_source=self.environment(), resource_scheduler=Scheduler())
            self.assertIsNotNone(processes[0].returncode)


if __name__ == "__main__":
    unittest.main()
