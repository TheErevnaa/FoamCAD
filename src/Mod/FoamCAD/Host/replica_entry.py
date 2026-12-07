# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fixed native entry point for one replica worker (PLAN-019 wave P2). No user code.

Run: FoamCADCmd Host/replica_entry.py    (spool directory: FOAMCAD_REPLICA_SPOOL, else the cwd)

The worker holds a replica of the master document. It answers the sync messages written into the spool by the
master (`foamcad.replica.master.ReplicaMaster` through `foamcad.replica.spool.SpoolTransport`) until a shutdown
request, then exits. It applies change sets and snapshots; it never recomputes on its own.
Exit code 0 on shutdown, 1 on an exception (traceback in <spool>/error.txt).
"""
import os
import sys
import traceback
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]


def main():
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
    from foamcad.replica import ReplicaWorker, spool
    from foamcad.replica.changeset_api import FoamAppApi
    if not FoamAppApi.available(FoamApp):
        raise RuntimeError("this FoamApp has no Document.exportChangeSet / applyChangeSet")
    directory = Path(os.environ.get("FOAMCAD_REPLICA_SPOOL") or os.getcwd())
    worker = ReplicaWorker(FoamAppApi(FoamApp), name="Replica")
    idle = os.environ.get("FOAMCAD_REPLICA_IDLE_SECONDS")
    spool.serve(worker, directory, idle_timeout=float(idle) if idle else None)


if __name__ in ("__main__", "replica_entry"):
    code = 0
    try:
        main()
    except Exception:
        traceback.print_exc()
        try:
            directory = Path(os.environ.get("FOAMCAD_REPLICA_SPOOL") or os.getcwd())
            (directory / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        code = 1
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
    if __name__ == "replica_entry":
        os._exit(code)  # FoamCADCmd otherwise swallows script exceptions
    raise SystemExit(code)
