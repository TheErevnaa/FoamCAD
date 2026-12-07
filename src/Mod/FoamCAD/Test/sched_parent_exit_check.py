# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 BUG-2235: a pool worker does not outlive the process that started its pool.

Starts a stand-in GUI process (sched_parent_exit_support.py) that runs a one-worker pool, terminates that process
and checks the worker ends too. Two cases: with the Job Object the supervisor assigns (kill on close), and
without any OS containment, where only the worker's own parent check can end it, plus a control with neither, where
the worker must survive (it is killed by the check afterwards). Runs under FoamCADCmd.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

import FoamApp  # noqa: E402
from foamcad.sched.parent_watch import ParentHandle  # noqa: E402

EXE = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
SUPPORT = Path(__file__).resolve().parent / "sched_parent_exit_support.py"


def wait_for(condition, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.1)
    return condition()


def scenario(label, os_limits, watch=True):
    out = Path(tempfile.mkdtemp(prefix="parentexit-out")) / "worker.pid"
    env = dict(os.environ, FOAMCAD_PARENT_TEST_OUT=str(out), FOAMCAD_PARENT_TEST_OS_LIMITS="1" if os_limits else "0",
               FOAMCAD_PARENT_TEST_NO_WATCH="0" if watch else "1")
    gui = subprocess.Popen([str(EXE), str(SUPPORT)], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    worker = None
    try:
        started = wait_for(out.is_file, 150)
        check(started, "%s: the stand-in GUI started a ready worker" % label)
        if not started:
            return
        worker = ParentHandle(int(out.read_text()))
        check(not worker.gone(), "%s: the worker is running" % label)
        gui.kill()  # a hard kill: no shutdown request reaches the pool
        gui.wait(30)
        if watch:
            check(wait_for(worker.gone, 30), "%s: the worker ended after its parent was terminated" % label)
        else:  # control: the check can tell a surviving worker from an ended one
            check(not wait_for(worker.gone, 8), "%s: the worker is still alive 8 s after its parent was terminated" % label)
    finally:
        if gui.poll() is None:
            gui.kill()
        if worker is not None:
            if not worker.gone():  # clean up the process this check started
                subprocess.run(["taskkill", "/F", "/PID", str(worker.pid)], capture_output=True)
            worker.close()


scenario("with the Job Object", True)
scenario("without OS containment (parent check only)", False)
scenario("control: no containment, no parent check", False, watch=False)
finish("sched_parent_exit_check")
