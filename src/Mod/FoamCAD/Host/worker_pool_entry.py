# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fixed native entry point for one scheduler worker (PLAN-019 wave P3). No user code.

Run: FoamCADCmd Host/worker_pool_entry.py   (cwd: the supervised workspace; spool: ``tmp/``)

The worker holds a replica of each master document it is sent (one per document lane, 2D.2a) and answers, in
order, the messages the master writes into ``tmp/`` (`foamcad.replica.spool`): sync messages and `TaskRequest`s,
which it runs through the unmodified `Facade.execute` on that replica (`foamcad.sched.worker_facade.TaskWorker`,
chosen by `LaneWorker`). It marks ``tmp/ready`` once everything
is imported, so the master never waits on a cold start it can see, and serves until a shutdown request or until
the host kills it (cancel = kill) or until its parent (``FOAMCAD_PARENT_PID``) is gone. Exit code 0 on shutdown,
1 on an exception (traceback in tmp/error.txt).
"""
import os
import sys
import traceback
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]


def watch_parent():
    """BUG-2235: exit when the process that started the pool is gone (before the slow imports, so a worker
    that never reaches `ready` does not outlive its GUI either)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("foamcad_parent_watch", MODULE / "foamcad" / "sched" / "parent_watch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pid = module.parent_pid_from_environment()
    if pid is not None:
        module.watch_parent(pid)


def main():
    watch_parent()
    import FoamApp
    # FoamCAD initialisation can prepend an installed workbench; this worker must run the requesting build.
    sys.path.insert(0, str(MODULE))
    for name in tuple(sys.modules):
        if name == "foamcad" or name.startswith("foamcad."):
            del sys.modules[name]
    threads = os.environ.get("FOAMCAD_OFFLOAD_OCCT_THREADS", "")
    if threads:
        from foamcad.cad.occt_threads import cap_occt_threads
        cap_occt_threads(int(threads))
    from foamcad.cad.occt_threads import cap_for_task, stop_with_the_kernel
    stop_with_the_kernel()
    from foamcad.replica import spool
    from foamcad.replica.changeset_api import FoamAppApi
    from foamcad.sched import state_mirror
    from foamcad.sched.worker_facade import LaneWorker, TaskWorker, serve_lanes
    if not FoamAppApi.available(FoamApp):
        raise RuntimeError("this FoamApp has no Document.exportChangeSet / applyChangeSet")
    directory = Path("tmp").resolve()
    api = FoamAppApi(FoamApp)
    worker = LaneWorker(lambda lane: TaskWorker(api, name="Worker" + (("_" + lane) if lane else ""),
                                                verify_digest=False, cap_threads=cap_for_task))
    state_mirror.families()   # 2D.2a: import every handler family now, not in the first task's setup
    # Warm the import graph and the OCCT/Part paths on a throwaway document before announcing readiness.
    try:
        warm = FoamApp.newDocument("FoamCADWorkerWarm", "Warm", True, True)
        if warm is not None:
            FoamApp.closeDocument(warm.Name)
    except Exception:  # noqa: BLE001 - warm-up is an optimisation only
        pass
    key = spool.new_key()     # BUG-4732: the master reads it with `ready`
    (directory / "ready.tmp").write_text(key, encoding="utf-8")
    os.replace(directory / "ready.tmp", directory / "ready")
    idle = os.environ.get("FOAMCAD_WORKER_IDLE_SECONDS")
    serve_lanes(worker, directory, idle_timeout=float(idle) if idle else None, key=key)


if __name__ in ("__main__", "worker_pool_entry"):
    code = 0
    try:
        main()
    except Exception:
        traceback.print_exc()
        try:
            Path("tmp/error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        code = 1
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
    if __name__ == "worker_pool_entry":
        os._exit(code)  # FoamCADCmd otherwise swallows script exceptions
    raise SystemExit(code)
