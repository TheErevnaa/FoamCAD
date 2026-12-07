# SPDX-License-Identifier: LGPL-2.1-or-later
"""Stand-in GUI process for sched_parent_exit_check.py (BUG-2235). Runs under FoamCADCmd.

Starts a one-worker pool, writes the worker's process id to the file named by FOAMCAD_PARENT_TEST_OUT once the
worker is ready, then waits to be killed. FOAMCAD_PARENT_TEST_OS_LIMITS=0 starts the worker without a Job Object so
that only the worker's own parent check can end it. FOAMCAD_PARENT_TEST_NO_WATCH=1 also blanks the parent id the
pool gives the worker (the control case: nothing may then end the worker).
"""
import os
import sys
import tempfile
import time
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

import FoamApp  # noqa: E402
from Host.worker_pool import WorkerPool  # noqa: E402

out = Path(os.environ["FOAMCAD_PARENT_TEST_OUT"])
exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
pool = WorkerPool(tempfile.mkdtemp(prefix="parentexit"), exe, MODULE, dict(os.environ), 1,
                  enforce_os_limits=os.environ.get("FOAMCAD_PARENT_TEST_OS_LIMITS", "1") != "0",
                  extra_env={"FOAMCAD_PARENT_PID": ""} if os.environ.get("FOAMCAD_PARENT_TEST_NO_WATCH") == "1" else None)
pool.start()
if pool.wait_ready(120):
    out.with_suffix(".tmp").write_text(str(pool.slots["p0"].pid), encoding="utf-8")
    os.replace(out.with_suffix(".tmp"), out)
    time.sleep(600)
os._exit(1)  # FoamCADCmd otherwise swallows script exceptions
