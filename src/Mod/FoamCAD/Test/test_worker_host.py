# SPDX-License-Identifier: LGPL-2.1-or-later
"""Host protocol, containment, durable-store and publication tests (§15.7).

Every test below runs on plain CPython. The ones that need a process start a
real one -- ``sys.executable`` rather than a mock -- because the properties
under test (a kernel limit refusing an allocation, an abrupt exit status, a
lease whose owner is genuinely dead) do not exist in a simulation. The live
FoamCADCmd evidence lives in ``Test/worker_process_check.py``; this file is
the part that can be asserted without a kernel session.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from Host.governance import (
    ExtensionLock,
    GovernanceError,
    LockedExtension,
    MutationLedger,
    evaluate as evaluate_governance,
    lock_from,
)
from Host.jobmanager import BackgroundJob, JobManager, JobManagerError
from Host.jobstore import (
    JobRecord,
    JobSpec,
    JobState,
    JobStore,
    JobStoreError,
    OwnerIdentity,
    next_queued,
    runnable_queue,
    state_from_worker,
)
from Host.limits import (
    LimitError,
    NullGuard,
    PosixRlimitGuard,
    clamp_rlimit,
    create_guard,
    rlimit_plan,
)
from Host.paths import (
    ApprovedRoots,
    PathPolicyError,
    approved_from,
    assert_tree_is_link_free,
    validate_relative,
    validate_segment,
)
from Host.protocol import (
    InputArtifact,
    OutputArtifact,
    ProtocolError,
    ResourceLimits,
    WorkerEvent,
    WorkerRequest,
    WorkerResult,
    WorkerState,
    capture_block,
    decode_message,
    encode_message,
    schema_request,
    schema_result,
)
from Host.publication import PublicationError, PublicationStore
from Host.operator import main as operator_main
from Host.supervisor import (
    Cancellation,
    DurableCancellation,
    MAXIMUM_PROGRESS_MESSAGE,
    PROGRESS_FILE,
    SupervisorError,
    WorkerSupervisor,
    read_progress,
)
from foamcad.capability.modes import (
    BuildProfile,
    Extension,
    ExtensionTrust,
    MutationClass,
    OperatingMode,
)


ZERO = "0" * 64
EMPTY = hashlib.sha256(b"").hexdigest()


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def request(
    command=None,
    *,
    workspace="job-1",
    inputs=(),
    outputs=(),
    limits=None,
    environment=None,
):
    # BUG-3985: 60 s wall, as BUG-3243 gave its own tests; a loaded machine took over 5 s to start the interpreter
    return WorkerRequest(
        "request-1", "job-1", tuple(command or (sys.executable, "-c", "pass")),
        workspace, tuple(inputs), tuple(outputs), limits or ResourceLimits(
            wall_seconds=60, cpu_seconds=5, memory_bytes=512 * 1024**2,
            output_bytes=1024 * 1024, process_count=2,
        ), environment or {},
    )


class TestWorkerProtocol(unittest.TestCase):
    def test_resource_limits_accept_bounded_values(self):
        limits = ResourceLimits(1, 1, 16 * 1024**2, 1024, 1)
        self.assertEqual(limits.process_count, 1)

    def test_resource_limits_reject_unsafe_ranges(self):
        cases = (
            dict(wall_seconds=0), dict(cpu_seconds=0), dict(memory_bytes=1),
            dict(output_bytes=1), dict(process_count=0), dict(process_count=65),
        )
        for changes in cases:
            values = dict(wall_seconds=1, cpu_seconds=1, memory_bytes=16 * 1024**2, output_bytes=1024, process_count=1)
            values.update(changes)
            with self.assertRaises(ProtocolError, msg=changes):
                ResourceLimits(**values)

    def test_input_artifact_validates_relative_path_digest_and_size(self):
        item = InputArtifact("inputs/model.FCStd", ZERO, 0)
        self.assertEqual(item.path, "inputs/model.FCStd")
        with self.assertRaises(ProtocolError):
            InputArtifact("../escape", ZERO, 0)
        with self.assertRaises(ProtocolError):
            InputArtifact("a", "short", 0)
        with self.assertRaises(ProtocolError):
            InputArtifact("a", ZERO, -1)

    def test_output_artifact_has_same_boundary_checks(self):
        self.assertEqual(OutputArtifact("out.json", ZERO, 1).size, 1)
        with self.assertRaises(ProtocolError):
            OutputArtifact("C:/out", ZERO, 1)

    def test_request_rejects_empty_command(self):
        with self.assertRaises(ProtocolError):
            WorkerRequest("r", "j", (), "w", (), (), ResourceLimits())

    def test_request_rejects_nul_argument(self):
        with self.assertRaises(ProtocolError):
            request((sys.executable, "bad\x00arg"))

    def test_request_rejects_workspace_escape(self):
        with self.assertRaises(ProtocolError):
            request(workspace="../outside")

    def test_request_rejects_casefold_duplicate_inputs(self):
        with self.assertRaises(ProtocolError):
            request(inputs=(InputArtifact("A", ZERO, 0), InputArtifact("a", ZERO, 0)))

    def test_request_rejects_casefold_duplicate_outputs(self):
        with self.assertRaises(ProtocolError):
            request(outputs=("Out.json", "out.JSON"))

    def test_request_rejects_unsafe_environment_key(self):
        with self.assertRaises(ProtocolError):
            request(environment={"Path": "x"})

    def test_request_rejects_environment_nul(self):
        with self.assertRaises(ProtocolError):
            request(environment={"SAFE": "x\x00y"})

    def test_request_round_trip_from_dict(self):
        original = request(outputs=("out.json",), environment={"SAFE": "yes"})
        loaded = WorkerRequest.from_dict(original.to_dict())
        self.assertEqual(original, loaded)

    def test_request_from_dict_rejects_unknown_fields(self):
        with self.assertRaises(ProtocolError):
            WorkerRequest.from_dict(request().to_dict() | {"shell": True})

    def test_protocol_encode_is_one_canonical_json_line(self):
        message = encode_message({"b": 2, "a": 1})
        self.assertEqual(message, b'{"a":1,"b":2}\n')
        self.assertEqual(decode_message(message), {"a": 1, "b": 2})

    def test_protocol_decode_requires_newline_object_and_size(self):
        with self.assertRaises(ProtocolError):
            decode_message(b"{}")
        with self.assertRaises(ProtocolError):
            decode_message(b"[]\n")
        with self.assertRaises(ProtocolError):
            decode_message(b'{"x":"long"}\n', maximum=2)

    def test_event_requires_positive_contiguous_ready_fields(self):
        event = WorkerEvent(1, "started", 1, {"pid": 10})
        self.assertEqual(event.payload["pid"], 10)
        with self.assertRaises(ProtocolError):
            WorkerEvent(0, "bad", 1, {})

    def test_event_payload_rejects_nonfinite_or_unknown_type(self):
        with self.assertRaises(ProtocolError):
            WorkerEvent(1, "x", 1, {"value": float("nan")})
        with self.assertRaises(ProtocolError):
            WorkerEvent(1, "x", 1, {"value": object()})

    def test_worker_result_requires_terminal_state(self):
        with self.assertRaises(ProtocolError):
            WorkerResult("r", "j", WorkerState.RUNNING, None, 1, 2, (), (), ZERO, ZERO)

    def test_worker_result_requires_contiguous_event_sequence(self):
        events = (WorkerEvent(2, "finished", 1, {}),)
        with self.assertRaises(ProtocolError):
            WorkerResult("r", "j", WorkerState.SUCCEEDED, 0, 1, 2, (), events, ZERO, ZERO)

    def test_worker_result_ok_is_exact(self):
        success = WorkerResult("r", "j", WorkerState.SUCCEEDED, 0, 1, 2, (), (), ZERO, ZERO)
        failure = WorkerResult("r", "j", WorkerState.FAILED, 1, 1, 2, (), (), ZERO, ZERO)
        self.assertTrue(success.ok)
        self.assertFalse(failure.ok)


class TestShippedSchemaConformance(unittest.TestCase):
    """The published contract, validated against the file that defines it."""

    def setUp(self):
        from foamcad.release.schemas import SchemaRegistry  # noqa: PLC0415

        self.registry = SchemaRegistry(
            Path(__file__).resolve().parents[1] / "Resources" / "schemas"
        )
        try:
            import jsonschema  # noqa: F401,PLC0415
        except ImportError:
            self.skipTest("jsonschema is not installed in this environment")

    def test_projected_request_validates_against_the_shipped_schema(self):
        original = request(
            inputs=(InputArtifact("in/job.json", ZERO, 12),),
            outputs=("out/model.FCStd",),
        )
        body = schema_request(original, operation="CAD.PRIMITIVE.CREATE",
                              arguments={"kind": "box"})
        self.assertEqual(self.registry.validate(body), ())
        self.assertEqual(body["operation"], "cad.primitive.create")
        self.assertEqual(body["output_files"], ["out/model.FCStd"])

    def test_projected_result_validates_against_the_shipped_schema(self):
        result = WorkerResult(
            "request-1", "job-1", WorkerState.SUCCEEDED, 0, 1, 5,
            (OutputArtifact("out/model.FCStd", ZERO, 3),), (), EMPTY, EMPTY,
        )
        body = schema_result(
            result,
            stdout=capture_block(sha256=EMPTY, total_bytes=0, text="", truncated=False),
            stderr=capture_block(sha256=EMPTY, total_bytes=0, text="", truncated=False),
        )
        self.assertEqual(self.registry.validate(body), ())
        self.assertEqual(body["decision"], "pass")

    def test_a_failed_and_a_rejected_result_get_distinct_decisions(self):
        failed = WorkerResult("r", "j", WorkerState.FAILED, 3, 1, 2, (), (), EMPTY, EMPTY,
                              detail="worker exited with code 3")
        rejected = WorkerResult("r", "j", WorkerState.PROTOCOL_ERROR, None, 1, 2, (), (),
                                EMPTY, EMPTY, detail="input bytes do not match request")
        empty = capture_block(sha256=EMPTY, total_bytes=0, text="", truncated=False)
        self.assertEqual(
            schema_result(failed, stdout=empty, stderr=empty)["decision"], "fail"
        )
        body = schema_result(rejected, stdout=empty, stderr=empty)
        self.assertEqual(body["decision"], "incomplete")
        self.assertEqual(self.registry.validate(body), ())

    def test_capture_block_counts_captured_bytes_not_characters(self):
        block = capture_block(
            sha256=EMPTY, total_bytes=99, text="é", truncated=True
        )
        self.assertEqual(block["captured_bytes"], 2)
        self.assertEqual(block["total_bytes"], 99)
        self.assertTrue(block["truncated"])

    def test_an_identifier_that_cannot_be_projected_is_an_error(self):
        with self.assertRaises(ProtocolError):
            schema_request(request(), operation="not a valid id!")


class SupervisorCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sources = self.root / "sources"
        self.workspaces = self.root / "workspaces"
        self.sources.mkdir()
        self.supervisor = WorkerSupervisor(
            self.workspaces, allowed_executables=(Path(sys.executable),),
            base_environment=os.environ, poll_seconds=0.01,
        )

    def tearDown(self):
        self.temp.cleanup()

    def execute(self, req, **kwargs):
        return self.supervisor.run(req, source_root=self.sources, **kwargs)


class TestWorkerSupervisor(SupervisorCase):
    def test_unapproved_executable_is_protocol_error(self):
        req = request((str(self.root / "evil.exe"),))
        result = self.execute(req)
        self.assertEqual(result.state, WorkerState.PROTOCOL_ERROR)
        self.assertIn("not approved", result.detail)

    def test_successful_empty_worker_is_contained(self):
        result = self.execute(request())
        self.assertTrue(result.ok)
        self.assertEqual(result.returncode, 0)
        self.assertEqual([item.event for item in result.events], ["admitted", "started", "finished"])

    def test_nonzero_worker_is_failed_not_host_crash(self):
        result = self.execute(request((sys.executable, "-c", "raise SystemExit(7)")))
        self.assertEqual(result.state, WorkerState.FAILED)
        self.assertEqual(result.returncode, 7)

    def test_expected_output_is_hashed(self):
        code = "from pathlib import Path; Path('result.json').write_text('ok', encoding='utf-8')"
        result = self.execute(request((sys.executable, "-c", code), outputs=("result.json",)))
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.outputs[0].sha256, digest_bytes(b"ok"))
        self.assertEqual(result.outputs[0].size, 2)

    def test_missing_expected_output_fails(self):
        result = self.execute(request(outputs=("missing.json",)))
        self.assertEqual(result.state, WorkerState.FAILED)
        self.assertIn("missing", result.detail)

    def test_undeclared_output_fails(self):
        code = "from pathlib import Path; Path('surprise.txt').write_text('x')"
        result = self.execute(request((sys.executable, "-c", code)))
        self.assertEqual(result.state, WorkerState.FAILED)
        self.assertIn("undeclared outputs", result.detail)

    def test_declared_input_is_copied_and_verified(self):
        source = self.sources / "input.txt"
        source.write_bytes(b"hello")
        item = InputArtifact("input.txt", digest_bytes(b"hello"), 5)
        code = "from pathlib import Path; Path('output.txt').write_bytes(Path('input.txt').read_bytes()+b'!')"
        result = self.execute(request((sys.executable, "-c", code), inputs=(item,), outputs=("output.txt",)))
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.outputs[0].sha256, digest_bytes(b"hello!"))

    def test_changed_input_is_rejected_before_process_start(self):
        source = self.sources / "input.txt"
        source.write_bytes(b"changed")
        item = InputArtifact("input.txt", digest_bytes(b"expected"), 8)
        result = self.execute(request(inputs=(item,)))
        self.assertEqual(result.state, WorkerState.PROTOCOL_ERROR)
        self.assertEqual([item.event for item in result.events], ["rejected"])

    def test_nonempty_workspace_is_rejected(self):
        occupied = self.workspaces / "job-1"
        occupied.mkdir(parents=True)
        (occupied / "user-file").write_text("do not overwrite", "utf-8")
        result = self.execute(request())
        self.assertEqual(result.state, WorkerState.PROTOCOL_ERROR)
        self.assertTrue((occupied / "user-file").exists())

    def test_wall_timeout_terminates_worker(self):
        limits = ResourceLimits(0.1, 5, 512 * 1024**2, 1024, 2)
        result = self.execute(request((sys.executable, "-c", "import time; time.sleep(10)"), limits=limits))
        self.assertEqual(result.state, WorkerState.TIMED_OUT)
        self.assertIn("wall-time", result.detail)

    def test_pre_requested_cancellation_stops_worker(self):
        cancellation = Cancellation()
        cancellation.cancel()
        result = self.execute(
            request((sys.executable, "-c", "import time; time.sleep(10)")),
            cancellation=cancellation,
        )
        self.assertEqual(result.state, WorkerState.CANCELLED)

    def test_asynchronous_cancellation_stops_worker(self):
        cancellation = Cancellation()
        timer = threading.Timer(0.1, cancellation.cancel)
        timer.start()
        try:
            result = self.execute(
                request((sys.executable, "-c", "import time; time.sleep(10)")),
                cancellation=cancellation,
            )
        finally:
            timer.cancel()
        self.assertEqual(result.state, WorkerState.CANCELLED)

    def test_bounded_stdout_is_truncated_but_fully_hashed(self):
        payload = b"x" * 10000
        limits = ResourceLimits(5, 5, 512 * 1024**2, 1024, 2)
        code = "import sys; sys.stdout.buffer.write(b'x'*10000)"
        result = self.execute(request((sys.executable, "-c", code), limits=limits))
        self.assertTrue(result.ok)
        self.assertTrue(result.stdout_truncated)
        self.assertEqual(result.stdout_sha256, digest_bytes(payload))

    def test_stderr_is_captured_separately(self):
        code = "import sys; sys.stderr.write('problem')"
        result = self.execute(request((sys.executable, "-c", code)))
        self.assertEqual(result.stderr_sha256, digest_bytes(b"problem"))
        self.assertEqual(result.stdout_sha256, EMPTY)

    def test_environment_is_explicitly_injected(self):
        code = "import os; from pathlib import Path; Path('out').write_text(os.environ['ANSWER'])"
        result = self.execute(request((sys.executable, "-c", code), outputs=("out",), environment={"ANSWER": "42"}))
        self.assertTrue(result.ok, result.detail)
        self.assertEqual(result.outputs[0].sha256, digest_bytes(b"42"))

    def test_event_callback_receives_ordered_events(self):
        events = []
        result = self.execute(request(), on_event=events.append)
        self.assertTrue(result.ok)
        self.assertEqual([item.sequence for item in events], [1, 2, 3])

    def test_worker_creating_a_symlink_is_rejected(self):
        # A link inside the workspace would make the output digest a claim
        # about a file the supervisor never read.
        target = self.root / "outside.txt"
        target.write_text("outside", encoding="utf-8")
        code = (
            "import os,sys\n"
            "try:\n"
            "    os.symlink(sys.argv[1], 'link.txt')\n"
            "except OSError:\n"
            "    open('plain.txt','w').write('no privilege')\n"
        )
        result = self.execute(request((sys.executable, "-c", code, str(target))))
        self.assertEqual(result.state, WorkerState.FAILED)
        self.assertTrue(
            "link" in result.detail or "undeclared" in result.detail, result.detail
        )

    def test_workspace_traversal_in_request_is_refused(self):
        # ``WorkerRequest`` rejects this at construction, which is the point:
        # the escape never reaches the filesystem layer at all.
        with self.assertRaises(ProtocolError):
            request(workspace="../../elsewhere")

    def test_capture_reports_containment_and_usage(self):
        capture = {}
        result = self.execute(request(), capture=capture)
        self.assertTrue(result.ok)
        self.assertIn("mechanism", capture["containment"])
        self.assertIn("peak_memory_bytes", capture["usage"])

    def test_os_container_is_used_when_the_platform_provides_one(self):
        capture = {}
        self.execute(request(), capture=capture)
        if os.name == "nt":
            self.assertEqual(capture["containment"]["mechanism"], "windows-job-object")
            self.assertTrue(capture["containment"]["supported"])
            self.assertTrue(capture["containment"]["kill_on_job_close"])

    def test_required_os_limits_refuse_to_run_uncontained(self):
        supervisor = WorkerSupervisor(
            self.workspaces / "strict", allowed_executables=(Path(sys.executable),),
            base_environment=os.environ, poll_seconds=0.01,
            enforce_os_limits=False, require_os_limits=True,
        )
        result = supervisor.run(request(workspace="strict-job"), source_root=self.sources)
        self.assertEqual(result.state, WorkerState.PROTOCOL_ERROR)
        self.assertIn("required but unavailable", result.detail)

    def test_process_count_limit_is_enforced_by_the_kernel(self):
        if os.name != "nt":
            self.skipTest("job-object process accounting is a Windows path")
        limits = ResourceLimits(30, 30, 512 * 1024**2, 1024 * 1024, 1)
        code = (
            "import subprocess,sys\n"
            "subprocess.run([sys.executable,'-c','pass'],check=True)\n"
        )
        result = self.execute(request((sys.executable, "-c", code), limits=limits))
        # Either the kernel refused the extra process (child fails) or the
        # supervisor's accounting caught it. Both are enforcement; silently
        # succeeding is not.
        self.assertIn(
            result.state, (WorkerState.FAILED, WorkerState.RESOURCE_EXCEEDED)
        )

    def test_durable_cancellation_reads_an_external_flag(self):
        flag = self.root / "cancel.flag"
        cancellation = DurableCancellation(flag.exists)
        self.assertFalse(cancellation.requested)
        flag.write_text("stop", encoding="utf-8")
        self.assertTrue(cancellation.requested)

    def test_durable_cancellation_survives_a_broken_predicate(self):
        def explode():
            raise OSError("the store is unreadable")

        # An unreadable flag must not wedge a running job into never finishing.
        self.assertFalse(DurableCancellation(explode).requested)

    def test_durable_cancellation_stops_a_real_worker(self):
        flag = self.root / "stop.flag"
        cancellation = DurableCancellation(flag.exists)
        timer = threading.Timer(0.2, lambda: flag.write_text("x", encoding="utf-8"))
        timer.start()
        try:
            result = self.execute(
                request((sys.executable, "-c", "import time; time.sleep(30)")),
                cancellation=cancellation,
            )
        finally:
            timer.cancel()
        self.assertEqual(result.state, WorkerState.CANCELLED)

    def test_bounded_output_records_the_full_total_even_when_truncated(self):
        capture = {}
        limits = ResourceLimits(15, 15, 512 * 1024**2, 1024, 2)
        code = "import sys; sys.stdout.buffer.write(b'y'*50000)"
        result = self.execute(
            request((sys.executable, "-c", code), limits=limits), capture=capture
        )
        self.assertTrue(result.ok)
        self.assertTrue(result.stdout_truncated)
        self.assertEqual(capture["stdout_total_bytes"], 50000)
        self.assertEqual(len(capture["stdout_text"]), 1024)
        self.assertEqual(result.stdout_sha256, digest_bytes(b"y" * 50000))


# =====================================================================
# §21.1 path policy
# =====================================================================


class TestPathPolicy(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.project = self.root / "project"
        self.scratch = self.root / "scratch"
        self.outside = self.root / "outside"
        for folder in (self.project, self.scratch, self.outside):
            folder.mkdir()
        self.approved = ApprovedRoots((self.project, self.scratch))

    def tearDown(self):
        self.temp.cleanup()

    def test_traversal_forms_are_all_rejected(self):
        for candidate in (
            "..", "../x", "a/../../b", "a\\..\\..\\b", "./x", "a/./b",
            "a//b", "", "  ", "x/..",
        ):
            with self.assertRaises(PathPolicyError, msg=candidate):
                validate_relative(candidate)

    def test_absolute_and_device_paths_are_rejected(self):
        for candidate in (
            "/etc/passwd", "C:/Windows", "C:out", "\\\\server\\share",
            "//server/share", "\\\\?\\C:\\x",
        ):
            with self.assertRaises(PathPolicyError, msg=candidate):
                validate_relative(candidate)

    def test_alternate_data_streams_are_rejected(self):
        with self.assertRaises(PathPolicyError):
            validate_relative("model.FCStd:secret")

    def test_reserved_device_names_are_rejected_with_or_without_suffix(self):
        for candidate in ("CON", "con", "NUL.txt", "com1", "LPT3.FCStd", "AUX"):
            with self.assertRaises(PathPolicyError, msg=candidate):
                validate_segment(candidate)

    def test_trailing_dot_or_space_is_rejected(self):
        for candidate in ("evil.exe.", "evil.exe ", " leading"):
            with self.assertRaises(PathPolicyError, msg=candidate):
                validate_segment(candidate)

    def test_control_characters_and_nul_are_rejected(self):
        with self.assertRaises(PathPolicyError):
            validate_relative("a\x00b")
        with self.assertRaises(PathPolicyError):
            validate_segment("a\nb")

    def test_over_long_names_and_depths_are_rejected(self):
        with self.assertRaises(PathPolicyError):
            validate_segment("x" * 256)
        with self.assertRaises(PathPolicyError):
            validate_relative("/".join(["a"] * 65))

    def test_legal_paths_normalise_to_posix(self):
        self.assertEqual(validate_relative("out\\a\\b.txt"), "out/a/b.txt")
        self.assertEqual(validate_relative("out/a/b.txt"), "out/a/b.txt")

    def test_roots_must_exist_and_not_nest(self):
        with self.assertRaises(PathPolicyError):
            ApprovedRoots((self.root / "absent",))
        with self.assertRaises(PathPolicyError):
            ApprovedRoots(())
        nested = self.project / "inner"
        nested.mkdir()
        with self.assertRaises(PathPolicyError):
            ApprovedRoots((self.project, nested))

    def test_containment_answers_are_exact(self):
        self.assertTrue(self.approved.contains(self.project / "a" / "b"))
        self.assertFalse(self.approved.contains(self.outside / "a"))
        with self.assertRaises(PathPolicyError):
            self.approved.root_for(self.outside / "a")

    def test_resolve_within_refuses_an_unapproved_staging_root(self):
        with self.assertRaises(PathPolicyError):
            self.approved.resolve_within(self.outside, "a.txt")

    def test_resolve_within_allows_a_missing_leaf(self):
        target = self.approved.resolve_within(self.project, "out/new.json")
        self.assertEqual(target, self.project / "out" / "new.json")

    def test_resolve_within_refuses_traversal_through_a_real_link(self):
        link = self.project / "hop"
        if not _make_link(link, self.outside):
            self.skipTest("this account cannot create a directory link")
        (self.outside / "secret.txt").write_text("secret", encoding="utf-8")
        # Proof the escape is live before asserting that it is refused.
        self.assertEqual(
            (link / "secret.txt").read_text(encoding="utf-8"), "secret"
        )
        with self.assertRaises(PathPolicyError):
            self.approved.resolve_within(self.project, "hop/secret.txt")

    def test_verify_existing_refuses_a_linked_leaf(self):
        target = self.outside / "payload.txt"
        target.write_text("x", encoding="utf-8")
        link = self.project / "payload.txt"
        if not _make_file_link(link, target):
            self.skipTest("this account cannot create a file link")
        with self.assertRaises(PathPolicyError):
            self.approved.verify_existing(link)

    def test_link_free_tree_walk_finds_files_and_rejects_links(self):
        tree = self.project / "tree"
        (tree / "nested").mkdir(parents=True)
        (tree / "a.txt").write_text("a", encoding="utf-8")
        (tree / "nested" / "b.txt").write_text("b", encoding="utf-8")
        self.assertEqual(
            assert_tree_is_link_free(tree), ("a.txt", "nested/b.txt")
        )
        if _make_link(tree / "hop", self.outside):
            with self.assertRaises(PathPolicyError):
                assert_tree_is_link_free(tree)

    def test_approved_from_builds_the_default_pair(self):
        roots = approved_from(self.project, self.scratch)
        self.assertEqual(len(roots.roots), 2)
        self.assertEqual(sorted(roots.to_dict()["roots"]), sorted(roots.to_dict()["roots"]))


def _make_link(link: Path, target: Path) -> bool:
    """Create a real directory redirect, or report that we cannot."""
    if os.name == "nt":
        done = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True, text=True, timeout=30,
        )
        return done.returncode == 0 and link.exists()
    try:
        link.symlink_to(target, target_is_directory=True)
        return True
    except OSError:
        return False


def _make_file_link(link: Path, target: Path) -> bool:
    try:
        link.symlink_to(target)
        return link.is_symlink()
    except (OSError, NotImplementedError):
        return False


# =====================================================================
# §15.7 durable job store
# =====================================================================


def job_spec(job_id="job-a", revision="rev-child", parent="rev-parent", **changes):
    values = dict(
        job_id=job_id, operation="CAD.BUILD", revision_id=revision,
        parent_revision_id=parent, command=(sys.executable, "-c", "pass"),
        limits=ResourceLimits(10, 10, 64 * 1024**2, 1 << 20, 1),
        expected_outputs=("out/result.json",),
    )
    values.update(changes)
    return JobSpec(**values)


class JobStoreCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = JobStore(self.root / "store", lease_seconds=2.0)

    def tearDown(self):
        self.temp.cleanup()

    def owner(self, worker_id="w1", pid=None):
        return OwnerIdentity(worker_id=worker_id, pid=pid or os.getpid())


class TestJobSpec(unittest.TestCase):
    def test_spec_digest_is_stable_and_covers_the_command(self):
        first = job_spec(created_ns=1)
        second = job_spec(created_ns=1)
        self.assertEqual(first.spec_sha256, second.spec_sha256)
        other = job_spec(created_ns=1, command=(sys.executable, "-c", "print(1)"))
        self.assertNotEqual(first.spec_sha256, other.spec_sha256)

    def test_spec_round_trips_through_json(self):
        original = job_spec(environment={"FOAMCAD_X": "1"})
        loaded = JobSpec.from_dict(original.to_dict())
        self.assertEqual(loaded.spec_sha256, original.spec_sha256)
        self.assertEqual(loaded.environment, {"FOAMCAD_X": "1"})

    def test_a_worker_may_not_target_its_own_parent(self):
        with self.assertRaises(JobStoreError):
            job_spec(revision="rev-x", parent="rev-x")

    def test_unsafe_job_ids_are_refused(self):
        for candidate in ("../escape", "job/../x", "", "-leading", "a" * 200, "CON"):
            with self.assertRaises(JobStoreError, msg=candidate):
                job_spec(job_id=candidate)

    def test_expected_outputs_are_path_validated(self):
        with self.assertRaises(JobStoreError):
            job_spec(expected_outputs=("../escape.json",))
        with self.assertRaises(JobStoreError):
            job_spec(expected_outputs=("out/model.FCStd:hidden",))

    def test_declared_input_paths_are_path_validated(self):
        with self.assertRaises(JobStoreError):
            job_spec(inputs=({"path": "../secret.txt", "sha256": "0" * 64, "size": 1},))

    def test_attempt_budget_is_bounded(self):
        with self.assertRaises(JobStoreError):
            job_spec(maximum_attempts=0)
        with self.assertRaises(JobStoreError):
            job_spec(maximum_attempts=11)

    def test_empty_command_is_refused(self):
        with self.assertRaises(JobStoreError):
            job_spec(command=())


class TestJobStore(JobStoreCase):
    def test_submitted_job_is_queued_and_readable(self):
        record = self.store.submit(job_spec())
        self.assertEqual(record.state, JobState.QUEUED)
        self.assertEqual(record.attempt, 0)
        self.assertEqual(self.store.job_ids(), ("job-a",))

    def test_submission_is_idempotent_for_identical_bytes(self):
        spec = job_spec(created_ns=99)
        self.store.submit(spec)
        again = self.store.submit(spec)
        self.assertEqual(again.state, JobState.QUEUED)
        self.assertEqual(len(self.store.events("job-a")), 1)

    def test_resubmitting_different_bytes_under_one_id_is_refused(self):
        self.store.submit(job_spec(created_ns=1))
        with self.assertRaises(JobStoreError):
            self.store.submit(job_spec(created_ns=2))

    def test_state_survives_a_new_store_object(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        reopened = JobStore(self.root / "store")
        record = reopened.read("job-a")
        self.assertEqual(record.state, JobState.LEASED)
        self.assertEqual(record.attempt, 1)

    def test_corrupt_state_digest_is_detected(self):
        self.store.submit(job_spec())
        path = self.root / "store" / "jobs" / "job-a" / "state.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        body["attempt"] = 99
        path.write_text(json.dumps(body), encoding="utf-8")
        with self.assertRaises(JobStoreError):
            self.store.read("job-a")

    def test_corrupt_spec_digest_is_detected(self):
        self.store.submit(job_spec())
        path = self.root / "store" / "jobs" / "job-a" / "spec.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        body["spec"]["operation"] = "CAD.SOMETHING.ELSE"
        path.write_text(json.dumps(body), encoding="utf-8")
        with self.assertRaises(JobStoreError):
            self.store.read_spec("job-a")

    def test_missing_job_is_an_error_not_a_default(self):
        with self.assertRaises(JobStoreError):
            self.store.read("never-submitted")

    def test_illegal_transitions_are_refused(self):
        self.store.submit(job_spec())
        with self.assertRaises(JobStoreError):
            self.store.transition("job-a", JobState.SUCCEEDED)
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        self.store.transition("job-a", JobState.SUCCEEDED, detail="done")
        with self.assertRaises(JobStoreError):
            self.store.transition("job-a", JobState.RUNNING)

    def test_terminal_states_release_the_lease_file(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        lease = self.root / "store" / "jobs" / "job-a" / "owner.json"
        self.assertTrue(lease.is_file())
        self.store.transition("job-a", JobState.FAILED, detail="nope")
        self.assertFalse(lease.exists())
        self.assertIsNone(self.store.read("job-a").owner)

    def test_a_leased_job_cannot_be_claimed_twice(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        with self.assertRaises(JobStoreError):
            self.store.claim("job-a", self.owner("w2"))

    def test_two_jobs_on_one_revision_cannot_both_be_leased(self):
        self.store.submit(job_spec("job-a", revision="rev-shared"))
        self.store.submit(job_spec("job-b", revision="rev-shared"))
        self.store.claim("job-a", self.owner())
        with self.assertRaises(JobStoreError) as caught:
            self.store.claim("job-b", self.owner("w2"))
        self.assertIn("concurrent writers", str(caught.exception))

    def test_a_different_revision_is_not_blocked(self):
        self.store.submit(job_spec("job-a", revision="rev-1"))
        self.store.submit(job_spec("job-b", revision="rev-2"))
        self.store.claim("job-a", self.owner())
        record = self.store.claim("job-b", self.owner("w2"))
        self.assertEqual(record.state, JobState.LEASED)

    def test_attempt_budget_stops_reclaiming(self):
        self.store.submit(job_spec(maximum_attempts=1))
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.INTERRUPTED, detail="crash")
        self.store.transition("job-a", JobState.QUEUED)
        with self.assertRaises(JobStoreError):
            self.store.claim("job-a", self.owner())

    def test_heartbeat_extends_a_live_lease(self):
        self.store.submit(job_spec())
        first = self.store.claim("job-a", self.owner())
        time.sleep(0.05)
        second = self.store.heartbeat("job-a")
        self.assertGreater(second.lease_expires_ns, first.lease_expires_ns)

    def test_heartbeat_on_a_finished_job_is_an_error(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.FAILED, detail="x")
        with self.assertRaises(JobStoreError):
            self.store.heartbeat("job-a")

    def test_next_queued_skips_a_contended_revision(self):
        self.store.submit(job_spec("job-a", revision="rev-1", created_ns=1))
        self.store.submit(job_spec("job-b", revision="rev-2", created_ns=2))
        self.store.claim("job-a", self.owner())
        picked = next_queued(self.store)
        self.assertEqual(picked.job_id, "job-b")
        self.assertIsNone(next_queued(self.store, exclude_revisions=("rev-2",)))

    def test_next_queued_is_oldest_first(self):
        self.store.submit(job_spec("job-b", revision="rev-2", created_ns=200))
        self.store.submit(job_spec("job-a", revision="rev-1", created_ns=100))
        self.assertEqual(next_queued(self.store).job_id, "job-a")


class TestJobStoreCancellation(JobStoreCase):
    def test_cancelling_a_queued_job_finishes_it_immediately(self):
        self.store.submit(job_spec())
        self.store.request_cancellation("job-a", actor="operator", reason="no longer needed")
        self.assertEqual(self.store.read("job-a").state, JobState.CANCELLED)

    def test_cancelling_a_running_job_moves_it_to_cancelling(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        self.store.request_cancellation("job-a", actor="operator")
        self.assertEqual(self.store.read("job-a").state, JobState.CANCELLING)

    def test_cancellation_is_durable_and_idempotent(self):
        self.store.submit(job_spec())
        first = self.store.request_cancellation("job-a", actor="a", reason="one")
        second = self.store.request_cancellation("job-a", actor="b", reason="two")
        self.assertEqual(first, second)
        self.assertTrue(JobStore(self.root / "store").cancellation_requested("job-a"))

    def test_cancellation_flag_is_visible_to_another_store_object(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        other = JobStore(self.root / "store")
        self.assertFalse(other.cancellation_requested("job-a"))
        other.request_cancellation("job-a", actor="cli")
        self.assertTrue(self.store.cancellation_requested("job-a"))

    def test_protocol_error_can_finish_a_cancelling_job(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        self.store.request_cancellation("job-a", actor="operator")
        finished = self.store.transition(
            "job-a", JobState.PROTOCOL_ERROR, detail="worker rejected the request"
        )
        self.assertEqual(finished.state, JobState.PROTOCOL_ERROR)
        self.assertIsNone(finished.owner)


class TestJobStoreEvents(JobStoreCase):
    def test_events_are_sequenced_and_hash_chained(self):
        self.store.submit(job_spec())
        self.store.append_event("job-a", "progress", {"percent": 10})
        self.store.append_event("job-a", "progress", {"percent": 50})
        events = self.store.events("job-a")
        self.assertEqual([item["sequence"] for item in events], [1, 2, 3])
        self.assertEqual(events[1]["previous_sha256"], events[0]["sha256"])
        self.assertTrue(self.store.verify_events("job-a"))

    def test_an_edited_event_breaks_the_chain(self):
        self.store.submit(job_spec())
        self.store.append_event("job-a", "progress", {"percent": 10})
        path = self.root / "store" / "jobs" / "job-a" / "events.ndjson"
        lines = path.read_text(encoding="utf-8").splitlines()
        body = json.loads(lines[-1])
        body["payload"] = {"percent": 100}
        lines[-1] = json.dumps(body, sort_keys=True, separators=(",", ":"))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertFalse(self.store.verify_events("job-a"))

    def test_a_removed_event_breaks_the_chain(self):
        self.store.submit(job_spec())
        self.store.append_event("job-a", "one", {})
        self.store.append_event("job-a", "two", {})
        path = self.root / "store" / "jobs" / "job-a" / "events.ndjson"
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(lines[:1] + lines[2:]) + "\n", encoding="utf-8")
        self.assertFalse(self.store.verify_events("job-a"))

    def test_events_record_every_transition(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        self.store.transition("job-a", JobState.SUCCEEDED, detail="done")
        names = [item["event"] for item in self.store.events("job-a")]
        self.assertEqual(names.count("state"), 2)
        self.assertIn("leased", names)


class TestJobStoreRecovery(JobStoreCase):
    def test_a_dead_owner_is_requeued(self):
        self.store.submit(job_spec(maximum_attempts=3))
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait(timeout=60)
        self.store.claim("job-a", self.owner("ghost", dead.pid))
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        actions = self.store.recover()
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["outcome"], "requeued")
        self.assertEqual(self.store.read("job-a").state, JobState.QUEUED)

    def test_an_expired_lease_is_reclaimed_even_for_a_live_owner(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner(), lease_seconds=1.0)
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        future = time.time_ns() + 10 * 1_000_000_000
        actions = self.store.recover(now_ns=future)
        self.assertEqual(actions[0]["reason"], "lease expired")
        self.assertEqual(self.store.read("job-a").state, JobState.QUEUED)

    def test_a_live_owner_within_its_lease_is_left_alone(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner(), lease_seconds=600.0)
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        self.assertEqual(self.store.recover(), ())
        self.assertEqual(self.store.read("job-a").state, JobState.RUNNING)

    def test_exhausted_attempts_are_abandoned_not_requeued(self):
        self.store.submit(job_spec(maximum_attempts=1))
        self.store.claim("job-a", self.owner(), lease_seconds=1.0)
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        actions = self.store.recover(now_ns=time.time_ns() + 10**10)
        self.assertEqual(actions[0]["outcome"], "abandoned")
        self.assertEqual(self.store.read("job-a").state, JobState.ABANDONED)

    def test_recovery_records_the_interruption_in_the_durable_log(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner(), lease_seconds=1.0)
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        self.store.recover(now_ns=time.time_ns() + 10**10)
        names = [item["event"] for item in self.store.events("job-a")]
        self.assertIn("interrupted", names)
        self.assertTrue(self.store.verify_events("job-a"))

    def test_a_cross_host_owner_is_judged_only_by_the_clock(self):
        self.store.submit(job_spec())
        owner = OwnerIdentity(worker_id="remote", pid=1, host="another-machine")
        self.store.claim("job-a", owner, lease_seconds=600.0)
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        self.assertEqual(self.store.recover(), ())

    def test_terminal_jobs_are_never_recovered(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)
        self.store.transition("job-a", JobState.SUCCEEDED, detail="done")
        self.assertEqual(self.store.recover(now_ns=time.time_ns() + 10**12), ())

    def test_worker_states_map_onto_durable_states(self):
        self.assertEqual(state_from_worker(WorkerState.TIMED_OUT), JobState.TIMED_OUT)
        self.assertEqual(state_from_worker(WorkerState.SUCCEEDED), JobState.SUCCEEDED)
        self.assertEqual(state_from_worker(WorkerState.STARTING), JobState.LEASED)


# =====================================================================
# §3.12 atomic publication
# =====================================================================


class PublicationCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.staging_root = self.root / "staging"
        self.store_root = self.root / "publications"
        self.staging_root.mkdir()
        self.approved = ApprovedRoots((self.staging_root,))
        self.store = PublicationStore(self.store_root, approved=self.approved)
        self.store.initialise_head("rev-root")

    def tearDown(self):
        self.temp.cleanup()

    def staged(self, name="job-1", files=(("model.json", b"{}"),)) -> Path:
        folder = self.staging_root / name
        folder.mkdir(parents=True, exist_ok=True)
        for relative, payload in files:
            target = folder / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        return folder


class TestAtomicPublication(PublicationCase):
    def test_a_validated_result_publishes_and_advances_the_head(self):
        receipt = self.store.publish(
            self.staged(), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root", expected_outputs=("model.json",),
        )
        self.assertTrue(receipt.published)
        self.assertTrue(receipt.head_advanced)
        self.assertEqual(self.store.head(), "rev-1")
        self.assertEqual(self.store.verify("rev-1"), ())

    def test_the_staging_directory_is_gone_after_publication(self):
        staging = self.staged()
        self.store.publish(
            staging, job_id="job-1", revision_id="rev-1", parent_revision_id="rev-root",
        )
        self.assertFalse(staging.exists())

    def test_a_missing_expected_output_discards_without_moving_the_head(self):
        staging = self.staged()
        receipt = self.store.publish(
            staging, job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root", expected_outputs=("absent.json",),
        )
        self.assertFalse(receipt.published)
        self.assertEqual(self.store.head(), "rev-root")
        self.assertFalse(self.store.exists("rev-1"))
        self.assertFalse(staging.exists())

    def test_a_digest_mismatch_discards(self):
        receipt = self.store.publish(
            self.staged(), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root",
            declared_digests={"model.json": "0" * 64},
        )
        self.assertFalse(receipt.published)
        self.assertIn("digest mismatch", receipt.findings[0])
        self.assertEqual(self.store.head(), "rev-root")

    def test_a_failing_validator_discards(self):
        receipt = self.store.publish(
            self.staged(), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root",
            validator=lambda files: ["the geometry did not validate"],
        )
        self.assertFalse(receipt.published)
        self.assertEqual(receipt.findings, ("the geometry did not validate",))
        self.assertEqual(self.store.revision_ids(), ())

    def test_the_validator_sees_every_staged_file(self):
        seen = {}
        self.store.publish(
            self.staged(files=(("a.json", b"1"), ("nested/b.json", b"22"))),
            job_id="job-1", revision_id="rev-1", parent_revision_id="rev-root",
            validator=lambda files: seen.setdefault("files", files) and [],
        )
        self.assertEqual(
            sorted(item["path"] for item in seen["files"]), ["a.json", "nested/b.json"]
        )
        self.assertEqual(seen["files"][0]["size"], 1)

    def test_republishing_an_existing_revision_is_refused(self):
        self.store.publish(
            self.staged("first"), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root",
        )
        with self.assertRaises(PublicationError):
            self.store.publish(
                self.staged("second"), job_id="job-2", revision_id="rev-1",
                parent_revision_id="rev-root",
            )

    def test_published_files_are_read_only(self):
        self.store.publish(
            self.staged(), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root",
        )
        target = self.store.revision_path("rev-1") / "model.json"
        with self.assertRaises((PermissionError, OSError)):
            target.write_bytes(b"tampered")

    def test_a_stale_parent_publishes_but_does_not_move_the_head(self):
        self.store.publish(
            self.staged("a"), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root",
        )
        # A manager that lost its lease and came back must not overwrite the
        # revision that replaced it.
        receipt = self.store.publish(
            self.staged("b"), job_id="job-2", revision_id="rev-2",
            parent_revision_id="rev-root",
        )
        self.assertTrue(receipt.published)
        self.assertFalse(receipt.head_advanced)
        self.assertEqual(self.store.head(), "rev-1")

    def test_a_symlinked_staging_file_is_refused(self):
        staging = self.staged()
        outside = self.root / "outside.json"
        outside.write_bytes(b"{}")
        if not _make_file_link(staging / "linked.json", outside):
            self.skipTest("this account cannot create a file link")
        receipt = self.store.publish(
            staging, job_id="job-1", revision_id="rev-1", parent_revision_id="rev-root",
        )
        self.assertFalse(receipt.published)
        self.assertIn("link", receipt.findings[0])

    def test_staging_outside_the_approved_roots_is_refused(self):
        rogue = self.root / "rogue"
        rogue.mkdir()
        (rogue / "model.json").write_bytes(b"{}")
        with self.assertRaises(PublicationError):
            self.store.publish(
                rogue, job_id="job-1", revision_id="rev-1", parent_revision_id="rev-root",
            )

    def test_discard_leaves_the_head_and_deletes_only_the_staging_tree(self):
        staging = self.staged()
        receipt = self.store.discard(
            staging, job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root", reason="the worker crashed",
        )
        self.assertFalse(receipt.published)
        self.assertFalse(staging.exists())
        self.assertEqual(self.store.head(), "rev-root")
        self.assertTrue(self.staging_root.is_dir())

    def test_discard_refuses_to_delete_outside_the_approved_roots(self):
        rogue = self.root / "precious"
        rogue.mkdir()
        with self.assertRaises(PublicationError):
            self.store.discard(
                rogue, job_id="job-1", revision_id="rev-1",
                parent_revision_id="rev-root", reason="x",
            )
        self.assertTrue(rogue.is_dir())

    def test_verify_detects_a_tampered_published_file(self):
        self.store.publish(
            self.staged(), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root",
        )
        target = self.store.revision_path("rev-1") / "model.json"
        target.chmod(0o600)
        target.write_bytes(b'{"tampered": true}')
        findings = self.store.verify("rev-1")
        self.assertTrue(any("digest changed" in item for item in findings), findings)

    def test_verify_detects_an_added_file(self):
        self.store.publish(
            self.staged(), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root",
        )
        (self.store.revision_path("rev-1") / "extra.json").write_bytes(b"{}")
        self.assertTrue(any("undeclared" in item for item in self.store.verify("rev-1")))

    def test_manifest_records_parent_and_provenance(self):
        self.store.publish(
            self.staged(), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root", provenance={"operating_mode": "standard"},
        )
        manifest = self.store.manifest("rev-1")
        self.assertEqual(manifest["parent_revision_id"], "rev-root")
        self.assertEqual(manifest["provenance"]["operating_mode"], "standard")

    def test_a_tampered_manifest_digest_is_detected(self):
        self.store.publish(
            self.staged(), job_id="job-1", revision_id="rev-1",
            parent_revision_id="rev-root",
        )
        path = self.store.revision_path("rev-1") / "manifest.json"
        path.chmod(0o600)
        body = json.loads(path.read_text(encoding="utf-8"))
        body["parent_revision_id"] = "rev-somewhere-else"
        path.write_text(json.dumps(body), encoding="utf-8")
        with self.assertRaises(PublicationError):
            self.store.manifest("rev-1")

    def test_revision_ids_must_be_a_single_safe_segment(self):
        with self.assertRaises((PublicationError, PathPolicyError)):
            self.store.revision_path("../escape")
        with self.assertRaises((PublicationError, PathPolicyError)):
            self.store.revision_path("nested/rev")

    def test_head_cannot_be_initialised_twice(self):
        with self.assertRaises(PublicationError):
            self.store.initialise_head("rev-other")


# =====================================================================
# §15.8 / §21.4 extension governance
# =====================================================================


CORE = Extension("FoamCADModel", "0.1.0", ExtensionTrust.CORE, "foamcad")
APPROVED = Extension("MesherBridge", "1.2.0", ExtensionTrust.APPROVED, "foamcad")
DECLARED = Extension("SiteMacros", "3.0.0", ExtensionTrust.DECLARED, "site")
UNKNOWN = Extension("RandomPlugin", "0.0.1", ExtensionTrust.UNKNOWN, "internet")


class TestExtensionLock(unittest.TestCase):
    def setUp(self):
        self.lock = lock_from(
            BuildProfile.WORKER, OperatingMode.STANDARD, (CORE, APPROVED)
        )

    def test_a_matching_load_set_verifies(self):
        self.assertEqual(self.lock.verify((CORE, APPROVED)), ())
        self.assertEqual(self.lock.verify((APPROVED, CORE)), ())

    def test_a_missing_extension_is_a_finding(self):
        findings = self.lock.verify((CORE,))
        self.assertEqual(len(findings), 1)
        self.assertIn("was not loaded", findings[0])

    def test_an_extra_extension_is_a_finding(self):
        findings = self.lock.verify((CORE, APPROVED, DECLARED))
        self.assertTrue(any("unlocked extension" in item for item in findings))

    def test_version_drift_is_a_finding(self):
        drifted = Extension("MesherBridge", "1.3.0", ExtensionTrust.APPROVED, "foamcad")
        findings = self.lock.verify((CORE, drifted))
        self.assertTrue(any("version drift" in item for item in findings))

    def test_trust_drift_is_a_finding(self):
        downgraded = Extension("MesherBridge", "1.2.0", ExtensionTrust.DECLARED, "x")
        findings = self.lock.verify((CORE, downgraded))
        self.assertTrue(any("trust drift" in item for item in findings))

    def test_a_duplicate_load_is_a_finding(self):
        findings = self.lock.verify((CORE, APPROVED, APPROVED))
        self.assertTrue(any("loaded twice" in item for item in findings))

    def test_an_unknown_extension_cannot_be_locked(self):
        with self.assertRaises(GovernanceError):
            lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (UNKNOWN,))

    def test_duplicate_entries_are_refused(self):
        with self.assertRaises(GovernanceError):
            ExtensionLock(
                lock_id="l", profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
                entries=(
                    LockedExtension.from_extension(CORE),
                    LockedExtension.from_extension(CORE),
                ),
            )

    def test_the_lock_digest_is_order_independent_but_content_sensitive(self):
        other = lock_from(
            BuildProfile.WORKER, OperatingMode.STANDARD, (APPROVED, CORE)
        )
        self.assertEqual(
            ExtensionLock(
                lock_id=self.lock.lock_id, profile=self.lock.profile,
                mode=self.lock.mode, entries=other.entries,
                created_ns=self.lock.created_ns,
            ).lock_sha256,
            self.lock.lock_sha256,
        )
        changed = lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (CORE,))
        self.assertNotEqual(changed.lock_sha256, self.lock.lock_sha256)

    def test_a_lock_round_trips_through_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "lock.json"
            digest = self.lock.write(path)
            loaded = ExtensionLock.read(path)
            self.assertEqual(loaded.lock_sha256, digest)
            self.assertEqual(loaded.verify((CORE, APPROVED)), ())

    def test_a_tampered_lock_file_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "lock.json"
            self.lock.write(path)
            body = json.loads(path.read_text(encoding="utf-8"))
            body["entries"][0]["version"] = "9.9.9"
            path.write_text(json.dumps(body), encoding="utf-8")
            with self.assertRaises(GovernanceError):
                ExtensionLock.read(path)

    def test_a_locked_entry_needs_a_name_and_version(self):
        with self.assertRaises(GovernanceError):
            LockedExtension("", "1.0", ExtensionTrust.CORE)
        with self.assertRaises(GovernanceError):
            LockedExtension("x", "", ExtensionTrust.CORE)


class TestGovernanceEvaluation(unittest.TestCase):
    def test_the_worker_profile_refuses_an_unapproved_module(self):
        decision = evaluate_governance(
            profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
            observed=(DECLARED,),
        )
        self.assertFalse(decision.allowed)
        self.assertTrue(any("locked extension manifest" in item for item in decision.findings))

    def test_the_worker_profile_accepts_core_and_approved_modules(self):
        decision = evaluate_governance(
            profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
            observed=(CORE, APPROVED),
        )
        self.assertTrue(decision.allowed, decision.findings)
        self.assertFalse(decision.externally_modified)

    def test_a_certified_job_without_a_lock_is_refused(self):
        decision = evaluate_governance(
            profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
            observed=(CORE,), certified_unattended=True,
        )
        self.assertFalse(decision.allowed)
        self.assertTrue(any("locked extension manifest" in item for item in decision.findings))

    def test_a_certified_job_matching_its_lock_is_allowed(self):
        lock = lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (CORE, APPROVED))
        decision = evaluate_governance(
            profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
            observed=(CORE, APPROVED), lock=lock, certified_unattended=True,
        )
        self.assertTrue(decision.allowed, decision.findings)
        self.assertEqual(
            decision.provenance["locked_manifest_sha256"], lock.lock_sha256
        )
        self.assertTrue(decision.provenance["certified_unattended"])

    def test_a_lock_for_another_profile_is_refused(self):
        lock = lock_from(BuildProfile.FULL, OperatingMode.ADVANCED, (CORE,))
        decision = evaluate_governance(
            profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
            observed=(CORE,), lock=lock, certified_unattended=True,
        )
        self.assertFalse(decision.allowed)
        self.assertTrue(any("locked manifest is for" in item for item in decision.findings))

    def test_an_unknown_plugin_marks_the_revision_externally_modified(self):
        decision = evaluate_governance(
            profile=BuildProfile.FULL, mode=OperatingMode.ADVANCED, observed=(UNKNOWN,),
        )
        self.assertTrue(decision.externally_modified)
        self.assertTrue(decision.requires_full_certification)
        self.assertIn("RandomPlugin", decision.certification_reason)

    def test_advanced_mode_records_its_extensions_in_provenance(self):
        decision = evaluate_governance(
            profile=BuildProfile.FULL, mode=OperatingMode.ADVANCED,
            observed=(CORE, DECLARED),
        )
        names = [item["name"] for item in decision.provenance["extensions"]]
        self.assertEqual(sorted(names), ["FoamCADModel", "SiteMacros"])
        self.assertEqual(decision.provenance["operating_mode"], "advanced")

    def test_developer_mode_requires_full_certification(self):
        decision = evaluate_governance(
            profile=BuildProfile.FULL, mode=OperatingMode.DEVELOPER,
        )
        self.assertTrue(decision.requires_full_certification)
        self.assertTrue(decision.provenance["developer_modified"])

    def test_a_certified_job_cannot_publish_under_a_developer_policy(self):
        lock = lock_from(BuildProfile.FULL, OperatingMode.DEVELOPER, ())
        decision = evaluate_governance(
            profile=BuildProfile.FULL, mode=OperatingMode.DEVELOPER,
            lock=lock, certified_unattended=True,
        )
        self.assertFalse(decision.allowed)

    def test_the_decision_serialises_with_a_digest(self):
        decision = evaluate_governance(
            profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD, observed=(CORE,),
        )
        body = decision.to_dict()
        self.assertEqual(body["format"], "foamcad.worker-extension-governance")
        self.assertEqual(len(body["governance_sha256"]), 64)


class TestMutationLedger(unittest.TestCase):
    def setUp(self):
        self.ledger = MutationLedger()

    def test_a_governed_mutation_needs_no_revalidation(self):
        self.ledger.observe(
            "m1", mutation_class=MutationClass.GOVERNED, source="Facade"
        )
        self.assertEqual(self.ledger.publication_findings(), ())

    def test_an_extension_mutation_blocks_until_revalidated(self):
        self.ledger.observe(
            "m1", mutation_class=MutationClass.EXTERNAL, source="RandomPlugin"
        )
        self.assertEqual(len(self.ledger.publication_findings()), 1)
        self.ledger.invalidate("m1")
        self.assertEqual(len(self.ledger.publication_findings()), 1)
        self.ledger.revalidate("m1", evidence_sha256="a" * 64)
        self.assertEqual(self.ledger.publication_findings(), ())

    def test_a_native_mutation_is_also_governed_by_the_three_steps(self):
        self.ledger.observe(
            "m1", mutation_class=MutationClass.OBSERVED_NATIVE, source="PartWorkbench"
        )
        self.assertEqual(len(self.ledger.publication_findings()), 1)

    def test_revalidating_before_invalidating_is_refused(self):
        self.ledger.observe(
            "m1", mutation_class=MutationClass.EXTERNAL, source="plugin"
        )
        with self.assertRaises(GovernanceError):
            self.ledger.revalidate("m1", evidence_sha256="a" * 64)

    def test_revalidation_requires_evidence(self):
        self.ledger.observe(
            "m1", mutation_class=MutationClass.EXTERNAL, source="plugin"
        )
        self.ledger.invalidate("m1")
        with self.assertRaises(GovernanceError):
            self.ledger.revalidate("m1", evidence_sha256="short")

    def test_reinvalidation_clears_a_previous_revalidation(self):
        self.ledger.observe(
            "m1", mutation_class=MutationClass.EXTERNAL, source="plugin"
        )
        self.ledger.invalidate("m1")
        self.ledger.revalidate("m1", evidence_sha256="a" * 64)
        self.ledger.invalidate("m1", detail="the plugin touched it again")
        self.assertEqual(len(self.ledger.publication_findings()), 1)

    def test_unknown_mutations_are_errors_not_silent_no_ops(self):
        with self.assertRaises(GovernanceError):
            self.ledger.invalidate("never-seen")
        with self.assertRaises(GovernanceError):
            self.ledger.revalidate("never-seen", evidence_sha256="a" * 64)

    def test_observing_twice_is_refused(self):
        self.ledger.observe("m1", mutation_class=MutationClass.EXTERNAL, source="p")
        with self.assertRaises(GovernanceError):
            self.ledger.observe("m1", mutation_class=MutationClass.EXTERNAL, source="p")

    def test_the_ledger_serialises_its_records_and_findings(self):
        self.ledger.observe("m1", mutation_class=MutationClass.EXTERNAL, source="p")
        body = self.ledger.to_dict()
        self.assertEqual(body["records"][0]["mutation_class"], "external")
        self.assertEqual(len(body["findings"]), 1)


# =====================================================================
# §15.7 the job manager, end to end
# =====================================================================


class JobManagerCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.workspaces = self.root / "workspaces"
        self.scratch = self.root / "scratch"
        self.sources = self.root / "sources"
        for folder in (self.workspaces, self.scratch, self.sources):
            folder.mkdir()
        self.approved = ApprovedRoots((self.workspaces, self.scratch))
        self.supervisor = WorkerSupervisor(
            self.workspaces, allowed_executables=(Path(sys.executable),),
            base_environment=os.environ, poll_seconds=0.02, approved=self.approved,
        )
        self.publications = PublicationStore(self.root / "pub", approved=self.approved)
        self.publications.initialise_head("rev-root")
        self.store = JobStore(self.root / "store", lease_seconds=30.0)
        self.manager = JobManager(
            store=self.store, supervisor=self.supervisor,
            publications=self.publications, approved=self.approved,
            worker_id="unit-worker",
        )

    def tearDown(self):
        self.temp.cleanup()

    def spec(self, job_id="job-1", revision="rev-1", parent="rev-root",
             code="pass", outputs=("out/model.json",), **changes):
        values = dict(
            job_id=job_id, operation="CAD.BUILD", revision_id=revision,
            parent_revision_id=parent, command=(sys.executable, "-c", code),
            limits=ResourceLimits(30, 30, 512 * 1024**2, 1 << 20, 1),
            expected_outputs=outputs,
        )
        values.update(changes)
        return JobSpec(**values)


WRITE_OUTPUT = (
    "import pathlib, json\n"
    "p = pathlib.Path('out'); p.mkdir()\n"
    "(p / 'model.json').write_text(json.dumps({'volume': 1000.0}), encoding='utf-8')\n"
)


class TestJobManager(JobManagerCase):
    def test_a_successful_job_publishes_atomically(self):
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        outcome = self.manager.run_job("job-1")
        self.assertTrue(outcome.ok, outcome.detail)
        self.assertEqual(outcome.record.state, JobState.SUCCEEDED)
        self.assertEqual(self.publications.head(), "rev-1")
        self.assertEqual(self.publications.verify("rev-1"), ())

    def test_the_published_manifest_carries_worker_provenance(self):
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        self.manager.run_job("job-1")
        provenance = self.publications.manifest("rev-1")["provenance"]
        self.assertEqual(provenance["worker_id"], "unit-worker")
        self.assertEqual(provenance["build_profile"], "worker")
        self.assertIn("resource_usage", provenance)
        self.assertEqual(len(provenance["stdout_sha256"]), 64)

    def test_a_failing_worker_discards_and_leaves_the_head(self):
        self.manager.submit(self.spec(code="raise SystemExit(9)"))
        outcome = self.manager.run_job("job-1")
        self.assertFalse(outcome.published)
        self.assertEqual(outcome.record.state, JobState.FAILED)
        self.assertEqual(self.publications.head(), "rev-root")
        self.assertEqual(self.publications.revision_ids(), ())

    def test_a_timed_out_worker_discards(self):
        spec = self.spec(
            code="import time; time.sleep(60)",
            limits=ResourceLimits(1, 30, 512 * 1024**2, 1 << 20, 1),
        )
        self.manager.submit(spec)
        outcome = self.manager.run_job("job-1")
        self.assertEqual(outcome.record.state, JobState.TIMED_OUT)
        self.assertEqual(self.publications.head(), "rev-root")

    def test_cancellation_reaches_a_running_worker(self):
        self.manager.submit(self.spec(code="import time; time.sleep(60)"))
        holder = {}
        thread = threading.Thread(
            target=lambda: holder.update(outcome=self.manager.run_job("job-1"))
        )
        thread.start()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.store.read("job-1").state is JobState.RUNNING:
                break
            time.sleep(0.05)
        self.manager.cancel("job-1", actor="unit-test", reason="evidence")
        thread.join(timeout=30)
        self.assertFalse(thread.is_alive())
        self.assertEqual(holder["outcome"].record.state, JobState.CANCELLED)
        self.assertEqual(self.publications.head(), "rev-root")

    def test_a_failed_validator_discards_a_technically_successful_worker(self):
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        outcome = self.manager.run_job(
            "job-1", validator=lambda files: ["the mesh is degenerate"]
        )
        self.assertEqual(outcome.record.state, JobState.FAILED)
        self.assertIn("degenerate", outcome.detail)
        self.assertEqual(self.publications.head(), "rev-root")

    def test_outputs_outside_the_publication_subdirectory_are_refused(self):
        with self.assertRaises(JobManagerError):
            self.manager.submit(self.spec(outputs=("model.json",)))

    def test_the_private_workspace_is_removed_afterwards(self):
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        self.manager.run_job("job-1")
        self.assertFalse((self.workspaces / "job-1").exists())

    def test_the_durable_log_records_the_whole_attempt(self):
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        self.manager.run_job("job-1")
        names = [item["event"] for item in self.store.events("job-1")]
        for expected in ("submitted", "leased", "governance", "worker.admitted",
                         "worker.started", "worker.finished", "worker.captured"):
            self.assertIn(expected, names)
        self.assertTrue(self.store.verify_events("job-1"))

    def test_run_next_picks_the_oldest_queued_job(self):
        self.manager.submit(self.spec("job-b", revision="rev-b", code=WRITE_OUTPUT,
                                      created_ns=200))
        self.manager.submit(self.spec("job-a", revision="rev-a", code=WRITE_OUTPUT,
                                      created_ns=100))
        outcome = self.manager.run_next()
        self.assertEqual(outcome.record.job_id, "job-a")

    def test_drain_runs_every_queued_job(self):
        for index in range(3):
            self.manager.submit(self.spec(
                f"job-{index}", revision=f"rev-{index}", code=WRITE_OUTPUT,
                created_ns=index + 1,
            ))
        outcomes = self.manager.drain()
        self.assertEqual(len(outcomes), 3)
        self.assertEqual(len(self.publications.revision_ids()), 3)

    def test_run_next_returns_none_on_an_empty_queue(self):
        self.assertIsNone(self.manager.run_next())

    def test_a_stale_extension_lock_stops_the_job_before_any_process(self):
        lock = lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (CORE,))
        manager = JobManager(
            store=self.store, supervisor=self.supervisor,
            publications=self.publications, approved=self.approved,
            extension_lock=lock, certified_unattended=True,
        )
        manager.submit(self.spec(code=WRITE_OUTPUT, extension_lock_sha256="b" * 64))
        outcome = manager.run_job("job-1", observed_extensions=(CORE,))
        self.assertEqual(outcome.record.state, JobState.PROTOCOL_ERROR)
        self.assertIsNone(outcome.result)
        self.assertEqual(self.publications.revision_ids(), ())

    def test_an_unrevalidated_extension_mutation_stops_the_job(self):
        ledger = MutationLedger()
        ledger.observe("m1", mutation_class=MutationClass.EXTERNAL, source="plugin")
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        outcome = self.manager.run_job("job-1", ledger=ledger)
        self.assertEqual(outcome.record.state, JobState.PROTOCOL_ERROR)
        self.assertEqual(self.publications.revision_ids(), ())

    def test_a_declared_input_is_staged_and_verified(self):
        payload = b'{"kind": "box"}'
        (self.sources / "job.json").write_bytes(payload)
        code = (
            "import pathlib, shutil\n"
            "p = pathlib.Path('out'); p.mkdir()\n"
            "shutil.copyfile('job.json', p / 'model.json')\n"
        )
        self.manager.submit(self.spec(
            code=code,
            inputs=({"path": "job.json", "sha256": digest_bytes(payload),
                     "size": len(payload)},),
        ))
        outcome = self.manager.run_job("job-1", source_root=self.sources)
        self.assertTrue(outcome.ok, outcome.detail)
        published = self.publications.revision_path("rev-1") / "model.json"
        self.assertEqual(published.read_bytes(), payload)

    def test_a_changed_input_is_refused_before_the_process_starts(self):
        (self.sources / "job.json").write_bytes(b"changed after submission")
        self.manager.submit(self.spec(
            code=WRITE_OUTPUT,
            inputs=({"path": "job.json", "sha256": "0" * 64, "size": 24},),
        ))
        outcome = self.manager.run_job("job-1", source_root=self.sources)
        self.assertEqual(outcome.record.state, JobState.PROTOCOL_ERROR)
        self.assertEqual(self.publications.revision_ids(), ())

    def test_status_reports_the_store_and_the_head(self):
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        self.manager.run_job("job-1")
        status = self.manager.status()
        self.assertEqual(status["head"], "rev-1")
        self.assertEqual(status["store"]["states"], {"succeeded": 1})
        self.assertEqual(len(status["status_sha256"]), 64)

    def test_two_managers_cannot_run_one_revision_at_once(self):
        self.manager.submit(self.spec("job-a", revision="rev-shared", code=WRITE_OUTPUT))
        self.manager.submit(self.spec("job-b", revision="rev-shared", code=WRITE_OUTPUT))
        self.store.claim("job-a", OwnerIdentity(worker_id="other", pid=os.getpid()))
        with self.assertRaises(JobStoreError):
            self.manager.run_job("job-b")


# ---------------------------------------------------------------------------
# §15.7 scheduling: priority, queue order, and what blocks a queued job
# ---------------------------------------------------------------------------


class TestJobPriority(unittest.TestCase):
    def test_priority_defaults_to_zero_and_round_trips(self):
        spec = job_spec()
        self.assertEqual(spec.priority, 0)
        self.assertEqual(spec.to_dict()["priority"], 0)
        raised = job_spec(priority=7)
        self.assertEqual(JobSpec.from_dict(raised.to_dict()).priority, 7)

    def test_priority_changes_the_spec_digest(self):
        self.assertNotEqual(job_spec().spec_sha256, job_spec(priority=1).spec_sha256)

    def test_priority_must_be_an_integer_in_range(self):
        for bad in (101, -101, True, "high", 1.5):
            with self.subTest(priority=bad), self.assertRaises(JobStoreError):
                job_spec(priority=bad)

    def test_the_range_boundaries_are_accepted(self):
        self.assertEqual(job_spec(priority=100).priority, 100)
        self.assertEqual(job_spec(priority=-100).priority, -100)


class TestQueueScheduling(JobStoreCase):
    def submit(self, job_id, *, priority=0, revision=None, created_ns=None, **changes):
        spec = job_spec(
            job_id, revision=revision or f"rev-{job_id}", priority=priority,
            **({"created_ns": created_ns} if created_ns else {}), **changes,
        )
        return self.store.submit(spec)

    def test_the_highest_priority_queued_job_runs_first(self):
        self.submit("job-low", priority=-5, created_ns=1)
        self.submit("job-high", priority=5, created_ns=3)
        self.submit("job-mid", priority=0, created_ns=2)
        self.assertEqual(
            [item.job_id for item in runnable_queue(self.store)],
            ["job-high", "job-mid", "job-low"],
        )
        self.assertEqual(next_queued(self.store).job_id, "job-high")

    def test_equal_priority_keeps_submission_order(self):
        self.submit("job-b", priority=3, created_ns=200)
        self.submit("job-a", priority=3, created_ns=100)
        # Not alphabetical: 'job-a' wins because it was submitted first, and a
        # priority queue that starved the earlier of two equal jobs would be a
        # scheduler with an unbounded worst case.
        self.assertEqual(next_queued(self.store).job_id, "job-a")

    def test_identical_priority_and_time_break_deterministically_on_id(self):
        self.submit("job-z", priority=1, created_ns=500)
        self.submit("job-a", priority=1, created_ns=500)
        self.assertEqual(next_queued(self.store).job_id, "job-a")

    def test_a_revision_another_job_is_writing_blocks_its_queue_entry(self):
        self.submit("job-first", revision="rev-shared", priority=9)
        self.submit("job-second", revision="rev-shared", priority=9)
        self.store.claim("job-first", self.owner())
        queued = [item.job_id for item in runnable_queue(self.store)]
        self.assertNotIn("job-second", queued)

    def test_the_caller_may_declare_a_revision_busy(self):
        self.submit("job-a", revision="rev-open")
        self.assertIsNone(next_queued(self.store, exclude_revisions=("rev-open",)))

    def test_a_job_out_of_attempts_is_not_offered_to_the_scheduler(self):
        self.submit("job-a", maximum_attempts=1)
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.INTERRUPTED)
        self.store.transition("job-a", JobState.QUEUED)
        # Queued again, but with no attempts left. Offering it would make
        # ``drain`` raise on a job it chose itself.
        self.assertEqual(self.store.read("job-a").state, JobState.QUEUED)
        self.assertIsNone(next_queued(self.store))

    def test_an_empty_store_has_an_empty_queue(self):
        self.assertEqual(runnable_queue(self.store), ())
        self.assertIsNone(next_queued(self.store))


# ---------------------------------------------------------------------------
# §15.7 progress
# ---------------------------------------------------------------------------


class TestDurableProgress(JobStoreCase):
    def running(self, job_id="job-a"):
        self.store.submit(job_spec(job_id))
        self.store.claim(job_id, self.owner())
        return self.store.transition(job_id, JobState.RUNNING, release_lease=False)

    def test_a_queued_job_has_no_progress(self):
        self.store.submit(job_spec())
        record = self.store.read("job-a")
        self.assertIsNone(record.progress)
        self.assertEqual(record.progress_fraction, 0.0)

    def test_progress_is_recorded_and_readable(self):
        self.running()
        record = self.store.report_progress("job-a", fraction=0.25, message="meshing")
        self.assertEqual(record.progress_fraction, 0.25)
        self.assertEqual(record.progress["message"], "meshing")
        self.assertEqual(self.store.read("job-a").progress_fraction, 0.25)

    def test_progress_survives_a_reopened_store(self):
        self.running()
        self.store.report_progress("job-a", fraction=0.5)
        reopened = JobStore(self.root / "store")
        self.assertEqual(reopened.read("job-a").progress_fraction, 0.5)

    def test_progress_never_moves_backwards(self):
        self.running()
        self.store.report_progress("job-a", fraction=0.8, message="late")
        record = self.store.report_progress("job-a", fraction=0.1, message="stale relay")
        self.assertEqual(record.progress_fraction, 0.8)

    def test_progress_outside_zero_to_one_is_refused(self):
        self.running()
        for bad in (-0.1, 1.1, float("nan")):
            with self.subTest(fraction=bad), self.assertRaises(JobStoreError):
                self.store.report_progress("job-a", fraction=bad)

    def test_progress_must_be_a_number(self):
        self.running()
        with self.assertRaises(JobStoreError):
            self.store.report_progress("job-a", fraction="half")

    def test_only_an_active_job_has_progress(self):
        self.store.submit(job_spec())
        with self.assertRaises(JobStoreError):
            self.store.report_progress("job-a", fraction=0.5)

    def test_a_heartbeat_preserves_progress(self):
        self.running()
        self.store.report_progress("job-a", fraction=0.4)
        self.assertEqual(self.store.heartbeat("job-a").progress_fraction, 0.4)

    def test_success_reports_complete(self):
        self.running()
        self.store.report_progress("job-a", fraction=0.4)
        record = self.store.transition("job-a", JobState.SUCCEEDED)
        self.assertEqual(record.progress_fraction, 1.0)

    def test_a_requeued_attempt_starts_from_no_progress(self):
        self.running()
        self.store.report_progress("job-a", fraction=0.9, message="nearly")
        self.store.transition("job-a", JobState.INTERRUPTED)
        record = self.store.transition("job-a", JobState.QUEUED)
        self.assertIsNone(record.progress)

    def test_a_failed_job_keeps_the_progress_it_reached(self):
        self.running()
        self.store.report_progress("job-a", fraction=0.6, message="before the fault")
        record = self.store.transition("job-a", JobState.FAILED, detail="boom")
        self.assertEqual(record.progress_fraction, 0.6)

    def test_progress_appears_in_the_serialised_record(self):
        self.running()
        self.store.report_progress("job-a", fraction=0.3, message="staging")
        body = self.store.read("job-a").to_dict()
        self.assertEqual(body["progress"]["fraction"], 0.3)
        self.assertEqual(body["priority"], 0)

    def test_a_long_progress_message_is_bounded(self):
        self.running()
        record = self.store.report_progress("job-a", fraction=0.1, message="x" * 5000)
        self.assertLessEqual(len(record.progress["message"]), 1024)

    def test_progress_does_not_flood_the_hash_chain(self):
        self.running()
        before = len(self.store.events("job-a"))
        for step in range(1, 20):
            self.store.report_progress("job-a", fraction=step / 20)
        self.assertEqual(len(self.store.events("job-a")), before)
        self.assertTrue(self.store.verify_events("job-a"))


class TestSupervisorProgressChannel(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, body):
        path = self.root / PROGRESS_FILE
        if isinstance(body, str):
            path.write_text(body, encoding="utf-8")
        else:
            path.write_text(json.dumps(body), encoding="utf-8")
        return path

    def test_a_missing_file_is_not_an_error(self):
        self.assertIsNone(read_progress(self.root))

    def test_a_valid_report_is_read(self):
        self.write({"fraction": 0.5, "message": "half"})
        self.assertEqual(read_progress(self.root), (0.5, "half"))

    def test_a_report_without_a_message_is_still_valid(self):
        self.write({"fraction": 1.0})
        self.assertEqual(read_progress(self.root), (1.0, ""))

    def test_malformed_json_is_ignored_rather_than_fatal(self):
        self.write("{not json")
        self.assertIsNone(read_progress(self.root))

    def test_a_non_object_payload_is_ignored(self):
        self.write([0.5])
        self.assertIsNone(read_progress(self.root))

    def test_an_out_of_range_fraction_is_ignored(self):
        for bad in (-0.5, 1.5, "NaN"):
            with self.subTest(fraction=bad):
                self.write({"fraction": bad})
                self.assertIsNone(read_progress(self.root))

    def test_a_non_numeric_fraction_is_ignored(self):
        self.write({"fraction": "half"})
        self.assertIsNone(read_progress(self.root))

    def test_an_oversized_report_is_ignored(self):
        self.write({"fraction": 0.5, "message": "x" * 100_000})
        self.assertIsNone(read_progress(self.root))

    def test_a_worker_authored_message_is_bounded(self):
        self.write({"fraction": 0.5, "message": "y" * 4000})
        fraction, message = read_progress(self.root)
        self.assertEqual(fraction, 0.5)
        self.assertEqual(len(message), MAXIMUM_PROGRESS_MESSAGE)

    def test_a_linked_progress_file_is_refused(self):
        target = self.root / "elsewhere.json"
        target.write_text(json.dumps({"fraction": 0.9}), encoding="utf-8")
        if not _make_file_link(self.root / PROGRESS_FILE, target):
            self.skipTest("this host cannot create file links")
        self.assertIsNone(read_progress(self.root))


REPORT_PROGRESS = (
    "import json, pathlib, time\n"
    "for step in (0.25, 0.5, 1.0):\n"
    "    pathlib.Path('progress.json').write_text(\n"
    "        json.dumps({'fraction': step, 'message': f'step {step}'}), encoding='utf-8')\n"
    "    time.sleep(0.15)\n"
    "p = pathlib.Path('out'); p.mkdir(exist_ok=True)\n"
    "(p / 'model.json').write_text(json.dumps({'volume': 1.0}), encoding='utf-8')\n"
)


class TestProgressReachesTheStore(JobManagerCase):
    def test_a_worker_progress_report_becomes_a_durable_record(self):
        self.manager.submit(self.spec(code=REPORT_PROGRESS))
        outcome = self.manager.run_job("job-1")
        self.assertTrue(outcome.ok, outcome.detail)
        events = [item["event"] for item in self.store.events("job-1")]
        self.assertIn("worker.progress", events)
        self.assertEqual(self.store.read("job-1").progress_fraction, 1.0)

    def test_the_progress_file_is_not_an_undeclared_output(self):
        # A worker that reports progress must not thereby fail its own job.
        self.manager.submit(self.spec(code=REPORT_PROGRESS))
        outcome = self.manager.run_job("job-1")
        self.assertEqual(outcome.record.state, JobState.SUCCEEDED)
        self.assertNotIn("progress.json", [item["path"] for item in outcome.receipt.files])

    def test_a_malformed_progress_report_does_not_fail_the_job(self):
        code = (
            "import pathlib, json\n"
            "pathlib.Path('progress.json').write_text('garbage', encoding='utf-8')\n"
            + WRITE_OUTPUT
        )
        self.manager.submit(self.spec(code=code))
        self.assertTrue(self.manager.run_job("job-1").ok)


# ---------------------------------------------------------------------------
# Store-wide integrity sweep (ported from the retired SQLite ledger)
# ---------------------------------------------------------------------------


class TestStoreIntegrity(JobStoreCase):
    def terminal_job(self, job_id="job-a"):
        self.store.submit(job_spec(job_id, revision=f"rev-{job_id}"))
        self.store.claim(job_id, self.owner())
        self.store.transition(job_id, JobState.RUNNING, release_lease=False)
        return self.store.transition(job_id, JobState.SUCCEEDED)

    def test_a_healthy_store_reports_no_findings(self):
        self.terminal_job("job-a")
        self.terminal_job("job-b")
        ok, findings = self.store.integrity_check()
        self.assertTrue(ok, findings)
        self.assertEqual(findings, ())

    def test_an_empty_store_is_sound(self):
        ok, findings = self.store.integrity_check()
        self.assertTrue(ok)
        self.assertEqual(findings, ())

    def test_a_tampered_state_file_is_reported(self):
        self.terminal_job()
        path = self.store.jobs_root / "job-a" / "state.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        body["state"] = JobState.FAILED.value
        path.write_text(json.dumps(body), encoding="utf-8")
        ok, findings = self.store.integrity_check()
        self.assertFalse(ok)
        self.assertTrue(any("state is unreadable or unsealed" in item["finding"]
                            for item in findings))

    def test_a_tampered_spec_is_reported(self):
        self.terminal_job()
        path = self.store.jobs_root / "job-a" / "spec.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        body["spec"]["operation"] = "CAD.SOMETHING.ELSE"
        path.write_text(json.dumps(body), encoding="utf-8")
        ok, findings = self.store.integrity_check()
        self.assertFalse(ok)
        self.assertTrue(any("spec is unreadable or unsealed" in item["finding"]
                            for item in findings))

    def test_a_truncated_event_chain_is_reported(self):
        # A prefix of a valid hash chain is itself a valid hash chain, so
        # deleting the tail used to be undetectable. The sealed length is what
        # makes it visible.
        self.terminal_job()
        path = self.store.jobs_root / "job-a" / "events.ndjson"
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertGreater(len(lines), 1)
        path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
        self.assertFalse(self.store.verify_events("job-a"))
        ok, findings = self.store.integrity_check()
        self.assertFalse(ok)
        self.assertTrue(any("event chain does not verify" in item["finding"]
                            for item in findings))

    def test_an_emptied_event_log_is_reported(self):
        self.terminal_job()
        (self.store.jobs_root / "job-a" / "events.ndjson").write_text("", encoding="utf-8")
        self.assertFalse(self.store.verify_events("job-a"))
        self.assertFalse(self.store.integrity_check()[0])

    def test_an_edited_event_payload_is_reported(self):
        self.terminal_job()
        path = self.store.jobs_root / "job-a" / "events.ndjson"
        lines = path.read_text(encoding="utf-8").splitlines()
        first = json.loads(lines[0])
        first["payload"]["operation"] = "CAD.SOMETHING.ELSE"
        lines[0] = json.dumps(first, sort_keys=True, separators=(",", ":"))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertFalse(self.store.verify_events("job-a"))

    def test_removing_the_length_seal_is_itself_a_finding(self):
        self.terminal_job()
        (self.store.jobs_root / "job-a" / "events-head.json").unlink()
        ok, findings = self.store.integrity_check()
        self.assertFalse(ok)
        self.assertTrue(any("no length seal" in item["finding"] for item in findings))

    def test_a_forged_length_seal_is_rejected(self):
        self.terminal_job()
        path = self.store.jobs_root / "job-a" / "events-head.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        body["count"] = 1
        path.write_text(json.dumps(body), encoding="utf-8")
        with self.assertRaises(JobStoreError):
            self.store.event_head("job-a")
        self.assertFalse(self.store.verify_events("job-a"))

    def test_a_lease_left_on_a_finished_job_is_reported(self):
        self.terminal_job()
        (self.store.jobs_root / "job-a" / "owner.json").write_text("{}", encoding="utf-8")
        ok, findings = self.store.integrity_check()
        self.assertFalse(ok)
        self.assertTrue(any("lease file remains" in item["finding"] for item in findings))

    def test_a_job_directory_with_no_spec_is_reported(self):
        (self.store.jobs_root / "orphan").mkdir(parents=True)
        ok, findings = self.store.integrity_check()
        self.assertFalse(ok)
        self.assertEqual(findings[0]["job_id"], "orphan")

    def test_the_sweep_does_not_stop_at_the_first_bad_record(self):
        self.terminal_job("job-a")
        self.terminal_job("job-b")
        for job_id in ("job-a", "job-b"):
            (self.store.jobs_root / job_id / "owner.json").write_text("{}", encoding="utf-8")
        ok, findings = self.store.integrity_check()
        self.assertFalse(ok)
        self.assertEqual({item["job_id"] for item in findings}, {"job-a", "job-b"})


class TestStoreListing(JobStoreCase):
    def setUp(self):
        super().setUp()
        for index in range(4):
            self.store.submit(job_spec(f"job-{index}", revision=f"rev-{index}"))
        self.store.claim("job-0", self.owner())

    def test_listing_filters_on_several_states_at_once(self):
        records = self.store.list_jobs(states=(JobState.QUEUED, JobState.LEASED))
        self.assertEqual(len(records), 4)
        records = self.store.list_jobs(states=(JobState.LEASED,))
        self.assertEqual([item.job_id for item in records], ["job-0"])

    def test_listing_bounds_its_result(self):
        self.assertEqual(len(self.store.list_jobs(limit=2)), 2)
        self.assertEqual(self.store.list_jobs(limit=0), ())

    def test_a_negative_limit_is_refused(self):
        with self.assertRaises(JobStoreError):
            self.store.list_jobs(limit=-1)

    def test_the_single_state_filter_still_works(self):
        self.assertEqual(len(self.store.list_jobs(state=JobState.QUEUED)), 3)


class TestStoreThreadSafety(JobStoreCase):
    def test_concurrent_event_appends_keep_the_chain_verifiable(self):
        # Without an in-process lock two threads read the same chain tail and
        # write two entries claiming the same predecessor, which is exactly the
        # corruption ``verify_events`` exists to detect.
        self.store.submit(job_spec())
        errors: list[BaseException] = []

        def append(index: int) -> None:
            try:
                for step in range(6):
                    self.store.append_event("job-a", "worker.tick",
                                            {"thread": index, "step": step})
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=append, args=(index,)) for index in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(errors, [])
        self.assertTrue(self.store.verify_events("job-a"))
        ticks = [item for item in self.store.events("job-a")
                 if item["event"] == "worker.tick"]
        self.assertEqual(len(ticks), 24)

    def test_concurrent_progress_reports_do_not_lose_the_highest(self):
        self.store.submit(job_spec())
        self.store.claim("job-a", self.owner())
        self.store.transition("job-a", JobState.RUNNING, release_lease=False)

        def report(values) -> None:
            for value in values:
                self.store.report_progress("job-a", fraction=value)

        threads = [
            threading.Thread(target=report, args=([0.1, 0.3, 0.5],)),
            threading.Thread(target=report, args=([0.2, 0.4, 0.9],)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(self.store.read("job-a").progress_fraction, 0.9)


# ---------------------------------------------------------------------------
# POSIX rlimit containment, exercised on every platform
# ---------------------------------------------------------------------------


class _StubResource:
    """The subset of :mod:`resource` a POSIX guard actually touches.

    Standing in for the real module is what makes the POSIX containment plan
    testable on Windows, where ``import resource`` fails outright and the whole
    branch would otherwise be asserted about only by reading it.
    """

    RLIM_INFINITY = -1
    RLIMIT_CPU = 0
    RLIMIT_FSIZE = 1
    RLIMIT_DATA = 2
    RLIMIT_CORE = 4
    RLIMIT_AS = 5
    RLIMIT_NPROC = 6

    def __init__(self, hard=None, refuse=()):
        self._hard = dict(hard or {})
        self._refuse = set(refuse)
        self.applied: dict[int, tuple[int, int]] = {}

    def getrlimit(self, which):
        return (self.RLIM_INFINITY, self._hard.get(which, self.RLIM_INFINITY))

    def setrlimit(self, which, values):
        if which in self._refuse:
            raise ValueError(f"refused {which}")
        self.applied[which] = values


class _StubResourceWithoutNproc(_StubResource):
    """A platform whose ``resource`` module has no ``RLIMIT_NPROC`` at all."""

    RLIMIT_NPROC = None


class TestPosixRlimitPlan(unittest.TestCase):
    LIMITS = ResourceLimits(
        wall_seconds=60, cpu_seconds=30, memory_bytes=512 * 1024**2,
        output_bytes=1024 * 1024, process_count=4,
    )

    def plan(self, module=None):
        return dict(rlimit_plan(self.LIMITS, module or _StubResource()))

    def test_the_plan_covers_cpu_address_space_data_files_cores_and_processes(self):
        plan = self.plan()
        stub = _StubResource
        self.assertEqual(
            set(plan),
            {stub.RLIMIT_CPU, stub.RLIMIT_AS, stub.RLIMIT_DATA,
             stub.RLIMIT_FSIZE, stub.RLIMIT_CORE, stub.RLIMIT_NPROC},
        )

    def test_cpu_seconds_carry_one_second_of_headroom(self):
        self.assertEqual(self.plan()[_StubResource.RLIMIT_CPU], 31)

    def test_address_space_and_data_match_the_memory_ceiling(self):
        plan = self.plan()
        self.assertEqual(plan[_StubResource.RLIMIT_AS], 512 * 1024**2)
        self.assertEqual(plan[_StubResource.RLIMIT_DATA], 512 * 1024**2)

    def test_core_dumps_are_forbidden(self):
        # §21.2: a core file is a verbatim copy of the customer geometry the
        # worker had in memory, written somewhere nobody audited.
        self.assertEqual(self.plan()[_StubResource.RLIMIT_CORE], 0)

    def test_the_process_ceiling_is_the_requested_process_count(self):
        self.assertEqual(self.plan()[_StubResource.RLIMIT_NPROC], 4)

    def test_the_file_size_backstop_is_never_below_64_mib(self):
        self.assertGreaterEqual(self.plan()[_StubResource.RLIMIT_FSIZE], 1 << 26)

    def test_a_platform_without_nproc_simply_omits_it(self):
        plan = dict(rlimit_plan(self.LIMITS, _StubResourceWithoutNproc()))
        self.assertNotIn(_StubResource.RLIMIT_NPROC, plan)
        self.assertIn(_StubResource.RLIMIT_AS, plan)

    def test_a_plan_needs_real_resource_limits(self):
        with self.assertRaises(LimitError):
            rlimit_plan({"cpu_seconds": 1}, _StubResource())


class TestRlimitClamping(unittest.TestCase):
    def test_an_infinite_hard_limit_takes_the_requested_value(self):
        self.assertEqual(clamp_rlimit(1000, -1, -1), 1000)

    def test_a_lower_hard_limit_wins(self):
        self.assertEqual(clamp_rlimit(1000, 400, -1), 400)

    def test_a_higher_hard_limit_leaves_the_request_alone(self):
        self.assertEqual(clamp_rlimit(1000, 4000, -1), 1000)


class TestPosixGuardApplication(unittest.TestCase):
    LIMITS = TestPosixRlimitPlan.LIMITS

    def guard(self, module):
        return PosixRlimitGuard(self.LIMITS, resource_module=module)

    def test_the_guard_hands_the_supervisor_a_preexec_callback(self):
        stub = _StubResource()
        kwargs = self.guard(stub).popen_kwargs()
        self.assertIn("preexec_fn", kwargs)
        self.assertTrue(callable(kwargs["preexec_fn"]))

    def test_applying_the_plan_sets_every_limit_to_a_hard_pair(self):
        stub = _StubResource()
        self.guard(stub)._apply_in_child()
        self.assertEqual(len(stub.applied), 6)
        for soft, hard in stub.applied.values():
            self.assertEqual(soft, hard)

    def test_an_inherited_ceiling_is_never_raised(self):
        stub = _StubResource(hard={_StubResource.RLIMIT_AS: 1024})
        self.guard(stub)._apply_in_child()
        self.assertEqual(stub.applied[_StubResource.RLIMIT_AS], (1024, 1024))

    def test_one_refused_limit_does_not_cost_the_others(self):
        stub = _StubResource(refuse={_StubResource.RLIMIT_CPU})
        self.guard(stub)._apply_in_child()
        self.assertNotIn(_StubResource.RLIMIT_CPU, stub.applied)
        self.assertIn(_StubResource.RLIMIT_AS, stub.applied)
        self.assertIn(_StubResource.RLIMIT_NPROC, stub.applied)

    def test_the_guard_declares_what_it_contains(self):
        body = self.guard(_StubResource()).to_dict()
        self.assertEqual(body["mechanism"], "posix-rlimit")
        self.assertTrue(body["supported"])
        self.assertEqual(body["address_space_bytes"], 512 * 1024**2)
        self.assertEqual(body["process_count"], 4)


class TestGuardSelection(unittest.TestCase):
    def test_a_guard_requires_real_limits(self):
        with self.assertRaises(LimitError):
            create_guard({"wall_seconds": 1})

    def test_the_platform_guard_is_the_strongest_available(self):
        guard = create_guard(TestPosixRlimitPlan.LIMITS)
        try:
            if os.name == "nt":
                self.assertIn(guard.mechanism, {"windows-job-object", "none"})
            else:  # pragma: no cover - POSIX host
                self.assertIn(guard.mechanism, {"posix-rlimit", "none"})
        finally:
            guard.close()

    def test_a_null_guard_records_why_it_is_null(self):
        guard = NullGuard("no containment in this sandbox")
        self.assertFalse(guard.supported)
        self.assertIn("no containment", guard.to_dict()["reason"])


# ---------------------------------------------------------------------------
# §21.1 worker environment and staged-input hardening
# ---------------------------------------------------------------------------


DUMP_ENVIRONMENT = (
    "import os, json, pathlib\n"
    "p = pathlib.Path('out'); p.mkdir(exist_ok=True)\n"
    "(p / 'env.json').write_text(json.dumps(dict(os.environ)), encoding='utf-8')\n"
)


class TestWorkerEnvironmentHardening(SupervisorCase):
    def environment(self):
        # BUG-3243: these tests read the worker's environment, not its timing; a machine loaded by other work took
        # longer than the default 5 s wall limit to start the interpreter (WorkerState.TIMED_OUT)
        result = self.execute(
            request(command=(sys.executable, "-c", DUMP_ENVIRONMENT),
                    outputs=("out/env.json",),
                    limits=ResourceLimits(wall_seconds=60, cpu_seconds=30, memory_bytes=512 * 1024**2,
                                          output_bytes=1024 * 1024, process_count=2))
        )
        self.assertIs(result.state, WorkerState.SUCCEEDED, result.detail)
        path = self.workspaces / "job-1" / "out" / "env.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_the_worker_cannot_import_from_the_user_site_directory(self):
        # A per-user directory outside every approved root that CPython would
        # otherwise put ahead of the shipped distribution on sys.path.
        self.assertEqual(self.environment()["PYTHONNOUSERSITE"], "1")

    def test_the_worker_does_not_write_bytecode_beside_the_distribution(self):
        self.assertEqual(self.environment()["PYTHONDONTWRITEBYTECODE"], "1")

    def test_a_request_cannot_carry_an_interpreter_variable(self):
        for key in ("PYTHONPATH", "PYTHONNOUSERSITE", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES"):
            with self.subTest(key=key), self.assertRaises(ProtocolError):
                request(environment={key: "anything"})

    def test_the_supervisor_refuses_an_interpreter_variable_that_reached_it(self):
        # Defence in depth: construct a request that bypassed the protocol's
        # own check and prove the supervisor still fails closed.
        item = request()
        object.__setattr__(item, "environment", {"PYTHONPATH": "C:/evil"})
        result = self.execute(item)
        self.assertIs(result.state, WorkerState.PROTOCOL_ERROR)
        self.assertIn("load code into the worker", result.detail)

    def test_ambient_variables_outside_the_allowlist_do_not_reach_the_worker(self):
        self.supervisor.base_environment = dict(os.environ) | {
            "FOAMCAD_SECRET_TOKEN": "s3cret", "USERPROFILE": "C:/Users/someone",
        }
        environment = self.environment()
        self.assertNotIn("FOAMCAD_SECRET_TOKEN", environment)
        self.assertNotIn("USERPROFILE", environment)

    def test_the_dwg_converter_search_folders_reach_the_worker(self):
        # BUG-2996: DRAWING.EXPORT.DWG runs in a worker; without these it found no converter that the GUI found.
        self.supervisor.base_environment = dict(os.environ) | {
            "ProgramFiles": "C:/Program Files", "ProgramFiles(x86)": "C:/Program Files (x86)",
            "FOAMCAD_DWG_CONVERTER": "C:/Tools/dwg2dxf.exe",
        }
        environment = {key.upper(): value for key, value in self.environment().items()}
        self.assertEqual(environment.get("PROGRAMFILES"), "C:/Program Files")
        self.assertEqual(environment.get("PROGRAMFILES(X86)"), "C:/Program Files (x86)")
        self.assertEqual(environment.get("FOAMCAD_DWG_CONVERTER"), "C:/Tools/dwg2dxf.exe")


TOUCH_INPUT = (
    "import pathlib, json, sys\n"
    "outcome = {}\n"
    "try:\n"
    "    pathlib.Path('inputs/model.txt').write_text('rewritten', encoding='utf-8')\n"
    "    outcome['wrote'] = True\n"
    "except OSError as exc:\n"
    "    outcome['wrote'] = False\n"
    "    outcome['error'] = type(exc).__name__\n"
    "p = pathlib.Path('out'); p.mkdir(exist_ok=True)\n"
    "(p / 'outcome.json').write_text(json.dumps(outcome), encoding='utf-8')\n"
)


class TestStagedInputIsImmutable(SupervisorCase):
    def stage(self, payload=b"original bytes"):
        source = self.sources / "inputs" / "model.txt"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(payload)
        return InputArtifact("inputs/model.txt", digest_bytes(payload), len(payload))

    def test_a_worker_cannot_rewrite_the_bytes_its_digest_describes(self):
        item = self.stage()
        result = self.execute(
            request(command=(sys.executable, "-c", TOUCH_INPUT),
                    inputs=(item,), outputs=("out/outcome.json",))
        )
        self.assertIs(result.state, WorkerState.SUCCEEDED, result.detail)
        outcome = json.loads(
            (self.workspaces / "job-1" / "out" / "outcome.json").read_text("utf-8")
        )
        self.assertFalse(outcome["wrote"], "the staged input was writable")
        staged = self.workspaces / "job-1" / "inputs" / "model.txt"
        self.assertEqual(staged.read_bytes(), b"original bytes")

    def test_the_staged_copy_still_matches_the_declared_digest(self):
        item = self.stage()
        self.execute(request(inputs=(item,)))
        staged = self.workspaces / "job-1" / "inputs" / "model.txt"
        self.assertEqual(digest_bytes(staged.read_bytes()), item.sha256)


class TestWorkspaceCleanupRemovesReadOnlyInputs(JobManagerCase):
    def test_a_read_only_staged_input_does_not_survive_its_job(self):
        payload = b"geometry"
        (self.sources / "inputs").mkdir(parents=True, exist_ok=True)
        (self.sources / "inputs" / "model.txt").write_bytes(payload)
        spec = self.spec(
            code=WRITE_OUTPUT,
            inputs=({"path": "inputs/model.txt", "sha256": digest_bytes(payload),
                     "size": len(payload)},),
        )
        self.manager.submit(spec)
        outcome = self.manager.run_job("job-1", source_root=self.sources)
        self.assertTrue(outcome.ok, outcome.detail)
        # Windows refuses DeleteFile on a read-only file, so a cleanup that
        # swallowed the error would leave every job's input on disk for ever.
        self.assertFalse(self.manager.workspace_for("job-1").exists())

    def test_cleanup_refuses_to_remove_the_workspace_root(self):
        manager = JobManager(
            store=self.store, supervisor=self.supervisor,
            publications=self.publications, approved=self.approved,
        )
        manager.workspace_for = lambda job_id: self.workspaces
        with self.assertRaises(JobManagerError):
            manager._cleanup_workspace("job-1")

    def test_cleanup_refuses_a_workspace_outside_the_approved_roots(self):
        outside = self.root / "outside"
        outside.mkdir()
        manager = JobManager(
            store=self.store, supervisor=self.supervisor,
            publications=self.publications, approved=self.approved,
        )
        manager.workspace_for = lambda job_id: outside
        with self.assertRaises(JobManagerError):
            manager._cleanup_workspace("job-1")


# ---------------------------------------------------------------------------
# §15.8 operating-mode matrix, at the process boundary
# ---------------------------------------------------------------------------


MATRIX_CORE = Extension("FoamCADModel", "1.0", ExtensionTrust.CORE, "builtin")
MATRIX_APPROVED = Extension("PartDesign", "1.0", ExtensionTrust.APPROVED, "audited")
MATRIX_DECLARED = Extension("SiteMacros", "0.3", ExtensionTrust.DECLARED, "site")
MATRIX_UNKNOWN = Extension("RandomPlugin", "0.1", ExtensionTrust.UNKNOWN, "internet")


class TestOperatingModeMatrix(unittest.TestCase):
    """Every §19.5 build profile against every §15.8 operating mode.

    The matrix is asserted whole rather than cell by cell because the property
    that matters is a *shape*: containment must never get looser as the profile
    widens by less than the mode does, and the Worker profile -- the one that
    runs unattended with nobody watching -- must be the strictest cell in every
    row it appears in.
    """

    PROFILES = (BuildProfile.STANDARD, BuildProfile.FULL, BuildProfile.WORKER)
    MODES = (OperatingMode.STANDARD, OperatingMode.ADVANCED, OperatingMode.DEVELOPER)

    #: §19.5 gives the Worker profile no Python console and §15.8 gives
    #: Developer mode one, so three of the nine cells describe a build that
    #: cannot exist. They are listed rather than computed: if the policy ever
    #: changes which combinations are legal, this list is what fails first.
    INCOHERENT = frozenset({
        (BuildProfile.WORKER, OperatingMode.ADVANCED),
        (BuildProfile.WORKER, OperatingMode.DEVELOPER),
        (BuildProfile.STANDARD, OperatingMode.DEVELOPER),
    })

    @property
    def COHERENT(self):
        return tuple(
            (profile, mode)
            for profile in self.PROFILES for mode in self.MODES
            if (profile, mode) not in self.INCOHERENT
        )

    def decide(self, profile, mode, observed=(), **changes):
        return evaluate_governance(profile=profile, mode=mode, observed=observed, **changes)

    def test_the_matrix_has_six_coherent_cells_and_three_impossible_ones(self):
        self.assertEqual(len(self.COHERENT), 6)
        self.assertEqual(len(self.INCOHERENT), 3)

    def test_every_coherent_cell_produces_a_sealed_decision(self):
        for profile, mode in self.COHERENT:
            with self.subTest(profile=profile, mode=mode):
                body = self.decide(profile, mode, (MATRIX_CORE,)).to_dict()
                self.assertEqual(body["provenance"]["build_profile"], profile.value)
                self.assertEqual(body["provenance"]["operating_mode"], mode.value)
                self.assertEqual(len(body["governance_sha256"]), 64)

    def test_an_impossible_cell_is_refused_rather_than_raising(self):
        # A manager misconfigured into one of these cells must fail the job on
        # the ordinary governance path -- with the lease released and the
        # staging tree discarded -- not by throwing out of run_job and leaving
        # a live lease behind.
        for profile, mode in sorted(self.INCOHERENT, key=lambda item: str(item)):
            with self.subTest(profile=profile, mode=mode):
                decision = self.decide(profile, mode, (MATRIX_CORE,))
                self.assertFalse(decision.allowed)
                self.assertTrue(any("incoherent build profile" in item
                                    for item in decision.findings))
                self.assertTrue(decision.requires_full_certification)
                self.assertEqual(len(decision.to_dict()["governance_sha256"]), 64)

    def test_an_unknown_plugin_is_never_quietly_accepted(self):
        for profile, mode in self.COHERENT:
            with self.subTest(profile=profile, mode=mode):
                decision = self.decide(profile, mode, (MATRIX_UNKNOWN,))
                # Either the policy refuses to load it, or it loads and the
                # revision is marked externally modified. Loading it and
                # publishing a clean revision is the outcome §21.4 forbids.
                self.assertTrue(
                    decision.externally_modified or not decision.allowed,
                    f"{profile.value}/{mode.value} accepted an unknown plugin quietly",
                )

    def test_developer_mode_always_requires_full_certification(self):
        for profile, mode in self.COHERENT:
            if mode is not OperatingMode.DEVELOPER:
                continue
            with self.subTest(profile=profile):
                decision = self.decide(profile, mode)
                self.assertTrue(decision.requires_full_certification)
                self.assertTrue(decision.provenance["developer_modified"])

    def test_a_certified_unattended_job_needs_a_lock_in_every_cell(self):
        for profile, mode in self.COHERENT:
            with self.subTest(profile=profile, mode=mode):
                decision = self.decide(
                    profile, mode, (MATRIX_CORE,), certified_unattended=True
                )
                self.assertFalse(decision.allowed)
                self.assertTrue(any("locked extension manifest" in item
                                    for item in decision.findings))

    def test_a_developer_cell_cannot_certify_unattended_work_even_with_a_lock(self):
        for profile, mode in self.COHERENT:
            with self.subTest(profile=profile, mode=mode):
                lock = lock_from(profile, mode, (MATRIX_CORE,))
                decision = self.decide(
                    profile, mode, (MATRIX_CORE,), lock=lock, certified_unattended=True,
                )
                if mode is OperatingMode.DEVELOPER:
                    self.assertFalse(
                        decision.allowed,
                        "a developer-modified revision published unattended",
                    )
                else:
                    self.assertTrue(decision.allowed, decision.findings)

    def test_a_lock_from_another_cell_is_never_accepted(self):
        lock = lock_from(BuildProfile.STANDARD, OperatingMode.STANDARD, (MATRIX_CORE,))
        for profile, mode in self.COHERENT:
            if (profile, mode) == (BuildProfile.STANDARD, OperatingMode.STANDARD):
                continue
            with self.subTest(profile=profile, mode=mode):
                decision = self.decide(
                    profile, mode, (MATRIX_CORE,), lock=lock, certified_unattended=True,
                )
                self.assertFalse(decision.allowed)

    def test_the_worker_profile_refuses_an_unaudited_module(self):
        # The Worker profile is the one that runs with nobody watching, and a
        # declared-but-unaudited module is the discriminating case.
        decision = self.decide(
            BuildProfile.WORKER, OperatingMode.STANDARD, (MATRIX_DECLARED,)
        )
        self.assertFalse(decision.allowed)

    def test_a_full_advanced_build_may_run_what_the_worker_may_not(self):
        # The shape that matters: containment loosens as the profile widens,
        # never the other way round.
        allowed = self.decide(
            BuildProfile.FULL, OperatingMode.ADVANCED, (MATRIX_DECLARED,)
        )
        self.assertTrue(allowed.allowed, allowed.findings)

    def test_a_locked_manifest_cannot_be_edited_after_it_is_sealed(self):
        lock = lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (MATRIX_CORE,))
        body = lock.to_dict()
        body["entries"].append(
            LockedExtension("Smuggled", "9.9", ExtensionTrust.APPROVED).to_dict()
        )
        with self.assertRaises(GovernanceError):
            ExtensionLock.from_dict(body)

    def test_an_unknown_extension_cannot_be_frozen_into_a_lock(self):
        with self.assertRaises(GovernanceError):
            lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (MATRIX_UNKNOWN,))

    def test_the_lock_notices_drift_in_both_directions(self):
        lock = lock_from(
            BuildProfile.WORKER, OperatingMode.STANDARD, (MATRIX_CORE, MATRIX_APPROVED)
        )
        missing = lock.verify((MATRIX_CORE,))
        self.assertTrue(any("was not loaded" in item for item in missing))
        extra = lock.verify((MATRIX_CORE, MATRIX_APPROVED, MATRIX_DECLARED))
        self.assertTrue(any("unlocked extension was loaded" in item for item in extra))
        drifted = Extension("PartDesign", "2.0", ExtensionTrust.APPROVED, "audited")
        self.assertTrue(
            any("version drift" in item for item in lock.verify((MATRIX_CORE, drifted)))
        )


class TestJobManagerModeEnforcement(JobManagerCase):
    def manager_for(self, **changes):
        values = dict(
            store=self.store, supervisor=self.supervisor,
            publications=self.publications, approved=self.approved,
            worker_id="unit-worker",
        )
        values.update(changes)
        return JobManager(**values)

    def test_an_incoherent_manager_discards_instead_of_crashing(self):
        # Worker profile + Developer mode is a build that cannot exist. The job
        # must end recorded and lease-free, not with an exception escaping
        # run_job while the lease is still held.
        manager = self.manager_for(
            profile=BuildProfile.WORKER, mode=OperatingMode.DEVELOPER,
        )
        manager.submit(self.spec(code=WRITE_OUTPUT))
        outcome = manager.run_job("job-1")
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.record.state, JobState.PROTOCOL_ERROR)
        self.assertIsNone(outcome.record.owner)
        self.assertEqual(self.publications.revision_ids(), ())
        self.assertEqual(self.publications.head(), "rev-root")

    def test_a_developer_mode_manager_cannot_publish_a_certified_job(self):
        lock = lock_from(BuildProfile.FULL, OperatingMode.DEVELOPER, (MATRIX_CORE,))
        manager = self.manager_for(
            profile=BuildProfile.FULL, mode=OperatingMode.DEVELOPER,
            extension_lock=lock, certified_unattended=True,
        )
        manager.submit(self.spec(code=WRITE_OUTPUT))
        outcome = manager.run_job("job-1", observed_extensions=(MATRIX_CORE,))
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.record.state, JobState.PROTOCOL_ERROR)
        self.assertEqual(self.publications.head(), "rev-root")

    def test_a_job_pinned_to_another_lock_is_refused_before_it_runs(self):
        held = lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (MATRIX_CORE,))
        other = lock_from(
            BuildProfile.WORKER, OperatingMode.STANDARD, (MATRIX_CORE, MATRIX_APPROVED)
        )
        manager = self.manager_for(extension_lock=held)
        manager.submit(self.spec(code=WRITE_OUTPUT,
                                 extension_lock_sha256=other.lock_sha256))
        outcome = manager.run_job("job-1", observed_extensions=(MATRIX_CORE,))
        self.assertFalse(outcome.ok)
        self.assertTrue(any("§21.4" in item for item in outcome.governance.findings))
        self.assertEqual(self.publications.revision_ids(), ())

    def test_a_matching_lock_lets_a_certified_job_publish(self):
        lock = lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (MATRIX_CORE,))
        manager = self.manager_for(extension_lock=lock, certified_unattended=True)
        manager.submit(self.spec(code=WRITE_OUTPUT,
                                 extension_lock_sha256=lock.lock_sha256))
        outcome = manager.run_job("job-1", observed_extensions=(MATRIX_CORE,))
        self.assertTrue(outcome.ok, outcome.detail)
        self.assertEqual(
            outcome.receipt.files and
            self.publications.manifest("rev-1")["provenance"]["locked_manifest_sha256"],
            lock.lock_sha256,
        )

    def test_the_manager_reports_its_own_cell_of_the_matrix(self):
        lock = lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (MATRIX_CORE,))
        manager = self.manager_for(
            profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
            extension_lock=lock, certified_unattended=True,
        )
        status = manager.status()
        self.assertEqual(status["profile"], "worker")
        self.assertEqual(status["mode"], "standard")
        self.assertTrue(status["certified_unattended"])
        self.assertEqual(status["extension_lock_sha256"], lock.lock_sha256)


# ---------------------------------------------------------------------------
# Background execution (ported from the retired threaded runner)
# ---------------------------------------------------------------------------


class TestBackgroundJob(JobManagerCase):
    def test_a_background_job_produces_the_same_outcome_as_a_blocking_one(self):
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        handle = self.manager.run_in_background("job-1")
        outcome = handle.wait(timeout=120)
        self.assertTrue(outcome.ok, outcome.detail)
        self.assertTrue(handle.done)
        self.assertEqual(handle.record.state, JobState.SUCCEEDED)
        self.assertEqual(self.publications.head(), "rev-1")

    def test_the_handle_reads_progress_from_the_durable_store(self):
        self.manager.submit(self.spec(code=REPORT_PROGRESS))
        handle = self.manager.run_in_background("job-1")
        handle.wait(timeout=120)
        self.assertEqual(handle.progress, 1.0)

    def test_waiting_on_an_unfinished_job_times_out_rather_than_lying(self):
        slow = "import time\ntime.sleep(30)\n"
        self.manager.submit(self.spec(code=slow))
        handle = self.manager.run_in_background("job-1")
        with self.assertRaises(TimeoutError):
            handle.wait(timeout=0.2)
        handle.cancel(reason="test finished")
        outcome = handle.wait(timeout=120)
        self.assertFalse(outcome.ok)

    def test_a_cancelled_background_job_publishes_nothing(self):
        slow = "import time\ntime.sleep(30)\n"
        self.manager.submit(self.spec(code=slow))
        handle = self.manager.run_in_background("job-1")
        handle.cancel(actor="operator", reason="operator changed their mind")
        outcome = handle.wait(timeout=120)
        self.assertFalse(outcome.published)
        self.assertEqual(self.publications.revision_ids(), ())
        self.assertEqual(self.publications.head(), "rev-root")

    def test_a_cancellation_racing_the_start_is_honoured_not_fatal(self):
        # Cancel before the job is ever leased, so the request is already in
        # the store when run_job claims it. This used to raise an illegal
        # transition out of run_job with the lease still held.
        self.manager.submit(self.spec(code="import time\ntime.sleep(30)\n"))
        self.manager.cancel("job-1", reason="changed my mind immediately")
        # Cancelling a queued job terminates it in the store; requeue-free
        # proof that the manager path also copes is the leased case below.
        self.assertEqual(self.store.read("job-1").state, JobState.CANCELLED)

    def test_a_cancellation_between_lease_and_launch_releases_the_lease(self):
        self.manager.submit(self.spec(code="import time\ntime.sleep(30)\n"))
        original = self.manager.store.claim

        def claim_then_cancel(job_id, owner, **kwargs):
            record = original(job_id, owner, **kwargs)
            self.manager.store.request_cancellation(
                job_id, actor="operator", reason="cancelled in the gap"
            )
            return record

        self.manager.store.claim = claim_then_cancel
        try:
            outcome = self.manager.run_job("job-1")
        finally:
            self.manager.store.claim = original
        self.assertEqual(outcome.record.state, JobState.CANCELLED)
        self.assertIsNone(outcome.record.owner)
        self.assertFalse(outcome.published)
        self.assertFalse(self.manager.workspace_for("job-1").exists())

    def test_begin_execution_serializes_an_immediate_cancellation(self):
        self.manager.submit(self.spec(code="import time\ntime.sleep(30)\n"))
        self.store.claim("job-1", OwnerIdentity(worker_id="test", pid=os.getpid()))
        entered = threading.Event()
        release = threading.Event()
        original_transition = self.store.transition

        def held_transition(job_id, state, **kwargs):
            if state is JobState.RUNNING:
                entered.set()
                self.assertTrue(release.wait(10))
            return original_transition(job_id, state, **kwargs)

        self.store.transition = held_transition
        started: list[JobRecord] = []
        cancelled: list[dict] = []
        starter = threading.Thread(
            target=lambda: started.append(self.store.begin_execution("job-1"))
        )
        canceller = threading.Thread(
            target=lambda: cancelled.append(
                self.store.request_cancellation(
                    "job-1", actor="operator", reason="race regression"
                )
            )
        )
        try:
            starter.start()
            self.assertTrue(entered.wait(10))
            canceller.start()
            self.assertTrue(canceller.is_alive())
            release.set()
            starter.join(10)
            canceller.join(10)
        finally:
            release.set()
            self.store.transition = original_transition
        self.assertFalse(starter.is_alive())
        self.assertFalse(canceller.is_alive())
        self.assertEqual(started[0].state, JobState.RUNNING)
        self.assertEqual(cancelled[0]["state_when_requested"], "running")
        self.assertEqual(self.store.read("job-1").state, JobState.CANCELLING)

    def test_begin_execution_honours_cancellation_from_another_store(self):
        self.manager.submit(self.spec(code="import time\ntime.sleep(30)\n"))
        self.store.claim("job-1", OwnerIdentity(worker_id="test", pid=os.getpid()))
        other = JobStore(self.store.root)
        original_transition = self.store.transition

        def cancel_then_transition(job_id, state, **kwargs):
            other.request_cancellation(
                job_id, actor="other-process", reason="won the transition race"
            )
            return original_transition(job_id, state, **kwargs)

        self.store.transition = cancel_then_transition
        try:
            record = self.store.begin_execution("job-1")
        finally:
            self.store.transition = original_transition
        self.assertEqual(record.state, JobState.CANCELLING)
        self.assertEqual(self.store.read("job-1").state, JobState.CANCELLING)

    def test_an_error_inside_the_thread_reaches_the_caller(self):
        self.manager.submit(self.spec(code=WRITE_OUTPUT))
        handle = BackgroundJob(self.manager, "job-does-not-exist", {}).start()
        with self.assertRaises(JobStoreError):
            handle.wait(timeout=60)


class TestManagerQueueSurface(JobManagerCase):
    def test_the_manager_exposes_the_queue_it_will_run(self):
        self.manager.submit(self.spec("job-low", revision="rev-low", priority=-1))
        self.manager.submit(self.spec("job-high", revision="rev-high", priority=9))
        self.assertEqual(
            [item.job_id for item in self.manager.queue()], ["job-high", "job-low"]
        )

    def test_drain_runs_the_queue_in_priority_order(self):
        self.manager.submit(
            self.spec("job-second", revision="rev-second", code=WRITE_OUTPUT, priority=1)
        )
        self.manager.submit(
            self.spec("job-first", revision="rev-first", code=WRITE_OUTPUT, priority=5)
        )
        outcomes = self.manager.drain(limit=4)
        self.assertEqual(
            [item.record.job_id for item in outcomes], ["job-first", "job-second"]
        )


# ---------------------------------------------------------------------------
# Operator console
# ---------------------------------------------------------------------------


class TestOperatorConsole(JobStoreCase):
    def run_command(self, *argv):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = operator_main(["--store", str(self.store.root), *argv])
        return code, json.loads(stream.getvalue())

    def test_queue_reports_the_order_jobs_will_run_in(self):
        self.store.submit(job_spec("job-low", revision="rev-low", priority=-2))
        self.store.submit(job_spec("job-high", revision="rev-high", priority=4))
        code, body = self.run_command("queue")
        self.assertEqual(code, 0)
        self.assertEqual([item["job_id"] for item in body["runnable"]],
                         ["job-high", "job-low"])
        self.assertEqual(body["runnable"][0]["position"], 1)

    def test_queue_explains_why_a_job_is_blocked(self):
        self.store.submit(job_spec("job-a", revision="rev-shared"))
        self.store.submit(job_spec("job-b", revision="rev-shared"))
        self.store.claim("job-a", self.owner())
        _code, body = self.run_command("queue")
        blocked = {item["job_id"]: item["reason"] for item in body["blocked"]}
        self.assertIn("job-b", blocked)
        self.assertIn("§3.12", blocked["job-b"])

    def test_integrity_passes_on_a_healthy_store(self):
        self.store.submit(job_spec())
        code, body = self.run_command("integrity")
        self.assertEqual(code, 0)
        self.assertTrue(body["ok"])

    def test_integrity_fails_and_names_the_broken_record(self):
        self.store.submit(job_spec())
        (self.store.jobs_root / "job-a" / "events.ndjson").write_text("", encoding="utf-8")
        code, body = self.run_command("integrity")
        self.assertEqual(code, 1)
        self.assertFalse(body["ok"])
        self.assertEqual(body["findings"][0]["job_id"], "job-a")

    def test_list_accepts_a_limit(self):
        for index in range(3):
            self.store.submit(job_spec(f"job-{index}", revision=f"rev-{index}"))
        _code, body = self.run_command("list", "--limit", "2")
        self.assertEqual(len(body), 2)

    def test_a_listed_record_carries_priority_and_progress(self):
        self.store.submit(job_spec("job-a", priority=3))
        _code, body = self.run_command("list")
        self.assertEqual(body[0]["priority"], 3)
        self.assertIsNone(body[0]["progress"])


class TestHostModulesAreShipped(unittest.TestCase):
    """Every Host module must be installed, or `import Host` fails in the package.

    This is not hypothetical bookkeeping. Seven of these modules -- including
    the job store, the path policy and the resource guards -- were absent from
    ``FoamCAD_Host_SRCS`` while ``Host/__init__.py`` imported all of them, so
    the source tree worked and an installed FoamCAD raised ImportError on the
    first `import Host`. Nothing else in the suite could see it, because every
    other test imports from the source tree.
    """

    MODULE_ROOT = Path(__file__).resolve().parents[1]

    def cmake_host_sources(self) -> set[str]:
        text = (self.MODULE_ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        start = text.index("set(FoamCAD_Host_SRCS")
        block = text[start:text.index(")", start)]
        return {
            line.strip() for line in block.splitlines()
            if line.strip().startswith("Host/")
        }

    def host_modules_on_disk(self) -> set[str]:
        # Host/ owns MCP-WORKFLOW.md as well as its modules, and the package
        # installs it. Globbing only "*.py" made that packaged document look
        # like a CMake entry for a file that no longer exists.
        return {
            f"Host/{path.name}"
            for path in (self.MODULE_ROOT / "Host").glob("*")
            if path.suffix in (".py", ".md")
        }

    def test_every_host_module_on_disk_is_installed(self):
        missing = self.host_modules_on_disk() - self.cmake_host_sources()
        self.assertEqual(
            missing, set(),
            f"these Host modules exist but would ship in no package: {sorted(missing)}",
        )

    def test_no_installed_host_module_is_missing_from_disk(self):
        stale = self.cmake_host_sources() - self.host_modules_on_disk()
        self.assertEqual(
            stale, set(),
            f"CMake installs Host modules that no longer exist: {sorted(stale)}",
        )

    def test_the_public_surface_imports_without_the_retired_modules(self):
        import Host  # noqa: PLC0415

        for name in ("JobStore", "JobManager", "ApprovedRoots", "PublicationStore",
                     "ExtensionLock", "WorkerSupervisor", "BackgroundJob",
                     "runnable_queue", "rlimit_plan"):
            with self.subTest(name=name):
                self.assertIn(name, Host.__all__)
                self.assertTrue(hasattr(Host, name))

    def test_the_retired_duplicate_modules_are_gone(self):
        # store.py / policy.py / artifacts.py / runner.py / cli.py were a second
        # implementation of this subsystem reintroduced by a stash restore. Four
        # of the five no longer even imported. Their unique capabilities were
        # migrated into the modules above before they were removed.
        for name in ("store", "policy", "artifacts", "runner", "cli"):
            with self.subTest(module=name):
                self.assertFalse(
                    (self.MODULE_ROOT / "Host" / f"{name}.py").exists(),
                    f"Host/{name}.py is back; the subsystem is duplicated again",
                )


if __name__ == "__main__":
    unittest.main()
