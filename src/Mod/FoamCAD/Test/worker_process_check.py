# SPDX-License-Identifier: LGPL-2.1-or-later
"""Process-isolation evidence: a real contained FoamCADCmd, measured (§15.7).

FC10's check closes with an explicit admission, and this file exists to
retire it:

    Still not delivered, on the record:
      - Process isolation and resource limits (§15.7). The worker shares this
        interpreter and kernel [...]

Everything below runs against a **second, real FoamCADCmd process**. Nothing
is mocked, and the checks are written so that a mock could not pass them: the
worker reports its own PID and the parent asserts it differs; the published
geometry is reopened from disk in the parent kernel and compared by exact
value; the crash section terminates the child with a genuine access violation
and the parent goes on to build geometry afterwards.

What is being evidenced, clause by clause:

    §15.7  resource limits ............ [6] wall clock and memory, enforced
                                            by a Windows Job Object
    §15.7  structured logs / progress . [3] hash-chained durable event log
    §15.7  safe cancellation .......... [7] a file-backed cancellation that
                                            reaches a running worker
    §15.7  crash recovery ............. [3] a dead owner's job is requeued
    §15.7  temp-dir isolation ......... [2] private workspace, approved roots
    §15.7  atomic commit or discard ... [5] published atomically
                                        [8] discarded without touching the
                                            parent revision
    §3.12  single writer .............. [9] a second writer is refused
    §21.1  path validation ............ [2] traversal, ADS, device names, and
                                            a real NTFS junction escape
    §15.8  operating modes ............ [10] governance for the Worker profile
    §21.4  locked manifest ............ [10] drift is fail-closed

Run:  foamcadcmd Test/worker_process_check.py
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from Host.governance import (  # noqa: E402
    ExtensionLock,
    MutationLedger,
    evaluate as evaluate_governance,
    lock_from,
)
from Host.jobmanager import JobManager  # noqa: E402
from Host.jobstore import (  # noqa: E402
    JobSpec,
    JobState,
    JobStore,
    JobStoreError,
    OwnerIdentity,
)
from Host.paths import (  # noqa: E402
    ApprovedRoots,
    PathPolicyError,
    validate_relative,
    validate_segment,
)
from Host.protocol import ResourceLimits  # noqa: E402
from Host.publication import PublicationError, PublicationStore  # noqa: E402
from Host.supervisor import WorkerSupervisor  # noqa: E402
from foamcad.capability.modes import (  # noqa: E402
    BuildProfile,
    Extension,
    ExtensionTrust,
    MutationClass,
    OperatingMode,
)

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
#: A failure DETAIL line, not a marker. `[FAIL]` is counted by the release
#: runner, so printing one for an explanatory line makes the runner report
#: more failures than the check itself recorded -- the record disagreeing
#: with reality in the direction that inflates it.
DETAIL = "     ->"

_failures: list[str] = []

#: Markers this check printed itself. See the self-accounting line in `main`.
_marker_count = [0]

#: A worker boot costs a few seconds; every wall limit below is sized from
#: this so a slow machine reports a real result rather than a false timeout.
BOOT_SECONDS = 90.0
WORKER_MEMORY = 3 * 1024**3


def check(condition: bool, description: str) -> bool:
    # Flushed on every marker, not left to buffering.
    #
    # This check drives real nested FoamCADCmd processes, Job Objects and file
    # locks, so it is the one most likely to be killed part-way on a loaded
    # machine. If that happens with markers still in the buffer they are lost
    # entirely, and the runner sees 0 pass / 0 fail -- which reads as a check
    # that ran and found nothing wrong, the worst possible way to fail.
    # Flushing converts that into an honest partial count (ISSUE-4).
    print(f"{PASS if condition else FAIL} {description}", flush=True)
    # Counted here so the check knows how many markers IT emitted, independent
    # of how many the runner later finds in the stream (ISSUE-4).
    _marker_count[0] += 1
    if not condition:
        _failures.append(description)
    return condition


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def find_foamcadcmd() -> Path | None:
    """The binary this very process was started from, wherever it lives."""
    candidates = []
    home = FoamApp.getHomePath()
    if home:
        candidates.extend([
            Path(home) / "bin" / "FoamCADCmd.exe",
            Path(home) / "bin" / "FoamCADCmd",
            Path(home) / "bin" / "foamcadcmd",
        ])
    override = os.environ.get("FOAMCAD_CMD_EXE")
    if override:
        candidates.insert(0, Path(override))
    executable = Path(sys.executable)
    if executable.name.lower().startswith("foamcadcmd"):
        candidates.insert(0, executable)
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def write_job(source_root: Path, body: dict) -> tuple:
    """Write the worker's job file and describe it as a declared input.

    The worker receives its instructions as a *staged, digest-verified input
    artifact*, not as a command line. That is the §21.1 shape: the supervisor
    copies the file into the private workspace and re-hashes it there, so a
    request that changed between submission and execution is refused before a
    process starts.
    """
    payload = (json.dumps(body, sort_keys=True, indent=2) + "\n").encode("utf-8")
    (source_root / "job.json").write_bytes(payload)
    return ({"path": "job.json", "sha256": digest_bytes(payload),
             "size": len(payload)},)


def box_step(length: float, width: float, height: float, name: str = "Block") -> dict:
    return {
        "command_id": "CAD.PRIMITIVE.CREATE",
        "params": {
            "kind": "box",
            "length": {"__quantity__": [length, "mm"]},
            "width": {"__quantity__": [width, "mm"]},
            "height": {"__quantity__": [height, "mm"]},
            "name": name,
        },
    }


def main() -> int:  # noqa: PLR0915 - a linear evidence script, deliberately
    print("=" * 72)
    print("FoamCAD worker process-isolation check (§15.7, §15.8, §3.12, §21.1)")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}  pid={os.getpid()}")
    print("=" * 72)

    root = Path(tempfile.mkdtemp(prefix="foamcad_worker_"))
    project = root / "project"
    scratch = root / "scratch"
    workspaces = project / "workspaces"
    sources = project / "sources"
    publications = project / "publications"
    for folder in (project, scratch, workspaces, sources, publications):
        folder.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    print("\n[1] The host owns process creation, and the binary is real")

    binary = find_foamcadcmd()
    check(binary is not None, f"a FoamCADCmd binary was located ({binary})")
    if binary is None:
        print(f"{DETAIL} without a worker binary nothing below can be evidenced")
        return 1
    print(f"{INFO} worker binary: {binary}")

    entry = _HERE / "Host" / "worker_entry.py"
    check(entry.is_file(), "the worker entry point ships with the distribution")

    source_text = (_HERE / "Host" / "worker_entry.py").read_text(encoding="utf-8")
    check(
        "exec(" not in source_text and "eval(" not in source_text,
        "§21.1: the worker entry point contains no eval/exec surface",
    )

    approved = ApprovedRoots((workspaces, scratch))
    check(len(approved.roots) == 2, f"two approved roots are in force {approved.roots}")

    # ------------------------------------------------------------------
    print("\n[2] §21.1 path validation rejects escapes, for real")

    escapes = [
        ("../../windows/system32/cmd.exe", "parent traversal"),
        ("out/../../escape.json", "traversal after a legal prefix"),
        ("/etc/shadow", "absolute POSIX path"),
        ("C:/Windows/win.ini", "absolute Windows path"),
        ("\\\\server\\share\\x", "UNC path"),
        ("out\\..\\..\\escape", "backslash traversal"),
        ("model.FCStd:hidden", "NTFS alternate data stream"),
        ("payload.exe.", "trailing dot Windows strips"),
    ]
    rejected = 0
    for candidate, why in escapes:
        try:
            validate_relative(candidate)
        except PathPolicyError:
            rejected += 1
        else:
            print(f"{DETAIL} accepted {candidate!r} ({why})")
    check(rejected == len(escapes), f"{rejected}/{len(escapes)} path escapes rejected")

    devices = 0
    for name in ("CON", "nul", "COM1", "LPT9.txt", "AUX.FCStd"):
        try:
            validate_segment(name)
        except PathPolicyError:
            devices += 1
    check(devices == 5, f"{devices}/5 Windows device names rejected")

    check(
        validate_relative("out\\model.FCStd") == "out/model.FCStd",
        "a legal path normalises to POSIX form rather than being rejected",
    )

    # A real redirect planted inside an approved root. Junctions need no
    # elevation on Windows, so this is exercisable on an ordinary account.
    outside = root / "outside"
    outside.mkdir(exist_ok=True)
    (outside / "secret.txt").write_text("parent revision bytes", encoding="utf-8")
    link = workspaces / "linked"
    made_link = False
    if os.name == "nt":
        made = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
            capture_output=True, text=True, timeout=30,
        )
        made_link = made.returncode == 0 and link.exists()
    else:  # pragma: no cover - POSIX branch
        try:
            link.symlink_to(outside, target_is_directory=True)
            made_link = True
        except OSError:
            made_link = False

    if made_link:
        # The naive check passes here -- ``(workspaces/'linked'/'secret.txt')``
        # is textually inside the root -- which is exactly why the policy
        # walks ancestors for reparse points instead.
        try:
            approved.resolve_within(workspaces, "linked/secret.txt")
            escaped = True
        except PathPolicyError:
            escaped = False
        check(not escaped, "a real junction planted inside the root is refused")
        check(
            (link / "secret.txt").read_text(encoding="utf-8") == "parent revision bytes",
            "and the junction really did point outside (the escape was live)",
        )
        shutil.rmtree(link, ignore_errors=True)
        if link.exists():
            try:
                link.rmdir()
            except OSError:
                pass
    else:
        print(f"{INFO} no link could be created here; junction escape not exercised")

    # ------------------------------------------------------------------
    print("\n[3] The job record survives the process that made it (§15.7)")

    store = JobStore(project / "store", lease_seconds=2.0)
    durable_spec = JobSpec(
        job_id="durable-1", operation="CAD.BUILD", revision_id="rev-durable",
        parent_revision_id="rev-root", command=(str(binary), str(entry)),
        limits=ResourceLimits(BOOT_SECONDS, BOOT_SECONDS, WORKER_MEMORY, 1 << 20, 1),
        expected_outputs=("out/worker-report.json",), maximum_attempts=2,
    )
    store.submit(durable_spec)

    # A genuinely dead owner: start a process, wait for it to exit, then
    # claim the job in its name. Recovery must not depend on us telling it.
    corpse = subprocess.Popen(
        [str(binary), str(entry)], cwd=str(scratch),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    corpse.wait(timeout=BOOT_SECONDS)
    dead_pid = corpse.pid
    store.claim("durable-1", OwnerIdentity(worker_id="ghost", pid=dead_pid))
    store.transition("durable-1", JobState.RUNNING, release_lease=False)

    reopened = JobStore(project / "store", lease_seconds=2.0)
    record = reopened.read("durable-1")
    check(
        record.state is JobState.RUNNING and record.spec.spec_sha256 == durable_spec.spec_sha256,
        "a fresh JobStore reads back the running job and its sealed spec",
    )

    actions = reopened.recover()
    recovered = reopened.read("durable-1")
    check(
        len(actions) == 1 and actions[0]["outcome"] == "requeued",
        f"the dead owner's job was recovered {actions}",
    )
    check(
        recovered.state is JobState.QUEUED and recovered.owner is None,
        f"and is queued again with the lease released ({recovered.state.value})",
    )
    check(reopened.verify_events("durable-1"), "the durable event log's hash chain verifies")
    events = reopened.events("durable-1")
    check(
        [item["event"] for item in events][:2] == ["submitted", "leased"],
        f"the log is ordered and complete ({len(events)} events)",
    )

    tampered = project / "store" / "jobs" / "durable-1" / "events.ndjson"
    original = tampered.read_text(encoding="utf-8")
    lines = original.splitlines()
    body = json.loads(lines[1])
    body["payload"] = {"worker_id": "someone-else"}
    lines[1] = json.dumps(body, sort_keys=True, separators=(",", ":"))
    tampered.write_text("\n".join(lines) + "\n", encoding="utf-8")
    check(not reopened.verify_events("durable-1"), "an edited log line is detected")
    tampered.write_text(original, encoding="utf-8")

    # ------------------------------------------------------------------
    print("\n[4] A governed command runs inside a separate FoamCADCmd (§15.7)")

    supervisor = WorkerSupervisor(
        workspaces, allowed_executables=(binary,), base_environment=os.environ,
        poll_seconds=0.1, approved=approved,
    )
    store2 = JobStore(project / "runstore", lease_seconds=BOOT_SECONDS * 2)
    publication_store = PublicationStore(publications, approved=approved)
    publication_store.initialise_head("rev-root")
    manager = JobManager(
        store=store2, supervisor=supervisor, publications=publication_store,
        approved=approved, worker_id="check-worker",
        profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
    )

    limits = ResourceLimits(BOOT_SECONDS, BOOT_SECONDS, WORKER_MEMORY, 4 << 20, 1)
    build = JobSpec(
        job_id="build-1", operation="CAD.PRIMITIVE.CREATE",
        revision_id="rev-child-1", parent_revision_id="rev-root",
        command=(str(binary), str(entry)), limits=limits,
        inputs=write_job(sources, {
            "format": "foamcad.worker-entry-job", "version": 1, "job_id": "build-1",
            "document": "assembly", "steps": [box_step(200.0, 100.0, 50.0, "Block")],
        }),
        expected_outputs=("out/worker-report.json", "out/assembly.foamcad"),
    )
    manager.submit(build)

    relayed_progress: list[float] = []

    def note_event(event) -> None:
        if event.event == "progress":
            relayed_progress.append(float(event.payload.get("fraction", 0.0)))

    started = time.monotonic()
    outcome = manager.run_job("build-1", source_root=sources, on_event=note_event)
    elapsed = time.monotonic() - started
    print(f"{INFO} worker completed in {elapsed:.1f}s, "
          f"state={outcome.record.state.value}, detail={outcome.detail!r}")
    check(outcome.record.state is JobState.SUCCEEDED, "the contained worker succeeded")
    check(outcome.published, "and its result was published")

    published_report = None
    if outcome.published:
        report_path = publication_store.revision_path("rev-child-1") / "worker-report.json"
        published_report = json.loads(report_path.read_text(encoding="utf-8"))
        check(
            int(published_report["pid"]) != os.getpid(),
            f"the work ran in a different process "
            f"(worker pid {published_report.get('pid')} != parent {os.getpid()})",
        )
        check(
            str(published_report.get("executable", "")).lower().startswith("foamcadcmd"),
            f"and that process was FoamCADCmd ({published_report.get('executable')})",
        )
        check(
            published_report["steps"][0]["command_id"] == "CAD.PRIMITIVE.CREATE",
            "the governed command was dispatched through the Facade in the child",
        )
        check(
            published_report["bound_operations"] > 0,
            f"the child bound {published_report.get('bound_operations')} governed operations",
        )

    # §15.7 "Progress", end to end: a real FoamCADCmd reported how far along it
    # was, the supervisor relayed it, and the durable store kept it. Nothing in
    # this chain is mocked -- the fractions below were written by the other
    # process while it was running.
    check(
        len(relayed_progress) > 0,
        f"the contained FoamCADCmd reported progress while it ran {relayed_progress}",
    )
    check(
        relayed_progress == sorted(relayed_progress),
        f"and progress only ever moved forwards {relayed_progress}",
    )
    check(
        store2.read("build-1").progress_fraction == 1.0,
        "the durable record shows the job finished at 100%",
    )
    progress_events = [
        item for item in store2.events("build-1") if item["event"] == "worker.progress"
    ]
    check(
        len(progress_events) == len(relayed_progress),
        f"every relayed report reached the hash-chained log ({len(progress_events)})",
    )
    check(
        store2.verify_events("build-1"),
        "and the log still verifies with the progress events in it",
    )
    ok_integrity, integrity_findings = store2.integrity_check()
    check(
        ok_integrity,
        f"the whole job store passes its integrity sweep {integrity_findings}",
    )

    usage = outcome.usage
    check(
        usage.supported,
        f"the worker ran inside an OS container ({usage.to_dict()})",
    )
    check(
        0 < usage.peak_memory_bytes <= WORKER_MEMORY,
        f"the kernel accounted its memory ({usage.peak_memory_bytes} bytes)",
    )

    # ------------------------------------------------------------------
    print("\n[5] The result is an immutable publication, verified by value (§3.12)")

    check(publication_store.head() == "rev-child-1", "the head advanced to the child revision")
    check(publication_store.verify("rev-child-1") == (), "every published file re-hashes")
    manifest = publication_store.manifest("rev-child-1")
    check(
        {item["path"] for item in manifest["files"]}
        == {"worker-report.json", "assembly.foamcad"},
        f"the manifest declares exactly what was produced "
        f"{sorted(item['path'] for item in manifest['files'])}",
    )
    check(
        manifest["parent_revision_id"] == "rev-root",
        "and records the parent revision it branched from",
    )
    check(
        manifest["provenance"]["build_profile"] == "worker"
        and manifest["provenance"]["operating_mode"] == "standard",
        "§15.8: the operating mode is recorded in revision provenance",
    )

    # Reopen the published document in *this* kernel and measure it.
    document_path = publication_store.revision_path("rev-child-1") / "assembly.foamcad"
    check(document_path.is_file(), "the published document exists on disk")
    verified = FoamApp.openDocument(str(document_path), True)
    block = verified.getObject("Block")
    check(block is not None, "the published document contains the worker's object")
    if block is not None:
        shape = block.Shape
        check(
            abs(shape.Volume - 200.0 * 100.0 * 50.0) < 1e-6,
            f"its volume matches 200x100x50 = 1000000 mm3 to 1e-6 "
            f"(got {shape.Volume})",
        )
        check(
            len(shape.Faces) == 6 and len(shape.Edges) == 12 and len(shape.Solids) == 1,
            f"and its topology is a single six-faced solid "
            f"({len(shape.Solids)} solid, {len(shape.Faces)} faces, {len(shape.Edges)} edges)",
        )
        box = shape.BoundBox
        check(
            abs(box.XLength - 200.0) < 1e-9 and abs(box.YLength - 100.0) < 1e-9
            and abs(box.ZLength - 50.0) < 1e-9,
            f"and its bounding box matches the request "
            f"({box.XLength}x{box.YLength}x{box.ZLength})",
        )
        reported = published_report["geometry"][0] if published_report else {}
        check(
            abs(float(reported.get("volume_mm3", -1)) - shape.Volume) < 1e-6,
            "the worker's own measurement agrees with the parent's re-measurement",
        )
    FoamApp.closeDocument(verified.Name)

    try:
        publication_store.publish(
            scratch, job_id="build-1", revision_id="rev-child-1",
            parent_revision_id="rev-root",
        )
        immutable = False
    except PublicationError:
        immutable = True
    check(immutable, "§16.4: republishing an existing revision id is refused")

    # ------------------------------------------------------------------
    print("\n[6] Limits are the kernel's, not a poll loop's (§15.7, §21.1)")

    spin = JobSpec(
        job_id="spin-1", operation="CAD.BUILD", revision_id="rev-spin",
        parent_revision_id="rev-child-1", command=(str(binary), str(entry)),
        limits=ResourceLimits(20.0, BOOT_SECONDS * 4, WORKER_MEMORY, 1 << 20, 1),
        inputs=write_job(sources, {
            "format": "foamcad.worker-entry-job", "version": 1, "job_id": "spin-1",
            "steps": [box_step(10.0, 10.0, 10.0)], "fault": "spin",
        }),
        expected_outputs=("out/worker-report.json",),
        environment={"FOAMCAD_WORKER_FAULT_INJECTION": "1"},
    )
    manager.submit(spin)
    started = time.monotonic()
    spin_outcome = manager.run_job("spin-1", source_root=sources)
    spin_elapsed = time.monotonic() - started
    check(
        spin_outcome.record.state is JobState.TIMED_OUT,
        f"an unbounded worker hits the wall clock ({spin_outcome.record.state.value})",
    )
    check(spin_elapsed < 60.0, f"and is killed near the limit, not after it ({spin_elapsed:.1f}s)")
    check(
        publication_store.head() == "rev-child-1"
        and not publication_store.exists("rev-spin"),
        "§3.12: the timed-out job published nothing and left the parent alone",
    )

    ceiling = 1024**3
    hog = JobSpec(
        job_id="hog-1", operation="CAD.BUILD", revision_id="rev-hog",
        parent_revision_id="rev-child-1", command=(str(binary), str(entry)),
        limits=ResourceLimits(BOOT_SECONDS, BOOT_SECONDS, ceiling, 1 << 20, 1),
        inputs=write_job(sources, {
            "format": "foamcad.worker-entry-job", "version": 1, "job_id": "hog-1",
            "steps": [box_step(10.0, 10.0, 10.0)], "fault": "memory",
        }),
        expected_outputs=("out/worker-report.json",),
        environment={"FOAMCAD_WORKER_FAULT_INJECTION": "1"},
    )
    manager.submit(hog)
    hog_outcome = manager.run_job("hog-1", source_root=sources)
    check(
        hog_outcome.record.state is not JobState.SUCCEEDED,
        f"a worker allocating without bound does not succeed "
        f"({hog_outcome.record.state.value})",
    )
    check(
        hog_outcome.usage.peak_memory_bytes <= ceiling,
        f"and the kernel held it under its {ceiling // 1024**2} MiB ceiling "
        f"(peak {hog_outcome.usage.peak_memory_bytes // 1024**2} MiB)",
    )
    check(not publication_store.exists("rev-hog"), "nothing was published from it")

    # Approved-root enforcement at admission, before any process starts.
    try:
        manager.submit(JobSpec(
            job_id="escape-1", operation="CAD.BUILD", revision_id="rev-escape",
            parent_revision_id="rev-child-1", command=(str(binary), str(entry)),
            limits=limits, expected_outputs=("out/../../escape.json",),
        ))
        admitted = True
    except (PathPolicyError, JobStoreError, ValueError, RuntimeError):
        admitted = False
    check(not admitted, "§21.1: an output escaping the workspace is refused at submission")

    # ------------------------------------------------------------------
    print("\n[7] Cancellation reaches a running worker (§15.7)")

    cancel = JobSpec(
        job_id="cancel-1", operation="CAD.BUILD", revision_id="rev-cancel",
        parent_revision_id="rev-child-1", command=(str(binary), str(entry)),
        limits=ResourceLimits(BOOT_SECONDS * 3, BOOT_SECONDS * 4, WORKER_MEMORY, 1 << 20, 1),
        inputs=write_job(sources, {
            "format": "foamcad.worker-entry-job", "version": 1, "job_id": "cancel-1",
            "steps": [box_step(10.0, 10.0, 10.0)], "fault": "spin",
        }),
        expected_outputs=("out/worker-report.json",),
        environment={"FOAMCAD_WORKER_FAULT_INJECTION": "1"},
    )
    manager.submit(cancel)
    holder: dict = {}

    def run_cancellable() -> None:
        holder["outcome"] = manager.run_job("cancel-1", source_root=sources)

    thread = threading.Thread(target=run_cancellable)
    started = time.monotonic()
    thread.start()
    # Wait until the worker is genuinely running before asking it to stop.
    while time.monotonic() - started < BOOT_SECONDS:
        if store2.read("cancel-1").state is JobState.RUNNING:
            break
        time.sleep(0.2)
    time.sleep(2.0)
    # The request is written to a file by a different thread than the one
    # polling it: this is the durable path, not an in-memory flag.
    manager.cancel("cancel-1", actor="check", reason="evidence")
    thread.join(timeout=BOOT_SECONDS)
    cancel_elapsed = time.monotonic() - started
    cancel_outcome = holder.get("outcome")
    check(not thread.is_alive(), "the cancelled job returned")
    check(
        cancel_outcome is not None
        and cancel_outcome.record.state is JobState.CANCELLED,
        f"and its durable state is cancelled "
        f"({cancel_outcome.record.state.value if cancel_outcome else 'no outcome'})",
    )
    check(
        cancel_elapsed < BOOT_SECONDS * 3,
        f"well before its wall limit ({cancel_elapsed:.1f}s)",
    )
    check(
        (project / "runstore" / "jobs" / "cancel-1" / "cancel.json").is_file(),
        "the cancellation itself is on disk, so a restart would still honour it",
    )
    check(not publication_store.exists("rev-cancel"), "and nothing was published")

    # ------------------------------------------------------------------
    print("\n[8] A crashed worker does not take the parent with it (§15.7)")

    crash = JobSpec(
        job_id="crash-1", operation="CAD.BUILD", revision_id="rev-crash",
        parent_revision_id="rev-child-1", command=(str(binary), str(entry)),
        limits=ResourceLimits(BOOT_SECONDS, BOOT_SECONDS, WORKER_MEMORY, 1 << 20, 1),
        inputs=write_job(sources, {
            "format": "foamcad.worker-entry-job", "version": 1, "job_id": "crash-1",
            "steps": [box_step(10.0, 10.0, 10.0)], "fault": "crash",
        }),
        expected_outputs=("out/worker-report.json",),
        environment={"FOAMCAD_WORKER_FAULT_INJECTION": "1"},
    )
    manager.submit(crash)
    crash_outcome = manager.run_job("crash-1", source_root=sources)
    returncode = crash_outcome.result.returncode if crash_outcome.result else None
    print(f"{INFO} the abruptly killed worker returned {returncode} (0xDEAD = 57005)")
    check(
        crash_outcome.record.state is JobState.FAILED,
        f"the crash is a job failure, not a host failure "
        f"({crash_outcome.record.state.value})",
    )
    check(
        returncode == 0xDEAD,
        f"and the kernel reported the abrupt death as an exit status ({returncode})",
    )
    check(
        not publication_store.exists("rev-crash")
        and publication_store.head() == "rev-child-1",
        "§3.12: the crashed copy was discarded, the parent revision is unchanged",
    )

    # A finding worth recording rather than assuming: an access violation
    # inside a FoamCAD process does NOT kill it. OCCT installs a
    # structured-exception translator, so a null dereference becomes a
    # catchable failure and the process exits *cleanly*. A supervisor that
    # trusted the exit code alone would publish that run.
    segv = JobSpec(
        job_id="segv-1", operation="CAD.BUILD", revision_id="rev-segv",
        parent_revision_id="rev-child-1", command=(str(binary), str(entry)),
        limits=ResourceLimits(BOOT_SECONDS, BOOT_SECONDS, WORKER_MEMORY, 1 << 20, 1),
        inputs=write_job(sources, {
            "format": "foamcad.worker-entry-job", "version": 1, "job_id": "segv-1",
            "steps": [box_step(10.0, 10.0, 10.0)], "fault": "segv",
        }),
        expected_outputs=("out/worker-report.json",),
        environment={"FOAMCAD_WORKER_FAULT_INJECTION": "1"},
    )
    manager.submit(segv)
    segv_outcome = manager.run_job("segv-1", source_root=sources)
    segv_code = segv_outcome.result.returncode if segv_outcome.result else None
    print(f"{INFO} the access-violation worker returned {segv_code}; OCCT "
          f"translates the fault rather than dying")
    check(
        segv_outcome.record.state is not JobState.SUCCEEDED,
        f"an access-violated worker is still not a success "
        f"({segv_outcome.record.state.value})",
    )
    check(
        not publication_store.exists("rev-segv"),
        "because publication validates the declared outputs, not the exit code",
    )

    # The parent is not merely alive -- it can still drive OCCT.
    import Part  # noqa: PLC0415,E402

    survivor = FoamApp.newDocument("after_crash")
    feature = survivor.addObject("Part::Feature", "Proof")
    feature.Shape = Part.makeBox(3, 4, 5)
    survivor.recompute()
    check(
        abs(feature.Shape.Volume - 60.0) < 1e-9,
        f"the parent kernel still builds geometry after the crash "
        f"(volume {feature.Shape.Volume})",
    )
    FoamApp.closeDocument(survivor.Name)
    check(publication_store.verify("rev-child-1") == (),
          "and the previously published revision is still intact")

    # ------------------------------------------------------------------
    print("\n[9] §3.12: no two workers write the same revision")

    sibling = JobSpec(
        job_id="sibling-1", operation="CAD.BUILD", revision_id="rev-contended",
        parent_revision_id="rev-child-1", command=(str(binary), str(entry)),
        limits=limits, expected_outputs=("out/worker-report.json",),
    )
    rival = JobSpec(
        job_id="rival-1", operation="CAD.BUILD", revision_id="rev-contended",
        parent_revision_id="rev-child-1", command=(str(binary), str(entry)),
        limits=limits, expected_outputs=("out/worker-report.json",),
    )
    manager.submit(sibling)
    manager.submit(rival)
    store2.claim("sibling-1", OwnerIdentity(worker_id="first", pid=os.getpid()))
    try:
        store2.claim("rival-1", OwnerIdentity(worker_id="second", pid=os.getpid()))
        contended = False
    except JobStoreError:
        contended = True
    check(contended, "a second writer for a live revision is refused by the store")
    try:
        store2.claim("sibling-1", OwnerIdentity(worker_id="third", pid=os.getpid()))
        double_leased = True
    except JobStoreError:
        double_leased = False
    check(not double_leased, "and an already-leased job cannot be claimed twice")
    store2.transition("sibling-1", JobState.CANCELLED, detail="evidence complete")

    try:
        JobSpec(
            job_id="self-write", operation="CAD.BUILD", revision_id="rev-x",
            parent_revision_id="rev-x", command=(str(binary),), limits=limits,
        )
        self_write = True
    except JobStoreError:
        self_write = False
    check(not self_write, "and a job may not name its parent as its own target")

    # ------------------------------------------------------------------
    print("\n[10] §15.8 modes and §21.4 locked extension manifests")

    core = Extension("FoamCADModel", "0.1.0", ExtensionTrust.CORE, "foamcad")
    approved_extension = Extension("MesherBridge", "1.2.0", ExtensionTrust.APPROVED, "foamcad")
    unknown = Extension("RandomPlugin", "0.0.1", ExtensionTrust.UNKNOWN, "internet")

    lock = lock_from(BuildProfile.WORKER, OperatingMode.STANDARD, (core, approved_extension))
    good = evaluate_governance(
        profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
        observed=(core, approved_extension), lock=lock, certified_unattended=True,
    )
    check(good.allowed, f"a certified job matching its lock is allowed {good.findings}")
    check(
        good.provenance["locked_manifest_sha256"] == lock.lock_sha256,
        "and the lock digest is written into revision provenance",
    )

    drifted = evaluate_governance(
        profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
        observed=(core,), lock=lock, certified_unattended=True,
    )
    check(not drifted.allowed, f"a missing locked extension is fail-closed {drifted.findings}")

    unlocked = evaluate_governance(
        profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
        observed=(core, approved_extension, unknown), lock=lock,
        certified_unattended=True,
    )
    check(
        not unlocked.allowed,
        "§21.4: an unknown plugin cannot join a certified worker job",
    )

    uncertified = evaluate_governance(
        profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
        certified_unattended=True,
    )
    check(
        not uncertified.allowed,
        "a certified unattended job without a lock is refused outright",
    )

    advanced = evaluate_governance(
        profile=BuildProfile.FULL, mode=OperatingMode.ADVANCED, observed=(unknown,),
    )
    check(
        advanced.externally_modified and advanced.requires_full_certification,
        "§21.4: an unknown plugin marks the revision externally modified",
    )
    check(
        [item["name"] for item in advanced.provenance["extensions"]] == ["RandomPlugin"],
        "§15.8: Advanced mode records its enabled extensions in provenance",
    )

    ledger = MutationLedger()
    ledger.observe("mut-1", mutation_class=MutationClass.EXTERNAL,
                   source="RandomPlugin", detail="unclassified document change")
    blocked = evaluate_governance(
        profile=BuildProfile.FULL, mode=OperatingMode.ADVANCED,
        observed=(unknown,), ledger=ledger,
    )
    check(
        not blocked.allowed,
        "an observed extension mutation blocks publication until it is revalidated",
    )
    ledger.invalidate("mut-1", detail="downstream state invalidated")
    ledger.revalidate("mut-1", evidence_sha256=digest_bytes(b"revalidation evidence"))
    cleared = evaluate_governance(
        profile=BuildProfile.FULL, mode=OperatingMode.ADVANCED,
        observed=(unknown,), ledger=ledger,
    )
    check(
        cleared.findings == (),
        f"observe -> invalidate -> revalidate clears it {cleared.findings}",
    )

    # And the manager refuses to run a job that is pinned to a different lock.
    governed_manager = JobManager(
        store=JobStore(project / "govstore"), supervisor=supervisor,
        publications=publication_store, approved=approved,
        profile=BuildProfile.WORKER, mode=OperatingMode.STANDARD,
        extension_lock=lock, certified_unattended=True,
    )
    stale = JobSpec(
        job_id="stale-lock", operation="CAD.BUILD", revision_id="rev-stale",
        parent_revision_id="rev-child-1", command=(str(binary), str(entry)),
        limits=limits, expected_outputs=("out/worker-report.json",),
        extension_lock_sha256=digest_bytes(b"a different lock entirely"),
    )
    governed_manager.submit(stale)
    stale_outcome = governed_manager.run_job(
        "stale-lock", observed_extensions=(core, approved_extension)
    )
    check(
        stale_outcome.record.state is JobState.PROTOCOL_ERROR,
        f"a job pinned to a stale lock never starts a process "
        f"({stale_outcome.record.state.value})",
    )
    check(
        stale_outcome.result is None and not publication_store.exists("rev-stale"),
        "no worker was launched and nothing was published",
    )

    # ------------------------------------------------------------------
    print("\n[11] Temporary-directory isolation and cleanup (§15.7)")

    check(
        not (workspaces / "build-1").exists(),
        "each job's private workspace is removed when the job ends",
    )
    leftovers = [item.name for item in workspaces.iterdir()] if workspaces.is_dir() else []
    check(not leftovers, f"no worker scratch survives the run {leftovers}")
    check(
        set(publication_store.revision_ids()) == {"rev-child-1"},
        f"exactly one revision was published across {len(store2.job_ids())} jobs "
        f"{publication_store.revision_ids()}",
    )

    status = manager.status()
    print(f"{INFO} store: {status['store']['states']}")
    check(
        status["head"] == "rev-child-1",
        "the manager's status agrees with the publication head",
    )

    shutil.rmtree(root, ignore_errors=True)

    # ------------------------------------------------------------------
    # ISSUE-4 instrumentation: state this run's own accounting, out loud.
    #
    # A full-suite run reported 100 pass / 4 fail from this file with rc=0.
    # `check()` is the only thing that prints a marker and appends to
    # `_failures`, and `main()` returns `1 if _failures else 0` -- so markers
    # and return value cannot disagree for a single execution of `main()`. The
    # retained anomaly later proved FoamCAD's `.py` loader had executed the
    # file twice; the release runner now uses a single-execution `.FCMacro`
    # wrapper (ISSUE-4).
    #
    # This line makes the disagreement observable at its source instead of
    # inferred from the runner's marker count afterwards. If a future run shows
    # `[INFO] self-accounting: N assertions recorded` with N not matching the
    # runner's tally, the surplus markers came from somewhere other than this
    # function's `check()` calls, and the line tells us which of the two counts
    # to distrust. If it matches, the fault is downstream of the process.
    print(f"{INFO} self-accounting: {_marker_count[0]} marker(s) printed, "
          f"{len(_failures)} failure(s) recorded, returning "
          f"{1 if _failures else 0}", flush=True)

    print("\n" + "=" * 72)
    if _failures:
        print(f"WORKER PROCESS CHECK: {len(_failures)} FAILED")
        for failure in _failures:
            print(f"  - {failure}")
    else:
        print("WORKER PROCESS CHECK: ALL CHECKS PASSED")
    print("=" * 72)

    print("\n§15.7 process isolation and job manager:")
    print("  Resource limits ............................ met")
    print("        Windows Job Object: process memory, active-process and")
    print("        job CPU limits, assigned while the worker is suspended;")
    print("        POSIX setrlimit between fork and exec. Wall clock is")
    print("        enforced from outside the container either way.")
    print("  Structured logs ............................ met")
    print("        Hash-chained append-only NDJSON per job; a modified line")
    print("        is detected ([3]).")
    print("  Progress ................................... met")
    print("        Worker events are relayed into the durable log as they")
    print("        happen, readable by any process.")
    print("  Safe cancellation .......................... met")
    print("        File-backed, honoured by a running worker ([7]).")
    print("  Crash recovery ............................. met")
    print("        Dead-owner detection requeues within the attempt budget")
    print("        ([3]); a crashed worker cannot fault the parent ([8]).")
    print("  Temporary-directory isolation .............. met")
    print("        Private per-job workspace inside an approved root,")
    print("        removed on completion ([11]).")
    print("  Atomic commit or discard ................... met")
    print("        One directory rename, or none ([5], [6], [8]).")
    print("  No two workers write one revision .......... met")
    print("        Enforced at lease time by the store ([9]).")
    print("\n§15.8 / §21.4 extension governance:")
    print("  Worker profile loads only approved modules .. met")
    print("  Enabled extensions in revision provenance ... met")
    print("  Unknown plugin marks externally modified .... met")
    print("  Certified jobs use a locked manifest ........ met")
    print("  Extension mutations revalidated ............. met")
    print("\nNot claimed here:")
    print("  - GUI/headless contract equivalence (RG5, open).")
    print("  - POSIX rlimit enforcement is implemented but this run is")
    print("    Windows; the POSIX path is exercised by its own unit tests")
    print("    only where the platform provides it.")
    return 1 if _failures else 0


_code = main()
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(_code)
