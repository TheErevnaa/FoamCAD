# SPDX-License-Identifier: LGPL-2.1-or-later
"""The script a contained ``FoamCADCmd`` runs (§15.7, §3.12, §21.1).

This is the *inside* of process isolation. The supervisor never sends this
program code: it sends a workspace containing ``job.json``, and ``job.json``
contains command identifiers and parameters. §21.1's "do not expose
unrestricted Python in production automation" is satisfied structurally -- a
job file has nowhere to put a Python string, because every step is looked up
in the capability registry and dispatched through the Facade. A job that
wanted to run arbitrary code would have to change this file, which is inside
the signed distribution, not inside the request.

The worker's product is a directory, not a document handle. It writes
everything it wants published into ``out/``, and only the supervisor's parent
decides whether ``out/`` becomes a revision (§3.12). If this process dies at
any point -- an OCCT fault, the job object's memory ceiling, a cancellation --
``out/`` is simply never promoted, and the parent revision is untouched
because nothing here can reach it: the publication store is not in this
process's approved roots and its path is never passed in.

Run:  FoamCADCmd Host/worker_entry.py     (cwd = the private workspace)
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

JOB_FILE = "job.json"
OUTPUT_DIRECTORY = "out"
PROGRESS_FILE = "progress.json"

EXIT_OK = 0
EXIT_BAD_REQUEST = 2
EXIT_STEP_FAILED = 3
EXIT_INTERNAL = 4


class WorkerEntryError(RuntimeError):
    """The job file is unusable, or the worker cannot honour it."""


# ---------------------------------------------------------------------------
# request decoding
# ---------------------------------------------------------------------------


def _decode(value):
    """Turn JSON into Facade parameters, with quantities marked explicitly.

    ``{"__quantity__": [1000.0, "mm"]}`` becomes ``Quantity(1000.0, "mm")``.
    Nothing else in a job file is interpreted, so there is no reachable path
    from request data to code.
    """
    from foamcad.facade import Quantity  # noqa: PLC0415

    if isinstance(value, dict):
        if set(value) == {"__quantity__"}:
            magnitude, unit = value["__quantity__"]
            return Quantity(float(magnitude), str(unit))
        return {key: _decode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_decode(item) for item in value]
    return value


def report_progress(workspace: Path, fraction: float, message: str) -> None:
    """Tell the supervisor how far along this job is (§15.7 "Progress").

    The channel is a file in the workspace rather than a line on stdout,
    because stdout is captured as an opaque bounded log and parsing it would
    mean trusting worker output to describe worker state. Written through a
    temporary and ``os.replace`` so the supervisor, which polls, never reads a
    half-written record.

    Progress is evidence, not work. Every failure here is swallowed: a worker
    that cannot say how far along it is has still done the job it was given,
    and turning that into a job failure would be absurd.
    """
    try:
        payload = json.dumps(
            {"fraction": round(float(fraction), 4), "message": str(message)[:512]}
        )
        temporary = workspace / f".{PROGRESS_FILE}.tmp"
        temporary.write_text(payload, encoding="utf-8", newline="\n")
        os.replace(temporary, workspace / PROGRESS_FILE)
    except Exception:  # noqa: BLE001 - progress is never load-bearing
        pass


def read_job(workspace: Path) -> dict:
    path = workspace / JOB_FILE
    if not path.is_file():
        raise WorkerEntryError(f"no {JOB_FILE} in the workspace {workspace}")
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise WorkerEntryError(f"unreadable {JOB_FILE}: {exc}") from exc
    if not isinstance(body, dict) or body.get("format") != "foamcad.worker-entry-job":
        raise WorkerEntryError("job file is not a foamcad.worker-entry-job")
    if int(body.get("version", 0)) != 1:
        raise WorkerEntryError("unsupported worker job version")
    if not isinstance(body.get("steps"), list) or not body["steps"]:
        raise WorkerEntryError("worker job has no steps")
    for step in body["steps"]:
        if not isinstance(step, dict) or "command_id" not in step:
            raise WorkerEntryError("every step needs a command_id")
        if not isinstance(step.get("params", {}), dict):
            raise WorkerEntryError("step params must be an object")
    return body


# ---------------------------------------------------------------------------
# deliberate faults, for containment evidence only
# ---------------------------------------------------------------------------


def _inject_fault(kind: str) -> None:
    """Fail in a specific, real way so containment can be *measured*.

    Gated behind ``FOAMCAD_WORKER_FAULT_INJECTION=1`` so a job file alone can
    never reach it: a request that could ask the worker to crash would be an
    availability bug, and a request that could ask it to allocate without
    bound would be a denial-of-service one. The supervisor's own tests set the
    variable; production never does.
    """
    if os.environ.get("FOAMCAD_WORKER_FAULT_INJECTION") != "1":
        raise WorkerEntryError(
            "fault injection is not enabled in this environment"
        )
    if kind == "segv":
        # A genuine null dereference. Worth having as its own fault because
        # of what it demonstrates: FoamCAD/OCCT install a structured-exception
        # translator, so an access violation inside a FoamCAD process becomes
        # a catchable ``Standard_Failure`` ("Illegal storage access") and the
        # process does NOT die. A supervisor that treated "segfault" and
        # "process gone" as the same event would be wrong about this runtime.
        import faulthandler  # noqa: PLC0415

        sys.stdout.flush()
        faulthandler._sigsegv()  # noqa: SLF001
        raise WorkerEntryError("the access violation was translated, not fatal")
    if kind == "crash":
        # Abrupt, unhandleable death of the worker process: no unwinding, no
        # atexit, no flush, no SEH translator. Strictly harsher than a
        # segfault in this runtime (see ``segv`` above), and the exact thing
        # §15.7's crash containment has to survive.
        sys.stdout.flush()
        if os.name == "nt":
            import ctypes  # noqa: PLC0415

            kernel32 = ctypes.WinDLL("kernel32")
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel32.TerminateProcess(kernel32.GetCurrentProcess(), 0xDEAD)
        else:  # pragma: no cover - POSIX branch
            import signal  # noqa: PLC0415

            os.kill(os.getpid(), signal.SIGKILL)
        raise WorkerEntryError("the worker refused to die")
    if kind == "spin":
        while True:
            pass
    if kind == "memory":
        blocks = []
        while True:
            blocks.append(bytearray(32 * 1024 * 1024))
    if kind == "spawn":
        import subprocess  # noqa: PLC0415

        subprocess.run([sys.executable, "-c", "pass"], check=True, timeout=30)
        return
    raise WorkerEntryError(f"unknown fault {kind!r}")


# ---------------------------------------------------------------------------
# geometry evidence
# ---------------------------------------------------------------------------


def geometry_summary(document) -> list:
    """Exact values a reader can re-derive: volume, area, bounding box."""
    summary = []
    for obj in document.Objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or not getattr(shape, "isValid", lambda: False)():
            continue
        box = shape.BoundBox
        summary.append({
            "name": obj.Name,
            "type": obj.TypeId,
            "volume_mm3": round(float(shape.Volume), 6),
            "area_mm2": round(float(shape.Area), 6),
            "solids": len(shape.Solids),
            "faces": len(shape.Faces),
            "edges": len(shape.Edges),
            "bound_box_mm": [
                round(float(box.XMin), 6), round(float(box.YMin), 6),
                round(float(box.ZMin), 6), round(float(box.XLength), 6),
                round(float(box.YLength), 6), round(float(box.ZLength), 6),
            ],
        })
    return sorted(summary, key=lambda item: item["name"])


# ---------------------------------------------------------------------------
# execution
# ---------------------------------------------------------------------------


def execute(workspace: Path, job: dict) -> tuple[int, dict]:
    import FoamApp  # noqa: PLC0415

    from foamcad.agent import JobManager as AgentJobManager, JobStep  # noqa: PLC0415
    from foamcad.capability import CapabilityRegistry  # noqa: PLC0415
    from foamcad.facade import Actor, Facade, Source  # noqa: PLC0415
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: PLC0415
    from foamcad.semantic import RegionTable  # noqa: PLC0415

    output = workspace / OUTPUT_DIRECTORY
    output.mkdir(parents=True, exist_ok=True)
    report_progress(workspace, 0.05, "opening the document")

    name = str(job.get("document", "worker"))
    source = job.get("input_document")
    if source:
        relative = str(source).replace("\\", "/")
        if relative.startswith("/") or ".." in relative.split("/"):
            raise WorkerEntryError(f"input document escapes the workspace: {source}")
        document = FoamApp.openDocument(str((workspace / relative).resolve()), True)
    else:
        document = FoamApp.newDocument(name)

    from foamcad.agent.persistence import load_from_document, save_to_document
    from foamcad.revision.persistence import load_from_document as load_regions
    saved_graph, saved_journal = load_from_document(document)
    facade = Facade(
        graph=saved_graph if saved_graph is not None else RevisionGraph(root_actor="worker"),
        regions=load_regions(document),
        capabilities=CapabilityRegistry.from_csv(),
        journal=saved_journal if saved_journal is not None else OperationJournal(),
        document=document,
    )
    bound = set()
    from foamcad.agent.discovery import FACADE_FAMILIES
    for module in FACADE_FAMILIES:
        try:
            register = __import__(
                f"foamcad.{module}", fromlist=["register_all"]
            ).register_all
        except (ImportError, AttributeError):  # pragma: no cover - optional family
            continue
        bound.update(register(facade))

    report_progress(workspace, 0.2, f"bound {len(bound)} governed operations")

    steps = [
        JobStep.from_dict(item) if item.get("schema_version") else JobStep(str(item["command_id"]), _decode(item.get("params", {})), step_id=item.get("step_id", ""))
        for item in job["steps"]
    ]
    manager = AgentJobManager(facade, actor=Actor.WORKER, source=Source.API)
    report_progress(workspace, 0.3, f"running {len(steps)} steps")
    result = manager.run(steps, job_id=str(job.get("job_id", "worker")), atomic=True)
    save_to_document(facade)
    report_progress(workspace, 0.8, f"committed {len(result.committed)}/{len(steps)} steps")

    report = {
        "format": "foamcad.worker-entry-report", "version": 1,
        "job_id": str(job.get("job_id", "worker")),
        # The parent's proof that this ran somewhere else. A mock cannot
        # produce a PID that differs from the process reading the report.
        "pid": os.getpid(),
        "executable": Path(sys.executable).name,
        "ok": bool(result.ok),
        "committed": len(result.committed),
        "requested": len(steps),
        "bound_operations": len(bound),
        "steps": [outcome.to_dict() for outcome in result.steps],
        "geometry": [],
        "document": "",
        "finished_ns": time.time_ns(),
    }
    if result.ok:
        document.recompute()
        report["geometry"] = geometry_summary(document)
        target = output / f"{name}.foamcad"
        document.saveAs(str(target))
        report["document"] = f"{OUTPUT_DIRECTORY}/{target.name}"
        report_progress(workspace, 1.0, "saved the published document")
    FoamApp.closeDocument(document.Name)
    return (EXIT_OK if result.ok else EXIT_STEP_FAILED), report


def write_report(workspace: Path, report: dict) -> None:
    output = workspace / OUTPUT_DIRECTORY
    output.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, sort_keys=True, indent=2) + "\n"
    target = output / "worker-report.json"
    temporary = output / ".worker-report.json.tmp"
    temporary.write_text(payload, encoding="utf-8", newline="\n")
    os.replace(temporary, target)


def main() -> int:
    workspace = Path(os.environ.get("FOAMCAD_WORKSPACE", os.getcwd())).resolve()
    try:
        job = read_job(workspace)
    except WorkerEntryError as exc:
        print(f"[worker] bad request: {exc}", file=sys.stderr)
        return EXIT_BAD_REQUEST
    fault = job.get("fault")
    if fault:
        try:
            _inject_fault(str(fault))
        except WorkerEntryError as exc:
            print(f"[worker] {exc}", file=sys.stderr)
            return EXIT_BAD_REQUEST
    try:
        code, report = execute(workspace, job)
    except Exception as exc:  # noqa: BLE001 - the worker's fault is a report, not a trace
        traceback.print_exc()
        write_report(workspace, {
            "format": "foamcad.worker-entry-report", "version": 1,
            "job_id": str(job.get("job_id", "worker")), "ok": False,
            "committed": 0, "requested": len(job.get("steps", ())),
            "bound_operations": 0, "steps": [], "geometry": [], "document": "",
            "error": f"{type(exc).__name__}: {exc}", "finished_ns": time.time_ns(),
        })
        return EXIT_INTERNAL
    write_report(workspace, report)
    print(f"[worker] {report['committed']}/{report['requested']} steps committed")
    return code


# ``foamcadcmd`` imports a script as a module named after the file rather than
# as ``__main__``, and it swallows ``sys.exit`` -- a worker that raised
# ``SystemExit(3)`` would still hand the supervisor a return code of 0, and
# the supervisor would publish a failed run. The exit status is the entire
# contract across the process boundary, so it is set with ``os._exit`` after
# an explicit flush: everything worth keeping was already written to ``out/``
# through ``os.replace``, and interpreter teardown has nothing left to do.
_code = main()
if __name__ in ("__main__", "worker_entry"):
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(_code)
