# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fixed native entry point for one offloaded shape task. No user code.

Run: FoamCADCmd Host/offload_entry.py    (cwd = the private workspace the supervisor staged)

The workspace holds task.json and operand BREPs (digest-verified by the
supervisor); this script runs `foamcad.cad.offload_compute.run_workspace` on it and
exits. Its product is result.json + result.brep in the same directory, which the
parent promotes -- or discards -- after the process ends (plan section 4.4).
"""
import os
import sys
import traceback
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]


def main():
    import FoamApp  # noqa: F401 - initialises the kernel
    # FoamCAD initialisation can prepend an installed workbench; this worker must run the requesting build.
    sys.path.insert(0, str(MODULE))
    for name in tuple(sys.modules):
        if name == "foamcad" or name.startswith("foamcad."):
            del sys.modules[name]
    threads = os.environ.get("FOAMCAD_OFFLOAD_OCCT_THREADS", "")
    if threads:
        from foamcad.cad.occt_threads import cap_occt_threads
        cap_occt_threads(int(threads))
    from foamcad.cad.offload_compute import run_workspace
    run_workspace(os.getcwd())
    stamp_build(Path(os.getcwd()) / "result.json")


def _build_identity():
    """Host/build_identity.py loaded by path: the same function the launcher compares with."""
    import importlib.util
    import FoamApp
    spec = importlib.util.spec_from_file_location("foamcad_build_identity",
                                                  MODULE / "Host" / "build_identity.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build_identity(MODULE, FoamApp.Version())


def stamp_build(result_path):
    """Record which build computed the result; the parent refuses a result from another build."""
    import json
    try:
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        payload["worker_build"] = os.environ.get("FOAMCAD_OFFLOAD_BUILD") or _build_identity()
        result_path.write_text(json.dumps(payload), encoding="utf-8")
    except (OSError, ValueError):
        pass  # no readable result: the parent reports that itself


if __name__ in ("__main__", "offload_entry"):
    code = 0
    try:
        main()
    except Exception:
        traceback.print_exc()
        try:
            Path("tmp").mkdir(exist_ok=True)
            Path("tmp/error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        code = 1
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
    if __name__ == "offload_entry":
        os._exit(code)  # FoamCADCmd otherwise swallows script exceptions
    raise SystemExit(code)
