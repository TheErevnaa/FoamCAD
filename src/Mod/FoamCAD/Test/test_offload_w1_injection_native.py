"""PLAN-015 W1 / N9-05: injected worker, cancellation and document-lifecycle campaign for the offload path.

Every case builds its own document, facade and service, injects one fault at a named stage, and then applies one
oracle to the outcome:

* a job that did not commit changed nothing: same head, same undo count, same objects, same operand shapes;
* a job that committed made exactly one revision and one undo step, and its geometry equals a direct in-process
  recompute of the operands *as they are at commit time* (a stale commit fails here);
* no worker thread, process, staging or workspace directory is left behind (zero orphans);
* a cancelled job reports acknowledge / stop / discard times separately.

An injection is only valid when a probe saw it land in the stage it names (the worker was really inside `run`, the
result was really waiting for the commit turn, ...). A miss is recorded as invalid with its reason, never as a pass.
The record (every case: stage, fault, route, verdict, outcome, timings) is written to
`FOAMCAD_W1_EVIDENCE_DIR/offload_injection_record.json` when that variable is set.

Input route: API (OffloadService calls, in-process scripted launcher) and real supervised `FoamCADCmd` workers
(the `real_*` cases). The real timeout cases use a fixture-only entry delay before production computation.
No GUI input is involved; the live-GUI side is `offload_qualify_gui_check.py`.
"""
import ctypes
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.cad import offload_compute as compute  # noqa: E402
from foamcad.cad import offload_tasks as tasks  # noqa: E402
from foamcad.offload.service import LaunchOutcome, OffloadService  # noqa: E402
from foamcad.offload.states import JobOutcome, JobState  # noqa: E402

OPS = {
    "cut": ("CAD.BOOLEAN.CUT", {"base": "Base", "tool": "Tool"}),
    "fuse": ("CAD.BOOLEAN.FUSE", {"base": "Base", "tool": "T2"}),
    "common": ("CAD.BOOLEAN.COMMON", {"base": "Base", "tool": "T2"}),
}
POLICIES = ("revision", "inputs")
COMMITTED = (JobOutcome.COMMITTED,)
RESULTS: list = []
SEED = 20261022


def pid_alive(pid):
    if not pid:
        return False
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return code.value == 259  # STILL_ACTIVE


def wait_until(predicate, timeout=30.0, step=0.01):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(step)
    return bool(predicate())


class ScriptedLauncher:
    """In-process worker with injection hooks. `run` computes with the same `run_workspace` a worker runs."""

    def __init__(self, root):
        self.root = root
        self.gate = None
        self.script = []           # per-attempt modes, consumed in order; default "ok"
        self.started = []
        self.cleaned = []
        self.discarded = []
        self.live = 0
        self.stop_delay = 0.0      # seconds a cancelled worker takes to go away
        self.on_staging = None     # hook(job_id): runs when the service asks for the staging dir (before launch)
        self.after_compute = None  # hook(request, workspace, cancel): runs after compute, before `run` returns
        self.exception = RuntimeError
        self._lock = threading.Lock()

    def staging_dir(self, job_id):
        if self.on_staging is not None:
            self.on_staging(job_id)
        return os.path.join(self.root, "staging", job_id)

    def run(self, request, cancel):
        with self._lock:
            self.started.append(request.job_id)
            self.live += 1
            mode = self.script.pop(0) if self.script else "ok"
        try:
            if self.gate is not None:
                while not self.gate.wait(0.01):
                    if cancel.is_set():
                        time.sleep(self.stop_delay)
                        return LaunchOutcome("cancelled", "cancelled")
            if cancel.is_set() and self.stop_delay:
                time.sleep(self.stop_delay)
            if mode == "raise":
                raise self.exception("injected launcher fault")
            if mode == "crash":
                return LaunchOutcome("crashed", "worker died", returncode=-9)
            if mode == "crash_hard":
                return LaunchOutcome("crashed", "memory limit", returncode=-9, retryable=False)
            if mode == "timeout":
                return LaunchOutcome("timed_out", "wall limit")
            workspace = os.path.join(self.root, "workers", request.job_id)
            shutil.rmtree(workspace, ignore_errors=True)
            shutil.copytree(request.staging_dir, workspace)
            compute.run_workspace(workspace)
            result = os.path.join(workspace, tasks.RESULT_FILE)
            if mode in ("truncate", "worker_error", "wrong_operation", "wrong_inputs", "missing_attestation"):
                if mode == "truncate":
                    data = open(result, "rb").read()
                    open(result, "wb").write(data[: len(data) // 2])
                else:
                    payload = json.load(open(result, encoding="utf-8"))
                    if mode == "worker_error":
                        payload.update(ok=False, error="injected worker exception", error_kind="exception")
                    elif mode == "wrong_operation":
                        payload["operation"] = "Part::Common" if payload.get("operation") != "Part::Common" else "Part::Cut"
                    elif mode == "wrong_inputs":
                        digests = dict(payload.get("input_sha256") or {"Base": ""})
                        digests[sorted(digests)[0]] = "0" * 64
                        payload["input_sha256"] = digests
                    elif mode == "missing_attestation":
                        payload.pop("input_sha256", None)
                    json.dump(payload, open(result, "w", encoding="utf-8"))
            elif mode == "corrupt_shape":
                path = os.path.join(workspace, tasks.RESULT_SHAPE)
                data = bytearray(open(path, "rb").read())
                data[len(data) // 2] ^= 0xFF
                open(path, "wb").write(bytes(data))
            if self.after_compute is not None:
                self.after_compute(request, workspace, cancel)
            return LaunchOutcome("succeeded", "", workspace, 0)
        finally:
            with self._lock:
                self.live -= 1

    def cleanup(self, job_id):
        self.cleaned.append(job_id)
        shutil.rmtree(os.path.join(self.root, "workers", job_id), ignore_errors=True)
        shutil.rmtree(os.path.join(self.root, "staging", job_id), ignore_errors=True)

    def discard_workspace(self, job_id):
        self.discarded.append(job_id)
        shutil.rmtree(os.path.join(self.root, "workers", job_id), ignore_errors=True)


def real_launcher(root, wall_env=None):
    exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
    if not exe.exists():
        return None
    from Host.offload_launcher import OffloadLauncher
    return OffloadLauncher(root, exe, Path(__file__).resolve().parents[1])


class Fx:
    """One document + facade + service + launcher, with the oracle."""

    count = 0

    def __init__(self, base_root, launcher="scripted", **service_kw):
        import Part
        V = FoamApp.Vector
        Fx.count += 1
        self.name = f"W1Inj{Fx.count}"
        self.doc = FoamApp.newDocument(self.name)
        self.doc.UndoMode = 1
        self.doc.addObject("Part::Feature", "Base").Shape = Part.makeBox(100, 100, 20)
        self.doc.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(
            [Part.makeCylinder(3, 40, V(10 + 20 * i, 50, -10)) for i in range(4)])
        self.doc.addObject("Part::Feature", "T2").Shape = Part.makeBox(30, 30, 30, V(90, 90, 5))
        self.doc.addObject("Part::Feature", "Far").Shape = Part.makeBox(10, 10, 10, V(300, 0, 0))
        self.doc.recompute()
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), document=self.doc)
        register_all(self.facade)
        register_naming(self.facade)
        self.root = tempfile.mkdtemp(prefix="w1inj_", dir=base_root)
        self.posts = queue.Queue()
        self.launcher = ScriptedLauncher(self.root) if launcher == "scripted" else real_launcher(self.root)
        self.real = launcher != "scripted"
        self.service = OffloadService(self.facade, self.launcher, self.posts.put, **service_kw)
        self.jobs = []
        self.pids = []
        self.closed = False

    # -- commands -----------------------------------------------------------------
    def cmd(self, op, name="R", **extra):
        command_id, params = OPS[op]
        return Command(command_id=command_id, actor=Actor.USER, source=Source.GUI,
                       expected_revision=self.facade.head, idempotency_key=uuid4().hex,
                       params={**params, "name": name, **extra})

    def submit(self, op, name="R", priority=0, **extra):
        job = self.service.submit(self.cmd(op, name, **extra), priority=priority)
        self.jobs.append(job)
        return job

    def other_command(self):
        result = self.facade.execute(Command(
            command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER, source=Source.GUI,
            expected_revision=self.facade.head, idempotency_key=uuid4().hex,
            params={"kind": "box", "name": "Other"}))
        assert result.status.value == "COMMITTED", result.message

    # -- pumping --------------------------------------------------------------------
    def pump(self, *jobs, timeout=60):
        end = time.time() + timeout
        jobs = jobs or tuple(self.jobs)
        while not all(j.done.is_set() for j in jobs) and time.time() < end:
            self.drain(0.02)
        pending = [j.job_id for j in jobs if not j.done.is_set()]
        assert not pending, f"jobs did not finish: {pending} states {[j.state for j in jobs]}"

    def drain(self, seconds=0.0):
        end = time.time() + seconds
        while True:
            try:
                self.posts.get(timeout=max(0.001, end - time.time()) if seconds else 0.0005)()
            except queue.Empty:
                if time.time() >= end:
                    return

    def watch_pids(self, job):
        """Record every worker pid the real launcher reports for the job (background poller)."""
        def poll():
            while not job.done.is_set():
                pid = self.launcher.pids.get(job.job_id)
                if pid and pid not in self.pids:
                    self.pids.append(pid)
                time.sleep(0.005)
        thread = threading.Thread(target=poll, daemon=True)
        thread.start()
        return thread

    # -- oracle -----------------------------------------------------------------------
    def state(self):
        return {"head": str(self.facade.head), "undo": self.doc.UndoCount,
                "names": sorted(o.Name for o in self.doc.Objects),
                "sig": tasks.operand_signature(self.doc, ["Base", "Tool", "T2", "Far"])}

    def direct_volume(self, op, name_tool=None):
        _cid, params = OPS[op]
        base, tool = self.doc.getObject("Base"), self.doc.getObject(params["tool"])
        if base is None or tool is None:
            return None
        shape = {"cut": base.Shape.cut, "fuse": base.Shape.fuse, "common": base.Shape.common}[op](tool.Shape)
        return shape.Volume

    def verify(self, job, before, expect, op="cut", name="R", undo_added=0, names_added=(), names_removed=(),
               head_moves=False):
        assert job.outcome in expect, f"outcome {job.outcome} ({job.detail}) not in {[e.value for e in expect]}"
        now = self.state()
        if job.outcome in (JobOutcome.COMMITTED, JobOutcome.FELL_BACK):
            assert now["undo"] == before["undo"] + undo_added + 1, f"undo {before['undo']}+{undo_added} -> {now['undo']}"
            assert now["head"] != before["head"], "no revision was made"
            obj = self.doc.getObject(name)
            assert obj is not None and obj.Shape.isValid(), "committed result missing or invalid"
            want = self.direct_volume(op)
            assert want is not None and abs(obj.Shape.Volume - want) <= 1e-3 * max(1.0, want), (
                f"STALE COMMIT: result volume {obj.Shape.Volume} != recompute of current operands {want}")
        else:
            assert self.doc.getObject(name) is None, f"partial commit: {name} exists after {job.outcome.value}"
            names = sorted((set(before["names"]) | set(names_added)) - set(names_removed))
            assert now["names"] == names, f"objects changed: {now['names']} != {names}"
            assert now["undo"] == before["undo"] + undo_added, f"undo {before['undo']}+{undo_added} -> {now['undo']}"
            if not head_moves:
                assert now["head"] == before["head"], "revision moved without a commit"

    def orphans(self, jobs=None):
        jobs = self.jobs if jobs is None else jobs
        ids = {j.job_id for j in jobs}

        def clean():
            threads = [t for t in threading.enumerate()
                       if t.is_alive() and t.name.startswith("FoamCAD-offload-") and t.name[len("FoamCAD-offload-"):] in ids]
            return not threads and (self.real or self.launcher.live == 0)
        assert wait_until(clean, 15.0), "worker supervision thread or in-process worker still alive"
        for job in jobs:
            for folder in ("staging", "workers"):
                path = os.path.join(self.root, folder, job.job_id)
                assert wait_until(lambda p=path: not os.path.exists(p), 10.0), f"{folder} directory left for {job.job_id}"
        for pid in self.pids:
            assert wait_until(lambda p=pid: not pid_alive(p), 10.0), f"orphan worker process {pid}"

    def cancel_timings(self, job):
        keys = ("cancel_ack_s", "cancel_stop_s", "cancel_discard_s")
        missing = [k for k in keys if k not in job.timings]
        assert not missing, f"cancel timings missing: {missing} (have {sorted(job.timings)})"
        return {k: round(job.timings[k], 4) for k in keys}

    def close(self):
        gate = getattr(self.launcher, "gate", None)
        if gate is not None:
            gate.set()  # a failed case must not leave a worker thread parked for the rest of the session
        for job in self.jobs:
            if not job.done.is_set():
                try:
                    self.service.cancel(job.job_id)
                except Exception:  # noqa: BLE001
                    pass
        try:
            if self.name in FoamApp.listDocuments():
                FoamApp.closeDocument(self.name)
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(self.root, ignore_errors=True)


def run_case(stage, fault, variant, route, body, base_root, launcher="scripted", **service_kw):
    """Run one injected case; record valid / invalid (missed its stage) / failed (oracle or exception)."""
    started = time.perf_counter()
    record = {"stage": stage, "fault": fault, "variant": variant, "route": route, "seed": SEED}
    fx = None
    try:
        fx = Fx(base_root, launcher, **service_kw)
        if fx.launcher is None:
            record.update(verdict="invalid", detail="FoamCADCmd.exe not found; real worker unavailable")
        else:
            note = body(fx)
            if isinstance(note, str) and note.startswith("invalid:"):
                record.update(verdict="invalid", detail=note)
            else:
                record.update(verdict="valid", detail=note if isinstance(note, str) else "",
                              outcomes=[j.outcome.value if j.outcome else None for j in fx.jobs])
                if isinstance(note, dict):
                    record["measured"] = note
    except Exception:  # noqa: BLE001 - recorded, then the totals test fails
        record.update(verdict="failed", detail=traceback.format_exc(limit=6))
    finally:
        if fx is not None:
            fx.close()
    record["seconds"] = round(time.perf_counter() - started, 3)
    RESULTS.append(record)
    return record


@unittest.skipIf(FoamApp is None, native_reason())
class OffloadInjectionCampaign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = tempfile.mkdtemp(prefix="w1inj_root_")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def _run(self, *a, **kw):
        return run_case(*a, base_root=self.base, **kw)

    # -- cancel before launch ------------------------------------------------------------
    def test_a1_cancel_before_launch(self):
        for op in OPS:
            for policy in POLICIES:
                def body(fx, op=op):
                    before = fx.state()
                    fx.launcher.on_staging = lambda jid: fx.service.cancel(jid)
                    job = fx.submit(op)
                    fx.pump(job)
                    if job.job_id in fx.launcher.started:
                        return "invalid: the worker started before the cancel"
                    fx.verify(job, before, (JobOutcome.CANCELLED,), op)
                    fx.orphans()
                    return fx.cancel_timings(job)
                self._run("cancel_before_launch", "cancel_at_staging", f"{op}/{policy}", "api", body,
                          stale_policy=policy)

    def test_a2_cancel_queued(self):
        for op in OPS:
            for priority in (0, 5):
                def body(fx, op=op, priority=priority):
                    fx.launcher.gate = threading.Event()
                    before = fx.state()
                    first = fx.submit(op, "R1")
                    second = fx.submit(op, "R2", priority=priority)
                    if second.state is not JobState.QUEUED or not wait_until(lambda: fx.launcher.live == 1, 10):
                        return "invalid: the second job was not queued behind a running worker"
                    fx.service.cancel(second.job_id)
                    fx.launcher.gate.set()
                    fx.pump(first, second)
                    if second.job_id in fx.launcher.started:
                        return "invalid: the queued job reached a worker"
                    fx.verify(second, before, (JobOutcome.CANCELLED,), op, "R2", undo_added=1,
                              names_added=("R1",), head_moves=True)
                    assert first.outcome is JobOutcome.COMMITTED, first.detail
                    fx.verify(first, before, COMMITTED, op, "R1")
                    fx.orphans()
                    return fx.cancel_timings(second)
                self._run("cancel_before_launch", "cancel_queued", f"{op}/priority{priority}", "api", body)

    # -- cancel during compute ------------------------------------------------------------
    def test_a3_cancel_during_compute(self):
        for op in OPS:
            for policy in POLICIES:
                for slow in (0.0, 0.3):
                    def body(fx, op=op, slow=slow):
                        fx.launcher.gate = threading.Event()
                        fx.launcher.stop_delay = slow
                        before = fx.state()
                        job = fx.submit(op)
                        if not wait_until(lambda: fx.launcher.live == 1 and job.state is JobState.RUNNING, 10):
                            return "invalid: the worker never reached compute"
                        fx.service.cancel(job.job_id)
                        fx.pump(job)
                        fx.verify(job, before, (JobOutcome.CANCELLED,), op)
                        fx.orphans()
                        timings = fx.cancel_timings(job)
                        if slow:
                            assert timings["cancel_stop_s"] >= slow * 0.8, f"stop time {timings} hides the slow stop"
                        return timings
                    self._run("cancel_during_compute", "cancel", f"{op}/{policy}/stop+{slow}", "api", body,
                              stale_policy=policy)

    # -- cancel during transfer -------------------------------------------------------------
    def test_a4_cancel_during_transfer(self):
        for op in OPS:
            for policy in POLICIES:
                def body(fx, op=op):
                    before = fx.state()
                    job = fx.submit(op)
                    if not wait_until(lambda: not fx.posts.empty(), 30):
                        return "invalid: the result never reached the owner thread"
                    if job.state is JobState.FINISHED:
                        return "invalid: the job finished before the cancel"
                    fx.service.cancel(job.job_id)  # the finished worker's commit is already posted
                    fx.pump(job)
                    fx.verify(job, before, (JobOutcome.CANCELLED,), op)
                    fx.orphans()
                    return fx.cancel_timings(job)
                self._run("cancel_during_transfer", "cancel_with_commit_posted", f"{op}/{policy}", "api", body,
                          stale_policy=policy)
            def body2(fx, op=op):
                before = fx.state()
                seen = []
                def hook(request, workspace, cancel):
                    fx.service.cancel(request.job_id)  # while the workspace is being handed over
                    seen.append(True)
                fx.launcher.after_compute = hook
                job = fx.submit(op)
                fx.pump(job)
                if not seen:
                    return "invalid: the hand-over hook never ran"
                fx.verify(job, before, (JobOutcome.CANCELLED,), op)
                fx.orphans()
                return fx.cancel_timings(job)
            self._run("cancel_during_transfer", "cancel_in_handover", f"{op}", "api", body2)

    def test_a5_repeated_and_late_cancel(self):
        for op in OPS:
            def body(fx, op=op):
                fx.launcher.gate = threading.Event()
                before = fx.state()
                job = fx.submit(op)
                if not wait_until(lambda: fx.launcher.live == 1, 10):
                    return "invalid: the worker never reached compute"
                for _ in range(3):
                    fx.service.cancel(job.job_id)
                fx.pump(job)
                fx.verify(job, before, (JobOutcome.CANCELLED,), op)
                fx.service.cancel(job.job_id)  # after the end: unchanged
                assert job.outcome is JobOutcome.CANCELLED
                fx.orphans()
                return fx.cancel_timings(job)
            self._run("cancel_during_compute", "cancel_repeated", op, "api", body)

            def late(fx, op=op):
                before = fx.state()
                job = fx.submit(op)
                fx.pump(job)
                fx.service.cancel(job.job_id)  # cancel after commit is not an undo
                fx.verify(job, before, COMMITTED, op)
                fx.orphans()
            self._run("cancel_after_commit", "cancel_late", op, "api", late)

    # -- superseded previews ---------------------------------------------------------------------
    def test_b1_superseded_preview_chain(self):
        for op in OPS:
            for length in (2, 3, 4):
                def body(fx, op=op, length=length):
                    fx.launcher.gate = threading.Event()
                    before = fx.state()
                    previous = []
                    for _ in range(length - 1):
                        job = fx.submit(op)
                        if not wait_until(lambda j=job: j.state is JobState.RUNNING and fx.launcher.live >= 1, 10):
                            return "invalid: a preview never reached compute"
                        fx.service.cancel(job.job_id)
                        fx.pump(job)
                        previous.append(job)
                    last = fx.submit(op)
                    fx.launcher.gate.set()
                    fx.pump(last)
                    for job in previous:
                        assert job.outcome is JobOutcome.CANCELLED, f"superseded preview ended {job.outcome}"
                    fx.verify(last, before, COMMITTED, op)
                    fx.orphans()
                self._run("superseded_preview", "cancel_and_resubmit", f"{op}/chain{length}", "api", body)

    def test_b2_superseded_by_other_edit(self):
        for op in OPS:
            def body(fx, op=op):
                fx.launcher.gate = threading.Event()
                before = fx.state()
                job = fx.submit(op)
                if not wait_until(lambda: fx.launcher.live == 1, 10):
                    return "invalid: the worker never reached compute"
                fx.other_command()
                fx.launcher.gate.set()
                fx.pump(job)
                fx.verify(job, before, (JobOutcome.STALE_REVISION,), op, undo_added=1, names_added=("Other",),
                          head_moves=True)
                fx.orphans()
            self._run("superseded_preview", "facade_edit_during_compute", op, "api", body)

    # -- worker faults ---------------------------------------------------------------------------------
    def test_c_worker_exception_and_bad_results(self):
        for exception in (RuntimeError, OSError, ValueError):
            for op in ("cut", "fuse"):
                def body(fx, op=op, exception=exception):
                    fx.launcher.exception = exception
                    fx.launcher.script = ["raise"]
                    before = fx.state()
                    job = fx.submit(op)
                    fx.pump(job)
                    assert "launcher error" in job.detail, job.detail
                    fx.verify(job, before, (JobOutcome.FAILED,), op)
                    fx.orphans()
                self._run("worker_exception", f"launcher_raises_{exception.__name__}", op, "api", body)
        for op in OPS:
            for mode, expect, text in (("worker_error", (JobOutcome.FAILED,), "injected worker exception"),
                                       ("truncate", (JobOutcome.FAILED,), "unreadable"),
                                       ("corrupt_shape", (JobOutcome.COMMAND_REFUSED, JobOutcome.FAILED),
                                        "attestation")):
                def body(fx, op=op, mode=mode, expect=expect, text=text):
                    fx.launcher.script = [mode]
                    before = fx.state()
                    job = fx.submit(op)
                    fx.pump(job)
                    assert text in job.detail, f"detail {job.detail!r} lacks {text!r}"
                    fx.verify(job, before, expect, op)
                    fx.orphans()
                self._run("worker_result", mode, op, "api", body)

    def test_d_worker_death_and_timeout(self):
        for op in OPS:
            def once(fx, op=op):
                fx.launcher.script = ["crash"]
                before = fx.state()
                job = fx.submit(op)
                fx.pump(job)
                assert job.attempts == 2, f"attempts {job.attempts}"
                fx.verify(job, before, COMMITTED, op)
                fx.orphans()
            self._run("worker_death", "crash_then_retry_ok", op, "api", once)

            def repeated(fx, op=op):
                fx.launcher.script = ["crash", "crash"]
                before = fx.state()
                job = fx.submit(op)
                fx.pump(job)
                assert job.attempts == 2
                fx.verify(job, before, (JobOutcome.CRASHED,), op)
                fx.orphans()
            self._run("worker_death", "crash_repeated", op, "api", repeated)

            def hard(fx, op=op):
                fx.launcher.script = ["crash_hard", "ok"]
                before = fx.state()
                job = fx.submit(op)
                fx.pump(job)
                assert job.attempts == 1
                fx.verify(job, before, (JobOutcome.CRASHED,), op)
                fx.orphans()
            self._run("worker_death", "resource_limit_no_retry", op, "api", hard)

            def timeout(fx, op=op):
                fx.launcher.script = ["timeout"]
                before = fx.state()
                job = fx.submit(op)
                fx.pump(job)
                fx.verify(job, before, (JobOutcome.TIMED_OUT,), op)
                fx.orphans()
            self._run("worker_timeout", "wall_limit", op, "api", timeout)

    # -- active document switch --------------------------------------------------------------------
    def test_e_active_document_switch(self):
        for op in OPS:
            for policy in POLICIES:
                def body(fx, op=op):
                    other = FoamApp.newDocument(fx.name + "Other")
                    try:
                        other.addObject("Part::Feature", "Mine")
                        fx.launcher.gate = threading.Event()
                        before = fx.state()
                        other_before = sorted(o.Name for o in other.Objects), other.UndoCount
                        active_at_commit = []
                        job = fx.submit(op)
                        if not wait_until(lambda: fx.launcher.live == 1, 10):
                            return "invalid: the worker never reached compute"
                        FoamApp.setActiveDocument(other.Name)
                        fx.launcher.after_compute = lambda r, w, c: active_at_commit.append(
                            FoamApp.ActiveDocument.Name if FoamApp.ActiveDocument else None)
                        fx.launcher.gate.set()
                        fx.pump(job)
                        if active_at_commit != [other.Name]:
                            return f"invalid: the other document was not active at commit ({active_at_commit})"
                        fx.verify(job, before, COMMITTED, op)
                        assert (sorted(o.Name for o in other.Objects), other.UndoCount) == other_before, \
                            "the commit leaked into the active (other) document"
                        fx.orphans()
                    finally:
                        FoamApp.closeDocument(other.Name)
                self._run("document_switch", "activate_other_document", f"{op}/{policy}", "api", body,
                          stale_policy=policy)

    # -- source edit --------------------------------------------------------------------------------
    def test_f_source_edit(self):
        import Part
        V = FoamApp.Vector
        edits = {
            "move_base": (lambda d, t: (setattr(d.getObject("Base").Placement, "Base", V(1, 0, 0)), d.recompute()),
                          (JobOutcome.STALE_INPUT,)),
            "replace_base_shape": (lambda d, t: setattr(d.getObject("Base"), "Shape", Part.makeBox(110, 100, 20)),
                                   (JobOutcome.STALE_INPUT,)),
            "replace_tool_shape": (lambda d, t: setattr(d.getObject(t), "Shape", Part.makeCylinder(4, 40, V(50, 50, -10))),
                                   (JobOutcome.STALE_INPUT,)),
            "delete_tool": (lambda d, t: d.removeObject(t), (JobOutcome.STALE_INPUT,)),
            "touch_recompute": (lambda d, t: (d.getObject("Base").touch(), d.recompute()),
                                (JobOutcome.COMMITTED, JobOutcome.STALE_INPUT)),
            "edit_unrelated_object": (lambda d, t: setattr(d.getObject("Far"), "Placement", FoamApp.Placement(V(5, 5, 5), FoamApp.Rotation())),
                                      (JobOutcome.COMMITTED,)),
            "add_unrelated_object": (lambda d, t: d.addObject("Part::Feature", "Extra"), (JobOutcome.COMMITTED,)),
        }
        matrix = [(op, "cut", p, e) for op in ("cut",) for p in POLICIES for e in edits]
        matrix += [("fuse", "fuse", "revision", "move_base"), ("fuse", "fuse", "inputs", "replace_tool_shape"),
                   ("common", "common", "revision", "move_base"), ("common", "common", "inputs", "replace_tool_shape")]
        for op, _o, policy, edit in matrix:
            def body(fx, op=op, edit=edit):
                fx.launcher.gate = threading.Event()
                before = fx.state()
                job = fx.submit(op)
                if not wait_until(lambda: fx.launcher.live == 1, 10):
                    return "invalid: the worker never reached compute"
                action, expect = edits[edit]
                tool = OPS[op][1]["tool"]
                action(fx.doc, tool)
                fx.launcher.gate.set()
                fx.pump(job)
                names_added = {"add_unrelated_object": ("Extra",)}.get(edit, ())
                names_removed = (tool,) if edit == "delete_tool" else ()
                before_sig_note = fx.state()
                assert job.outcome in expect, f"{job.outcome} ({job.detail})"
                if job.outcome in COMMITTED:
                    fx.verify(job, before, COMMITTED, op, names_added=names_added)
                else:
                    fx.verify(job, before, expect, op, names_added=names_added, names_removed=names_removed)
                fx.orphans()
            self._run("source_edit", edit, f"{op}/{policy}", "api", body, stale_policy=policy)

    # -- document close ------------------------------------------------------------------------------------
    def test_g_document_close(self):
        for op in OPS:
            for policy in POLICIES:
                def during(fx, op=op):
                    fx.launcher.gate = threading.Event()
                    job = fx.submit(op)
                    if not wait_until(lambda: fx.launcher.live == 1, 10):
                        return "invalid: the worker never reached compute"
                    FoamApp.closeDocument(fx.name)
                    fx.launcher.gate.set()
                    fx.pump(job)
                    assert job.outcome is JobOutcome.DOCUMENT_GONE, f"{job.outcome} {job.detail}"
                    assert fx.name not in FoamApp.listDocuments(), "the document came back"
                    fx.orphans()
                self._run("document_close", "close_during_compute", f"{op}/{policy}", "api", during,
                          stale_policy=policy)
            def transfer(fx, op=op):
                job = fx.submit(op)
                if not wait_until(lambda: not fx.posts.empty(), 30):
                    return "invalid: the result never reached the owner thread"
                FoamApp.closeDocument(fx.name)
                fx.pump(job)
                assert job.outcome is JobOutcome.DOCUMENT_GONE, f"{job.outcome} {job.detail}"
                assert fx.name not in FoamApp.listDocuments()
                fx.orphans()
            self._run("document_close", "close_with_commit_posted", op, "api", transfer)

        for op in ("cut", "fuse"):
            def queued(fx, op=op):
                fx.launcher.gate = threading.Event()
                first, second = fx.submit(op, "R1"), fx.submit(op, "R2")
                if second.state is not JobState.QUEUED or not wait_until(lambda: fx.launcher.live == 1, 10):
                    return "invalid: no queued job behind a running worker"
                FoamApp.closeDocument(fx.name)
                fx.launcher.gate.set()
                fx.pump(first, second)
                for job in (first, second):
                    assert job.outcome in (JobOutcome.DOCUMENT_GONE, JobOutcome.FAILED, JobOutcome.CANCELLED), \
                        f"{job.outcome} {job.detail}"
                    assert job.outcome is not JobOutcome.COMMITTED
                fx.orphans()
            self._run("document_close", "close_with_queued_job", op, "api", queued)

        def reopened(fx):
            fx.launcher.gate = threading.Event()
            job = fx.submit("cut")
            if not wait_until(lambda: fx.launcher.live == 1, 10):
                return "invalid: the worker never reached compute"
            FoamApp.closeDocument(fx.name)
            replacement = FoamApp.newDocument(fx.name)  # same name, a different document
            try:
                replacement.addObject("Part::Feature", "Base").Shape = __import__("Part").makeBox(1, 1, 1)
                replacement.UndoMode = 1
                fx.launcher.gate.set()
                fx.pump(job)
                assert job.outcome is JobOutcome.DOCUMENT_GONE, f"{job.outcome} {job.detail}"
                assert replacement.getObject("R") is None and replacement.UndoCount == 0, "wrong-document commit"
                fx.orphans()
            finally:
                if fx.name in FoamApp.listDocuments():
                    FoamApp.closeDocument(fx.name)
        self._run("document_close", "close_and_reopen_same_name", "cut", "api", reopened)

    # -- application close ---------------------------------------------------------------------------------------
    def test_h_application_close(self):
        for op in OPS:
            def running_and_queued(fx, op=op):
                fx.launcher.gate = threading.Event()
                fx.launcher.stop_delay = 0.1
                before = fx.state()
                first, second = fx.submit(op, "R1"), fx.submit(op, "R2")
                if second.state is not JobState.QUEUED or not wait_until(lambda: fx.launcher.live == 1, 10):
                    return "invalid: no queued job behind a running worker"
                box = dict(fx.service.shutdown(timeout=20.0))  # on the owner thread, as aboutToQuit does
                fx.drain(0.3)  # late posts from the supervision threads must be harmless
                assert first.done.is_set() and second.done.is_set(), "shutdown left a job unfinished"
                for job in (first, second):
                    assert job.outcome is JobOutcome.CANCELLED, f"{job.outcome} {job.detail}"
                fx.verify(first, before, (JobOutcome.CANCELLED,), op, "R1")
                fx.verify(second, before, (JobOutcome.CANCELLED,), op, "R2")
                fx.orphans()
                assert box.get("cancelled") == 2, box
                return {k: box[k] for k in sorted(box)}
            self._run("application_close", "shutdown_running_and_queued", op, "api", running_and_queued)

    # -- signatures ------------------------------------------------------------------------------------------------------
    def test_i_signature_validation(self):
        for op in OPS:
            for mode in ("wrong_operation", "wrong_inputs"):
                def body(fx, op=op, mode=mode):
                    fx.launcher.script = [mode]
                    before = fx.state()
                    job = fx.submit(op)
                    fx.pump(job)
                    fx.verify(job, before, (JobOutcome.FAILED,), op)
                    assert "attest" in job.detail or "signature" in job.detail, job.detail
                    fx.orphans()
                self._run("signature", mode, op, "api", body)
        def missing(fx):
            fx.launcher.script = ["missing_attestation"]
            before = fx.state()
            job = fx.submit("cut")
            fx.pump(job)
            fx.verify(job, before, (JobOutcome.FAILED,), "cut")
            fx.orphans()
        self._run("signature", "missing_attestation", "cut", "api", missing)

    # -- semantic maps ------------------------------------------------------------------------------------------------
    def test_j_semantic_maps_across_transfer(self):
        for op in OPS:
            def body(fx, op=op):
                def make_region(f):
                    # Face6 is the top the cut tools pierce; Face2 is the end the T2 box overlaps (fuse/common)
                    for region_name, face in (("TopFace", "Base.Face6"), ("EndFace", "Base.Face2")):
                        result = f.facade.execute(Command(
                            command_id="SEM.SURFACE.CREATE", actor=Actor.USER, source=Source.GUI,
                            expected_revision=f.facade.head, idempotency_key=uuid4().hex,
                            params={"name": region_name, "members": [face]}))
                        assert result.status.value in ("COMMITTED", "REQUIRES_REVIEW"), result.message

                def describe(f, result):
                    head = f.facade.head
                    table = f.facade._regions
                    rows = {}
                    for sem_id, region in table.regions.items():
                        membership = table.memberships.get((sem_id, head))
                        rows[region.display_name] = (
                            sorted(str(m).split("#")[-1] for m in (membership.members if membership else [])),
                            membership.status.value if membership else None)
                    impacts = sorted(i.effect for i in result.semantic_impacts)
                    return rows, impacts, result.status.value

                make_region(fx)
                ref = Fx(self.base, "scripted")
                try:
                    make_region(ref)
                    reference = ref.facade.execute(ref.cmd(op))
                    job = fx.submit(op)
                    fx.pump(job)
                    assert job.outcome is JobOutcome.COMMITTED, f"{job.outcome} {job.detail}"
                    got, want = describe(fx, job.result), describe(ref, reference)
                    if got == want:
                        return ("semantic memberships, statuses and impacts equal the in-process command's: "
                                + json.dumps(got, default=str))
                    flagged = any(status not in ("current", None) for _m, status in got[0].values()) \
                        or got[2] == "REQUIRES_REVIEW" or any(e in ("unmapped", "review_required") for e in got[1])
                    assert flagged, f"semantic result differs and is not marked ambiguous: {got} vs {want}"
                    return f"differs from in-process but marked ambiguous/review: {got} vs {want}"
                finally:
                    ref.close()
            self._run("semantic_maps", "region_across_transfer", op, "api", body)

    # -- real supervised workers ----------------------------------------------------------------------------------------
    def test_r1_real_cancel_during_compute(self):
        for op in OPS:
            def body(fx, op=op):
                before = fx.state()
                job = fx.submit(op)
                poller = fx.watch_pids(job)
                if not wait_until(lambda: job.job_id in fx.launcher.pids, 30):
                    return "invalid: the real worker never started"
                fx.service.cancel(job.job_id)
                fx.pump(job, timeout=60)
                poller.join(5)
                if job.outcome is not JobOutcome.CANCELLED:
                    return f"invalid: the job ended {job.outcome} before the cancel took effect"
                fx.verify(job, before, (JobOutcome.CANCELLED,), op)
                fx.orphans()
                return fx.cancel_timings(job)
            self._run("cancel_during_compute", "cancel", op, "real worker", body, launcher="real")

    def test_r2_real_worker_death(self):
        def kill(pid):
            """Terminate exactly this worker process (a pid this test's launcher started), by handle."""
            kernel = ctypes.windll.kernel32
            handle = kernel.OpenProcess(0x0001 | 0x1000, False, int(pid))  # TERMINATE | QUERY_LIMITED_INFORMATION
            if not handle:
                kill.last = ("open-failed", ctypes.GetLastError())
                return 1
            try:
                ok = kernel.TerminateProcess(handle, 1)
                code = ctypes.c_ulong()
                kernel.GetExitCodeProcess(handle, ctypes.byref(code))
                kill.last = (ok, code.value)
                return 0 if ok else 2
            finally:
                kernel.CloseHandle(handle)

        for allowed, expect, label in ((1, COMMITTED, "killed_once_retry_commits"),
                                       (2, (JobOutcome.CRASHED,), "killed_every_attempt")):
            def body(fx, allowed=allowed, expect=expect):
                before = fx.state()
                job = fx.submit("cut")
                killed, missed = [], []

                def killer():
                    while not job.done.is_set() and len(killed) + len(missed) < allowed:
                        pid = fx.launcher.pids.get(job.job_id)
                        if pid and pid not in killed and pid not in missed and pid_alive(pid):
                            time.sleep(0.1)  # let the worker get past process start-up
                            code = kill(pid) if pid_alive(pid) else "dead-before-kill"
                            fx.pids.append(pid)
                            (killed if code == 0 else missed).append(pid)
                        time.sleep(0.005)
                thread = threading.Thread(target=killer, daemon=True)
                thread.start()
                fx.pump(job, timeout=180)
                thread.join(5)
                if len(killed) < allowed:
                    return (f"invalid: only {len(killed)} of {allowed} real worker deaths took effect "
                            f"({len(missed)} missed; last taskkill {getattr(kill, 'last', None)})")
                earlier = job.worker.get("earlier_attempts", [])
                if expect == COMMITTED and (job.attempts != 2 or len(earlier) != 1):
                    return f"invalid: the death was not seen by the service (attempts {job.attempts}, earlier {earlier})"
                fx.verify(job, before, expect, "cut")
                fx.orphans()
                return {"killed": len(killed), "attempts": job.attempts, "earlier_attempts": earlier,
                        "detail": job.detail[:120]}
            self._run("worker_death", label, "cut", "real worker", body, launcher="real", max_attempts=2)

    def test_r3_real_worker_timeout(self):
        """BUG-4096: the wall limit counts from the worker's launch, so a fixed 0.5 s limit also timed a loaded
        machine's FoamCADCmd start-up: the child never reached the injected delay ("invalid") although the
        supervisor did its job. The limit is now set from a calibration job in the same fixture (launch to entry,
        times 3, at least 0.5 s; the injected delay 4 times the limit), and a miss is classified: a kill at or after
        the limit with the child still starting is machine load (skipped with the numbers); a kill before the limit
        is a product failure."""
        if os.name != 'nt':
            self.skipTest('the supervised FoamCADCmd.exe timeout injection requires Windows')
        load = []
        for op in ("cut", "fuse"):
            def body(fx, op=op):
                # A warm healthy production task can finish inside 0.5 s. Inject
                # a delay in a fixture-only entry instead of expecting healthy
                # computation to time out or suspending arbitrary Win32 code.
                # The real executable, supervisor and service are unchanged.
                module = Path(fx.root) / "timeout-module"
                entry = module / "Host" / "offload_entry.py"
                entry.parent.mkdir(parents=True)
                entry.write_text(
                    "import json, os, time\n"
                    "from pathlib import Path\n"
                    "delay = float(os.environ['FOAMCAD_W1_TIMEOUT_DELAY'])\n"
                    "probe = {'pid': os.getpid(), 'job_id': os.environ['FOAMCAD_JOB_ID'], "
                    "'variant': os.environ['FOAMCAD_W1_TIMEOUT_VARIANT'], "
                    "'entered_ns': time.monotonic_ns(), 'injected_delay_s': delay}\n"
                    "Path(os.environ['FOAMCAD_W1_TIMEOUT_MARKER']).write_text("
                    "json.dumps(probe), encoding='utf-8')\n"
                    "if not delay:\n"
                    "    os._exit(0)  # calibration: launch-to-entry time only\n"
                    "time.sleep(delay)\n"
                    "raise RuntimeError('injected delay survived the wall limit')\n",
                    encoding="utf-8")
                fx.launcher.module_path = module

                def launch(delay, marker, wall):
                    fx.service.wall_seconds = wall
                    fx.launcher.worker_env.update(FOAMCAD_W1_TIMEOUT_MARKER=str(marker),
                                                  FOAMCAD_W1_TIMEOUT_VARIANT=op, FOAMCAD_W1_TIMEOUT_DELAY=repr(delay))
                    submitted = time.monotonic_ns()
                    job = fx.submit(op)
                    watcher = fx.watch_pids(job)
                    fx.pump(job, timeout=120 + 2 * max(delay, wall))
                    watcher.join(1.0)
                    probe = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else None
                    return job, watcher, probe, submitted

                before = fx.state()
                calibration, _w, probe, submitted = launch(0.0, Path(fx.root) / "calibration-entry.json", 120.0)
                if probe is None:
                    return "invalid: the calibration worker never reached its entry (%s: %s)" % (
                        calibration.outcome, calibration.detail[:160])
                startup = (probe["entered_ns"] - submitted) / 1e9
                fx.verify(calibration, before, (JobOutcome.FAILED, JobOutcome.CRASHED), op)
                wall = round(max(0.5, 3.0 * startup), 3)
                delay = round(max(5.0, 4.0 * wall), 3)
                before = fx.state()
                job, watcher, probe, _submitted = launch(delay, Path(fx.root) / "timeout-entry.json", wall)
                killed_after = (job.worker or {}).get("host_launch_wall_s")
                numbers = {"calibration_startup_s": round(startup, 3), "wall_limit_s": wall, "injected_delay_s": delay,
                           "killed_after_s": None if killed_after is None else round(killed_after, 3)}
                if probe is None:
                    assert job.outcome is JobOutcome.TIMED_OUT, f"outcome {job.outcome} ({job.detail}) {numbers}"
                    assert killed_after is not None and killed_after >= 0.95 * wall, (
                        f"the worker was ended before its wall limit: {numbers}")
                    fx.orphans()
                    load.append(f"{op}: {numbers}")
                    return "invalid: machine load: the child was still starting at its wall limit %s" % numbers
                if (probe.get("job_id") != job.job_id or probe.get("variant") != op
                        or probe.get("pid") not in fx.pids or probe.get("injected_delay_s") != delay):
                    return "invalid: injected entry marker did not match this supervised worker: %s" % probe
                assert not watcher.is_alive(), "worker PID watcher did not stop"
                fx.verify(job, before, (JobOutcome.TIMED_OUT,), op)
                assert fx.state() == before, "timed-out worker changed model/head/undo/operand signatures"
                fx.orphans()
                return {"entry_route": "fixture-only delay before production computation", "entry_marker": probe,
                        "outcome": job.outcome.value, **numbers}
            record = self._run("worker_timeout", "delayed_test_entry_calibrated_wall_limit", op,
                               "real supervised FoamCADCmd / fixture-only entry delay", body,
                               launcher="real", wall_seconds=0.5)
            if not record["detail"].startswith("invalid: machine load"):
                self.assertEqual(record["verdict"], "valid", record)
        if load:
            self.skipTest("machine load, not the product (the supervisor waited the full limit): " + "; ".join(load))

    def test_r4_real_lifecycle(self):
        def close_doc(fx):
            job = fx.submit("cut")
            fx.watch_pids(job)
            if not wait_until(lambda: job.job_id in fx.launcher.pids, 30):
                return "invalid: the real worker never started"
            FoamApp.closeDocument(fx.name)
            fx.pump(job, timeout=120)
            assert job.outcome in (JobOutcome.DOCUMENT_GONE, JobOutcome.CANCELLED), f"{job.outcome} {job.detail}"
            fx.orphans()
        self._run("document_close", "close_during_compute", "cut", "real worker", close_doc, launcher="real")

        def shutdown(fx):
            before = fx.state()
            job = fx.submit("cut")
            fx.watch_pids(job)
            if not wait_until(lambda: job.job_id in fx.launcher.pids, 30):
                return "invalid: the real worker never started"
            box = dict(fx.service.shutdown(timeout=60.0))
            fx.drain(0.3)
            assert job.done.is_set(), "shutdown left the job unfinished"
            fx.verify(job, before, (JobOutcome.CANCELLED,), "cut")
            fx.orphans()
            return {k: box[k] for k in sorted(box)}
        self._run("application_close", "shutdown_during_compute", "cut", "real worker", shutdown, launcher="real")

        def edit(fx):
            import Part
            before = fx.state()
            job = fx.submit("cut")
            fx.watch_pids(job)
            if not wait_until(lambda: job.job_id in fx.launcher.pids, 30):
                return "invalid: the real worker never started"
            fx.doc.getObject("Base").Shape = Part.makeBox(120, 100, 20)
            fx.pump(job, timeout=120)
            fx.verify(job, before, (JobOutcome.STALE_INPUT,), "cut")
            fx.orphans()
        self._run("source_edit", "replace_base_shape", "cut", "real worker", edit, launcher="real")

        def superseded(fx):
            before = fx.state()
            first = fx.submit("cut")
            fx.watch_pids(first)
            if not wait_until(lambda: first.job_id in fx.launcher.pids, 30):
                return "invalid: the real worker never started"
            fx.service.cancel(first.job_id)
            fx.pump(first, timeout=60)
            second = fx.submit("cut")
            fx.pump(second, timeout=120)
            assert first.outcome is JobOutcome.CANCELLED
            fx.verify(second, before, COMMITTED, "cut")
            fx.orphans()
        self._run("superseded_preview", "cancel_and_resubmit", "cut", "real worker", superseded, launcher="real")

    # -- totals (named to run last) -------------------------------------------------------------------------------------------
    def test_zzz_totals(self):
        valid = [r for r in RESULTS if r["verdict"] == "valid"]
        invalid = [r for r in RESULTS if r["verdict"] == "invalid"]
        failed = [r for r in RESULTS if r["verdict"] == "failed"]
        record = {"format": "foamcad.offload-injection-record", "seed": SEED,
                  "route": "API (scripted in-process launcher) + real supervised FoamCADCmd workers; no GUI input",
                  "totals": {"valid": len(valid), "invalid": len(invalid), "failed": len(failed), "all": len(RESULTS)},
                  "by_stage": {}, "cases": RESULTS}
        for r in RESULTS:
            stage = record["by_stage"].setdefault(r["stage"], {"valid": 0, "invalid": 0, "failed": 0})
            stage[r["verdict"]] += 1
        print("OFFLOAD INJECTION TOTALS", json.dumps(record["totals"]), flush=True)
        for r in failed:
            print("OFFLOAD INJECTION FAILED %s/%s/%s: %s" % (r["stage"], r["fault"], r["variant"],
                                                              r["detail"].strip().splitlines()[-1]), flush=True)
        for r in invalid:
            print("OFFLOAD INJECTION INVALID %s/%s/%s: %s" % (r["stage"], r["fault"], r["variant"], r["detail"]),
                  flush=True)
        directory = os.environ.get("FOAMCAD_W1_EVIDENCE_DIR")
        if directory:
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, "offload_injection_record.json"), "w", encoding="utf-8") as handle:
                json.dump(record, handle, indent=1)
        self.assertEqual(failed, [], f"{len(failed)} injected cases failed their oracle")
        self.assertGreaterEqual(len(valid), 100, "fewer than 100 valid injections")


if __name__ == "__main__":
    unittest.main()
