# SPDX-License-Identifier: LGPL-2.1-or-later
"""Worker process for the parallel-recompute harness: a replica that also runs recompute tasks.

Run: FoamCADCmd.exe Test/par_recompute_worker_entry.py   (cwd: the slot folder; spool: ``tmp/``). Same protocol and
spool as Host/worker_pool_entry.py, but the served worker is `foamcad.replica.task_recompute.RecomputeWorker`.
Env PAR_SRC: the module root to import `foamcad` from (default: this file's own).
"""
import os
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    sys.path.insert(0, os.environ.get("PAR_SRC") or str(Path(__file__).resolve().parents[1]))
    for name in tuple(sys.modules):
        if name == "foamcad" or name.startswith("foamcad."):
            del sys.modules[name]
    threads = os.environ.get("FOAMCAD_OFFLOAD_OCCT_THREADS", "")
    if threads:
        from foamcad.cad.occt_threads import cap_occt_threads
        cap_occt_threads(int(threads))
    from foamcad.replica import spool
    from foamcad.replica.changeset_api import FoamAppApi
    from foamcad.replica.task_recompute import RecomputeWorker
    directory = Path("tmp").resolve()
    worker = RecomputeWorker(FoamAppApi(FoamApp), name="Worker", verify_digest=False)
    (directory / "ready.tmp").write_text("", encoding="utf-8")
    os.replace(directory / "ready.tmp", directory / "ready")
    spool.serve(worker, directory, shared=True)   # BUG-2240: payloads in shared memory
    kinds = {}
    for kind, _detail in worker.log:   # BUG-2240: what the replica did with the relays (stderr: the slot's err.txt)
        kinds[kind] = kinds.get(kind, 0) + 1
    sys.stderr.write("replica log %s%s" % (sorted(kinds.items()), chr(10)))


if __name__ in ("__main__", "par_recompute_worker_entry"):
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
    os._exit(code)
