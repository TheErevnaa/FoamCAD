# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared set-up for the PLAN-019 P3 scheduler checks (sched_*_check.py). Runs under FoamCADCmd."""
import os
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

import FoamApp  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.sched import state_mirror  # noqa: E402
from foamcad.sched.pool_executor import PoolExecutor  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from Host.worker_pool import WorkerPool  # noqa: E402


def mm(v):
    return Quantity(float(v), "mm")


class Rig:
    def __init__(self, workers=2, extra_env=None, doc=None):
        self.doc = doc or FoamApp.newDocument("Sched_%s" % uuid4().hex[:6])
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        for family in state_mirror.families():
            family.register_all(self.facade)
        exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
        self.pool = WorkerPool(tempfile.mkdtemp(prefix="schedpool"), exe, MODULE, dict(os.environ), workers,
                               extra_env=extra_env)
        self.queue = []
        self.executor = PoolExecutor(FoamAppApi(FoamApp), self.pool)
        self.sched = Scheduler(self.facade, self.executor, post=self.queue.append)
        self.pool.start()
        assert self.pool.wait_ready(120), "workers did not start"

    def cmd(self, op, **params):
        return Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params)

    def box(self, name, x=20):
        return self.cmd("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(x), width=mm(10), height=mm(5))

    def pump(self, until, limit=120.0):
        end = time.time() + limit
        while time.time() < end and not until():
            while self.queue:
                self.queue.pop(0)()
            time.sleep(0.001)
        while self.queue:
            self.queue.pop(0)()
        return until()

    def close(self):
        self.sched.shutdown()
